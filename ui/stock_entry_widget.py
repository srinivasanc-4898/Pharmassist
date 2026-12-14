"""
stock_entry_widget.py - Receive stock: new batches, bulk Excel import,
and the government (NLEM 2022) medicine list.

Problems fixed in this rework (all reproduced on the old screen):
  - Pressing Ctrl+S here ran the BILLING checkout and popped up "Empty
    bill" (shortcut routing, fixed in main_window.py).
  - Typing a medicine's name instead of searching for it created a
    DUPLICATE medicine with the same name. Existing names are now detected
    as you type and the batch is attached to the existing medicine.
  - Typing anything in the search box wiped what you'd already typed in
    the Medicine Name / Generic / HSN fields.
  - Box Number was shown but never saved.
  - Quantity 0, price 0 (bills at 0), manufacture date after expiry,
    selling price above MRP and re-using an existing batch number were
    all accepted silently. They're now checked, with the problem shown
    next to the field.
  - Medicine, batch and stock movement were saved in three separate
    commits, so an error part-way left an empty medicine/batch behind.
    Saving now goes through db.add_stock_entry() -- one transaction.
  - After saving, the supplier/manufacturer you were entering from the
    same invoice are kept, so the next line is quicker to enter.
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QDateEdit, QSpinBox, QDoubleSpinBox,
    QComboBox, QMessageBox, QFileDialog, QTabWidget, QListWidget, QListWidgetItem, QCompleter,
    QScrollArea, QFrame, QPushButton, QSizePolicy,
)
from PySide6.QtCore import QDate, Qt, QTimer, QStringListModel

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, SearchBox, Badge, Callout, label, button, hbox,
    toast, confirm, fmt_money, fmt_number, fmt_date, fmt_datetime_local, RIGHT,
)

SCHEDULE_HELP = ("OTC = no prescription needed. Schedule H / H1 = prescription required "
                 "(H1 also needs a register entry). Schedule X = narcotic (NDPS register). "
                 "Schedule G = caution label, no prescription check.")
SCHEDULE_TONES = {"Schedule H": "warning", "Schedule H1": "danger", "Schedule X": "recalled",
                  "Schedule G": "info", "OTC": "success"}
NOT_SET = QDate(2000, 1, 1)


def _pct_spin():
    s = QDoubleSpinBox()
    s.setRange(0, 100)
    s.setDecimals(2)
    s.setSuffix(" %")
    s.setButtonSymbols(QDoubleSpinBox.NoButtons)
    s.setAlignment(Qt.AlignRight)
    return s


def _money_spin():
    s = QDoubleSpinBox()
    s.setRange(0, 1_000_000)
    s.setDecimals(2)
    s.setPrefix("₹ ")
    s.setButtonSymbols(QDoubleSpinBox.NoButtons)
    s.setAlignment(Qt.AlignRight)
    return s


class StockEntryWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.selected_medicine_id = None
        self._mode = "none"  # none | existing | new

        page = Page("Stock Entry", "Record medicines received from a supplier, one batch at a time, "
                                   "or import a distributor's Excel sheet.")
        self.page = page
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_single_entry_tab(), "Receive stock")
        self.tabs.addTab(self._build_bulk_upload_tab(), "Bulk import (Excel)")
        self.tabs.addTab(self._build_nlem_tab(), "Government medicine list")
        page.body.addWidget(self.tabs, 1)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._run_search)
        self._name_timer = QTimer(self)
        self._name_timer.setSingleShot(True)
        self._name_timer.setInterval(250)
        self._name_timer.timeout.connect(self._check_name_exists)

        self._set_mode("none")
        self._reload_recent()

    # ------------------------------------------------------------ shortcuts
    def handle_shortcut(self, name):
        if self.tabs.currentIndex() != 0:
            return
        if name == "search":
            self.medicine_search_input.setFocus()
            self.medicine_search_input.selectAll()
        elif name == "save":
            self.save_entry()
        elif name == "escape":
            if self.medicine_search_input.text():
                self.medicine_search_input.clear()
            else:
                self.clear_form(keep_supplier=True)

    def refresh(self):
        self._load_completers()
        self._reload_recent()
        self._refresh_nlem_status()
        if self.selected_medicine_id:
            self._load_medicine(self.selected_medicine_id, keep_batch_fields=True)

    def apply_nav(self, tab=None, **_):
        if tab is not None:
            self.tabs.setCurrentIndex(int(tab))

    def on_shown(self):
        if self.tabs.currentIndex() == 0:
            self.medicine_search_input.setFocus()

    # ------------------------------------------------------------ single entry
    def _build_single_entry_tab(self):
        tab = QWidget()
        cols = QHBoxLayout(tab)
        cols.setContentsMargins(0, 14, 0, 0)
        cols.setSpacing(16)

        # Left: scrollable form
        form_host = QWidget()
        form_host.setObjectName("PageScrollBody")
        left = QVBoxLayout(form_host)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(16)
        scroll = QScrollArea()
        scroll.setObjectName("PageScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(form_host)
        cols.addWidget(scroll, 1)

        # ---- Card 1: medicine
        med = Card("1  ·  Medicine", "Search first so stock is added to the right medicine.",
                   icon_name="search")
        self.medicine_search_input = SearchBox("Find medicine — brand, generic name or alias   (F2)")
        self.medicine_search_input.textChanged.connect(lambda _t: self._search_timer.start())
        self.medicine_search_input.returnPressed.connect(self._pick_first_result)
        med.body.addWidget(self.medicine_search_input)

        self.search_results = DataTable(["Medicine", "Generic", "In stock", "Schedule"], stretch_col=0,
                                        sortable=False, row_height=34,
                                        empty_text="Matching medicines appear here.")
        self.search_results.setFixedHeight(150)
        self.search_results.fit_columns({1: 170, 2: 80, 3: 104})
        self.search_results.activated_row.connect(self._select_result_row)
        self.search_results.cellClicked.connect(lambda r, _c: self._select_result_row(r))
        self.search_results.hide()
        med.body.addWidget(self.search_results)

        self.mode_banner = Callout("neutral", None, "")
        self.change_btn = button("Add as a new medicine", None, "plus", self._start_new_medicine, size="small")
        mode_row = QHBoxLayout()
        mode_row.setSpacing(10)
        mode_row.addWidget(self.mode_banner, 1)
        mode_row.addWidget(self.change_btn, 0, Qt.AlignVCenter)
        med.body.addLayout(mode_row)

        self.medicine_name = QLineEdit()
        self.medicine_name.setPlaceholderText("e.g. Dolo 650 Tablet")
        self.medicine_name.textEdited.connect(lambda _t: self._name_timer.start())
        self.generic_name = QLineEdit()
        self.generic_name.setPlaceholderText("e.g. Paracetamol 650 mg")
        self.schedule_type = QComboBox()
        self.schedule_type.addItems(Database.SCHEDULE_TYPES)
        self.schedule_type.setToolTip(SCHEDULE_HELP)
        self.gst_rate = QComboBox()
        self.gst_rate.addItems(["0", "5", "12", "18", "28"])
        self.gst_rate.setCurrentText("12")
        self.gst_rate.setEditable(True)
        self.hsn_code = QLineEdit()
        self.hsn_code.setPlaceholderText("e.g. 3004")
        self.box_number = QLineEdit()
        self.box_number.setPlaceholderText("Rack / box, e.g. A-12")
        self.discount_pct = _pct_spin()
        self.discount_pct.setToolTip("Billing gives this discount on this medicine automatically. "
                                     "It can still be changed per bill.")
        self.discount_pct.valueChanged.connect(self._update_margin)

        g = FormGrid(3)
        self.f_name = g.add(Field("Medicine name", self.medicine_name, required=True), span=2)
        self.f_generic = g.add(Field("Generic / chemical name", self.generic_name))
        self.f_schedule = g.add(Field("Schedule", self.schedule_type, required=True))
        self.f_gst = g.add(Field("GST %", self.gst_rate))
        self.f_hsn = g.add(Field("HSN code", self.hsn_code))
        self.f_box = g.add(Field("Box / rack no.", self.box_number, hint="Where it's kept on the shelf"))
        cap = self.db.max_discount_for("cashier")
        self.f_disc = g.add(Field("Customer discount %", self.discount_pct,
                                  hint="Applied at billing automatically"
                                       + (f" (cashiers up to {cap:g}%)" if cap < 100 else "")))
        med.body.addLayout(g)
        self.name_exists_callout = Callout("info", None, "")
        self.use_existing_btn = button("Use existing medicine", "primary", None, self._use_existing_from_name,
                                       size="small")
        ne_row = QHBoxLayout()
        ne_row.addWidget(self.name_exists_callout, 1)
        ne_row.addWidget(self.use_existing_btn, 0, Qt.AlignVCenter)
        self._name_exists_row = QWidget()
        self._name_exists_row.setLayout(ne_row)
        ne_row.setContentsMargins(0, 0, 0, 0)
        self._name_exists_row.hide()
        self._name_match_id = None
        med.body.addWidget(self._name_exists_row)
        left.addWidget(med)

        # ---- Card 2: batch & pricing
        batch = Card("2  ·  Batch, quantity & price", icon_name="box")
        self.batch_number = QLineEdit()
        self.batch_number.setPlaceholderText("As printed on the strip")
        self.manufacturer = QLineEdit()
        self.supplier = QLineEdit()
        self.supplier.setPlaceholderText("Distributor name")
        self.manufacture_date = QDateEdit(calendarPopup=True)
        self.manufacture_date.setDisplayFormat("dd MMM yyyy")
        self.manufacture_date.setMinimumDate(NOT_SET)
        self.manufacture_date.setSpecialValueText("Not set")
        self.manufacture_date.setMaximumDate(QDate.currentDate())
        self.manufacture_date.setDate(NOT_SET)
        self.expiry_date = QDateEdit(calendarPopup=True)
        self.expiry_date.setDisplayFormat("dd MMM yyyy")
        self.expiry_date.setMinimumDate(QDate.currentDate())
        self.expiry_date.setDate(QDate.currentDate().addYears(2))
        self.quantity = QSpinBox()
        self.quantity.setRange(0, 1_000_000)
        self.quantity.setAlignment(Qt.AlignRight)
        self.quantity.setSuffix(" units")
        self.purchase_price = _money_spin()
        self.trade_discount = _pct_spin()
        self.trade_discount.setRange(0, 99.99)
        self.trade_discount.setToolTip("The supplier's discount on the purchase price. Stock value and "
                                       "margins use the price after this discount.")
        self.trade_discount.valueChanged.connect(self._update_margin)
        self.mrp = _money_spin()
        self.selling_price = _money_spin()
        self.selling_price.setSpecialValueText("Same as MRP")
        for w in (self.purchase_price, self.mrp, self.selling_price):
            w.valueChanged.connect(self._update_margin)

        g2 = FormGrid(3)
        self.f_batch = g2.add(Field("Batch no.", self.batch_number, required=True))
        self.f_expiry = g2.add(Field("Expiry date", self.expiry_date, required=True))
        self.f_mfg = g2.add(Field("Manufacture date", self.manufacture_date, hint="Optional"))
        self.f_qty = g2.add(Field("Quantity received", self.quantity, required=True,
                                  hint="Sellable units (strips/bottles), including free units"))
        self.f_manufacturer = g2.add(Field("Manufacturer", self.manufacturer))
        self.f_supplier = g2.add(Field("Supplier", self.supplier))
        self.f_pp = g2.add(Field("Purchase price / unit", self.purchase_price, hint="Before the supplier's discount"))
        self.f_td = g2.add(Field("Purchase discount %", self.trade_discount, hint="From the supplier, if any"))
        self.f_mrp = g2.add(Field("MRP / unit", self.mrp, required=True))
        self.f_sp = g2.add(Field("Selling price / unit", self.selling_price,
                                 hint="Leave at 0 to bill at MRP"))
        batch.body.addLayout(g2)
        self.margin_label = label("", "caption")
        batch.body.addWidget(self.margin_label)
        left.addWidget(batch)

        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button("Clear form", "ghost", "x", lambda: self.clear_form(keep_supplier=False),
                                 shortcut_hint="Esc"))
        self.save_btn = button("Save stock entry", "primary", "check", self.save_entry, size="large",
                               shortcut_hint="Ctrl+S")
        actions.addWidget(self.save_btn)
        left.addLayout(actions)
        left.addStretch()

        # Right: context
        right_host = QWidget()
        right_host.setFixedWidth(360)
        right = QVBoxLayout(right_host)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(16)
        cols.addWidget(right_host)

        self.context_card = Card("Current stock", icon_name="inventory")
        self.context_summary = label("Select a medicine to see its batches.", "muted", wrap=True)
        self.context_card.body.addWidget(self.context_summary)
        self.batches_table = DataTable(["Batch", "Expiry", "Qty", "MRP"], stretch_col=0, sortable=False,
                                       row_height=32, empty_text="No batches yet.", min_stretch=70)
        self.batches_table.fit_columns({1: 108, 2: 52, 3: 66})
        self.batches_table.setFixedHeight(170)
        self.batches_table.activated_row.connect(self._prefill_from_batch)
        self.batches_table.setToolTip("Double-click a batch to top it up with the same details")
        self.context_card.body.addWidget(self.batches_table)
        right.addWidget(self.context_card)

        alias_card = Card("Other names", "Brand names or spellings customers use. Search in Billing "
                                         "finds this medicine under any of them.")
        self.aliases_list = QListWidget()
        self.aliases_list.setFixedHeight(96)
        alias_card.body.addWidget(self.aliases_list)
        self.alias_input = QLineEdit()
        self.alias_input.setPlaceholderText("e.g. Crocin 650")
        self.alias_input.returnPressed.connect(self._add_alias)
        self.add_alias_btn = button("Add", None, "plus", self._add_alias, size="small")
        self.remove_alias_btn = button("Remove", "ghost", "trash", self._remove_alias, size="small")
        alias_card.body.addLayout(hbox(self.alias_input, self.add_alias_btn, self.remove_alias_btn))
        self.alias_card = alias_card
        right.addWidget(alias_card)

        recent = Card("Received recently", icon_name="clock")
        self.recent_list = QListWidget()
        self.recent_list.setProperty("flat", True)
        recent.body.addWidget(self.recent_list)
        right.addWidget(recent, 1)

        self._load_completers()
        self._update_margin()
        return tab

    def _load_completers(self):
        names = [r["name"] for r in self.db.query(
            "SELECT name FROM suppliers UNION SELECT DISTINCT supplier FROM batches "
            "WHERE supplier IS NOT NULL AND supplier != '' ORDER BY 1")]
        comp = QCompleter(names, self)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        self.supplier.setCompleter(comp)
        mfrs = [r["manufacturer"] for r in self.db.query(
            "SELECT DISTINCT manufacturer FROM batches WHERE manufacturer IS NOT NULL AND manufacturer != '' "
            "ORDER BY 1")]
        comp2 = QCompleter(mfrs, self)
        comp2.setCaseSensitivity(Qt.CaseInsensitive)
        comp2.setFilterMode(Qt.MatchContains)
        self.manufacturer.setCompleter(comp2)

    # ------------------------------------------------------------ mode
    def _set_mode(self, mode, medicine_name=""):
        self._mode = mode
        identity_ro = mode == "existing"
        for w in (self.medicine_name, self.generic_name, self.hsn_code):
            w.setReadOnly(identity_ro)
        self.schedule_type.setEnabled(not identity_ro)
        self.gst_rate.setEnabled(not identity_ro)
        tone_map = {"none": "neutral", "existing": "info", "new": "primary"}
        self.mode_banner.setProperty("tone", tone_map[mode])
        self.mode_banner.style().unpolish(self.mode_banner)
        self.mode_banner.style().polish(self.mode_banner)
        if mode == "none":
            self.mode_banner.set_text("Search above for the medicine you received. "
                                      "If it isn't in your catalogue yet, add it as a new medicine.")
            self.change_btn.setText("Add as a new medicine")
        elif mode == "existing":
            self.mode_banner.set_text(f"Adding a new batch to <b>{medicine_name}</b>. Name, schedule and "
                                      f"GST are locked here — change them in Inventory → Edit medicine.")
            self.change_btn.setText("Add as new instead")
        else:
            self.mode_banner.set_text("<b>New medicine.</b> Fill in its details below — it will be added "
                                      "to your catalogue when you save.")
            self.change_btn.setText("Add as a new medicine")
        self.change_btn.setVisible(mode != "new")
        self.alias_input.setEnabled(mode == "existing")
        self.add_alias_btn.setEnabled(mode == "existing")
        self.remove_alias_btn.setEnabled(mode == "existing")
        if mode != "existing":
            self.aliases_list.clear()
            self.aliases_list.addItem("Available after you pick an existing medicine (or save this one).")

    # ------------------------------------------------------------ search
    def _run_search(self):
        text = self.medicine_search_input.text().strip()
        if not text:
            self.search_results.hide()
            return
        rows = self.db.search_medicines(text, limit=20)
        display, keys, statuses = [], [], []
        for r in rows:
            qty = self.db.medicine_stock_summary(r["id"])["sellable_qty"]
            schedule = r["schedule_type"] or "OTC"
            display.append([r["medicine_name"], r["generic_name"] or "-", str(qty), schedule])
            keys.append(r["id"])
            statuses.append({3: SCHEDULE_TONES.get(schedule, "neutral")})
        self.search_results.set_empty_text(f"No match for “{text}”. Press “Add as a new medicine” "
                                           f"to create it.")
        self.search_results.set_rows(display, keys=keys, statuses=statuses, aligns={2: RIGHT})
        self.search_results.show()

    def _pick_first_result(self):
        if self._search_timer.isActive():
            self._search_timer.stop()
            self._run_search()
        if self.search_results.isVisible() and self.search_results.rowCount():
            self._select_result_row(max(0, self.search_results.currentRow()))
        elif self.medicine_search_input.text().strip():
            self._start_new_medicine()

    def _select_result_row(self, row):
        mid = self.search_results.key_at(row)
        if mid is None:
            return
        self._load_medicine(mid)
        self.medicine_search_input.blockSignals(True)
        self.medicine_search_input.clear()
        self.medicine_search_input.blockSignals(False)
        self.search_results.hide()
        self.batch_number.setFocus()

    def _start_new_medicine(self):
        typed = self.medicine_search_input.text().strip()
        was_existing = self._mode == "existing"
        self.selected_medicine_id = None
        self._set_mode("new")
        # Only overwrite the identity fields if there's something better to
        # put there (typed search text) or they hold a different medicine's
        # locked details. Never wipe what the user typed themselves.
        if typed or was_existing:
            self.medicine_name.setText(typed)
            self.generic_name.clear()
            self.hsn_code.clear()
            self.schedule_type.setCurrentText("OTC")
            self.gst_rate.setCurrentText("12")
            self.box_number.clear()
        self.medicine_search_input.blockSignals(True)
        self.medicine_search_input.clear()
        self.medicine_search_input.blockSignals(False)
        self.search_results.hide()
        self._show_context(None)
        self._check_name_exists()
        self.medicine_name.setFocus()

    def _check_name_exists(self):
        if self._mode == "existing":
            self._name_exists_row.hide()
            return
        match = self.db.find_medicine_by_name(self.medicine_name.text())
        if match:
            self._name_match_id = match["id"]
            self.name_exists_callout.set_text(
                f"<b>{match['medicine_name']}</b> is already in your catalogue. "
                f"Saving will add this batch to it rather than creating a duplicate.")
            self._name_exists_row.show()
        else:
            self._name_match_id = None
            self._name_exists_row.hide()

    def _use_existing_from_name(self):
        if self._name_match_id:
            self._load_medicine(self._name_match_id)
            self.batch_number.setFocus()

    def _load_medicine(self, medicine_id, keep_batch_fields=True):
        med = self.db.get_medicine(medicine_id)
        if not med:
            return
        self.selected_medicine_id = medicine_id
        self._set_mode("existing", med["medicine_name"])
        self.medicine_name.setText(med["medicine_name"])
        self.generic_name.setText(med["generic_name"] or "")
        self.hsn_code.setText(med["hsn_code"] or "")
        self.gst_rate.setCurrentText(f"{med['gst_rate'] or 0:g}")
        self.schedule_type.setCurrentText(med["schedule_type"] or "OTC")
        self.box_number.setText(med["box_number"] or "")
        self.discount_pct.setValue(float(med["discount_allowed"] or 0))
        self._name_exists_row.hide()
        for f in (self.f_name,):
            f.set_error(None)
        self._show_context(medicine_id)
        self._reload_aliases()

    def _show_context(self, medicine_id):
        if not medicine_id:
            self.context_summary.setText("Select an existing medicine to see the batches you already hold.")
            self.batches_table.set_rows([])
            return
        med = self.db.get_medicine(medicine_id)
        summary = self.db.medicine_stock_summary(medicine_id)
        batches = self.db.query(
            "SELECT * FROM batches WHERE medicine_id = ? AND archived = 0 ORDER BY expiry_date", (medicine_id,))
        self.context_summary.setText(
            f"<b>{med['medicine_name']}</b><br>{summary['sellable_qty']} sellable unit(s) across "
            f"{len(summary['batches'])} batch(es) · minimum stock {med['minimum_stock']}")
        self.context_summary.setTextFormat(Qt.RichText)
        today = QDate.currentDate().toString("yyyy-MM-dd")
        rows, keys, colors = [], [], []
        for b in batches:
            rows.append([b["batch_number"] or "-", fmt_date(b["expiry_date"]), str(b["quantity"]),
                         fmt_number(b["mrp"])])
            keys.append(b["id"])
            colors.append({1: Colors.DANGER} if b["expiry_date"] < today else ({1: "#6B21A8"} if b["recalled"] else {}))
        self.batches_table.set_rows(rows, keys=keys, colors=colors, aligns={2: RIGHT, 3: RIGHT})

    def _prefill_from_batch(self, row):
        """Double-clicking an existing batch fills its details in, ready to
        top it up (same batch number) with a new quantity."""
        bid = self.batches_table.key_at(row)
        b = self.db.query_one("SELECT * FROM batches WHERE id = ?", (bid,)) if bid else None
        if not b:
            return
        self.batch_number.setText(b["batch_number"] or "")
        self.manufacturer.setText(b["manufacturer"] or "")
        self.supplier.setText(b["supplier"] or "")
        exp = QDate.fromString(b["expiry_date"], "yyyy-MM-dd")
        if exp.isValid() and exp >= QDate.currentDate():
            self.expiry_date.setDate(exp)
        mfg = QDate.fromString(b["manufacture_date"] or "", "yyyy-MM-dd")
        self.manufacture_date.setDate(mfg if mfg.isValid() else NOT_SET)
        td = float(b["trade_discount"] or 0) if "trade_discount" in b.keys() else 0.0
        self.trade_discount.setValue(td)
        net = float(b["purchase_price"] or 0)
        self.purchase_price.setValue(round(net / (1 - td / 100), 2) if td else net)
        self.mrp.setValue(b["mrp"] or 0)
        self.selling_price.setValue(b["selling_price"] if (b["selling_price"] or 0) != (b["mrp"] or 0) else 0)
        self.quantity.setValue(0)
        self.quantity.setFocus()
        self.quantity.selectAll()

    # ------------------------------------------------------------ aliases
    def _reload_aliases(self):
        self.aliases_list.clear()
        if not self.selected_medicine_id:
            return
        aliases = self.db.aliases_for_medicine(self.selected_medicine_id)
        for a in aliases:
            item = QListWidgetItem(f"{a['alias']}   · {a['alias_type'].replace('_', ' ')}")
            item.setData(Qt.UserRole, a["id"])
            self.aliases_list.addItem(item)
        if not aliases:
            item = QListWidgetItem("No other names yet.")
            item.setFlags(Qt.NoItemFlags)
            self.aliases_list.addItem(item)

    def _add_alias(self):
        if not self.selected_medicine_id:
            return
        alias = self.alias_input.text().strip()
        if not alias:
            return
        self.db.add_medicine_alias(self.selected_medicine_id, alias, "brand")
        self.alias_input.clear()
        self._reload_aliases()

    def _remove_alias(self):
        item = self.aliases_list.currentItem()
        if not item or item.data(Qt.UserRole) is None:
            return
        self.db.remove_medicine_alias(item.data(Qt.UserRole))
        self._reload_aliases()

    # ------------------------------------------------------------ validation & save
    def _update_margin(self):
        mrp = self.mrp.value()
        sp = self.selling_price.value() or mrp
        td = self.trade_discount.value()
        cd = self.discount_pct.value()
        pp = round(self.purchase_price.value() * (1 - td / 100), 2)
        sp_after = round(sp * (1 - cd / 100), 2)
        self._update_mrp_hint()
        if sp and pp:
            bits = []
            if td:
                bits.append(f"cost after {td:g}% purchase discount {fmt_money(pp)}")
            if cd:
                bits.append(f"customer pays {fmt_money(sp_after)} after {cd:g}% discount")
            margin = sp_after - pp
            pct = margin / sp_after * 100 if sp_after else 0
            text = (" · ".join(bits) + " · " if bits else "") + \
                f"margin {fmt_money(margin)} per unit ({pct:.1f}%)"
            if margin < 0:
                text += " \u2014 sells below cost"
            self.margin_label.setText(text[0].upper() + text[1:])
            self.margin_label.setStyleSheet(f"color: {Colors.DANGER};" if margin < 0 else "")
        else:
            self.margin_label.setText("")

    def _update_mrp_hint(self):
        """2.2: point out when the MRP on this delivery differs from the last
        batch, so price changes aren't missed."""
        hint = self.f_mrp.hint if hasattr(self.f_mrp, "hint") else None
        if hint is None:
            return
        last = self.db.last_mrp(self.selected_medicine_id) if (self._mode == "existing" and self.selected_medicine_id) else None
        mrp = self.mrp.value()
        if last and mrp > 0 and abs(mrp - last["mrp"]) >= 0.005:
            pct = (mrp - last["mrp"]) / last["mrp"] * 100
            hint.setText(f"MRP {'up' if pct > 0 else 'down'} {abs(pct):.1f}% from {fmt_money(last['mrp'])} "
                         f"(batch {last['batch_number'] or '-'})")
            hint.setStyleSheet(f"color: {Colors.WARNING if pct > 0 else Colors.INFO};")
            hint.setVisible(True)
        else:
            hint.setText("")
            hint.setVisible(False)

    def _validate(self):
        errors = {}
        if not self.medicine_name.text().strip():
            errors[self.f_name] = "Required"
        if not self.batch_number.text().strip():
            errors[self.f_batch] = "Required — it's needed for recalls and expiry tracking"
        if self.quantity.value() <= 0:
            errors[self.f_qty] = "Enter how many units you received"
        if self.mrp.value() <= 0 and self.selling_price.value() <= 0:
            errors[self.f_mrp] = "Enter the MRP so this stock doesn't bill at ₹0"
        if self.mrp.value() > 0 and self.selling_price.value() > self.mrp.value():
            errors[self.f_sp] = "Can't be higher than MRP"
        if self.expiry_date.date() < QDate.currentDate():
            errors[self.f_expiry] = "Can't be in the past"
        mfg = self.manufacture_date.date()
        if mfg != NOT_SET and mfg > self.expiry_date.date():
            errors[self.f_mfg] = "Must be before the expiry date"
        try:
            gst = float(self.gst_rate.currentText())
            if not (0 <= gst <= 28):
                raise ValueError
        except ValueError:
            errors[self.f_gst] = "0 to 28"
        for f in (self.f_name, self.f_batch, self.f_qty, self.f_mrp, self.f_sp, self.f_expiry, self.f_mfg,
                  self.f_gst):
            f.set_error(errors.get(f))
        return errors

    def save_entry(self):
        errors = self._validate()
        if errors:
            first = next(iter(errors))
            first.widget.setFocus()
            toast(self, "Please fix the highlighted fields.", "error")
            return

        mfg = self.manufacture_date.date()
        kwargs = dict(
            medicine_id=self.selected_medicine_id if self._mode == "existing" else None,
            medicine_name=self.medicine_name.text().strip(),
            generic_name=self.generic_name.text().strip(),
            hsn_code=self.hsn_code.text().strip(),
            gst_rate=float(self.gst_rate.currentText()),
            schedule_type=self.schedule_type.currentText(),
            box_number=self.box_number.text().strip(),
            batch_number=self.batch_number.text().strip(),
            manufacturer=self.manufacturer.text().strip(),
            supplier=self.supplier.text().strip(),
            manufacture_date=None if mfg == NOT_SET else mfg.toString("yyyy-MM-dd"),
            expiry_date=self.expiry_date.date().toString("yyyy-MM-dd"),
            purchase_price=self.purchase_price.value(),
            trade_discount_pct=self.trade_discount.value(),
            discount_pct=self.discount_pct.value(),
            selling_price=self.selling_price.value(),
            mrp=self.mrp.value(),
            quantity=self.quantity.value(),
            user_id=CurrentUser.id(),
        )
        target_id = kwargs["medicine_id"] or (self.db.find_medicine_by_name(kwargs["medicine_name"]) or {"id": None})["id"]
        existing_batch = self.db.batch_by_number(target_id, kwargs["batch_number"]) if target_id else None
        if existing_batch is not None:
            same_expiry = existing_batch["expiry_date"] == kwargs["expiry_date"]
            detail = (f"Batch {existing_batch['batch_number']} is already in stock "
                      f"({existing_batch['quantity']} units, expiry {fmt_date(existing_batch['expiry_date'])}).")
            if not same_expiry:
                detail += (f"\n\nThe expiry you entered ({fmt_date(kwargs['expiry_date'])}) is different. "
                           f"The same batch number can't have two expiry dates — check the strip.")
            if not confirm(self, "Batch already exists",
                           detail + "\n\nAdd these units to the existing batch?",
                           ok_text=f"Add {kwargs['quantity']} units to batch"):
                self.f_batch.set_error("This batch number already exists for this medicine")
                self.batch_number.setFocus()
                return
            kwargs["top_up_existing_batch"] = True

        try:
            result = self.db.add_stock_entry(**kwargs)
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't save stock entry", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Couldn't save stock entry", f"Nothing was saved.\n\n{exc}")
            return

        name = kwargs["medicine_name"]
        if result["topped_up"]:
            msg = f"Added {kwargs['quantity']} units to batch {kwargs['batch_number']} of {name}"
        elif result["created_medicine"]:
            msg = f"New medicine {name} added with {kwargs['quantity']} units"
        else:
            msg = f"Saved {kwargs['quantity']} units of {name} (batch {kwargs['batch_number']})"
        toast(self, msg, "success")
        self.clear_form(keep_supplier=True)
        self._load_completers()
        self._reload_recent()
        self.medicine_search_input.setFocus()

    def clear_form(self, keep_supplier=True):
        self.selected_medicine_id = None
        self.medicine_search_input.blockSignals(True)
        self.medicine_search_input.clear()
        self.medicine_search_input.blockSignals(False)
        self.search_results.hide()
        for w in (self.medicine_name, self.generic_name, self.hsn_code, self.box_number, self.batch_number):
            w.clear()
        self.schedule_type.setCurrentText("OTC")
        self.gst_rate.setCurrentText("12")
        if not keep_supplier:
            self.supplier.clear()
            self.manufacturer.clear()
        self.manufacture_date.setDate(NOT_SET)
        self.expiry_date.setDate(QDate.currentDate().addYears(2))
        self.quantity.setValue(0)
        for w in (self.purchase_price, self.mrp, self.selling_price, self.trade_discount, self.discount_pct):
            w.setValue(0)
        for f in (self.f_name, self.f_batch, self.f_qty, self.f_mrp, self.f_sp, self.f_expiry, self.f_mfg, self.f_gst):
            f.set_error(None)
        self._name_exists_row.hide()
        self._set_mode("none")
        self._show_context(None)

    def _reload_recent(self):
        rows = self.db.query(
            """SELECT l.change_qty, l.created_at, m.medicine_name, b.batch_number
               FROM inventory_log l JOIN batches b ON b.id = l.batch_id
               JOIN medicines m ON m.id = b.medicine_id
               WHERE l.reason = 'PURCHASE' ORDER BY l.id DESC LIMIT 12""")
        self.recent_list.clear()
        for r in rows:
            item = QListWidgetItem(f"+{r['change_qty']}  {r['medicine_name']}  ·  {r['batch_number'] or '-'}\n"
                                   f"{fmt_datetime_local(r['created_at'])}")
            self.recent_list.addItem(item)
        if not rows:
            item = QListWidgetItem("Nothing received yet.")
            item.setFlags(Qt.NoItemFlags)
            self.recent_list.addItem(item)

    # Backwards-compatible helpers used by older tests/scripts
    def _clear_selection(self):
        self.clear_form(keep_supplier=True)

    # ------------------------------------------------------------ bulk upload
    def _build_bulk_upload_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(14)
        lay.addWidget(Callout(
            "info", "Import a distributor's stock sheet (.xlsx)",
            "Columns can be in any order and any case: <b>Medicine Name, Schedule, Manufacturer, Batch, "
            "Expiry, Quantity, Purchase Price, Purchase Discount %, MRP, Discount %, GST</b>. Schedule takes "
            "OTC, H, H1, X or G. Dates like 31-12-2027 or 2027-12-31 both work. Existing medicines are matched "
            "by name; the same batch number is topped up. Start from the template so the columns are right. "
            "You'll see every row before anything is saved."))
        top = QHBoxLayout()
        top.addWidget(button("Download template", None, "download", self._save_template,
                             tooltip="An Excel sheet with every column, an example row and a How-to-fill sheet"))
        top.addWidget(button("Choose Excel file…", "primary", "folder", self._pick_excel))
        self.bulk_status = label("No file chosen.", "muted", wrap=True)
        top.addWidget(self.bulk_status, 1)
        lay.addLayout(top)
        self.bulk_preview = DataTable(["Medicine", "Schedule", "Manufacturer", "Batch", "Expiry", "Qty",
                                       "Net cost", "MRP", "Disc %", "GST %", "Status"],
                                      stretch_col=0, min_stretch=160,
                                      empty_text="Rows from the file will be previewed here.")
        self.bulk_preview.fit_columns({1: 100, 2: 130, 3: 90, 4: 112, 5: 60, 6: 84, 7: 76, 8: 64, 9: 60, 10: 240})
        lay.addWidget(self.bulk_preview, 1)
        row = QHBoxLayout()
        row.addStretch()
        self.bulk_import_btn = button("Import valid rows", "primary", "download", self._run_bulk_import)
        self.bulk_import_btn.setEnabled(False)
        row.addWidget(self.bulk_import_btn)
        lay.addLayout(row)
        self._pending_bulk_rows = []
        return w

    def _save_template(self):
        from pathlib import Path
        path, _ = QFileDialog.getSaveFileName(self, "Save stock template",
                                              str(Path.home() / "PharmAssist stock template.xlsx"),
                                              "Excel Files (*.xlsx)")
        if not path:
            return
        from utils.bulk_import import write_template
        try:
            write_template(path)
        except PermissionError:
            QMessageBox.warning(self, "Couldn't save", "That file is open in Excel. Close it and try again.")
            return
        toast(self, "Template saved. Fill it in, then choose it here to import.", "success")

    def _pick_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose Excel file", "", "Excel Files (*.xlsx)")
        if not path:
            return
        from utils.bulk_import import parse_excel
        try:
            rows = parse_excel(path)
        except Exception as exc:
            self._pending_bulk_rows = []
            self.bulk_import_btn.setEnabled(False)
            self.bulk_preview.set_rows([])
            self.bulk_status.setText(f"Couldn't read that file: {exc}")
            self.bulk_status.setStyleSheet(f"color: {Colors.DANGER};")
            return
        self._pending_bulk_rows = rows
        display, statuses = [], []
        from utils.bulk_import import mrp_changes
        changed = mrp_changes(self.db, rows)
        for r in rows:
            status = "Ready" if r.is_valid else "Skip: " + "; ".join(r.errors)
            if r.is_valid and r.row_number in changed:
                old, new = changed[r.row_number]
                status = f"Ready \u00b7 MRP {'up' if new > old else 'down'} from {old:g} to {new:g}"
            bad_sched = any(e.startswith("Schedule ") for e in r.errors)
            sched = "?" if bad_sched else r.schedule_type
            display.append([r.medicine_name, sched.replace("Schedule ", "Sch "), r.manufacturer or "-",
                            r.batch_number, fmt_date(r.expiry_date) if r.expiry_date else "-", str(r.quantity),
                            fmt_number(r.net_purchase_price), fmt_number(r.mrp),
                            "keep" if r.discount_pct is None else f"{r.discount_pct:g}", f"{r.gst_rate:g}", status])
            statuses.append({1: SCHEDULE_TONES.get(sched, "neutral"),
                             10: ("warning" if r.row_number in changed else "success") if r.is_valid else "danger"})
        self.bulk_preview.set_rows(display, statuses=statuses,
                                   aligns={5: RIGHT, 6: RIGHT, 7: RIGHT, 8: RIGHT, 9: RIGHT})
        valid = sum(1 for r in rows if r.is_valid)
        if not rows:
            self.bulk_status.setText("No data rows found in that file.")
            self.bulk_status.setStyleSheet(f"color: {Colors.WARNING};")
        else:
            self.bulk_status.setText(f"{len(rows)} row(s) read: <b>{valid} ready</b>, "
                                     f"{len(rows) - valid} will be skipped (see Status).")
            self.bulk_status.setStyleSheet("")
        self.bulk_import_btn.setEnabled(valid > 0)
        self.bulk_import_btn.setText(f"Import {valid} valid row(s)" if valid else "Import valid rows")

    def _run_bulk_import(self):
        if not self._pending_bulk_rows:
            return
        valid = sum(1 for r in self._pending_bulk_rows if r.is_valid)
        if not confirm(self, "Import stock?",
                       f"Add {valid} batch(es) to stock now? New medicine names will be created.",
                       ok_text=f"Import {valid} row(s)"):
            return
        from utils.bulk_import import import_rows
        try:
            summary = import_rows(self.db, self._pending_bulk_rows, CurrentUser.id())
        except Exception as exc:
            QMessageBox.critical(self, "Import failed", f"Nothing was imported.\n\n{exc}")
            return
        failed = [r for r in self._pending_bulk_rows if r.is_valid is False and any("Import failed" in e for e in r.errors)]
        toast(self, f"Imported {summary['imported']} row(s): {summary['medicines_created']} new medicine(s), "
                    f"{summary['topped_up']} batch(es) topped up, {summary['skipped'] + summary['failed']} not imported",
                    "success" if not summary["failed"] else "warning", 6000)
        self.bulk_status.setText(
            f"Last import: {summary['imported']} imported, {summary['medicines_created']} new medicines, "
            f"{summary['topped_up']} topped up, {summary['skipped']} skipped"
            + (f", {summary['failed']} refused: " + "; ".join(
                f"row {r.row_number}: {r.errors[-1].replace('Import failed: ', '')}" for r in failed[:3])
               if summary["failed"] else "") + ".")
        self._pending_bulk_rows = []
        self.bulk_preview.set_rows([])
        self.bulk_import_btn.setEnabled(False)
        self._reload_recent()

    # ------------------------------------------------------------ NLEM
    def _build_nlem_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(14)
        card = Card("National List of Essential Medicines (NLEM 2022)",
                    "All 384 medicines from India's official list (Ministry of Health & Family Welfare, "
                    "Sept 2022) as a searchable starting catalogue — names only, no stock.",
                    icon_name="shield")
        card.body.addWidget(Callout(
            "warning", "Read before loading",
            "• It covers <b>all</b> healthcare levels, including hospital-only items you likely don't stock. "
            "Mark those <i>Discontinued</i> in Inventory → Edit medicine.<br>"
            "• Generic names only — add brand names as <i>Other names</i> in Stock Entry.<br>"
            "• Every entry starts as <b>Schedule H</b> as a cautious placeholder, not an official "
            "classification. Review the schedule per medicine (Inventory → Edit medicine) before billing."))
        self.nlem_status = label("", "muted")
        card.body.addWidget(self.nlem_status)
        card.body.addLayout(hbox(button("Load NLEM 2022 list", "primary", "download", self._run_nlem_seed), None))
        lay.addWidget(card)
        lay.addStretch()
        self._refresh_nlem_status()
        return w

    def _refresh_nlem_status(self):
        total = self.db.query_one("SELECT COUNT(*) AS c FROM medicines WHERE status = 'Active'")
        self.nlem_status.setText(f"Your catalogue currently has {total['c']} active medicine(s). "
                                 f"Loading is safe to repeat — existing names are never duplicated or changed.")

    def _run_nlem_seed(self):
        if not confirm(self, "Load government medicine list?",
                       "Add up to 384 NLEM 2022 medicines to your catalogue? Medicines you already have "
                       "under the same name are left untouched.", ok_text="Load list"):
            return
        created = self.db.seed_nlem_medicines()
        toast(self, f"Added {created} medicine(s) from NLEM 2022", "success")
        self._refresh_nlem_status()

"""
purchases_widget.py - Supplier purchase invoices (GRN), purchase register,
and returning expired stock to the supplier.  (2.0, review items R1, R3)

Enter the distributor's bill line by line, exactly as printed: stock, cost,
the supplier ledger (including GST) and input GST all update in one save.
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit,
    QMessageBox, QTabWidget, QCompleter, QPushButton, QCheckBox, QDialog, QAbstractItemView,
)
from PySide6.QtCore import Qt, QDate

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui import icons
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, Callout, Badge, label, button, hbox, toast, confirm,
    fmt_money, fmt_number, fmt_date, RIGHT,
)
from ui.reports_widget import DateRange, export_table_csv


def _money(maximum=1_000_000):
    s = QDoubleSpinBox()
    s.setRange(0, maximum)
    s.setDecimals(2)
    s.setButtonSymbols(QDoubleSpinBox.NoButtons)
    s.setAlignment(Qt.AlignRight)
    return s


class SupplierPicker(QWidget):
    """Editable supplier combo + 'New supplier' button."""

    def __init__(self, db, owner):
        super().__init__()
        self.db = db
        self.owner = owner
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(220)
        lay.addWidget(self.combo, 1)
        self.new_btn = button("", None, "plus", self._new, tooltip="Add a new supplier")
        self.new_btn.setFixedWidth(40)
        lay.addWidget(self.new_btn)
        self.reload()

    def reload(self, select_id=None):
        current = select_id or self.value()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("Choose supplier…", None)
        for s in self.db.query("SELECT id, name FROM suppliers ORDER BY name"):
            self.combo.addItem(s["name"], s["id"])
        if current:
            i = self.combo.findData(current)
            self.combo.setCurrentIndex(max(0, i))
        self.combo.blockSignals(False)

    def value(self):
        return self.combo.currentData()

    def name(self):
        return self.combo.currentText() if self.value() else ""

    def _new(self):
        from ui.suppliers_widget import SupplierDialog
        dlg = SupplierDialog(self, self.db)
        if dlg.exec() == QDialog.Accepted:
            self.reload(dlg.saved_id)
            self.combo.currentIndexChanged.emit(self.combo.currentIndex())


class PurchasesWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.lines = []
        page = Page("Purchases", "Enter distributor bills, see what you've bought, and send expired stock back.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_entry_tab(), "New purchase invoice")
        self.tabs.addTab(self._build_register_tab(), "Purchase register")
        self.tabs.addTab(self._build_return_tab(), "Return to supplier")
        self.tabs.currentChanged.connect(self._tab_changed)
        page.body.addWidget(self.tabs, 1)

    # ------------------------------------------------------------ common
    def refresh(self):
        self.supplier.reload()
        self.ret_supplier.reload()
        self._load_medicine_names()
        self._tab_changed(self.tabs.currentIndex())

    def handle_shortcut(self, name):
        if self.tabs.currentIndex() == 0:
            if name == "save":
                self.save_invoice()
            elif name == "search":
                self.l_med.setFocus()
                self.l_med.selectAll()

    def apply_nav(self, tab=None, **_):
        if tab is None:
            return
        if isinstance(tab, str) and not tab.isdigit():
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == tab:
                    self.tabs.setCurrentIndex(i)
                    if tab == "Return to supplier":
                        self.ret_expired.setChecked(False)   # coming from Near expiry: show unexpired too
                    return
            return
        self.tabs.setCurrentIndex(int(tab))

    def _tab_changed(self, i):
        if i == 1:
            self.run_register()
        elif i == 2:
            self._load_returnable()

    # ------------------------------------------------------------ entry tab
    def _build_entry_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(14)

        head = Card()
        self.supplier = SupplierPicker(self.db, self)
        self.inv_no = QLineEdit()
        self.inv_no.setPlaceholderText("As printed on the bill")
        self.inv_date = QDateEdit(calendarPopup=True)
        self.inv_date.setDisplayFormat("dd MMM yyyy")
        self.inv_date.setDate(QDate.currentDate())
        self.inv_date.setMaximumDate(QDate.currentDate())
        g = FormGrid(3)
        self.f_supplier = g.add(Field("Supplier", self.supplier, required=True))
        self.f_inv = g.add(Field("Supplier invoice no.", self.inv_no, required=True))
        g.add(Field("Invoice date", self.inv_date, required=True))
        head.body.addLayout(g)
        lay.addWidget(head)

        entry = Card("Add a line", "Type the medicine; existing medicines fill in GST and MRP. "
                                   "Press Enter in any box to add the line.", icon_name="plus")
        self.l_med = QLineEdit()
        self.l_med.setPlaceholderText("Medicine name")
        self.l_med.editingFinished.connect(self._medicine_chosen)
        self.l_batch = QLineEdit(); self.l_batch.setPlaceholderText("Batch")
        self.l_exp = QDateEdit(calendarPopup=True); self.l_exp.setDisplayFormat("MMM yyyy")
        self.l_exp.setMinimumDate(QDate.currentDate()); self.l_exp.setDate(QDate.currentDate().addYears(2))
        self.l_qty = QSpinBox(); self.l_qty.setRange(0, 1_000_000); self.l_qty.setAlignment(Qt.AlignRight)
        self.l_free = QSpinBox(); self.l_free.setRange(0, 1_000_000); self.l_free.setAlignment(Qt.AlignRight)
        self.l_rate = _money(); self.l_mrp = _money()
        self.l_gst = QComboBox(); self.l_gst.addItems(["0", "5", "12", "18", "28"]); self.l_gst.setCurrentText("12")
        self.l_sched = QComboBox(); self.l_sched.addItems(Database.SCHEDULE_TYPES)
        self.l_sched.setToolTip("Only used when this line creates a new medicine")
        for wdg in (self.l_med, self.l_batch):
            wdg.returnPressed.connect(self.add_line)
        for wdg in (self.l_qty, self.l_free, self.l_rate, self.l_mrp):
            wdg.lineEdit().returnPressed.connect(self.add_line)
        g2 = FormGrid(9, 8, 8)
        self.f_med = g2.add(Field("Medicine", self.l_med, required=True), span=2)
        self.f_batch = g2.add(Field("Batch", self.l_batch, required=True))
        g2.add(Field("Expiry", self.l_exp, required=True))
        self.f_qty = g2.add(Field("Qty", self.l_qty, required=True))
        g2.add(Field("Free", self.l_free))
        self.f_rate = g2.add(Field("Rate", self.l_rate))
        self.f_mrp = g2.add(Field("MRP", self.l_mrp, required=True))
        g2.add(Field("GST %", self.l_gst))
        for wdg, mx in ((self.l_qty, 92), (self.l_free, 80), (self.l_rate, 100), (self.l_mrp, 100), (self.l_gst, 80),
                        (self.l_exp, 130), (self.l_batch, 130)):
            wdg.setMaximumWidth(mx)
        for col, stretch in enumerate((4, 4, 0, 0, 0, 0, 0, 0, 0)):
            g2.setColumnStretch(col, stretch)
        entry.body.addLayout(g2)
        self.new_med_note = Callout("info", None, "")
        self.new_med_note.hide()
        entry.body.addLayout(hbox(self.new_med_note, label("Schedule (new medicine):", "caption"), self.l_sched, None,
                                  button("Add line", "primary", "plus", self.add_line)))
        lay.addWidget(entry)

        lines_card = Card("Invoice lines", icon_name="billing")
        self.lines_table = DataTable(["Medicine", "Batch", "Expiry", "Qty", "Free", "Rate", "MRP", "GST %", "Taxable",
                                      "GST", ""], stretch_col=0, sortable=False, row_height=36,
                                     empty_text="Lines you add appear here.")
        self.lines_table.fit_columns({1: 86, 2: 104, 3: 56, 4: 52, 5: 76, 6: 76, 7: 56, 8: 92, 9: 80, 10: 40})
        self.lines_table.setSelectionMode(QAbstractItemView.SingleSelection)
        lines_card.body.addWidget(self.lines_table, 1)
        tot = QHBoxLayout()
        self.t_taxable = label("", "muted")
        self.t_gst = label("", "muted")
        self.t_total = label(fmt_money(0), "total")
        tot.addWidget(self.t_taxable)
        tot.addSpacing(16)
        tot.addWidget(self.t_gst)
        tot.addStretch()
        tot.addWidget(label("Invoice total", "h3"))
        tot.addSpacing(10)
        tot.addWidget(self.t_total)
        lines_card.body.addLayout(tot)
        act = QHBoxLayout()
        act.addWidget(button("Clear invoice", "ghost", "trash", self._confirm_clear))
        act.addStretch()
        act.addWidget(button("Save purchase invoice", "primary", "check", self.save_invoice, size="large",
                             shortcut_hint="Ctrl+S"))
        lines_card.body.addLayout(act)
        lay.addWidget(lines_card, 1)
        self._load_medicine_names()
        self._render_lines()
        return w

    def _load_medicine_names(self):
        names = [r["medicine_name"] for r in self.db.query(
            "SELECT medicine_name FROM medicines WHERE status = 'Active' ORDER BY medicine_name")]
        comp = QCompleter(names, self)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setFilterMode(Qt.MatchContains)
        comp.activated.connect(lambda _t: self._medicine_chosen())
        self.l_med.setCompleter(comp)

    def _medicine_chosen(self):
        med = self.db.find_medicine_by_name(self.l_med.text())
        if med:
            self.l_med.setText(med["medicine_name"])
            self.l_gst.setCurrentText(f"{med['gst_rate'] or 0:g}")
            last = self.db.query_one("SELECT * FROM batches WHERE medicine_id = ? ORDER BY id DESC LIMIT 1", (med["id"],))
            if last and not self.l_mrp.value():
                self.l_mrp.setValue(last["mrp"] or 0)
                self.l_rate.setValue(last["purchase_price"] or 0)
            self.new_med_note.hide()
            self.l_sched.setEnabled(False)
        elif self.l_med.text().strip():
            self.new_med_note.set_text(f"<b>{self.l_med.text().strip()}</b> is new — it will be added to your catalogue.")
            self.new_med_note.show()
            self.l_sched.setEnabled(True)
        else:
            self.new_med_note.hide()

    def add_line(self):
        errs = {}
        if not self.l_med.text().strip():
            errs[self.f_med] = "Required"
        if not self.l_batch.text().strip():
            errs[self.f_batch] = "Required"
        if self.l_qty.value() <= 0:
            errs[self.f_qty] = "At least 1"
        if self.l_mrp.value() <= 0:
            errs[self.f_mrp] = "Required"
        if self.l_rate.value() > self.l_mrp.value() > 0:
            errs[self.f_rate] = "Above MRP?"
        for f in (self.f_med, self.f_batch, self.f_qty, self.f_mrp, self.f_rate):
            f.set_error(errs.get(f))
        if errs:
            next(iter(errs)).widget.setFocus()
            return
        med = self.db.find_medicine_by_name(self.l_med.text())
        exp = self.l_exp.date()
        exp_end = QDate(exp.year(), exp.month(), exp.daysInMonth())  # strips print MM/YYYY: last day of month
        self.lines.append({
            "medicine_id": med["id"] if med else None,
            "medicine_name": med["medicine_name"] if med else self.l_med.text().strip(),
            "schedule_type": self.l_sched.currentText(),
            "batch_number": self.l_batch.text().strip(),
            "expiry_date": exp_end.toString("yyyy-MM-dd"),
            "quantity": self.l_qty.value(), "free_quantity": self.l_free.value(),
            "purchase_price": self.l_rate.value(), "mrp": self.l_mrp.value(), "selling_price": 0,
            "gst_rate": float(self.l_gst.currentText()),
        })
        for wdg in (self.l_med, self.l_batch):
            wdg.clear()
        self.l_qty.setValue(0); self.l_free.setValue(0); self.l_rate.setValue(0); self.l_mrp.setValue(0)
        self.new_med_note.hide()
        self._render_lines()
        self.l_med.setFocus()

    def _render_lines(self):
        rows = []
        for l in self.lines:
            taxable = l["quantity"] * l["purchase_price"]
            rows.append([l["medicine_name"] + ("  (new)" if not l["medicine_id"] else ""), l["batch_number"],
                         fmt_date(l["expiry_date"]), str(l["quantity"]), str(l["free_quantity"] or ""),
                         fmt_number(l["purchase_price"]), fmt_number(l["mrp"]), f"{l['gst_rate']:g}",
                         fmt_number(taxable), fmt_number(taxable * l["gst_rate"] / 100), ""])
        self.lines_table.set_rows(rows, aligns={3: RIGHT, 4: RIGHT, 5: RIGHT, 6: RIGHT, 7: RIGHT, 8: RIGHT, 9: RIGHT})
        for i in range(len(self.lines)):
            rm = QPushButton()
            rm.setProperty("variant", "ghost")
            rm.setIcon(icons.icon("x", Colors.TEXT_MUTED, 14))
            rm.setToolTip("Remove line")
            rm.clicked.connect(lambda _=False, idx=i: self._remove_line(idx))
            self.lines_table.setCellWidget(i, 10, rm)
        taxable = round(sum(l["quantity"] * l["purchase_price"] for l in self.lines), 2)
        tax = round(sum(l["quantity"] * l["purchase_price"] * l["gst_rate"] / 100 for l in self.lines), 2)
        self.t_taxable.setText(f"Taxable {fmt_money(taxable)}")
        self.t_gst.setText(f"Input GST {fmt_money(tax)}")
        self.t_total.setText(fmt_money(taxable + tax))

    def _remove_line(self, idx):
        if 0 <= idx < len(self.lines):
            del self.lines[idx]
            self._render_lines()

    def _confirm_clear(self):
        if self.lines and not confirm(self, "Clear this invoice?", f"Remove all {len(self.lines)} line(s)?",
                                      ok_text="Clear", danger=True):
            return
        self._reset()

    def _reset(self):
        self.lines = []
        self.inv_no.clear()
        self.inv_date.setDate(QDate.currentDate())
        self._render_lines()

    def save_invoice(self):
        ok = True
        if not self.supplier.value():
            self.f_supplier.set_error("Choose or add the supplier"); ok = False
        else:
            self.f_supplier.set_error(None)
        if not self.inv_no.text().strip():
            self.f_inv.set_error("Required"); ok = False
        else:
            self.f_inv.set_error(None)
        if not self.lines:
            toast(self, "Add at least one line.", "warning")
            return
        if not ok:
            toast(self, "Please fix the highlighted fields.", "error")
            return
        total = sum(l["quantity"] * l["purchase_price"] * (1 + l["gst_rate"] / 100) for l in self.lines)
        if not confirm(self, "Save purchase invoice?",
                       f"{self.supplier.name()} · invoice {self.inv_no.text().strip()} · {len(self.lines)} line(s) "
                       f"· {fmt_money(total)}.\n\nStock and the supplier's balance will be updated.",
                       ok_text="Save invoice"):
            return
        try:
            r = self.db.record_purchase_invoice(
                supplier_id=self.supplier.value(), invoice_number=self.inv_no.text(),
                invoice_date=self.inv_date.date().toString("yyyy-MM-dd"), lines=self.lines, user_id=CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't save invoice", str(exc))
            return
        toast(self, f"Invoice saved · {len(self.lines)} line(s) · {fmt_money(r['total'])} added to "
                    f"{self.supplier.name()}'s balance", "success", 5000)
        self._reset()
        self._load_medicine_names()

    # ------------------------------------------------------------ register tab
    def _build_register_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        bar = QHBoxLayout()
        self.reg_dates = DateRange("This month")
        self.reg_dates.changed.connect(self.run_register)
        bar.addWidget(self.reg_dates)
        bar.addStretch()
        self.cancel_btn = button("Cancel invoice", "ghost", "x", self.cancel_purchase,
                                 tooltip="Reverse a purchase entered by mistake (removes its stock, posts a debit note)")
        self.cancel_btn.setEnabled(False)
        bar.addWidget(self.cancel_btn)
        bar.addWidget(button("Export CSV", None, "download",
                             lambda: export_table_csv(self, self.reg_table, "purchase_register.csv")))
        lay.addLayout(bar)
        self.reg_summary = label("", "muted")
        lay.addWidget(self.reg_summary)
        self.reg_table = DataTable(["Invoice date", "Supplier", "Invoice no.", "Lines", "Taxable", "GST", "Total", "Status"],
                                   stretch_col=1, empty_text="No purchase invoices in this period.")
        self.reg_table.fit_columns({0: 110, 2: 130, 3: 60, 4: 110, 5: 100, 6: 110, 7: 110})
        self.reg_table.itemSelectionChanged.connect(self._show_lines)
        lay.addWidget(self.reg_table, 2)
        lay.addWidget(label("LINES OF THE SELECTED INVOICE", "overline"))
        self.reg_lines = DataTable(["Medicine", "Batch", "Expiry", "Qty", "Free", "Rate", "GST %"], stretch_col=0,
                                   sortable=False, row_height=32, empty_text="Select an invoice above.")
        self.reg_lines.fit_columns({1: 100, 2: 100, 3: 60, 4: 60, 5: 90, 6: 60})
        lay.addWidget(self.reg_lines, 1)
        return w

    def run_register(self):
        rows = self.db.purchase_register(*self.reg_dates.range())
        self.reg_table.set_rows(
            [[fmt_date(r["invoice_date"] or r["created_at"]), r["supplier_name"], r["invoice_number"] or "-",
              str(r["lines"]), fmt_number(r["taxable"]), fmt_number(r["tax"]), fmt_number(r["total_amount"]),
              "Cancelled" if r["cancelled"] else "Active"] for r in rows],
            keys=[r["id"] for r in rows],
            statuses=[{7: "danger" if r["cancelled"] else "success"} for r in rows],
            sort_values=[{0: r["invoice_date"] or r["created_at"], 4: r["taxable"], 5: r["tax"], 6: r["total_amount"]}
                         for r in rows],
            aligns={3: RIGHT, 4: RIGHT, 5: RIGHT, 6: RIGHT})
        live = [r for r in rows if not r["cancelled"]]
        self._reg_rows = {r["id"]: r for r in rows}
        self.reg_summary.setText(f"{len(live)} invoice(s) · purchases {fmt_money(sum(r['total_amount'] or 0 for r in live))}"
                                 f" · input GST {fmt_money(sum(r['tax'] or 0 for r in live))}"
                                 + (f" · {len(rows) - len(live)} cancelled (not counted)" if len(rows) > len(live) else ""))
        self.reg_lines.set_rows([])
        self.cancel_btn.setEnabled(False)

    def _show_lines(self):
        pid = self.reg_table.selected_key()
        if not pid:
            return
        p = getattr(self, "_reg_rows", {}).get(pid)
        self.cancel_btn.setEnabled(bool(p) and not p["cancelled"] and CurrentUser.can_any("purchase_entry"))
        if p and p["cancelled"]:
            self.reg_summary.setText(f"Invoice {p['invoice_number']} was cancelled: {p['cancel_reason'] or ''}")
        lines = self.db.purchase_lines(pid)
        self.reg_lines.set_rows([[l["medicine_name"], l["batch_number"] or "-", fmt_date(l["expiry_date"]),
                                  str(l["quantity"]), str(l["free_quantity"] or ""), fmt_number(l["purchase_price"]),
                                  f"{l['gst_rate']:g}"] for l in lines], aligns={3: RIGHT, 4: RIGHT, 5: RIGHT, 6: RIGHT})

    def cancel_purchase(self):
        from PySide6.QtWidgets import QInputDialog
        pid = self.reg_table.selected_key()
        p = getattr(self, "_reg_rows", {}).get(pid)
        if not p:
            return
        reason, ok = QInputDialog.getText(
            self, "Cancel purchase invoice",
            f"Cancel invoice {p['invoice_number']} from {p['supplier_name']} ({fmt_money(p['total_amount'])})?\n\n"
            "Its stock is removed and a debit note is posted to the supplier. Use this only for an invoice "
            "entered by mistake.\n\nReason:")
        if not ok:
            return
        try:
            self.db.cancel_purchase(pid, reason, CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Can't cancel this invoice", str(exc))
            return
        toast(self, f"Invoice {p['invoice_number']} cancelled")
        self.run_register()

    # ------------------------------------------------------------ return tab
    def _build_return_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(Callout("info", "Get credit for expired stock",
                              "Pick the supplier, set how many units of each batch you're sending back, and save. "
                              "Stock goes down and a debit note for the value at purchase rate reduces what you owe them."))
        bar = QHBoxLayout()
        self.ret_supplier = SupplierPicker(self.db, self)
        self.ret_supplier.combo.currentIndexChanged.connect(lambda _i: self._load_returnable())
        self.ret_expired = QCheckBox("Expired batches only")
        self.ret_expired.setChecked(True)
        self.ret_expired.toggled.connect(lambda _c: self._load_returnable())
        bar.addWidget(label("Supplier", "field"))
        bar.addWidget(self.ret_supplier, 1)
        bar.addSpacing(12)
        bar.addWidget(self.ret_expired)
        bar.addStretch()
        lay.addLayout(bar)
        self.ret_table = DataTable(["Medicine", "Batch", "Expiry", "In stock", "Purchase rate", "Return qty", "Value"],
                                   stretch_col=0, sortable=False, row_height=42,
                                   empty_text="Choose a supplier to see their batches you can return.")
        self.ret_table.fit_columns({1: 100, 2: 110, 3: 80, 4: 110, 5: 100, 6: 100})
        self.ret_table.setSelectionMode(QAbstractItemView.NoSelection)
        lay.addWidget(self.ret_table, 1)
        self.ret_notes = QLineEdit()
        self.ret_notes.setPlaceholderText("Debit note / reference (optional)")
        self.ret_total = label(fmt_money(0), "total")
        lay.addLayout(hbox(self.ret_notes, 16, label("Debit note value", "h3"), self.ret_total, 16,
                           button("Return to supplier", "danger-solid", "returns", self.save_return, size="large")))
        self._ret_rows = []
        return w

    def _load_returnable(self):
        name = self.ret_supplier.name()
        if not name:
            self._ret_rows = []
            self.ret_table.set_rows([])
            self.ret_total.setText(fmt_money(0))
            return
        rows = self.db.returnable_batches(name, expired_only=self.ret_expired.isChecked())
        self._ret_rows = rows
        self.ret_table.set_empty_text(f"No {'expired ' if self.ret_expired.isChecked() else ''}stock from {name}.")
        self.ret_table.set_rows([[r["medicine_name"], r["batch_number"] or "-", fmt_date(r["expiry_date"]),
                                  str(r["quantity"]), fmt_number(r["purchase_price"]), "", fmt_number(0)] for r in rows],
                                aligns={3: RIGHT, 4: RIGHT, 6: RIGHT},
                                colors=[{2: Colors.DANGER} if r["expiry_date"] < self.db._today() else {} for r in rows])
        for i, r in enumerate(rows):
            spin = QSpinBox()
            spin.setRange(0, r["quantity"])
            spin.setAlignment(Qt.AlignRight)
            if r["expiry_date"] < self.db._today():
                spin.setValue(r["quantity"])
            spin.valueChanged.connect(self._ret_recalc)
            self.ret_table.setCellWidget(i, 5, spin)
        self._ret_recalc()

    def _ret_recalc(self):
        total = 0.0
        for i, r in enumerate(self._ret_rows):
            spin = self.ret_table.cellWidget(i, 5)
            v = (spin.value() if spin else 0) * (r["purchase_price"] or 0)
            item = self.ret_table.item(i, 6)
            if item:
                item.setText(fmt_number(v))
            total += v
        self.ret_total.setText(fmt_money(total))
        return round(total, 2)

    def save_return(self):
        sid = self.ret_supplier.value()
        items = []
        for i, r in enumerate(self._ret_rows):
            spin = self.ret_table.cellWidget(i, 5)
            if spin and spin.value() > 0:
                items.append({"batch_id": r["id"], "quantity": spin.value()})
        if not sid or not items:
            toast(self, "Choose a supplier and set at least one return quantity.", "warning")
            return
        total = self._ret_recalc()
        if not confirm(self, "Return stock to supplier?",
                       f"Remove {sum(i['quantity'] for i in items)} unit(s) from stock and post a debit note of "
                       f"{fmt_money(total)} to {self.ret_supplier.name()}?", ok_text="Return stock", danger=True):
            return
        try:
            self.db.return_to_supplier(sid, items, self.ret_notes.text().strip(), CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't return stock", str(exc))
            return
        toast(self, f"Returned · debit note {fmt_money(total)} posted to {self.ret_supplier.name()}")
        self.ret_notes.clear()
        self._load_returnable()

"""
billing_widget.py - Point-of-sale screen.

Layout: search + results and the bill on the left; customer, prescription
and payment on the right. Built to be driven from the keyboard at a busy
counter: F2 search, arrow keys + Enter to add, +/- for quantity, F8 to
payment, Ctrl+S (or F10) to save.

Fixes in this rework (each was a real wrong behaviour before):
  - Quantity and discount are editable per line (before, the only way to
    sell 10 strips was to double-click the result 10 times, and typing in
    the table's Qty cell silently did nothing).
  - When the earliest-expiry batch runs out, adding more moves on to the
    next batch (FIFO) instead of refusing with "insufficient stock".
  - Credit sales: "Amount paid" was auto-filled with the full total, so
    every credit sale was saved as Partial/fully paid and never showed up
    under pending credit. It now defaults to 0 for Credit and a customer
    name is required so the balance can be tracked.
  - Amount received above the total shows the change to return; below the
    total marks the bill Partial (and asks for a customer name).
  - The customer row is saved inside the same transaction as the sale, so
    a failed sale no longer leaves a stray customer record. Repeat
    customers are matched by mobile number instead of duplicated.
  - "Split" payment was removed: it was recorded exactly like Cash.
  - Settings > "GST calculation enabled" is honoured (it was ignored).
  - The save button said "F8 / Ctrl+S" but F8 never saved. F8 now moves
    to payment, Ctrl+S / F10 save, as documented in the shortcuts list.
"""
from pathlib import Path
from datetime import datetime

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QSpinBox, QDoubleSpinBox,
    QMessageBox, QDialog, QDialogButtonBox, QPushButton, QSizePolicy, QFrame, QHeaderView,
    QAbstractItemView, QGridLayout,
)
from PySide6.QtCore import Qt, QTimer, QSize, QUrl, QEvent
from PySide6.QtGui import QDesktopServices, QKeySequence

from db import Database
from auth import CurrentUser
from utils.gst_engine import LineItemCalc, summarize_invoice
from utils.invoice_pdf import generate_a4_invoice, generate_thermal_receipt
from ui.theme import Colors
from ui import icons
from ui.customers_widget import whatsapp_url
from utils.i18n import tr
from ui.bill_tools import BillFinderDialog, export_invoice, print_invoice_file, pick_rx_images, bill_text
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, SearchBox, SegmentedControl, Badge, Callout,
    label, button, hbox, divider, toast, confirm, fmt_money, fmt_number, fmt_date, kbd, RIGHT,
    fmt_datetime_short,
)
from PySide6.QtWidgets import QCheckBox, QListWidget, QListWidgetItem, QCompleter


class SubstituteDialog(QDialog):
    """Same-salt alternatives for a medicine with no sellable stock (R6)."""

    def __init__(self, parent, med, subs):
        super().__init__(parent)
        self.choice = None
        self.setWindowTitle("Out of stock \u2014 substitutes")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        lay.addWidget(label(f"{med['medicine_name']} is out of stock", "h2"))
        lay.addWidget(label(f"In stock with the same salt ({med['generic_name']}). Confirm the substitute with the "
                            f"customer or prescriber before billing.", "muted", wrap=True))
        self.table = DataTable(["Medicine", "In stock", "Price", "Next expiry"], stretch_col=0, sortable=False,
                               row_height=36, min_stretch=160)
        self.table.fit_columns({1: 80, 2: 90, 3: 110})
        self.table.set_rows([[x["medicine_name"], str(x["stock"]), fmt_money(x["price"] or 0), fmt_date(x["next_expiry"])]
                             for x in subs], keys=[x["id"] for x in subs], aligns={1: RIGHT, 2: RIGHT})
        self.table.setFixedHeight(min(320, 46 + 36 * len(subs)))
        self.table.activated_row.connect(self._pick)
        lay.addWidget(self.table)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add selected")
        bb.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        bb.accepted.connect(lambda: self._pick(self.table.currentRow()))
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.table.setFocus()
        self.table.selectRow(0)

    def _pick(self, row):
        if row is not None and row >= 0:
            self.choice = self.table.key_at(row)
            self.accept()


class HeldBillsDialog(QDialog):
    """Held bills come from the database, so they survive a restart."""

    def __init__(self, parent, held):
        super().__init__(parent)
        self.choice = None
        self.discard = False
        self.setWindowTitle("Held bills")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.addWidget(label("Resume a held bill", "h2"))
        self.table = DataTable(["Held at", "Customer", "Lines", "Total", "By"], stretch_col=1, sortable=False,
                               row_height=36, min_stretch=120)
        self.table.fit_columns({0: 130, 2: 56, 3: 96, 4: 90})
        self.table.set_rows([[fmt_datetime_short(h["created_at"]), h["customer"] or "Walk-in", str(h["lines"]),
                              fmt_money(h["total"]), h["username"] or "-"] for h in held],
                            keys=[h["id"] for h in held], aligns={2: RIGHT, 3: RIGHT})
        self.table.activated_row.connect(self._pick)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(button("Discard selected", "danger", "trash", self._discard))
        row.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Resume")
        bb.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        bb.accepted.connect(lambda: self._pick(self.table.currentRow()))
        bb.rejected.connect(self.reject)
        row.addWidget(bb)
        lay.addLayout(row)
        self.table.setFocus()
        self.table.selectRow(0)

    def _pick(self, row):
        if row is not None and row >= 0:
            self.choice = self.table.key_at(row)
            self.accept()

    def _discard(self):
        row = self.table.currentRow()
        if row >= 0:
            self.discard = True
            self._pick(row)


PAYMENT_METHODS = ["Cash", "UPI", "Card", "Credit"]
SCHEDULE_TONES = {"Schedule H": "warning", "Schedule H1": "danger", "Schedule X": "recalled",
                  "Schedule G": "info", "OTC": "success"}


class _CartTable(DataTable):
    """Bill lines. +/- change quantity, Delete removes the line."""

    def __init__(self, owner):
        super().__init__(["#", "Medicine · batch · expiry", "Qty", "Rate", "Disc %", "Amount", ""],
                         stretch_col=1, sortable=False, row_height=50,
                         empty_text="No items yet.\nSearch for a medicine above (F2) and press Enter to add it.")
        self.owner = owner
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.fit_columns({0: 34, 2: 86, 3: 82, 4: 86, 5: 100, 6: 40})
        for col in (0, 2, 4, 6):
            self.horizontalHeader().setSectionResizeMode(col, QHeaderView.Fixed)

    def keyPressEvent(self, event):
        row = self.currentRow()
        if row >= 0:
            if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
                self.owner.change_qty(row, +1)
                return
            if event.key() in (Qt.Key_Minus, Qt.Key_Underscore):
                self.owner.change_qty(row, -1)
                return
            if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
                self.owner.remove_line(row)
                return
        super().keyPressEvent(event)


class _ResultsTable(DataTable):
    def __init__(self, owner):
        super().__init__(["Medicine", "In stock", "Price", "Next expiry", "Schedule"],
                         stretch_col=0, sortable=False, row_height=36,
                         empty_text="Type at least 2 letters of a brand, generic name, alias, batch or barcode.")
        self.owner = owner
        self.fit_columns({1: 84, 2: 90, 3: 110, 4: 110})

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Up and self.currentRow() <= 0:
            self.owner.search_input.setFocus()
            return
        if event.key() == Qt.Key_Escape:
            self.owner.search_input.setFocus()
            self.owner.search_input.selectAll()
            return
        if event.text() and event.text().isprintable() and not event.modifiers() & Qt.ControlModifier:
            # typing while the list has focus continues the search
            self.owner.search_input.setFocus()
            self.owner.search_input.insert(event.text())
            return
        super().keyPressEvent(event)


class BillingWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.cart_items = []
        self.last_invoice_path = None
        self._result_rows = []
        # Held (parked) bills are saved in the database (held_bills), so they
        # survive the app closing or crashing.
        self._last_share = None  # (mobile, text) of the last saved bill

        page = Page(tr("Billing"), tr("New bill"))
        self.page = page
        self.hold_btn = page.add_action(button(tr("Hold bill"), None, "clock", lambda: self.handle_shortcut("hold"),
                                               shortcut_hint="F6", tooltip="Park this bill and serve the next customer"))
        self.resume_btn = page.add_action(button(tr("Held bills"), None, "billing", lambda: self.handle_shortcut("resume"),
                                                 shortcut_hint="F7"))
        self.share_btn = page.add_action(button(tr("WhatsApp last bill"), None, "download", self.share_last_bill,
                                                tooltip="Send the last saved bill to the customer's WhatsApp"))
        self.share_btn.setEnabled(False)
        page.add_action(button(tr("Find bill"), None, "search_doc", lambda: self.handle_shortcut("find_bill"),
                               shortcut_hint="F9", tooltip="Find, reprint or share any earlier bill"))
        page.add_action(button(tr("Print last invoice"), None, "printer", lambda: self.print_last_invoice(),
                               shortcut_hint="Ctrl+P"))
        page.add_action(button(tr("New bill"), None, "plus", lambda: self.handle_shortcut("new_bill"),
                               shortcut_hint="F4"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        columns = QHBoxLayout()
        columns.setSpacing(16)
        page.body.addLayout(columns, 1)

        # ---------------- left: search + bill ----------------
        left = QVBoxLayout()
        left.setSpacing(16)
        columns.addLayout(left, 1)

        search_card = Card()
        self.search_input = SearchBox("Search medicine — brand, generic, alias, batch or barcode   (F2)", large=True)
        self.search_input.textChanged.connect(self._schedule_search)
        self.search_input.returnPressed.connect(self._add_current_result)
        self.search_input.installEventFilter(self)
        search_card.body.addWidget(self.search_input)
        self.results = _ResultsTable(self)
        self.results.setMinimumHeight(150)
        self.results.setMaximumHeight(210)
        self.results.activated_row.connect(self._add_result_row)
        search_card.body.addWidget(self.results)
        hint = QLabel(f"{kbd('↓')} to pick a result · {kbd('Enter')} adds it · "
                      f"repeat to add more (moves to the next batch automatically)")
        hint.setTextFormat(Qt.RichText)
        hint.setProperty("role", "caption")
        search_card.body.addWidget(hint)
        left.addWidget(search_card)

        bill_card = Card(tr("Bill items"), icon_name="billing")
        self.items_badge = Badge("0 items", "neutral")
        bill_card.add_action(self.items_badge)
        bill_card.add_action(button(tr("Clear bill"), "ghost", "trash", self._confirm_clear, size="small",
                                    shortcut_hint="Esc"))
        self.cart_table = _CartTable(self)
        bill_card.body.addWidget(self.cart_table, 1)
        cart_hint = QLabel(f"{kbd('+')} / {kbd('−')} change quantity of the selected line · "
                           f"{kbd('Delete')} removes it")
        cart_hint.setTextFormat(Qt.RichText)
        cart_hint.setProperty("role", "caption")
        bill_card.body.addWidget(cart_hint)
        left.addWidget(bill_card, 1)

        # ---------------- right: customer + payment ----------------
        from PySide6.QtWidgets import QScrollArea
        right_wrap = QWidget()
        right_wrap.setObjectName("PageScrollBody")
        right = QVBoxLayout(right_wrap)
        right.setContentsMargins(0, 0, 6, 0)
        right.setSpacing(16)
        right_scroll = QScrollArea()
        right_scroll.setObjectName("PageScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right_scroll.setWidget(right_wrap)
        # The save button is pinned under the scrolling panel so the main
        # action is always visible, whatever the screen height.
        right_col = QWidget()
        right_col.setFixedWidth(372)
        rc = QVBoxLayout(right_col)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.setSpacing(10)
        rc.addWidget(right_scroll, 1)
        self._right_col_layout = rc
        columns.addWidget(right_col)

        cust = Card(tr("Customer & prescription"), icon_name="users")
        self.cust_name = QLineEdit(); self.cust_name.setPlaceholderText("Walk-in customer")
        self.cust_mobile = QLineEdit(); self.cust_mobile.setPlaceholderText("10-digit mobile")
        self.cust_mobile.setMaxLength(15)
        self.cust_mobile.editingFinished.connect(self._lookup_customer_by_mobile)
        self.doctor_name = QLineEdit(); self.doctor_name.setPlaceholderText("Dr. name")
        self._doctor_completer = QCompleter([], self)
        self._doctor_completer.setCaseSensitivity(Qt.CaseInsensitive)
        self._doctor_completer.setFilterMode(Qt.MatchContains)
        self.doctor_name.setCompleter(self._doctor_completer)
        self.prescription_no = QLineEdit(); self.prescription_no.setPlaceholderText("Rx number")
        grid = FormGrid(2, 10, 8)
        grid.add(Field(tr("Mobile"), self.cust_mobile))
        grid.add(Field(tr("Customer name"), self.cust_name))
        grid.add(Field(tr("Doctor"), self.doctor_name))
        self.rx_field = Field(tr("Prescription no."), self.prescription_no)
        grid.add(self.rx_field)
        cust.body.addLayout(grid)
        self.rx_callout = Callout("warning", None, "Prescription-only medicine on this bill \u2014 enter the Rx number.")
        self.rx_callout.hide()
        cust.body.addWidget(self.rx_callout)
        self.cust_info = label("", "caption", wrap=True)
        self.cust_info.setMinimumWidth(10)
        self.cust_info.setTextFormat(Qt.RichText)
        self.cust_info.hide()
        cust.body.addWidget(self.cust_info)
        rx_row = QHBoxLayout()
        self.rx_photo_btn = button(tr("Attach Rx photo"), "ghost", "camera", self._attach_rx, size="small",
                                   tooltip="Scan or photograph the prescription; it's saved with the bill")
        rx_row.addWidget(self.rx_photo_btn)
        self.rx_photo_lbl = label("", "caption")
        self.rx_photo_lbl.setMinimumWidth(10)
        from PySide6.QtWidgets import QSizePolicy as _SP
        self.rx_photo_lbl.setSizePolicy(_SP.Ignored, _SP.Preferred)
        rx_row.addWidget(self.rx_photo_lbl, 1)
        cust.body.addLayout(rx_row)
        self._pending_rx = []
        self.wa_check = QCheckBox(tr("Send bill on WhatsApp after saving"))
        self.wa_check.setToolTip("Opens WhatsApp with the bill details for the mobile number above")
        cust.body.addWidget(self.wa_check)
        right.addWidget(cust)

        pay = Card(tr("Payment"), icon_name="rupee")
        totals = QGridLayout()
        totals.setHorizontalSpacing(8)
        totals.setVerticalSpacing(5)
        self._total_labels = {}
        for i, (key, text) in enumerate((("subtotal", "Taxable value"), ("discount", "Discount"),
                                         ("cgst", "CGST"), ("sgst", "SGST"), ("round_off", "Round off"),
                                         ("points", "Paid with points"))):
            totals.addWidget(label(tr(text), "muted"), i, 0)
            val = label("", None)
            val.setAlignment(Qt.AlignRight)
            totals.addWidget(val, i, 1)
            self._total_labels[key] = val
            self._total_labels[key + "_caption"] = totals.itemAtPosition(i, 0).widget()
        pay.body.addLayout(totals)
        pay.body.addWidget(divider())
        grand_row = QHBoxLayout()
        grand_row.addWidget(label(tr("Total"), "h3"))
        grand_row.addStretch()
        self.lbl_grand = label(fmt_money(0), "total")
        grand_row.addWidget(self.lbl_grand)
        pay.body.addLayout(grand_row)

        self.points_input = QSpinBox()
        self.points_input.setRange(0, 0)
        self.points_input.setSuffix(" points")
        self.points_input.setAlignment(Qt.AlignRight)
        self.points_input.valueChanged.connect(lambda _v: self._update_summary())
        self.points_field = Field(tr("Use loyalty points"), self.points_input)
        self.points_field.hide()
        pay.body.addWidget(self.points_field)

        self.payment_method = SegmentedControl(PAYMENT_METHODS, "Cash")
        self.payment_method.changed.connect(self._on_payment_method)
        pay.body.addWidget(self.payment_method)

        self.amount_paid_input = QDoubleSpinBox()
        self.amount_paid_input.setRange(0, 10_000_000)
        self.amount_paid_input.setDecimals(2)
        self.amount_paid_input.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.amount_paid_input.setSpecialValueText("")
        self.amount_paid_input.valueChanged.connect(self._update_change)
        self.amount_field = Field(tr("Amount received"), self.amount_paid_input,
                                  hint="Leave empty if the customer paid the exact total.")
        pay.body.addWidget(self.amount_field)
        self.change_label = label("", "h3")

        self.save_btn = button(tr("Save bill && create invoice"), "success", "check", self.checkout,
                               size="large", shortcut_hint="Ctrl+S / F10")
        right.addWidget(pay)
        self._right_col_layout.addWidget(self.change_label)
        self._right_col_layout.addWidget(self.save_btn)
        right.addStretch()

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._run_search)

        self._render_cart()
        self.results.set_rows([])
        self._update_held_button()

    # ------------------------------------------------------------ shortcuts
    def handle_shortcut(self, name):
        if name == "search":
            self.search_input.setFocus()
            self.search_input.selectAll()
        elif name == "payment":
            self.amount_paid_input.setFocus()
            self.amount_paid_input.selectAll()
        elif name == "save":
            self.checkout()
        elif name == "print":
            self.print_last_invoice()
        elif name == "escape":
            if self.search_input.text():
                self.search_input.clear()
                self.search_input.setFocus()
            elif self.cart_items:
                self._confirm_clear()
        elif name == "hold":
            self.hold_bill()
        elif name == "resume":
            self.resume_bill()
        elif name == "find_bill":
            dlg = BillFinderDialog(self, self.db)
            dlg.exec()
        elif name == "new_bill":
            if self.cart_items and not confirm(self, "Start a new bill?",
                                               "The current bill hasn't been saved. Discard it?",
                                               ok_text="Discard", danger=True):
                return
            self.reset_bill()
            self.search_input.setFocus()

    def on_shown(self):
        self.search_input.setFocus()

    def refresh(self):
        self._update_header()
        try:
            self._doctor_completer.model().setStringList([d["name"] for d in self.db.doctors()])
        except Exception:
            pass
        if self.search_input.text().strip():
            self._run_search()

    def eventFilter(self, obj, event):
        if obj is self.search_input and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Down and self.results.rowCount():
                self.results.setFocus()
                self.results.selectRow(0)
                return True
        return super().eventFilter(obj, event)

    def _update_header(self):
        try:
            nxt = self.db.next_invoice_number()
        except Exception:
            nxt = ""
        self.page.header.subtitle_label.setText(f"New bill · next invoice {nxt}" if nxt else "New bill")
        self.page.header.subtitle_label.setVisible(True)

    # ------------------------------------------------------------ search
    def _schedule_search(self, _text):
        self._search_timer.start()

    def _run_search(self):
        text = self.search_input.text().strip()
        if len(text) < 2 and not text.isdigit():
            self._result_rows = []
            self.results.set_empty_text("Type at least 2 letters of a brand, generic name, alias, batch or barcode.")
            self.results.set_rows([])
            return
        rows = self.db.search_medicines(text)
        display, keys, statuses, colors = [], [], [], []
        self._result_rows = []
        for r in rows:
            summary = self.db.medicine_stock_summary(r["id"])
            qty = summary["sellable_qty"]
            name = r["medicine_name"]
            if r["generic_name"] and r["generic_name"].lower() != name.lower():
                name += f"  ·  {r['generic_name']}"
            schedule = r["schedule_type"] or "OTC"
            display.append([
                name, str(qty) if qty else "Out of stock",
                fmt_money(summary["price"]) if summary["price"] is not None else "-",
                fmt_date(summary["next_expiry"]) if summary["next_expiry"] else "-",
                schedule,
            ])
            keys.append(r["id"])
            statuses.append({4: SCHEDULE_TONES.get(schedule, "neutral")})
            colors.append({1: Colors.DANGER} if qty <= 0 else {})
            self._result_rows.append(r)
        self.results.set_empty_text(f"No medicine matches “{text}”. "
                                    f"Check the spelling, or add it in Stock Entry.")
        self.results.set_rows(display, keys=keys, statuses=statuses, colors=colors,
                              aligns={1: RIGHT, 2: RIGHT})
        if display:
            self.results.selectRow(0)

    def _add_current_result(self):
        code = self.search_input.text().strip()
        if code and len(code) >= 6 and code.replace("-", "").isalnum() and any(c.isdigit() for c in code):
            med = self.db.find_by_barcode(code)
            if med:  # barcode scanner: exact code + Enter adds straight away
                self._search_timer.stop()
                if self.add_medicine(med["id"]):
                    self.search_input.clear()
                    self.search_input.setFocus()
                return
        if self._search_timer.isActive():
            self._search_timer.stop()
            self._run_search()
        row = self.results.currentRow()
        if row < 0 and self.results.rowCount():
            row = 0
        if row >= 0:
            self._add_result_row(row)

    def _add_result_row(self, row):
        medicine_id = self.results.key_at(row)
        if medicine_id is None:
            return
        if self.add_medicine(medicine_id):
            self.search_input.clear()
            self.search_input.setFocus()

    # ------------------------------------------------------------ cart
    def _in_cart_qty(self, batch_id):
        return sum(l["qty"] for l in self.cart_items if l["batch_id"] == batch_id)

    def add_medicine(self, medicine_id, qty=1):
        """Adds qty units using FIFO across batches. Returns True if added."""
        med = self.db.get_medicine(medicine_id)
        if med is None:
            return False
        batches = self.db.available_batches_for_medicine(medicine_id)
        if not batches:
            subs = self.db.substitutes(medicine_id)
            if subs:
                dlg = SubstituteDialog(self, med, subs)
                if dlg.exec() == QDialog.Accepted and dlg.choice:
                    return self.add_medicine(dlg.choice, qty)
                return False
            QMessageBox.warning(self, "Out of stock",
                                f"{med['medicine_name']} has no sellable stock (none in stock, or every "
                                f"batch is expired or recalled), and nothing else in stock has the same salt.")
            return False
        gst_rate = (med["gst_rate"] or 0) if self.db.gst_enabled() else 0.0
        remaining = qty
        for b in batches:
            free = b["quantity"] - self._in_cart_qty(b["id"])
            if free <= 0:
                continue
            take = min(free, remaining)
            line = next((l for l in self.cart_items if l["batch_id"] == b["id"]), None)
            if line:
                line["qty"] += take
            else:
                self.cart_items.append({
                    "medicine_id": medicine_id,
                    "medicine_name": med["medicine_name"],
                    "hsn_code": med["hsn_code"],
                    "batch_id": b["id"],
                    "batch_number": b["batch_number"],
                    "expiry_date": b["expiry_date"],
                    "qty": take,
                    "rate": b["selling_price"] or b["mrp"] or 0,
                    "gst_rate": gst_rate,
                    "discount_pct": med["discount_allowed"] or 0,
                    "available_qty": b["quantity"],
                    "schedule_type": med["schedule_type"] or "OTC",
                })
            remaining -= take
            if remaining <= 0:
                break
        if remaining == qty:
            total = sum(b["quantity"] for b in batches)
            QMessageBox.warning(self, "No more stock",
                                f"All {total} sellable units of {med['medicine_name']} are already on this bill.")
            return False
        self._render_cart(select_batch=self.cart_items[-1]["batch_id"] if self.cart_items else None)
        return True

    def change_qty(self, row, delta):
        if not (0 <= row < len(self.cart_items)):
            return
        line = self.cart_items[row]
        new = line["qty"] + delta
        if new <= 0:
            self.remove_line(row)
            return
        if new > line["available_qty"]:
            # this batch is exhausted -- continue with the next batch
            self.add_medicine(line["medicine_id"], 1)
            return
        line["qty"] = new
        spin = self.cart_table.cellWidget(row, 2)
        if spin:
            spin.blockSignals(True)
            spin.setValue(new)
            spin.blockSignals(False)
        self._refresh_line(row)

    def remove_line(self, row):
        if 0 <= row < len(self.cart_items):
            del self.cart_items[row]
            self._render_cart()
            if self.cart_items:
                self.cart_table.selectRow(min(row, len(self.cart_items) - 1))

    def clear_cart(self):
        self.cart_items = []
        self._render_cart()

    def _confirm_clear(self):
        if not self.cart_items:
            return
        if confirm(self, "Clear this bill?", f"Remove all {len(self.cart_items)} line(s) from the bill?",
                   ok_text="Clear bill", danger=True):
            self.clear_cart()
            self.search_input.setFocus()

    def reset_bill(self):
        self.clear_cart()
        for w in (self.cust_name, self.cust_mobile, self.doctor_name, self.prescription_no):
            w.clear()
        self.payment_method.set_value("Cash")
        self._on_payment_method("Cash")
        self.search_input.clear()
        self.wa_check.setChecked(False)
        self._pending_rx = []
        self.rx_photo_lbl.setText("")
        self.cust_info.hide()
        self._customer_points = 0
        self.points_input.setRange(0, 0)
        self.points_field.hide()
        self._update_header()

    def _calc_line(self, line):
        return LineItemCalc(quantity=line["qty"], rate=line["rate"], gst_rate=line["gst_rate"],
                            discount_pct=line["discount_pct"])

    def _render_cart(self, select_batch=None):
        t = self.cart_table
        rows = []
        for i, line in enumerate(self.cart_items):
            rows.append([str(i + 1), "", "", fmt_number(line["rate"]), "", "", ""])
        t.set_rows(rows, aligns={0: Qt.AlignHCenter, 3: RIGHT, 5: RIGHT})
        for i, line in enumerate(self.cart_items):
            restricted = line["schedule_type"] in self.db.RESTRICTED_SCHEDULES
            name = line["medicine_name"].replace("&", "&amp;").replace("<", "&lt;")
            tag = (f" <span style='color:{Colors.DANGER_DARK}; font-size:11px; font-weight:700;'>"
                   f"· {line['schedule_type']}</span>") if restricted else ""
            cell = QLabel(f"<div style='font-weight:600;'>{name}{tag}</div>"
                          f"<div style='color:{Colors.TEXT_MUTED}; font-size:11px;'>Batch {line['batch_number'] or '-'}"
                          f" · Exp {fmt_date(line['expiry_date'])}</div>")
            cell.setTextFormat(Qt.RichText)
            cell.setContentsMargins(8, 0, 4, 0)
            cell.setAttribute(Qt.WA_TransparentForMouseEvents)
            cell.setToolTip(f"GST {line['gst_rate']:g}% · {line['available_qty']} in this batch"
                            + (" · prescription required" if restricted else ""))
            t.setCellWidget(i, 1, cell)
            qty = QSpinBox()
            qty.setRange(1, max(1, line["available_qty"]))
            qty.setValue(line["qty"])
            qty.setAlignment(Qt.AlignRight)
            qty.setToolTip(f"{line['available_qty']} in this batch")
            qty.valueChanged.connect(lambda v, b=line["batch_id"]: self._set_qty(b, v))
            t.setCellWidget(i, 2, qty)
            disc = QDoubleSpinBox()
            disc.setRange(0, self.db.max_discount_for(CurrentUser.role()))
            disc.setToolTip("Line discount" if disc.maximum() >= 100 else f"Your discount limit is {disc.maximum():g}%")
            disc.setDecimals(1)
            disc.setSuffix("%")
            disc.setValue(line["discount_pct"])
            disc.setAlignment(Qt.AlignRight)
            disc.valueChanged.connect(lambda v, b=line["batch_id"]: self._set_disc(b, v))
            t.setCellWidget(i, 4, disc)
            rm = QPushButton()
            rm.setProperty("variant", "ghost")
            rm.setIcon(icons.icon("x", Colors.TEXT_MUTED, 14))
            rm.setToolTip("Remove line (Delete)")
            rm.setCursor(Qt.PointingHandCursor)
            rm.setFocusPolicy(Qt.NoFocus)
            rm.clicked.connect(lambda _=False, b=line["batch_id"]: self._remove_batch(b))
            t.setCellWidget(i, 6, rm)
            self._refresh_line(i, update_summary=False)
        if select_batch is not None:
            for i, line in enumerate(self.cart_items):
                if line["batch_id"] == select_batch:
                    t.selectRow(i)
        n = len(self.cart_items)
        units = sum(l["qty"] for l in self.cart_items)
        self.items_badge.set(f"{n} line{'s' if n != 1 else ''} · {units} unit{'s' if units != 1 else ''}",
                             "primary" if n else "neutral")
        self._update_summary()

    def _index_of_batch(self, batch_id):
        for i, l in enumerate(self.cart_items):
            if l["batch_id"] == batch_id:
                return i
        return -1

    def _set_qty(self, batch_id, value):
        i = self._index_of_batch(batch_id)
        if i >= 0:
            self.cart_items[i]["qty"] = value
            self._refresh_line(i)

    def _set_disc(self, batch_id, value):
        i = self._index_of_batch(batch_id)
        if i >= 0:
            self.cart_items[i]["discount_pct"] = value
            self._refresh_line(i)

    def _remove_batch(self, batch_id):
        i = self._index_of_batch(batch_id)
        if i >= 0:
            self.remove_line(i)

    def _refresh_line(self, row, update_summary=True):
        calc = self._calc_line(self.cart_items[row])
        item = self.cart_table.item(row, 5)
        if item:
            item.setText(fmt_number(calc.total))
        if update_summary:
            n = len(self.cart_items)
            units = sum(l["qty"] for l in self.cart_items)
            self.items_badge.set(f"{n} line{'s' if n != 1 else ''} · {units} unit{'s' if units != 1 else ''}",
                                 "primary" if n else "neutral")
            self._update_summary()

    def _totals(self):
        return self.db.bill_totals(self.cart_items)

    def _points_value(self, points):
        if not points:
            return 0.0
        return round(points * self.db.loyalty_settings()["point_value"], 2)

    def _update_summary(self):
        totals = self._totals()
        self._total_labels["subtotal"].setText(fmt_money(totals["subtotal"]))
        self._total_labels["discount"].setText(("− " if totals["discount_total"] else "")
                                               + fmt_money(totals["discount_total"]))
        self._total_labels["cgst"].setText(fmt_money(totals["cgst_total"]))
        self._total_labels["sgst"].setText(fmt_money(totals["sgst_total"]))
        ro = totals["round_off"]
        self._total_labels["round_off"].setText(("+ " if ro > 0 else "− ") + fmt_money(abs(ro)) if ro else fmt_money(0))
        for k, show in (("round_off", abs(ro) >= 0.005), ("points", self.points_field.isVisible()
                                                          and self.points_input.value() > 0)):
            self._total_labels[k].setVisible(show)
            self._total_labels[k + "_caption"].setVisible(show)
        pv = self._points_value(self.points_input.value() if self.points_field.isVisible() else 0)
        if pv > totals["grand_total"]:
            pv = totals["grand_total"]
        self._total_labels["points"].setText("− " + fmt_money(pv))
        self.lbl_grand.setText(fmt_money(totals["grand_total"] - pv))
        restricted = any(l["schedule_type"] in self.db.RESTRICTED_SCHEDULES for l in self.cart_items)
        self.rx_callout.setVisible(restricted and not self.prescription_no.text().strip())
        self.save_btn.setEnabled(bool(self.cart_items))
        self._update_change()
        return totals

    # ------------------------------------------------------------ payment
    def _on_payment_method(self, method):
        if method == "Credit":
            self.amount_field.label.setText("Paid now (rest goes on credit)")
            self.amount_field.hint.setText("A customer name is required for credit.")
        else:
            self.amount_field.label.setText(tr("Amount received"))
            self.amount_field.hint.setText("Leave empty if the customer paid the exact total.")
        self.amount_field.hint.setVisible(True)
        self.amount_paid_input.setValue(0)
        self._update_change()

    def _amount_paid(self, grand_total):
        entered = self.amount_paid_input.value()
        if self.payment_method.value() == "Credit":
            return min(entered, grand_total)
        return grand_total if entered == 0 else entered

    def _update_change(self):
        totals = self._totals()
        grand = totals["grand_total"] - self._points_value(self.points_input.value() if self.points_field.isVisible() else 0)
        method = self.payment_method.value()
        entered = self.amount_paid_input.value()
        if not self.cart_items:
            self.change_label.setText("")
            return
        if method == "Credit":
            due = grand - min(entered, grand)
            self.change_label.setText(f"On credit: {fmt_money(due)}")
            self.change_label.setStyleSheet(f"color: {Colors.WARNING};")
        elif entered == 0 or abs(entered - grand) < 0.005:
            self.change_label.setText("")
        elif entered > grand:
            self.change_label.setText(f"Return change: {fmt_money(entered - grand)}")
            self.change_label.setStyleSheet(f"color: {Colors.SUCCESS};")
        else:
            self.change_label.setText(f"Balance due: {fmt_money(grand - entered)}")
            self.change_label.setStyleSheet(f"color: {Colors.DANGER};")

    def _lookup_customer_by_mobile(self):
        mobile = self.cust_mobile.text().strip()
        self.cust_info.hide()
        self.points_field.hide()
        self.points_input.setRange(0, 0)
        if len(mobile) < 6:
            self._update_summary()
            return
        row = self.db.query_one("SELECT id, name FROM customers WHERE mobile = ? ORDER BY id DESC LIMIT 1", (mobile,))
        if not row:
            self._update_summary()
            return
        if not self.cust_name.text().strip():
            self.cust_name.setText(row["name"])
        bits = []
        limit, bal, room = self.db.credit_room(row["id"])
        if bal > 0.005:
            bits.append(f"<span style='color:{Colors.WARNING};'>Owes {fmt_money(bal)}</span>")
        if limit > 0:
            bits.append(f"credit limit {fmt_money(limit)}")
        ls = self.db.loyalty_settings()
        if ls["enabled"]:
            pts = self.db.points_balance(row["id"])
            bits.append(f"{pts} points (worth {fmt_money(pts * ls['point_value'])})")
            if pts >= max(1, ls["min_redeem"]):
                self.points_input.setRange(0, pts)
                self.points_input.setSingleStep(max(1, ls["min_redeem"]))
                self.points_field.hint.setText(f"Minimum {ls['min_redeem']} at a time · 1 point = {fmt_money(ls['point_value'])}")
                self.points_field.hint.setVisible(True)
                self.points_field.show()
        due = [r for r in self.db.refills_due(within_days=7) if r["customer_id"] == row["id"]]
        if due:
            bits.append("Refill due: " + ", ".join(r["medicine_name"] for r in due[:3]))
        if bits:
            self.cust_info.setText(" · ".join(bits))
            self.cust_info.show()
        self._update_summary()

    def _attach_rx(self):
        imgs = pick_rx_images(self)
        if imgs:
            self._pending_rx.extend(imgs)
            n = len(self._pending_rx)
            self.rx_photo_lbl.setText(f"{n} photo{'s' if n != 1 else ''} attached")
            self.rx_photo_lbl.setToolTip("Saved with the bill; see them later from Find bill")

    # ------------------------------------------------------------ checkout
    def _cart_lines(self):
        return [dict(l, qty=l["qty"]) for l in self.cart_items]

    def checkout(self):
        if not self.cart_items:
            QMessageBox.warning(self, "Empty bill", "Add at least one medicine to the bill.")
            return
        restricted = [l for l in self.cart_items if l["schedule_type"] in self.db.RESTRICTED_SCHEDULES]
        register_lines = [l for l in self.cart_items if l["schedule_type"] in self.db.REGISTER_REQUIRED_SCHEDULES]
        narcotic_lines = [l for l in self.cart_items if l["schedule_type"] == "Schedule X"]
        if restricted and not self.prescription_no.text().strip():
            names = ", ".join(sorted({l["medicine_name"] for l in restricted}))
            self.rx_field.set_error("Required for this bill")
            self.prescription_no.setFocus()
            QMessageBox.warning(self, "Prescription required",
                                f"This bill contains prescription-only medicine: {names}.\n"
                                f"Enter the prescription number before saving.")
            return
        self.rx_field.set_error(None)

        totals = self._totals()
        method = self.payment_method.value()
        points = self.points_input.value() if self.points_input.isVisible() else 0
        points_value = self._points_value(points)
        to_collect = round(totals["grand_total"] - points_value, 2)
        entered = self.amount_paid_input.value()
        due_after = (to_collect - min(entered, to_collect)) if method == "Credit" else \
            (0 if entered == 0 else max(0.0, to_collect - entered))
        if due_after > 0.005 and not self.cust_name.text().strip():
            self.cust_name.setFocus()
            QMessageBox.warning(self, "Customer needed",
                                "Enter the customer's name (and ideally mobile) so the unpaid "
                                "balance can be tracked under Customers & credit.")
            return

        register_details = None
        if register_lines:
            register_details = self._collect_register_details(needs_narcotics=bool(narcotic_lines))
            if register_details is None:
                return
        try:
            sale_id = self.db.create_sale(
                self._cart_lines(), user_id=CurrentUser.id(), role=CurrentUser.role(),
                customer_name=self.cust_name.text(), customer_mobile=self.cust_mobile.text(),
                doctor_name=self.doctor_name.text(),
                doctor_reg_no=(register_details or {}).get("doctor_registration_no", ""),
                prescription_number=self.prescription_no.text(), payment_method=method,
                amount_received=None if (method != "Credit" and entered == 0) else entered,
                points_to_redeem=points, register_details=register_details, rx_images=self._pending_rx)
        except ValueError as exc:
            QMessageBox.warning(self, "Bill not saved", f"{exc}\n\nNothing was saved.")
            return
        except Exception as exc:  # e.g. database locked
            QMessageBox.critical(self, "Bill not saved", f"The bill could not be saved: {exc}\n\nNothing was saved.")
            return

        sale_row = self.db.query_one("SELECT * FROM sales WHERE id = ?", (sale_id,))
        settings = self.db.get_settings()
        pdf_ok = self._export_invoice_pdf(sale_row, None, settings)
        change = entered - to_collect if (method != "Credit" and entered > to_collect) else 0
        msg = f"Invoice {sale_row['invoice_number']} saved \u00b7 {fmt_money(sale_row['grand_total'])}"
        if change > 0.005:
            msg += f" \u00b7 return change {fmt_money(change)}"
        if pdf_ok and int(settings["auto_print"] or 0):
            self.print_last_invoice(direct=True)
        elif pdf_ok:
            msg += "  \u2014  Ctrl+P to print"
        toast(self, msg, "success", 5000)
        mobile = self.cust_mobile.text().strip()
        items = self.db.sale_items_for_print(sale_id)
        self._last_share = (mobile, self._bill_text(sale_row, items, settings)) if mobile else None
        self.share_btn.setEnabled(bool(self._last_share))
        if self.wa_check.isChecked() and self._last_share:
            self.share_last_bill()
        self.reset_bill()
        self.search_input.setFocus()

    def _collect_register_details(self, needs_narcotics):
        dialog = QDialog(self)
        dialog.setWindowTitle("Prescription register details")
        dialog.setMinimumWidth(440)
        lay = QVBoxLayout(dialog)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        lay.addWidget(label("Schedule H1 / X register entry", "h2"))
        lay.addWidget(label("Required by law for these medicines. Saved in the compliance register, "
                            "not printed on the invoice.", "muted", wrap=True))
        patient_name = QLineEdit()
        doctor_name = QLineEdit(self.doctor_name.text())
        doc = self.db.find_doctor(self.doctor_name.text())
        doctor_reg_no = QLineEdit(doc["registration_no"] or "" if doc else "")
        patient_id = QLineEdit()
        patient_id.setPlaceholderText("e.g. Aadhaar last 4 digits, or ID type + ref")
        grid = FormGrid(1, 0, 10)
        grid.add(Field("Patient name", patient_name, required=True))
        grid.add(Field("Prescribing doctor", doctor_name, required=True))
        grid.add(Field("Doctor registration no.", doctor_reg_no, required=True))
        if needs_narcotics:
            grid.add(Field("Patient ID reference (narcotics)", patient_id, required=True))
        lay.addLayout(grid)
        error = label("", "error")
        lay.addWidget(error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Save entry")
        buttons.button(QDialogButtonBox.Ok).setProperty("variant", "primary")

        def _validate():
            if not patient_name.text().strip() or not doctor_name.text().strip() or not doctor_reg_no.text().strip():
                error.setText("Patient name, doctor name and registration number are required.")
                return
            if needs_narcotics and not patient_id.text().strip():
                error.setText("Patient ID reference is required for Schedule X medicines.")
                return
            dialog.accept()

        buttons.accepted.connect(_validate)
        buttons.rejected.connect(dialog.reject)
        lay.addWidget(buttons)
        patient_name.setFocus()
        if dialog.exec() != QDialog.Accepted:
            return None
        return {
            "patient_name": patient_name.text().strip(),
            "doctor_name": doctor_name.text().strip(),
            "doctor_registration_no": doctor_reg_no.text().strip(),
            "patient_id_reference": patient_id.text().strip(),
        }

    def _export_invoice_pdf(self, sale_row, _unused, settings, quiet=False):
        path, err = export_invoice(self.db, sale_row["id"])
        if path:
            self.last_invoice_path = path
            return True
        if not quiet:
            QMessageBox.warning(self, "Invoice PDF not created",
                                f"The bill was saved, but the invoice PDF could not be created:\n{err}")
        return False

    def print_last_invoice(self, direct=None):
        if not self.last_invoice_path or not Path(self.last_invoice_path).exists():
            QMessageBox.information(self, "No invoice yet",
                                    "Save a bill first \u2014 there's no invoice to print yet.")
            return
        print_invoice_file(self, self.last_invoice_path, direct=direct)

    # ------------------------------------------------------------ hold / resume (2.0)
    def _snapshot(self):
        return {
            "cart": [dict(l) for l in self.cart_items],
            "customer": self.cust_name.text().strip(), "mobile": self.cust_mobile.text().strip(),
            "doctor": self.doctor_name.text().strip(), "rx": self.prescription_no.text().strip(),
            "method": self.payment_method.value(), "total": self._totals()["grand_total"],
            "time": datetime.now().strftime("%I:%M %p"),
        }

    def hold_bill(self):
        if not self.cart_items:
            toast(self, "There's nothing on this bill to hold.", "warning")
            return
        try:
            self.db.hold_bill(self._snapshot(), CurrentUser.id())
        except ValueError as exc:
            QMessageBox.information(self, "Can't hold this bill", str(exc))
            return
        self.reset_bill()
        self._update_held_button()
        toast(self, f"Bill held ({len(self.db.held_bills())} waiting) \u2014 F7 to resume", "success")
        self.search_input.setFocus()

    def resume_bill(self):
        held = self.db.held_bills()
        if not held:
            toast(self, "No held bills.", "warning")
            return
        dlg = HeldBillsDialog(self, held)
        if dlg.exec() != QDialog.Accepted or dlg.choice is None:
            return
        if dlg.discard:
            if confirm(self, "Discard held bill?", "Delete this held bill? Nothing was sold, so stock is unaffected.",
                       ok_text="Discard", danger=True):
                self.db.discard_held_bill(dlg.choice, CurrentUser.id())
                self._update_held_button()
            return
        if self.cart_items:
            if not confirm(self, "Hold the current bill?", "The bill on screen will be held so you can resume the other one.",
                           ok_text="Hold and resume"):
                return
            try:
                self.db.hold_bill(self._snapshot(), CurrentUser.id())
            except ValueError as exc:
                QMessageBox.information(self, "Can't hold this bill", str(exc))
                return
        try:
            snap = self.db.take_held_bill(dlg.choice)
        except ValueError as exc:
            QMessageBox.information(self, "Held bill not found", str(exc))
            self._update_held_button()
            return
        self.reset_bill()
        # Refresh each line's batch stock: it may have changed while the bill was on hold.
        cart = []
        for line in snap["cart"]:
            b = self.db.query_one("SELECT quantity FROM batches WHERE id = ?", (line["batch_id"],))
            if b is None or b["quantity"] <= 0:
                continue
            line["available_qty"] = b["quantity"]
            line["qty"] = min(line["qty"], b["quantity"])
            cart.append(line)
        dropped = len(snap["cart"]) - len(cart)
        self.cart_items = cart
        self.cust_name.setText(snap.get("customer", "")); self.cust_mobile.setText(snap.get("mobile", ""))
        self.doctor_name.setText(snap.get("doctor", "")); self.prescription_no.setText(snap.get("rx", ""))
        method = snap.get("method") or "Cash"
        self.payment_method.set_value(method); self._on_payment_method(method)
        self._render_cart()
        self._update_held_button()
        toast(self, "Bill resumed" + (f" \u2014 {dropped} line(s) dropped: now out of stock" if dropped else ""),
              "warning" if dropped else "success")

    def _update_held_button(self):
        n = len(self.db.held_bills())
        self.resume_btn.setText(f"Held bills ({n})" if n else "Held bills")

    # ------------------------------------------------------------ WhatsApp (2.0)
    def _bill_text(self, sale, _items, _settings):
        return bill_text(self.db, sale["id"])

    def share_last_bill(self):
        if not self._last_share:
            return
        url = whatsapp_url(*self._last_share)
        if not url:
            QMessageBox.information(self, "Check the mobile number", "Enter a 10-digit mobile number to send on WhatsApp.")
            return
        QDesktopServices.openUrl(QUrl(url))

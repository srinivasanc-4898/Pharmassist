"""
returns_widget.py - Returns, refunds and (admin) voiding of invoices.

Rework notes:
  - Recent invoices are listed on the left, so the cashier can pick the
    bill instead of having to know its number. Lookup is case-insensitive
    (inv-00012 finds INV-00012).
  - Restock defaults to "No" for reasons where the item can't go back on
    the shelf (patient reaction, damaged, expired) -- the old screen always
    defaulted to "Yes", which put damaged stock back into sellable stock
    unless someone remembered to change every row.
  - The refund total and form reset properly after a return, and the
    return number is shown.
  - Voiding an invoice that already had a partial return is refused (it
    used to restock the returned items twice).
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QComboBox, QSpinBox, QMessageBox, QInputDialog,
    QAbstractItemView,
)
from PySide6.QtCore import Qt

from db import Database
from auth import CurrentUser
from utils.gst_engine import LineItemCalc
from ui.theme import Colors
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, SearchBox, Badge, Callout, label, button, hbox, toast, confirm,
    fmt_money, fmt_number, fmt_date, fmt_datetime_local, fmt_datetime_short, RIGHT,
)

REASONS = ["Wrong medicine", "Customer changed mind", "Patient reaction", "Damaged", "Expired at sale", "Other"]
NO_RESTOCK_REASONS = {"Patient reaction", "Damaged", "Expired at sale"}


class ReturnsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.current_sale = None
        self.sale_item_rows = []

        page = Page("Returns & refunds", "Pick the invoice, choose what's coming back, and refund it.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        page.body.addLayout(cols, 1)

        # Left: find invoice
        left = Card("Find invoice", icon_name="search")
        left.setFixedWidth(380)
        self.invoice_input = SearchBox("Invoice number, e.g. INV-00012")
        self.invoice_input.returnPressed.connect(self.lookup_invoice)
        left.body.addLayout(hbox(self.invoice_input, button("Find", "primary", None, self.lookup_invoice)))
        left.body.addWidget(label("RECENT INVOICES", "overline"))
        self.recent = DataTable(["Invoice", "When", "Total"], stretch_col=1, sortable=False, row_height=34,
                                empty_text="No invoices yet.", min_stretch=120)
        self.recent.fit_columns({0: 110, 2: 90})
        self.recent.activated_row.connect(self._load_recent)
        self.recent.cellClicked.connect(lambda r, _c: self._load_recent(r))
        left.body.addWidget(self.recent, 1)
        cols.addWidget(left)

        # Right: invoice details
        right = QVBoxLayout()
        right.setSpacing(16)
        cols.addLayout(right, 1)

        self.detail = Card("Invoice", icon_name="billing")
        self.status_badge = Badge("", "neutral")
        self.status_badge.hide()
        self.detail.add_action(self.status_badge)
        self.invoice_info = label("Select an invoice on the left, or type its number.", "muted", wrap=True)
        self.detail.body.addWidget(self.invoice_info)
        self.items_table = DataTable(["Medicine", "Batch", "Sold", "Returned", "Return qty", "Back to shelf?", "Refund"],
                                     stretch_col=0, sortable=False, row_height=44,
                                     empty_text="Invoice lines will appear here.")
        self.items_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.items_table.fit_columns({1: 96, 2: 56, 3: 80, 4: 96, 5: 116, 6: 90})
        self.detail.body.addWidget(self.items_table, 1)

        self.reason_combo = QComboBox(); self.reason_combo.addItems(REASONS)
        self.reason_combo.currentTextChanged.connect(self._reason_changed)
        self.refund_method = QComboBox()
        self._fill_refund_methods(False)
        self.refund_method.currentIndexChanged.connect(lambda _i: self._recalc_refund())
        g = FormGrid(3)
        g.add(Field("Reason", self.reason_combo, required=True))
        g.add(Field("Refund via", self.refund_method, required=True))
        self.refund_total_label = label(fmt_money(0), "total")
        tot = QWidget()
        tl = QVBoxLayout(tot); tl.setContentsMargins(0, 0, 0, 0); tl.setSpacing(2)
        tl.addWidget(label("Refund total", "field"))
        tl.addWidget(self.refund_total_label)
        g.add(tot)
        self.detail.body.addLayout(g)
        self.split_label = label("", "caption", wrap=True)
        self.split_label.hide()
        self.detail.body.addWidget(self.split_label)

        actions = QHBoxLayout()
        self.void_btn = None
        if CurrentUser.can("void_invoice"):
            self.void_btn = button("Void entire invoice", "danger", "x", self.void_invoice,
                                   tooltip="Admin only: cancels the whole bill and restocks everything. "
                                           "Use for a bill created by mistake.")
            actions.addWidget(self.void_btn)
        actions.addStretch()
        self.process_btn = button("Process return", "danger-solid", "returns", self.process_return, size="large")
        actions.addWidget(self.process_btn)
        self.detail.body.addLayout(actions)
        right.addWidget(self.detail, 1)
        self._set_enabled(False)
        self.refresh()

    def handle_shortcut(self, name):
        if name == "search":
            self.invoice_input.setFocus()
            self.invoice_input.selectAll()

    def refresh(self):
        rows = self.db.recent_sales(30)
        self.recent.set_rows([[r["invoice_number"], fmt_datetime_short(r["created_at"]), fmt_number(r["grand_total"])]
                              for r in rows], keys=[r["invoice_number"] for r in rows], aligns={2: RIGHT})

    def _load_recent(self, row):
        inv = self.recent.key_at(row)
        if inv:
            self.invoice_input.setText(inv)
            self.lookup_invoice()

    def _set_enabled(self, on):
        for w in (self.reason_combo, self.refund_method, self.process_btn):
            w.setEnabled(on)
        if self.void_btn:
            self.void_btn.setEnabled(on)

    def _clear(self, message="Select an invoice on the left, or type its number."):
        self.current_sale = None
        self.sale_item_rows = []
        self.items_table.set_rows([])
        self.invoice_info.setText(message)
        self.status_badge.hide()
        self.refund_total_label.setText(fmt_money(0))
        self._set_enabled(False)

    def lookup_invoice(self):
        number = self.invoice_input.text().strip()
        if not number:
            return
        sale = self.db.find_sale_by_invoice(number)
        if not sale:
            self._clear(f"No invoice found with number “{number}”.")
            return
        if sale["voided"]:
            self._clear(f"Invoice {sale['invoice_number']} was voided ({sale['void_reason'] or 'no reason given'}). "
                        f"Nothing can be returned against it.")
            self.status_badge.set("Voided", "danger")
            return
        self.current_sale = sale
        cust = None
        if sale["customer_id"]:
            cust = self.db.query_one("SELECT name, mobile FROM customers WHERE id = ?", (sale["customer_id"],))
        who = f" · {cust['name']}" + (f" ({cust['mobile']})" if cust and cust["mobile"] else "") if cust else ""
        self.detail.title_label.setText(f"Invoice {sale['invoice_number']}")
        self.invoice_info.setText(f"{fmt_datetime_local(sale['created_at'])}{who} · {sale['payment_method'] or '-'} "
                                  f"· total {fmt_money(sale['grand_total'])}")
        tones = {"Paid": "success", "Partial": "warning", "Credit": "recalled"}
        self.status_badge.set(sale["payment_status"] or "", tones.get(sale["payment_status"], "neutral"))
        bal = self.db.customer_balance(sale["customer_id"]) if sale["customer_id"] else 0
        self._fill_refund_methods(bal > 0.005, default_adjust=sale["payment_status"] in ("Credit", "Partial"))
        self.sale_item_rows = self.db.sale_items_for_return(sale["id"])
        t = self.items_table
        t.set_rows([[r["medicine_name"], r["batch_number"] or "-", str(r["quantity"]), str(r["already_returned"]), "",
                     "", fmt_number(0)] for r in self.sale_item_rows], aligns={2: RIGHT, 3: RIGHT, 6: RIGHT})
        any_left = False
        for i, r in enumerate(self.sale_item_rows):
            left = r["quantity"] - r["already_returned"]
            any_left = any_left or left > 0
            spin = QSpinBox()
            spin.setRange(0, max(0, left))
            spin.setEnabled(left > 0)
            spin.setAlignment(Qt.AlignRight)
            spin.setToolTip(f"Up to {left} can still be returned")
            spin.valueChanged.connect(self._recalc_refund)
            t.setCellWidget(i, 4, spin)
            combo = QComboBox()
            combo.addItems(["Restock", "Discard"])
            combo.setEnabled(left > 0)
            t.setCellWidget(i, 5, combo)
        self._reason_changed(self.reason_combo.currentText())
        self._recalc_refund()
        self._set_enabled(True)
        if not any_left:
            self.invoice_info.setText(self.invoice_info.text() + "<br><b>Everything on this invoice has already been returned.</b>")
            self.process_btn.setEnabled(False)

    def _reason_changed(self, reason):
        idx = 1 if reason in NO_RESTOCK_REASONS else 0
        for i in range(len(self.sale_item_rows)):
            combo = self.items_table.cellWidget(i, 5)
            if combo:
                combo.setCurrentIndex(idx)

    def _line_calc(self, r, qty):
        return LineItemCalc(quantity=qty, rate=r["rate"], gst_rate=r["gst_rate"], discount_pct=r["discount_pct"] or 0)

    REFUND_METHODS = ["Cash", "UPI", "Card", "Credit Note"]

    def _fill_refund_methods(self, allow_adjust, default_adjust=False):
        self.refund_method.blockSignals(True)
        self.refund_method.clear()
        if allow_adjust:
            self.refund_method.addItem("Take off customer's credit balance", Database.CREDIT_ADJUSTMENT)
        for m in self.REFUND_METHODS:
            self.refund_method.addItem(m, m)
        self.refund_method.setCurrentIndex(0 if (allow_adjust and default_adjust) else (1 if allow_adjust else 0))
        self.refund_method.blockSignals(False)

    def _recalc_refund(self):
        total = 0.0
        for i, r in enumerate(self.sale_item_rows):
            spin = self.items_table.cellWidget(i, 4)
            qty = spin.value() if spin else 0
            line_total = self._line_calc(r, qty).total if qty else 0.0
            item = self.items_table.item(i, 6)
            if item:
                item.setText(fmt_number(line_total))
            total += line_total
        total = round(total, 2)
        if self.current_sale and total > 0:
            total = self.db.refund_for(self.current_sale["id"], total)
        self.refund_total_label.setText(fmt_money(total))
        if self.current_sale and self.refund_method.currentData() == Database.CREDIT_ADJUSTMENT and total > 0:
            adj, cash = self.db.credit_adjustment_split(self.current_sale["id"], total)
            text = f"{fmt_money(adj)} comes off the customer's balance."
            if cash > 0:
                text += f" The remaining {fmt_money(cash)} is more than they owe \u2014 refund it in cash."
            self.split_label.setText(text)
            self.split_label.show()
        else:
            self.split_label.hide()
        return total

    def process_return(self):
        if not self.current_sale:
            return
        line_items = []
        for i, r in enumerate(self.sale_item_rows):
            spin = self.items_table.cellWidget(i, 4)
            combo = self.items_table.cellWidget(i, 5)
            qty = spin.value() if spin else 0
            if qty <= 0:
                continue
            calc = self._line_calc(r, qty)
            line_items.append({
                "sale_item_id": r["id"], "batch_id": r["batch_id"], "quantity": qty, "rate": r["rate"],
                "gst_rate": r["gst_rate"], "tax_amount": calc.tax_amount, "total": calc.total,
                "restocked": combo.currentIndex() == 0,
            })
        if not line_items:
            toast(self, "Set a return quantity for at least one item.", "warning")
            return
        total = self._recalc_refund()
        if not confirm(self, "Process return?",
                       f"Return {sum(l['quantity'] for l in line_items)} unit(s) and refund {fmt_money(total)} "
                       f"{'by taking it off the credit balance' if self.refund_method.currentData() == Database.CREDIT_ADJUSTMENT else 'via ' + self.refund_method.currentText()}?",
                       ok_text=f"Refund {fmt_money(total)}"):
            return
        try:
            return_id = self.db.create_return(self.current_sale["id"], self.reason_combo.currentText(),
                                              self.refund_method.currentData(), line_items, CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't process return", str(exc))
            return
        number = self.db.query_one("SELECT return_number FROM returns WHERE id = ?", (return_id,))["return_number"]
        toast(self, f"Return {number} recorded · refund {fmt_money(total)}")
        self.invoice_input.clear()
        self._clear()
        self.refresh()

    def void_invoice(self):
        if not self.current_sale:
            return
        reason, ok = QInputDialog.getText(self, "Void invoice",
                                          f"Why is {self.current_sale['invoice_number']} being voided?")
        reason = reason.strip()
        if not ok or not reason:
            return
        if not confirm(self, "Void entire invoice?",
                       f"Void {self.current_sale['invoice_number']} ({fmt_money(self.current_sale['grand_total'])})? "
                       f"Every item goes back into stock and the bill is excluded from sales and GST. "
                       f"This can't be undone.", ok_text="Void invoice", danger=True):
            return
        try:
            self.db.void_sale(self.current_sale["id"], reason, CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't void invoice", str(exc))
            return
        toast(self, f"Invoice {self.current_sale['invoice_number']} voided and restocked", "warning")
        self.invoice_input.clear()
        self._clear()
        self.refresh()

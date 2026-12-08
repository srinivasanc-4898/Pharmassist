"""
suppliers_widget.py - Supplier ledger (accounts payable).

Rework notes:
  - Master-detail: pick a supplier on the left to see their full ledger
    with a running balance. Before, the ledger table only filled in right
    after you saved a transaction, and there was no way to look at an
    existing supplier's history.
  - Add / edit supplier details (phone, GSTIN, address, opening balance).
    Previously the phone/GST typed on an existing supplier were ignored.
  - Debit notes (goods returned to the supplier) can be recorded -- the
    database supported them, the screen didn't.
  - Supplier names match case-insensitively, so "ABC Pharma" and
    "abc pharma" no longer become two suppliers.
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QDoubleSpinBox, QMessageBox, QDialog,
    QDialogButtonBox,
)
from PySide6.QtCore import Qt

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, SearchBox, SegmentedControl, Badge, Callout, label, button, hbox,
    toast, confirm, fmt_money, fmt_number, fmt_datetime_local, fmt_datetime_short, RIGHT,
)

TXN_TYPES = {"Purchase bill": "PURCHASE", "Payment made": "PAYMENT", "Debit note": "DEBIT_NOTE"}
TXN_LABELS = {"PURCHASE": "Purchase bill", "PAYMENT": "Payment", "DEBIT_NOTE": "Debit note"}


def _money_spin(maximum=100_000_000):
    s = QDoubleSpinBox()
    s.setRange(0, maximum)
    s.setDecimals(2)
    s.setPrefix("₹ ")
    s.setButtonSymbols(QDoubleSpinBox.NoButtons)
    s.setAlignment(Qt.AlignRight)
    return s


class SupplierDialog(QDialog):
    def __init__(self, parent, db, supplier=None):
        super().__init__(parent)
        self.db = db
        self.supplier = supplier
        self.saved_id = None
        self.setWindowTitle("Edit supplier" if supplier else "Add supplier")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        lay.addWidget(label("Edit supplier" if supplier else "Add supplier", "h2"))
        self.name = QLineEdit(supplier["name"] if supplier else "")
        self.phone = QLineEdit(supplier["phone"] or "" if supplier else "")
        self.gst = QLineEdit(supplier["gst_number"] or "" if supplier else "")
        self.gst.setPlaceholderText("15-character GSTIN")
        self.gst.setMaxLength(15)
        self.address = QLineEdit(supplier["address"] or "" if supplier else "")
        self.opening = _money_spin()
        self.opening.setValue(supplier["opening_balance"] or 0 if supplier else 0)
        g = FormGrid(2)
        g.add(Field("Supplier name", self.name, required=True), span=2)
        g.add(Field("Phone", self.phone))
        g.add(Field("GSTIN", self.gst))
        g.add(Field("Address", self.address), span=2)
        g.add(Field("Opening balance", self.opening, hint="What you owed them before using PharmAssist"))
        lay.addLayout(g)
        self.error = label("", "error", wrap=True)
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        gst = self.gst.text().strip().upper()
        if gst and len(gst) != 15:
            self.error.setText("A GSTIN is 15 characters long.")
            return
        try:
            self.saved_id = self.db.save_supplier(
                self.name.text(), self.phone.text(), gst, self.address.text(), self.opening.value(),
                supplier_id=self.supplier["id"] if self.supplier else None)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class SuppliersWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.selected_id = None

        page = Page("Suppliers", "What you owe each distributor, and every bill and payment.")
        page.add_action(button("Add supplier", "primary", "plus", self._add_supplier))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        page.body.addLayout(cols, 1)

        left = Card("All suppliers", icon_name="suppliers")
        left.setFixedWidth(360)
        self.total_label = label("", "h2")
        left.body.addWidget(label("TOTAL PAYABLE", "overline"))
        left.body.addWidget(self.total_label)
        self.search = SearchBox("Search suppliers")
        self.search.textChanged.connect(lambda _t: self.refresh_balances())
        left.body.addWidget(self.search)
        self.balances_table = DataTable(["Supplier", "Outstanding"], stretch_col=0, row_height=36,
                                        empty_text="No suppliers yet. Click “Add supplier”.")
        self.balances_table.fit_columns({1: 120})
        self.balances_table.itemSelectionChanged.connect(self._on_select)
        left.body.addWidget(self.balances_table, 1)
        cols.addWidget(left)

        right = QVBoxLayout()
        right.setSpacing(16)
        cols.addLayout(right, 1)

        self.detail = Card("Select a supplier", icon_name="suppliers")
        self.outstanding_badge = Badge("", "neutral")
        self.outstanding_badge.hide()
        self.detail.add_action(self.outstanding_badge)
        self.edit_btn = button("Edit details", None, "edit", self._edit_supplier, size="small")
        self.detail.add_action(self.edit_btn)
        self.detail_info = label("Pick a supplier on the left to see their ledger.", "muted", wrap=True)
        self.detail.body.addWidget(self.detail_info)
        self.ledger_table = DataTable(["Date", "Type", "Reference / notes", "Bill (+)", "Paid (−)", "Balance"],
                                      stretch_col=2, sortable=False, row_height=36,
                                      empty_text="No transactions yet.", min_stretch=140)
        self.ledger_table.fit_columns({0: 132, 1: 112, 3: 96, 4: 96, 5: 104})
        self.detail.body.addWidget(self.ledger_table, 1)
        right.addWidget(self.detail, 1)

        entry = Card("Record a transaction", icon_name="plus")
        self.txn_type = SegmentedControl(list(TXN_TYPES), "Purchase bill")
        self.txn_type.changed.connect(self._update_entry_hint)
        self.amount_input = _money_spin()
        self.notes_input = QLineEdit()
        self.notes_input.setPlaceholderText("Supplier invoice no., cheque / UPI ref, or a note")
        self.notes_input.returnPressed.connect(self.save_transaction)
        self.entry_hint = label("", "caption")
        g = FormGrid(3)
        g.add(Field("Type", self.txn_type), span=3)
        g.add(Field("Amount", self.amount_input, required=True))
        g.add(Field("Reference / notes", self.notes_input), span=2)
        entry.body.addLayout(g)
        self.save_txn_btn = button("Save transaction", "primary", "check", self.save_transaction)
        entry.body.addLayout(hbox(self.entry_hint, None, self.save_txn_btn))
        self.entry_card = entry
        right.addWidget(entry)

        self._update_entry_hint()
        self._set_detail_enabled(False)
        self.refresh_balances()

    def refresh(self):
        self.refresh_balances()

    def handle_shortcut(self, name):
        if name == "search":
            self.search.setFocus()
        elif name == "save" and self.selected_id:
            self.save_transaction()

    def _update_entry_hint(self, *_):
        t = TXN_TYPES[self.txn_type.value()]
        self.entry_hint.setText({"PURCHASE": "Increases what you owe.",
                                 "PAYMENT": "Reduces what you owe.",
                                 "DEBIT_NOTE": "Goods returned to the supplier — reduces what you owe."}[t])

    def _set_detail_enabled(self, on):
        self.entry_card.setEnabled(on)
        self.edit_btn.setEnabled(on)

    def refresh_balances(self):
        q = self.search.text().strip().lower()
        rows = [r for r in self.db.supplier_balances() if not q or q in r["name"].lower()]
        total = sum((r["outstanding"] or 0) for r in self.db.supplier_balances())
        self.total_label.setText(fmt_money(total))
        self.balances_table.blockSignals(True)
        self.balances_table.set_rows(
            [[r["name"], fmt_number(r["outstanding"] or 0)] for r in rows], keys=[r["id"] for r in rows],
            sort_values=[{1: r["outstanding"] or 0} for r in rows],
            colors=[{1: Colors.DANGER} if (r["outstanding"] or 0) > 0 else {1: Colors.SUCCESS} for r in rows],
            aligns={1: RIGHT})
        self.balances_table.blockSignals(False)
        if self.selected_id:
            for i in range(self.balances_table.rowCount()):
                if self.balances_table.key_at(i) == self.selected_id:
                    self.balances_table.selectRow(i)
                    break
            self._load_ledger(self.selected_id)

    def _on_select(self):
        sid = self.balances_table.selected_key()
        if sid:
            self.selected_id = sid
            self._load_ledger(sid)

    def _load_ledger(self, supplier_id):
        s = self.db.query_one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
        if not s:
            return
        self._set_detail_enabled(True)
        self.detail.title_label.setText(s["name"])
        bits = [b for b in (s["phone"], f"GSTIN {s['gst_number']}" if s["gst_number"] else "", s["address"]) if b]
        self.detail_info.setText(" · ".join(bits) or "No contact details — use Edit details to add them.")
        rows = self.db.supplier_ledger(supplier_id)
        bal = s["opening_balance"] or 0
        display = [["", "Opening balance", "", "", "", fmt_number(bal)]]
        for r in rows:
            plus = r["amount"] if r["transaction_type"] == "PURCHASE" else 0
            minus = r["amount"] if r["transaction_type"] != "PURCHASE" else 0
            bal += plus - minus
            display.append([fmt_datetime_short(r["created_at"]), TXN_LABELS.get(r["transaction_type"], r["transaction_type"]),
                            r["notes"] or "-", fmt_number(plus) if plus else "", fmt_number(minus) if minus else "",
                            fmt_number(bal)])
        statuses = [None] + [{1: {"PURCHASE": "warning", "PAYMENT": "success", "DEBIT_NOTE": "info"}.get(
            r["transaction_type"], "neutral")} for r in rows]
        self.ledger_table.set_rows(display, statuses=statuses, aligns={3: RIGHT, 4: RIGHT, 5: RIGHT})
        self.ledger_table.scrollToBottom()
        if bal > 0.005:
            self.outstanding_badge.set(f"You owe {fmt_money(bal)}", "danger")
        elif bal < -0.005:
            self.outstanding_badge.set(f"Advance {fmt_money(-bal)}", "info")
        else:
            self.outstanding_badge.set("Settled", "success")

    def save_transaction(self):
        if not self.selected_id:
            toast(self, "Select a supplier first.", "warning")
            return
        amount = self.amount_input.value()
        if amount <= 0:
            toast(self, "Enter an amount.", "warning")
            self.amount_input.setFocus()
            return
        t = TXN_TYPES[self.txn_type.value()]
        try:
            self.db.record_supplier_transaction(self.selected_id, t, amount, self.notes_input.text(), CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't save", str(exc))
            return
        toast(self, f"{self.txn_type.value()} of {fmt_money(amount)} recorded")
        self.amount_input.setValue(0)
        self.notes_input.clear()
        self.refresh_balances()

    def _add_supplier(self):
        dlg = SupplierDialog(self, self.db)
        if dlg.exec() == QDialog.Accepted:
            self.selected_id = dlg.saved_id
            self.search.clear()
            self.refresh_balances()
            toast(self, "Supplier added")

    def _edit_supplier(self):
        if not self.selected_id:
            return
        s = self.db.query_one("SELECT * FROM suppliers WHERE id = ?", (self.selected_id,))
        if SupplierDialog(self, self.db, s).exec() == QDialog.Accepted:
            self.refresh_balances()
            toast(self, "Supplier updated")

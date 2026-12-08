"""
customers_widget.py - Customers, credit balances and collecting payments.
(2.0, review item R2: credit sales could be recorded but never paid off.)
"""
from urllib.parse import quote

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QDoubleSpinBox, QMessageBox, QDialog,
    QDialogButtonBox, QCheckBox,
)
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, SearchBox, SegmentedControl, Badge, label, button, hbox, toast,
    confirm, fmt_money, fmt_number, fmt_datetime_short, RIGHT,
)


def whatsapp_url(mobile, text):
    """wa.me link for an Indian mobile number; None if the number is unusable."""
    digits = "".join(ch for ch in (mobile or "") if ch.isdigit())
    if len(digits) == 10:
        digits = "91" + digits
    elif len(digits) == 11 and digits.startswith("0"):
        digits = "91" + digits[1:]
    if len(digits) < 11:
        return None
    return f"https://wa.me/{digits}?text={quote(text)}"


class CustomerDialog(QDialog):
    def __init__(self, parent, db, customer=None):
        super().__init__(parent)
        self.db = db
        self.customer = customer
        self.saved_id = None
        self.setWindowTitle("Edit customer" if customer else "Add customer")
        self.setMinimumWidth(440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        lay.addWidget(label(self.windowTitle(), "h2"))
        self.name = QLineEdit(customer["name"] if customer else "")
        self.mobile = QLineEdit(customer["mobile"] or "" if customer else "")
        self.mobile.setMaxLength(15)
        self.address = QLineEdit(customer["address"] or "" if customer else "")
        self.limit = QDoubleSpinBox()
        self.limit.setRange(0, 10_000_000)
        self.limit.setDecimals(0)
        self.limit.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.limit.setAlignment(Qt.AlignRight)
        self.limit.setSpecialValueText("No limit")
        self.limit.setValue(float(customer["credit_limit"] or 0) if customer else 0)
        self.gstin = QLineEdit(customer["gst_number"] or "" if customer else "")
        self.gstin.setMaxLength(15)
        self.gstin.setPlaceholderText("Only for business customers")
        g = FormGrid(2)
        g.add(Field("Name", self.name, required=True), span=2)
        g.add(Field("Mobile", self.mobile, hint="Used to find them at billing"))
        g.add(Field("Address", self.address))
        g.add(Field("Credit limit (₹)", self.limit, hint="Billing stops credit above this. 0 = no limit."))
        lay.addLayout(g)
        self.error = label("", "error", wrap=True)
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        try:
            self.saved_id = self.db.save_customer(self.name.text(), self.mobile.text(), self.address.text(),
                                                  self.customer["id"] if self.customer else None,
                                                  credit_limit=self.limit.value(), gst_number=self.gstin.text())
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class CustomersWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.selected_id = None
        page = Page("Customers & credit", "Who owes you what, and record it when they pay.")
        page.add_action(button("Add customer", None, "plus", self._add))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        page.body.addLayout(cols, 1)

        left = Card("Customers", icon_name="users")
        left.setFixedWidth(380)
        self.total_due = label("", "h2")
        left.body.addWidget(label("TOTAL CREDIT OUTSTANDING", "overline"))
        left.body.addWidget(self.total_due)
        self.search = SearchBox("Search name or mobile   (F2)")
        self.search.textChanged.connect(lambda _t: self.refresh_list())
        self.only_due = QCheckBox("Only customers who owe money")
        self.only_due.toggled.connect(lambda _c: self.refresh_list())
        left.body.addWidget(self.search)
        left.body.addWidget(self.only_due)
        self.table = DataTable(["Customer", "Mobile", "Due"], stretch_col=0, row_height=36, min_stretch=140,
                               empty_text="Customers are added automatically when you enter a name at billing.")
        self.table.fit_columns({1: 110, 2: 96})
        self.table.itemSelectionChanged.connect(self._on_select)
        left.body.addWidget(self.table, 1)
        cols.addWidget(left)

        right = QVBoxLayout()
        right.setSpacing(16)
        cols.addLayout(right, 1)
        self.detail = Card("Select a customer", icon_name="users")
        self.due_badge = Badge("", "neutral")
        self.due_badge.hide()
        self.detail.add_action(self.due_badge)
        self.share_btn = button("Share statement", None, "download", self._share, size="small",
                                tooltip="Opens WhatsApp with the balance and recent bills")
        self.edit_btn = button("Edit", None, "edit", self._edit, size="small")
        self.history_btn = button("Medicines & refills", None, "bell", self._history, size="small",
                                  tooltip="What this patient buys, refill reminders and prescription photos")
        self.detail.add_action(self.history_btn)
        self.detail.add_action(self.share_btn)
        self.detail.add_action(self.edit_btn)
        self.info = label("Pick a customer on the left.", "muted", wrap=True)
        self.detail.body.addWidget(self.info)
        self.statement = DataTable(["Date", "Entry", "Ref / method", "Amount", "Paid", "Balance due"], stretch_col=2,
                                   sortable=False, row_height=34, min_stretch=100, empty_text="No bills yet.")
        self.statement.fit_columns({0: 136, 1: 84, 3: 88, 4: 88, 5: 100})
        self.detail.body.addWidget(self.statement, 1)
        right.addWidget(self.detail, 1)

        pay = Card("Receive payment", "Record money a customer pays against their credit balance.", icon_name="rupee")
        self.amount = QDoubleSpinBox()
        self.amount.setRange(0, 10_000_000)
        self.amount.setDecimals(2)
        self.amount.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.amount.setAlignment(Qt.AlignRight)
        self.method = SegmentedControl(["Cash", "UPI", "Card"], "Cash")
        self.ref = QLineEdit()
        self.ref.setPlaceholderText("UPI ref / note (optional)")
        g = FormGrid(3)
        self.f_amount = g.add(Field("Amount received", self.amount, required=True))
        g.add(Field("Method", self.method))
        g.add(Field("Reference", self.ref))
        pay.body.addLayout(g)
        self.full_btn = button("Fill full balance", "ghost", None, self._fill_full, size="small")
        self.pay_btn = button("Record payment", "primary", "check", self.receive, shortcut_hint="Ctrl+S")
        pay.body.addLayout(hbox(self.full_btn, None, self.pay_btn))
        self.pay_card = pay
        right.addWidget(pay)
        self._set_enabled(False)
        self.refresh_list()

    def refresh(self):
        self.refresh_list()

    def handle_shortcut(self, name):
        if name == "search":
            self.search.setFocus()
            self.search.selectAll()
        elif name == "save" and self.selected_id:
            self.receive()

    def _set_enabled(self, on):
        self.pay_card.setEnabled(on)
        self.edit_btn.setEnabled(on)
        self.share_btn.setEnabled(on)
        self.history_btn.setEnabled(on)

    def refresh_list(self):
        rows = self.db.customer_list(self.search.text())
        if self.only_due.isChecked():
            rows = [r for r in rows if (r["outstanding"] or 0) > 0.005]
        total = sum(max(0, c["outstanding"] or 0) for c in self.db.customer_list(""))
        self.total_due.setText(fmt_money(total))
        self.table.blockSignals(True)
        self.table.set_rows([[r["name"], r["mobile"] or "-", fmt_number(max(0, r["outstanding"] or 0))] for r in rows],
                            keys=[r["id"] for r in rows], aligns={2: RIGHT},
                            sort_values=[{2: r["outstanding"] or 0} for r in rows],
                            colors=[{2: Colors.DANGER} if (r["outstanding"] or 0) > 0.005 else {2: Colors.TEXT_MUTED}
                                    for r in rows])
        self.table.blockSignals(False)
        if self.selected_id:
            for i in range(self.table.rowCount()):
                if self.table.key_at(i) == self.selected_id:
                    self.table.selectRow(i)
            self._load(self.selected_id)

    def _on_select(self):
        cid = self.table.selected_key()
        if cid:
            self.selected_id = cid
            self._load(cid)

    def _load(self, cid):
        c = self.db.query_one("SELECT * FROM customers WHERE id = ?", (cid,))
        if not c:
            return
        self._set_enabled(True)
        self.detail.title_label.setText(c["name"])
        bal = self.db.customer_balance(cid)
        entries = self.db.customer_statement(cid)
        bills = [e for e in entries if e["kind"] == "Bill"]
        extra = []
        if c["credit_limit"]:
            extra.append(f"credit limit {fmt_money(c['credit_limit'])}")
        if self.db.loyalty_settings()["enabled"]:
            extra.append(f"{self.db.points_balance(cid)} loyalty points")
        self.info.setText(" · ".join(x for x in (c["mobile"] or "No mobile", c["address"] or "",
                                                       f"{len(bills)} bill(s), {fmt_money(sum(b['amount'] for b in bills))} in total",
                                                       *extra) if x))
        if bal > 0.005:
            self.due_badge.set(f"Owes {fmt_money(bal)}", "danger")
        else:
            self.due_badge.set("No balance due", "success")
        rows = []
        for e in reversed(entries[-200:]):
            ref = " · ".join(x for x in ((e["method"] or "") if e["kind"] == "Payment" else "", e["ref"]) if x)
            rows.append([fmt_datetime_short(e["date"]), e["kind"], ref, fmt_number(e["amount"]) if e["kind"] == "Bill" else "",
                         fmt_number(e["paid"]), fmt_number(e["balance"])])
        self.statement.set_rows(rows, aligns={3: RIGHT, 4: RIGHT, 5: RIGHT},
                                statuses=[{1: "success" if r[1] == "Payment" else "neutral"} for r in rows])
        self.amount.setMaximum(max(0.0, bal))
        self.pay_btn.setEnabled(bal > 0.005)
        self.full_btn.setEnabled(bal > 0.005)

    def _fill_full(self):
        if self.selected_id:
            self.amount.setValue(self.db.customer_balance(self.selected_id))

    def receive(self):
        if not self.selected_id:
            return
        amt = self.amount.value()
        if amt <= 0:
            self.f_amount.set_error("Enter the amount")
            self.amount.setFocus()
            return
        self.f_amount.set_error(None)
        try:
            self.db.receive_customer_payment(self.selected_id, amt, self.method.value(), self.ref.text(), CurrentUser.id())
        except ValueError as exc:
            QMessageBox.warning(self, "Couldn't record payment", str(exc))
            return
        toast(self, f"Payment of {fmt_money(amt)} recorded · balance now "
                    f"{fmt_money(self.db.customer_balance(self.selected_id))}")
        self.amount.setValue(0)
        self.ref.clear()
        self.refresh_list()

    def _add(self):
        dlg = CustomerDialog(self, self.db)
        if dlg.exec() == QDialog.Accepted:
            self.selected_id = dlg.saved_id
            self.search.clear()
            self.refresh_list()
            toast(self, "Customer added")

    def _edit(self):
        c = self.db.query_one("SELECT * FROM customers WHERE id = ?", (self.selected_id,))
        if c and CustomerDialog(self, self.db, c).exec() == QDialog.Accepted:
            self.refresh_list()
            toast(self, "Customer updated")

    def _history(self):
        if self.selected_id:
            PatientHistoryDialog(self, self.db, self.selected_id).exec()

    def statement_text(self, cid):
        c = self.db.query_one("SELECT * FROM customers WHERE id = ?", (cid,))
        s = self.db.get_settings()
        bal = self.db.customer_balance(cid)
        lines = [f"Dear {c['name']},", f"Your balance with {(s['pharmacy_name'] or 'us')} is {fmt_money(bal)}."]
        recent = [e for e in self.db.customer_statement(cid) if e["due"]][-5:]
        if recent:
            lines.append("Recent entries:")
            for e in recent:
                lines.append(f"- {fmt_datetime_short(e['date'])}: {e['kind']} {e['ref']} "
                             f"{'+' if e['due'] > 0 else ''}{fmt_number(e['due'])}")
        lines.append("Thank you.")
        return "\n".join(lines)

    def _share(self):
        c = self.db.query_one("SELECT * FROM customers WHERE id = ?", (self.selected_id,))
        url = whatsapp_url(c["mobile"], self.statement_text(self.selected_id)) if c else None
        if not url:
            QMessageBox.information(self, "No mobile number", "Add a 10-digit mobile number for this customer first.")
            return
        QDesktopServices.openUrl(QUrl(url))


class PatientHistoryDialog(QDialog):
    """What a customer buys, with a refill reminder per medicine (2.1)."""

    def __init__(self, parent, db, customer_id):
        super().__init__(parent)
        from PySide6.QtWidgets import QSpinBox
        self.db = db
        self.cid = customer_id
        c = db.query_one("SELECT * FROM customers WHERE id = ?", (customer_id,))
        self.setWindowTitle(f"Medicines & refills \u2014 {c['name']}")
        self.resize(860, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        lay.addWidget(label(f"{c['name']} \u2014 medicines & refills", "h2"))
        lay.addWidget(label("Set a refill interval for regular medicines (e.g. 30 days for a monthly diabetes "
                            "pack). They appear on the dashboard and under Refills a few days before they run out, "
                            "with a one-click WhatsApp reminder.", "muted", wrap=True))
        self.table = DataTable(["Medicine", "Times bought", "Units", "Last bought", "Refill every"], min_stretch=200)
        self.table.fit_columns({1: 110, 2: 80, 3: 140, 4: 120})
        self.table.activated_row.connect(lambda _r: self._set_plan())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.days = QSpinBox()
        self.days.setRange(1, 365)
        self.days.setValue(30)
        self.days.setSuffix(" days")
        row.addWidget(label("Refill every", "muted"))
        row.addWidget(self.days)
        row.addWidget(button("Set reminder", "primary", "bell", self._set_plan))
        row.addWidget(button("Stop reminder", "ghost", "x", self._stop))
        row.addWidget(button("Use suggested intervals", None, "refresh", self._suggest,
                             tooltip="Sets reminders from the average gap between this customer's purchases"))
        row.addStretch()
        imgs = db.rx_images(customer_id=customer_id)
        if imgs:
            row.addWidget(button(f"Prescription photos ({len(imgs)})", None, "camera", self._photos))
        row.addWidget(button("Close", None, None, self.accept))
        lay.addLayout(row)
        self._load()

    def _load(self):
        self.rows = self.db.customer_medicine_history(self.cid)
        self.table.set_rows([[r["medicine_name"], str(r["times"]), str(r["units"]), fmt_datetime_short(r["last_bought"]),
                              f"{r['refill_every']} days" if r["refill_every"] else "\u2014"] for r in self.rows],
                            keys=[r["medicine_id"] for r in self.rows], aligns={1: RIGHT, 2: RIGHT},
                            sort_values=[{1: r["times"], 2: r["units"], 3: r["last_bought"]} for r in self.rows])

    def _selected(self):
        mid = self.table.selected_key()
        if mid is None:
            QMessageBox.information(self, "Pick a medicine", "Select a medicine in the list first.")
        return mid

    def _set_plan(self):
        mid = self._selected()
        if mid:
            self.db.save_refill_plan(self.cid, mid, self.days.value())
            self._load()
            toast(self, "Refill reminder set")

    def _stop(self):
        mid = self._selected()
        if mid:
            self.db.stop_refill_plan(self.cid, mid)
            self._load()

    def _suggest(self):
        sug = self.db.suggest_refills(self.cid)
        if not sug:
            QMessageBox.information(self, "Not enough history",
                                    "Suggestions need a medicine bought on at least two different days.")
            return
        lines = "\n".join(f"\u2022 {s['medicine_name']}: every {s['suggested_days']} days" for s in sug)
        if QMessageBox.question(self, "Set these reminders?", lines) == QMessageBox.Yes:
            for s in sug:
                self.db.save_refill_plan(self.cid, s["medicine_id"], s["suggested_days"])
            self._load()

    def _photos(self):
        from ui.bill_tools import RxViewer
        RxViewer(self, self.db.rx_images(customer_id=self.cid), "Prescription photos").exec()

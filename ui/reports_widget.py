"""
reports_widget.py - Sales, GST, stock and compliance reports.

Rework notes:
  - Tabs follow the user's role. Before, a cashier ("daily sales only")
    could open stock valuation, GST, ABC analysis and the Schedule H1 /
    narcotics registers (patient names and ID references). Stock
    operators now see stock and reorder reports only.
  - Reports re-run when you open the page; before they ran once at login
    and then showed stale numbers until you clicked Run.
  - Every tab can export CSV (only three could). The sales CSV wrote the
    customer's internal ID instead of their name.
  - GST CGST/SGST split uses the same rule as invoices so they reconcile.
  - Date filters use local time (IST), and have quick presets.
  - Sales summary adds a payment-method breakdown for the day-end cash tally,
    and a Voided invoices tab shows what was cancelled and why.
"""
import csv
from datetime import datetime, timedelta, date

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QTabWidget, QDateEdit, QFileDialog, QMessageBox, QDialog,
)
from PySide6.QtCore import QDate, Qt, Signal

from db import Database
from auth import CurrentUser
from utils.gst_engine import split_tax
from ui.theme import Colors
from ui.components import (
    Page, Card, DataTable, Callout, label, button, hbox, toast, fmt_money, fmt_number, fmt_date,
    fmt_datetime_local, RIGHT,
)


class DateRange(QWidget):
    changed = Signal()

    PRESETS = ["Today", "Yesterday", "Last 7 days", "This month", "Last month", "Last 3 months", "Custom"]

    def __init__(self, default="Last 7 days", locked_today=False):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.preset = QComboBox()
        self.preset.addItems(self.PRESETS)
        self.d_from = QDateEdit(calendarPopup=True)
        self.d_to = QDateEdit(calendarPopup=True)
        for d in (self.d_from, self.d_to):
            d.setDisplayFormat("dd MMM yyyy")
            d.setMaximumDate(QDate.currentDate())
        lay.addWidget(self.preset)
        lay.addWidget(self.d_from)
        lay.addWidget(label("to", "muted"))
        lay.addWidget(self.d_to)
        self.preset.currentTextChanged.connect(self._apply_preset)
        self.d_from.dateChanged.connect(self._custom)
        self.d_to.dateChanged.connect(self._custom)
        self._applying = False
        self.preset.setCurrentText(default)
        self._apply_preset(default)
        if locked_today:
            self.preset.setCurrentText("Today")
            for w in (self.preset, self.d_from, self.d_to):
                w.setEnabled(False)
            self.setToolTip("Your role can view today's sales only.")

    def _apply_preset(self, name):
        today = QDate.currentDate()
        ranges = {
            "Today": (today, today),
            "Yesterday": (today.addDays(-1), today.addDays(-1)),
            "Last 7 days": (today.addDays(-6), today),
            "This month": (QDate(today.year(), today.month(), 1), today),
            "Last month": (QDate(today.year(), today.month(), 1).addMonths(-1),
                           QDate(today.year(), today.month(), 1).addDays(-1)),
            "Last 3 months": (today.addMonths(-3), today),
        }
        if name in ranges:
            self._applying = True
            self.d_from.setDate(ranges[name][0])
            self.d_to.setDate(ranges[name][1])
            self._applying = False
            self.changed.emit()

    def _custom(self):
        if self._applying:
            return
        if self.d_from.date() > self.d_to.date():
            self.d_to.setDate(self.d_from.date())
        self.preset.blockSignals(True)
        self.preset.setCurrentText("Custom")
        self.preset.blockSignals(False)
        self.changed.emit()

    def range(self):
        return self.d_from.date().toString("yyyy-MM-dd"), self.d_to.date().toString("yyyy-MM-dd")

    def label_text(self):
        return f"{self.d_from.date().toString('dd MMM yyyy')} – {self.d_to.date().toString('dd MMM yyyy')}"


def export_table_csv(parent, table, default_name):
    if table.rowCount() == 0:
        toast(parent, "Nothing to export — the report is empty.", "warning")
        return
    path, _ = QFileDialog.getSaveFileName(parent, "Export CSV", default_name, "CSV Files (*.csv)")
    if not path:
        return
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([table.horizontalHeaderItem(c).text() for c in range(table.columnCount())])
        for r in range(table.rowCount()):
            w.writerow([(table.item(r, c).text() if table.item(r, c) else "") for c in range(table.columnCount())])
    toast(parent, f"Exported {table.rowCount()} row(s)")


class _ReportTab(QWidget):
    """Shared layout: [date range] [run] ... [export] / summary / table."""

    def __init__(self, owner, headers, stretch_col=0, date_default=None, locked_today=False,
                 export_name="report.csv", empty="No records for this period.", intro=None):
        super().__init__()
        self.owner = owner
        self.db = owner.db
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        if intro:
            lay.addWidget(label(intro, "muted", wrap=True))
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.dates = None
        if date_default:
            self.dates = DateRange(date_default, locked_today)
            self.dates.changed.connect(self.run)
            bar.addWidget(self.dates)
        bar.addWidget(button("Refresh", None, "refresh", self.run))
        bar.addStretch()
        self.extra_actions = bar
        bar.addWidget(button("Export CSV", None, "download",
                             lambda: export_table_csv(self, self.table, export_name)))
        lay.addLayout(bar)
        self.summary = QHBoxLayout()
        self.summary.setSpacing(10)
        lay.addLayout(self.summary)
        self.table = DataTable(headers, stretch_col=stretch_col, empty_text=empty)
        lay.addWidget(self.table, 1)
        self._chips = []

    def set_summary(self, items):
        """items: list of (label, value) shown as small cards above the table."""
        for c in self._chips:
            c.setParent(None)
            c.deleteLater()
        self._chips = []
        for text, value in items:
            card = Card(padding=12, spacing=2)
            card.body.addWidget(label(text.upper(), "overline"))
            v = label(value, "h2")
            card.body.addWidget(v)
            self.summary.addWidget(card)
            self._chips.append(card)
        stretch = QWidget()
        self.summary.addWidget(stretch, 1)
        self._chips.append(stretch)

    def run(self):
        pass


class SalesTab(_ReportTab):
    def __init__(self, owner):
        locked = not CurrentUser.can("reports_all")
        super().__init__(owner, ["Invoice", "Date & time", "Customer", "Payment", "Status", "Taxable", "GST", "Total"],
                         stretch_col=2, date_default="Today" if locked else "Last 7 days", locked_today=locked,
                         export_name="sales_report.csv", empty="No bills in this period.")
        self.table.fit_columns({0: 120, 1: 190, 3: 90, 4: 90, 5: 110, 6: 90, 7: 110})
        self.table.activated_row.connect(self._open_bill)
        self.table.setToolTip("Double-click a bill to reprint or share it")

    def _open_bill(self, row):
        item = self.table.item(row, 0)
        if item:
            from ui.bill_tools import BillFinderDialog
            BillFinderDialog(self, self.db, item.text()).exec()

    def run(self):
        d_from, d_to = self.dates.range()
        rows = self.db.query(
            """SELECT s.*, c.name AS customer_name FROM sales s
               LEFT JOIN customers c ON c.id = s.customer_id
               WHERE date(s.created_at, 'localtime') BETWEEN ? AND ? AND s.voided = 0
               ORDER BY s.created_at DESC""", (d_from, d_to))
        tones = {"Paid": "success", "Partial": "warning", "Credit": "recalled"}
        self.table.set_rows(
            [[r["invoice_number"], fmt_datetime_local(r["created_at"]), r["customer_name"] or "Walk-in",
              r["payment_method"] or "-", r["payment_status"] or "-", fmt_number(r["subtotal"]),
              fmt_number(r["cgst_total"] + r["sgst_total"]), fmt_number(r["grand_total"])] for r in rows],
            statuses=[{4: tones.get(r["payment_status"], "neutral")} for r in rows],
            sort_values=[{1: r["created_at"], 5: r["subtotal"], 6: r["cgst_total"] + r["sgst_total"],
                          7: r["grand_total"]} for r in rows],
            aligns={5: RIGHT, 6: RIGHT, 7: RIGHT})
        total = sum(r["grand_total"] for r in rows)
        tax = sum(r["cgst_total"] + r["sgst_total"] for r in rows)
        by_method = {}
        for r in rows:
            by_method[r["payment_method"] or "Other"] = by_method.get(r["payment_method"] or "Other", 0) + (r["amount_paid"] or 0)
        outstanding = sum(max(0, r["grand_total"] - (r["amount_paid"] or 0) - (r["points_value"] or 0)) for r in rows)
        items = [("Bills", str(len(rows))), ("Revenue", fmt_money(total)), ("GST collected", fmt_money(tax))]
        for m in ("Cash", "UPI", "Card"):
            if by_method.get(m):
                items.append((f"{m} received", fmt_money(by_method[m])))
        if outstanding:
            items.append(("Unpaid / credit", fmt_money(outstanding)))
        self.set_summary(items)


class VoidedTab(_ReportTab):
    def __init__(self, owner):
        super().__init__(owner, ["Invoice", "Voided on", "Voided by", "Reason", "Amount"], stretch_col=3,
                         date_default="Last 3 months", export_name="voided_invoices.csv",
                         empty="No invoices were voided in this period.")
        self.table.fit_columns({0: 120, 1: 190, 2: 130, 4: 110})

    def run(self):
        rows = self.db.voided_sales_report(*self.dates.range())
        self.table.set_rows([[r["invoice_number"], fmt_datetime_local(r["voided_at"]), r["voided_by_username"] or "-",
                              r["void_reason"] or "-", fmt_number(r["grand_total"])] for r in rows],
                            aligns={4: RIGHT})
        self.set_summary([("Voided", str(len(rows))), ("Value", fmt_money(sum(r["grand_total"] for r in rows)))])


class GstTab(_ReportTab):
    def __init__(self, owner):
        super().__init__(owner, ["HSN code", "GST %", "Taxable value", "CGST", "SGST", "Total tax", "Invoice value", "Returns deducted"],
                         stretch_col=0, date_default="This month", export_name="gst_report.csv",
                         empty="No taxable sales in this period.",
                         intro="Outward supplies grouped by HSN and rate (for GSTR-1 table 12), net of customer "
                               "returns made in the period. Voided bills are excluded.")
        self.extra_actions.insertWidget(self.extra_actions.count() - 1,
                                        button("Export PDF", None, "printer", self.export_pdf))
        self._rows = []

    def run(self):
        rows = self.db.gst_by_hsn(*self.dates.range())
        self._rows = rows
        display = []
        for r in rows:
            cgst, sgst = split_tax(r["tax"])
            display.append([r["hsn"], f"{r['rate']:g}", fmt_number(r["taxable"]), fmt_number(cgst),
                            fmt_number(sgst), fmt_number(r["tax"]), fmt_number(r["total"]),
                            fmt_number(r["returned"]) if r["returned"] else ""])
        self.table.set_rows(display, aligns={c: RIGHT for c in range(1, 8)},
                            sort_values=[{2: r["taxable"], 5: r["tax"], 6: r["total"], 7: r["returned"]} for r in rows])
        taxable = sum(r["taxable"] or 0 for r in rows)
        tax = sum(r["tax"] or 0 for r in rows)
        cgst, sgst = split_tax(tax)
        self.set_summary([("Taxable value", fmt_money(taxable)), ("CGST", fmt_money(cgst)),
                          ("SGST", fmt_money(sgst)), ("Total tax", fmt_money(tax))])

    def export_pdf(self):
        if not self._rows:
            toast(self, "Nothing to export — the report is empty.", "warning")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF", "gst_report.pdf", "PDF Files (*.pdf)")
        if not path:
            return
        from utils.report_pdf import generate_table_report_pdf
        headers = [self.table.horizontalHeaderItem(c).text() for c in range(self.table.columnCount())]
        rows = [[self.table.item(r, c).text() for c in range(self.table.columnCount())]
                for r in range(self.table.rowCount())]
        taxable = sum(r["taxable"] or 0 for r in self._rows)
        tax = sum(r["tax"] or 0 for r in self._rows)
        try:
            generate_table_report_pdf(title="GST Report", subtitle=self.dates.label_text(), headers=headers,
                                      rows=rows, out_path=path,
                                      summary_lines=[f"<b>Total taxable value:</b> {taxable:.2f}",
                                                     f"<b>Total tax:</b> {tax:.2f}"])
            toast(self, "GST report PDF saved")
        except Exception as exc:
            QMessageBox.warning(self, "Export failed", str(exc))


class StockTab(_ReportTab):
    def __init__(self, owner):
        super().__init__(owner, ["Medicine", "Sellable qty", "Avg purchase price", "Value at cost", "Value at MRP"],
                         stretch_col=0, export_name="stock_valuation.csv", empty="No sellable stock.",
                         intro="Sellable stock only (not expired, not recalled).")
        self.table.fit_columns({1: 110, 2: 150, 3: 140, 4: 140})

    def run(self):
        rows = self.db.query(
            """SELECT m.medicine_name, SUM(b.quantity) AS qty,
                      SUM(b.quantity * b.purchase_price) / NULLIF(SUM(b.quantity), 0) AS avg_pp,
                      SUM(b.quantity * b.purchase_price) AS value_pp, SUM(b.quantity * b.mrp) AS value_mrp
               FROM medicines m JOIN batches b ON b.medicine_id = m.id
               WHERE b.archived = 0 AND b.recalled = 0 AND b.expiry_date >= ?
               GROUP BY m.id HAVING qty > 0 ORDER BY value_pp DESC""", (datetime.now().strftime("%Y-%m-%d"),))
        self.table.set_rows(
            [[r["medicine_name"], str(r["qty"]), fmt_number(r["avg_pp"] or 0), fmt_number(r["value_pp"] or 0),
              fmt_number(r["value_mrp"] or 0)] for r in rows],
            sort_values=[{1: r["qty"], 2: r["avg_pp"] or 0, 3: r["value_pp"] or 0, 4: r["value_mrp"] or 0} for r in rows],
            aligns={1: RIGHT, 2: RIGHT, 3: RIGHT, 4: RIGHT})
        self.set_summary([("Medicines", str(len(rows))),
                          ("Value at cost", fmt_money(sum(r["value_pp"] or 0 for r in rows))),
                          ("Value at MRP", fmt_money(sum(r["value_mrp"] or 0 for r in rows)))])


class ReorderTab(_ReportTab):
    def __init__(self, owner):
        super().__init__(owner, ["Medicine", "In stock", "Minimum", "Sold (30 days)", "Nearest expiry", "Suggested order"],
                         stretch_col=0, export_name="reorder_suggestions.csv",
                         empty="Nothing to reorder right now.",
                         intro="Medicines at or below minimum stock, or with batches expiring soon, with a suggested "
                               "order quantity based on the last 30 days of sales.")
        self.table.fit_columns({1: 90, 2: 90, 3: 120, 4: 130, 5: 140})
        self.extra_actions.insertWidget(self.extra_actions.count() - 1,
                                        button("Create purchase orders", "primary", "box",
                                               lambda: PurchaseOrderDialog(self, self.db).exec()))

    def run(self):
        rows = self.db.reorder_suggestions()
        self.table.set_rows(
            [[r["medicine_name"], str(r["current_stock"]), str(r["minimum_stock"]), str(r["sold_last_30d"]),
              fmt_date(r["nearest_expiry"]) if r["nearest_expiry"] else "-",
              str(max(0, round(r["suggested_reorder_qty"] or 0)))] for r in rows],
            sort_values=[{1: r["current_stock"], 2: r["minimum_stock"], 3: r["sold_last_30d"],
                          4: r["nearest_expiry"] or "", 5: r["suggested_reorder_qty"] or 0} for r in rows],
            colors=[{1: Colors.DANGER} if (r["current_stock"] or 0) <= 0 else {} for r in rows],
            aligns={1: RIGHT, 2: RIGHT, 3: RIGHT, 5: RIGHT})
        self.set_summary([("To reorder", str(len(rows)))])


class ProfitTab(_ReportTab):
    """2.2: what the pharmacy actually earned. Sales without GST minus what
    that stock cost (purchase price after the supplier's discount), net of
    returns. Bills of stock entered without a purchase price are shown
    separately instead of counting as 100% profit."""

    def __init__(self, owner):
        super().__init__(owner, ["Date", "Bills", "Sales (no GST)", "Cost", "Gross profit", "Margin"],
                         stretch_col=0, date_default="This month", export_name="profit.csv",
                         empty="No sales in this period.",
                         intro="Gross profit = sales without GST \u2212 what the stock cost you, after returns. "
                               "Rent, salaries and other expenses aren't included.")
        from ui.components import SegmentedControl
        self.view = SegmentedControl(["By day", "By medicine"], "By day")
        self.view.changed.connect(lambda _v: self.run())
        self.extra_actions.insertWidget(1, self.view)
        self.table.fit_columns({1: 80, 2: 140, 3: 120, 4: 130, 5: 90})
        self.warning = Callout("warning", None, "")
        self.layout().insertWidget(2, self.warning)
        self.warning.hide()

    def run(self):
        d_from, d_to = self.dates.range()
        days = self.db.profit_report(d_from, d_to)
        sales = sum(r["sales"] for r in days)
        cost = sum(r["cost"] for r in days)
        profit = sum(r["profit"] for r in days)
        no_cost = sum(r["no_cost_sales"] for r in days)
        costed = sales - no_cost
        self.set_summary([("Sales (no GST)", fmt_money(sales)), ("Cost of stock sold", fmt_money(cost)),
                          ("Gross profit", fmt_money(profit)),
                          ("Margin", f"{profit / costed * 100:.1f}%" if costed > 0 else "-")])
        if no_cost > 0.5:
            self.warning.set_text(f"{fmt_money(no_cost)} of sales came from stock entered without a purchase price, "
                                  f"so its profit can't be worked out and is left out above. Add purchase prices in "
                                  f"Inventory \u2192 Edit batch.")
            self.warning.show()
        else:
            self.warning.hide()
        if self.view.value() == "By day":
            self._set_headers(["Date", "Bills", "Sales (no GST)", "Cost", "Gross profit", "Margin"])
            self.table.set_rows(
                [[fmt_date(r["date"]), str(r["bills"]), fmt_number(r["sales"]), fmt_number(r["cost"]),
                  fmt_number(r["profit"]), f"{r['margin_pct']:.1f}%" if r["margin_pct"] is not None else "-"]
                 for r in reversed(days)],
                sort_values=[{0: r["date"], 1: r["bills"], 2: r["sales"], 3: r["cost"], 4: r["profit"],
                              5: r["margin_pct"] or 0} for r in reversed(days)],
                colors=[{4: Colors.DANGER} if r["profit"] < 0 else {} for r in reversed(days)],
                aligns={c: RIGHT for c in range(1, 6)})
        else:
            rows = self.db.profit_by_medicine(d_from, d_to)
            self._set_headers(["Medicine", "Units", "Sales (no GST)", "Cost", "Gross profit", "Margin"])
            out = []
            for r in rows:
                margin = (f"{r['profit'] / r['sales'] * 100:.1f}%" if r["profit"] is not None and r["sales"]
                          and not r["uncosted_lines"] else ("no cost" if r["cost"] is None else "part"))
                out.append([r["medicine_name"], str(r["qty"]), fmt_number(r["sales"] or 0),
                            fmt_number(r["cost"]) if r["cost"] is not None else "-",
                            fmt_number(r["profit"]) if r["profit"] is not None else "-", margin])
            self.table.set_rows(out, sort_values=[{1: r["qty"], 2: r["sales"] or 0, 3: r["cost"] or 0,
                                                   4: r["profit"] or 0} for r in rows],
                                colors=[{4: Colors.DANGER} if (r["profit"] or 0) < 0 else {} for r in rows],
                                aligns={c: RIGHT for c in range(1, 6)})

    def _set_headers(self, headers):
        for i, h in enumerate(headers):
            item = self.table.horizontalHeaderItem(i)
            if item:
                item.setText(h)


class PurchaseOrderDialog(QDialog):
    """Turns the reorder list into one purchase order per supplier, ready to
    send on WhatsApp or copy (2.2)."""

    def __init__(self, parent, db):
        super().__init__(parent)
        from PySide6.QtWidgets import QPlainTextEdit, QComboBox
        self.db = db
        self.setWindowTitle("Purchase orders")
        self.resize(720, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)
        lay.addWidget(label("Purchase orders", "h2"))
        lay.addWidget(label("One order per supplier, from the medicines each one last supplied. Edit the text if "
                            "you like, then send it on WhatsApp or copy it.", "muted", wrap=True))
        self.groups = db.purchase_order_lines()
        self.supplier = QComboBox()
        for name, g in self.groups.items():
            self.supplier.addItem(f"{name}  ({len(g['lines'])} item{'s' if len(g['lines']) != 1 else ''})", name)
        self.supplier.currentIndexChanged.connect(self._show)
        lay.addWidget(self.supplier)
        self.text = QPlainTextEdit()
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.phone_note = label("", "caption", wrap=True)
        row.addWidget(self.phone_note, 1)
        row.addWidget(button("Copy", None, None, self._copy))
        self.wa_btn = button("Send on WhatsApp", "primary", "download", self._whatsapp)
        row.addWidget(self.wa_btn)
        row.addWidget(button("Close", "ghost", None, self.accept))
        lay.addLayout(row)
        if not self.groups:
            self.text.setPlainText("Nothing needs reordering right now.")
            self.wa_btn.setEnabled(False)
        self._show()

    def _current(self):
        name = self.supplier.currentData()
        return name, self.groups.get(name)

    def _show(self, *_):
        name, g = self._current()
        if not g:
            return
        self.text.setPlainText(self.db.purchase_order_text(name, g["lines"]))
        phone = (g["supplier"] or {}).get("phone") if g["supplier"] else None
        self.wa_btn.setEnabled(True)
        self.phone_note.setText(f"WhatsApp to {phone}" if phone else
                                "No phone number saved for this supplier: WhatsApp will ask you to pick the chat. "
                                "Add the number in Suppliers.")

    def _copy(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(self.text.toPlainText())
        toast(self, "Order copied")

    def _whatsapp(self):
        from urllib.parse import quote
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from ui.customers_widget import whatsapp_url
        name, g = self._current()
        phone = (g["supplier"] or {}).get("phone") if g and g["supplier"] else None
        url = whatsapp_url(phone, self.text.toPlainText()) if phone else None
        url = url or f"https://wa.me/?text={quote(self.text.toPlainText())}"
        QDesktopServices.openUrl(QUrl(url))
        self.db.log_activity(CurrentUser.id(), "PURCHASE_ORDER_SENT", name)


class AbcTab(_ReportTab):
    def __init__(self, owner):
        super().__init__(owner, ["Medicine", "Revenue", "Units sold", "% of revenue", "Cumulative %", "Class"],
                         stretch_col=0, date_default="Last 3 months", export_name="abc_analysis.csv",
                         empty="No sales in this period.",
                         intro="A = medicines making the top 70% of revenue, B = the next 20%, C = slow movers. "
                               "Keep A items in stock first.")
        self.table.fit_columns({1: 120, 2: 100, 3: 110, 4: 110, 5: 80})

    def run(self):
        rows = self.db.abc_analysis(*self.dates.range())
        tones = {"A": "success", "B": "warning", "C": "neutral"}
        self.table.set_rows(
            [[r["medicine_name"], fmt_number(r["revenue"]), str(r["units_sold"]), f"{r['pct_of_revenue']:.1f}%",
              f"{r['cumulative_pct']:.1f}%", r["class"]] for r in rows],
            statuses=[{5: tones.get(r["class"], "neutral")} for r in rows],
            sort_values=[{1: r["revenue"], 2: r["units_sold"], 3: r["pct_of_revenue"], 4: r["cumulative_pct"]} for r in rows],
            aligns={1: RIGHT, 2: RIGHT, 3: RIGHT, 4: RIGHT})
        counts = {k: sum(1 for r in rows if r["class"] == k) for k in "ABC"}
        self.set_summary([("Class A", str(counts["A"])), ("Class B", str(counts["B"])), ("Class C", str(counts["C"]))])


class NearExpiryTab(_ReportTab):
    """Stock that will expire soon, while it can still be sold or returned."""

    def __init__(self, owner):
        super().__init__(owner, ["Medicine", "Batch", "Expiry", "Days left", "Qty", "Supplier", "Value at cost"],
                         stretch_col=0, export_name="near_expiry.csv", empty="Nothing expires in this window.",
                         intro="Sell these first, or return them to the supplier before the return window closes "
                               "(most distributors accept returns up to 1–3 months before expiry).")
        from ui.components import SegmentedControl
        self.window = SegmentedControl(["30 days", "60 days", "90 days", "180 days"], "90 days")
        self.window.changed.connect(lambda _v: self.run())
        self.extra_actions.insertWidget(0, self.window)
        self.extra_actions.insertWidget(self.extra_actions.count() - 1,
                                        button("Return to supplier", None, "returns",
                                               lambda: self.window_go("purchases", tab="Return to supplier")))
        self.table.fit_columns({1: 110, 2: 100, 3: 90, 4: 70, 5: 170, 6: 120})

    def window_go(self, key, **nav):
        self.window_widget().go(key, **nav)

    def window_widget(self):
        return QWidget.window(self)

    def run(self):
        days = int(self.window.value().split()[0])
        rows = self.db.near_expiry(days)
        sup = {}
        for r in self.db.query("SELECT batch_id, s.name FROM purchase_items pi JOIN purchases p ON p.id = pi.purchase_id "
                               "JOIN suppliers s ON s.id = p.supplier_id ORDER BY pi.id"):
            sup[r["batch_id"]] = r["name"]
        self.table.set_rows(
            [[r["medicine_name"], r["batch_number"] or "-", fmt_date(r["expiry_date"]), str(r["days_left"]), str(r["quantity"]),
              sup.get(r["id"], ""),
              fmt_number(r["value_at_cost"] or 0)] for r in rows],
            sort_values=[{2: r["expiry_date"], 3: r["days_left"], 4: r["quantity"], 6: r["value_at_cost"] or 0} for r in rows],
            statuses=[{3: "danger" if r["days_left"] <= 30 else ("warning" if r["days_left"] <= 60 else "neutral")} for r in rows],
            aligns={3: RIGHT, 4: RIGHT, 6: RIGHT})
        self.set_summary([("Batches", str(len(rows))), ("Units", str(sum(r["quantity"] for r in rows))),
                          ("Value at cost", fmt_money(sum(r["value_at_cost"] or 0 for r in rows)))])


class ReturnsTab(_ReportTab):
    def __init__(self, owner):
        super().__init__(owner, ["Return no.", "Date", "Against invoice", "Reason", "Refund via", "Refund"],
                         stretch_col=3, date_default="This month", export_name="returns_report.csv",
                         empty="No returns in this period.")
        self.table.fit_columns({0: 110, 1: 190, 2: 130, 4: 110, 5: 110})

    def run(self):
        rows = self.db.returns_report(*self.dates.range())
        self.table.set_rows([[r["return_number"], fmt_datetime_local(r["created_at"]), r["invoice_number"], r["reason"],
                              r["refund_method"] or "-", fmt_number(r["refund_amount"])] for r in rows],
                            aligns={5: RIGHT})
        self.set_summary([("Returns", str(len(rows))),
                          ("Refunded", fmt_money(sum(r["refund_amount"] or 0 for r in rows)))])


class ComplianceTab(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.db = owner.db
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(label("Schedule H1 and Schedule X (narcotics) dispensing records. Keep for audit — confirm "
                            "the exact retention period with your State Drug Control authority.", "muted", wrap=True))
        bar = QHBoxLayout()
        self.dates = DateRange("This month")
        self.dates.changed.connect(self.run)
        bar.addWidget(self.dates)
        bar.addWidget(button("Refresh", None, "refresh", self.run))
        bar.addStretch()
        bar.addWidget(button("Export H1 CSV", None, "download",
                             lambda: export_table_csv(self, self.h1_table, "schedule_h1_register.csv")))
        bar.addWidget(button("Export narcotics CSV", None, "download",
                             lambda: export_table_csv(self, self.narcotics_table, "narcotics_register.csv")))
        lay.addLayout(bar)
        lay.addWidget(label("Schedule H1 register", "h3"))
        self.h1_table = DataTable(["Date", "Invoice", "Medicine", "Qty", "Patient", "Doctor (reg. no.)"], stretch_col=2,
                                  empty_text="No Schedule H1 sales in this period.")
        lay.addWidget(self.h1_table, 1)
        lay.addWidget(label("Narcotics (Schedule X) register", "h3"))
        self.narcotics_table = DataTable(["Date", "Invoice", "Medicine", "Qty", "Balance after", "Patient (ID ref.)",
                                          "Doctor (reg. no.)"], stretch_col=2,
                                         empty_text="No Schedule X sales in this period.")
        lay.addWidget(self.narcotics_table, 1)

    def run(self):
        d = self.dates.range()
        h1 = self.db.h1_register_report(*d)
        self.h1_table.set_rows([[fmt_datetime_local(r["created_at"]), r["invoice_number"], r["medicine_name"],
                                 str(r["quantity"]), r["patient_name"],
                                 f"{r['doctor_name']} ({r['doctor_registration_no']})"] for r in h1])
        nx = self.db.narcotics_register_report(*d)
        self.narcotics_table.set_rows([[fmt_datetime_local(r["created_at"]), r["invoice_number"], r["medicine_name"],
                                        str(r["quantity"]), str(r["balance_after"]),
                                        f"{r['patient_name']} ({r['patient_id_reference']})",
                                        f"{r['doctor_name']} ({r['doctor_registration_no']})"] for r in nx])


class DayEndTab(QWidget):
    """Day-end closing: expected cash vs counted cash (2.0, R4)."""

    def __init__(self, owner):
        super().__init__()
        self.db = owner.db
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        bar = QHBoxLayout()
        self.day = QDateEdit(calendarPopup=True)
        self.day.setDisplayFormat("dd MMM yyyy")
        self.day.setMaximumDate(QDate.currentDate())
        self.day.setDate(QDate.currentDate())
        self.day.dateChanged.connect(lambda _d: self.run())
        bar.addWidget(label("Day", "field"))
        bar.addWidget(self.day)
        bar.addWidget(button("Refresh", None, "refresh", self.run))
        bar.addStretch()
        lay.addLayout(bar)
        self.cards = QHBoxLayout()
        self.cards.setSpacing(10)
        lay.addLayout(self.cards)
        self._chips = []
        cols = QHBoxLayout()
        cols.setSpacing(14)
        self.money_table = DataTable(["Payment method", "Bills", "Billed", "Received now", "Refunds", "Credit collected"],
                                     stretch_col=0, sortable=False, row_height=34, empty_text="No sales on this day.",
                                     min_stretch=120)
        self.money_table.fit_columns({1: 60, 2: 100, 3: 110, 4: 90, 5: 120})
        cols.addWidget(self.money_table, 3)
        close = Card("Close the day", "Count the cash in the drawer and record it.", icon_name="rupee")
        self.expected = label("", "h2")
        close.body.addWidget(label("EXPECTED CASH IN DRAWER", "overline"))
        close.body.addWidget(self.expected)
        close.body.addWidget(label("Cash bills + cash paid on credit bills + credit collected in cash \u2212 cash refunds. "
                                   "Add your opening float yourself.", "caption", wrap=True))
        from PySide6.QtWidgets import QDoubleSpinBox, QLineEdit
        self.counted = QDoubleSpinBox()
        self.counted.setRange(0, 100_000_000)
        self.counted.setDecimals(2)
        self.counted.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.counted.setAlignment(Qt.AlignRight)
        self.counted.valueChanged.connect(self._diff)
        self.note = QLineEdit()
        self.note.setPlaceholderText("Note, e.g. reason for a difference")
        from ui.components import Field, FormGrid
        g = FormGrid(1)
        g.add(Field("Counted cash", self.counted))
        g.add(Field("Note", self.note))
        close.body.addLayout(g)
        self.diff_label = label("", "h3")
        close.body.addWidget(self.diff_label)
        self.saved_label = label("", "caption", wrap=True)
        close.body.addWidget(self.saved_label)
        close.body.addStretch()
        self.close_btn = button("Save day-end closing", "primary", "check", self.save)
        close.body.addWidget(self.close_btn)
        close.setFixedWidth(330)
        cols.addWidget(close)
        lay.addLayout(cols, 1)
        self._summary = None
        self.close_btn.setEnabled(CurrentUser.can("reports_all"))

    def _set_cards(self, items):
        for c in self._chips:
            c.setParent(None)
            c.deleteLater()
        self._chips = []
        for text, value in items:
            card = Card(padding=12, spacing=2)
            card.body.addWidget(label(text.upper(), "overline"))
            card.body.addWidget(label(value, "h2"))
            self.cards.addWidget(card)
            self._chips.append(card)
        sp = QWidget()
        self.cards.addWidget(sp, 1)
        self._chips.append(sp)

    def run(self):
        day = self.day.date().toString("yyyy-MM-dd")
        s = self.db.day_summary(day)
        self._summary = s
        methods = {}
        for r in s["sales"]:
            m = methods.setdefault(r["method"] or "Other", [0, 0, 0, 0, 0])
            m[0] += r["bills"]; m[1] += r["total"] or 0; m[2] += r["paid"] or 0
        for r in s["refunds"]:
            methods.setdefault(r["method"] or "Cash", [0, 0, 0, 0, 0])[3] += r["total"] or 0
        for r in s["collections"]:
            methods.setdefault(r["method"], [0, 0, 0, 0, 0])[4] += r["total"] or 0
        order = ["Cash", "UPI", "Card", "Credit", "Credit Note"]
        keys = sorted(methods, key=lambda k: order.index(k) if k in order else 99)
        self.money_table.set_rows([[k, str(methods[k][0]), fmt_number(methods[k][1]), fmt_number(methods[k][2]),
                                    fmt_number(methods[k][3]) if methods[k][3] else "",
                                    fmt_number(methods[k][4]) if methods[k][4] else ""] for k in keys],
                                  aligns={1: RIGHT, 2: RIGHT, 3: RIGHT, 4: RIGHT, 5: RIGHT})
        self._set_cards([("Bills", str(s["bills"])), ("Revenue", fmt_money(s["revenue"])),
                         ("Given on credit", fmt_money(s["credit_given"])),
                         *([("Paid with points", fmt_money(s["points_redeemed_value"]))] if s.get("points_redeemed_value") else []),
                         ("Voided", f"{s['voided']['n']} \u00b7 {fmt_money(s['voided']['total'])}")])
        self.expected.setText(fmt_money(s["expected_cash"]))
        c = s["closing"]
        if c:
            self.counted.setValue(c["counted_cash"])
            self.note.setText(c["notes"] or "")
            self.saved_label.setText(f"Closed earlier: counted {fmt_money(c['counted_cash'])} against expected "
                                     f"{fmt_money(c['expected_cash'])}. Saving again replaces it.")
        else:
            self.counted.setValue(0)
            self.note.clear()
            self.saved_label.setText("Not closed yet.")
        self._diff()

    def _diff(self):
        if not self._summary:
            return
        d = round(self.counted.value() - self._summary["expected_cash"], 2)
        if self.counted.value() == 0:
            self.diff_label.setText("")
        elif abs(d) < 0.005:
            self.diff_label.setText("Drawer matches \u2714")
            self.diff_label.setStyleSheet(f"color: {Colors.SUCCESS};")
        else:
            self.diff_label.setText(f"{'Excess' if d > 0 else 'Short'} by {fmt_money(abs(d))}")
            self.diff_label.setStyleSheet(f"color: {Colors.DANGER if d < 0 else Colors.WARNING};")

    def save(self):
        day = self.day.date().toString("yyyy-MM-dd")
        d = self.db.save_day_closing(day, self.counted.value(), self.note.text(), CurrentUser.id())
        toast(self, "Day closed" + ("" if abs(d) < 0.005 else f" \u00b7 difference {fmt_money(d)}"),
              "success" if abs(d) < 0.005 else "warning")
        self.run()


class GstSummaryTab(_ReportTab):
    """Output tax (sales less returns) vs input tax (purchases) by rate (2.0, R5)."""

    def __init__(self, owner):
        super().__init__(owner, ["GST %", "Sales taxable", "Output tax", "Purchases taxable", "Input tax",
                                 "Net payable", "CGST", "SGST"],
                         stretch_col=0, date_default="Last month", export_name="gst_summary.csv",
                         empty="No sales or purchases in this period.",
                         intro="For GSTR-3B: output tax on sales (less returns) minus input tax on purchase invoices "
                               "entered in Purchases. A negative net means input credit carried forward. Check with "
                               "your accountant before filing.")
        self.table._min_stretch = 70
        self.table.fit_columns({1: 130, 2: 110, 3: 140, 4: 110, 5: 120, 6: 100, 7: 100})
        self.extra_actions.insertWidget(self.extra_actions.count() - 1,
                                        button("Export for accountant (Excel)", "primary", "download", self.export_xlsx))

    def export_xlsx(self):
        d_from, d_to = self.dates.range()
        path, _ = QFileDialog.getSaveFileName(self, "Save accountant workbook", f"GST-{d_from}-to-{d_to}.xlsx",
                                              "Excel workbook (*.xlsx)")
        if not path:
            return
        from utils.accountant_export import export_accountant_workbook
        try:
            export_accountant_workbook(self.db, d_from, d_to, path)
        except PermissionError:
            QMessageBox.warning(self, "Couldn't save", "The file is open in Excel. Close it and try again.")
            return
        except Exception as exc:
            QMessageBox.warning(self, "Couldn't save", str(exc))
            return
        toast(self, "Accountant workbook saved: sales, items, credit notes, purchases, B2B, B2CS, HSN, documents")

    def run(self):
        rows = self.db.gst_summary(*self.dates.range())
        display = []
        for r in rows:
            cg, sg = split_tax(r["net_tax"])
            display.append([f"{r['rate']:g}%", fmt_number(r["out_taxable"]), fmt_number(r["out_tax"]),
                            fmt_number(r["in_taxable"]), fmt_number(r["in_tax"]), fmt_number(r["net_tax"]),
                            fmt_number(cg), fmt_number(sg)])
        self.table.set_rows(display, aligns={c: RIGHT for c in range(8)},
                            colors=[{5: Colors.SUCCESS} if r["net_tax"] < 0 else {} for r in rows])
        out_tax = sum(r["out_tax"] for r in rows)
        in_tax = sum(r["in_tax"] for r in rows)
        net = out_tax - in_tax
        self.set_summary([("Output tax", fmt_money(out_tax)), ("Input credit", fmt_money(in_tax)),
                          ("Net payable" if net >= 0 else "Credit carried forward", fmt_money(abs(net)))])


class ReportsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Reports", "Sales, GST, stock and compliance.")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.tabs = QTabWidget()
        self._tab_keys = []
        all_ = CurrentUser.can("reports_all")
        stock = all_ or CurrentUser.can("reports_stock")
        sales = all_ or CurrentUser.can("reports_daily_sales")
        spec = [
            ("Sales", SalesTab, sales), ("Profit", ProfitTab, all_), ("Day-end", DayEndTab, all_),
            ("GST summary", GstSummaryTab, all_),
            ("GST by HSN", GstTab, all_), ("Returns", ReturnsTab, all_),
            ("Voided", VoidedTab, all_), ("Stock value", StockTab, stock), ("Reorder", ReorderTab, stock),
            ("Near expiry", NearExpiryTab, stock),
            ("ABC analysis", AbcTab, all_), ("Compliance registers", ComplianceTab, all_),
        ]
        for name, cls, allowed in spec:
            if allowed:
                self.tabs.addTab(cls(self), name)
                self._tab_keys.append(name)
        if not CurrentUser.can("reports_all") and sales:
            page.body.addWidget(Callout("info", None, "Your role can see today's sales. Ask an admin for other reports."))
        self.tabs.currentChanged.connect(lambda _i: self._run_current())
        page.body.addWidget(self.tabs, 1)

    def _run_current(self):
        w = self.tabs.currentWidget()
        if w is not None:
            try:
                w.run()
            except Exception as exc:
                QMessageBox.warning(self, "Report failed", str(exc))

    def refresh(self):
        self._run_current()

    def apply_nav(self, tab=None, **_):
        if tab in self._tab_keys:
            self.tabs.setCurrentIndex(self._tab_keys.index(tab))

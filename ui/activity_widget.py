"""
activity_widget.py - Read-only audit trail (2.0, review item R8).
Every bill, void, stock change, price edit, login and setting change was
already logged; this screen makes it visible to the owner.
"""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QComboBox

from db import Database
from ui.components import Page, DataTable, SearchBox, label, button, fmt_datetime_local
from ui.reports_widget import DateRange, export_table_csv

TONES = {"INVOICE_VOIDED": "danger", "DRUG_RECALLED": "danger", "STOCK_ADJUSTED": "warning",
         "SUPPLIER_RETURN": "warning", "USER_DEACTIVATED": "warning", "PASSWORD_RESET": "warning",
         "SETTINGS_UPDATED": "info", "LOGIN": "neutral", "BILL_CREATED": "success", "PURCHASE_RECORDED": "success",
         "CREDIT_COLLECTED": "success", "DAY_CLOSED": "info", "RESTORE_BACKUP": "danger"}


class ActivityWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Activity log", "Who did what, and when. Read-only.")
        page.add_action(button("Export CSV", None, "download",
                               lambda: export_table_csv(self, self.table, "activity_log.csv")))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.dates = DateRange("Last 7 days")
        self.dates.changed.connect(self.refresh)
        self.user = QComboBox()
        self.action = QComboBox()
        self.user.currentIndexChanged.connect(lambda _i: self.refresh())
        self.action.currentIndexChanged.connect(lambda _i: self.refresh())
        self.search = SearchBox("Search details (e.g. an invoice number)")
        self.search.textChanged.connect(lambda _t: self.refresh())
        bar.addWidget(self.dates)
        bar.addWidget(self.user)
        bar.addWidget(self.action)
        bar.addWidget(self.search, 1)
        page.body.addLayout(bar)
        self.count = label("", "caption")
        page.body.addWidget(self.count)
        self.table = DataTable(["When", "User", "Action", "Details"], stretch_col=3, empty_text="No activity in this period.")
        self.table.fit_columns({0: 190, 1: 110, 2: 190})
        page.body.addWidget(self.table, 1)
        self._load_filters()
        self.refresh()

    def _load_filters(self):
        for combo, items, first in ((self.user, [(u["username"], u["id"]) for u in self.db.list_users()], "All users"),
                                    (self.action, [(a.replace("_", " ").title(), a) for a in self.db.activity_actions()],
                                     "All actions")):
            cur = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(first, None)
            for text, data in items:
                combo.addItem(text, data)
            i = combo.findData(cur)
            combo.setCurrentIndex(max(0, i))
            combo.blockSignals(False)

    def refresh(self):
        if not hasattr(self, "table"):
            return
        rows = self.db.activity(*self.dates.range(), user_id=self.user.currentData(), action=self.action.currentData(),
                                text=self.search.text().strip())
        self.table.set_rows([[fmt_datetime_local(r["created_at"]), r["username"] or "system",
                              r["action"].replace("_", " ").title(), r["details"] or ""] for r in rows],
                            statuses=[{2: TONES.get(r["action"], "neutral")} for r in rows],
                            sort_values=[{0: r["created_at"]} for r in rows])
        self.count.setText(f"{len(rows)} entr{'y' if len(rows) == 1 else 'ies'}" + (" (latest 2,000 shown)" if len(rows) >= 2000 else ""))

    def on_shown(self):
        self._load_filters()

"""
refills_widget.py - Refill reminders (2.1).

Regular patients (diabetes, BP, thyroid ...) are the steadiest income of a
neighbourhood pharmacy. Set "refill every N days" per patient and medicine
(Customers -> Medicines & refills); this screen lists who is due, with a
one-click WhatsApp reminder.
"""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QMessageBox

from db import Database
from ui.components import Page, Card, DataTable, SegmentedControl, Callout, label, button, toast, fmt_date, \
    fmt_datetime_short
from ui.customers_widget import whatsapp_url

WINDOWS = {"Overdue & today": 0, "Next 3 days": 3, "Next 7 days": 7, "Next 30 days": 30}


def reminder_text(db, row):
    s = db.get_settings()
    shop = s["pharmacy_name"] or "your pharmacy"
    when = ("is due today" if row["days_left"] == 0 else
            f"was due on {fmt_date(row['due_date'])}" if row["days_left"] < 0 else
            f"will be due on {fmt_date(row['due_date'])}")
    msg = (f"Hello {row['customer_name']}, a gentle reminder from {shop}: your refill of "
           f"{row['medicine_name']} {when}. Reply to this message and we'll keep it ready for you.")
    if s["phone"]:
        msg += f" Call us: {s['phone']}."
    return msg


class RefillsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Refill reminders", "Regular patients whose medicine is about to run out.")
        page.add_action(button("Set up reminders", None, "users", lambda: self.window().go("customers"),
                               tooltip="Customers → pick a patient → Medicines & refills"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        bar = QHBoxLayout()
        self.window_sel = SegmentedControl(list(WINDOWS), "Next 3 days")
        self.window_sel.changed.connect(lambda _v: self.refresh())
        bar.addWidget(self.window_sel)
        bar.addStretch()
        page.body.addLayout(bar)
        self.empty = Callout("info", "No refill reminders set yet",
                             "Open Customers, pick a regular patient and choose “Medicines & refills”. "
                             "PharmAssist can suggest the interval from their purchase history.")
        page.body.addWidget(self.empty)
        card = Card("Due for refill", icon_name="bell")
        self.table = DataTable(["Due", "Patient", "Mobile", "Medicine", "Every", "Last bought", "Reminded"],
                               stretch_col=3, min_stretch=180, empty_text="Nobody is due in this period.")
        self.table.fit_columns({0: 120, 1: 170, 2: 120, 4: 80, 5: 120, 6: 130})
        self.table.activated_row.connect(lambda _r: self._remind())
        card.body.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(label("Double-click or press Enter to send a WhatsApp reminder.", "caption"), 1)
        row.addWidget(button("Mark reminded", "ghost", "check", self._mark))
        row.addWidget(button("Send WhatsApp reminder", "primary", "bell", self._remind))
        card.body.addLayout(row)
        page.body.addWidget(card, 1)
        self.rows = []
        self.refresh()

    def on_shown(self):
        self.refresh()

    def refresh(self):
        days = WINDOWS[self.window_sel.value()]
        self.rows = self.db.refills_due(within_days=days)
        any_plans = self.db.query_one("SELECT COUNT(*) AS n FROM refill_plans WHERE active = 1")["n"]
        self.empty.setVisible(not any_plans)
        data, statuses = [], []
        for r in self.rows:
            dl = r["days_left"]
            due = "Today" if dl == 0 else (f"{-dl} day{'s' if dl != -1 else ''} late" if dl < 0 else f"in {dl} day{'s' if dl != 1 else ''}")
            data.append([due, r["customer_name"], r["mobile"] or "", r["medicine_name"], f"{r['every_days']} d",
                         fmt_date(r["last_bought"]), fmt_datetime_short(r["last_reminded_at"]) if r["last_reminded_at"] else ""])
            statuses.append({0: "danger" if dl < 0 else ("warning" if dl == 0 else "info")})
        self.table.set_rows(data, keys=[r["id"] for r in self.rows], statuses=statuses,
                            sort_values=[{0: r["days_left"]} for r in self.rows])

    def _current(self):
        key = self.table.selected_key()
        for r in self.rows:
            if r["id"] == key:
                return r
        QMessageBox.information(self, "Pick a patient", "Select a row first.")
        return None

    def _mark(self):
        r = self._current()
        if r:
            self.db.mark_refill_reminded(r["id"])
            self.refresh()

    def _remind(self):
        r = self._current()
        if not r:
            return
        url = whatsapp_url(r["mobile"], reminder_text(self.db, r))
        if not url:
            QMessageBox.information(self, "No mobile number", "Add a 10-digit mobile number for this patient in Customers.")
            return
        QDesktopServices.openUrl(QUrl(url))
        self.db.mark_refill_reminded(r["id"])
        toast(self, f"Reminder opened in WhatsApp for {r['customer_name']}")
        self.refresh()

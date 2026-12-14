"""
dashboard_widget.py - At-a-glance view of today's trade and what needs
attention.

Rework notes:
  - Tiles are clickable and open the matching filtered list (e.g.
    "Expiring soon" opens Inventory filtered to expiring batches).
  - "Expiring soon" no longer counts batches that have already expired
    (they get their own tile), and uses Settings > Expiry alert days
    instead of a hard-coded 90.
  - Stock counts ignore expired and recalled batches, matching what can
    actually be sold (Billing already worked this way; the dashboard
    didn't, so the two disagreed).
  - The "Expiring / Low Stock Alerts" box only ever listed expiring items
    and the "Low Stock" box duplicated the tile. Replaced with one
    prioritised "Needs attention" list plus recent bills and a 7-day chart.
  - Today's sales use local time (bills made after midnight but before
    5:30 AM IST were being counted on the previous day).
"""
from datetime import datetime

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QListWidget, QListWidgetItem, QSizePolicy,
)
from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QPainter, QColor, QFont, QFontMetrics, QPen

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui import icons
from ui.components import (
    Page, Card, StatCard, DataTable, Callout, label, button, hbox, fmt_money, fmt_number, fmt_date,
    fmt_datetime_local, RIGHT,
)


class SalesBars(QWidget):
    """Minimal bar chart of daily sales (no extra charting dependency)."""

    def __init__(self):
        super().__init__()
        self.data = []
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_data(self, data):
        self.data = data
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(8, 10, -8, -6)
        label_h = 34
        chart = QRectF(r.x(), r.y(), r.width(), r.height() - label_h)
        maxv = max([v for _, v in self.data] + [1])
        n = max(len(self.data), 1)
        slot = chart.width() / n
        bar_w = min(42.0, slot * 0.56)
        small = QFont(self.font())
        small.setPointSizeF(max(7.5, small.pointSizeF() * 0.85))
        fm = QFontMetrics(small)
        p.setPen(QPen(QColor(Colors.BORDER), 1))
        p.drawLine(int(chart.left()), int(chart.bottom()), int(chart.right()), int(chart.bottom()))
        today = datetime.now().strftime("%Y-%m-%d")
        for i, (day, value) in enumerate(self.data):
            h = 0 if maxv <= 0 else (chart.height() - 22) * (value / maxv)
            x = chart.left() + i * slot + (slot - bar_w) / 2
            bar = QRectF(x, chart.bottom() - h, bar_w, h)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(Colors.PRIMARY if day == today else "#99D5CF"))
            if h > 0:
                p.drawRoundedRect(bar, 4, 4)
            p.setFont(small)
            p.setPen(QColor(Colors.TEXT_SECONDARY))
            if value > 0:
                txt = fmt_number(value, 0)
                p.drawText(QRectF(x - 20, bar.top() - 18, bar_w + 40, 16), Qt.AlignCenter, txt)
            d = datetime.strptime(day, "%Y-%m-%d")
            p.setPen(QColor(Colors.TEXT_PRIMARY if day == today else Colors.TEXT_MUTED))
            p.drawText(QRectF(x - 20, chart.bottom() + 4, bar_w + 40, 14), Qt.AlignCenter,
                       "Today" if day == today else d.strftime("%a"))
            p.setPen(QColor(Colors.TEXT_FAINT))
            p.drawText(QRectF(x - 20, chart.bottom() + 18, bar_w + 40, 14), Qt.AlignCenter, d.strftime("%d %b"))
        p.end()


class DashboardWidget(QWidget):
    def __init__(self, navigate=None):
        super().__init__()
        self.db = Database()
        self.navigate = navigate or (lambda *a, **k: None)

        page = Page("Dashboard", "", scroll=True)
        self.page = page
        if CurrentUser.can("billing"):
            page.add_action(button("New bill", "primary", "billing", lambda: self.navigate("billing"),
                                   shortcut_hint="F4"))
        if CurrentUser.can("purchase_entry"):
            page.add_action(button("Enter purchase bill", None, "download", lambda: self.navigate("purchases")))
        elif CurrentUser.can("stock_entry"):
            page.add_action(button("Receive stock", None, "stock_entry", lambda: self.navigate("stock_entry")))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        body = page.body

        self.setup_callout = Callout("primary", "Finish setting up", "")
        self.setup_actions = QHBoxLayout()
        self.setup_actions.setSpacing(8)
        self._setup_buttons = {
            "settings": button("Store details", None, "settings", lambda: self.navigate("settings"), size="small"),
            "nlem": button("Load medicine list", None, "download",
                           lambda: self.navigate("stock_entry", tab=2), size="small"),
            "stock": button("Enter first purchase bill", "primary", "plus",
                            lambda: self.navigate("purchases" if CurrentUser.can("purchase_entry") else "stock_entry"),
                            size="small"),
            "users": button("Add staff logins", None, "users", lambda: self.navigate("users"), size="small"),
        }
        for b in self._setup_buttons.values():
            self.setup_actions.addWidget(b)
        self.setup_actions.addStretch()
        self.setup_callout.layout().itemAt(1).layout().addLayout(self.setup_actions)
        body.addWidget(self.setup_callout)

        grid = QGridLayout()
        grid.setSpacing(14)
        go_inv = lambda f: (lambda: self.navigate("inventory", filter=f))  # noqa: E731
        can_inv = CurrentUser.can("view_stock")
        can_reports = CurrentUser.can_any("reports_all", "reports_daily_sales")
        self.card_today_sales = StatCard("Today's sales", "rupee", "success",
                                         (lambda: self.navigate("reports", tab="Sales")) if can_reports else None)
        self.card_in_stock = StatCard("Medicines in stock", "inventory", "info",
                                      go_inv("All") if can_inv else None)
        self.card_low_stock = StatCard("Low stock", "alert", "warning",
                                       (lambda: self.navigate("reports", tab="Reorder")) if CurrentUser.can_any(
                                           "reports_all", "reports_stock") else None)
        self.card_expiring = StatCard("Expiring soon", "clock", "warning", go_inv("Expiring soon") if can_inv else None)
        self.card_expired = StatCard("Expired, still on shelf", "x", "danger", go_inv("Expired") if can_inv else None)
        self.card_credit = StatCard("Pending credit", "users", "recalled",
                                    (lambda: self.navigate("customers")) if CurrentUser.can("customer_credit") else None)
        cards = [self.card_today_sales, self.card_in_stock, self.card_low_stock,
                 self.card_expiring, self.card_expired, self.card_credit]
        for i, c in enumerate(cards):
            grid.addWidget(c, i // 3, i % 3)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        body.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(14)
        chart_card = Card("Sales — last 7 days", icon_name="reports")
        self.week_total = label("", "caption")
        chart_card.add_action(self.week_total)
        self.chart = SalesBars()
        chart_card.body.addWidget(self.chart)
        row.addWidget(chart_card, 3)

        attention = Card("Needs attention", icon_name="alert")
        self.attention_list = QListWidget()
        self.attention_list.setProperty("flat", True)
        self.attention_list.setMinimumHeight(190)
        self.attention_list.setTextElideMode(Qt.ElideRight)
        self.attention_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.attention_list.setUniformItemSizes(True)
        self.attention_list.itemActivated.connect(self._attention_clicked)
        self.attention_list.itemClicked.connect(self._attention_clicked)
        attention.body.addWidget(self.attention_list)
        row.addWidget(attention, 2)
        body.addLayout(row, 1)

        recent = Card("Recent bills", icon_name="billing")
        self.recent_table = DataTable(["Invoice", "Time", "Customer", "Payment", "Status", "Amount"], stretch_col=2,
                                      sortable=False, row_height=34, empty_text="No bills yet.", min_stretch=120)
        self.recent_table.fit_columns({0: 120, 1: 190, 3: 90, 4: 100, 5: 110})
        self.recent_table.setMinimumHeight(180)
        recent.body.addWidget(self.recent_table)
        body.addWidget(recent, 1)

        self.refresh()

    def _greeting(self):
        h = datetime.now().hour
        part = "morning" if h < 12 else ("afternoon" if h < 17 else "evening")
        first = (CurrentUser.display_name() or "").split(" ")[0]
        return f"Good {part}{', ' + first if first else ''}"

    def refresh(self):
        self.page.header.title_label.setText(self._greeting())
        settings = self.db.get_settings()
        self.page.header.subtitle_label.setText(
            f"{datetime.now().strftime('%A, %d %B %Y')} · {(settings['pharmacy_name'] if settings else '') or 'PharmAssist'}")
        self.page.header.subtitle_label.setVisible(True)

        alert_days = int(self.db.setting("expiry_alert_days", 90) or 90)
        today = self.db.today_sales_summary()
        sub = f"{today['cnt']} bill(s) today"
        if CurrentUser.can("reports_all") and today["cnt"]:
            p = self.db.today_profit()
            if p["margin_pct"] is not None:
                sub += f" \u00b7 profit {fmt_money(p['profit'])} ({p['margin_pct']:.0f}%)"
        self.card_today_sales.set_value(fmt_money(today["total"]), sub)
        in_stock = self.db.medicines_in_stock_count()
        self.card_in_stock.set_value(fmt_number(in_stock, 0), "with sellable stock")
        low = self.db.low_stock_medicines()
        out = self.db.out_of_stock_medicines()
        self.card_low_stock.set_value(len(low), f"{len(out)} completely out")
        expiring = self.db.expiring_batches(alert_days)
        self.card_expiring.set_value(len(expiring), f"batches within {alert_days} days")
        expired = self.db.expired_batches()
        self.card_expired.set_value(len(expired), "remove from shelf & archive")
        credit = self.db.pending_credit_customers()
        self.card_credit.set_value(fmt_money(sum((c["outstanding"] or 0) for c in credit)),
                                   f"{len(credit)} customer(s)")

        data = self.db.daily_sales(7)
        self.chart.set_data(data)
        self.week_total.setText(f"Total {fmt_money(sum(v for _, v in data))}")

        # Needs attention: expired first, then out of stock, then soonest expiry, then low stock.
        self.attention_list.clear()

        def add(text, tone, icon_name, nav):
            fg = {"danger": Colors.DANGER, "warning": Colors.WARNING, "recalled": Colors.RECALLED}.get(tone, Colors.INFO)
            item = QListWidgetItem(icons.icon(icon_name, fg, 16), text)
            item.setToolTip(text)
            item.setData(Qt.UserRole, nav)
            self.attention_list.addItem(item)

        for b in expired[:5]:
            add(f"{b['medicine_name']} · batch {b['batch_number'] or '-'} expired {fmt_date(b['expiry_date'])} "
                f"({b['quantity']} left)", "danger", "x", ("inventory", "Expired"))
        for m in out[:5]:
            add(f"{m['medicine_name']} is out of stock", "danger", "alert", ("reports", "Reorder"))
        for b in expiring[:6]:
            add(f"{b['medicine_name']} · batch {b['batch_number'] or '-'} expires {fmt_date(b['expiry_date'])}",
                "warning", "clock", ("inventory", "Expiring soon"))
        for m in [x for x in low if x["total_qty"] > 0][:6]:
            add(f"{m['medicine_name']} low: {m['total_qty']} left (min {m['minimum_stock']})", "warning", "box",
                ("reports", "Reorder"))
        if CurrentUser.can("customer_credit"):
            due = self.db.refills_due(within_days=2)
            if due:
                names = ", ".join(sorted({r["customer_name"] for r in due})[:3])
                add(f"{len(due)} refill{'s' if len(due) != 1 else ''} due: {names}"
                    + (" and others" if len({r['customer_name'] for r in due}) > 3 else "")
                    + " \u2014 send WhatsApp reminders", "info", "bell", ("refills", None))
        if CurrentUser.can("backup_restore"):
            from utils.backup import file_backup_overdue, last_file_backup
            if file_backup_overdue(self.db):
                at, _ = last_file_backup(self.db)
                txt = ("No backup file saved yet \u2014 save one to a USB drive" if at is None
                       else f"Last backup file is {(datetime.now() - at).days} days old \u2014 save a fresh one")
                item = QListWidgetItem(icons.icon("backup", Colors.WARNING, 16), txt)
                item.setToolTip(txt)
                item.setData(Qt.UserRole, ("backup", None))
                self.attention_list.insertItem(0, item)
            from utils.backup import mirror_status
            folder, _ok, err = mirror_status(self.db)
            if folder and err:
                txt = f"Second backup copy failed ({err.split(': ', 1)[-1][:60]}) \u2014 check the USB drive or folder"
                item = QListWidgetItem(icons.icon("backup", Colors.DANGER, 16), txt)
                item.setToolTip(err)
                item.setData(Qt.UserRole, ("backup", None))
                self.attention_list.insertItem(0, item)
        if self.attention_list.count() == 0:
            item = QListWidgetItem(icons.icon("check", Colors.SUCCESS, 16), "All clear — nothing needs attention.")
            item.setFlags(Qt.ItemIsEnabled)
            self.attention_list.addItem(item)

        recent = self.db.recent_sales(8)
        tones = {"Paid": "success", "Partial": "warning", "Credit": "recalled"}
        self.recent_table.set_rows(
            [[r["invoice_number"], fmt_datetime_local(r["created_at"]), r["customer_name"] or "Walk-in",
              r["payment_method"] or "-", r["payment_status"] or "-", fmt_money(r["grand_total"])] for r in recent],
            statuses=[{4: tones.get(r["payment_status"], "neutral")} for r in recent],
            aligns={5: RIGHT})

        # Setup checklist (admins / stock operators only, until there's real stock)
        needs = []
        if CurrentUser.can("settings") and (not settings or (settings["pharmacy_name"] or "") in ("", "My Pharmacy")
                                            or not settings["gst_number"]):
            needs.append("settings")
        med_count = self.db.query_one("SELECT COUNT(*) AS c FROM medicines")["c"]
        if CurrentUser.can("stock_entry") and in_stock == 0:
            needs.append("stock")
        if CurrentUser.can("user_management") and self.db.query_one("SELECT COUNT(*) AS c FROM users")["c"] <= 1:
            needs.append("users")
        for k, b in self._setup_buttons.items():
            b.setVisible(k in needs)
        steps = {
            "settings": "add your pharmacy name, GSTIN and drug licence (printed on every invoice)",
            "nlem": "optionally load the government medicine list as a starting catalogue",
            "stock": "enter your distributor bills (or import their Excel sheet) to record stock",
            "users": "create logins for your cashiers",
        }
        self.setup_callout.set_text("To get going: " + "; ".join(steps[k] for k in needs) + "." if needs else "")
        self.setup_callout.setVisible(bool(needs))

    def _attention_clicked(self, item):
        nav = item.data(Qt.UserRole)
        if not nav:
            return
        key, arg = nav
        if key in ("backup", "refills"):
            self.navigate(key)
        elif key == "inventory":
            self.navigate("inventory", filter=arg)
        else:
            self.navigate("reports", tab=arg)

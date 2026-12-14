"""
main_window.py - App shell: sidebar navigation, status bar, shortcuts.

Rework notes:
  - Shortcuts are now routed to the screen that's actually open. Before,
    Ctrl+S always ran Billing's checkout and Esc always emptied the
    Billing cart -- even while you were typing a Stock Entry (which is
    where the "Empty bill" error popping up during stock entry came from).
  - Admins can see Inventory (the role was missing the view_stock
    permission, so the page was hidden from them).
  - Sidebar is grouped (Sales / Stock / Insights / Admin) with icons, and
    Ctrl+1..9 jumps straight to a screen. F1 lists every shortcut.
  - Logging out (or the idle auto-logout) warns if a bill is half-done.
"""
from pathlib import Path
import time

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QPushButton, QStackedWidget,
    QLabel, QFrame, QApplication, QStatusBar, QDialog, QGridLayout, QSizePolicy,
)
from PySide6.QtCore import Qt, QEvent, QTimer, QSize
from PySide6.QtGui import QPixmap, QKeySequence, QShortcut

from auth import CurrentUser
from db import Database
from ui.theme import Colors
from ui import icons
from ui.components import set_currency_symbol, label, button, kbd, confirm

ASSETS_DIR = Path(__file__).parent.parent / "assets"

DESIGN_WIDTH, DESIGN_HEIGHT = 1366, 820
MIN_WIDTH, MIN_HEIGHT = 1024, 640
SCREEN_MARGIN_RATIO = 0.94

# key, label, icon, permission(s) (any of), section, module, class
PAGES = [
    ("dashboard", "Dashboard", "dashboard", None, "SALES", "ui.dashboard_widget", "DashboardWidget"),
    ("billing", "Billing", "billing", ("billing",), "SALES", "ui.billing_widget", "BillingWidget"),
    ("returns", "Returns", "returns", ("process_return",), "SALES", "ui.returns_widget", "ReturnsWidget"),
    ("customers", "Customers & credit", "users", ("customer_credit",), "SALES", "ui.customers_widget", "CustomersWidget"),
    ("refills", "Refill reminders", "bell", ("customer_credit",), "SALES", "ui.refills_widget", "RefillsWidget"),
    ("doctors", "Doctors", "doctor", ("billing",), "SALES", "ui.doctors_widget", "DoctorsWidget"),
    ("purchases", "Purchases", "download", ("purchase_entry",), "STOCK", "ui.purchases_widget", "PurchasesWidget"),
    ("stock_entry", "Stock Entry", "stock_entry", ("stock_entry",), "STOCK", "ui.stock_entry_widget", "StockEntryWidget"),
    ("inventory", "Inventory", "inventory", ("view_stock",), "STOCK", "ui.inventory_widget", "InventoryWidget"),
    ("suppliers", "Suppliers", "suppliers", ("supplier_ledger",), "STOCK", "ui.suppliers_widget", "SuppliersWidget"),
    ("reports", "Reports", "reports", ("reports_all", "reports_daily_sales", "reports_stock"), "INSIGHTS",
     "ui.reports_widget", "ReportsWidget"),
    ("settings", "Settings", "settings", ("settings",), "ADMIN", "ui.settings_widget", "SettingsWidget"),
    ("users", "Users", "shield", ("user_management",), "ADMIN", "ui.user_management_widget", "UserManagementWidget"),
    ("activity", "Activity log", "clock", ("user_management",), "ADMIN", "ui.activity_widget", "ActivityWidget"),
    ("backup", "Backup & restore", "backup", ("backup_restore",), "ADMIN", "ui.backup_widget", "BackupWidget"),
]

SHORTCUTS_HELP = [
    ("Anywhere", [
        ("Ctrl + 1 … 0", "Jump to a screen (in sidebar order)"),
        ("F4", "Start a new bill"),
        ("F1", "Show this list"),
    ]),
    ("Billing", [
        ("F2", "Search medicine"),
        ("↓ / Enter", "Pick a search result / add it to the bill"),
        ("+ / −", "Change quantity of the selected bill line"),
        ("Delete", "Remove the selected bill line"),
        ("F8", "Go to payment (amount received)"),
        ("Ctrl + S  or  F10", "Save bill and create invoice"),
        ("Ctrl + P", "Open the last invoice to print"),
        ("F6 / F7", "Hold this bill / resume a held bill"),
        ("F9", "Find, reprint or WhatsApp any earlier bill"),
        ("Scan barcode", "Adds the item straight away"),
        ("Esc", "Clear search, then clear the bill (asks first)"),
    ]),
    ("Purchases", [
        ("Enter", "Add the line you're typing"),
        ("Ctrl + S", "Save the purchase invoice"),
    ]),
    ("Stock Entry", [
        ("F2", "Search medicine"),
        ("Ctrl + S", "Save stock entry"),
        ("Esc", "Clear the form"),
    ]),
    ("Inventory", [
        ("F2", "Search"),
        ("Enter / double-click", "Edit the selected batch"),
    ]),
]


class ShortcutsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(14)
        lay.addWidget(label("Keyboard shortcuts", "h2"))
        for section, items in SHORTCUTS_HELP:
            lay.addWidget(label(section.upper(), "overline"))
            grid = QGridLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(6)
            for i, (keys, desc) in enumerate(items):
                k = QLabel(keys)
                k.setFixedWidth(170)
                k.setStyleSheet(f"font-weight: 700; color: {Colors.TEXT_PRIMARY}; font-family: Consolas, 'DejaVu Sans Mono', monospace;")
                grid.addWidget(k, i, 0)
                grid.addWidget(label(desc, "muted"), i, 1)
            grid.setColumnStretch(1, 1)
            lay.addLayout(grid)
        close = button("Close", "primary", on_click=self.accept)
        lay.addWidget(close, 0, Qt.AlignRight)


class MainWindow(QMainWindow):
    IDLE_TIMEOUT_SECONDS = 15 * 60

    def __init__(self, on_logout):
        super().__init__()
        self.on_logout = on_logout
        self.db = Database()
        self._closing_for_logout = False
        set_currency_symbol(self.db.currency())

        settings = self.db.get_settings()
        pharmacy = (settings["pharmacy_name"] if settings else "") or "PharmAssist"
        self.setWindowTitle(f"PharmAssist — {pharmacy}")
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self._size_to_screen()

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.setObjectName("MainStack")
        self.pages = {}         # key -> widget
        self.nav_buttons = {}   # key -> button
        self.page_order = []    # keys in sidebar order

        root.addWidget(self._build_sidebar())
        root.addWidget(self.stack, 1)

        self._build_status_bar(pharmacy)
        self._install_shortcuts()
        if self.page_order:
            self.go(self.page_order[0])
        self._setup_session_lock()

    # ------------------------------------------------------------ layout
    def _build_sidebar(self):
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(232)
        lay = QVBoxLayout(sidebar)
        lay.setContentsMargins(0, 0, 0, 14)
        lay.setSpacing(0)

        logo = QLabel()
        logo_path = ASSETS_DIR / "logo_sidebar.png"
        if logo_path.exists():
            pm = QPixmap(str(logo_path))
            logo.setPixmap(pm.scaledToWidth(164, Qt.SmoothTransformation))
        else:
            logo.setText("PharmAssist")
            logo.setStyleSheet("color: white; font-size: 18px; font-weight: 700;")
        logo.setContentsMargins(22, 22, 22, 10)
        lay.addWidget(logo)

        # Navigation scrolls on short screens (12 screens no longer fit in
        # 640 px with the user card and logout button).
        from PySide6.QtWidgets import QScrollArea
        nav_host = QWidget()
        nav_host.setStyleSheet("background: transparent;")
        nav = QVBoxLayout(nav_host)
        nav.setContentsMargins(0, 0, 0, 8)
        nav.setSpacing(0)
        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        nav_scroll.viewport().setStyleSheet("background: transparent;")
        nav_scroll.setWidget(nav_host)

        from utils.i18n import tr, load_from_settings
        load_from_settings(Database())
        current_section = None
        for key, text, icon_name, perms, section, module, cls in PAGES:
            if perms and not CurrentUser.can_any(*perms):
                continue
            if section != current_section:
                sec = QLabel(tr(section))
                sec.setObjectName("SidebarSection")
                nav.addWidget(sec)
                current_section = section
            widget = self._make_page(key, module, cls)
            self.stack.addWidget(widget)
            self.pages[key] = widget
            self.page_order.append(key)

            btn = QPushButton("  " + tr(text).replace("&", "&&"))
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setIcon(icons.icon(icon_name, Colors.SIDEBAR_TEXT_MUTED, 18, active_color=Colors.SIDEBAR_ACCENT))
            btn.setIconSize(QSize(18, 18))
            n = len(self.page_order)
            if n <= 10:
                btn.setToolTip(f"{text}  (Ctrl+{n % 10})")
            btn.clicked.connect(lambda _=False, k=key: self.go(k))
            nav.addWidget(btn)
            self.nav_buttons[key] = btn

        nav.addStretch()
        lay.addWidget(nav_scroll, 1)

        # User card + logout
        user = CurrentUser.get() or {}
        card = QFrame()
        card.setObjectName("UserCard")
        card_lay = QHBoxLayout(card)
        card_lay.setContentsMargins(10, 9, 10, 9)
        card_lay.setSpacing(10)
        name = CurrentUser.display_name() or "?"
        avatar = QLabel(name.strip()[:1].upper() or "?")
        avatar.setFixedSize(32, 32)
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setStyleSheet(f"background: {Colors.SIDEBAR_ACCENT}; color: {Colors.SIDEBAR_BG};"
                             f" border-radius: 16px; font-weight: 800; font-size: 14px;")
        card_lay.addWidget(avatar)
        col = QVBoxLayout()
        col.setSpacing(0)
        n = QLabel(name)
        n.setStyleSheet("color: white; font-weight: 600; font-size: 12.5px;")
        r = QLabel((user.get("role") or "").replace("_", " ").title())
        r.setStyleSheet(f"color: {Colors.SIDEBAR_TEXT_MUTED}; font-size: 11px;")
        col.addWidget(n)
        col.addWidget(r)
        card_lay.addLayout(col, 1)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(14, 0, 14, 10)
        wrap.addWidget(card)
        lay.addLayout(wrap)

        logout = QPushButton("  " + tr("Sign out"))
        logout.setObjectName("LogoutButton")
        logout.setIcon(icons.icon("logout", "#FCA5A5", 16))
        logout.setCursor(Qt.PointingHandCursor)
        logout.clicked.connect(self.request_logout)
        lay.addWidget(logout)
        return sidebar

    def _make_page(self, key, module, cls):
        import importlib
        mod = importlib.import_module(module)
        klass = getattr(mod, cls)
        if key == "dashboard":
            return klass(navigate=self.go)
        return klass()

    def _build_status_bar(self, pharmacy):
        bar = QStatusBar()
        bar.setSizeGripEnabled(False)
        self.setStatusBar(bar)
        user = CurrentUser.get() or {}
        bar.addWidget(QLabel(f"{pharmacy}"))
        self.status_user = QLabel(f"Signed in as {CurrentUser.display_name()} "
                                  f"({(user.get('role') or '').replace('_', ' ')})")
        bar.addWidget(self.status_user)
        bar.addPermanentWidget(QLabel(f"v{Database.APP_VERSION}"))
        self.sync_label = QLabel("")
        self.sync_label.setToolTip("Actions recorded locally, waiting to sync once the central\n"
                                   "server (README: Client-Server Migration) is connected.")
        bar.addPermanentWidget(self.sync_label)
        help_btn = QPushButton("Shortcuts (F1)")
        help_btn.setProperty("variant", "ghost")
        help_btn.setProperty("size", "small")
        help_btn.setCursor(Qt.PointingHandCursor)
        help_btn.clicked.connect(self.show_shortcuts)
        bar.addPermanentWidget(help_btn)
        self._update_sync_label()

    def _update_sync_label(self):
        try:
            pending = self.db.pending_sync_count()
        except Exception:
            pending = 0
        self.sync_label.setText(f"Offline queue: {pending}")

    def _size_to_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry()
        w = max(MIN_WIDTH, min(DESIGN_WIDTH, int(available.width() * SCREEN_MARGIN_RATIO)))
        h = max(MIN_HEIGHT, min(DESIGN_HEIGHT, int(available.height() * SCREEN_MARGIN_RATIO)))
        w = min(w, available.width())
        h = min(h, available.height())
        self.resize(w, h)
        self.move(available.x() + (available.width() - w) // 2,
                  available.y() + (available.height() - h) // 2)

    # ------------------------------------------------------------ navigation
    def current_key(self):
        w = self.stack.currentWidget()
        for k, v in self.pages.items():
            if v is w:
                return k
        return None

    def go(self, key, **nav):
        """Show a page. Extra keyword args (e.g. filter="Expired", tab="GST")
        are passed to the page's apply_nav() so the dashboard can open a
        pre-filtered list."""
        if key not in self.pages:
            return
        widget = self.pages[key]
        self.stack.setCurrentWidget(widget)
        for k, b in self.nav_buttons.items():
            b.setChecked(k == key)
        if hasattr(widget, "refresh"):
            try:
                widget.refresh()
            except Exception as exc:  # a refresh failure must never break navigation
                print(f"refresh failed for {key}: {exc}")
        if nav and hasattr(widget, "apply_nav"):
            widget.apply_nav(**nav)
        if hasattr(widget, "on_shown"):
            widget.on_shown()
        self._update_sync_label()

    # Backwards-compatible name used by older code/tests.
    def _switch_page(self, index):
        if 0 <= index < len(self.page_order):
            self.go(self.page_order[index])

    # ------------------------------------------------------------ shortcuts
    def _install_shortcuts(self):
        def sc(seq, fn):
            s = QShortcut(QKeySequence(seq), self)
            s.setContext(Qt.WindowShortcut)
            s.activated.connect(fn)
            return s

        for i in range(9):
            sc(f"Ctrl+{i + 1}", lambda i=i: self._switch_page(i))
        sc("Ctrl+0", lambda: self._switch_page(9))
        sc("F1", self.show_shortcuts)
        sc("F4", self._new_bill)
        for seq, name in (("F2", "search"), ("F8", "payment"), ("F10", "save"), ("Ctrl+S", "save"),
                          ("Ctrl+P", "print"), ("Esc", "escape"), ("F6", "hold"), ("F7", "resume"),
                          ("F9", "find_bill")):
            sc(seq, lambda n=name: self._dispatch(n))

    def _dispatch(self, name):
        """Sends a shortcut to the CURRENT page only."""
        widget = self.stack.currentWidget()
        handler = getattr(widget, "handle_shortcut", None)
        if handler:
            handler(name)

    def _new_bill(self):
        if "billing" not in self.pages:
            return
        self.go("billing")
        self.pages["billing"].handle_shortcut("new_bill")

    def show_shortcuts(self):
        ShortcutsDialog(self).exec()

    # ------------------------------------------------------------ session
    def _setup_session_lock(self):
        self._last_activity = time.time()
        QApplication.instance().installEventFilter(self)
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._check_idle_timeout)
        self._idle_timer.start(30_000)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel):
            self._last_activity = time.time()
        return False

    def _idle_limit_seconds(self):
        try:
            minutes = int(Database().setting("auto_lock_minutes", 15) or 0)
        except Exception:
            minutes = 15
        return minutes * 60

    def _check_idle_timeout(self):
        limit = self._idle_limit_seconds()
        if limit <= 0 or getattr(self, "_locked", False):
            return
        if time.time() - self._last_activity >= limit:
            self.lock()

    def lock(self):
        """2.2: lock instead of signing out, so an unsaved bill isn't lost."""
        from ui.lock_screen import LockDialog
        self._locked = True
        try:
            Database().log_activity(CurrentUser.id(), "SCREEN_LOCKED", "idle")
            dlg = LockDialog(self, Database(), max(1, self._idle_limit_seconds() // 60))
            dlg.exec()
        finally:
            self._locked = False
            self._last_activity = time.time()
        if dlg.signed_out:
            self._closing_for_logout = True
            self._logout()

    def _has_unsaved_bill(self):
        billing = self.pages.get("billing")
        return bool(billing and getattr(billing, "cart_items", None))

    def request_logout(self):
        if self._has_unsaved_bill() and not confirm(
                self, "Bill in progress",
                "There's an unsaved bill on the Billing screen. Log out and discard it?",
                ok_text="Discard and log out", danger=True):
            return
        self._logout()

    def _logout(self):
        if hasattr(self, "_idle_timer"):
            self._idle_timer.stop()
        try:
            QApplication.instance().removeEventFilter(self)
        except RuntimeError:
            pass
        CurrentUser.logout()
        self._closing_for_logout = True
        self.close()
        self.on_logout()

    def closeEvent(self, event):
        if not self._closing_for_logout and self._has_unsaved_bill():
            if not confirm(self, "Bill in progress",
                           "There's an unsaved bill on the Billing screen. Close PharmAssist anyway?",
                           ok_text="Close anyway", danger=True):
                event.ignore()
                return
        # Always detach the app-wide activity filter and idle timer when this
        # window goes away -- otherwise Qt keeps calling into a deleted
        # window object (crash) after any close that isn't a logout.
        if hasattr(self, "_idle_timer"):
            self._idle_timer.stop()
        try:
            QApplication.instance().removeEventFilter(self)
        except RuntimeError:
            pass
        super().closeEvent(event)

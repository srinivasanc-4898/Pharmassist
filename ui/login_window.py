"""
login_window.py - Sign-in screen and the mandatory first-login password change.

Rework notes:
  - The login window used to stay open behind the main window after
    signing in (AppController now closes it).
  - Wrong password / lockout messages appear inline instead of as popups.
  - "First run default: admin / admin123" is only shown while the default
    admin account still has that password; it used to be shown forever.
  - The forced password change no longer accepts the same password again
    (e.g. re-entering admin123).
"""
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton, QLabel, QMessageBox, QFrame, QApplication,
    QDialog, QDialogButtonBox,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from db import Database
from auth import verify_password, CurrentUser
from ui.theme import Colors
from ui import icons
from ui.components import label, button, Field, FormGrid

ASSETS_DIR = Path(__file__).parent.parent / "assets"


class ForcedPasswordChangeDialog(QDialog):
    def __init__(self, parent, username, old_password=""):
        super().__init__(parent)
        self._old = old_password
        self.setWindowTitle("Choose a new password")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(label("Choose your own password", "h2"))
        lay.addWidget(label(f"'{username}' is signing in for the first time, or an admin reset this password. "
                            f"Pick a new one only you know.", "muted", wrap=True))
        self.new_password = QLineEdit(); self.new_password.setEchoMode(QLineEdit.Password)
        self.confirm_password = QLineEdit(); self.confirm_password.setEchoMode(QLineEdit.Password)
        self.confirm_password.returnPressed.connect(self._validate_and_accept)
        g = FormGrid(1)
        g.add(Field("New password", self.new_password, hint="At least 6 characters"))
        g.add(Field("Type it again", self.confirm_password))
        lay.addLayout(g)
        self.error = label("", "error", wrap=True)
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Set password")
        bb.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        bb.button(QDialogButtonBox.Cancel).setText("Cancel sign-in")
        bb.accepted.connect(self._validate_and_accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _validate_and_accept(self):
        p1, p2 = self.new_password.text(), self.confirm_password.text()
        if len(p1) < 6:
            self.error.setText("Use at least 6 characters.")
        elif p1 != p2:
            self.error.setText("The two passwords don't match.")
        elif p1 == self._old or p1.lower() in ("admin123", "password", "123456", "pharmacy"):
            self.error.setText("Choose a password that isn't the old or default one.")
        else:
            self.accept()

    def new_password_value(self):
        return self.new_password.text()


class LoginWindow(QWidget):
    def __init__(self, on_success):
        super().__init__()
        self.on_success = on_success
        self.db = Database()
        self.setWindowTitle("PharmAssist — Sign in")
        self.setFixedSize(860, 540)
        self.setObjectName("Page")
        self.setStyleSheet(f"QWidget#Page {{ background: {Colors.SURFACE}; }}")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Brand panel
        brand = QFrame()
        brand.setFixedWidth(380)
        brand.setStyleSheet(
            "QFrame { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0F766E, stop:1 #0B3B3A); }"
            " QLabel { color: white; background: transparent; }")
        b = QVBoxLayout(brand)
        b.setContentsMargins(36, 40, 36, 32)
        b.setSpacing(10)
        logo = QLabel()
        lp = ASSETS_DIR / "logo_sidebar.png"
        if lp.exists():
            logo.setPixmap(QPixmap(str(lp)).scaledToWidth(190, Qt.SmoothTransformation))
        else:
            logo.setText("PharmAssist")
            logo.setStyleSheet("font-size: 24px; font-weight: 800;")
        b.addWidget(logo)
        b.addSpacing(26)
        tag = QLabel("Billing, stock and compliance for your pharmacy.")
        tag.setWordWrap(True)
        tag.setStyleSheet("font-size: 19px; font-weight: 700; line-height: 130%;")
        b.addWidget(tag)
        b.addSpacing(14)
        for icon_name, text in (("billing", "GST invoices in seconds"),
                                ("clock", "Expiry and low-stock alerts"),
                                ("shield", "Schedule H1 / X registers"),
                                ("backup", "Automatic daily backups")):
            row = QHBoxLayout()
            row.setSpacing(10)
            ic = QLabel()
            ic.setPixmap(icons.pixmap(icon_name, "#99F6E4", 18))
            row.addWidget(ic)
            t = QLabel(text)
            t.setStyleSheet("color: #CCFBF1; font-size: 13px;")
            row.addWidget(t, 1)
            b.addLayout(row)
        b.addStretch()
        foot = QLabel(f"Version {Database.APP_VERSION} · works offline · your data stays on this computer")
        foot.setStyleSheet("color: #5EEAD4; font-size: 11px;")
        foot.setWordWrap(True)
        b.addWidget(foot)
        root.addWidget(brand)

        # Form panel
        form_wrap = QWidget()
        f = QVBoxLayout(form_wrap)
        f.setContentsMargins(56, 0, 56, 0)
        f.setSpacing(0)
        f.addStretch()
        from utils.i18n import tr, load_from_settings
        load_from_settings(self.db)
        self._tr = tr
        f.addWidget(label(tr("Sign in"), "h1"))
        f.addSpacing(4)
        settings = self.db.get_settings()
        pharmacy = (settings["pharmacy_name"] if settings else "") or ""
        f.addWidget(label(pharmacy if pharmacy and pharmacy != "My Pharmacy" else "Welcome to PharmAssist", "muted"))
        f.addSpacing(26)

        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText(tr("Username"))
        self.username_input.addAction(icons.icon("users", Colors.TEXT_FAINT, 16), QLineEdit.LeadingPosition)
        self.username_input.setProperty("size", "large")
        self.username_input.returnPressed.connect(lambda: self.password_input.setFocus())
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText(tr("Password"))
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.addAction(icons.icon("lock", Colors.TEXT_FAINT, 16), QLineEdit.LeadingPosition)
        self.password_input.setProperty("size", "large")
        self.password_input.returnPressed.connect(self.attempt_login)
        g = FormGrid(1, 0, 14)
        g.add(Field(tr("Username"), self.username_input))
        g.add(Field(tr("Password"), self.password_input))
        f.addLayout(g)
        f.addSpacing(8)
        self.error = label("", "error", wrap=True)
        self.error.setMinimumHeight(18)
        f.addWidget(self.error)
        f.addSpacing(10)
        self.login_btn = button(tr("Sign in"), "primary", None, self.attempt_login, size="large")
        f.addWidget(self.login_btn)
        f.addSpacing(8)
        self.forgot_btn = button(tr("Forgot admin password?"), "ghost", None, self._forgot, size="small")
        f.addWidget(self.forgot_btn, 0, Qt.AlignCenter)
        f.addSpacing(8)
        self.hint = label("", "caption", wrap=True)
        self.hint.setAlignment(Qt.AlignCenter)
        f.addWidget(self.hint)
        f.addStretch()
        root.addWidget(form_wrap, 1)

        self._update_default_hint()
        self._center_on_screen()
        self.username_input.setFocus()

    def _forgot(self):
        from ui.recovery import ForgotPasswordDialog, RecoveryCodeDialog
        dlg = ForgotPasswordDialog(self, self.db, self.username_input.text().strip())
        if dlg.exec() == QDialog.Accepted and dlg.new_code:
            RecoveryCodeDialog(self, dlg.new_code, "Password changed. The old recovery code is now used up \u2014 "
                                                   "write down this new one.").exec()
            self.username_input.setText(dlg.user.text().strip())
            self.password_input.clear()
            self.password_input.setFocus()
            self.error.setText("")
            self.hint.setText("Sign in with your new password.")

    def _update_default_hint(self):
        admin = self.db.query_one("SELECT password_hash, must_change_password FROM users WHERE username = 'admin'")
        show = bool(admin and admin["must_change_password"] and verify_password("admin123", admin["password_hash"]))
        self.hint.setText("First time? Sign in as <b>admin</b> / <b>admin123</b> — you'll be asked to "
                          "choose a new password straight away." if show else "")
        self.hint.setTextFormat(Qt.RichText)

    def _center_on_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        a = screen.availableGeometry()
        self.move(a.x() + (a.width() - self.width()) // 2, a.y() + (a.height() - self.height()) // 2)

    def _fail(self, message):
        self.error.setText(message)
        self.password_input.selectAll()
        self.password_input.setFocus()

    def attempt_login(self):
        username = self.username_input.text().strip()
        password = self.password_input.text()
        if not username or not password:
            self._fail(self._tr("Enter your username and password."))
            if not username:
                self.username_input.setFocus()
            return
        is_locked, locked_until = self.db.is_account_locked(username)
        if is_locked:
            self._fail(f"Too many wrong attempts. Try again in a few minutes, or ask an admin to reset your password.")
            return
        user = self.db.query_one("SELECT * FROM users WHERE username = ? AND active = 1", (username,))
        if user is None or not verify_password(password, user["password_hash"]):
            self.db.record_failed_login(username)
            self._fail(self._tr("That username and password don't match."))
            return
        self.db.reset_failed_login(username)
        if user["must_change_password"]:
            dialog = ForcedPasswordChangeDialog(self, username, password)
            if dialog.exec() != QDialog.Accepted:
                self._fail("You need to choose a new password to continue.")
                return
            self.db.change_own_password(user["id"], dialog.new_password_value())
            user = self.db.query_one("SELECT * FROM users WHERE id = ?", (user["id"],))
        CurrentUser.set(user)
        self.db.log_activity(user["id"], "LOGIN", f"user {username} logged in")
        self.error.setText("")
        self.on_success()

"""recovery.py - admin recovery code (2.1).

Every PharmAssist install is standalone, so there is no "email me a reset
link". When the admin password is forgotten, the one-time recovery code
written down at setup resets it. Codes are stored hashed and are single-use.
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QCheckBox, QDialogButtonBox

from ui.theme import Colors
from ui.components import Field, FormGrid, Callout, label, button, toast


class RecoveryCodeDialog(QDialog):
    """Shows a freshly created code once, and insists it's written down."""

    def __init__(self, parent, code, intro=None):
        super().__init__(parent)
        self.setWindowTitle("Admin recovery code")
        self.setMinimumWidth(500)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        lay.addWidget(label("Write down your recovery code", "h2"))
        lay.addWidget(label(intro or "If you ever forget the admin password, this code lets you set a new one from the "
                            "sign-in screen. It works once, then you get a new code.", "muted", wrap=True))
        code_lbl = QLabel(code)
        code_lbl.setAlignment(Qt.AlignCenter)
        code_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        code_lbl.setStyleSheet(f"font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 26px; font-weight: 700;"
                               f" letter-spacing: 3px; color: {Colors.PRIMARY_DARK}; background: {Colors.PRIMARY_TINT};"
                               f" border-radius: 10px; padding: 16px;")
        lay.addWidget(code_lbl)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Copy", "ghost", None, lambda: (QGuiApplication.clipboard().setText(code),
                                                              toast(self, "Copied"))))
        lay.addLayout(row)
        lay.addWidget(Callout("warning", None, "Keep it somewhere safe away from the counter, e.g. in the owner's "
                                               "diary. Anyone with this code can take over the admin account."))
        self.ok = QCheckBox("I have written the code down")
        lay.addWidget(self.ok)
        bb = QDialogButtonBox(QDialogButtonBox.Ok)
        b = bb.button(QDialogButtonBox.Ok)
        b.setText("Done")
        b.setProperty("variant", "primary")
        b.setEnabled(False)
        self.ok.toggled.connect(b.setEnabled)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def reject(self):          # Esc / close button can't skip the confirmation
        if self.ok.isChecked():
            super().reject()


class ForgotPasswordDialog(QDialog):
    def __init__(self, parent, db, username=""):
        super().__init__(parent)
        self.db = db
        self.new_code = None
        self.setWindowTitle("Reset admin password")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        lay.addWidget(label("Reset admin password", "h2"))
        lay.addWidget(label("Use the recovery code you wrote down when PharmAssist was set up. Staff who forget their "
                            "password: ask the admin to reset it in Users.", "muted", wrap=True))
        self.user = QLineEdit(username)
        self.code = QLineEdit()
        self.code.setPlaceholderText("XXXX-XXXX-XXXX")
        self.pw1 = QLineEdit(); self.pw1.setEchoMode(QLineEdit.Password)
        self.pw2 = QLineEdit(); self.pw2.setEchoMode(QLineEdit.Password)
        g = FormGrid(1)
        g.add(Field("Admin username", self.user))
        g.add(Field("Recovery code", self.code))
        g.add(Field("New password", self.pw1, hint="At least 6 characters"))
        g.add(Field("Repeat new password", self.pw2))
        lay.addLayout(g)
        self.error = label("", "error", wrap=True)
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Reset password")
        bb.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        bb.accepted.connect(self._go)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        (self.code if username else self.user).setFocus()

    def _go(self):
        if self.pw1.text() != self.pw2.text():
            self.error.setText("The two passwords don't match.")
            return
        try:
            self.new_code = self.db.recover_admin(self.code.text(), self.user.text(), self.pw1.text())
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()

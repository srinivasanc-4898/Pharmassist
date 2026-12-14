"""lock_screen.py - 2.2: when the counter is left idle, PharmAssist locks
instead of signing out, so a half-made bill and the open screen are kept.
The same user unlocks with their password; anyone else chooses Sign out."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLineEdit

from auth import CurrentUser, verify_password
from ui.components import label, button


class LockDialog(QDialog):
    def __init__(self, parent, db, minutes):
        super().__init__(parent)
        self.db = db
        self.signed_out = False
        self._fails = 0
        self.setWindowTitle("PharmAssist is locked")
        self.setModal(True)
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 22)
        lay.setSpacing(12)
        lay.addWidget(label("Locked", "h1"))
        user = CurrentUser.get() if hasattr(CurrentUser, "get") else None
        name = CurrentUser.display_name() if hasattr(CurrentUser, "display_name") else ""
        lay.addWidget(label(f"No activity for {minutes} minutes. {name or 'The signed-in user'} can unlock with "
                            "their password; everything on screen, including an unsaved bill, is kept.",
                            "muted", wrap=True))
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText("Password")
        self.pw.returnPressed.connect(self._unlock)
        lay.addWidget(self.pw)
        self.error = label("", "error", wrap=True)
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addWidget(button("Sign out", "ghost", None, self._sign_out))
        row.addStretch()
        row.addWidget(button("Unlock", "primary", None, self._unlock))
        lay.addLayout(row)
        self.pw.setFocus()

    def _unlock(self):
        row = self.db.query_one("SELECT password_hash, active FROM users WHERE id = ?", (CurrentUser.id(),))
        if row and row["active"] and verify_password(self.pw.text(), row["password_hash"]):
            self.accept()
            return
        self._fails += 1
        self.pw.clear()
        if self._fails >= 5:
            self.error.setText("Too many wrong tries. Signing out.")
            self._sign_out()
            return
        self.error.setText("That password isn't right.")

    def _sign_out(self):
        self.signed_out = True
        self.accept()

    def reject(self):        # Esc doesn't unlock
        pass

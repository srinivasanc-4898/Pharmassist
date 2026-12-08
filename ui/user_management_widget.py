"""
user_management_widget.py - Staff logins (admin only).

Rework notes:
  - The last active admin can no longer be deactivated or demoted (the
    old screen only stopped you deactivating yourself, so one admin could
    deactivate the only other admin and nobody could reach Settings).
  - Roles and names can be edited; before, a wrong role meant creating a
    second account.
  - Deactivate / Reactivate are only enabled when they make sense
    (Reactivate was enabled even for active users).
  - Usernames are checked for spaces; passwords need at least 6 characters.
"""
import re

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QMessageBox, QComboBox, QInputDialog,
)
from PySide6.QtCore import Qt

from db import Database
from auth import CurrentUser
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, Callout, label, button, hbox, toast, confirm, fmt_datetime_local, fmt_datetime_short,
)

ROLES = [("cashier", "Cashier — billing, returns, today's sales"),
         ("stock_operator", "Stock operator — stock entry, inventory, suppliers"),
         ("admin", "Admin — everything, including settings and users")]
ROLE_LABEL = {"cashier": "Cashier", "stock_operator": "Stock operator", "admin": "Admin"}


class UserManagementWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Users", "Give each person their own login, so every bill and stock change is traceable.")
        page.add_action(button("New admin recovery code", None, "lock", self._new_recovery_code,
                               tooltip="Issue a new one-time code for resetting a forgotten admin password. "
                                       "The old code stops working."))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        cols = QHBoxLayout()
        cols.setSpacing(16)
        page.body.addLayout(cols, 1)

        left = Card("Staff accounts", icon_name="users")
        self.users_table = DataTable(["Username", "Name", "Role", "Status", "Created"], stretch_col=1,
                                     empty_text="No users.", min_stretch=140)
        self.users_table.fit_columns({0: 124, 2: 112, 3: 156, 4: 124})
        self.users_table.itemSelectionChanged.connect(self._on_selection_changed)
        left.body.addWidget(self.users_table, 1)
        actions = QHBoxLayout()
        self.edit_btn = button("Edit name / role", None, "edit", self._edit_selected)
        self.reset_password_btn = button("Reset password", None, "lock", self._reset_password_selected)
        self.deactivate_btn = button("Deactivate", "danger", None, self._deactivate_selected)
        self.activate_btn = button("Reactivate", None, None, self._activate_selected)
        for b in (self.edit_btn, self.reset_password_btn):
            actions.addWidget(b)
        actions.addStretch()
        actions.addWidget(self.activate_btn)
        actions.addWidget(self.deactivate_btn)
        left.body.addLayout(actions)
        cols.addWidget(left, 1)

        add = Card("Add a staff login", icon_name="plus")
        add.setFixedWidth(380)
        self.new_username = QLineEdit(); self.new_username.setPlaceholderText("e.g. priya")
        self.new_full_name = QLineEdit(); self.new_full_name.setPlaceholderText("e.g. Priya Raman")
        self.new_password = QLineEdit(); self.new_password.setEchoMode(QLineEdit.Password)
        self.new_password.setPlaceholderText("At least 6 characters")
        self.new_role = QComboBox()
        for key, text in ROLES:
            self.new_role.addItem(text, key)
        g = FormGrid(1)
        self.f_user = g.add(Field("Username", self.new_username, required=True, hint="Used to log in; no spaces"))
        g.add(Field("Full name", self.new_full_name))
        self.f_pass = g.add(Field("Temporary password", self.new_password, required=True,
                                  hint="They'll be asked to choose their own at first login"))
        g.add(Field("Role", self.new_role, required=True))
        add.body.addLayout(g)
        add.body.addWidget(button("Create login", "primary", "check", self._add_user))
        add.body.addStretch()
        cols.addWidget(add)
        self.refresh()

    def _new_recovery_code(self):
        from ui.recovery import RecoveryCodeDialog
        if not confirm(self, "Issue a new recovery code?",
                       "The current recovery code will stop working. Continue?", ok_text="Issue new code"):
            return
        RecoveryCodeDialog(self, self.db.create_recovery_code(CurrentUser.id())).exec()

    def refresh(self):
        users = self.db.list_users()
        rows, statuses, keys = [], [], []
        for u in users:
            if not u["active"]:
                st, tone = "Deactivated", "neutral"
            elif u["must_change_password"]:
                st, tone = "Must set password", "warning"
            elif u["locked_until"] and self.db.is_account_locked(u["username"])[0]:
                st, tone = "Locked (failed logins)", "danger"
            else:
                st, tone = "Active", "success"
            rows.append([u["username"] + ("  (you)" if u["id"] == CurrentUser.id() else ""), u["full_name"] or "-",
                         ROLE_LABEL.get(u["role"], u["role"]), st, fmt_datetime_short(u["created_at"])])
            statuses.append({3: tone})
            keys.append(u["id"])
        self.users_table.set_rows(rows, keys=keys, statuses=statuses)
        self._on_selection_changed()

    def _selected(self):
        uid = self.users_table.selected_key()
        return self.db.query_one("SELECT * FROM users WHERE id = ?", (uid,)) if uid else None

    def _on_selection_changed(self):
        u = self._selected()
        has = u is not None
        is_self = has and u["id"] == CurrentUser.id()
        self.edit_btn.setEnabled(has)
        self.reset_password_btn.setEnabled(has)
        self.deactivate_btn.setEnabled(has and bool(u["active"]) and not is_self)
        self.activate_btn.setEnabled(has and not u["active"])

    def _edit_selected(self):
        u = self._selected()
        if not u:
            return
        name, ok = QInputDialog.getText(self, "Edit user", f"Full name for {u['username']}:", text=u["full_name"] or "")
        if not ok:
            return
        labels = [t for _k, t in ROLES]
        current = next(i for i, (k, _t) in enumerate(ROLES) if k == u["role"])
        role_text, ok = QInputDialog.getItem(self, "Edit user", "Role:", labels, current, False)
        if not ok:
            return
        role = ROLES[labels.index(role_text)][0]
        try:
            self.db.update_user(u["id"], full_name=name, role=role)
        except ValueError as exc:
            QMessageBox.warning(self, "Can't change role", str(exc))
            return
        self.db.log_activity(CurrentUser.id(), "USER_UPDATED", f"user_id={u['id']} role={role}")
        toast(self, f"{u['username']} updated" + (" — the new role applies at their next login" if role != u["role"] else ""))
        self.refresh()

    def _deactivate_selected(self):
        u = self._selected()
        if not u:
            return
        if not confirm(self, "Deactivate login?", f"{u['username']} won't be able to log in. Their past bills "
                                                  f"and entries are kept.", ok_text="Deactivate", danger=True):
            return
        try:
            self.db.safe_set_user_active(u["id"], False)
        except ValueError as exc:
            QMessageBox.warning(self, "Can't deactivate", str(exc))
            return
        self.db.log_activity(CurrentUser.id(), "USER_DEACTIVATED", f"user_id={u['id']}")
        toast(self, f"{u['username']} deactivated", "warning")
        self.refresh()

    def _activate_selected(self):
        u = self._selected()
        if not u:
            return
        self.db.safe_set_user_active(u["id"], True)
        self.db.reset_failed_login(u["username"])
        self.db.log_activity(CurrentUser.id(), "USER_ACTIVATED", f"user_id={u['id']}")
        toast(self, f"{u['username']} reactivated")
        self.refresh()

    def _reset_password_selected(self):
        u = self._selected()
        if not u:
            return
        pw, ok = QInputDialog.getText(self, "Reset password",
                                      f"New temporary password for {u['username']} (min. 6 characters).\n"
                                      f"They'll choose their own at next login.", QLineEdit.Password)
        pw = (pw or "").strip()
        if not ok or not pw:
            return
        if len(pw) < 6:
            QMessageBox.warning(self, "Too short", "Use at least 6 characters.")
            return
        self.db.admin_reset_password(u["id"], pw)
        self.db.reset_failed_login(u["username"])
        self.db.log_activity(CurrentUser.id(), "PASSWORD_RESET", f"user_id={u['id']}")
        toast(self, f"Password reset for {u['username']} (also unlocks the account)")
        self.refresh()

    def _add_user(self):
        username = self.new_username.text().strip()
        password = self.new_password.text()
        ok = True
        if not username or not re.match(r"^[A-Za-z0-9._-]{3,30}$", username):
            self.f_user.set_error("3–30 letters, numbers, . _ or - (no spaces)")
            ok = False
        else:
            self.f_user.set_error(None)
        if len(password) < 6:
            self.f_pass.set_error("At least 6 characters")
            ok = False
        else:
            self.f_pass.set_error(None)
        if not ok:
            return
        role = self.new_role.currentData()
        try:
            self.db.create_user(username, password, role, self.new_full_name.text().strip(), must_change_password=True)
        except ValueError as exc:
            self.f_user.set_error(str(exc))
            return
        self.db.log_activity(CurrentUser.id(), "USER_CREATED", f"username={username} role={role}")
        toast(self, f"Login created for {username}")
        self.new_username.clear()
        self.new_full_name.clear()
        self.new_password.clear()
        self.refresh()

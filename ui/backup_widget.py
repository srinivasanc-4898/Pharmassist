"""
backup_widget.py - Backup & restore (2.0.2).

Every installation keeps its data on its own PC (%APPDATA%\\PharmAssist). This
screen keeps that data safe and portable:
  - Save a backup file anywhere: a USB drive, another disk, or a folder
    synced to Google Drive / OneDrive.
  - Restore from a backup file, e.g. after a PC failure, or to move to a new
    PC. The file is checked first (right kind of file, not damaged) and you
    see what it contains before anything changes. A safety copy of the
    current data is always kept.
  - Automatic backups (at login, every 24 hours and on exit, last 14 kept)
    can be restored from the list.
"""
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QMessageBox, QFileDialog, QDialog, QDialogButtonBox, QLineEdit,
)
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices

from db import Database, DB_PATH, app_data_dir
from auth import CurrentUser
from ui.theme import Colors
from ui.components import (
    Page, Card, Callout, DataTable, label, button, hbox, toast, fmt_number, fmt_datetime_local, RIGHT,
)
from utils import backup as bk

from utils.backup import REMIND_AFTER_DAYS, last_file_backup, file_backup_overdue  # noqa: E402,F401


class RestoreConfirmDialog(QDialog):
    """Shows what's inside the backup and asks the user to type RESTORE."""

    def __init__(self, parent, info):
        super().__init__(parent)
        self.setWindowTitle("Restore this backup?")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(label("Restore this backup?", "h2"))
        last_bill = fmt_datetime_local(info["last_bill"]) if info["last_bill"] else "no bills"
        rows = [
            ("Pharmacy", info["pharmacy_name"] or "(not set)"),
            ("Backup file date", info["modified"].strftime("%d %b %Y, %I:%M %p")),
            ("Medicines", fmt_number(info["medicines"], 0)),
            ("Bills", f"{fmt_number(info['bills'], 0)}  ·  last bill {last_bill}"),
            ("Customers", fmt_number(info["customers"], 0)),
            ("Saved by version", info["app_version"] or "before 2.0.2"),
        ]
        t = DataTable(["", ""], stretch_col=1, sortable=False, row_height=30, min_stretch=200)
        t.horizontalHeader().hide()
        t.setColumnWidth(0, 150)
        t.set_rows([[a, b] for a, b in rows])
        t.setFixedHeight(30 * len(rows) + 4)
        lay.addWidget(t)
        lay.addWidget(Callout("danger", "Everything on this PC will be replaced",
                              "All medicines, stock, bills, customers and settings will be replaced by this backup. "
                              "A safety copy of the current data is kept in the automatic backups list, so this can "
                              "be undone. PharmAssist restarts afterwards."))
        lay.addWidget(label("Type RESTORE to continue", "field"))
        self.typed = QLineEdit()
        self.typed.setPlaceholderText("RESTORE")
        lay.addWidget(self.typed)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("Restore and restart")
        self.ok.setProperty("variant", "danger-solid")
        self.ok.setEnabled(False)
        self.typed.textChanged.connect(lambda t: self.ok.setEnabled(t.strip().upper() == "RESTORE"))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.typed.setFocus()


class BackupWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Backup & restore",
                    "Your data is stored only on this PC. Save a backup file regularly to a USB drive or another "
                    "disk, so you can recover it if this PC fails or move to a new one.", scroll=True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        body = page.body

        self.status = Callout("warning", "Backup status", "")
        body.addWidget(self.status)

        row = QHBoxLayout()
        row.setSpacing(16)
        save = Card("Save a backup file", "Creates one file with all your data. Keep it off this PC.",
                    icon_name="backup")
        save.body.addWidget(label("Good places: a USB pen drive, an external disk, or a Google Drive / OneDrive "
                                  "folder. Keep at least one copy that is not on this PC.", "muted", wrap=True))
        self.save_btn = button("Save backup file…", "primary", "download", self.save_backup, size="large")
        save.body.addStretch()
        save.body.addWidget(self.save_btn)
        row.addWidget(save, 1)

        restore = Card("Restore from a backup file", "Bring back data from a file you saved, e.g. on a new PC.",
                       icon_name="refresh")
        restore.body.addWidget(label("The file is checked before anything changes, and a safety copy of the "
                                     "current data is kept.", "muted", wrap=True))
        self.restore_btn = button("Choose backup file…", "danger", "folder", self.restore_from_file, size="large")
        restore.body.addStretch()
        restore.body.addWidget(self.restore_btn)
        row.addWidget(restore, 1)
        body.addLayout(row)

        mirror = Card("Automatic second copy (recommended)",
                      "Every day PharmAssist also saves a full backup into a folder you choose: a USB drive "
                      "left plugged in, or a Google Drive / OneDrive folder that syncs to the cloud. One file per "
                      "weekday, so the last 7 days are always there.", icon_name="backup")
        self.mirror_label = label("", "muted", wrap=True)
        self.mirror_label.setTextFormat(Qt.RichText)
        self.mirror_label.setMinimumHeight(58)
        mirror.body.addWidget(self.mirror_label)
        self.mirror_now_btn = button("Save a copy now", None, "backup", self.mirror_now)
        self.mirror_off_btn = button("Turn off", "ghost", "x", self.mirror_off)
        mirror.body.addLayout(hbox(button("Choose folder…", "primary", "folder", self.choose_mirror),
                                   self.mirror_now_btn, self.mirror_off_btn, None))
        body.addWidget(mirror)

        auto = Card("Automatic backups on this PC",
                    "Made at login, every 24 hours and when you close PharmAssist. The latest 14 are kept, plus a "
                    "safety copy before every restore. They protect against mistakes, not against losing the PC.",
                    icon_name="clock")
        self.auto_table = DataTable(["Created", "Type", "Size"], stretch_col=0, sortable=False, row_height=34,
                                    empty_text="No automatic backups yet.")
        self.auto_table.fit_columns({1: 200, 2: 90})
        self.auto_table.setMinimumHeight(220)
        auto.body.addWidget(self.auto_table)
        auto.body.addLayout(hbox(button("Back up now", None, "backup", self.backup_now),
                                 button("Open backups folder", "ghost", "folder", self.open_folder), None,
                                 button("Restore selected", "danger", "refresh", self.restore_selected)))
        body.addWidget(auto)

        self.where = label("", "caption", wrap=True)
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.where)
        body.addStretch()
        self.refresh()

    # ------------------------------------------------------------ status
    def refresh(self):
        at, path = last_file_backup(self.db)
        if at is None:
            self.status.set_tone("warning")
            self.status.title_label.setText("No backup file saved yet")
            self.status.set_text("If this PC is lost, damaged or replaced, your data can only be recovered from a "
                                 "backup file. Save one now to a USB drive.")
        elif file_backup_overdue(self.db):
            self.status.set_tone("warning")
            self.status.title_label.setText(f"Last backup file is {(datetime.now() - at).days} days old")
            self.status.set_text(f"Saved {at.strftime('%d %b %Y, %I:%M %p')} to {path}. Save a fresh one — "
                                 f"once a week at least.")
        else:
            self.status.set_tone("primary")
            self.status.title_label.setText("Backup file is up to date")
            self.status.set_text(f"Last saved {at.strftime('%d %b %Y, %I:%M %p')} to {path}.")

        folder, ok_at, err = bk.mirror_status(self.db)
        if folder is None:
            self.mirror_label.setText("<b>Off.</b> Choose a folder to turn it on.")
        else:
            when = datetime.fromisoformat(ok_at).strftime("%d %b %Y, %I:%M %p") if ok_at else "not yet"
            txt = f"<b>On</b> \u2014 saving to {folder}<br>Last copy: {when}"
            if err:
                txt += f"<br><span style='color:{Colors.DANGER};'>Last attempt failed: {err}</span>"
            self.mirror_label.setText(txt)
        self.mirror_now_btn.setEnabled(folder is not None)
        self.mirror_off_btn.setEnabled(folder is not None)

        files = bk.automatic_backups()
        self.auto_table.set_rows(
            [[datetime.fromtimestamp(f.stat().st_mtime).strftime("%d %b %Y, %I:%M %p"),
              "Safety copy before a restore" if f.name.startswith("pre_restore") else "Automatic",
              f"{max(1, f.stat().st_size // 1024)} KB"] for f in files],
            keys=[str(f) for f in files], aligns={2: RIGHT})
        size_kb = DB_PATH.stat().st_size // 1024 if DB_PATH.exists() else 0
        self.where.setText(f"Data folder: {app_data_dir()}  ·  database {size_kb} KB")

    # ------------------------------------------------------------ second copy
    def choose_mirror(self):
        start = str(bk.mirror_dir(self.db) or Path.home())
        path = QFileDialog.getExistingDirectory(self, "Folder for the automatic second copy", start)
        if not path:
            return
        try:
            bk.set_mirror_dir(self.db, path)
            bk.mirror_backup(self.db)
        except Exception as exc:
            QMessageBox.warning(self, "Couldn't use that folder", str(exc))
            self.refresh()
            return
        toast(self, "Second copy turned on and saved", "success")
        self.refresh()

    def mirror_now(self):
        try:
            bk.mirror_backup(self.db)
        except Exception as exc:
            QMessageBox.warning(self, "Copy not saved", str(exc))
        else:
            toast(self, "Copy saved", "success")
        self.refresh()

    def mirror_off(self):
        bk.set_mirror_dir(self.db, "")
        self.db.meta_set("mirror_last_error", "")
        self.refresh()

    # ------------------------------------------------------------ actions
    def save_backup(self):
        _, last_path = last_file_backup(self.db)
        start_dir = str(Path(last_path).parent) if last_path else str(Path.home() / "Documents")
        name = bk.suggested_backup_name(self.db.setting("pharmacy_name", ""))
        path, _ = QFileDialog.getSaveFileName(self, "Save backup file", str(Path(start_dir) / name),
                                              f"PharmAssist backup (*{bk.BACKUP_EXTENSION})")
        if not path:
            return
        if not path.lower().endswith(bk.BACKUP_EXTENSION):
            path += bk.BACKUP_EXTENSION
        try:
            info = bk.export_backup(path, self.db)
        except Exception as exc:
            QMessageBox.critical(self, "Backup not saved",
                                 f"The backup could not be saved to that location:\n{exc}\n\n"
                                 f"Check the USB drive is plugged in and not full, then try again.")
            return
        self.refresh()
        toast(self, f"Backup saved · {info['medicines']} medicines, {info['bills']} bills · {Path(path).name}",
              "success", 5000)

    def backup_now(self):
        try:
            bk.create_backup()
            bk.prune_old_backups(keep=14)
        except Exception as exc:
            QMessageBox.warning(self, "Backup failed", str(exc))
            return
        self.refresh()
        toast(self, "Automatic backup made")

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(bk.backup_dir())))

    def restore_from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a PharmAssist backup", str(Path.home()),
                                              "PharmAssist backup (*.pab *.mbk *.db);;All files (*)")
        if path:
            self._restore(path)

    def restore_selected(self):
        path = self.auto_table.selected_key()
        if not path:
            toast(self, "Select a backup in the list first.", "warning")
            return
        self._restore(path)

    def _restore(self, path):
        try:
            info = bk.inspect_backup(path)
        except ValueError as exc:
            QMessageBox.warning(self, "Can't use this file", str(exc))
            return
        if RestoreConfirmDialog(self, info).exec() != QDialog.Accepted:
            return
        self.db.log_activity(CurrentUser.id(), "RESTORE_BACKUP", f"restoring {Path(path).name}")
        try:
            self.db.close()
            result = bk.restore_from_file(path)
        except Exception as exc:
            QMessageBox.critical(self, "Restore failed",
                                 f"{exc}\n\nYour data was not changed. Close and reopen PharmAssist before continuing.")
            return
        Database.reset_singleton()
        try:
            Database().log_activity(None, "RESTORE_BACKUP",
                                    f"restored {Path(path).name}; safety copy {Path(result['safety_copy']).name}")
        except Exception:
            pass
        QMessageBox.information(self, "Backup restored",
                                f"Data from {Path(path).name} has been restored.\n\nPharmAssist will now restart. "
                                f"Sign in with the usernames and passwords that were in use when the backup was made.")
        self.restart_app()

    def restart_app(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QApplication
        win = self.window()
        if hasattr(win, "_closing_for_logout"):
            win._closing_for_logout = True
        args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
        QProcess.startDetached(sys.executable, args)
        QApplication.instance().quit()

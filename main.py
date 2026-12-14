"""
main.py - PharmAssist entry point.

Run in development:
    pip install -r requirements.txt
    python main.py

Build to a Windows .exe (run this ON Windows):
    pyinstaller build.spec
    -> output in dist/PharmAssist/PharmAssist.exe
"""
import os
import sys
import tempfile
from pathlib import Path

# --self-test must never touch the real database. db.py fixes its data path
# at import time, so choose the throwaway folder BEFORE anything imports it.
if "--self-test" in sys.argv and not (os.environ.get("PHARMASSIST_DATA_DIR") or os.environ.get("MEDBILL_DATA_DIR")):
    os.environ["PHARMASSIST_DATA_DIR"] = tempfile.mkdtemp(prefix="pharmassist_selftest_")

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon, QFont
from PySide6.QtCore import Qt, QTimer

from db import Database
from ui.login_window import LoginWindow
from ui.main_window import MainWindow
from ui.theme import global_stylesheet

ASSETS_DIR = Path(__file__).parent / "assets"


def _configure_high_dpi_handling():
    """
    Must run BEFORE QApplication() is constructed -- Qt reads these once at
    startup. Fixes blurry/ghosted/overlapping text seen on Windows displays
    running fractional scaling (125%, 150% -- the default on most Windows
    laptops, not 100%). Without this, Qt6's default rounding policy can
    misalign sub-pixel text positioning at non-integer scale factors, and
    on top of that Windows itself will bitmap-stretch a non-DPI-aware exe,
    compounding the blur. Both fixes below are needed; either alone can
    still leave artifacts on some displays.
    """
    # 1. Tell Qt to use the OS's exact scale factor rather than rounding it
    #    to the nearest integer -- the main fix for smeared/doubled text.
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    # 2. On Windows specifically, also declare the process as per-monitor
    #    DPI-aware at the OS level. A PyInstaller-built exe doesn't always
    #    inherit this from Python's own manifest, so setting it explicitly
    #    here is the reliable path. Harmless no-op on non-Windows.
    if sys.platform == "win32":
        try:
            import ctypes
            # Give PharmAssist its own taskbar identity. Without this, Windows
            # groups the window under python.exe (when run from source) and
            # shows Python's icon -- or a blank one -- instead of ours.
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PharmAssist.Desktop.2")
        except Exception:
            pass
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        except Exception:
            # Older Windows without shcore, or running under an environment
            # that already manages this -- safe to continue either way.
            pass


def app_icon():
    """Multi-size app icon: .ico on Windows (taskbar, title bar, Alt+Tab),
    the large PNG elsewhere."""
    icon = QIcon()
    for name in ("icon.ico", "icon.png"):
        path = ASSETS_DIR / name
        if path.exists():
            icon.addFile(str(path))
    return icon


class AppController:
    """Owns whichever top-level window (login or main) is currently shown."""

    def __init__(self):
        self.window = None
        self._backup_timer = None
        self._backup_hooked = False
        self.show_login()

    def show_login(self):
        self.window = LoginWindow(on_success=self.show_main)
        self.window.setWindowIcon(app_icon())
        self.window.show()

    def show_main(self):
        old = self.window
        self.window = MainWindow(on_logout=self.show_login)
        self.window.setWindowIcon(app_icon())
        self.window.show()
        if old is not None and old is not self.window:
            old.close()
        # First run: walk the admin through store setup (2.0, R7).
        from auth import CurrentUser
        if CurrentUser.can("settings") and Database().setup_needed():
            from ui.setup_wizard import SetupWizard
            SetupWizard(self.window).exec()
            dash = getattr(self.window, "pages", {}).get("dashboard")
            if dash is not None:
                dash.refresh()
        elif CurrentUser.role() == "admin" and not Database().has_recovery_code():
            # Upgraded from 2.0 (no recovery code yet): issue one now.
            from ui.recovery import RecoveryCodeDialog
            RecoveryCodeDialog(self.window, Database().create_recovery_code(CurrentUser.id()),
                               "New in PharmAssist: if the admin password is ever forgotten, this one-time code "
                               "resets it from the sign-in screen.").exec()
        # Keyboard shortcuts now live in MainWindow and are routed to the
        # screen that's actually open (they used to be wired here and always
        # acted on the Billing cart, whatever screen you were on).
        self._setup_scheduled_backups()

    def _setup_scheduled_backups(self):
        """
        Backs up the database once now and then every 24 hours while
        running, pruning old backups. (This used to crash with
        "NameError: QTimer is not defined" right after login -- QTimer was
        never imported -- so the 24-hour timer and the on-exit backup were
        never actually set up.)
        """
        from utils.backup import create_backup, prune_old_backups

        def _run_backup():
            try:
                create_backup()
                prune_old_backups(keep=14)
                try:
                    from utils.backup import mirror_backup
                    mirror_backup(Database())          # second copy (USB / cloud folder), if set
                except Exception:
                    pass                                # shown on the dashboard and Backup screen
            except Exception:
                pass  # best-effort -- a failed backup should never crash the app

        _run_backup()
        if self._backup_timer is None:
            self._backup_timer = QTimer()
            self._backup_timer.timeout.connect(_run_backup)
            self._backup_timer.start(24 * 60 * 60 * 1000)
        app = QApplication.instance()
        if app is not None and not self._backup_hooked:
            app.aboutToQuit.connect(_run_backup)
            self._backup_hooked = True


def main():
    if "--self-test" in sys.argv:
        # Verifies a build end to end against a throwaway data folder.
        from selftest import run_self_test
        report = None
        if "--report" in sys.argv:
            i = sys.argv.index("--report")
            report = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
        sys.exit(run_self_test(report))
    _configure_high_dpi_handling()  # must run before QApplication() exists
    Database()  # ensures schema + default admin exist before UI loads
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    font = QFont("Segoe UI" if sys.platform == "win32" else app.font().family())
    font.setPointSizeF(9.75)
    app.setFont(font)
    app.setStyleSheet(global_stylesheet())
    app.setApplicationName("PharmAssist")
    app.setOrganizationName("PharmAssist")
    app.setWindowIcon(app_icon())
    # One copy at a time: two copies writing the same database at once (e.g.
    # a double-click on the shortcut while it was loading) could clash.
    from PySide6.QtCore import QLockFile
    from db import app_data_dir
    lock = QLockFile(str(app_data_dir() / "pharmassist.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(None, "PharmAssist is already open",
                                "PharmAssist is already running on this PC. Look for it on the taskbar.")
        sys.exit(0)
    app._instance_lock = lock  # keep it held until exit
    _check_database_health()
    controller = AppController()  # noqa: F841 -- keeps windows alive
    sys.exit(app.exec())


def _check_database_health():
    """2.2: a power cut in the middle of a write can, rarely, damage the
    database file. Check it before anything else opens it and, if it's
    damaged, offer to go back to the newest automatic backup that is intact
    (the damaged file is kept as a safety copy)."""
    import sqlite3
    from db import DB_PATH
    if not DB_PATH.exists():
        return
    try:
        con = sqlite3.connect(str(DB_PATH))
        try:
            result = "; ".join(r[0] for r in con.execute("PRAGMA quick_check").fetchall()[:3])
        finally:
            con.close()
        if result == "ok":
            return
    except sqlite3.DatabaseError as exc:
        result = str(exc)
    from PySide6.QtWidgets import QMessageBox
    from utils.backup import list_backups, inspect_backup, restore_backup
    good = None
    for b in list_backups():
        try:
            inspect_backup(b)
            good = b
            break
        except Exception:
            continue
    if good is None:
        QMessageBox.critical(None, "PharmAssist data is damaged",
                             "The PharmAssist database on this PC is damaged and no intact automatic backup was "
                             "found.\n\nIf you have a backup file (.pab) on a USB drive, sign in and use Backup & "
                             f"restore \u2192 Restore from a backup file.\n\nDetail: {result}")
        return
    from datetime import datetime
    when = datetime.fromtimestamp(good.stat().st_mtime).strftime("%d %b %Y, %I:%M %p")
    choice = QMessageBox.question(
        None, "PharmAssist data is damaged",
        "The PharmAssist database looks damaged, probably from a power cut while it was saving.\n\n"
        f"Restore the latest automatic backup from {when}? Bills and stock entered after that time will need "
        "to be entered again. The damaged file is kept as a safety copy.\n\n"
        "Choose No to try opening it anyway.")
    if choice == QMessageBox.Yes:
        restore_backup(good)
        QMessageBox.information(None, "Backup restored", f"Your data has been restored to {when}.")


if __name__ == "__main__":
    main()

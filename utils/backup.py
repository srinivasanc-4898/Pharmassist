"""
backup.py - Simple file-copy backup/restore for the SQLite database.

Good enough for a single-store deployment. See README "Backup hardening"
notes for adding scheduled background backups and cloud sync later.
"""
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from db import DB_PATH, app_data_dir


def backup_dir() -> Path:
    d = app_data_dir() / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def create_backup() -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backup_dir() / f"pharmassist_backup_{ts}.db"
    # sqlite3's online backup API takes a consistent snapshot even while
    # the app has the database open (a plain file copy taken mid-write can
    # produce a corrupt backup).
    src = sqlite3.connect(str(DB_PATH))
    try:
        out = sqlite3.connect(str(dest))
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()
    return dest


def list_backups():
    files = list(backup_dir().glob("pharmassist_backup_*.db")) + list(backup_dir().glob("medbill_backup_*.db"))
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def prune_old_backups(keep=14):
    """Keeps the most recent `keep` scheduled backups, deletes older ones --
    without this, an automated daily backup would grow the backups folder
    forever. Only prunes files matching the scheduled-backup naming
    pattern; a manual "pre_restore_safety_*" copy is left alone."""
    backups = list_backups()
    for old in backups[keep:]:
        old.unlink(missing_ok=True)


def restore_backup(backup_path: Path):
    """
    Restores a backup file over the live database.
    IMPORTANT: caller must close all active DB connections / restart the
    app after calling this, since sqlite3 connections keep file handles.
    """
    backup_path = Path(backup_path)
    if not backup_path.exists():
        raise FileNotFoundError(backup_path)
    # Safety copy of current state before overwriting, in case of mistake.
    safety = backup_dir() / f"pre_restore_safety_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    if DB_PATH.exists():
        shutil.copy2(DB_PATH, safety)
    shutil.copy2(backup_path, DB_PATH)


# =====================================================================
# 2.0.2: backups saved to a file the user chooses (USB drive, another
# disk, a cloud-synced folder) and restored from such a file -- so data
# can be recovered after a PC failure or moved to a new PC.
# =====================================================================
BACKUP_EXTENSION = ".pab"   # a normal SQLite file; the extension avoids double-click confusion
RESTORABLE_EXTENSIONS = (".pab", ".mbk", ".db")   # .mbk = backups made before the rename
REQUIRED_TABLES = {"users", "settings", "medicines", "batches", "sales", "sale_items"}


def _sqlite_copy(src_path, dest_path):
    src = sqlite3.connect(str(src_path))
    try:
        out = sqlite3.connect(str(dest_path))
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def suggested_backup_name(pharmacy_name=""):
    safe = "".join(ch for ch in (pharmacy_name or "") if ch.isalnum() or ch in " -_").strip().replace(" ", "-")
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    return f"PharmAssist-backup-{safe + '-' if safe else ''}{stamp}{BACKUP_EXTENSION}"


def export_backup(dest_path, db=None):
    """Writes a consistent copy of the live database to dest_path and checks
    it can be read back. Records when/where it was saved (shown on the
    Backup screen and used for the 'no recent backup' reminder)."""
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_path.with_name(dest_path.name + ".partial")
    if tmp.exists():
        tmp.unlink()
    _sqlite_copy(DB_PATH, tmp)
    info = inspect_backup(tmp)          # never leave a broken backup behind
    if dest_path.exists():
        dest_path.unlink()
    tmp.replace(dest_path)
    if db is not None:
        db.meta_set("last_file_backup_at", datetime.now().isoformat(timespec="seconds"))
        db.meta_set("last_file_backup_path", str(dest_path))
        db.log_activity(None, "BACKUP_SAVED", str(dest_path))
    return info


def inspect_backup(path):
    """Opens a backup read-only and describes it. Raises ValueError with a
    plain-language reason if it isn't a usable PharmAssist backup."""
    path = Path(path)
    if not path.exists():
        raise ValueError("That file doesn't exist.")
    with open(path, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise ValueError("This isn't a PharmAssist backup file.")
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise ValueError(f"The backup can't be opened: {exc}")
    try:
        con.row_factory = sqlite3.Row
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise ValueError("The backup file is damaged and can't be restored.")
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        missing = REQUIRED_TABLES - tables
        if missing:
            raise ValueError("This database isn't a PharmAssist backup (missing: " + ", ".join(sorted(missing)) + ").")
        one = lambda sql: con.execute(sql).fetchone()[0]  # noqa: E731
        settings = con.execute("SELECT pharmacy_name FROM settings WHERE id = 1").fetchone()
        version = None
        if "app_meta" in tables:
            row = con.execute("SELECT value FROM app_meta WHERE key = 'app_version'").fetchone()
            version = row[0] if row else None
        return {
            "path": str(path),
            "pharmacy_name": (settings["pharmacy_name"] if settings else "") or "",
            "medicines": one("SELECT COUNT(*) FROM medicines"),
            "batches_in_stock": one("SELECT COUNT(*) FROM batches WHERE quantity > 0 AND archived = 0"),
            "bills": one("SELECT COUNT(*) FROM sales WHERE voided = 0"),
            "last_bill": one("SELECT MAX(created_at) FROM sales"),
            "customers": one("SELECT COUNT(*) FROM customers") if "customers" in tables else 0,
            "users": one("SELECT COUNT(*) FROM users"),
            "size_kb": max(1, path.stat().st_size // 1024),
            "modified": datetime.fromtimestamp(path.stat().st_mtime),
            "app_version": version,
        }
    finally:
        con.close()


def restore_from_file(path):
    """Replaces the live database with a checked backup file. The caller must
    close every connection first and restart the app afterwards. A safety
    copy of the current data is always kept in the backups folder."""
    info = inspect_backup(path)
    safety = backup_dir() / f"pre_restore_safety_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    if DB_PATH.exists():
        _sqlite_copy(DB_PATH, safety)
    for leftover in (Path(str(DB_PATH) + "-journal"), Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm")):
        if leftover.exists():
            leftover.unlink()
    tmp = DB_PATH.with_name(DB_PATH.name + ".restoring")
    _sqlite_copy(Path(path), tmp)
    tmp.replace(DB_PATH)
    return {"restored": info, "safety_copy": str(safety)}


def automatic_backups():
    """Scheduled backups plus pre-restore safety copies, newest first."""
    files = (list(backup_dir().glob("pharmassist_backup_*.db")) + list(backup_dir().glob("medbill_backup_*.db"))
             + list(backup_dir().glob("pre_restore_safety_*.db")))
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


REMIND_AFTER_DAYS = 7


def last_file_backup(db):
    """(datetime or None, path or '') of the last backup saved to a file."""
    at = db.meta_get("last_file_backup_at")
    try:
        return (datetime.fromisoformat(at) if at else None), db.meta_get("last_file_backup_path", "")
    except ValueError:
        return None, ""


def file_backup_overdue(db):
    at, _ = last_file_backup(db)
    return at is None or (datetime.now() - at).days >= REMIND_AFTER_DAYS


# ---------------------------------------------------------------- 2.2: mirror
# The automatic daily backups above sit on the same disk as the data, so a
# disk failure, theft or ransomware takes both. A "second copy" folder (a USB
# drive, or a Google Drive / OneDrive folder that syncs to the cloud) gets a
# full .pab backup automatically, one file per weekday, so the last 7 days are
# always kept there.
MIRROR_KEY = "mirror_backup_dir"


def mirror_dir(db):
    d = (db.meta_get(MIRROR_KEY) or "").strip()
    return Path(d) if d else None


def set_mirror_dir(db, path):
    if path:
        p = Path(path)
        if not p.is_dir():
            raise ValueError("That folder doesn't exist (is the USB drive plugged in?).")
        probe = p / ".pharmassist_write_test"
        try:
            probe.write_text("ok")
            probe.unlink()
        except OSError:
            raise ValueError("PharmAssist can't save files in that folder. Choose another one.")
    db.meta_set(MIRROR_KEY, str(path or ""))


def mirror_backup(db, when=None):
    """Saves today's copy into the second-copy folder. Returns the path, or
    None when no folder is set. Records success/failure for the dashboard."""
    from datetime import datetime as _dt
    target = mirror_dir(db)
    if target is None:
        return None
    when = when or _dt.now()
    try:
        if not target.is_dir():
            raise OSError(f"{target} isn't available (USB drive unplugged?)")
        name = f"PharmAssist-auto-{when.strftime('%a')}.pab"
        path = export_backup(target / name, db)
        db.meta_set("mirror_last_ok", when.isoformat(timespec="seconds"))
        db.meta_set("mirror_last_error", "")
        return path
    except Exception as exc:
        db.meta_set("mirror_last_error", f"{when.strftime('%d %b %H:%M')}: {exc}")
        raise


def mirror_status(db):
    """(folder or None, last_ok iso or None, last_error or '')."""
    return mirror_dir(db), db.meta_get("mirror_last_ok") or None, db.meta_get("mirror_last_error") or ""

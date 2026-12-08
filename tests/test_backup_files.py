"""2.0.2: clean first run, and backups saved to / restored from a chosen file."""
import importlib
import sqlite3
import sys
from datetime import date, timedelta

import pytest

FUTURE = (date.today() + timedelta(days=400)).isoformat()


@pytest.fixture
def live(tmp_path, monkeypatch):
    """The real singleton database, pointed at a throwaway data folder."""
    monkeypatch.setenv("PHARMASSIST_DATA_DIR", str(tmp_path / "data"))
    for mod in ("utils.backup", "db"):
        sys.modules.pop(mod, None)
    db_mod = importlib.import_module("db")
    bk = importlib.import_module("utils.backup")
    db = db_mod.Database()
    yield db_mod, bk, db
    db_mod.Database._instance = None
    try:
        db.close()
    except Exception:
        pass
    for mod in ("utils.backup", "db"):
        sys.modules.pop(mod, None)


def test_fresh_install_has_no_business_data(live):
    _, _, db = live
    for table in ("medicines", "batches", "sales", "customers", "suppliers", "purchases", "medicine_aliases"):
        assert db.query_one(f"SELECT COUNT(*) AS c FROM {table}")["c"] == 0, table
    assert [u["username"] for u in db.list_users()] == ["admin"]       # only the default login
    assert db.get_settings()["pharmacy_name"] == "My Pharmacy"        # placeholder until the wizard


def test_export_inspect_and_restore_round_trip(live, tmp_path):
    _, bk, db = live
    db.update_settings(pharmacy_name="Sri Lakshmi Medicals")
    db.add_stock_entry(medicine_name="Dolo 650", quantity=10, expiry_date=FUTURE, mrp=30, batch_number="A")
    usb = tmp_path / "usb" / bk.suggested_backup_name("Sri Lakshmi Medicals")
    info = bk.export_backup(usb, db)
    assert usb.exists() and usb.suffix == ".pab" and "Sri-Lakshmi-Medicals" in usb.name
    assert info["medicines"] == 1 and info["pharmacy_name"] == "Sri Lakshmi Medicals"
    assert db.meta_get("last_file_backup_path") == str(usb)

    # Data changes after the backup, then the backup is restored.
    db.add_stock_entry(medicine_name="Crocin", quantity=5, expiry_date=FUTURE, mrp=20, batch_number="B")
    db.close()
    result = bk.restore_from_file(usb)
    con = sqlite3.connect(str(bk.DB_PATH))
    names = [r[0] for r in con.execute("SELECT medicine_name FROM medicines")]
    con.close()
    assert names == ["Dolo 650"]
    # The pre-restore safety copy holds the data that was replaced.
    con = sqlite3.connect(result["safety_copy"])
    assert {r[0] for r in con.execute("SELECT medicine_name FROM medicines")} == {"Dolo 650", "Crocin"}
    con.close()


def test_restore_onto_a_new_pc(live, tmp_path, monkeypatch):
    """Backup made on PC 1 restores into a brand-new install on PC 2."""
    db_mod, bk, db = live
    db.update_settings(pharmacy_name="Old PC Pharmacy")
    db.add_stock_entry(medicine_name="Telma 40", quantity=3, expiry_date=FUTURE, mrp=200, batch_number="T")
    usb = tmp_path / "usb" / "move.mbk"
    bk.export_backup(usb, db)
    db.close()
    db_mod.Database._instance = None
    # "PC 2": a different, empty data folder
    monkeypatch.setenv("PHARMASSIST_DATA_DIR", str(tmp_path / "pc2"))
    for mod in ("utils.backup", "db"):
        sys.modules.pop(mod, None)
    db2_mod = importlib.import_module("db")
    bk2 = importlib.import_module("utils.backup")
    fresh = db2_mod.Database()
    assert fresh.query_one("SELECT COUNT(*) c FROM medicines")["c"] == 0
    fresh.close()
    db2_mod.Database._instance = None
    bk2.restore_from_file(usb)
    restored = db2_mod.Database()
    assert restored.find_medicine_by_name("Telma 40") is not None
    assert restored.get_settings()["pharmacy_name"] == "Old PC Pharmacy"
    restored.close()
    db2_mod.Database._instance = None


@pytest.mark.parametrize("content,msg", [
    (b"hello, this is a text file", "isn't a PharmAssist backup"),
    (b"", "isn't a PharmAssist backup"),
])
def test_rejects_files_that_are_not_backups(live, tmp_path, content, msg):
    _, bk, _ = live
    f = tmp_path / "notes.mbk"
    f.write_bytes(content)
    with pytest.raises(ValueError, match=msg):
        bk.inspect_backup(f)


def test_rejects_other_sqlite_databases(live, tmp_path):
    _, bk, _ = live
    other = tmp_path / "other.db"
    con = sqlite3.connect(str(other))
    con.execute("CREATE TABLE contacts (name TEXT)")
    con.commit()
    con.close()
    with pytest.raises(ValueError, match="isn't a PharmAssist backup"):
        bk.inspect_backup(other)


def test_rejected_file_leaves_current_data_untouched(live, tmp_path):
    _, bk, db = live
    db.add_stock_entry(medicine_name="Keep Me", quantity=1, expiry_date=FUTURE, mrp=10, batch_number="K")
    bad = tmp_path / "bad.mbk"
    bad.write_bytes(b"not a database")
    with pytest.raises(ValueError):
        bk.restore_from_file(bad)
    assert db.find_medicine_by_name("Keep Me") is not None


def test_overdue_reminder(live):
    _, bk, db = live
    file_backup_overdue = bk.file_backup_overdue
    assert file_backup_overdue(db)                     # never saved
    db.meta_set("last_file_backup_at", "2000-01-01T00:00:00")
    assert file_backup_overdue(db)                     # very old
    from datetime import datetime
    db.meta_set("last_file_backup_at", datetime.now().isoformat(timespec="seconds"))
    assert not file_backup_overdue(db)

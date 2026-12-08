"""
conftest.py - Shared pytest fixtures.

The `db` fixture gives each test a fresh, isolated SQLite database (a
throwaway file under pytest's tmp_path), completely separate from the
Database() singleton the real app uses. This is what Database(db_path=...)
in db.py exists for -- see db.py's class docstring.
"""
import sys
from pathlib import Path

import pytest

# Make the project root importable (db.py, auth.py, utils/... live there)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import Database  # noqa: E402
from auth import hash_password  # noqa: E402


@pytest.fixture
def db(tmp_path):
    database = Database(db_path=tmp_path / "test_medbill.db")
    yield database
    database.close()


@pytest.fixture
def admin_user(db):
    """The default admin user, seeded automatically on first init."""
    return db.query_one("SELECT * FROM users WHERE username = 'admin'")


@pytest.fixture
def make_medicine(db):
    """Factory: make_medicine(name, **overrides) -> medicine_id"""
    def _make(name="Test Medicine", generic_name="", gst_rate=12.0, minimum_stock=10,
              schedule_type="OTC", requires_prescription=0, hsn_code=""):
        return db.execute(
            """INSERT INTO medicines (medicine_name, generic_name, gst_rate, minimum_stock,
                                       schedule_type, requires_prescription, hsn_code)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (name, generic_name, gst_rate, minimum_stock, schedule_type, requires_prescription, hsn_code),
        )
    return _make


@pytest.fixture
def make_batch(db):
    """Factory: make_batch(medicine_id, quantity, **overrides) -> batch_id.
    Uses adjust_batch_stock so inventory_log stays consistent, same as the app does."""
    def _make(medicine_id, quantity=100, batch_number="B1", expiry_days=300,
              purchase_price=5.0, selling_price=8.0, mrp=10.0):
        modifier = f"{expiry_days:+d} days"  # handles negative (already-expired) correctly
        batch_id = db.execute(
            """INSERT INTO batches (medicine_id, batch_number, expiry_date, purchase_price,
                                     selling_price, mrp, quantity)
               VALUES (?, ?, date('now', ?), ?, ?, ?, 0)""",
            (medicine_id, batch_number, modifier, purchase_price, selling_price, mrp),
        )
        db.adjust_batch_stock(batch_id, quantity, "PURCHASE")
        return batch_id
    return _make

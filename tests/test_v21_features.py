"""2.1 (PharmAssist): recovery code, bill finder, purchase cancel, round-off,
doctors, prescription photos, refills, loyalty, credit limit, near-expiry,
schema migration of an older database."""
import sqlite3
from datetime import date, timedelta

import pytest

from utils.gst_engine import round_bill

FUTURE = (date.today() + timedelta(days=400)).isoformat()
TODAY = date.today().isoformat()


# ---------------- recovery code ----------------
def test_recovery_code_resets_admin_password_once(db, admin_user):
    from auth import verify_password
    code = db.create_recovery_code()
    assert len(code) == 14 and code.count("-") == 2
    new_code = db.recover_admin(code.lower().replace("-", " "), "admin", "newpass1")   # forgiving format
    user = db.query_one("SELECT * FROM users WHERE username = 'admin'")
    assert verify_password("newpass1", user["password_hash"]) and user["must_change_password"] == 0
    assert new_code != code
    with pytest.raises(ValueError, match="isn't right"):
        db.recover_admin(code, "admin", "again123")       # old code is used up


def test_recovery_code_only_for_admins_and_rate_limited(db, admin_user):
    db.create_user("cash", "pw1234", "cashier")
    code = db.create_recovery_code()
    with pytest.raises(ValueError, match="isn't right"):
        db.recover_admin(code, "cash", "newpass1")
    for _ in range(4):
        with pytest.raises(ValueError):
            db.recover_admin("AAAA-BBBB-CCCC", "admin", "newpass1")
    with pytest.raises(ValueError, match="15 minutes"):
        db.recover_admin(code, "admin", "newpass1")       # locked even with the right code


def test_no_recovery_code_set(db):
    with pytest.raises(ValueError, match="No recovery code"):
        db.recover_admin("AAAA-BBBB-CCCC", "admin", "newpass1")


# ---------------- bills ----------------
def test_round_bill_half_up():
    assert round_bill(337.12) == (337.0, -0.12)
    assert round_bill(337.50) == (338.0, 0.5)
    assert round_bill(100.0) == (100.0, 0.0)


def test_find_bills_by_number_name_mobile(db, admin_user):
    cid = db.save_customer("Ravi Kumar", "9876543210")
    db.execute("INSERT INTO sales (invoice_number, customer_id, grand_total, created_by) VALUES ('INV-00042', ?, 10, ?)",
               (cid, admin_user["id"]))
    for q in ("00042", "ravi", "98765"):
        assert [r["invoice_number"] for r in db.find_bills(q)] == ["INV-00042"], q
    assert db.find_bills("nobody") == []


# ---------------- purchase cancel ----------------
def _purchase(db, qty=10, free=2, inv="P1"):
    sid = db.save_supplier("Dist")
    db.record_purchase_invoice(supplier_id=sid, invoice_number=inv, invoice_date=TODAY,
                               lines=[dict(medicine_name="Dolo", batch_number="B1", expiry_date=FUTURE, quantity=qty,
                                           free_quantity=free, purchase_price=10, mrp=20, gst_rate=12)])
    return sid, db.query_one("SELECT * FROM purchases WHERE invoice_number = ?", (inv,))


def test_cancel_purchase_reverses_stock_and_ledger(db):
    sid, p = _purchase(db)
    db.cancel_purchase(p["id"], "typed wrong supplier")
    assert db.query_one("SELECT quantity FROM batches")["quantity"] == 0
    assert [b for b in db.supplier_balances() if b["id"] == sid][0]["outstanding"] == 0
    assert db.gst_summary(TODAY, TODAY) == []                         # no input GST from a cancelled bill
    sid2 = db.query_one("SELECT id FROM suppliers")["id"]
    db.record_purchase_invoice(supplier_id=sid2, invoice_number="P1", invoice_date=TODAY,   # can re-enter correctly
                               lines=[dict(medicine_name="Dolo", batch_number="B2", expiry_date=FUTURE, quantity=1,
                                           purchase_price=10, mrp=20, gst_rate=12)])
    with pytest.raises(ValueError, match="already cancelled"):
        db.cancel_purchase(p["id"], "again")


def test_cancel_refused_when_stock_already_sold(db):
    _, p = _purchase(db)
    b = db.query_one("SELECT id FROM batches")["id"]
    db.adjust_batch_stock(b, -5, "SALE")
    with pytest.raises(ValueError, match="already been sold"):
        db.cancel_purchase(p["id"], "mistake")
    assert db.query_one("SELECT quantity FROM batches")["quantity"] == 7        # untouched


# ---------------- doctors & Rx photos ----------------
def test_doctors_saved_once_and_details_filled(db):
    a = db.save_doctor("Dr. Meena Rao")
    b = db.save_doctor("dr. meena rao", registration_no="TNMC 12345")
    assert a == b and db.find_doctor("Dr. Meena Rao")["registration_no"] == "TNMC 12345"


def test_rx_image_stored_in_database(db, admin_user):
    jpeg = b"\xff\xd8\xff\xe0" + b"x" * 1000
    db.add_rx_image(jpeg, sale_id=None, customer_id=None, note="front")
    assert bytes(db.query_one("SELECT image FROM prescription_images")["image"]) == jpeg
    with pytest.raises(ValueError, match="too large"):
        db.add_rx_image(b"x" * (db.MAX_RX_IMAGE_BYTES + 1))


# ---------------- refills ----------------
def _sale_on(db, admin_user, cid, mid, days_ago, qty=1):
    bid = db.query_one("SELECT id FROM batches WHERE medicine_id = ?", (mid,))["id"]
    sid = db.execute("INSERT INTO sales (invoice_number, customer_id, grand_total, created_by, created_at) "
                     "VALUES (?, ?, 10, ?, datetime('now', ?))", (db.next_invoice_number(), cid, admin_user["id"],
                                                                     f"-{days_ago} days"))
    db.execute("INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, tax_amount, total) "
               "VALUES (?, ?, ?, ?, 10, 0, 0, 10)", (sid, mid, bid, qty))


def test_refill_suggestion_plan_and_due_list(db, admin_user):
    mid = db.add_stock_entry(medicine_name="Glycomet 500", quantity=100, expiry_date=FUTURE, mrp=30,
                             batch_number="G")["medicine_id"]
    cid = db.save_customer("Lakshmi", "9000000001")
    for d in (88, 58, 28):
        _sale_on(db, admin_user, cid, mid, d)
    sug = db.suggest_refills(cid)
    assert sug == [{"medicine_id": mid, "medicine_name": "Glycomet 500", "purchases": 3, "suggested_days": 30}]
    db.save_refill_plan(cid, mid, 30)
    due = db.refills_due(within_days=3)
    assert len(due) == 1 and due[0]["days_left"] == 2 and due[0]["mobile"] == "9000000001"
    hist = db.customer_medicine_history(cid)
    assert hist[0]["times"] == 3 and hist[0]["refill_every"] == 30
    db.stop_refill_plan(cid, mid)
    assert db.refills_due(3) == []


# ---------------- loyalty & credit ----------------
def test_loyalty_points_and_return_reversal(db, admin_user):
    db.update_settings()  # no-op
    db.execute("UPDATE settings SET loyalty_enabled = 1, loyalty_rupees_per_point = 100")
    cid = db.save_customer("Ravi", "9")
    assert db.points_to_earn(450) == 4 and db.points_to_earn(99) == 0
    mid = db.add_stock_entry(medicine_name="X", quantity=10, expiry_date=FUTURE, mrp=100, batch_number="A")["medicine_id"]
    bid = db.query_one("SELECT id FROM batches")["id"]
    sid = db.execute("INSERT INTO sales (invoice_number, customer_id, grand_total, amount_paid, payment_method, "
                     "payment_status, created_by) VALUES ('L1', ?, 500, 500, 'Cash', 'Paid', ?)", (cid, admin_user["id"]))
    si = db.execute("INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, tax_amount, total) "
                    "VALUES (?, ?, ?, 5, 100, 0, 0, 500)", (sid, mid, bid))
    db.record_loyalty(cid, sid, earned=5, redeemed=0)
    assert db.points_balance(cid) == 5
    db.create_return(sid, "Other", "Cash", [{"sale_item_id": si, "batch_id": bid, "quantity": 2, "rate": 100,
                                             "gst_rate": 0, "tax_amount": 0, "total": 200, "restocked": True}],
                     admin_user["id"])
    assert db.points_balance(cid) == 3


def test_points_used_count_as_payment_not_cash(db, admin_user):
    cid = db.save_customer("Ravi", "9")
    db.execute("INSERT INTO sales (invoice_number, customer_id, grand_total, amount_paid, points_value, payment_method, "
               "payment_status, created_by) VALUES ('C1', ?, 300, 0, 50, 'Credit', 'Credit', ?)", (cid, admin_user["id"]))
    assert db.customer_balance(cid) == 250.0
    s = db.day_summary(db._today())
    assert s["expected_cash"] == 0 and s["credit_given"] == 250.0 and s["points_redeemed_value"] == 50.0


def test_credit_room(db, admin_user):
    cid = db.save_customer("Ravi", "9")
    db.execute("UPDATE customers SET credit_limit = 1000 WHERE id = ?", (cid,))
    db.execute("INSERT INTO sales (invoice_number, customer_id, grand_total, amount_paid, payment_method, payment_status, "
               "created_by) VALUES ('C2', ?, 700, 0, 'Credit', 'Credit', ?)", (cid, admin_user["id"]))
    assert db.credit_room(cid) == (1000.0, 700.0, 300.0)


# ---------------- near-expiry ----------------
def test_near_expiry_excludes_expired_and_far(db):
    for b, days in (("SOON", 40), ("FAR", 300)):
        db.add_stock_entry(medicine_name=f"M{b}", quantity=5, expiry_date=(date.today() + timedelta(days=days)).isoformat(),
                           mrp=10, purchase_price=6, batch_number=b)
    rows = db.near_expiry(90)
    assert [r["batch_number"] for r in rows] == ["SOON"] and rows[0]["value_at_cost"] == 30


# ---------------- upgrade of an older database ----------------
def test_older_database_gets_new_columns(tmp_path):
    from db import Database
    path = tmp_path / "old.db"
    con = sqlite3.connect(str(path))
    con.executescript("CREATE TABLE settings (id INTEGER PRIMARY KEY CHECK (id = 1), pharmacy_name TEXT);"
                      "INSERT INTO settings (id, pharmacy_name) VALUES (1, 'Old Store');")
    con.commit()
    con.close()
    d = Database(db_path=path)
    cols = {r[1] for r in d.conn.execute("PRAGMA table_info(settings)")}
    assert {"round_off", "cashier_max_discount", "upi_id", "loyalty_enabled"} <= cols
    assert d.get_settings()["pharmacy_name"] == "Old Store"
    d.close()

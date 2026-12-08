"""
Regression tests for the bugs fixed in the UI/UX rework. Each test names
the wrong behaviour it guards against.
"""
from datetime import date, timedelta

import pytest

from auth import can, PERMISSIONS
from utils.gst_engine import LineItemCalc, summarize_invoice, split_tax

FUTURE = (date.today() + timedelta(days=400)).isoformat()
PAST = (date.today() - timedelta(days=5)).isoformat()


def _entry(db, **kw):
    base = dict(medicine_name="Dolo 650", quantity=10, expiry_date=FUTURE, mrp=30.0, batch_number="B1")
    base.update(kw)
    return db.add_stock_entry(**base)


# ---------------- permissions ----------------
def test_admin_can_view_stock_and_is_superset_of_other_roles():
    assert can("admin", "view_stock")  # was missing: Inventory hidden from admin, mobile API 403
    for role, actions in PERMISSIONS.items():
        assert actions <= PERMISSIONS["admin"], role


def test_cashier_cannot_manage_or_recall_stock():
    assert not can("cashier", "manage_inventory")
    assert not can("cashier", "recall_batch")
    assert can("stock_operator", "manage_inventory")


# ---------------- GST ----------------
def test_cgst_plus_sgst_always_equals_tax():
    for paise in range(1, 3000):
        li = LineItemCalc(quantity=1, rate=paise / 10, gst_rate=5)
        assert round(li.cgst + li.sgst, 2) == li.tax_amount


def test_invoice_grand_total_equals_sum_of_line_totals():
    lines = [LineItemCalc(quantity=1, rate=r / 10, gst_rate=g) for r, g in ((1, 5), (33, 12), (7, 18), (999, 5))]
    totals = summarize_invoice(lines)
    assert totals["grand_total"] == round(sum(l.total for l in lines), 2)


def test_half_paisa_rounds_up():
    li = LineItemCalc(quantity=1, rate=100.5, gst_rate=5)  # tax 5.025 -> 5.03
    assert li.tax_amount == 5.03
    assert split_tax(0.03) == (0.02, 0.01)


# ---------------- stock entry ----------------
def test_typing_existing_name_does_not_create_duplicate(db):
    first = _entry(db)
    second = _entry(db, medicine_name="dolo 650 ", batch_number="B2")
    assert second["medicine_id"] == first["medicine_id"]
    assert not second["created_medicine"]
    assert db.query_one("SELECT COUNT(*) c FROM medicines")["c"] == 1


@pytest.mark.parametrize("kw,msg", [
    ({"quantity": 0}, "at least 1"),
    ({"quantity": -5}, "at least 1"),
    ({"expiry_date": PAST}, "past"),
    ({"expiry_date": (date.today() + timedelta(days=10)).isoformat(),
      "manufacture_date": (date.today() + timedelta(days=20)).isoformat()}, "after the expiry"),
    ({"manufacture_date": (date.today() + timedelta(days=3)).isoformat()}, "in the future"),
    ({"mrp": 0, "selling_price": 0}, "bill at 0"),
    ({"mrp": 10, "selling_price": 12}, "higher than MRP"),
    ({"medicine_name": "  "}, "name is required"),
])
def test_invalid_stock_entries_rejected_without_leftovers(db, kw, msg):
    with pytest.raises(ValueError, match=msg):
        _entry(db, **kw)
    assert db.query_one("SELECT COUNT(*) c FROM medicines")["c"] == 0
    assert db.query_one("SELECT COUNT(*) c FROM batches")["c"] == 0


def test_duplicate_batch_number_requires_explicit_top_up(db):
    r1 = _entry(db)
    with pytest.raises(ValueError, match="already exists"):
        _entry(db, batch_number="b1")
    r2 = _entry(db, batch_number="b1", quantity=5, top_up_existing_batch=True)
    assert r2["topped_up"] and r2["batch_id"] == r1["batch_id"]
    assert db.query_one("SELECT quantity FROM batches WHERE id = ?", (r1["batch_id"],))["quantity"] == 15


def test_box_number_is_saved(db):
    r = _entry(db, box_number="A-12")
    assert db.get_medicine(r["medicine_id"])["box_number"] == "A-12"


def test_selling_price_defaults_to_mrp(db):
    r = _entry(db, mrp=42.0, selling_price=0)
    assert db.query_one("SELECT selling_price FROM batches WHERE id = ?", (r["batch_id"],))["selling_price"] == 42.0


def test_new_medicine_uses_settings_default_minimum_stock(db):
    db.update_settings(low_stock_threshold=37)
    r = _entry(db)
    assert db.get_medicine(r["medicine_id"])["minimum_stock"] == 37


# ---------------- alerts ----------------
def test_expiring_soon_excludes_already_expired(db, make_medicine, make_batch):
    m = make_medicine("X")
    make_batch(m, 5, "OLD", expiry_days=-3)
    make_batch(m, 5, "SOON", expiry_days=20)
    soon = db.expiring_batches(90)
    assert [b["batch_number"] for b in soon] == ["SOON"]
    assert [b["batch_number"] for b in db.expired_batches()] == ["OLD"]


def test_low_stock_counts_only_sellable_stock(db, make_medicine, make_batch):
    m = make_medicine("Y", minimum_stock=10)
    make_batch(m, 50, "EXPIRED", expiry_days=-1)  # 50 expired units must not hide a shortage
    make_batch(m, 3, "GOOD", expiry_days=200)
    low = db.low_stock_medicines()
    assert len(low) == 1 and low[0]["total_qty"] == 3
    assert db.medicines_in_stock_count() == 1


# ---------------- numbering ----------------
def test_invoice_number_skips_taken_numbers(db, admin_user):
    db.execute("INSERT INTO sales (invoice_number, grand_total, created_by) VALUES ('INV-00001', 1, ?)",
               (admin_user["id"],))
    db.update_settings(invoice_start_number=1)
    db.execute("INSERT INTO sales (invoice_number, grand_total, created_by) VALUES ('INV-00003', 1, ?)",
               (admin_user["id"],))
    nxt = db.next_invoice_number()
    assert nxt not in ("INV-00001", "INV-00003")


# ---------------- returns / void ----------------
def _sale(db, admin_user, batch_id, medicine_id, qty=4):
    sid = db.execute("INSERT INTO sales (invoice_number, grand_total, created_by) VALUES (?, 40, ?)",
                     (db.next_invoice_number(), admin_user["id"]))
    db.execute("INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, tax_amount, total) "
               "VALUES (?, ?, ?, ?, 10, 0, 0, ?)", (sid, medicine_id, batch_id, qty, qty * 10))
    db.adjust_batch_stock(batch_id, -qty, "SALE", reference_id=sid)
    return sid


def test_void_after_partial_return_is_refused(db, admin_user, make_medicine, make_batch):
    m = make_medicine("Z")
    b = make_batch(m, 10)
    sid = _sale(db, admin_user, b, m)
    item = db.sale_items_for_return(sid)[0]
    db.create_return(sid, "Damaged", "Cash", [{"sale_item_id": item["id"], "batch_id": b, "quantity": 1, "rate": 10,
                                               "gst_rate": 0, "tax_amount": 0, "total": 10, "restocked": True}],
                     admin_user["id"])
    with pytest.raises(ValueError, match="already has a return"):
        db.void_sale(sid, "mistake", admin_user["id"])
    # stock: 10 - 4 sold + 1 returned = 7 (void would have made it 11)
    assert db.query_one("SELECT quantity FROM batches WHERE id = ?", (b,))["quantity"] == 7


def test_cannot_return_more_than_remaining(db, admin_user, make_medicine, make_batch):
    m = make_medicine("Q")
    b = make_batch(m, 10)
    sid = _sale(db, admin_user, b, m, qty=2)
    item = db.sale_items_for_return(sid)[0]
    with pytest.raises(ValueError, match="more than"):
        db.create_return(sid, "Other", "Cash", [{"sale_item_id": item["id"], "batch_id": b, "quantity": 3,
                                                 "rate": 10, "gst_rate": 0, "tax_amount": 0, "total": 30,
                                                 "restocked": True}], admin_user["id"])


# ---------------- inventory edits ----------------
def test_update_medicine_recomputes_prescription_flag_and_blocks_name_clash(db):
    a = _entry(db)["medicine_id"]
    b = _entry(db, medicine_name="Crocin", batch_number="C1")["medicine_id"]
    db.update_medicine(a, schedule_type="Schedule H1")
    assert db.get_medicine(a)["requires_prescription"] == 1
    with pytest.raises(ValueError, match="already called"):
        db.update_medicine(b, medicine_name="DOLO 650")


def test_blank_barcode_saved_as_null_so_unique_index_allows_many(db):
    a = _entry(db)["medicine_id"]
    b = _entry(db, medicine_name="Crocin", batch_number="C1")["medicine_id"]
    db.update_medicine(a, barcode="")
    db.update_medicine(b, barcode="")  # would raise UNIQUE constraint if stored as ''


def test_stock_adjustment_is_logged_with_reason(db):
    r = _entry(db)
    db.set_batch_quantity(r["batch_id"], 7, "Damaged", user_id=None)
    log = db.query_one("SELECT * FROM inventory_log WHERE batch_id = ? AND reason = 'ADJUSTMENT'", (r["batch_id"],))
    assert log["change_qty"] == -3
    with pytest.raises(ValueError, match="reason"):
        db.set_batch_quantity(r["batch_id"], 5, "")


def test_update_batch_validates_prices(db):
    r = _entry(db, mrp=30)
    with pytest.raises(ValueError, match="higher than MRP"):
        db.update_batch(r["batch_id"], selling_price=31)


# ---------------- users ----------------
def test_last_active_admin_cannot_be_deactivated_or_demoted(db, admin_user):
    with pytest.raises(ValueError, match="only active admin"):
        db.safe_set_user_active(admin_user["id"], False)
    with pytest.raises(ValueError, match="only active admin"):
        db.update_user(admin_user["id"], role="cashier")
    db.create_user("admin2", "secret1", "admin")
    db.safe_set_user_active(admin_user["id"], False)  # fine once another admin exists


# ---------------- suppliers ----------------
def test_supplier_names_case_insensitive_and_debit_notes(db):
    s1 = db.get_or_create_supplier("ABC Pharma", phone="999")
    s2 = db.get_or_create_supplier("abc pharma", gst_number="33ABCDE1234F1Z5")
    assert s1 == s2
    assert db.query_one("SELECT gst_number FROM suppliers WHERE id = ?", (s1,))["gst_number"] == "33ABCDE1234F1Z5"
    db.record_supplier_transaction(s1, "PURCHASE", 1000, "bill 1", None)
    db.record_supplier_transaction(s1, "DEBIT_NOTE", 200, "returned", None)
    bal = [r for r in db.supplier_balances() if r["id"] == s1][0]["outstanding"]
    assert bal == 800

"""Tests for the 2.0 modules: purchases, supplier returns, customer credit,
day-end closing, GST summary, substitutes, barcode, setup state, activity log."""
from datetime import date, timedelta

import pytest

FUTURE = (date.today() + timedelta(days=400)).isoformat()
TODAY = date.today().isoformat()


def _supplier(db):
    return db.save_supplier("Medplus Distributors", gst_number="33AAACM1234K1Z2")


def _line(**kw):
    base = dict(medicine_name="Dolo 650", generic_name="Paracetamol", batch_number="D1", expiry_date=FUTURE,
                quantity=100, free_quantity=10, purchase_price=20.0, mrp=32.0, gst_rate=12)
    base.update(kw)
    return base


# ---------------- purchases ----------------
def test_purchase_invoice_updates_stock_ledger_and_input_gst(db):
    sid = _supplier(db)
    r = db.record_purchase_invoice(supplier_id=sid, invoice_number="MD/1", invoice_date=TODAY,
                                   lines=[_line(), _line(medicine_name="Crocin", batch_number="C1", quantity=50,
                                                         free_quantity=0, purchase_price=10, mrp=25, gst_rate=5)])
    assert r["taxable"] == 2500.0          # 100*20 + 50*10
    assert r["tax"] == 265.0               # 2000*12% + 500*5%
    assert r["total"] == 2765.0
    dolo = db.find_medicine_by_name("Dolo 650")
    assert db.medicine_stock_summary(dolo["id"])["sellable_qty"] == 110   # free units added to stock
    bal = [b for b in db.supplier_balances() if b["id"] == sid][0]["outstanding"]
    assert bal == 2765.0                    # ledger includes GST


def test_duplicate_supplier_invoice_blocked(db):
    sid = _supplier(db)
    db.record_purchase_invoice(supplier_id=sid, invoice_number="MD/2", invoice_date=TODAY, lines=[_line()])
    with pytest.raises(ValueError, match="already been entered"):
        db.record_purchase_invoice(supplier_id=sid, invoice_number="MD/2", invoice_date=TODAY, lines=[_line()])


@pytest.mark.parametrize("kw,msg", [
    ({"quantity": 0}, "at least 1"), ({"mrp": 0}, "MRP"), ({"selling_price": 40}, "higher than MRP"),
    ({"batch_number": ""}, "batch"), ({"expiry_date": "2000-01-01"}, "expired"), ({"gst_rate": 40}, "GST"),
])
def test_invalid_purchase_line_saves_nothing(db, kw, msg):
    sid = _supplier(db)
    with pytest.raises(ValueError, match=msg):
        db.record_purchase_invoice(supplier_id=sid, invoice_number="X", invoice_date=TODAY, lines=[_line(**kw)])
    assert db.query_one("SELECT COUNT(*) c FROM purchases")["c"] == 0
    assert db.query_one("SELECT COUNT(*) c FROM batches")["c"] == 0


def test_purchase_tops_up_existing_batch(db):
    sid = _supplier(db)
    db.record_purchase_invoice(supplier_id=sid, invoice_number="A", invoice_date=TODAY, lines=[_line(free_quantity=0)])
    db.record_purchase_invoice(supplier_id=sid, invoice_number="B", invoice_date=TODAY,
                               lines=[_line(batch_number="d1", quantity=20, free_quantity=0)])
    assert db.query_one("SELECT COUNT(*) c FROM batches")["c"] == 1
    assert db.query_one("SELECT quantity FROM batches")["quantity"] == 120


def test_purchase_register_lists_totals(db):
    sid = _supplier(db)
    db.record_purchase_invoice(supplier_id=sid, invoice_number="R1", invoice_date=TODAY, lines=[_line()])
    rows = db.purchase_register(TODAY, TODAY)
    assert len(rows) == 1 and rows[0]["lines"] == 1 and round(rows[0]["tax"], 2) == 240.0
    assert len(db.purchase_lines(rows[0]["id"])) == 1


# ---------------- returns to supplier ----------------
def test_return_to_supplier_reduces_stock_and_posts_debit_note(db):
    sid = _supplier(db)
    db.record_purchase_invoice(supplier_id=sid, invoice_number="E1", invoice_date=TODAY, lines=[_line(free_quantity=0)])
    b = db.query_one("SELECT * FROM batches")
    db.execute("UPDATE batches SET expiry_date = date('now', '-2 days') WHERE id = ?", (b["id"],))
    assert len(db.returnable_batches("Medplus Distributors")) == 1
    r = db.return_to_supplier(sid, [{"batch_id": b["id"], "quantity": 30}], "expired")
    assert r["debit_amount"] == 600.0      # 30 * 20
    assert db.query_one("SELECT quantity FROM batches")["quantity"] == 70
    bal = [x for x in db.supplier_balances() if x["id"] == sid][0]["outstanding"]
    assert bal == round(2240.0 - 600.0, 2)
    with pytest.raises(ValueError, match="more than the stock"):
        db.return_to_supplier(sid, [{"batch_id": b["id"], "quantity": 999}])


# ---------------- customers & credit ----------------
def _credit_sale(db, admin_user, customer_id, total=1000.0, paid=0.0):
    return db.execute(
        "INSERT INTO sales (invoice_number, customer_id, grand_total, amount_paid, payment_method, payment_status, created_by) "
        "VALUES (?, ?, ?, ?, 'Credit', ?, ?)",
        (db.next_invoice_number(), customer_id, total, paid, "Credit" if paid == 0 else "Partial", admin_user["id"]))


def test_credit_payment_reduces_balance_everywhere(db, admin_user):
    cid = db.save_customer("Ravi", "9876543210")
    _credit_sale(db, admin_user, cid, 1000)
    _credit_sale(db, admin_user, cid, 500, paid=200)
    assert db.customer_balance(cid) == 1300.0
    db.receive_customer_payment(cid, 800, "UPI", "ref1")
    assert db.customer_balance(cid) == 500.0
    assert db.pending_credit_customers()[0]["outstanding"] == 500.0
    st = db.customer_statement(cid)
    assert st[-1]["balance"] == 500.0 and st[-1]["kind"] == "Payment"
    with pytest.raises(ValueError, match="more than the balance"):
        db.receive_customer_payment(cid, 600)
    db.receive_customer_payment(cid, 500)
    assert db.pending_credit_customers() == []


def test_customer_mobile_unique(db):
    db.save_customer("A", "111")
    with pytest.raises(ValueError, match="mobile"):
        db.save_customer("B", "111")


# ---------------- day-end ----------------
def test_day_summary_expected_cash(db, admin_user):
    def sale(method, total, paid):
        db.execute("INSERT INTO sales (invoice_number, grand_total, amount_paid, payment_method, payment_status, created_by) "
                   "VALUES (?, ?, ?, ?, ?, ?)", (db.next_invoice_number(), total, paid, method,
                                                 "Paid" if paid >= total else "Credit", admin_user["id"]))
    sale("Cash", 300, 300)
    sale("UPI", 200, 200)
    sale("Credit", 100, 40)          # 40 paid now in cash
    cid = db.save_customer("Ravi", "9")
    db.execute("INSERT INTO customer_payments (customer_id, amount, method) VALUES (?, 50, 'Cash')", (cid,))
    sid = db.execute("INSERT INTO sales (invoice_number, grand_total, amount_paid, created_by) VALUES ('X1', 0, 0, ?)",
                     (admin_user["id"],))
    db.execute("INSERT INTO returns (return_number, sale_id, reason, refund_method, refund_amount) "
               "VALUES ('RET-1', ?, 'Other', 'Cash', 20)", (sid,))
    s = db.day_summary(db._today())
    assert s["expected_cash"] == 300 + 40 + 50 - 20
    assert s["credit_given"] == 60
    diff = db.save_day_closing(db._today(), 365, "short 5")
    assert diff == -5
    assert db.day_summary(db._today())["closing"]["counted_cash"] == 365
    db.save_day_closing(db._today(), 370)  # re-closing the same day updates it
    assert db.query_one("SELECT COUNT(*) c FROM day_closings")["c"] == 1


# ---------------- GST summary ----------------
def test_gst_summary_output_minus_input(db, admin_user):
    sid = _supplier(db)
    db.record_purchase_invoice(supplier_id=sid, invoice_number="G1", invoice_date=TODAY,
                               lines=[_line(quantity=10, free_quantity=0, purchase_price=100, mrp=150, gst_rate=12)])
    b = db.query_one("SELECT * FROM batches")
    sale = db.execute("INSERT INTO sales (invoice_number, grand_total, created_by) VALUES ('S1', 448, ?)", (admin_user["id"],))
    db.execute("INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, tax_amount, total) "
               "VALUES (?, ?, ?, 4, 100, 12, 48, 448)", (sale, b["medicine_id"], b["id"]))
    rows = db.gst_summary(TODAY, TODAY)
    r12 = [r for r in rows if r["rate"] == 12][0]
    assert r12["out_tax"] == 48.0 and r12["in_tax"] == 120.0 and r12["net_tax"] == -72.0


# ---------------- counter helpers ----------------
def test_substitutes_same_generic_in_stock_only(db):
    a = db.add_stock_entry(medicine_name="Dolo 650", generic_name="Paracetamol 650", quantity=1, expiry_date=FUTURE,
                           mrp=30, batch_number="A")["medicine_id"]
    db.add_stock_entry(medicine_name="Calpol 650", generic_name="paracetamol 650 ", quantity=5, expiry_date=FUTURE,
                       mrp=28, batch_number="B")
    db.add_stock_entry(medicine_name="Pacimol 650", generic_name="Paracetamol 650", quantity=2, expiry_date=FUTURE,
                       mrp=20, batch_number="C")
    db.add_stock_entry(medicine_name="Crocin", generic_name="Paracetamol 500", quantity=9, expiry_date=FUTURE,
                       mrp=20, batch_number="D")
    subs = db.substitutes(a)
    assert [s["medicine_name"] for s in subs] == ["Pacimol 650", "Calpol 650"]   # cheapest first, other strengths excluded


def test_barcode_lookup(db):
    mid = db.add_stock_entry(medicine_name="Dolo", quantity=1, expiry_date=FUTURE, mrp=30, batch_number="A")["medicine_id"]
    db.update_medicine(mid, barcode="8901234567890")
    assert db.find_by_barcode("8901234567890")["id"] == mid
    assert db.find_by_barcode("000") is None


def test_setup_needed_until_completed(db):
    assert db.setup_needed()
    db.meta_set("setup_complete", "1")
    assert not db.setup_needed()


def test_activity_log_filters(db, admin_user):
    db.log_activity(admin_user["id"], "BILL_CREATED", "INV-1")
    db.log_activity(admin_user["id"], "INVOICE_VOIDED", "INV-1: mistake")
    rows = db.activity(TODAY, TODAY, action="INVOICE_VOIDED")
    assert len(rows) == 1 and rows[0]["username"] == "admin"
    assert len(db.activity(TODAY, TODAY, text="mistake")) == 1
    assert "BILL_CREATED" in db.activity_actions()


# ---------------- 2.0.1: credit-bill returns ----------------
def _credit_bill_with_item(db, admin_user, total=1000.0):
    cid = db.save_customer("Ravi", "9876543210")
    mid = db.add_stock_entry(medicine_name="Dolo", quantity=50, expiry_date=FUTURE, mrp=100, batch_number="A")["medicine_id"]
    b = db.query_one("SELECT id FROM batches")["id"]
    qty = int(total // 100)
    sid = db.execute("INSERT INTO sales (invoice_number, customer_id, grand_total, amount_paid, payment_method, "
                     "payment_status, created_by) VALUES (?, ?, ?, 0, 'Credit', 'Credit', ?)",
                     (db.next_invoice_number(), cid, total, admin_user["id"]))
    si = db.execute("INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, tax_amount, total) "
                    "VALUES (?, ?, ?, ?, 100, 0, 0, ?)", (sid, mid, b, qty, total))
    db.adjust_batch_stock(b, -qty, "SALE", reference_id=sid)
    return cid, sid, si, b


def _ret(db, sid, si, b, qty, method, user):
    return db.create_return(sid, "Wrong medicine", method, [{"sale_item_id": si, "batch_id": b, "quantity": qty,
                                                              "rate": 100, "gst_rate": 0, "tax_amount": 0,
                                                              "total": qty * 100, "restocked": True}], user)


def test_return_on_credit_bill_reduces_balance_not_cash(db, admin_user):
    cid, sid, si, b = _credit_bill_with_item(db, admin_user, 1000)
    assert db.credit_adjustment_split(sid, 300) == (300.0, 0.0)
    _ret(db, sid, si, b, 3, db.CREDIT_ADJUSTMENT, admin_user["id"])
    assert db.customer_balance(cid) == 700.0
    s = db.day_summary(db._today())
    assert s["expected_cash"] == 0                    # nothing paid out of the drawer
    assert all(c["method"] != "Return" for c in s["collections"])   # not shown as money collected
    assert db.customer_statement(cid)[-1]["kind"] == "Return"


def test_credit_adjusted_return_beyond_balance_refunds_rest_in_cash(db, admin_user):
    cid, sid, si, b = _credit_bill_with_item(db, admin_user, 1000)
    db.receive_customer_payment(cid, 800, "Cash")      # balance 200
    assert db.credit_adjustment_split(sid, 500) == (200.0, 300.0)
    _ret(db, sid, si, b, 5, db.CREDIT_ADJUSTMENT, admin_user["id"])
    assert db.customer_balance(cid) == 0.0
    s = db.day_summary(db._today())
    assert s["expected_cash"] == 800 - 300             # 800 collected, 300 refunded in cash


def test_credit_adjustment_needs_a_customer(db, admin_user):
    mid = db.add_stock_entry(medicine_name="X", quantity=5, expiry_date=FUTURE, mrp=10, batch_number="A")["medicine_id"]
    b = db.query_one("SELECT id FROM batches")["id"]
    sid = db.execute("INSERT INTO sales (invoice_number, grand_total, created_by) VALUES ('W1', 10, ?)", (admin_user["id"],))
    si = db.execute("INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, tax_amount, total) "
                    "VALUES (?, ?, ?, 1, 10, 0, 0, 10)", (sid, mid, b))
    with pytest.raises(ValueError, match="no customer"):
        db.create_return(sid, "Other", db.CREDIT_ADJUSTMENT, [{"sale_item_id": si, "batch_id": b, "quantity": 1,
                         "rate": 10, "gst_rate": 0, "tax_amount": 0, "total": 10, "restocked": True}], None)


# ---------------- 2.0.1: held bills survive a restart ----------------
def test_held_bills_persist_across_connections(db, tmp_path, admin_user):
    from db import Database
    snap = {"cart": [{"medicine_id": 1, "qty": 2}], "customer": "Ravi", "total": 64.0}
    hid = db.hold_bill(snap, admin_user["id"])
    db.close()
    db2 = Database(db_path=tmp_path / "test_medbill.db")      # "app restarted"
    rows = db2.held_bills()
    assert len(rows) == 1 and rows[0]["customer"] == "Ravi" and rows[0]["username"] == "admin"
    assert db2.take_held_bill(hid) == snap
    assert db2.held_bills() == []
    with pytest.raises(ValueError, match="no longer there"):
        db2.take_held_bill(hid)
    with pytest.raises(ValueError, match="nothing"):
        db2.hold_bill({"cart": []})
    db2.close()
    # reopen so the fixture's own close() has a live connection
    db.conn = Database(db_path=tmp_path / "test_medbill.db").conn

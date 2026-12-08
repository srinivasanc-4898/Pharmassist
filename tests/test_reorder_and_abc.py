from utils.gst_engine import LineItemCalc


def _sell(db, admin_user, medicine_id, batch_id, qty, rate, gst_rate=0.0):
    calc = LineItemCalc(quantity=qty, rate=rate, gst_rate=gst_rate)
    sale_id = db.execute(
        """INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, sgst_total,
                               grand_total, created_by)
           VALUES (?, ?, 0, 0, 0, ?, ?)""",
        (db.next_invoice_number(), calc.taxable_value, calc.total, admin_user["id"]),
    )
    db.execute(
        """INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate,
                                    discount_pct, tax_amount, total)
           VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
        (sale_id, medicine_id, batch_id, qty, rate, gst_rate, calc.tax_amount, calc.total),
    )
    db.adjust_batch_stock(batch_id, -qty, "SALE", reference_id=sale_id, user_id=admin_user["id"])
    return sale_id


# ---------------- Reorder suggestions ----------------

def test_low_stock_medicine_is_suggested(db, make_medicine, make_batch):
    mid = make_medicine("Low Stock Med", minimum_stock=50)
    make_batch(mid, quantity=10)

    suggestions = db.reorder_suggestions()
    assert len(suggestions) == 1
    assert suggestions[0]["medicine_name"] == "Low Stock Med"
    assert suggestions[0]["suggested_reorder_qty"] >= 40  # 50 - 10


def test_well_stocked_medicine_is_not_suggested(db, make_medicine, make_batch):
    mid = make_medicine("Well Stocked Med", minimum_stock=10)
    make_batch(mid, quantity=500, expiry_days=400)

    suggestions = db.reorder_suggestions()
    assert suggestions == []


def test_near_expiry_batch_triggers_suggestion_even_with_ok_stock(db, make_medicine, make_batch):
    mid = make_medicine("Near Expiry Med", minimum_stock=10)
    make_batch(mid, quantity=200, expiry_days=30)  # plenty of stock, but expiring soon

    suggestions = db.reorder_suggestions()
    assert len(suggestions) == 1
    assert suggestions[0]["nearest_expiry"] is not None


# ---------------- ABC analysis ----------------

def test_single_top_seller_is_class_a_even_at_100_percent(db, admin_user, make_medicine, make_batch):
    # Edge case regression test: a lone top-revenue item must not be misclassified
    # as C just because its own cumulative % reaches 100%.
    mid = make_medicine("Solo Seller")
    bid = make_batch(mid, quantity=100)
    _sell(db, admin_user, mid, bid, qty=10, rate=10.0)

    abc = db.abc_analysis("2000-01-01", "2100-01-01")
    assert len(abc) == 1
    assert abc[0]["class"] == "A"


def test_abc_classification_boundaries(db, admin_user, make_medicine, make_batch):
    # Revenue split 700 / 200 / 100 out of 1000 total.
    # Item 1: cumulative_before=0%   -> A
    # Item 2: cumulative_before=70%  -> not < 70, so B
    # Item 3: cumulative_before=90%  -> not < 90, so C
    mid1 = make_medicine("Big Seller")
    bid1 = make_batch(mid1, quantity=100)
    _sell(db, admin_user, mid1, bid1, qty=7, rate=100.0)  # 700 revenue

    mid2 = make_medicine("Mid Seller")
    bid2 = make_batch(mid2, quantity=100)
    _sell(db, admin_user, mid2, bid2, qty=2, rate=100.0)  # 200 revenue

    mid3 = make_medicine("Small Seller")
    bid3 = make_batch(mid3, quantity=100)
    _sell(db, admin_user, mid3, bid3, qty=1, rate=100.0)  # 100 revenue

    abc = db.abc_analysis("2000-01-01", "2100-01-01")
    by_name = {r["medicine_name"]: r for r in abc}
    assert by_name["Big Seller"]["class"] == "A"
    assert by_name["Mid Seller"]["class"] == "B"
    assert by_name["Small Seller"]["class"] == "C"


def test_abc_analysis_empty_period_returns_empty(db):
    assert db.abc_analysis("2000-01-01", "2000-01-02") == []


def test_abc_analysis_ignores_voided_sales(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Voided Sale Med")
    bid = make_batch(mid, quantity=100)
    sale_id = _sell(db, admin_user, mid, bid, qty=10, rate=10.0)
    db.execute("UPDATE sales SET voided = 1 WHERE id = ?", (sale_id,))

    abc = db.abc_analysis("2000-01-01", "2100-01-01")
    assert abc == []

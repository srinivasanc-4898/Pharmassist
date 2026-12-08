from utils.gst_engine import LineItemCalc


def _make_sale(db, admin_user, medicine_id, batch_id, qty, rate=12.0, gst_rate=12.0):
    calc = LineItemCalc(quantity=qty, rate=rate, gst_rate=gst_rate)
    sale_id = db.execute(
        """INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, sgst_total,
                               grand_total, payment_method, payment_status, amount_paid, created_by)
           VALUES (?, ?, 0, ?, ?, ?, 'Cash', 'Paid', ?, ?)""",
        (db.next_invoice_number(), calc.taxable_value, calc.cgst, calc.sgst, calc.total,
         calc.total, admin_user["id"]),
    )
    sale_item_id = db.execute(
        """INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate,
                                    discount_pct, tax_amount, total)
           VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
        (sale_id, medicine_id, batch_id, qty, rate, gst_rate, calc.tax_amount, calc.total),
    )
    db.adjust_batch_stock(batch_id, -qty, "SALE", reference_id=sale_id, user_id=admin_user["id"])
    return sale_id, sale_item_id


def test_return_with_restock_increases_stock(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Paracetamol 500mg Tablet")
    bid = make_batch(mid, quantity=100)
    sale_id, sale_item_id = _make_sale(db, admin_user, mid, bid, qty=10)

    assert db.query_one("SELECT quantity FROM batches WHERE id = ?", (bid,))["quantity"] == 90

    calc = LineItemCalc(quantity=3, rate=12.0, gst_rate=12.0)
    db.create_return(sale_id, "Wrong medicine", "Cash", [{
        "sale_item_id": sale_item_id, "batch_id": bid, "quantity": 3, "rate": 12.0,
        "gst_rate": 12.0, "tax_amount": calc.tax_amount, "total": calc.total, "restocked": True,
    }], admin_user["id"])

    assert db.query_one("SELECT quantity FROM batches WHERE id = ?", (bid,))["quantity"] == 93


def test_return_without_restock_leaves_stock_unchanged(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Paracetamol 500mg Tablet")
    bid = make_batch(mid, quantity=100)
    sale_id, sale_item_id = _make_sale(db, admin_user, mid, bid, qty=10)

    stock_after_sale = db.query_one("SELECT quantity FROM batches WHERE id = ?", (bid,))["quantity"]

    calc = LineItemCalc(quantity=2, rate=12.0, gst_rate=12.0)
    db.create_return(sale_id, "Patient reaction", "Cash", [{
        "sale_item_id": sale_item_id, "batch_id": bid, "quantity": 2, "rate": 12.0,
        "gst_rate": 12.0, "tax_amount": calc.tax_amount, "total": calc.total, "restocked": False,
    }], admin_user["id"])

    stock_after_return = db.query_one("SELECT quantity FROM batches WHERE id = ?", (bid,))["quantity"]
    assert stock_after_return == stock_after_sale  # unchanged, item was discarded not restocked


def test_already_returned_quantity_is_tracked(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Paracetamol 500mg Tablet")
    bid = make_batch(mid, quantity=100)
    sale_id, sale_item_id = _make_sale(db, admin_user, mid, bid, qty=10)

    calc = LineItemCalc(quantity=3, rate=12.0, gst_rate=12.0)
    db.create_return(sale_id, "Wrong medicine", "Cash", [{
        "sale_item_id": sale_item_id, "batch_id": bid, "quantity": 3, "rate": 12.0,
        "gst_rate": 12.0, "tax_amount": calc.tax_amount, "total": calc.total, "restocked": True,
    }], admin_user["id"])

    rows = db.sale_items_for_return(sale_id)
    assert rows[0]["already_returned"] == 3
    # can still return the remaining 7, but not more than that
    assert rows[0]["quantity"] - rows[0]["already_returned"] == 7


def test_return_refund_amount_matches_line_items(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Amoxicillin 500mg Capsule")
    bid = make_batch(mid, quantity=50)
    sale_id, sale_item_id = _make_sale(db, admin_user, mid, bid, qty=5, rate=45.0, gst_rate=5.0)

    calc = LineItemCalc(quantity=2, rate=45.0, gst_rate=5.0)
    return_id = db.create_return(sale_id, "Damaged", "UPI", [{
        "sale_item_id": sale_item_id, "batch_id": bid, "quantity": 2, "rate": 45.0,
        "gst_rate": 5.0, "tax_amount": calc.tax_amount, "total": calc.total, "restocked": False,
    }], admin_user["id"])

    ret = db.query_one("SELECT * FROM returns WHERE id = ?", (return_id,))
    assert ret["refund_amount"] == calc.total

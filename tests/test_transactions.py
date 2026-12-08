import pytest


def test_adjust_batch_stock_rejects_negative_result(db, make_medicine, make_batch):
    mid = make_medicine("Guard Test Med")
    bid = make_batch(mid, quantity=10)

    with pytest.raises(ValueError):
        db.adjust_batch_stock(bid, -50, "SALE")

    # stock must be unchanged after the rejected attempt
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert batch["quantity"] == 10


def test_adjust_batch_stock_allows_exact_zero(db, make_medicine, make_batch):
    # Selling exactly the remaining stock (down to zero) is legitimate --
    # only going negative should be rejected.
    mid = make_medicine("Exact Zero Med")
    bid = make_batch(mid, quantity=10)

    db.adjust_batch_stock(bid, -10, "SALE")
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert batch["quantity"] == 0


def test_transaction_commits_all_statements_together(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Tx Commit Med")
    bid = make_batch(mid, quantity=100)

    with db.transaction():
        db.execute(
            "INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, "
            "sgst_total, grand_total, created_by) VALUES ('TX-COMMIT', 10, 0, 0, 0, 10, ?)",
            (admin_user["id"],),
        )
        db.adjust_batch_stock(bid, -10, "SALE", user_id=admin_user["id"])

    sale = db.query_one("SELECT * FROM sales WHERE invoice_number = 'TX-COMMIT'")
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert sale is not None
    assert batch["quantity"] == 90


def test_transaction_rolls_back_on_failure_leaving_no_orphaned_data(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Tx Rollback Med")
    bid = make_batch(mid, quantity=50)

    with pytest.raises(ValueError):
        with db.transaction():
            db.execute(
                "INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, "
                "sgst_total, grand_total, created_by) VALUES ('TX-ROLLBACK', 10, 0, 0, 0, 10, ?)",
                (admin_user["id"],),
            )
            db.adjust_batch_stock(bid, -10, "SALE", user_id=admin_user["id"])  # succeeds: 50->40
            db.adjust_batch_stock(bid, -99999, "SALE", user_id=admin_user["id"])  # fails: triggers rollback

    # Neither statement should have stuck -- both roll back together.
    sale = db.query_one("SELECT * FROM sales WHERE invoice_number = 'TX-ROLLBACK'")
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert sale is None
    assert batch["quantity"] == 50  # unchanged, not 40


def test_nested_transactions_collapse_into_outer(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Nested Tx Med")
    bid = make_batch(mid, quantity=50)

    with db.transaction():
        db.execute(
            "INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, "
            "sgst_total, grand_total, created_by) VALUES ('TX-OUTER', 10, 0, 0, 0, 10, ?)",
            (admin_user["id"],),
        )
        with db.transaction():  # nested -- should not commit/rollback independently
            db.adjust_batch_stock(bid, -5, "SALE", user_id=admin_user["id"])

    sale = db.query_one("SELECT * FROM sales WHERE invoice_number = 'TX-OUTER'")
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert sale is not None
    assert batch["quantity"] == 45


def test_create_return_is_atomic_on_failure(db, admin_user, make_medicine, make_batch):
    # A return with multiple line items, where one references a batch that
    # doesn't exist (simulating some future data-integrity edge case) --
    # the whole return must roll back, not partially apply.
    mid = make_medicine("Return Atomicity Med")
    bid = make_batch(mid, quantity=20)
    sale_id = db.execute(
        "INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, "
        "sgst_total, grand_total, created_by) VALUES ('RTEST', 100, 0, 0, 0, 100, ?)",
        (admin_user["id"],),
    )
    sale_item_id = db.execute(
        "INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, "
        "discount_pct, tax_amount, total) VALUES (?, ?, ?, 10, 10, 12, 0, 12, 112)",
        (sale_id, mid, bid),
    )
    db.adjust_batch_stock(bid, -10, "SALE", user_id=admin_user["id"])  # stock now 10

    with pytest.raises(Exception):
        db.create_return(sale_id, "Test", "Cash", [
            {"sale_item_id": sale_item_id, "batch_id": bid, "quantity": 3, "rate": 10,
             "gst_rate": 12, "tax_amount": 3.6, "total": 33.6, "restocked": True},
            {"sale_item_id": sale_item_id, "batch_id": 999999, "quantity": 3, "rate": 10,
             "gst_rate": 12, "tax_amount": 3.6, "total": 33.6, "restocked": True},  # bad batch id
        ], admin_user["id"])

    returns = db.query("SELECT * FROM returns WHERE sale_id = ?", (sale_id,))
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert len(returns) == 0  # no orphaned return header
    assert batch["quantity"] == 10  # not partially restocked from the first (valid) line item

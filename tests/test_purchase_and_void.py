def test_create_purchase_invoice_records_header_items_and_stock(db, admin_user):
    mid1 = db.execute(
        "INSERT INTO medicines (medicine_name, gst_rate, minimum_stock) VALUES ('PI Med 1', 12, 10)"
    )
    mid2 = db.execute(
        "INSERT INTO medicines (medicine_name, gst_rate, minimum_stock) VALUES ('PI Med 2', 5, 10)"
    )
    supplier_id = db.get_or_create_supplier("Test Distributor")

    purchase_id = db.create_purchase_invoice(
        supplier_id, "Test Distributor", "33XYZ1234A1Z5", "DIST-INV-100", "2026-08-01",
        [
            {"medicine_id": mid1, "batch_number": "B1", "expiry_date": "2027-12-31",
             "quantity": 100, "free_quantity": 10, "purchase_price": 8.0,
             "selling_price": 12.0, "mrp": 15.0, "gst_rate": 12},
            {"medicine_id": mid2, "batch_number": "B2", "expiry_date": "2027-06-30",
             "quantity": 50, "free_quantity": 0, "purchase_price": 20.0,
             "selling_price": 30.0, "mrp": 35.0, "gst_rate": 5},
        ],
        admin_user["id"],
    )

    header, items = db.purchase_invoice_detail(purchase_id)
    assert header["invoice_number"] == "DIST-INV-100"
    assert header["total_amount"] == round(100 * 8.0 + 50 * 20.0, 2)
    assert len(items) == 2

    batch1 = db.query_one("SELECT * FROM batches WHERE medicine_id = ? AND batch_number = 'B1'", (mid1,))
    assert batch1["quantity"] == 110  # 100 + 10 free, all sellable
    assert batch1["free_quantity"] == 10


def test_create_purchase_invoice_updates_supplier_ledger(db, admin_user):
    mid = db.execute(
        "INSERT INTO medicines (medicine_name, gst_rate, minimum_stock) VALUES ('PI Med', 12, 10)"
    )
    supplier_id = db.get_or_create_supplier("Ledger Test Distributor")

    db.create_purchase_invoice(
        supplier_id, "Ledger Test Distributor", "", "INV-200", "2026-08-01",
        [{"medicine_id": mid, "batch_number": "B1", "expiry_date": "2027-12-31",
          "quantity": 10, "free_quantity": 0, "purchase_price": 100.0,
          "selling_price": 150.0, "mrp": 180.0, "gst_rate": 12}],
        admin_user["id"],
    )
    balance = [b for b in db.supplier_balances() if b["id"] == supplier_id][0]
    assert balance["outstanding"] == 1000.0


def test_create_purchase_invoice_rejects_duplicate_invoice_number(db, admin_user):
    supplier_id = db.get_or_create_supplier("Dup Test Distributor")
    db.create_purchase_invoice(supplier_id, "Dup Test Distributor", "", "DUP-1", "2026-08-01", [], admin_user["id"])

    import pytest
    with pytest.raises(ValueError):
        db.create_purchase_invoice(supplier_id, "Dup Test Distributor", "", "DUP-1", "2026-08-02", [], admin_user["id"])


def test_create_purchase_invoice_is_atomic_on_failure(db, admin_user):
    # A line item referencing a nonexistent medicine_id should roll back
    # the whole invoice, not partially create batches for the valid lines.
    mid_valid = db.execute(
        "INSERT INTO medicines (medicine_name, gst_rate, minimum_stock) VALUES ('Valid Med', 12, 10)"
    )
    supplier_id = db.get_or_create_supplier("Atomicity Test Distributor")

    import pytest
    with pytest.raises(Exception):
        db.create_purchase_invoice(
            supplier_id, "Atomicity Test Distributor", "", "ATOMIC-1", "2026-08-01",
            [
                {"medicine_id": mid_valid, "batch_number": "B1", "expiry_date": "2027-12-31",
                 "quantity": 10, "free_quantity": 0, "purchase_price": 10.0,
                 "selling_price": 15.0, "mrp": 18.0, "gst_rate": 12},
                {"medicine_id": 999999, "batch_number": "B2", "expiry_date": "2027-12-31",
                 "quantity": 10, "free_quantity": 0, "purchase_price": 10.0,
                 "selling_price": 15.0, "mrp": 18.0, "gst_rate": 12},
            ],
            admin_user["id"],
        )

    purchases = db.query("SELECT * FROM purchases WHERE invoice_number = 'ATOMIC-1'")
    assert len(purchases) == 0  # rolled back entirely
    batches = db.query("SELECT * FROM batches WHERE medicine_id = ?", (mid_valid,))
    assert len(batches) == 0  # the valid line's batch didn't get orphaned either


# ---------------- Void Invoice ----------------

def _make_sale_for_void(db, admin_user, medicine_id, batch_id, qty=10):
    sale_id = db.execute(
        "INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, sgst_total, "
        "grand_total, created_by) VALUES ('VOID-1', 100, 0, 6, 6, 112, ?)",
        (admin_user["id"],),
    )
    db.execute(
        "INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, "
        "discount_pct, tax_amount, total) VALUES (?, ?, ?, ?, 10, 12, 0, 12, 112)",
        (sale_id, medicine_id, batch_id, qty),
    )
    db.adjust_batch_stock(batch_id, -qty, "SALE", reference_id=sale_id, user_id=admin_user["id"])
    return sale_id


def test_void_sale_restocks_all_items(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Void Test Med")
    bid = make_batch(mid, quantity=50)
    sale_id = _make_sale_for_void(db, admin_user, mid, bid, qty=10)

    assert db.query_one("SELECT quantity FROM batches WHERE id = ?", (bid,))["quantity"] == 40

    db.void_sale(sale_id, "Billed to wrong customer", admin_user["id"])

    batch = db.query_one("SELECT quantity FROM batches WHERE id = ?", (bid,))
    sale = db.query_one("SELECT * FROM sales WHERE id = ?", (sale_id,))
    assert batch["quantity"] == 50
    assert sale["voided"] == 1
    assert sale["void_reason"] == "Billed to wrong customer"
    assert sale["voided_by"] == admin_user["id"]


def test_void_sale_rejects_double_void(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Double Void Med")
    bid = make_batch(mid, quantity=50)
    sale_id = _make_sale_for_void(db, admin_user, mid, bid, qty=10)
    db.void_sale(sale_id, "First void", admin_user["id"])

    import pytest
    with pytest.raises(ValueError):
        db.void_sale(sale_id, "Second attempt", admin_user["id"])


def test_voided_sales_report_lists_voided_invoices(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Report Test Med")
    bid = make_batch(mid, quantity=50)
    sale_id = _make_sale_for_void(db, admin_user, mid, bid, qty=10)
    db.void_sale(sale_id, "Test reason", admin_user["id"])

    report = db.voided_sales_report("2000-01-01", "2100-01-01")
    assert len(report) == 1
    assert report[0]["invoice_number"] == "VOID-1"
    assert report[0]["voided_by_username"] == "admin"


# ---------------- Login rate limiting ----------------

def test_account_not_locked_initially(db):
    locked, until = db.is_account_locked("admin")
    assert not locked


def test_account_locks_after_threshold_failed_attempts(db):
    for _ in range(db.MAX_FAILED_LOGIN_ATTEMPTS - 1):
        db.record_failed_login("admin")
    locked, _ = db.is_account_locked("admin")
    assert not locked  # one below threshold

    db.record_failed_login("admin")  # hits threshold
    locked2, until2 = db.is_account_locked("admin")
    assert locked2
    assert until2 is not None


def test_reset_failed_login_clears_lock(db):
    for _ in range(db.MAX_FAILED_LOGIN_ATTEMPTS):
        db.record_failed_login("admin")
    assert db.is_account_locked("admin")[0]

    db.reset_failed_login("admin")
    assert not db.is_account_locked("admin")[0]


def test_record_failed_login_for_nonexistent_user_is_safe(db):
    db.record_failed_login("totally_fake_user_xyz")  # must not raise

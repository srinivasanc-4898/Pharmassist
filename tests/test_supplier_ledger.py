def test_get_or_create_supplier_is_idempotent(db):
    id1 = db.get_or_create_supplier("Chennai Distributors", "33ABC1234D1Z5", "+91 90000 11111")
    id2 = db.get_or_create_supplier("Chennai Distributors")
    assert id1 == id2


def test_purchase_increases_outstanding_balance(db, admin_user):
    supplier_id = db.get_or_create_supplier("Chennai Distributors")
    db.execute(
        "INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by) "
        "VALUES (?, 'PURCHASE', 5000, 'stock purchase', ?)",
        (supplier_id, admin_user["id"]),
    )
    balances = db.supplier_balances()
    assert balances[0]["outstanding"] == 5000.0


def test_payment_reduces_outstanding_balance(db, admin_user):
    supplier_id = db.get_or_create_supplier("Chennai Distributors")
    db.execute(
        "INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by) "
        "VALUES (?, 'PURCHASE', 5000, 'stock purchase', ?)",
        (supplier_id, admin_user["id"]),
    )
    db.record_supplier_payment(supplier_id, 2000, "partial NEFT payment", admin_user["id"])

    balances = db.supplier_balances()
    assert balances[0]["outstanding"] == 3000.0


def test_opening_balance_is_included(db):
    supplier_id = db.execute(
        "INSERT INTO suppliers (name, opening_balance) VALUES ('Legacy Supplier', 1500)"
    )
    balances = db.supplier_balances()
    match = [b for b in balances if b["id"] == supplier_id][0]
    assert match["outstanding"] == 1500.0


def test_supplier_ledger_lists_transactions_in_order(db, admin_user):
    supplier_id = db.get_or_create_supplier("Tamilnadu Pharma Agencies")
    db.execute(
        "INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by) "
        "VALUES (?, 'PURCHASE', 1000, 'first', ?)", (supplier_id, admin_user["id"]),
    )
    db.record_supplier_payment(supplier_id, 400, "second", admin_user["id"])

    ledger = db.supplier_ledger(supplier_id)
    assert len(ledger) == 2
    assert ledger[0]["transaction_type"] == "PURCHASE"
    assert ledger[1]["transaction_type"] == "PAYMENT"


def test_supplier_never_goes_negative_unexpectedly(db, admin_user):
    # Paying more than owed is allowed (e.g. advance payment) -- outstanding can go negative,
    # and that's correct behavior (it means the supplier owes YOU a credit), not a bug.
    supplier_id = db.get_or_create_supplier("Advance Payment Supplier")
    db.record_supplier_payment(supplier_id, 500, "advance payment", admin_user["id"])
    balances = db.supplier_balances()
    assert balances[0]["outstanding"] == -500.0

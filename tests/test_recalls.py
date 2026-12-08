def test_recalling_a_batch_excludes_it_from_availability(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Cough Syrup X")
    bid1 = make_batch(mid, quantity=30, batch_number="B1")
    bid2 = make_batch(mid, quantity=20, batch_number="B2", expiry_days=400)

    assert len(db.available_batches_for_medicine(mid)) == 2

    db.create_recall(mid, bid1, "Contamination reported by manufacturer",
                      "Manufacturer notice dated 2026-08-01", admin_user["id"])

    available = db.available_batches_for_medicine(mid)
    assert len(available) == 1
    assert available[0]["id"] == bid2


def test_recalling_entire_medicine_blocks_all_batches(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Cough Syrup X")
    make_batch(mid, quantity=30, batch_number="B1")
    make_batch(mid, quantity=20, batch_number="B2", expiry_days=400)

    db.create_recall(mid, None, "Full product recall", "Regulatory withdrawal", admin_user["id"])

    assert db.available_batches_for_medicine(mid) == []


def test_recalled_batches_lists_only_recalled_ones(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Cough Syrup X")
    bid1 = make_batch(mid, quantity=30, batch_number="B1")
    make_batch(mid, quantity=20, batch_number="B2", expiry_days=400)

    db.create_recall(mid, bid1, "Contamination", None, admin_user["id"])

    recalled = db.recalled_batches()
    assert len(recalled) == 1
    assert recalled[0]["batch_number"] == "B1"


def test_recalls_report_records_reason_and_history(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Cough Syrup X")
    bid = make_batch(mid, quantity=30)

    db.create_recall(mid, bid, "Contamination reported by manufacturer", "Batch withdrawn nationwide", admin_user["id"])

    report = db.recalls_report()
    assert len(report) == 1
    assert report[0]["reason"] == "Contamination reported by manufacturer"
    assert report[0]["notes"] == "Batch withdrawn nationwide"


def test_recalled_batch_stock_quantity_is_unchanged_by_recall(db, admin_user, make_medicine, make_batch):
    # Recalling shouldn't zero out the quantity -- it's a distinct flag from
    # stock count, so the pharmacy still knows how much physical stock to
    # pull/dispose of, it just can't be billed.
    mid = make_medicine("Cough Syrup X")
    bid = make_batch(mid, quantity=30)

    db.create_recall(mid, bid, "Contamination", None, admin_user["id"])

    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert batch["quantity"] == 30
    assert batch["recalled"] == 1


def test_expired_batch_and_recalled_batch_are_independent_flags(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Old Stock Med")
    bid = make_batch(mid, quantity=10, expiry_days=-5)  # already expired

    # available_batches_for_medicine already excludes expired stock regardless of recall
    assert db.available_batches_for_medicine(mid) == []

    db.create_recall(mid, bid, "Also recalled for good measure", None, admin_user["id"])
    batch = db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))
    assert batch["recalled"] == 1
    assert db.available_batches_for_medicine(mid) == []  # still excluded, now for two reasons

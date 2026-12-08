from utils.nlem_2022 import NLEM_2022_MEDICINES


def test_nlem_data_has_384_unique_entries():
    assert len(NLEM_2022_MEDICINES) == 384
    names = [n for n, c in NLEM_2022_MEDICINES]
    assert len(names) == len(set(names))


def test_nlem_every_entry_has_name_and_category():
    for name, category in NLEM_2022_MEDICINES:
        assert name.strip()
        assert category.strip()


def test_seed_nlem_medicines_creates_all_384(db):
    created = db.seed_nlem_medicines()
    assert created == 384
    total = db.query_one("SELECT COUNT(*) AS c FROM medicines WHERE status = 'Active'")
    assert total["c"] == 384


def test_seed_nlem_medicines_is_idempotent(db):
    first = db.seed_nlem_medicines()
    second = db.seed_nlem_medicines()
    assert first == 384
    assert second == 0  # nothing new to create the second time
    total = db.query_one("SELECT COUNT(*) AS c FROM medicines WHERE status = 'Active'")
    assert total["c"] == 384  # no duplicates


def test_seed_nlem_defaults_to_schedule_h_conservatively(db):
    db.seed_nlem_medicines()
    morphine = db.query_one("SELECT * FROM medicines WHERE medicine_name = 'Morphine'")
    assert morphine["schedule_type"] == "Schedule H"
    assert morphine["requires_prescription"] == 1


def test_seed_nlem_preserves_manually_added_medicine_with_same_name(db):
    # If the pharmacist already added "Paracetamol" manually (e.g. with real
    # stock and a custom GST rate) before ever loading NLEM, seeding must not
    # overwrite it.
    db.execute(
        "INSERT INTO medicines (medicine_name, gst_rate, minimum_stock, schedule_type) "
        "VALUES ('Paracetamol', 5.0, 99, 'OTC')"
    )
    db.seed_nlem_medicines()
    rows = db.query("SELECT * FROM medicines WHERE medicine_name = 'Paracetamol'")
    assert len(rows) == 1  # not duplicated
    assert rows[0]["gst_rate"] == 5.0  # original values preserved, not overwritten
    assert rows[0]["minimum_stock"] == 99


def test_amazon_style_substring_search_after_nlem_seed(db):
    # The core ask: typing a substring anywhere in the name surfaces matches,
    # not just prefix matches.
    db.seed_nlem_medicines()
    results = db.search_medicines("cet")
    names = [r["medicine_name"] for r in results]
    assert "Cetirizine" in names
    assert "Acetazolamide" in names  # "cet" appears mid-word too


def test_category_search_after_nlem_seed(db):
    db.seed_nlem_medicines()
    results = db.search_medicines("Cardiovascular")
    assert len(results) == 25  # matches the known NLEM 2022 category count


def test_custom_medicine_joins_pool_permanently_alongside_nlem(db, admin_user):
    # This is the exact "AA1234" scenario from the request: add a custom
    # medicine, and future searches find it right alongside the government list.
    db.seed_nlem_medicines()

    medicine_id = db.execute(
        "INSERT INTO medicines (medicine_name, gst_rate, minimum_stock) VALUES ('AA1234', 12.0, 10)"
    )

    results = db.search_medicines("AA1234")
    assert len(results) == 1
    assert results[0]["id"] == medicine_id

    total = db.query_one("SELECT COUNT(*) AS c FROM medicines WHERE status = 'Active'")
    assert total["c"] == 385  # 384 NLEM + 1 custom

    partial = db.search_medicines("A123")
    assert any(r["medicine_name"] == "AA1234" for r in partial)


def test_nlem_seed_alone_triggers_no_false_dashboard_alerts(db):
    # Regression test for a real reported bug: loading NLEM 2022 (384
    # catalog-only medicines, zero starting stock by design) with no
    # manual stock entries must NOT flood low-stock/out-of-stock/reorder
    # with hundreds of false alerts for medicines nobody actually stocks.
    db.seed_nlem_medicines()

    assert db.low_stock_medicines() == []
    assert db.out_of_stock_medicines() == []
    assert db.reorder_suggestions() == []


def test_nlem_seed_then_real_stock_still_triggers_correct_alerts(db, admin_user):
    # The fix for the above must not hide genuine alerts once a medicine
    # actually has real inventory tracked against it.
    db.seed_nlem_medicines()

    mid = db.query_one("SELECT id FROM medicines WHERE medicine_name = 'Paracetamol'")["id"]
    batch_id = db.execute(
        "INSERT INTO batches (medicine_id, batch_number, expiry_date, quantity) "
        "VALUES (?, 'B1', date('now', '+300 days'), 0)",
        (mid,),
    )
    db.adjust_batch_stock(batch_id, 5, "PURCHASE", user_id=admin_user["id"])  # below default minimum_stock=10

    low_stock = db.low_stock_medicines()
    assert len(low_stock) == 1
    assert low_stock[0]["medicine_name"] == "Paracetamol"
    assert db.out_of_stock_medicines() == []  # has 5 units, not zero -- correctly NOT out of stock

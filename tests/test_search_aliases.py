def test_search_by_partial_name_matches_all_forms(db, make_medicine):
    make_medicine("Paracetamol 250mg Syrup", generic_name="Paracetamol")
    make_medicine("Paracetamol 500mg Tablet", generic_name="Paracetamol")
    make_medicine("Paracetamol 650mg Tablet", generic_name="Paracetamol")
    make_medicine("Amoxicillin 500mg Capsule", generic_name="Amoxicillin")

    results = db.search_medicines("Para")
    names = {r["medicine_name"] for r in results}
    assert names == {
        "Paracetamol 250mg Syrup", "Paracetamol 500mg Tablet", "Paracetamol 650mg Tablet",
    }


def test_search_by_generic_name_finds_all_brand_forms(db, make_medicine):
    make_medicine("Paracetamol 500mg Tablet", generic_name="Paracetamol")
    make_medicine("Paracetamol 650mg Tablet", generic_name="Paracetamol")
    make_medicine("Amoxicillin 500mg Capsule", generic_name="Amoxicillin")

    results = db.search_medicines("Paracetamol")
    assert len(results) == 2
    assert all(r["generic_name"] == "Paracetamol" for r in results)


def test_search_by_brand_alias_resolves_to_generic_record(db, make_medicine):
    mid = make_medicine("Paracetamol 650mg Tablet", generic_name="Paracetamol")
    db.add_medicine_alias(mid, "Dolo 650", "brand")

    results = db.search_medicines("Dolo")
    assert len(results) == 1
    assert results[0]["medicine_name"] == "Paracetamol 650mg Tablet"


def test_search_by_alt_spelling_alias(db, make_medicine):
    mid = make_medicine("Cetirizine 10mg Tablet", generic_name="Cetirizine")
    db.add_medicine_alias(mid, "Cetrizine", "alt_spelling")  # common misspelling

    results = db.search_medicines("Cetrizine")
    assert len(results) == 1
    assert results[0]["id"] == mid


def test_search_does_not_cross_contaminate_unrelated_medicines(db, make_medicine):
    make_medicine("Paracetamol 500mg Tablet", generic_name="Paracetamol")
    make_medicine("Amoxicillin 500mg Capsule", generic_name="Amoxicillin")

    results = db.search_medicines("Amox")
    assert len(results) == 1
    assert "Amoxicillin" in results[0]["medicine_name"]


def test_search_ranks_exact_prefix_above_generic_only_match(db, make_medicine):
    make_medicine("Paracetamol 650mg Tablet", generic_name="Paracetamol")
    make_medicine("Ibuprofen + Paracetamol Tablet", generic_name="Ibuprofen+Paracetamol")

    results = db.search_medicines("Paracetamol 650")
    assert results[0]["medicine_name"] == "Paracetamol 650mg Tablet"


def test_search_by_batch_number(db, make_medicine, make_batch):
    mid = make_medicine("Azithromycin 500mg Tablet")
    make_batch(mid, quantity=50, batch_number="AZI-XYZ-9")

    results = db.search_medicines("AZI-XYZ")
    assert len(results) == 1
    assert results[0]["id"] == mid


def test_search_excludes_discontinued_medicines(db, make_medicine):
    mid = make_medicine("Old Discontinued Drug")
    db.execute("UPDATE medicines SET status = 'Discontinued' WHERE id = ?", (mid,))

    results = db.search_medicines("Discontinued")
    assert results == []


def test_add_and_remove_alias(db, make_medicine):
    mid = make_medicine("Fexofenadine 120mg Tablet")
    alias_id = db.add_medicine_alias(mid, "Allegra 120", "brand")
    assert len(db.aliases_for_medicine(mid)) == 1

    db.remove_medicine_alias(alias_id)
    assert len(db.aliases_for_medicine(mid)) == 0


def test_adding_duplicate_alias_does_not_create_two_rows(db, make_medicine):
    mid = make_medicine("Omeprazole 20mg Capsule")
    db.add_medicine_alias(mid, "Omez", "brand")
    db.add_medicine_alias(mid, "Omez", "brand")  # duplicate on purpose
    assert len(db.aliases_for_medicine(mid)) == 1

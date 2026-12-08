def test_otc_medicine_does_not_require_prescription(db, make_medicine):
    mid = make_medicine("Paracetamol 500mg Tablet", schedule_type="OTC", requires_prescription=0)
    assert mid not in [None]  # sanity
    info = db.medicine_schedule_info(mid)
    assert info["requires_prescription"] == 0
    assert "OTC" not in db.RESTRICTED_SCHEDULES


def test_schedule_h_is_restricted(db, make_medicine):
    mid = make_medicine("Some Antibiotic", schedule_type="Schedule H", requires_prescription=1)
    info = db.medicine_schedule_info(mid)
    assert info["schedule_type"] in db.RESTRICTED_SCHEDULES


def test_schedule_h1_requires_register_entry(db, make_medicine):
    mid = make_medicine("Alprazolam 0.25mg", schedule_type="Schedule H1", requires_prescription=1)
    info = db.medicine_schedule_info(mid)
    assert info["schedule_type"] in db.REGISTER_REQUIRED_SCHEDULES


def test_schedule_x_requires_register_entry(db, make_medicine):
    mid = make_medicine("Morphine 10mg", schedule_type="Schedule X", requires_prescription=1)
    info = db.medicine_schedule_info(mid)
    assert info["schedule_type"] in db.REGISTER_REQUIRED_SCHEDULES


def _sell_one(db, admin_user, medicine_id, batch_id, qty=5, prescription_number="RX-001"):
    sale_id = db.execute(
        """INSERT INTO sales (invoice_number, subtotal, discount_total, cgst_total, sgst_total,
                               grand_total, payment_method, payment_status, amount_paid,
                               created_by, prescription_number)
           VALUES (?, 100, 0, 0, 0, 100, 'Cash', 'Paid', 100, ?, ?)""",
        (db.next_invoice_number(), admin_user["id"], prescription_number),
    )
    db.execute(
        """INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate,
                                    discount_pct, tax_amount, total)
           VALUES (?, ?, ?, ?, 20, 5, 0, 5, 100)""",
        (sale_id, medicine_id, batch_id, qty),
    )
    db.adjust_batch_stock(batch_id, -qty, "SALE", reference_id=sale_id, user_id=admin_user["id"])
    return sale_id


def test_h1_register_entry_is_recorded_correctly(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Alprazolam 0.25mg", schedule_type="Schedule H1", requires_prescription=1)
    bid = make_batch(mid, quantity=50)
    sale_id = _sell_one(db, admin_user, mid, bid, qty=5)

    db.record_h1_dispense(sale_id, mid, 5, "Ravi Kumar", "Dr. S. Menon", "TN-MED-1234", "RX-001", admin_user["id"])

    report = db.h1_register_report("2000-01-01", "2100-01-01")
    assert len(report) == 1
    assert report[0]["patient_name"] == "Ravi Kumar"
    assert report[0]["doctor_registration_no"] == "TN-MED-1234"


def test_narcotics_register_tracks_running_balance(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Morphine 10mg", schedule_type="Schedule X", requires_prescription=1)
    bid = make_batch(mid, quantity=20)
    sale_id = _sell_one(db, admin_user, mid, bid, qty=3)

    db.record_narcotic_dispense(
        sale_id, mid, 3, "Anita Rao", "Aadhaar-xxxx1234", "Dr. S. Menon",
        "TN-MED-1234", "RX-001", admin_user["id"],
    )

    report = db.narcotics_register_report("2000-01-01", "2100-01-01")
    assert len(report) == 1
    assert report[0]["balance_after"] == 17  # 20 - 3


def test_narcotics_register_balance_decreases_across_multiple_sales(db, admin_user, make_medicine, make_batch):
    mid = make_medicine("Morphine 10mg", schedule_type="Schedule X", requires_prescription=1)
    bid = make_batch(mid, quantity=50)

    sale_1 = _sell_one(db, admin_user, mid, bid, qty=10)
    db.record_narcotic_dispense(sale_1, mid, 10, "Patient A", "ID-1111", "Dr. X", "REG-1", "RX-1", admin_user["id"])

    sale_2 = _sell_one(db, admin_user, mid, bid, qty=5)
    db.record_narcotic_dispense(sale_2, mid, 5, "Patient B", "ID-2222", "Dr. X", "REG-1", "RX-2", admin_user["id"])

    report = db.narcotics_register_report("2000-01-01", "2100-01-01")
    balances = sorted(r["balance_after"] for r in report)
    assert balances == [35, 40]  # 50-10=40 first, then 40-5=35

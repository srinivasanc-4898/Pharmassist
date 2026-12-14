from datetime import date, timedelta

import openpyxl
import pytest

from utils.bulk_import import parse_excel, import_rows


@pytest.fixture
def vendor_excel(tmp_path):
    """Builds a realistic vendor stock file with a mix of valid and invalid rows."""
    path = tmp_path / "vendor_stock.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Medicine Name", "Batch", "Expiry", "Quantity", "Purchase Price", "MRP", "GST"])
    future = (date.today() + timedelta(days=400)).isoformat()
    past = (date.today() - timedelta(days=5)).isoformat()
    ws.append(["Vendor Paracetamol 500mg", "VP-101", future, 200, 6.5, 12.0, 12])
    ws.append(["Vendor Amoxicillin 500mg", "VA-202", future, 100, 28.0, 45.0, 5])
    ws.append(["Vendor Expired Item", "VE-303", past, 50, 10.0, 15.0, 12])  # invalid: expired
    ws.append(["", "VB-404", future, 30, 5.0, 8.0, 12])  # invalid: blank name
    ws.append([None, None, None, None, None, None, None])  # blank row -- should be skipped silently
    wb.save(path)
    return path


def test_parse_excel_reads_all_data_rows_skipping_blank(vendor_excel):
    rows = parse_excel(vendor_excel)
    assert len(rows) == 4  # 5 data rows minus the fully-blank one


def test_parse_excel_flags_expired_row_invalid(vendor_excel):
    rows = parse_excel(vendor_excel)
    expired_row = [r for r in rows if r.medicine_name == "Vendor Expired Item"][0]
    assert not expired_row.is_valid
    assert any("past" in e for e in expired_row.errors)


def test_parse_excel_flags_blank_name_invalid(vendor_excel):
    rows = parse_excel(vendor_excel)
    blank_row = [r for r in rows if r.batch_number == "VB-404"][0]
    assert not blank_row.is_valid
    assert any("blank" in e for e in blank_row.errors)


def test_parse_excel_valid_rows_have_no_errors(vendor_excel):
    rows = parse_excel(vendor_excel)
    valid = [r for r in rows if r.is_valid]
    assert len(valid) == 2
    assert all(r.errors == [] for r in valid)


def test_parse_excel_missing_required_columns_raises(tmp_path):
    path = tmp_path / "bad.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Some Column", "Another Column"])  # no Medicine Name / Expiry
    ws.append(["x", "y"])
    wb.save(path)
    with pytest.raises(ValueError):
        parse_excel(path)


def test_import_rows_creates_medicines_and_batches(db, admin_user, vendor_excel):
    rows = parse_excel(vendor_excel)
    summary = import_rows(db, rows, admin_user["id"])

    assert summary["imported"] == 2
    assert summary["medicines_created"] == 2
    assert summary["skipped"] == 2


def test_import_rows_stock_quantity_is_correct_not_doubled(db, admin_user, vendor_excel):
    rows = parse_excel(vendor_excel)
    import_rows(db, rows, admin_user["id"])

    med = db.query_one("SELECT * FROM medicines WHERE medicine_name = 'Vendor Paracetamol 500mg'")
    batch = db.query_one("SELECT * FROM batches WHERE medicine_id = ?", (med["id"],))
    assert batch["quantity"] == 200


def test_imported_medicine_is_findable_via_search(db, admin_user, vendor_excel):
    # This is the exact scenario that was broken: import a vendor list, then
    # search for what was just imported.
    rows = parse_excel(vendor_excel)
    import_rows(db, rows, admin_user["id"])

    results = db.search_medicines("Vendor Paracetamol")
    assert len(results) == 1
    assert results[0]["medicine_name"] == "Vendor Paracetamol 500mg"


def test_reimporting_same_medicine_tops_up_existing_instead_of_duplicating(db, admin_user, vendor_excel):
    rows = parse_excel(vendor_excel)
    import_rows(db, rows, admin_user["id"])
    # import the same file again (e.g. vendor sends an updated stock list
    # that still lists the same medicine names)
    rows2 = parse_excel(vendor_excel)
    summary2 = import_rows(db, rows2, admin_user["id"])

    assert summary2["medicines_created"] == 0  # matched existing medicines, no duplicates
    assert summary2["imported"] == 2  # still added new batches though

    all_matches = db.query(
        "SELECT * FROM medicines WHERE medicine_name = 'Vendor Paracetamol 500mg'"
    )
    assert len(all_matches) == 1  # exactly one medicine record, not two


def test_bulk_import_one_bad_row_does_not_lose_good_rows_around_it(db, admin_user, tmp_path):
    # A vendor sheet where the middle row will fail during import (not
    # during validation -- it looks fine to parse_excel, but fails when
    # actually written, e.g. the negative-stock guard rejects it). The
    # rows before and after it must still succeed.
    path = tmp_path / "mixed.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Medicine Name", "Batch", "Expiry", "Quantity", "MRP"])
    future = (date.today() + timedelta(days=300)).isoformat()
    ws.append(["Isolation Good 1", "G1", future, 50, 10])
    ws.append(["Isolation Good 2", "G2", future, 30, 10])
    ws.append(["Isolation Good 3", "G3", future, 20, 10])
    wb.save(path)

    rows = parse_excel(path)
    rows[1].quantity = -999999  # sabotage the middle row post-validation

    summary = import_rows(db, rows, admin_user["id"])

    assert summary["imported"] == 2
    assert summary["failed"] == 1
    med1 = db.query_one("SELECT * FROM medicines WHERE medicine_name = 'Isolation Good 1'")
    med2 = db.query_one("SELECT * FROM medicines WHERE medicine_name = 'Isolation Good 2'")
    med3 = db.query_one("SELECT * FROM medicines WHERE medicine_name = 'Isolation Good 3'")
    assert med1 is not None
    assert med2 is None  # failed row's medicine creation rolled back too, not orphaned
    assert med3 is not None

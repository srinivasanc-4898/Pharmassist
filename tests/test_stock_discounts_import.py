"""2.1.1: Schedule / Manufacturer / discount columns in the Excel import,
the template, and discounts at Stock Entry."""
from datetime import date, timedelta

import openpyxl
import pytest

from utils.bulk_import import import_rows, normalize_schedule, parse_excel, write_template, TEMPLATE_COLUMNS

FUTURE = (date.today() + timedelta(days=500)).isoformat()


def _sheet(tmp_path, header, *rows):
    path = tmp_path / "stock.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(list(r))
    wb.save(path)
    return path


@pytest.mark.parametrize("raw,expected", [
    (None, "OTC"), ("", "OTC"), ("otc", "OTC"), ("H", "Schedule H"), ("Sch H1", "Schedule H1"),
    ("schedule-x", "Schedule X"), ("Schedule G", "Schedule G"), ("H2", None), ("prescription", None),
])
def test_normalize_schedule(raw, expected):
    assert normalize_schedule(raw) == expected


def test_import_reads_schedule_manufacturer_and_discounts(db, admin_user, tmp_path):
    path = _sheet(tmp_path,
                  ["Medicine Name", "Schedule", "Manufacturer Name", "Batch", "Expiry", "Qty", "Purchase Price",
                   "Purchase Discount %", "MRP", "Discount %"],
                  ["Azithral 500", "H", "Alembic", "AZ1", FUTURE, 20, 100, 10, 150, "5%"],
                  ["Alprax 0.25", "Sch H1", "Torrent", "AL1", FUTURE, 10, 20, None, 30, 0.08],
                  ["Bad Sched", "Q", "X Co", "B1", FUTURE, 5, 1, None, 2, None],
                  ["Bad Disc", "OTC", "Y Co", "B2", FUTURE, 5, 1, 120, 2, None])
    rows = parse_excel(path)
    assert [r.is_valid for r in rows] == [True, True, False, False]
    assert "Schedule 'Q'" in rows[2].errors[0] and "Purchase Discount %" in rows[3].errors[0]
    assert rows[1].discount_pct == pytest.approx(8)            # 0.08 from a %-formatted cell
    s = import_rows(db, rows, admin_user["id"])
    assert s["imported"] == 2 and s["skipped"] == 2
    az = db.find_medicine_by_name("Azithral 500")
    assert az["schedule_type"] == "Schedule H" and az["requires_prescription"] == 1 and az["discount_allowed"] == 5
    b = db.query_one("SELECT * FROM batches WHERE batch_number = 'AZ1'")
    assert b["manufacturer"] == "Alembic" and b["purchase_price"] == 90 and b["trade_discount"] == 10
    assert db.find_medicine_by_name("Alprax 0.25")["schedule_type"] == "Schedule H1"


def test_reimport_tops_up_batch_and_updates_schedule_and_discount(db, admin_user, tmp_path):
    header = ["Medicine Name", "Schedule", "Batch", "Expiry", "Quantity", "MRP", "Discount %"]
    import_rows(db, parse_excel(_sheet(tmp_path, header, ["Dolo 650", "", "D1", FUTURE, 10, 30, None])),
                admin_user["id"])
    import_rows(db, parse_excel(_sheet(tmp_path, header, ["dolo 650", "H", "D1", FUTURE, 5, 30, 7])),
                admin_user["id"])
    assert db.query_one("SELECT COUNT(*) AS n FROM medicines")["n"] == 1
    b = db.query("SELECT * FROM batches")
    assert len(b) == 1 and b[0]["quantity"] == 15                # topped up, not duplicated
    m = db.find_medicine_by_name("Dolo 650")
    assert m["schedule_type"] == "Schedule H" and m["discount_allowed"] == 7


def test_blank_schedule_column_does_not_overwrite_existing(db, admin_user, tmp_path):
    db.add_stock_entry(medicine_name="Zolfresh", schedule_type="Schedule H1", quantity=1, expiry_date=FUTURE,
                       mrp=10, batch_number="Z0")
    import_rows(db, parse_excel(_sheet(tmp_path, ["Medicine Name", "Schedule", "Batch", "Expiry", "Quantity", "MRP"],
                                       ["Zolfresh", None, "Z1", FUTURE, 3, 10])), admin_user["id"])
    assert db.find_medicine_by_name("Zolfresh")["schedule_type"] == "Schedule H1"


def test_rows_without_mrp_or_quantity_are_flagged(tmp_path):
    rows = parse_excel(_sheet(tmp_path, ["Medicine Name", "Expiry", "Quantity", "MRP"],
                              ["A", FUTURE, 0, 10], ["B", FUTURE, 5, None]))
    assert "Quantity must be at least 1" in rows[0].errors and "MRP is missing" in rows[1].errors


def test_template_round_trips_through_the_importer(db, admin_user, tmp_path):
    path = write_template(tmp_path / "template.xlsx")
    wb = openpyxl.load_workbook(path)
    assert [c.value for c in wb["Stock"][1]] == [h for h, *_ in TEMPLATE_COLUMNS]
    assert "How to fill" in wb.sheetnames
    rows = parse_excel(path)                                   # the example row imports as-is
    assert len(rows) == 1 and rows[0].is_valid, rows[0].errors
    assert rows[0].schedule_type == "OTC" and rows[0].manufacturer == "Micro Labs"
    assert import_rows(db, rows, admin_user["id"])["imported"] == 1


def test_stock_entry_discounts(db):
    r = db.add_stock_entry(medicine_name="Pan 40", quantity=10, expiry_date=FUTURE, mrp=100, purchase_price=60,
                           trade_discount_pct=10, discount_pct=12.5, batch_number="P1")
    assert db.get_medicine(r["medicine_id"])["discount_allowed"] == 12.5
    assert db.query_one("SELECT purchase_price FROM batches")["purchase_price"] == 54
    db.add_stock_entry(medicine_id=r["medicine_id"], medicine_name="Pan 40", quantity=5, expiry_date=FUTURE,
                       mrp=100, batch_number="P2")                       # no discount given: unchanged
    assert db.get_medicine(r["medicine_id"])["discount_allowed"] == 12.5
    for bad in ({"discount_pct": 101}, {"trade_discount_pct": 100}, {"discount_pct": "abc"}):
        with pytest.raises(ValueError):
            db.add_stock_entry(medicine_name="Pan 40", quantity=1, expiry_date=FUTURE, mrp=100,
                               batch_number="P9", **bad)

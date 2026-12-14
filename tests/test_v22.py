"""2.2: profit, purchase orders, second backup copy, damaged-database check,
MRP-change alert, fast customer list."""
import importlib
import sys
from datetime import date, datetime, timedelta

import pytest

FUTURE = (date.today() + timedelta(days=400)).isoformat()
TODAY = date.today().isoformat()


def _stock(db, name, cost, mrp, qty=50, batch="B1", gst=12, trade=0):
    r = db.add_stock_entry(medicine_name=name, quantity=qty, expiry_date=FUTURE, mrp=mrp, purchase_price=cost,
                           trade_discount_pct=trade, gst_rate=gst, batch_number=batch)
    b = db.query_one("SELECT * FROM batches WHERE id = ?", (r["batch_id"],))
    return {"medicine_id": r["medicine_id"], "batch_id": b["id"], "rate": mrp, "gst_rate": gst,
            "medicine_name": name, "batch_number": batch, "schedule_type": "OTC"}


def test_profit_uses_net_cost_and_subtracts_returns(db, admin_user):
    db.update_settings(round_off=0)
    a = _stock(db, "Alpha", cost=50, mrp=100, gst=0, trade=10)      # net cost 45
    sid = db.create_sale([dict(a, qty=4)], user_id=admin_user["id"])
    rows = db.profit_report(TODAY, TODAY)
    assert rows[0]["sales"] == 400 and rows[0]["cost"] == 180 and rows[0]["profit"] == 220
    assert rows[0]["margin_pct"] == 55.0
    si = db.query_one("SELECT * FROM sale_items WHERE sale_id = ?", (sid,))
    db.create_return(sid, "Other", "Cash", [{"sale_item_id": si["id"], "batch_id": si["batch_id"], "quantity": 1,
                                             "rate": 100, "gst_rate": 0, "tax_amount": 0, "total": 100,
                                             "restocked": True}], admin_user["id"])
    r = db.profit_report(TODAY, TODAY)[0]
    assert r["sales"] == 300 and r["cost"] == 135 and r["profit"] == 165


def test_stock_without_cost_is_not_counted_as_profit(db, admin_user):
    db.update_settings(round_off=0)
    a = _stock(db, "Costed", cost=60, mrp=100, gst=0)
    b = _stock(db, "NoCost", cost=0, mrp=100, gst=0)
    db.create_sale([dict(a, qty=1), dict(b, qty=1)], user_id=admin_user["id"])
    r = db.profit_report(TODAY, TODAY)[0]
    assert r["sales"] == 200 and r["no_cost_sales"] == 100 and r["profit"] == 40 and r["margin_pct"] == 40.0
    by_med = {m["medicine_name"]: m for m in db.profit_by_medicine(TODAY, TODAY)}
    assert by_med["NoCost"]["profit"] is None and by_med["Costed"]["profit"] == 40


def test_purchase_orders_grouped_by_last_supplier(db):
    s1 = db.save_supplier("Balaji Pharma", phone="9876500001")
    s2 = db.save_supplier("Sri Ram Agencies")
    for sup, name in ((s1, "Dolo 650"), (s2, "Pan 40")):
        db.record_purchase_invoice(supplier_id=sup, invoice_number=f"I-{name}", invoice_date=TODAY,
                                   lines=[dict(medicine_name=name, batch_number="X", expiry_date=FUTURE, quantity=1,
                                               purchase_price=5, mrp=10, gst_rate=12)])
    db.execute("UPDATE medicines SET minimum_stock = 20")
    groups = db.purchase_order_lines()
    assert set(groups) == {"Balaji Pharma", "Sri Ram Agencies"}
    assert groups["Balaji Pharma"]["supplier"]["phone"] == "9876500001"
    assert groups["Balaji Pharma"]["lines"][0]["medicine_name"] == "Dolo 650"
    text = db.purchase_order_text("Balaji Pharma", groups["Balaji Pharma"]["lines"])
    assert "Purchase order from" in text and "1. Dolo 650" in text


def test_last_mrp(db):
    _stock(db, "Shelcal", cost=50, mrp=100, batch="S1")
    m = db.find_medicine_by_name("Shelcal")
    db.add_stock_entry(medicine_id=m["id"], medicine_name="Shelcal", quantity=1, expiry_date=FUTURE, mrp=110,
                       batch_number="S2")
    assert db.last_mrp(m["id"])["mrp"] == 110


def test_mrp_change_flagged_in_import_preview(db, tmp_path):
    import openpyxl
    from utils.bulk_import import mrp_changes, parse_excel
    _stock(db, "Shelcal", cost=50, mrp=100)
    p = tmp_path / "s.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["Medicine Name", "Batch", "Expiry", "Quantity", "MRP"])
    wb.active.append(["Shelcal", "S9", FUTURE, 5, 112])
    wb.active.append(["New One", "N1", FUTURE, 5, 10])
    wb.save(p)
    rows = parse_excel(p)
    assert mrp_changes(db, rows) == {2: (100, 112)}


def test_customer_list_matches_balances(db, admin_user):
    a = _stock(db, "Alpha", cost=50, mrp=100, gst=0)
    db.update_settings(round_off=0)
    for name, mob in (("Ravi", "9000000001"), ("Asha", "9000000002")):
        db.create_sale([dict(a, qty=1)], user_id=admin_user["id"], customer_name=name, customer_mobile=mob,
                       payment_method="Credit")
    rid = db.find_or_create_customer("Ravi", "9000000001")
    db.receive_customer_payment(rid, 30, "Cash", user_id=admin_user["id"])
    rows = {r["name"]: r for r in db.customer_list("")}
    assert rows["Ravi"]["outstanding"] == db.customer_balance(rid) == 70
    assert rows["Asha"]["bills"] == 1 and rows["Asha"]["spent"] == 100
    assert [r["name"] for r in db.customer_list("asha")] == ["Asha"]


def test_integrity_ok_on_healthy_db(db):
    assert db.integrity_ok() == (True, "ok")


def test_auto_lock_setting_defaults_to_15_minutes(db):
    assert db.get_settings()["auto_lock_minutes"] == 15
    db.update_settings(auto_lock_minutes=0)
    assert db.get_settings()["auto_lock_minutes"] == 0


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setenv("PHARMASSIST_DATA_DIR", str(tmp_path / "data"))
    for mod in ("utils.backup", "db"):
        sys.modules.pop(mod, None)
    db_mod = importlib.import_module("db")
    bk = importlib.import_module("utils.backup")
    d = db_mod.Database()
    yield db_mod, bk, d
    db_mod.Database._instance = None
    try:
        d.close()
    except Exception:
        pass
    for mod in ("utils.backup", "db"):
        sys.modules.pop(mod, None)


def test_mirror_backup_one_file_per_weekday(live, tmp_path):
    _, bk, d = live
    assert bk.mirror_backup(d) is None                              # off by default
    folder = tmp_path / "usb"
    with pytest.raises(ValueError, match="doesn't exist"):
        bk.set_mirror_dir(d, folder)
    folder.mkdir()
    bk.set_mirror_dir(d, folder)
    mon = datetime(2026, 12, 14, 10, 0)
    bk.mirror_backup(d, when=mon)
    bk.mirror_backup(d, when=mon + timedelta(days=1))
    bk.mirror_backup(d, when=mon + timedelta(days=7))               # next Monday overwrites
    assert sorted(p.name for p in folder.iterdir()) == ["PharmAssist-auto-Mon.pab", "PharmAssist-auto-Tue.pab"]
    bk.inspect_backup(folder / "PharmAssist-auto-Mon.pab")          # a real, restorable backup
    f, ok_at, err = bk.mirror_status(d)
    assert f == folder and ok_at and err == ""


def test_mirror_failure_is_recorded(live, tmp_path):
    _, bk, d = live
    folder = tmp_path / "usb"
    folder.mkdir()
    bk.set_mirror_dir(d, folder)
    folder.rmdir()                                                  # USB drive unplugged
    with pytest.raises(OSError):
        bk.mirror_backup(d)
    assert "isn't available" in bk.mirror_status(d)[2]

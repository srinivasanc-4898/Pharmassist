"""2.1 checkout path (db.create_sale) and accountant outputs."""
from datetime import date, timedelta

import pytest

FUTURE = (date.today() + timedelta(days=400)).isoformat()
TODAY = date.today().isoformat()


@pytest.fixture
def stock(db):
    r = db.add_stock_entry(medicine_name="Dolo 650", quantity=100, expiry_date=FUTURE, mrp=33.70, batch_number="D1",
                           gst_rate=12, hsn_code="3004")
    b = db.query_one("SELECT * FROM batches WHERE medicine_id = ?", (r["medicine_id"],))
    return {"medicine_id": r["medicine_id"], "batch_id": b["id"], "rate": b["mrp"], "gst_rate": 12,
            "medicine_name": "Dolo 650", "batch_number": "D1", "schedule_type": "OTC"}


def line(stock, qty=1, disc=0):
    return dict(stock, qty=qty, discount_pct=disc)


def test_sale_rounds_off_and_stores_it(db, admin_user, stock):
    sid = db.create_sale([line(stock, 3)], user_id=admin_user["id"])
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid,))
    assert s["grand_total"] == round(s["grand_total"]) and abs(s["round_off"]) < 0.5
    assert s["amount_paid"] == s["grand_total"] and s["payment_status"] == "Paid"
    assert db.query_one("SELECT quantity FROM batches")["quantity"] == 97


def test_round_off_can_be_turned_off(db, admin_user, stock):
    db.update_settings(round_off=0)
    sid = db.create_sale([line(stock, 3)], user_id=admin_user["id"])
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid,))
    assert s["round_off"] == 0 and s["grand_total"] == db.bill_totals([line(stock, 3)])["exact_total"]
    assert s["grand_total"] != round(s["grand_total"])


def test_cashier_discount_cap(db, admin_user, stock):
    db.update_settings(cashier_max_discount=10)
    with pytest.raises(ValueError, match="limit is 10%"):
        db.create_sale([line(stock, 1, disc=15)], user_id=admin_user["id"], role="cashier")
    assert db.query_one("SELECT COUNT(*) AS n FROM sales")["n"] == 0
    db.create_sale([line(stock, 1, disc=15)], user_id=admin_user["id"], role="admin")   # admin not capped
    db.create_sale([line(stock, 1, disc=10)], user_id=admin_user["id"], role="cashier")


def test_credit_needs_name_and_respects_limit(db, admin_user, stock):
    with pytest.raises(ValueError, match="customer's name"):
        db.create_sale([line(stock, 3)], user_id=admin_user["id"], payment_method="Credit")
    bill = db.bill_totals([line(stock, 3)])["grand_total"]          # 113
    cid = db.save_customer("Ravi", "9000000001", credit_limit=150)
    db.create_sale([line(stock, 3)], user_id=admin_user["id"], customer_name="Ravi", customer_mobile="9000000001",
                   payment_method="Credit")
    with pytest.raises(ValueError, match="credit limit"):
        db.create_sale([line(stock, 3)], user_id=admin_user["id"], customer_name="Ravi",
                       customer_mobile="9000000001", payment_method="Credit")
    db.create_sale([line(stock, 3)], user_id=admin_user["id"], customer_name="Ravi", customer_mobile="9000000001",
                   payment_method="Credit", amount_received=80)                               # 33 more: within room
    assert db.customer_balance(cid) == pytest.approx(bill + bill - 80)


def test_partial_cash_payment_goes_on_credit(db, admin_user, stock):
    sid = db.create_sale([line(stock, 3)], user_id=admin_user["id"], customer_name="Asha", amount_received=50)
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid,))
    assert s["payment_status"] == "Partial" and s["amount_paid"] == 50


def test_change_is_not_revenue(db, admin_user, stock):
    sid = db.create_sale([line(stock, 3)], user_id=admin_user["id"], amount_received=500)
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid,))
    assert s["amount_paid"] == s["grand_total"]


def test_loyalty_earn_and_redeem(db, admin_user, stock):
    db.update_settings(loyalty_enabled=1, loyalty_rupees_per_point=10, loyalty_point_value=1, loyalty_min_redeem=5)
    b3 = db.bill_totals([line(stock, 3)])["grand_total"]           # 113
    b1 = db.bill_totals([line(stock, 1)])["grand_total"]           # 38
    sid = db.create_sale([line(stock, 3)], user_id=admin_user["id"], customer_name="Ravi", customer_mobile="9")
    cid = db.query_one("SELECT customer_id FROM sales WHERE id = ?", (sid,))["customer_id"]
    assert db.points_balance(cid) == int(b3 // 10)
    with pytest.raises(ValueError, match="At least 5"):
        db.create_sale([line(stock, 1)], user_id=admin_user["id"], customer_mobile="9", customer_name="Ravi",
                       points_to_redeem=3)
    sid2 = db.create_sale([line(stock, 1)], user_id=admin_user["id"], customer_mobile="9", customer_name="Ravi",
                          points_to_redeem=10)
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid2,))
    assert s["points_value"] == 10 and s["amount_paid"] == s["grand_total"] - 10 and s["payment_status"] == "Paid"
    assert db.points_balance(cid) == int(b3 // 10) - 10 + int((b1 - 10) // 10)
    assert db.day_summary(TODAY)["expected_cash"] == pytest.approx(b3 + b1 - 10)


def test_prescription_and_register_rules(db, admin_user, stock):
    db.execute("UPDATE medicines SET schedule_type = 'Schedule H1'")
    h1 = dict(stock, schedule_type="Schedule H1")
    with pytest.raises(ValueError, match="prescription number"):
        db.create_sale([line(h1)], user_id=admin_user["id"])
    with pytest.raises(ValueError, match="register details"):
        db.create_sale([line(h1)], user_id=admin_user["id"], prescription_number="RX1")
    db.create_sale([line(h1)], user_id=admin_user["id"], prescription_number="RX1", doctor_name="Dr. Rao",
                   register_details={"patient_name": "P", "doctor_name": "Dr. Rao", "doctor_registration_no": "TN123"})
    assert db.query_one("SELECT COUNT(*) AS n FROM schedule_h1_register")["n"] == 1
    assert db.find_doctor("dr. rao")["registration_no"] == "TN123"      # remembered for next time
    assert db.query_one("SELECT doctor_id FROM sales")["doctor_id"] == db.find_doctor("Dr. Rao")["id"]


def test_expired_or_recalled_refused(db, admin_user, stock):
    db.execute("UPDATE batches SET recalled = 1")
    with pytest.raises(ValueError, match="recalled"):
        db.create_sale([line(stock)], user_id=admin_user["id"])


def test_rx_photo_saved_with_sale(db, admin_user, stock):
    sid = db.create_sale([line(stock)], user_id=admin_user["id"], rx_images=[b"\xff\xd8jpegdata"])
    assert len(db.rx_images(sale_id=sid)) == 1


def test_hsn_report_subtracts_returns(db, admin_user, stock):
    sid = db.create_sale([line(stock, 10)], user_id=admin_user["id"])
    si = db.query_one("SELECT * FROM sale_items WHERE sale_id = ?", (sid,))
    per = si["total"] / 10
    db.create_return(sid, "Other", "Cash", [{"sale_item_id": si["id"], "batch_id": si["batch_id"], "quantity": 4,
                                             "rate": si["rate"], "gst_rate": 12, "tax_amount": round(si["tax_amount"] * .4, 2),
                                             "total": round(per * 4, 2), "restocked": True}], admin_user["id"])
    rows = db.gst_by_hsn(TODAY, TODAY)
    assert len(rows) == 1 and rows[0]["hsn"] == "3004" and rows[0]["qty"] == 6
    assert rows[0]["total"] == pytest.approx(si["total"] - round(per * 4, 2), abs=0.01)


def test_accountant_workbook(db, admin_user, stock, tmp_path):
    from openpyxl import load_workbook
    from utils.accountant_export import export_accountant_workbook
    db.save_customer("Clinic Pvt Ltd", "9111111111", gst_number="33ABCDE1234F1Z5")
    db.create_sale([line(stock, 2)], user_id=admin_user["id"], customer_name="Clinic Pvt Ltd",
                   customer_mobile="9111111111")
    db.create_sale([line(stock, 1)], user_id=admin_user["id"])
    path = export_accountant_workbook(db, TODAY, TODAY, tmp_path / "gst.xlsx")
    wb = load_workbook(path)
    assert wb.sheetnames == ["Summary", "Sales register", "Sales items", "Credit notes", "Purchases", "B2B", "B2CS",
                             "HSN", "Documents"]
    assert wb["B2B"].max_row == 2 and wb["B2B"]["A2"].value == "33ABCDE1234F1Z5"
    assert wb["B2CS"].max_row == 2 and wb["Sales register"].max_row == 3
    assert wb["Documents"]["D2"].value == 2


def test_invoice_pdf_with_upi_qr_and_reprint(db, admin_user, stock, tmp_path):
    db.update_settings(upi_id="shop@okbank", pharmacy_name="Test & Sons <Pharma>")
    sid = db.create_sale([line(stock, 2)], user_id=admin_user["id"], customer_name="Asha", amount_received=20)
    from utils.invoice_pdf import upi_uri
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid,))
    uri = upi_uri(db.get_settings(), s, s["grand_total"] - 20)
    assert uri.startswith("upi://pay?pa=shop%40okbank") and "am=" in uri
    from ui.bill_tools import export_invoice                     # no Qt widgets needed for the PDF part
    for mode in ("A4", "THERMAL"):
        db.update_settings(printer_mode=mode)
        path, err = export_invoice(db, sid, tmp_path)
        assert err is None and path.read_bytes()[:4] == b"%PDF"


def test_i18n_falls_back_to_english():
    from utils import i18n
    i18n.set_language("ta")
    assert i18n.tr("Billing") != "Billing" and i18n.tr("Some untranslated text") == "Some untranslated text"
    i18n.set_language("xx")
    assert i18n.tr("Billing") == "Billing"


def test_return_on_rounded_bill_refunds_share_of_round_off(db, admin_user, stock):
    sid = db.create_sale([line(stock, 2)], user_id=admin_user["id"])
    s = db.query_one("SELECT * FROM sales WHERE id = ?", (sid,))
    si = db.query_one("SELECT * FROM sale_items WHERE sale_id = ?", (sid,))
    assert s["round_off"] != 0
    half = round(si["total"] / 2, 2)
    first = db.refund_for(sid, half)
    assert first == round(half * s["grand_total"] / si["total"], 2)
    db.create_return(sid, "Other", "Cash", [{"sale_item_id": si["id"], "batch_id": si["batch_id"], "quantity": 1,
                                             "rate": si["rate"], "gst_rate": 12, "tax_amount": 0, "total": half,
                                             "restocked": True}], admin_user["id"])
    db.create_return(sid, "Other", "Cash", [{"sale_item_id": si["id"], "batch_id": si["batch_id"], "quantity": 1,
                                             "rate": si["rate"], "gst_rate": 12, "tax_amount": 0, "total": half,
                                             "restocked": True}], admin_user["id"])
    total_refunded = db.query_one("SELECT SUM(refund_amount) AS t FROM returns")["t"]
    assert total_refunded == pytest.approx(s["grand_total"])          # never more than was charged

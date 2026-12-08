import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.gst_engine import LineItemCalc, summarize_invoice, hsn_wise_summary


def test_line_item_basic_calc():
    li = LineItemCalc(quantity=10, rate=12.0, gst_rate=12.0, discount_pct=0)
    assert li.gross == 120.0
    assert li.discount_amount == 0.0
    assert li.taxable_value == 120.0
    assert li.tax_amount == 14.4
    assert li.cgst == 7.2
    assert li.sgst == 7.2
    assert li.total == 134.4


def test_line_item_with_discount():
    li = LineItemCalc(quantity=10, rate=100.0, gst_rate=5.0, discount_pct=10)
    assert li.gross == 1000.0
    assert li.discount_amount == 100.0
    assert li.taxable_value == 900.0
    assert li.tax_amount == 45.0
    assert li.total == 945.0


def test_line_item_gst_inclusive_pricing():
    # rate 112 already includes 12% GST -> taxable value should back out to 100
    li = LineItemCalc(quantity=1, rate=112.0, gst_rate=12.0, price_is_gst_inclusive=True)
    assert li.taxable_value == 100.0
    assert li.tax_amount == 12.0
    assert li.total == 112.0


def test_line_item_zero_quantity():
    li = LineItemCalc(quantity=0, rate=50.0, gst_rate=12.0)
    assert li.gross == 0.0
    assert li.total == 0.0


def test_summarize_invoice_multiple_lines():
    lines = [
        LineItemCalc(quantity=10, rate=12.0, gst_rate=12.0),
        LineItemCalc(quantity=5, rate=20.0, gst_rate=5.0),
    ]
    totals = summarize_invoice(lines)
    # line 1: taxable 120, tax 14.4 | line 2: taxable 100, tax 5.0
    assert totals["subtotal"] == 220.0
    assert totals["cgst_total"] == round((14.4 + 5.0) / 2, 2)
    assert totals["sgst_total"] == round((14.4 + 5.0) / 2, 2)
    assert totals["grand_total"] == round(220.0 + 14.4 + 5.0, 2)


def test_summarize_invoice_empty_cart():
    totals = summarize_invoice([])
    assert totals["subtotal"] == 0.0
    assert totals["grand_total"] == 0.0


def test_hsn_wise_summary_groups_correctly():
    lines = [
        ("30049099", LineItemCalc(quantity=10, rate=12.0, gst_rate=12.0)),
        ("30049099", LineItemCalc(quantity=5, rate=8.0, gst_rate=12.0)),
        ("30041000", LineItemCalc(quantity=2, rate=50.0, gst_rate=5.0)),
    ]
    summary = hsn_wise_summary(lines)
    assert set(summary.keys()) == {"30049099", "30041000"}
    # first HSN group combines both paracetamol-like lines
    assert summary["30049099"]["taxable_value"] == 120.0 + 40.0
    assert summary["30041000"]["taxable_value"] == 100.0

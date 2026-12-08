"""
gst_engine.py - GST calculation helpers used by billing and reports.

Supports both GST-inclusive and GST-exclusive pricing, and always
splits tax evenly into CGST + SGST (intra-state assumption, which is
the common case for a single retail pharmacy). See README for how to
extend this to IGST for inter-state billing.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP


def money(value) -> float:
    """Rounds to paise using half-up rounding (the convention on Indian tax
    invoices). Python's built-in round() works on binary floats, so values
    like 2.675 can round DOWN unexpectedly -- going through Decimal(str(x))
    avoids that."""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@dataclass
class LineItemCalc:
    quantity: int
    rate: float          # selling price per unit, as entered
    gst_rate: float       # e.g. 12.0 for 12%
    discount_pct: float = 0.0
    price_is_gst_inclusive: bool = False

    @property
    def gross(self) -> float:
        return money(self.quantity * self.rate)

    @property
    def discount_amount(self) -> float:
        return money(self.gross * (self.discount_pct / 100.0))

    @property
    def taxable_value(self) -> float:
        """Value before GST, after discount."""
        after_discount = self.gross - self.discount_amount
        if self.price_is_gst_inclusive:
            return money(after_discount / (1 + self.gst_rate / 100.0))
        return money(after_discount)

    @property
    def tax_amount(self) -> float:
        return money(self.taxable_value * (self.gst_rate / 100.0))

    # CGST + SGST must always add back up to exactly tax_amount. Rounding
    # each half independently (the previous approach) made odd-paise tax
    # amounts come out one paisa high -- e.g. 0.01 tax -> 0.01 CGST + 0.01
    # SGST -- so line totals and the invoice grand total disagreed. CGST
    # takes the rounded half; SGST takes whatever remains.
    @property
    def cgst(self) -> float:
        return money(self.tax_amount / 2)

    @property
    def sgst(self) -> float:
        return money(self.tax_amount - self.cgst)

    @property
    def total(self) -> float:
        return money(self.taxable_value + self.tax_amount)


def summarize_invoice(line_items):
    """line_items: list of LineItemCalc -> dict of invoice totals."""
    subtotal = money(sum(li.taxable_value for li in line_items))
    discount_total = money(sum(li.discount_amount for li in line_items))
    cgst_total = money(sum(li.cgst for li in line_items))
    sgst_total = money(sum(li.sgst for li in line_items))
    grand_total = money(subtotal + cgst_total + sgst_total)
    return {
        "subtotal": subtotal,
        "discount_total": discount_total,
        "cgst_total": cgst_total,
        "sgst_total": sgst_total,
        "grand_total": grand_total,
    }


def round_bill(total):
    """(rounded_total, round_off) -- bill total rounded to the nearest rupee,
    half up, as Indian retail bills normally are (337.50 -> 338, 337.12 -> 337)."""
    total = money(total)
    rounded = float(Decimal(str(total)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return rounded, money(rounded - total)


def split_tax(tax_amount):
    """(cgst, sgst) for an aggregate tax figure, e.g. a report row --
    same split rule as LineItemCalc so reports reconcile with invoices."""
    tax_amount = money(tax_amount or 0)
    cgst = money(tax_amount / 2)
    return cgst, money(tax_amount - cgst)


def hsn_wise_summary(line_items_with_hsn):
    """line_items_with_hsn: list of (hsn_code, LineItemCalc) -> dict keyed by HSN."""
    summary = {}
    for hsn, li in line_items_with_hsn:
        s = summary.setdefault(hsn, {
            "taxable_value": 0.0, "cgst": 0.0, "sgst": 0.0, "total": 0.0
        })
        s["taxable_value"] += li.taxable_value
        s["cgst"] += li.cgst
        s["sgst"] += li.sgst
        s["total"] += li.total
    for hsn in summary:
        for k in summary[hsn]:
            summary[hsn][k] = money(summary[hsn][k])
    return summary

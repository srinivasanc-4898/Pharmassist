"""
invoice_pdf.py - Renders GST invoices to PDF using ReportLab.

Two entry points:
    generate_a4_invoice(sale, items, settings, out_path, customer=None)
    generate_thermal_receipt(sale, items, settings, out_path, customer=None)  # 80mm roll

`sale` is a sqlite3.Row (or dict) from the `sales` table.
`items` is a list of dicts: {medicine_name, hsn_code, quantity, rate, gst_rate,
    tax_amount, total, [batch_number], [expiry_date]}
`settings` is a sqlite3.Row (or dict) from the `settings` table.
`customer` is an optional dict {name, mobile}.

If the pharmacy has a UPI ID in Settings, a UPI payment QR for the amount due
is printed (scan with any UPI app). Nothing is printed otherwise.
"""
from urllib.parse import quote
from xml.sax.saxutils import escape

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

BRAND = colors.HexColor("#0F766E")


def _g(row, key, default=None):
    try:
        v = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if v is None else v


def _styles():
    ss = getSampleStyleSheet()
    ss.add(ParagraphStyle(name="Center", parent=ss["Normal"], alignment=1))
    ss.add(ParagraphStyle(name="Small", parent=ss["Normal"], fontSize=7.5, leading=9))
    ss.add(ParagraphStyle(name="SmallCenter", parent=ss["Small"], alignment=1))
    ss.add(ParagraphStyle(name="Cell", parent=ss["Normal"], fontSize=8, leading=9.5))
    return ss


def amount_due(sale):
    return round(float(_g(sale, "grand_total", 0)) - float(_g(sale, "amount_paid", 0))
                 - float(_g(sale, "points_value", 0)), 2)


def upi_uri(settings, sale, amount=None):
    """upi://pay link for the bill, or None if no UPI ID is set."""
    vpa = (_g(settings, "upi_id", "") or "").strip()
    if not vpa or "@" not in vpa:
        return None
    amt = float(_g(sale, "grand_total", 0) if amount is None else amount)
    name = quote((_g(settings, "pharmacy_name", "") or "Pharmacy")[:40])
    return (f"upi://pay?pa={quote(vpa)}&pn={name}&am={amt:.2f}&cu=INR"
            f"&tn={quote('Bill ' + str(_g(sale, 'invoice_number', '')))}")


def _qr(data, size):
    w = QrCodeWidget(data)
    x1, y1, x2, y2 = w.getBounds()
    d = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    d.add(w)
    return d


def _expiry(v):
    v = str(v or "")
    return f"{v[5:7]}/{v[2:4]}" if len(v) >= 7 else (v or "-")


def _totals_rows(sale):
    rows = [["Taxable value", f"{float(_g(sale, 'subtotal', 0)):.2f}"]]
    if float(_g(sale, "discount_total", 0)):
        rows.append(["Discount", f"-{float(_g(sale, 'discount_total', 0)):.2f}"])
    rows += [["CGST", f"{float(_g(sale, 'cgst_total', 0)):.2f}"],
             ["SGST", f"{float(_g(sale, 'sgst_total', 0)):.2f}"]]
    ro = float(_g(sale, "round_off", 0))
    if abs(ro) >= 0.005:
        rows.append(["Round off", f"{ro:+.2f}"])
    rows.append(["Grand total", f"{float(_g(sale, 'grand_total', 0)):.2f}"])
    pv = float(_g(sale, "points_value", 0))
    if pv:
        rows.append([f"Paid with {int(_g(sale, 'points_redeemed', 0))} loyalty points", f"-{pv:.2f}"])
    due = amount_due(sale)
    if due > 0.005:
        rows.append(["Paid", f"{float(_g(sale, 'amount_paid', 0)):.2f}"])
        rows.append(["Balance due", f"{due:.2f}"])
    return rows


def generate_a4_invoice(sale, items, settings, out_path, customer=None):
    doc = SimpleDocTemplate(str(out_path), pagesize=A4, topMargin=14 * mm, bottomMargin=14 * mm,
                            leftMargin=14 * mm, rightMargin=14 * mm,
                            title=f"Invoice {_g(sale, 'invoice_number', '')}")
    ss = _styles()
    story = []
    store = escape(_g(settings, "pharmacy_name", "") or "Pharmacy")
    story.append(Paragraph(f"<font color='#0F766E'><b>{store}</b></font>", ss["Title"]))
    if _g(settings, "address"):
        story.append(Paragraph(escape(settings["address"]), ss["Center"]))
    story.append(Paragraph(escape(f"GSTIN: {_g(settings, 'gst_number') or '-'}  |  Drug licence: "
                                  f"{_g(settings, 'drug_license_number') or '-'}  |  Phone: {_g(settings, 'phone') or '-'}"),
                           ss["Center"]))
    story.append(Spacer(1, 6))
    story.append(Paragraph("<b>TAX INVOICE</b>", ss["Center"]))
    story.append(Spacer(1, 6))

    cust = customer or {}
    left = [f"<b>Invoice:</b> {escape(str(_g(sale, 'invoice_number', '')))}",
            f"<b>Date:</b> {escape(str(_g(sale, 'created_at', ''))[:16])}"]
    right = []
    if cust.get("name"):
        right.append(f"<b>Customer:</b> {escape(cust['name'])}" + (f" ({escape(cust['mobile'])})" if cust.get("mobile") else ""))
    if _g(sale, "doctor_name"):
        right.append(f"<b>Doctor:</b> {escape(sale['doctor_name'])}")
    if _g(sale, "prescription_number"):
        right.append(f"<b>Rx no.:</b> {escape(sale['prescription_number'])}")
    meta = Table([[Paragraph("<br/>".join(left), ss["Cell"]), Paragraph("<br/>".join(right) or "&nbsp;", ss["Cell"])]],
                 colWidths=[90 * mm, 92 * mm])
    meta.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                              ("LINEAFTER", (0, 0), (0, 0), 0.5, colors.grey)]))
    story.append(meta)
    story.append(Spacer(1, 8))

    data = [["#", "Medicine", "HSN", "Batch", "Exp", "Qty", "Rate", "GST%", "Tax", "Amount"]]
    for i, it in enumerate(items, 1):
        data.append([str(i), Paragraph(escape(it["medicine_name"]), ss["Cell"]), it.get("hsn_code") or "-",
                     it.get("batch_number") or "-", _expiry(it.get("expiry_date")), str(it["quantity"]),
                     f"{it['rate']:.2f}", f"{it['gst_rate']:g}", f"{it['tax_amount']:.2f}", f"{it['total']:.2f}"])
    tbl = Table(data, colWidths=[8 * mm, 52 * mm, 16 * mm, 20 * mm, 12 * mm, 11 * mm, 17 * mm, 12 * mm, 15 * mm, 19 * mm],
                repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), BRAND), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (5, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F7F7")]),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 8))

    rows = _totals_rows(sale)
    totals = Table(rows, colWidths=[45 * mm, 25 * mm])
    gi = [r[0] for r in rows].index("Grand total")
    totals.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                                ("FONTNAME", (0, gi), (-1, gi), "Helvetica-Bold"),
                                ("FONTSIZE", (0, gi), (-1, gi), 11),
                                ("LINEABOVE", (0, gi), (-1, gi), 0.8, colors.black)]))
    due = amount_due(sale)
    uri = upi_uri(settings, sale, due) if due > 0.005 else None   # QR only when something is still to pay
    if uri:
        qr_cell = Table([[_qr(uri, 30 * mm)], [Paragraph(f"Scan to pay the balance of Rs {due:,.2f} by UPI<br/>"
                                                          f"{escape(settings['upi_id'])}", ss["SmallCenter"])]],
                        colWidths=[46 * mm])
        qr_cell.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
        bottom = Table([[qr_cell, totals]], colWidths=[112 * mm, 70 * mm])
    else:
        bottom = Table([["", totals]], colWidths=[112 * mm, 70 * mm])
    bottom.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (0, 0), "LEFT")]))
    story.append(bottom)
    story.append(Spacer(1, 12))
    story.append(Paragraph("Please check the medicines and their expiry dates before leaving the counter. "
                           "Medicines once sold are taken back only with the bill and in original condition.",
                           ss["Small"]))
    story.append(Spacer(1, 4))
    story.append(Paragraph("Thank you. Get well soon!", ss["SmallCenter"]))
    doc.build(story)
    return out_path


def generate_thermal_receipt(sale, items, settings, out_path, customer=None):
    """80mm thermal receipt (about 72mm printable)."""
    width = 80 * mm
    height = max(120, 95 + 9 * len(items) + (36 if _g(settings, "upi_id") else 0)) * mm
    doc = SimpleDocTemplate(str(out_path), pagesize=(width, height), topMargin=4 * mm, bottomMargin=4 * mm,
                            leftMargin=3 * mm, rightMargin=3 * mm)
    ss = _styles()
    story = [Paragraph(f"<b>{escape(_g(settings, 'pharmacy_name', '') or 'Pharmacy')}</b>", ss["Center"])]
    if _g(settings, "address"):
        story.append(Paragraph(escape(settings["address"]), ss["SmallCenter"]))
    story.append(Paragraph(escape(f"GSTIN: {_g(settings, 'gst_number') or '-'}  Ph: {_g(settings, 'phone') or '-'}"),
                           ss["SmallCenter"]))
    story.append(Spacer(1, 3))
    story.append(Paragraph(escape(f"Inv: {_g(sale, 'invoice_number', '')}   {str(_g(sale, 'created_at', ''))[:16]}"),
                           ss["Small"]))
    if customer and customer.get("name"):
        story.append(Paragraph(escape(f"Customer: {customer['name']}"), ss["Small"]))
    if _g(sale, "doctor_name"):
        story.append(Paragraph(escape(f"Dr: {sale['doctor_name']}"), ss["Small"]))
    story.append(Spacer(1, 3))
    data = [["Item", "Qty", "Rate", "Amt"]]
    for it in items:
        name = it["medicine_name"][:22]
        if it.get("batch_number"):
            name += f"\n {it['batch_number']} exp {_expiry(it.get('expiry_date'))}"
        data.append([name, str(it["quantity"]), f"{it['rate']:.2f}", f"{it['total']:.2f}"])
    tbl = Table(data, colWidths=[36 * mm, 8 * mm, 13 * mm, 15 * mm])
    tbl.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.black),
                             ("ALIGN", (1, 0), (-1, -1), "RIGHT"), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story.append(tbl)
    story.append(Spacer(1, 3))
    rows = _totals_rows(sale)
    t2 = Table(rows, colWidths=[44 * mm, 28 * mm])
    gi = [r[0] for r in rows].index("Grand total")
    t2.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7.5), ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                            ("FONTNAME", (0, gi), (-1, gi), "Helvetica-Bold"), ("FONTSIZE", (0, gi), (-1, gi), 9),
                            ("LINEABOVE", (0, gi), (-1, gi), 0.5, colors.black)]))
    story.append(t2)
    due = amount_due(sale)
    uri = upi_uri(settings, sale, due) if due > 0.005 else None
    if uri:
        story.append(Spacer(1, 4))
        q = Table([[_qr(uri, 28 * mm)]], colWidths=[72 * mm])
        q.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")]))
        story.append(q)
        story.append(Paragraph(f"Scan to pay Rs {due:,.2f} by UPI", ss["SmallCenter"]))
    story.append(Spacer(1, 4))
    story.append(Paragraph("Thank you, get well soon!", ss["SmallCenter"]))
    doc.build(story)
    return out_path

"""accountant_export.py - one Excel workbook with everything an accountant
needs to file GST returns and post the books for a period:

  Summary         period totals (sales, returns, purchases, tax)
  Sales register  every bill (voided bills marked)
  Sales items     every line with HSN, batch, rate, tax
  Credit notes    customer returns
  Purchases       purchase register (cancelled invoices marked)
  B2B             bills to customers with a GSTIN   (GSTR-1 table 4)
  B2CS            other bills by GST rate             (GSTR-1 table 7)
  HSN             by HSN and rate, net of returns     (GSTR-1 table 12)
  Documents       invoice / credit-note number ranges (GSTR-1 table 13)

Intra-state supplies only (CGST + SGST), as for a local retail pharmacy.
It's an organised working file, not a JSON upload for the GST portal.
"""
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from utils.gst_engine import split_tax

HEAD_FILL = PatternFill("solid", fgColor="0F766E")
HEAD_FONT = Font(bold=True, color="FFFFFF")
MONEY = "#,##0.00"


def _sheet(wb, title, headers, rows, money_cols=(), widths=None):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill, cell.font = HEAD_FILL, HEAD_FONT
        cell.alignment = Alignment(vertical="center")
    for r in rows:
        ws.append(list(r))
    for col in money_cols:
        for row in ws.iter_rows(min_row=2, min_col=col, max_col=col):
            for cell in row:
                cell.number_format = MONEY
    for i, h in enumerate(headers, 1):
        ws.column_dimensions[get_column_letter(i)].width = (widths or {}).get(i, max(12, min(40, len(h) + 4)))
    ws.freeze_panes = "A2"
    if rows:
        ws.auto_filter.ref = ws.dimensions
    return ws


def export_accountant_workbook(db, date_from, date_to, path):
    s = db.get_settings()
    wb = Workbook()
    wb.remove(wb.active)

    sales = db.sales_register(date_from, date_to)
    live = [r for r in sales if not r["voided"]]
    sales_rows = [[r["invoice_number"], str(r["created_at"])[:16], r["customer_name"] or "Walk-in", r["customer_mobile"] or "",
                   r["customer_gstin"] or "", r["payment_method"], r["payment_status"], r["subtotal"], r["discount_total"],
                   r["cgst_total"], r["sgst_total"], r["round_off"] or 0, r["grand_total"], r["amount_paid"],
                   r["points_value"] or 0, "VOIDED" if r["voided"] else "", r["void_reason"] or ""] for r in sales]

    items = db.query(
        """SELECT s.invoice_number, s.created_at, m.medicine_name, COALESCE(m.hsn_code, '') AS hsn, b.batch_number,
                  b.expiry_date, si.quantity, si.rate, si.discount_pct, si.gst_rate, si.total - si.tax_amount AS taxable,
                  si.tax_amount, si.total
           FROM sale_items si JOIN sales s ON s.id = si.sale_id JOIN medicines m ON m.id = si.medicine_id
           LEFT JOIN batches b ON b.id = si.batch_id
           WHERE date(s.created_at, 'localtime') BETWEEN ? AND ? AND s.voided = 0 ORDER BY s.id, si.id""",
        (date_from, date_to))
    item_rows = []
    for r in items:
        cg, sg = split_tax(r["tax_amount"])
        item_rows.append([r["invoice_number"], str(r["created_at"])[:10], r["medicine_name"], r["hsn"], r["batch_number"] or "",
                          r["expiry_date"] or "", r["quantity"], r["rate"], r["discount_pct"] or 0, r["gst_rate"],
                          round(r["taxable"], 2), cg, sg, r["total"]])

    rets = db.query(
        """SELECT r.return_number, r.created_at, s.invoice_number, c.name AS customer, r.reason, r.refund_method,
                  COALESCE(SUM(ri.total - ri.tax_amount), 0) AS taxable, COALESCE(SUM(ri.tax_amount), 0) AS tax,
                  r.refund_amount
           FROM returns r JOIN sales s ON s.id = r.sale_id LEFT JOIN customers c ON c.id = s.customer_id
           LEFT JOIN return_items ri ON ri.return_id = r.id
           WHERE date(r.created_at, 'localtime') BETWEEN ? AND ? GROUP BY r.id ORDER BY r.id""", (date_from, date_to))
    ret_rows = []
    for r in rets:
        cg, sg = split_tax(r["tax"])
        ret_rows.append([r["return_number"], str(r["created_at"])[:16], r["invoice_number"], r["customer"] or "Walk-in",
                         r["reason"], r["refund_method"] or "", round(r["taxable"], 2), cg, sg, r["refund_amount"]])

    purchases = db.purchase_register(date_from, date_to)
    pur_rows = [[r["invoice_date"] or str(r["created_at"])[:10], r["supplier_name"], r["invoice_number"] or "",
                 round(r["taxable"] or 0, 2), round(r["tax"] or 0, 2), r["total_amount"],
                 "CANCELLED" if r["cancelled"] else "", r["cancel_reason"] or ""] for r in purchases]

    # B2B / B2CS by rate
    b2b_rows, b2cs = [], {}
    by_sale_rate = db.query(
        """SELECT s.id, s.invoice_number, s.created_at, s.grand_total, c.name, c.gst_number, si.gst_rate,
                  SUM(si.total - si.tax_amount) AS taxable, SUM(si.tax_amount) AS tax
           FROM sale_items si JOIN sales s ON s.id = si.sale_id LEFT JOIN customers c ON c.id = s.customer_id
           WHERE date(s.created_at, 'localtime') BETWEEN ? AND ? AND s.voided = 0
           GROUP BY s.id, si.gst_rate ORDER BY s.id""", (date_from, date_to))
    for r in by_sale_rate:
        cg, sg = split_tax(r["tax"])
        if (r["gst_number"] or "").strip():
            b2b_rows.append([r["gst_number"], r["name"], r["invoice_number"], str(r["created_at"])[:10], r["grand_total"],
                             s["address"] or "", r["gst_rate"], round(r["taxable"], 2), cg, sg])
        else:
            d = b2cs.setdefault(r["gst_rate"], [0.0, 0.0])
            d[0] += r["taxable"] or 0
            d[1] += r["tax"] or 0
    b2cs_rows = []
    for rate in sorted(b2cs):
        cg, sg = split_tax(b2cs[rate][1])
        b2cs_rows.append(["OE", rate, round(b2cs[rate][0], 2), cg, sg])

    hsn_rows = []
    for r in db.gst_by_hsn(date_from, date_to):
        cg, sg = split_tax(r["tax"])
        hsn_rows.append([r["hsn"], r["rate"], "NOS", r["qty"], r["total"], r["taxable"], cg, sg, r["returned"]])

    docs = db.doc_summary(date_from, date_to)
    doc_rows = [["Invoices for outward supply", docs["invoices"]["first"] or "", docs["invoices"]["last"] or "",
                 docs["invoices"]["total"] or 0, docs["invoices"]["cancelled"] or 0],
                ["Credit notes", docs["credit_notes"]["first"] or "", docs["credit_notes"]["last"] or "",
                 docs["credit_notes"]["total"] or 0, 0]]

    out_taxable = sum(r["subtotal"] or 0 for r in live)
    out_tax = sum((r["cgst_total"] or 0) + (r["sgst_total"] or 0) for r in live)
    ret_taxable = sum(r[6] for r in ret_rows)
    ret_tax = sum(r[7] + r[8] for r in ret_rows)
    live_p = [r for r in purchases if not r["cancelled"]]
    in_tax = sum(r["tax"] or 0 for r in live_p)
    summary = [
        ["Pharmacy", s["pharmacy_name"] or ""], ["GSTIN", s["gst_number"] or ""], ["Period", f"{date_from} to {date_to}"],
        [], ["Bills (not voided)", len(live)], ["Sales taxable value", round(out_taxable, 2)],
        ["Output tax on sales", round(out_tax, 2)], ["Returns taxable value", round(ret_taxable, 2)],
        ["Tax on returns", round(ret_tax, 2)], ["Net output tax", round(out_tax - ret_tax, 2)],
        ["Purchases (not cancelled)", round(sum(r["total_amount"] or 0 for r in live_p), 2)],
        ["Input tax on purchases", round(in_tax, 2)], ["Net GST payable (before other adjustments)",
                                                       round(out_tax - ret_tax - in_tax, 2)],
        [], ["Generated by PharmAssist. Check with your accountant before filing."],
    ]
    ws = wb.create_sheet("Summary")
    for row in summary:
        ws.append(row)
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 26
    for row in ws.iter_rows(min_row=6, max_row=13, min_col=2, max_col=2):
        for c in row:
            c.number_format = MONEY
    ws["A1"].font = Font(bold=True, size=13)

    _sheet(wb, "Sales register", ["Invoice", "Date", "Customer", "Mobile", "Customer GSTIN", "Payment", "Status", "Taxable",
                                  "Discount", "CGST", "SGST", "Round off", "Total", "Paid", "Points used", "Voided",
                                  "Void reason"], sales_rows, money_cols=range(8, 16), widths={3: 24})
    _sheet(wb, "Sales items", ["Invoice", "Date", "Medicine", "HSN", "Batch", "Expiry", "Qty", "Rate", "Disc %", "GST %",
                               "Taxable", "CGST", "SGST", "Total"], item_rows, money_cols=(8, 11, 12, 13, 14),
           widths={3: 30})
    _sheet(wb, "Credit notes", ["Return no.", "Date", "Against invoice", "Customer", "Reason", "Refund via", "Taxable",
                                "CGST", "SGST", "Refund"], ret_rows, money_cols=(7, 8, 9, 10))
    _sheet(wb, "Purchases", ["Invoice date", "Supplier", "Invoice no.", "Taxable", "GST", "Total", "Cancelled", "Reason"],
           pur_rows, money_cols=(4, 5, 6), widths={2: 28})
    _sheet(wb, "B2B", ["GSTIN of recipient", "Receiver name", "Invoice no.", "Invoice date", "Invoice value",
                       "Place of supply", "Rate", "Taxable value", "CGST", "SGST"], b2b_rows, money_cols=(5, 8, 9, 10))
    _sheet(wb, "B2CS", ["Type", "Rate", "Taxable value", "CGST", "SGST"], b2cs_rows, money_cols=(3, 4, 5))
    _sheet(wb, "HSN", ["HSN", "Rate", "UQC", "Total quantity", "Total value", "Taxable value", "CGST", "SGST",
                       "Returns deducted"], hsn_rows, money_cols=(5, 6, 7, 8, 9))
    _sheet(wb, "Documents", ["Nature of document", "Sr. no. from", "Sr. no. to", "Total number", "Cancelled"], doc_rows,
           widths={1: 32})
    wb.save(path)
    return path

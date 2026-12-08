"""
report_pdf.py - Generic tabular report PDF, reused by Reports screens that
need a printable/filable document (GST report -- needed for filing --
plus anywhere else a plain table export is useful). Deliberately separate
from utils/invoice_pdf.py, which handles the specific GST invoice layout
(store header, line items, CGST/SGST breakdown) -- this one is for
"here's a table, print it" reports instead.
"""
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle


def generate_table_report_pdf(title, subtitle, headers, rows, out_path,
                               summary_lines=None, orientation="portrait"):
    """
    title: report heading, e.g. "GST Report"
    subtitle: e.g. "1 Aug 2026 - 31 Aug 2026"
    headers: list of column header strings
    rows: list of lists/tuples of already-formatted cell strings (caller
        formats numbers/dates -- this function doesn't know the domain)
    summary_lines: optional list of strings shown below the table, e.g.
        totals -- rendered plainly, not as part of the table
    orientation: "portrait" or "landscape" -- use landscape for
        wide/many-column reports so columns don't get uncomfortably narrow
    """
    page_size = landscape(A4) if orientation == "landscape" else A4
    doc = SimpleDocTemplate(
        str(out_path), pagesize=page_size,
        topMargin=15 * mm, bottomMargin=15 * mm,
        leftMargin=15 * mm, rightMargin=15 * mm,
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ReportSubtitle", parent=styles["Normal"], textColor=colors.grey))

    story = [Paragraph(f"<b>{title}</b>", styles["Title"])]
    if subtitle:
        story.append(Paragraph(subtitle, styles["ReportSubtitle"]))
    story.append(Spacer(1, 10))

    data = [headers] + [list(row) for row in rows]
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F766E")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
    ]))
    story.append(table)

    if summary_lines:
        story.append(Spacer(1, 12))
        for line in summary_lines:
            story.append(Paragraph(line, styles["Normal"]))

    if not rows:
        story.append(Spacer(1, 12))
        story.append(Paragraph("No data for the selected period.", styles["Normal"]))

    doc.build(story)
    return out_path

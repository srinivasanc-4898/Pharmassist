"""
bulk_import.py - Parses a vendor/distributor Excel stock list and imports
it as medicines + batches, reusing the exact same stock-in path
(db.get_or_create_medicine_by_name + db.adjust_batch_stock) that Stock
Entry and the mobile API use.

Expected columns (case-insensitive, order doesn't matter, extra columns
are ignored): Medicine Name, Batch, Expiry, Quantity, Purchase Price, MRP, GST,
plus (2.1.1) Schedule, Manufacturer, Discount % (to the customer) and
Purchase Discount % (from the supplier). "Medicine Name" and "Expiry" are
required; everything else defaults sensibly if missing or blank.
write_template() saves a ready-to-fill sheet with every column.

Kept UI-free on purpose: ui/stock_entry_widget.py calls parse_excel() to
build a preview, then import_rows() to commit it -- neither function
imports PySide6, so this logic is covered by the automated test suite
without needing Qt installed.
"""
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Optional

import openpyxl

REQUIRED_COLUMNS = {"medicine name", "expiry"}
COLUMN_ALIASES = {
    "medicine name": "medicine_name",
    "medicine": "medicine_name",
    "name": "medicine_name",
    "batch": "batch_number",
    "batch number": "batch_number",
    "batch no": "batch_number",
    "expiry": "expiry_date",
    "expiry date": "expiry_date",
    "quantity": "quantity",
    "qty": "quantity",
    "purchase price": "purchase_price",
    "purchase": "purchase_price",
    "mrp": "mrp",
    "gst": "gst_rate",
    "gst rate": "gst_rate",
    "gst%": "gst_rate",
    "selling price": "selling_price",
    "manufacturer": "manufacturer",
    "supplier": "supplier",
    "generic name": "generic_name",
    "generic": "generic_name",
    "hsn": "hsn_code",
    "hsn code": "hsn_code",
    # 2.1.1
    "schedule": "schedule_type",
    "schedule type": "schedule_type",
    "drug schedule": "schedule_type",
    "sch": "schedule_type",
    "manufacturer name": "manufacturer",
    "manufactured by": "manufacturer",
    "mfr": "manufacturer",
    "mfg by": "manufacturer",
    "company": "manufacturer",
    "brand company": "manufacturer",
    "discount %": "discount_pct",
    "discount": "discount_pct",
    "disc %": "discount_pct",
    "disc%": "discount_pct",
    "customer discount %": "discount_pct",
    "customer discount": "discount_pct",
    "purchase discount %": "trade_discount_pct",
    "purchase discount": "trade_discount_pct",
    "trade discount %": "trade_discount_pct",
    "trade discount": "trade_discount_pct",
    "scheme discount %": "trade_discount_pct",
    "manufacture date": "manufacture_date",
    "mfg date": "manufacture_date",
    "mfg": "manufacture_date",
    "box": "box_number",
    "rack": "box_number",
    "box / rack": "box_number",
    "rack no": "box_number",
}

TEMPLATE_COLUMNS = [
    # (header, width, example, help)
    ("Medicine Name", 28, "Dolo 650 Tablet", "Required. Existing names get a new batch, new names are created."),
    ("Generic Name", 24, "Paracetamol 650 mg", "Optional."),
    ("Schedule", 13, "OTC", "OTC, H, H1, X or G. Blank = OTC. H, H1 and X need a prescription at billing."),
    ("Manufacturer", 22, "Micro Labs", "Company that makes it."),
    ("Batch", 12, "DL2405", "As printed on the strip."),
    ("Manufacture Date", 15, "2026-05-01", "Optional. YYYY-MM-DD or DD-MM-YYYY."),
    ("Expiry", 12, "2028-04-30", "Required. YYYY-MM-DD, DD-MM-YYYY or DD/MM/YYYY."),
    ("Quantity", 10, 100, "Sellable units received, including free units."),
    ("Purchase Price", 14, 22.5, "Per unit, before the supplier's discount."),
    ("Purchase Discount %", 18, 5, "Supplier's discount on the purchase price. Optional."),
    ("MRP", 10, 33.7, "Per unit."),
    ("Selling Price", 13, "", "Optional. Blank = sell at MRP."),
    ("Discount %", 11, 10, "Discount billing gives the customer by default. Blank = keep the current one."),
    ("GST %", 8, 12, "0, 5, 12, 18 or 28. Blank = 12."),
    ("HSN Code", 11, "3004", "Optional."),
    ("Supplier", 20, "Sri Balaji Distributors", "Optional."),
    ("Box / Rack", 11, "A-12", "Optional. Where it's kept on the shelf."),
]

SCHEDULE_ALIASES = {
    "": "OTC", "otc": "OTC", "none": "OTC", "nil": "OTC", "-": "OTC", "general": "OTC",
    "h": "Schedule H", "schedule h": "Schedule H", "sch h": "Schedule H", "rx": "Schedule H",
    "h1": "Schedule H1", "schedule h1": "Schedule H1", "sch h1": "Schedule H1",
    "x": "Schedule X", "schedule x": "Schedule X", "sch x": "Schedule X", "narcotic": "Schedule X",
    "g": "Schedule G", "schedule g": "Schedule G", "sch g": "Schedule G",
}


def normalize_schedule(value):
    """'H1', 'Sch H1', 'Schedule H1' -> 'Schedule H1'; blank -> 'OTC';
    anything unknown -> None."""
    key = " ".join(str(value or "").replace("-", " ").replace(".", " ").lower().split())
    return SCHEDULE_ALIASES.get(key)


@dataclass
class ParsedRow:
    row_number: int  # 1-based, matching the Excel sheet, for error messages
    medicine_name: str = ""
    generic_name: str = ""
    hsn_code: str = ""
    gst_rate: float = 12.0
    batch_number: str = ""
    manufacturer: str = ""
    supplier: str = ""
    expiry_date: Optional[str] = None  # normalized to YYYY-MM-DD
    purchase_price: float = 0.0
    selling_price: float = 0.0
    mrp: float = 0.0
    quantity: int = 0
    schedule_type: str = "OTC"
    schedule_given: bool = False        # the sheet had a Schedule value for this row
    discount_pct: Optional[float] = None  # None = leave the medicine's discount as it is
    trade_discount_pct: float = 0.0
    manufacture_date: Optional[str] = None
    box_number: str = ""
    errors: list = field(default_factory=list)

    @property
    def net_purchase_price(self):
        return round(self.purchase_price * (1 - self.trade_discount_pct / 100), 2)

    @property
    def is_valid(self):
        return not self.errors


def _normalize_header(cell_value) -> Optional[str]:
    if cell_value is None:
        return None
    key = str(cell_value).strip().lower()
    return COLUMN_ALIASES.get(key)


def _normalize_date(value) -> Optional[str]:
    """Accepts a datetime/date object (what Excel usually gives openpyxl for
    a real date cell) or a string in a common format; returns YYYY-MM-DD or
    None if it can't be parsed."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _to_float(value, default=0.0):
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_pct(value):
    """10, '10', '10%', 0.1 (an Excel cell formatted as %) -> 10.0"""
    if isinstance(value, (int, float)):
        v = float(value)
        return v * 100 if 0 < v < 1 else v
    text = str(value).strip().rstrip("%").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _to_int(value, default=0):
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def parse_excel(file_path) -> "list[ParsedRow]":
    """
    Reads the first sheet, maps headers (row 1) via COLUMN_ALIASES, and
    returns one ParsedRow per data row (rows 2+), each carrying its own
    validation errors rather than raising -- so one bad row doesn't block
    previewing/importing the rest of a large vendor file.
    """
    wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
    try:
        ws = wb.active

        rows_iter = ws.iter_rows(values_only=True)
        try:
            header_row = next(rows_iter)
        except StopIteration:
            return []

        column_map = {}  # column index -> field name
        for idx, header in enumerate(header_row):
            field_name = _normalize_header(header)
            if field_name:
                column_map[idx] = field_name

        found_fields = set(column_map.values())
        missing_required = set()
        if "medicine_name" not in found_fields:
            missing_required.add("Medicine Name")
        if "expiry_date" not in found_fields:
            missing_required.add("Expiry")
        if missing_required:
            raise ValueError(
                f"Missing required column(s): {', '.join(sorted(missing_required))}. "
                f"Expected a header row with at least 'Medicine Name' and 'Expiry'."
            )

        parsed = []
        for row_number, raw_row in enumerate(rows_iter, start=2):
            if raw_row is None or all(v is None for v in raw_row):
                continue  # skip fully blank rows (common at the end of a sheet)

            values = {}
            for idx, field_name in column_map.items():
                if idx < len(raw_row):
                    values[field_name] = raw_row[idx]

            row = ParsedRow(row_number=row_number)
            row.medicine_name = str(values.get("medicine_name") or "").strip()
            row.generic_name = str(values.get("generic_name") or "").strip()
            row.hsn_code = str(values.get("hsn_code") or "").strip()
            row.batch_number = str(values.get("batch_number") or "").strip()
            row.manufacturer = str(values.get("manufacturer") or "").strip()
            row.supplier = str(values.get("supplier") or "").strip()
            row.gst_rate = _to_float(values.get("gst_rate"), default=12.0)
            row.purchase_price = _to_float(values.get("purchase_price"))
            row.selling_price = _to_float(values.get("selling_price"))
            row.mrp = _to_float(values.get("mrp"))
            row.quantity = _to_int(values.get("quantity"))
            row.expiry_date = _normalize_date(values.get("expiry_date"))
            row.box_number = str(values.get("box_number") or "").strip()
            raw_mfg = values.get("manufacture_date")
            row.manufacture_date = _normalize_date(raw_mfg)
            if raw_mfg not in (None, "") and row.manufacture_date is None:
                row.errors.append(f"Manufacture date could not be parsed: {raw_mfg!r}")

            raw_sched = values.get("schedule_type")
            row.schedule_given = raw_sched not in (None, "")
            sched = normalize_schedule(raw_sched)
            if sched is None:
                row.errors.append(f"Schedule {raw_sched!r} isn't one of OTC, H, H1, X, G")
            else:
                row.schedule_type = sched

            for key, attr, label_ in (("discount_pct", "discount_pct", "Discount %"),
                                      ("trade_discount_pct", "trade_discount_pct", "Purchase Discount %")):
                raw = values.get(key)
                if raw in (None, ""):
                    continue
                pct = _to_pct(raw)
                if pct is None or not 0 <= pct <= 100 or (key == "trade_discount_pct" and pct >= 100):
                    row.errors.append(f"{label_} {raw!r} must be a number from 0 to "
                                      f"{'99' if key == 'trade_discount_pct' else '100'}")
                else:
                    setattr(row, attr, pct)

            if not row.medicine_name:
                row.errors.append("Medicine Name is blank")
            if values.get("expiry_date") is not None and row.expiry_date is None:
                row.errors.append(f"Expiry date could not be parsed: {values.get('expiry_date')!r}")
            if not row.expiry_date:
                row.errors.append("Expiry date is missing")
            elif row.expiry_date < date.today().isoformat():
                row.errors.append(f"Expiry date {row.expiry_date} is in the past")
            if row.quantity <= 0:
                row.errors.append("Quantity must be at least 1")
            if row.mrp <= 0 and row.selling_price <= 0:
                row.errors.append("MRP is missing")
            elif row.mrp > 0 and row.selling_price > row.mrp:
                row.errors.append("Selling price is above MRP")
            if row.manufacture_date and row.expiry_date and row.manufacture_date > row.expiry_date:
                row.errors.append("Manufacture date is after expiry")

            parsed.append(row)

        return parsed
    finally:
        # Guaranteed to run even if the missing-required-columns check (or
        # anything else above) raises -- read_only workbooks hold an open
        # file handle, and leaving it open on Windows can lock the file so
        # the user can't re-select the same sheet without restarting the app.
        wb.close()


def mrp_changes(db, rows):
    """2.2: {row_number: (old_mrp, new_mrp)} for rows whose MRP differs from
    the last batch of the same medicine, for the import preview."""
    out = {}
    for r in rows:
        if not r.medicine_name or r.mrp <= 0:
            continue
        med = db.find_medicine_by_name(r.medicine_name)
        last = db.last_mrp(med["id"]) if med else None
        if last and abs(last["mrp"] - r.mrp) >= 0.005:
            out[r.row_number] = (last["mrp"], r.mrp)
    return out


def import_rows(db, rows: "list[ParsedRow]", user_id) -> dict:
    """
    Commits every VALID row through db.add_stock_entry -- the same path as
    manual Stock Entry -- so the same checks apply (prices, dates, schedule)
    and the same batch number for the same medicine is topped up instead of
    duplicated. Each row is its own transaction: one bad row doesn't undo
    the rows before it.

    Returns {"imported", "medicines_created", "topped_up", "skipped", "failed"}.
    "skipped" = invalid per parse_excel() validation (never attempted);
    "failed" = attempted but refused (its reason is added to row.errors).
    """
    imported = medicines_created = topped_up = skipped = failed = 0
    for row in rows:
        if not row.is_valid:
            skipped += 1
            continue
        try:
            result = db.add_stock_entry(
                medicine_name=row.medicine_name, generic_name=row.generic_name, hsn_code=row.hsn_code,
                gst_rate=row.gst_rate, schedule_type=row.schedule_type, update_schedule=row.schedule_given,
                box_number=row.box_number, batch_number=row.batch_number, manufacturer=row.manufacturer,
                supplier=row.supplier, manufacture_date=row.manufacture_date, expiry_date=row.expiry_date,
                purchase_price=row.purchase_price, trade_discount_pct=row.trade_discount_pct,
                selling_price=row.selling_price, mrp=row.mrp, discount_pct=row.discount_pct,
                quantity=row.quantity, top_up_existing_batch=True, user_id=user_id, source="bulk import")
        except Exception as exc:
            failed += 1
            row.errors.append(f"Import failed: {exc}")
            continue
        imported += 1
        medicines_created += 1 if result["created_medicine"] else 0
        topped_up += 1 if result["topped_up"] else 0

    db.log_activity(user_id, "BULK_IMPORT",
                    f"imported={imported} medicines_created={medicines_created} topped_up={topped_up} "
                    f"skipped={skipped} failed={failed}")
    return {"imported": imported, "medicines_created": medicines_created, "topped_up": topped_up,
            "skipped": skipped, "failed": failed}


def write_template(path):
    """Saves an empty stock sheet with every column, one example row,
    a Schedule dropdown and a 'How to fill' sheet."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock"
    head_fill, head_font = PatternFill("solid", fgColor="0F766E"), Font(bold=True, color="FFFFFF")
    for i, (header, width, example, _help) in enumerate(TEMPLATE_COLUMNS, 1):
        c = ws.cell(row=1, column=i, value=header)
        c.fill, c.font = head_fill, head_font
        c.alignment = Alignment(vertical="center")
        ws.cell(row=2, column=i, value=example)
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "B2"
    sched_col = get_column_letter([h for h, *_ in TEMPLATE_COLUMNS].index("Schedule") + 1)
    dv = DataValidation(type="list", formula1='"OTC,H,H1,X,G"', allow_blank=True,
                        error="Choose OTC, H, H1, X or G", errorTitle="Schedule", showErrorMessage=True)
    dv.add(f"{sched_col}2:{sched_col}2000")
    ws.add_data_validation(dv)
    for name in ("Discount %", "Purchase Discount %"):
        col = get_column_letter([h for h, *_ in TEMPLATE_COLUMNS].index(name) + 1)
        pv = DataValidation(type="decimal", operator="between", formula1="0", formula2="100", allow_blank=True,
                            error="Enter a number from 0 to 100", errorTitle=name, showErrorMessage=True)
        pv.add(f"{col}2:{col}2000")
        ws.add_data_validation(pv)

    help_ws = wb.create_sheet("How to fill")
    help_ws.append(["Column", "What to enter"])
    for c in help_ws[1]:
        c.fill, c.font = head_fill, head_font
    for header, _w, _e, text in TEMPLATE_COLUMNS:
        help_ws.append([header, text])
    help_ws.append([])
    help_ws.append(["Tip", "Replace the example row with your own. Keep the header row as it is. "
                           "Columns can be in any order; extra columns are ignored."])
    help_ws.column_dimensions["A"].width = 22
    help_ws.column_dimensions["B"].width = 95
    wb.save(path)
    return path

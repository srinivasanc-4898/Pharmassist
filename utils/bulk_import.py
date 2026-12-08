"""
bulk_import.py - Parses a vendor/distributor Excel stock list and imports
it as medicines + batches, reusing the exact same stock-in path
(db.get_or_create_medicine_by_name + db.adjust_batch_stock) that Stock
Entry and the mobile API use.

Expected columns (case-insensitive, order doesn't matter, extra columns
are ignored): Medicine Name, Batch, Expiry, Quantity, Purchase Price, MRP, GST.
"Medicine Name" and "Expiry" are required; everything else defaults sensibly
if missing or blank.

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
}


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
    errors: list = field(default_factory=list)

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

            if not row.medicine_name:
                row.errors.append("Medicine Name is blank")
            if values.get("expiry_date") is not None and row.expiry_date is None:
                row.errors.append(f"Expiry date could not be parsed: {values.get('expiry_date')!r}")
            if not row.expiry_date:
                row.errors.append("Expiry date is missing")
            elif row.expiry_date < date.today().isoformat():
                row.errors.append(f"Expiry date {row.expiry_date} is in the past")
            if row.quantity < 0:
                row.errors.append("Quantity cannot be negative")

            parsed.append(row)

        return parsed
    finally:
        # Guaranteed to run even if the missing-required-columns check (or
        # anything else above) raises -- read_only workbooks hold an open
        # file handle, and leaving it open on Windows can lock the file so
        # the user can't re-select the same sheet without restarting the app.
        wb.close()


def import_rows(db, rows: "list[ParsedRow]", user_id) -> dict:
    """
    Commits every VALID row in `rows` (skips invalid ones -- caller should
    already have surfaced those via parse_excel()'s row.errors). Reuses
    get_or_create_medicine_by_name + adjust_batch_stock, the same stock-in
    path as manual Stock Entry, so behavior (including correct quantity
    handling -- batch inserted at 0, then adjusted) stays identical.

    Each row's own writes (medicine + batch + stock adjustment) are one
    atomic unit -- if something fails partway through a single row (e.g.
    a guard rejects it), that row's partial writes roll back and it's
    counted as failed, but rows already imported before it, and rows after
    it, are unaffected. A vendor sheet can have hundreds of rows; one bad
    row should never wipe out everything already successfully imported.

    Returns a summary dict: {"imported": N, "medicines_created": N,
    "skipped": N, "failed": N}. "skipped" = invalid per parse_excel()
    validation (never attempted); "failed" = attempted but hit an error
    during import (e.g. a concurrent modification).
    """
    imported = 0
    medicines_created = 0
    skipped = 0
    failed = 0

    for row in rows:
        if not row.is_valid:
            skipped += 1
            continue

        try:
            with db.transaction():
                medicine_id, created = db.get_or_create_medicine_by_name(
                    row.medicine_name, generic_name=row.generic_name, gst_rate=row.gst_rate,
                    hsn_code=row.hsn_code,
                )
                if created:
                    db.log_activity(user_id, "MEDICINE_ADDED", f"{row.medicine_name} (via bulk import)")

                batch_id = db.execute(
                    """INSERT INTO batches (medicine_id, batch_number, manufacturer, expiry_date,
                                             supplier, purchase_price, selling_price, mrp, quantity)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)""",
                    (medicine_id, row.batch_number, row.manufacturer, row.expiry_date,
                     row.supplier, row.purchase_price, row.selling_price, row.mrp),
                )
                db.adjust_batch_stock(batch_id, row.quantity, "PURCHASE", user_id=user_id)
                db.enqueue_sync("stock_entry", {
                    "medicine_id": medicine_id, "batch_id": batch_id, "qty": row.quantity,
                    "source": "bulk_import",
                })
        except Exception as exc:
            failed += 1
            row.errors.append(f"Import failed: {exc}")
            continue

        if created:
            medicines_created += 1
        imported += 1

    db.log_activity(user_id, "BULK_IMPORT",
                     f"imported={imported} medicines_created={medicines_created} "
                     f"skipped={skipped} failed={failed}")
    return {"imported": imported, "medicines_created": medicines_created,
            "skipped": skipped, "failed": failed}

"""bill_tools.py - shared invoice actions: rebuild an invoice PDF from the
database, print it (directly or via the PDF viewer), find any old bill, and
view/attach prescription photos."""
import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QTimer, QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QMessageBox, QFileDialog, QScrollArea, QWidget,
)

from auth import CurrentUser
from ui.components import DataTable, SearchBox, label, button, toast, fmt_money, fmt_datetime_short, RIGHT


def invoice_dir():
    custom = (os.environ.get("PHARMASSIST_DATA_DIR") or os.environ.get("MEDBILL_DATA_DIR") or "").strip()
    return Path(custom) / "invoices" if custom else Path.home() / "Documents" / "PharmAssist Invoices"


def export_invoice(db, sale_id, out_dir=None):
    """(path, error). Rebuilds the invoice PDF from what's saved, so any old
    bill can be reprinted exactly."""
    from utils.invoice_pdf import generate_a4_invoice, generate_thermal_receipt
    try:
        sale = db.query_one("SELECT * FROM sales WHERE id = ?", (sale_id,))
        if sale is None:
            return None, "Bill not found."
        items = [dict(r) for r in db.sale_items_for_print(sale_id)]
        settings = db.get_settings()
        customer = None
        if sale["customer_id"]:
            c = db.query_one("SELECT name, mobile FROM customers WHERE id = ?", (sale["customer_id"],))
            customer = dict(c) if c else None
        out = Path(out_dir) if out_dir else invoice_dir()
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{sale['invoice_number']}.pdf"
        if (settings["printer_mode"] or "").upper() == "THERMAL":
            generate_thermal_receipt(sale, items, settings, path, customer)
        else:
            generate_a4_invoice(sale, items, settings, path, customer)
        return path, None
    except Exception as exc:  # disk full, file open in a viewer, ...
        return None, str(exc)


def print_invoice_file(parent, path, direct=None):
    """direct=None: use Settings (auto-print printer if one is chosen,
    otherwise open the PDF). True: print straight away. False: open."""
    from db import Database
    from utils.printing import print_pdf, open_pdf
    s = Database().get_settings()
    printer = (s["printer_name"] or "").strip()
    if direct is None:
        direct = bool(printer)
    if direct:
        ok, msg = print_pdf(path, printer, parent)
        if ok:
            toast(parent, msg, "success")
            return True
        QMessageBox.information(parent, "Couldn't print directly", f"{msg}\n\nOpening the PDF instead.")
    open_pdf(path)
    return True


# ---------------------------------------------------------------- Rx photos
def load_rx_image(path, max_side=1600, quality=80):
    """Reads a photo/scan, shrinks it to max_side px and returns JPEG bytes."""
    img = QImage(str(path))
    if img.isNull():
        raise ValueError("That file isn't an image PharmAssist can read (use JPG or PNG).")
    if max(img.width(), img.height()) > max_side:
        img = img.scaled(max_side, max_side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "JPG", quality)
    buf.close()
    return bytes(ba)


def pick_rx_images(parent):
    files, _ = QFileDialog.getOpenFileNames(parent, "Attach prescription photo", str(Path.home()),
                                            "Images (*.jpg *.jpeg *.png *.bmp *.webp)")
    out = []
    for f in files:
        try:
            out.append(load_rx_image(f))
        except ValueError as exc:
            QMessageBox.warning(parent, "Photo not added", f"{Path(f).name}: {exc}")
    return out


class RxViewer(QDialog):
    def __init__(self, parent, images, title="Prescription"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 820)
        lay = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        il = QVBoxLayout(inner)
        for row in images:
            pm = QPixmap()
            pm.loadFromData(bytes(row["image"]))
            lbl = QLabel()
            lbl.setPixmap(pm.scaledToWidth(min(700, max(1, pm.width())), Qt.SmoothTransformation))
            il.addWidget(lbl)
            il.addWidget(label(f"Added {fmt_datetime_short(row['created_at'])}" + (f" · {row['note']}" if row["note"] else ""),
                               "caption"))
        il.addStretch()
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        lay.addWidget(button("Close", None, None, self.accept), 0, Qt.AlignRight)


# ---------------------------------------------------------------- bill finder
class BillFinderDialog(QDialog):
    """Find any bill by invoice no., customer, mobile, doctor, Rx no. or
    date (YYYY-MM-DD); reprint it, open the PDF, WhatsApp it, or see the
    prescription photos saved with it."""

    def __init__(self, parent, db, initial=""):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Find a bill")
        self.resize(940, 600)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(label("Find a bill", "h2"))
        self.search = SearchBox("Invoice no., customer name or mobile, doctor, Rx no., or a date like 2026-12-08")
        self.search.setText(initial)
        lay.addWidget(self.search)
        self.table = DataTable(["Invoice", "Date", "Customer", "Mobile", "Doctor", "Total", "Status"], stretch_col=2,
                               min_stretch=150, empty_text="No bills match.")
        self.table.fit_columns({0: 120, 1: 150, 3: 120, 4: 150, 5: 100, 6: 90})
        self.table.activated_row.connect(lambda _r: self._reprint())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.info = label("", "muted")
        row.addWidget(self.info, 1)
        self.rx_btn = button("Prescription photos", None, "camera", self._rx)
        row.addWidget(self.rx_btn)
        row.addWidget(button("WhatsApp", None, "download", self._share))
        row.addWidget(button("Open PDF", None, "file", lambda: self._reprint(direct=False)))
        row.addWidget(button("Print", "primary", "printer", lambda: self._reprint(direct=None)))
        lay.addLayout(row)
        self._rows = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._load)
        self.search.textChanged.connect(lambda _t: self._timer.start())
        self._load()
        self.search.setFocus()

    def _load(self):
        self._rows = self.db.find_bills(self.search.text())
        data = []
        for r in self._rows:
            status = "Voided" if r["voided"] else r["payment_status"]
            data.append([r["invoice_number"], fmt_datetime_short(r["created_at"]), r["customer_name"] or "Walk-in",
                         r["customer_mobile"] or "", r["doctor_name"] or "", fmt_money(r["grand_total"]), status])
        self.table.set_rows(data, keys=[r["id"] for r in self._rows], aligns={5: RIGHT})
        self.info.setText(f"{len(self._rows)} bill(s)" + (" — showing the latest 200" if len(self._rows) >= 200 else ""))

    def _current(self):
        key = self.table.selected_key()
        if key is None and len(self._rows) == 1:
            key = self._rows[0]["id"]
        for r in self._rows:
            if r["id"] == key:
                return r
        QMessageBox.information(self, "Pick a bill", "Select a bill in the list first.")
        return None

    def _reprint(self, direct=None):
        sale = self._current()
        if not sale:
            return
        path, err = export_invoice(self.db, sale["id"])
        if not path:
            QMessageBox.warning(self, "Couldn't create the PDF", err)
            return
        self.db.log_activity(CurrentUser.id(), "BILL_REPRINTED", sale["invoice_number"])
        print_invoice_file(self, path, direct=direct)

    def _share(self):
        from ui.customers_widget import whatsapp_url
        sale = self._current()
        if not sale:
            return
        mobile = sale["customer_mobile"] or ""
        url = whatsapp_url(mobile, bill_text(self.db, sale["id"]))
        if not url:
            QMessageBox.information(self, "No mobile number", "This bill has no customer mobile number saved.")
            return
        QDesktopServices.openUrl(QUrl(url))

    def _rx(self):
        sale = self._current()
        if not sale:
            return
        imgs = self.db.rx_images(sale_id=sale["id"])
        if not imgs:
            if CurrentUser.can("billing") and QMessageBox.question(
                    self, "No photos", "No prescription photo is saved with this bill. Attach one now?") == QMessageBox.Yes:
                for b in pick_rx_images(self):
                    self.db.add_rx_image(b, sale_id=sale["id"], customer_id=sale["customer_id"], user_id=CurrentUser.id())
                imgs = self.db.rx_images(sale_id=sale["id"])
            if not imgs:
                return
        RxViewer(self, imgs, f"Prescription — {sale['invoice_number']}").exec()


def bill_text(db, sale_id):
    sale = db.query_one("SELECT * FROM sales WHERE id = ?", (sale_id,))
    items = db.sale_items_for_print(sale_id)
    settings = db.get_settings()
    lines = [f"{settings['pharmacy_name'] or 'Pharmacy'} — Bill {sale['invoice_number']}"]
    for it in items[:15]:
        lines.append(f"{it['medicine_name']} x{it['quantity']}  {fmt_money(it['total'])}")
    if len(items) > 15:
        lines.append(f"... and {len(items) - 15} more")
    lines.append(f"Total: {fmt_money(sale['grand_total'])}")
    if sale["points_value"]:
        lines.append(f"Paid with points: {fmt_money(sale['points_value'])}")
    due = round((sale["grand_total"] or 0) - (sale["amount_paid"] or 0) - (sale["points_value"] or 0), 2)
    if due > 0:
        lines.append(f"Balance due: {fmt_money(due)}")
    if settings["upi_id"] and due > 0:
        lines.append(f"Pay by UPI: {settings['upi_id']}")
    if settings["phone"]:
        lines.append(f"Call us: {settings['phone']}")
    lines.append("Thank you! Get well soon.")
    return "\n".join(lines)

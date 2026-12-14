"""
settings_widget.py - Store details, invoicing, tax, alerts and backups.

Rework notes: four settings on this screen were saved to the database and
then never read anywhere, so changing them did nothing:
  - Low stock threshold  -> now the default minimum stock for new medicines
  - Expiry alert days    -> now drives Dashboard / Inventory expiry alerts
  - GST enabled          -> now applied when billing (0% GST when off)
  - Currency symbol      -> now used for amounts throughout the app
Also: GSTIN format check, a live preview of the next invoice number, and
"Back up now" / "Open backups folder".
"""
import re
from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QMessageBox, QComboBox, QSpinBox, QCheckBox,
)
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices

from db import Database
from auth import CurrentUser
from ui.components import (
    Page, Card, Field, FormGrid, Callout, label, button, hbox, toast, set_currency_symbol, fmt_datetime_local,
)

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")


class SettingsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Settings", "These details appear on every invoice.", scroll=True)
        self.save_btn = button("Save settings", "primary", "check", self._save, shortcut_hint="Ctrl+S")
        page.add_action(self.save_btn)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        body = page.body

        # Store
        store = Card("Store details", icon_name="shield")
        self.pharmacy_name = QLineEdit()
        self.owner_name = QLineEdit()
        self.gst_number = QLineEdit(); self.gst_number.setMaxLength(15); self.gst_number.setPlaceholderText("e.g. 33ABCDE1234F1Z5")
        self.drug_license_number = QLineEdit(); self.drug_license_number.setPlaceholderText("e.g. TN-CHN-20B-12345")
        self.address = QLineEdit()
        self.phone = QLineEdit()
        self.email = QLineEdit()
        g = FormGrid(2)
        self.f_name = g.add(Field("Pharmacy name", self.pharmacy_name, required=True))
        g.add(Field("Owner / pharmacist", self.owner_name))
        self.f_gst = g.add(Field("GSTIN", self.gst_number, hint="15 characters"))
        g.add(Field("Drug licence no.", self.drug_license_number))
        g.add(Field("Address", self.address), span=2)
        g.add(Field("Phone", self.phone))
        self.f_email = g.add(Field("Email", self.email))
        store.body.addLayout(g)
        body.addWidget(store)

        row = QHBoxLayout()
        row.setSpacing(16)
        inv = Card("Invoices", icon_name="billing")
        self.invoice_prefix = QLineEdit(); self.invoice_prefix.setMaxLength(10)
        self.invoice_start_number = QSpinBox(); self.invoice_start_number.setRange(1, 9_999_999)
        self.printer_mode = QComboBox()
        self.printer_mode.addItem("A4 invoice", "A4")
        self.printer_mode.addItem("Thermal receipt (80 mm)", "THERMAL")
        self.currency_symbol = QLineEdit(); self.currency_symbol.setMaxLength(4)
        self.invoice_preview = label("", "caption")
        self.invoice_prefix.textChanged.connect(self._update_preview)
        self.invoice_start_number.valueChanged.connect(self._update_preview)
        g2 = FormGrid(2)
        g2.add(Field("Number prefix", self.invoice_prefix))
        g2.add(Field("Start numbering at", self.invoice_start_number))
        g2.add(Field("Invoice format", self.printer_mode))
        g2.add(Field("Currency symbol", self.currency_symbol))
        inv.body.addLayout(g2)
        inv.body.addWidget(self.invoice_preview)
        row.addWidget(inv, 1)

        tax = Card("Tax & alerts", icon_name="alert")
        self.gst_enabled = QCheckBox("Charge GST on bills")
        self.gst_hint = label("Turn off only if your pharmacy isn't GST-registered. New bills will show 0% GST.",
                              "caption", wrap=True)
        self.low_stock_threshold = QSpinBox(); self.low_stock_threshold.setRange(0, 100000); self.low_stock_threshold.setSuffix(" units")
        self.expiry_alert_days = QSpinBox(); self.expiry_alert_days.setRange(7, 365); self.expiry_alert_days.setSuffix(" days")
        tax.body.addWidget(self.gst_enabled)
        tax.body.addWidget(self.gst_hint)
        g3 = FormGrid(2)
        g3.add(Field("Default minimum stock", self.low_stock_threshold,
                     hint="Given to new medicines; change per medicine in Inventory"))
        g3.add(Field("Warn about expiry", self.expiry_alert_days, hint="How far ahead to flag expiring batches"))
        tax.body.addLayout(g3)
        row.addWidget(tax, 1)
        body.addLayout(row)

        from PySide6.QtWidgets import QDoubleSpinBox
        row2 = QHBoxLayout()
        row2.setSpacing(16)
        billing = Card("Billing & payments", icon_name="rupee")
        self.round_off = QCheckBox("Round bill totals to the nearest rupee")
        self.cashier_max_discount = QDoubleSpinBox(); self.cashier_max_discount.setRange(0, 100)
        self.cashier_max_discount.setDecimals(1); self.cashier_max_discount.setSuffix(" %")
        self.cashier_max_discount.setSpecialValueText("No limit")
        self.upi_id = QLineEdit(); self.upi_id.setPlaceholderText("e.g. mypharmacy@okhdfcbank")
        self.near_expiry_days = QSpinBox(); self.near_expiry_days.setRange(15, 365); self.near_expiry_days.setSuffix(" days")
        billing.body.addWidget(self.round_off)
        gb = FormGrid(2)
        gb.add(Field("Cashier discount limit", self.cashier_max_discount,
                     hint="Highest line discount a cashier can give. Admin and pharmacist aren't limited."))
        self.f_upi = gb.add(Field("UPI ID", self.upi_id, hint="Prints a scan-to-pay QR on invoices"))
        gb.add(Field("Near-expiry window", self.near_expiry_days, hint="Reports \u2192 Near expiry"))
        self.auto_lock_minutes = QSpinBox(); self.auto_lock_minutes.setRange(0, 240)
        self.auto_lock_minutes.setSuffix(" min"); self.auto_lock_minutes.setSpecialValueText("Never")
        gb.add(Field("Lock when idle for", self.auto_lock_minutes,
                     hint="The screen locks; an unsaved bill is kept. Unlock with the password."))
        billing.body.addLayout(gb)
        row2.addWidget(billing, 1)

        printing = Card("Printing", icon_name="printer")
        self.printer_name = QComboBox()
        self.auto_print = QCheckBox("Print the invoice automatically after saving a bill")
        gp = FormGrid(1)
        gp.add(Field("Invoice printer", self.printer_name,
                     hint="Choose a printer to print directly, without opening the PDF"))
        printing.body.addLayout(gp)
        printing.body.addWidget(self.auto_print)
        printing.body.addLayout(hbox(button("Print a test page", None, "printer", self._test_print, size="small"), None))
        row2.addWidget(printing, 1)
        body.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(16)
        loyalty = Card("Loyalty points", "Reward regular customers. Points are a payment option at billing.",
                       icon_name="gift")
        self.loyalty_enabled = QCheckBox("Give loyalty points to saved customers")
        self.loyalty_rupees_per_point = QDoubleSpinBox(); self.loyalty_rupees_per_point.setRange(1, 100000)
        self.loyalty_rupees_per_point.setDecimals(0); self.loyalty_rupees_per_point.setPrefix("\u20b9 ")
        self.loyalty_point_value = QDoubleSpinBox(); self.loyalty_point_value.setRange(0.01, 100)
        self.loyalty_point_value.setDecimals(2); self.loyalty_point_value.setPrefix("\u20b9 ")
        self.loyalty_min_redeem = QSpinBox(); self.loyalty_min_redeem.setRange(0, 100000); self.loyalty_min_redeem.setSuffix(" points")
        loyalty.body.addWidget(self.loyalty_enabled)
        gl = FormGrid(3)
        gl.add(Field("1 point for every", self.loyalty_rupees_per_point))
        gl.add(Field("1 point is worth", self.loyalty_point_value))
        gl.add(Field("Minimum to use", self.loyalty_min_redeem))
        loyalty.body.addLayout(gl)
        self.loyalty_example = label("", "caption", wrap=True)
        loyalty.body.addWidget(self.loyalty_example)
        for w in (self.loyalty_rupees_per_point, self.loyalty_point_value):
            w.valueChanged.connect(self._loyalty_example)
        row3.addWidget(loyalty, 2)

        lang = Card("Language", icon_name="globe")
        self.language = QComboBox()
        from utils.i18n import LANGUAGES
        for code, name in LANGUAGES.items():
            self.language.addItem(name, code)
        lang.body.addWidget(Field("Menus, sign-in and billing", self.language,
                                  hint="Applies after you sign out and back in. Invoices stay in English."))
        lang.body.addStretch()
        row3.addWidget(lang, 1)
        body.addLayout(row3)

        backup = Card("Backups", "Saving and restoring backups has its own screen.", icon_name="backup")
        backup.body.addLayout(hbox(button("Open Backup & restore", None, "backup", self._open_backup_page), None))
        body.addWidget(backup)
        body.addStretch()
        self.refresh()

    def handle_shortcut(self, name):
        if name == "save":
            self._save()

    def _update_preview(self):
        prefix = self.invoice_prefix.text().strip() or "INV"
        count = self.db.query_one("SELECT COUNT(*) AS c FROM sales")["c"]
        seq = self.invoice_start_number.value() + count
        self.invoice_preview.setText(f"Next invoice number will be about {prefix}-{seq:05d}")

    def refresh(self):
        s = self.db.get_settings()
        self.pharmacy_name.setText(s["pharmacy_name"] or "")
        self.gst_number.setText(s["gst_number"] or "")
        self.drug_license_number.setText(s["drug_license_number"] or "")
        self.owner_name.setText(s["owner_name"] or "")
        self.address.setText(s["address"] or "")
        self.phone.setText(s["phone"] or "")
        self.email.setText(s["email"] or "")
        self.invoice_prefix.setText(s["invoice_prefix"] or "INV")
        self.invoice_start_number.setValue(s["invoice_start_number"] or 1)
        idx = self.printer_mode.findData(s["printer_mode"] or "A4")
        self.printer_mode.setCurrentIndex(max(0, idx))
        self.gst_enabled.setChecked(bool(s["gst_enabled"]))
        self.currency_symbol.setText(s["currency_symbol"] or "₹")
        self.low_stock_threshold.setValue(s["low_stock_threshold"] if s["low_stock_threshold"] is not None else 20)
        self.expiry_alert_days.setValue(s["expiry_alert_days"] or 90)
        self.round_off.setChecked(bool(s["round_off"]))
        self.cashier_max_discount.setValue(float(s["cashier_max_discount"] or 0))
        self.upi_id.setText(s["upi_id"] or "")
        self.near_expiry_days.setValue(int(s["near_expiry_days"] or 90))
        self.auto_lock_minutes.setValue(int(s["auto_lock_minutes"] if s["auto_lock_minutes"] is not None else 15))
        from utils.printing import printer_names
        self.printer_name.clear()
        self.printer_name.addItem("None \u2014 open the PDF and print from there", "")
        for p in printer_names():
            self.printer_name.addItem(p, p)
        cur = s["printer_name"] or ""
        if cur and self.printer_name.findData(cur) < 0:
            self.printer_name.addItem(f"{cur} (not found)", cur)
        self.printer_name.setCurrentIndex(max(0, self.printer_name.findData(cur)))
        self.auto_print.setChecked(bool(s["auto_print"]))
        self.loyalty_enabled.setChecked(bool(s["loyalty_enabled"]))
        self.loyalty_rupees_per_point.setValue(float(s["loyalty_rupees_per_point"] or 100))
        self.loyalty_point_value.setValue(float(s["loyalty_point_value"] or 1))
        self.loyalty_min_redeem.setValue(int(s["loyalty_min_redeem"] or 0))
        self.language.setCurrentIndex(max(0, self.language.findData(s["language"] or "en")))
        self._loyalty_example()
        self._update_preview()

    def _loyalty_example(self):
        per, val = self.loyalty_rupees_per_point.value(), self.loyalty_point_value.value()
        self.loyalty_example.setText(f"Example: a \u20b91,000 bill earns {int(1000 // per)} points, worth "
                                     f"\u20b9{int(1000 // per) * val:,.2f} off a later bill "
                                     f"({100 * val / per:.1f}% back).")

    def _test_print(self):
        import tempfile
        from pathlib import Path as _P
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        from utils.printing import print_pdf
        printer = self.printer_name.currentData() or ""
        path = _P(tempfile.gettempdir()) / "pharmassist_test_page.pdf"
        c = canvas.Canvas(str(path), pagesize=A4)
        c.setFont("Helvetica-Bold", 18)
        c.drawString(72, 760, "PharmAssist test page")
        c.setFont("Helvetica", 11)
        c.drawString(72, 736, f"Printer: {printer or 'system default'}")
        c.drawString(72, 720, datetime.now().strftime("Printed %d %b %Y %I:%M %p"))
        c.save()
        ok, msg = print_pdf(path, printer, self, ask=not printer)
        (toast(self, msg) if ok else QMessageBox.information(self, "Test page not printed", msg))

    def _save(self):
        ok = True
        if not self.pharmacy_name.text().strip():
            self.f_name.set_error("Required")
            ok = False
        else:
            self.f_name.set_error(None)
        gst = self.gst_number.text().strip().upper()
        if gst and not GSTIN_RE.match(gst):
            self.f_gst.set_error("Doesn't look like a valid GSTIN (e.g. 33ABCDE1234F1Z5)")
            ok = False
        else:
            self.f_gst.set_error(None)
        upi = self.upi_id.text().strip()
        if upi and not re.match(r"^[A-Za-z0-9._-]{2,256}@[A-Za-z][A-Za-z0-9.-]{1,64}$", upi):
            self.f_upi.set_error("A UPI ID looks like name@bank")
            ok = False
        else:
            self.f_upi.set_error(None)
        email = self.email.text().strip()
        if email and "@" not in email:
            self.f_email.set_error("Check the email address")
            ok = False
        else:
            self.f_email.set_error(None)
        if not ok:
            toast(self, "Please fix the highlighted fields.", "error")
            return
        self.db.update_settings(
            pharmacy_name=self.pharmacy_name.text().strip(), gst_number=gst,
            drug_license_number=self.drug_license_number.text().strip(), owner_name=self.owner_name.text().strip(),
            address=self.address.text().strip(), phone=self.phone.text().strip(), email=email,
            invoice_prefix=self.invoice_prefix.text().strip() or "INV",
            invoice_start_number=self.invoice_start_number.value(), printer_mode=self.printer_mode.currentData(),
            gst_enabled=1 if self.gst_enabled.isChecked() else 0,
            currency_symbol=self.currency_symbol.text().strip() or "₹",
            low_stock_threshold=self.low_stock_threshold.value(), expiry_alert_days=self.expiry_alert_days.value(),
            round_off=1 if self.round_off.isChecked() else 0, cashier_max_discount=self.cashier_max_discount.value(),
            upi_id=upi, near_expiry_days=self.near_expiry_days.value(),
            auto_lock_minutes=self.auto_lock_minutes.value(),
            printer_name=self.printer_name.currentData() or "", auto_print=1 if self.auto_print.isChecked() else 0,
            loyalty_enabled=1 if self.loyalty_enabled.isChecked() else 0,
            loyalty_rupees_per_point=self.loyalty_rupees_per_point.value(),
            loyalty_point_value=self.loyalty_point_value.value(), loyalty_min_redeem=self.loyalty_min_redeem.value(),
            language=self.language.currentData() or "en",
        )
        set_currency_symbol(self.currency_symbol.text().strip() or "₹")
        self.db.log_activity(CurrentUser.id(), "SETTINGS_UPDATED", "Store settings changed")
        win = self.window()
        if hasattr(win, "setWindowTitle"):
            win.setWindowTitle(f"PharmAssist — {self.pharmacy_name.text().strip()}")
        toast(self, "Settings saved")

    def _open_backup_page(self):
        win = self.window()
        if hasattr(win, "go"):
            win.go("backup")

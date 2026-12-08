"""
setup_wizard.py - First-run setup (2.0, review item R7).

Shown to an admin after the first sign-in on a fresh install, so a new
store goes from install to first bill in minutes:
  1 Store details  2 Invoice & tax  3 Starting catalogue  4 Staff  5 Done
Every step can be skipped; "Skip setup" marks it done so it never nags.
"""
import re

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QStackedWidget, QWidget, QComboBox, QSpinBox, QCheckBox,
)
from PySide6.QtCore import Qt

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui.components import Field, FormGrid, Callout, label, button, toast

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
STEPS = ["Store", "Invoices & tax", "Catalogue", "Staff", "Done"]


class SetupWizard(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.db = Database()
        self.setWindowTitle("Set up PharmAssist")
        self.setMinimumSize(720, 560)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 20)
        root.setSpacing(14)
        root.addWidget(label("Let's set up your pharmacy", "h1"))
        root.addWidget(label("Five quick steps. You can change everything later in Settings.", "muted"))
        self.steps_bar = QHBoxLayout()
        self.step_labels = []
        for i, name in enumerate(STEPS):
            l = QLabel(f"{i + 1}  {name}")
            self.step_labels.append(l)
            self.steps_bar.addWidget(l)
        self.steps_bar.addStretch()
        root.addLayout(self.steps_bar)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        s = self.db.get_settings()

        # 1 store
        p1 = QWidget(); l1 = QVBoxLayout(p1); l1.setContentsMargins(0, 8, 0, 0)
        self.name = QLineEdit("" if (s["pharmacy_name"] or "") == "My Pharmacy" else (s["pharmacy_name"] or ""))
        self.owner = QLineEdit(s["owner_name"] or "")
        self.gstin = QLineEdit(s["gst_number"] or ""); self.gstin.setMaxLength(15)
        self.gstin.setPlaceholderText("e.g. 33ABCDE1234F1Z5")
        self.dl = QLineEdit(s["drug_license_number"] or "")
        self.address = QLineEdit(s["address"] or "")
        self.phone = QLineEdit(s["phone"] or "")
        g = FormGrid(2)
        self.f_name = g.add(Field("Pharmacy name", self.name, required=True), span=2)
        g.add(Field("Owner / pharmacist", self.owner))
        g.add(Field("Phone", self.phone))
        self.f_gstin = g.add(Field("GSTIN", self.gstin, hint="Leave blank if not GST-registered"))
        g.add(Field("Drug licence no.", self.dl))
        g.add(Field("Address", self.address), span=2)
        l1.addLayout(g); l1.addStretch()
        self.stack.addWidget(p1)

        # 2 invoices & tax
        p2 = QWidget(); l2 = QVBoxLayout(p2); l2.setContentsMargins(0, 8, 0, 0)
        self.prefix = QLineEdit(s["invoice_prefix"] or "INV"); self.prefix.setMaxLength(10)
        self.fmt = QComboBox(); self.fmt.addItem("A4 invoice", "A4"); self.fmt.addItem("Thermal receipt (80 mm)", "THERMAL")
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(s["printer_mode"] or "A4")))
        self.gst_on = QCheckBox("Charge GST on bills"); self.gst_on.setChecked(bool(s["gst_enabled"]))
        self.min_stock = QSpinBox(); self.min_stock.setRange(0, 100000); self.min_stock.setValue(s["low_stock_threshold"] or 20)
        self.expiry_days = QSpinBox(); self.expiry_days.setRange(7, 365); self.expiry_days.setValue(s["expiry_alert_days"] or 90)
        g2 = FormGrid(2)
        g2.add(Field("Invoice number prefix", self.prefix, hint="Bills will be numbered PREFIX-00001, -00002 …"))
        g2.add(Field("Invoice format", self.fmt, hint="Thermal for an 80 mm receipt printer"))
        g2.add(Field("Default minimum stock", self.min_stock, hint="Low-stock alert level for new medicines"))
        g2.add(Field("Warn about expiry (days ahead)", self.expiry_days))
        l2.addLayout(g2); l2.addWidget(self.gst_on); l2.addStretch()
        self.stack.addWidget(p2)

        # 3 catalogue
        p3 = QWidget(); l3 = QVBoxLayout(p3); l3.setContentsMargins(0, 8, 0, 0); l3.setSpacing(12)
        l3.addWidget(label("PharmAssist starts with an empty catalogue: no medicines, stock, customers or bills. "
                           "You add your own.", "muted", wrap=True))
        self.load_nlem = QCheckBox("Optional: load India's National List of Essential Medicines (384 generic names)")
        self.load_nlem.setChecked(False)  # opt-in only; a new install never ships with medicine data
        l3.addWidget(self.load_nlem)
        l3.addWidget(Callout("warning", None,
                             "Names only, no stock. Every entry starts as Schedule H (prescription required) as a cautious "
                             "placeholder — review schedules in Inventory before relying on them."))
        l3.addWidget(label("Your actual stock comes in through Purchases (enter the distributor's bill) or Stock Entry "
                           "→ Bulk import (the distributor's Excel sheet).", "muted", wrap=True))
        l3.addStretch()
        self.stack.addWidget(p3)

        # 4 staff
        p4 = QWidget(); l4 = QVBoxLayout(p4); l4.setContentsMargins(0, 8, 0, 0)
        l4.addWidget(label("Optional: create a login for your counter staff so every bill is traceable to a person.",
                           "muted", wrap=True))
        self.s_user = QLineEdit(); self.s_user.setPlaceholderText("e.g. priya")
        self.s_name = QLineEdit()
        self.s_pass = QLineEdit(); self.s_pass.setEchoMode(QLineEdit.Password); self.s_pass.setPlaceholderText("At least 6 characters")
        self.s_role = QComboBox(); self.s_role.addItem("Cashier", "cashier"); self.s_role.addItem("Stock operator", "stock_operator")
        g4 = FormGrid(2)
        self.f_suser = g4.add(Field("Username", self.s_user))
        g4.add(Field("Full name", self.s_name))
        self.f_spass = g4.add(Field("Temporary password", self.s_pass, hint="They'll choose their own at first login"))
        g4.add(Field("Role", self.s_role))
        l4.addLayout(g4); l4.addStretch()
        self.stack.addWidget(p4)

        # 5 done
        p5 = QWidget(); l5 = QVBoxLayout(p5); l5.setContentsMargins(0, 8, 0, 0); l5.setSpacing(10)
        l5.addWidget(label("You're ready to bill.", "h2"))
        self.done_text = label("", "muted", wrap=True)
        self.done_text.setTextFormat(Qt.RichText)
        l5.addWidget(self.done_text)
        l5.addStretch()
        self.stack.addWidget(p5)

        self.error = label("", "error", wrap=True)
        root.addWidget(self.error)
        nav = QHBoxLayout()
        self.skip_btn = button("Skip setup", "ghost", None, self._skip_all)
        self.back_btn = button("Back", None, None, self._back)
        self.next_btn = button("Next", "primary", None, self._next)
        nav.addWidget(self.skip_btn)
        nav.addStretch()
        nav.addWidget(self.back_btn)
        nav.addWidget(self.next_btn)
        root.addLayout(nav)
        self._show(0)

    def _show(self, i):
        self.stack.setCurrentIndex(i)
        for n, l in enumerate(self.step_labels):
            on = n == i
            l.setStyleSheet(f"padding: 5px 12px; border-radius: 12px; font-weight: {700 if on else 500};"
                            f" color: {'white' if on else (Colors.PRIMARY_DARK if n < i else Colors.TEXT_MUTED)};"
                            f" background: {Colors.PRIMARY if on else (Colors.PRIMARY_TINT if n < i else Colors.SURFACE_SUNKEN)};")
        self.back_btn.setVisible(0 < i < 4)
        self.skip_btn.setVisible(i < 4)
        self.next_btn.setText("Start billing" if i == 4 else ("Finish" if i == 3 else "Next"))
        self.error.setText("")

    def _back(self):
        self._show(max(0, self.stack.currentIndex() - 1))

    def _next(self):
        i = self.stack.currentIndex()
        try:
            if i == 0:
                self._save_store()
            elif i == 1:
                self._save_invoice()
            elif i == 2:
                self._apply_catalogue()
            elif i == 3:
                self._save_staff()
                self._finish_summary()
            elif i == 4:
                self._ensure_recovery_code()
                self.db.meta_set("setup_complete", "1")
                self.db.log_activity(CurrentUser.id(), "SETUP_COMPLETED", "First-run setup finished")
                self.accept()
                return
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self._show(i + 1)

    def _save_store(self):
        name = self.name.text().strip()
        if not name:
            self.f_name.set_error("Required — it's printed on every invoice")
            raise ValueError("Enter your pharmacy name.")
        self.f_name.set_error(None)
        gst = self.gstin.text().strip().upper()
        if gst and not GSTIN_RE.match(gst):
            self.f_gstin.set_error("Doesn't look like a valid GSTIN")
            raise ValueError("Check the GSTIN or leave it blank.")
        self.f_gstin.set_error(None)
        self.db.update_settings(pharmacy_name=name, owner_name=self.owner.text().strip(), gst_number=gst,
                                drug_license_number=self.dl.text().strip(), address=self.address.text().strip(),
                                phone=self.phone.text().strip())

    def _save_invoice(self):
        self.db.update_settings(invoice_prefix=self.prefix.text().strip() or "INV", printer_mode=self.fmt.currentData(),
                                gst_enabled=1 if self.gst_on.isChecked() else 0,
                                low_stock_threshold=self.min_stock.value(), expiry_alert_days=self.expiry_days.value())

    def _apply_catalogue(self):
        self.nlem_added = 0
        if self.load_nlem.isChecked():
            self.nlem_added = self.db.seed_nlem_medicines()

    def _save_staff(self):
        self.staff_added = None
        u = self.s_user.text().strip()
        if not u:
            return
        if not re.match(r"^[A-Za-z0-9._-]{3,30}$", u):
            self.f_suser.set_error("3–30 letters or numbers, no spaces")
            raise ValueError("Fix the username, or clear it to skip this step.")
        if len(self.s_pass.text()) < 6:
            self.f_spass.set_error("At least 6 characters")
            raise ValueError("The password needs at least 6 characters.")
        self.db.create_user(u, self.s_pass.text(), self.s_role.currentData(), self.s_name.text().strip(), True)
        self.staff_added = u

    def _finish_summary(self):
        bits = [f"Store details saved for <b>{self.name.text().strip()}</b>."]
        if getattr(self, "nlem_added", 0):
            bits.append(f"{self.nlem_added} medicines added to your catalogue.")
        if getattr(self, "staff_added", None):
            bits.append(f"Login created for <b>{self.staff_added}</b>.")
        bits.append("<br><b>Next:</b> enter your first distributor bill in <b>Purchases</b>, then press <b>F4</b> "
                    "to start billing. Press <b>F1</b> any time for keyboard shortcuts.")
        self.done_text.setText("<br>".join(bits))

    def _ensure_recovery_code(self):
        if not self.db.has_recovery_code():
            from ui.recovery import RecoveryCodeDialog
            RecoveryCodeDialog(self, self.db.create_recovery_code(CurrentUser.id())).exec()

    def _skip_all(self):
        self._ensure_recovery_code()
        self.db.meta_set("setup_complete", "1")
        self.reject()

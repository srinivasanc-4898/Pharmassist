"""
doctors_widget.py - Prescribing doctors (2.1).

Doctors are saved automatically from billing; their registration number is
filled into the Schedule H1 / X register for you. This screen lets you
correct details and see how many bills each doctor's prescriptions bring.
"""
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLineEdit, QDialog, QDialogButtonBox, QMessageBox

from db import Database
from ui.components import Page, Card, DataTable, SearchBox, Field, FormGrid, label, button, toast, RIGHT


class DoctorDialog(QDialog):
    def __init__(self, parent, db, doctor=None):
        super().__init__(parent)
        self.db = db
        self.doctor = doctor
        self.setWindowTitle("Edit doctor" if doctor else "Add doctor")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.addWidget(label(self.windowTitle(), "h2"))
        g = lambda k: (doctor[k] or "") if doctor else ""
        self.name, self.reg, self.clinic, self.phone = (QLineEdit(g("name")), QLineEdit(g("registration_no")),
                                                        QLineEdit(g("clinic")), QLineEdit(g("phone")))
        grid = FormGrid(2)
        grid.add(Field("Name", self.name, required=True), span=2)
        grid.add(Field("Registration no.", self.reg, hint="Goes into the H1 / X register"))
        grid.add(Field("Phone", self.phone))
        grid.add(Field("Clinic / hospital", self.clinic), span=2)
        lay.addLayout(grid)
        self.error = label("", "error", wrap=True)
        lay.addWidget(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self):
        try:
            if not self.doctor and self.db.find_doctor(self.name.text()):
                raise ValueError("This doctor is already in the list.")
            self.db.save_doctor(self.name.text(), self.reg.text(), self.clinic.text(), self.phone.text(),
                                self.doctor["id"] if self.doctor else None)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        except Exception:
            self.error.setText("Another doctor already has this name.")
            return
        self.accept()


class DoctorsWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        page = Page("Doctors", "Saved from billing automatically. Their registration numbers fill the H1 register.")
        page.add_action(button("Add doctor", None, "plus", self._add))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.search = SearchBox("Search name, registration no. or clinic   (F2)")
        self.search.textChanged.connect(lambda _t: self.refresh())
        page.body.addWidget(self.search)
        card = Card("Prescribing doctors", icon_name="doctor")
        self.table = DataTable(["Doctor", "Registration no.", "Clinic", "Phone", "Bills"], min_stretch=180,
                               empty_text="Doctors appear here when you type one at billing.")
        self.table.fit_columns({1: 150, 2: 200, 3: 120, 4: 80})
        self.table.activated_row.connect(lambda _r: self._edit())
        card.body.addWidget(self.table, 1)
        page.body.addWidget(card, 1)
        self.refresh()

    def handle_shortcut(self, name):
        if name == "search":
            self.search.setFocus()

    def refresh(self):
        self.rows = self.db.doctors(self.search.text())
        self.table.set_rows([[r["name"], r["registration_no"] or "", r["clinic"] or "", r["phone"] or "", str(r["bills"])]
                             for r in self.rows], keys=[r["id"] for r in self.rows], aligns={4: RIGHT},
                            sort_values=[{4: r["bills"]} for r in self.rows])

    def _add(self):
        if DoctorDialog(self, self.db).exec() == QDialog.Accepted:
            self.refresh()
            toast(self, "Doctor added")

    def _edit(self):
        key = self.table.selected_key()
        d = next((r for r in self.rows if r["id"] == key), None)
        if d and DoctorDialog(self, self.db, d).exec() == QDialog.Accepted:
            self.refresh()
            toast(self, "Doctor updated")

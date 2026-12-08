"""
inventory_widget.py - Every batch on hand, with status, filters and the
day-to-day corrections a pharmacy needs.

Added / fixed in this rework:
  - Edit medicine (name, schedule, GST, HSN, min stock, box, Discontinued).
    Other screens told users to "review the Schedule Type" and "mark as
    Discontinued in Inventory", but there was no way to do either.
  - Edit batch (prices, expiry, batch no.) and Adjust stock (count
    correction with a reason, logged as ADJUSTMENT). Stock Entry's hint
    pointed to an "Inventory > Add Stock" button that didn't exist.
  - The GST% column always showed "-"; it now shows the real rate.
  - Table cells looked editable but edits were silently thrown away; the
    table is now read-only and edits go through the dialogs.
  - Search also matches generic names, suppliers, box numbers and aliases.
  - Cashiers could recall and archive batches; those actions now require
    the stock-management permissions (admin / stock operator).
  - Expiry colouring follows Settings > Expiry alert days.
  - Recall history refreshes after a recall instead of only on restart.
"""
import csv
from datetime import datetime

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel, QComboBox, QMessageBox, QTabWidget,
    QDialog, QTextEdit, QDialogButtonBox, QDateEdit, QSpinBox, QDoubleSpinBox, QFileDialog,
)
from PySide6.QtCore import Qt, QDate, QTimer

from db import Database
from auth import CurrentUser
from ui.theme import Colors
from ui.components import (
    Page, Card, Field, FormGrid, DataTable, SearchBox, SegmentedControl, Badge, Callout, label, button,
    hbox, toast, confirm, fmt_money, fmt_number, fmt_date, fmt_datetime_local, RIGHT,
)

FILTERS = ["All", "Expiring soon", "Expired", "Recalled", "Empty"]
SCHEDULE_TONES = {"Schedule H": "warning", "Schedule H1": "danger", "Schedule X": "recalled",
                  "Schedule G": "info", "OTC": "success"}


class _FormDialog(QDialog):
    def __init__(self, parent, title, subtitle=None, width=520):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(width)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 20, 22, 18)
        self.lay.setSpacing(12)
        self.lay.addWidget(label(title, "h2"))
        if subtitle:
            self.lay.addWidget(label(subtitle, "muted", wrap=True))
        self.error = label("", "error", wrap=True)

    def finish(self, ok_text="Save"):
        self.lay.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok = buttons.button(QDialogButtonBox.Ok)
        ok.setText(ok_text)
        ok.setProperty("variant", "primary")
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)
        self.lay.addWidget(buttons)

    def _try_accept(self):
        try:
            self.apply()
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()

    def apply(self):
        pass


class MedicineDialog(_FormDialog):
    def __init__(self, parent, db, medicine_id):
        self.db = db
        self.medicine_id = medicine_id
        med = db.get_medicine(medicine_id)
        super().__init__(parent, "Edit medicine", "Changes apply to every batch of this medicine.", 600)
        self.name = QLineEdit(med["medicine_name"])
        self.generic = QLineEdit(med["generic_name"] or "")
        self.schedule = QComboBox(); self.schedule.addItems(Database.SCHEDULE_TYPES)
        self.schedule.setCurrentText(med["schedule_type"] or "OTC")
        self.gst = QComboBox(); self.gst.addItems(["0", "5", "12", "18", "28"]); self.gst.setEditable(True)
        self.gst.setCurrentText(f"{med['gst_rate'] or 0:g}")
        self.hsn = QLineEdit(med["hsn_code"] or "")
        self.barcode = QLineEdit(med["barcode"] or "")
        self.category = QLineEdit(med["category"] or "")
        self.min_stock = QSpinBox(); self.min_stock.setRange(0, 1_000_000); self.min_stock.setValue(med["minimum_stock"] or 0)
        self.box = QLineEdit(med["box_number"] or "")
        self.discount = QDoubleSpinBox(); self.discount.setRange(0, 100); self.discount.setSuffix(" %")
        self.discount.setValue(med["discount_allowed"] or 0)
        self.status = QComboBox(); self.status.addItems(["Active", "Discontinued"])
        self.status.setCurrentText(med["status"] or "Active")
        g = FormGrid(2)
        g.add(Field("Medicine name", self.name, required=True), span=2)
        g.add(Field("Generic / chemical name", self.generic))
        g.add(Field("Schedule", self.schedule, required=True,
                    hint="H, H1 and X need a prescription no."))
        g.add(Field("GST %", self.gst))
        g.add(Field("HSN code", self.hsn))
        g.add(Field("Barcode", self.barcode))
        g.add(Field("Category", self.category))
        g.add(Field("Minimum stock", self.min_stock, hint="Low-stock alert at or below this"))
        g.add(Field("Box / rack no.", self.box))
        g.add(Field("Default discount", self.discount, hint="Pre-filled on bills; editable per bill"))
        g.add(Field("Status", self.status, hint="Discontinued = hidden from billing"))
        self.lay.addLayout(g)
        self.finish("Save changes")

    def apply(self):
        try:
            gst = float(self.gst.currentText())
        except ValueError:
            raise ValueError("GST must be a number.")
        if not 0 <= gst <= 28:
            raise ValueError("GST must be between 0 and 28.")
        self.db.update_medicine(
            self.medicine_id, user_id=CurrentUser.id(),
            medicine_name=self.name.text(), generic_name=self.generic.text().strip(),
            schedule_type=self.schedule.currentText(), gst_rate=gst, hsn_code=self.hsn.text().strip(),
            barcode=self.barcode.text().strip(), category=self.category.text().strip(),
            minimum_stock=self.min_stock.value(), box_number=self.box.text().strip(),
            discount_allowed=self.discount.value(), status=self.status.currentText(),
        )


class BatchDialog(_FormDialog):
    def __init__(self, parent, db, batch_id):
        self.db = db
        self.batch_id = batch_id
        b = db.query_one("SELECT b.*, m.medicine_name FROM batches b JOIN medicines m ON m.id = b.medicine_id "
                         "WHERE b.id = ?", (batch_id,))
        super().__init__(parent, "Edit batch", f"{b['medicine_name']} · batch {b['batch_number'] or '-'}. "
                                               f"To change the quantity, use Adjust stock.", 560)

        def money(v):
            s = QDoubleSpinBox(); s.setRange(0, 1_000_000); s.setDecimals(2); s.setPrefix("₹ ")
            s.setButtonSymbols(QDoubleSpinBox.NoButtons); s.setAlignment(Qt.AlignRight); s.setValue(v or 0)
            return s

        self.batch_no = QLineEdit(b["batch_number"] or "")
        self.expiry = QDateEdit(calendarPopup=True); self.expiry.setDisplayFormat("dd MMM yyyy")
        self.expiry.setDate(QDate.fromString(b["expiry_date"], "yyyy-MM-dd"))
        self.mfg = QDateEdit(calendarPopup=True); self.mfg.setDisplayFormat("dd MMM yyyy")
        self.mfg.setMinimumDate(QDate(2000, 1, 1)); self.mfg.setSpecialValueText("Not set")
        d = QDate.fromString(b["manufacture_date"] or "", "yyyy-MM-dd")
        self.mfg.setDate(d if d.isValid() else QDate(2000, 1, 1))
        self.manufacturer = QLineEdit(b["manufacturer"] or "")
        self.supplier = QLineEdit(b["supplier"] or "")
        self.pp = money(b["purchase_price"]); self.mrp = money(b["mrp"]); self.sp = money(b["selling_price"])
        g = FormGrid(3)
        g.add(Field("Batch no.", self.batch_no, required=True))
        g.add(Field("Expiry date", self.expiry, required=True))
        g.add(Field("Manufacture date", self.mfg))
        g.add(Field("Manufacturer", self.manufacturer), span=2)
        g.add(Field("Supplier", self.supplier))
        g.add(Field("Purchase price", self.pp))
        g.add(Field("MRP", self.mrp))
        g.add(Field("Selling price", self.sp))
        self.lay.addLayout(g)
        self.finish("Save changes")

    def apply(self):
        if not self.batch_no.text().strip():
            raise ValueError("Batch number is required.")
        mfg = self.mfg.date()
        self.db.update_batch(
            self.batch_id, user_id=CurrentUser.id(),
            batch_number=self.batch_no.text().strip(),
            expiry_date=self.expiry.date().toString("yyyy-MM-dd"),
            manufacture_date=None if mfg == QDate(2000, 1, 1) else mfg.toString("yyyy-MM-dd"),
            manufacturer=self.manufacturer.text().strip(), supplier=self.supplier.text().strip(),
            purchase_price=self.pp.value(), mrp=self.mrp.value(), selling_price=self.sp.value(),
        )


class AdjustStockDialog(_FormDialog):
    REASONS = ["Physical count correction", "Damaged / broken", "Lost or stolen",
               "Expired — disposed", "Returned to supplier", "Other"]

    def __init__(self, parent, db, batch_id):
        self.db = db
        self.batch_id = batch_id
        b = db.query_one("SELECT b.*, m.medicine_name FROM batches b JOIN medicines m ON m.id = b.medicine_id "
                         "WHERE b.id = ?", (batch_id,))
        super().__init__(parent, "Adjust stock",
                         f"{b['medicine_name']} · batch {b['batch_number'] or '-'} · "
                         f"currently {b['quantity']} unit(s). The change is recorded in the stock log.", 460)
        self.current = b["quantity"]
        self.new_qty = QSpinBox(); self.new_qty.setRange(0, 1_000_000); self.new_qty.setValue(self.current)
        self.new_qty.setAlignment(Qt.AlignRight)
        self.reason = QComboBox(); self.reason.addItems(self.REASONS)
        self.note = QLineEdit(); self.note.setPlaceholderText("Optional note")
        self.delta_label = label("", "caption")
        self.new_qty.valueChanged.connect(self._update_delta)
        g = FormGrid(2)
        g.add(Field("Correct quantity on shelf", self.new_qty, required=True))
        g.add(Field("Reason", self.reason, required=True))
        g.add(Field("Note", self.note), span=2)
        self.lay.addLayout(g)
        self.lay.addWidget(self.delta_label)
        self._update_delta()
        self.finish("Save adjustment")
        self.new_qty.setFocus()
        self.new_qty.selectAll()

    def _update_delta(self):
        d = self.new_qty.value() - self.current
        self.delta_label.setText("No change" if d == 0 else f"{'+' if d > 0 else ''}{d} unit(s)")

    def apply(self):
        if self.new_qty.value() == self.current:
            raise ValueError("The quantity hasn't changed.")
        reason = self.reason.currentText()
        if self.note.text().strip():
            reason += f" — {self.note.text().strip()}"
        self.db.set_batch_quantity(self.batch_id, self.new_qty.value(), reason, CurrentUser.id())


class RecallDialog(_FormDialog):
    def __init__(self, parent, title, subtitle):
        super().__init__(parent, title, subtitle, 480)
        self.reason_input = QLineEdit()
        self.reason_input.setPlaceholderText("e.g. Manufacturer recall notice — contamination")
        self.notes_input = QTextEdit()
        self.notes_input.setPlaceholderText("Optional: notice reference, date, instructions")
        self.notes_input.setFixedHeight(80)
        g = FormGrid(1)
        g.add(Field("Reason", self.reason_input, required=True))
        g.add(Field("Notes", self.notes_input))
        self.lay.addLayout(g)
        self.finish("Recall")

    def apply(self):
        if not self.reason_input.text().strip():
            raise ValueError("A recall reason is required.")

    def get_values(self):
        return self.reason_input.text().strip(), self.notes_input.toPlainText().strip()


class InventoryWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.db = Database()
        self.can_manage = CurrentUser.can("manage_inventory")
        self.can_recall = CurrentUser.can("recall_batch")
        self._rows = []

        page = Page("Inventory", "Every batch you hold, earliest expiry first.")
        page.add_action(button("Export CSV", None, "download", self._export_csv))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_stock_tab(), "Stock")
        self.tabs.addTab(self._build_recall_history_tab(), "Recall history")
        self.tabs.currentChanged.connect(lambda i: self._refresh_recall_history() if i == 1 else None)
        page.body.addWidget(self.tabs, 1)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self.refresh)
        self.refresh()

    def on_shown(self):
        self.search_input.setFocus()

    def apply_nav(self, filter=None, **_):
        if filter:
            self.tabs.setCurrentIndex(0)
            self.filter.set_value(filter)
            self.refresh()

    def handle_shortcut(self, name):
        if name == "search":
            self.search_input.setFocus()
            self.search_input.selectAll()
        elif name == "escape" and self.search_input.text():
            self.search_input.clear()

    # ------------------------------------------------------------ stock tab
    def _build_stock_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.search_input = SearchBox("Search medicine, generic, batch, supplier, box or other name   (F2)")
        self.search_input.textChanged.connect(lambda _t: self._search_timer.start())
        top.addWidget(self.search_input, 1)
        self.filter = SegmentedControl(FILTERS, "All")
        self.filter.changed.connect(lambda _v: self.refresh())
        top.addWidget(self.filter)
        lay.addLayout(top)

        self.summary_label = label("", "caption")
        lay.addWidget(self.summary_label)

        self.table = DataTable(
            ["Medicine", "Batch", "Expiry", "Status", "Qty", "MRP", "Selling", "Purchase", "GST %",
             "Schedule", "Box", "Supplier"],
            stretch_col=0, empty_text="No batches match. Add stock in Stock Entry.", min_stretch=220)
        self.table.fit_columns({1: 92, 2: 104, 3: 124, 4: 58, 5: 78, 6: 78, 7: 80, 8: 58, 9: 104, 10: 62, 11: 150})
        self.table.activated_row.connect(lambda _r: self._edit_batch() if self.can_manage else None)
        self.table.itemSelectionChanged.connect(self._update_actions)
        lay.addWidget(self.table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_edit_med = button("Edit medicine", None, "edit", self._edit_medicine)
        self.btn_edit_batch = button("Edit batch", None, "edit", self._edit_batch, shortcut_hint="Enter")
        self.btn_adjust = button("Adjust stock", None, "box", self._adjust_stock)
        self.btn_archive = button("Archive", None, "folder", self.archive_selected,
                                  tooltip="Hide an expired or empty batch from stock lists")
        self.btn_recall = button("Recall batch", "danger", "alert", self.recall_selected_batch)
        self.btn_recall_all = button("Recall all batches", "danger", None, self.recall_all_for_medicine)
        for b in (self.btn_edit_med, self.btn_edit_batch, self.btn_adjust, self.btn_archive):
            b.setVisible(self.can_manage)
            actions.addWidget(b)
        actions.addStretch()
        for b in (self.btn_recall, self.btn_recall_all):
            b.setVisible(self.can_recall)
            actions.addWidget(b)
        if not self.can_manage:
            actions.insertWidget(0, label("View only — ask an admin or stock operator to make changes.", "caption"))
        lay.addLayout(actions)
        self._update_actions()
        return w

    def _status_for(self, r, days_left, alert_days):
        if r["recalled"]:
            return "Recalled", "recalled"
        if days_left < 0:
            return "Expired", "danger"
        if r["quantity"] <= 0:
            return "Empty", "neutral"
        if days_left <= 30:
            return f"Expires in {days_left}d", "danger"
        if days_left <= alert_days:
            return f"Expires in {days_left}d", "warning"
        return "OK", "success"

    def refresh(self):
        alert_days = int(self.db.setting("expiry_alert_days", 90) or 90)
        rows = self.db.inventory_rows(self.search_input.text())
        today = datetime.now().date()
        filt = self.filter.value()
        display, keys, statuses, sorts, colors = [], [], [], [], []
        counts = {"expiring": 0, "expired": 0, "recalled": 0}
        self._rows = []
        for r in rows:
            try:
                d = (datetime.strptime(r["expiry_date"], "%Y-%m-%d").date() - today).days
            except (TypeError, ValueError):
                d = 99999
            text, tone = self._status_for(r, d, alert_days)
            if r["recalled"]:
                counts["recalled"] += 1
            elif d < 0 and r["quantity"] > 0:
                counts["expired"] += 1
            elif 0 <= d <= alert_days and r["quantity"] > 0:
                counts["expiring"] += 1
            if filt == "Expiring soon" and not (0 <= d <= alert_days and not r["recalled"] and r["quantity"] > 0):
                continue
            if filt == "Expired" and not d < 0:
                continue
            if filt == "Recalled" and not r["recalled"]:
                continue
            if filt == "Empty" and r["quantity"] > 0:
                continue
            name = r["medicine_name"]
            if r["medicine_status"] == "Discontinued":
                name += "  (discontinued)"
            schedule = r["schedule_type"] or "OTC"
            display.append([name, r["batch_number"] or "-", fmt_date(r["expiry_date"]), text, str(r["quantity"]),
                            fmt_number(r["mrp"]), fmt_number(r["selling_price"]), fmt_number(r["purchase_price"]),
                            f"{r['gst_rate'] or 0:g}", schedule, r["box_number"] or "-", r["supplier"] or "-"])
            keys.append(r["id"])
            statuses.append({3: tone, 9: SCHEDULE_TONES.get(schedule, "neutral")})
            sorts.append({2: r["expiry_date"] or "", 3: d, 4: r["quantity"], 5: r["mrp"] or 0,
                          6: r["selling_price"] or 0, 7: r["purchase_price"] or 0, 8: r["gst_rate"] or 0})
            colors.append({0: Colors.TEXT_MUTED} if r["medicine_status"] == "Discontinued" else {})
            self._rows.append(r)
        self.table.set_rows(display, keys=keys, statuses=statuses, sort_values=sorts, colors=colors,
                            aligns={4: RIGHT, 5: RIGHT, 6: RIGHT, 7: RIGHT, 8: RIGHT})
        self.summary_label.setText(
            f"{len(display)} batch(es) shown  ·  {counts['expiring']} expiring within {alert_days} days  "
            f"·  {counts['expired']} expired with stock  ·  {counts['recalled']} recalled")
        self._update_actions()

    def _selected_batch(self):
        bid = self.table.selected_key()
        if bid is None:
            return None
        return self.db.query_one("SELECT * FROM batches WHERE id = ?", (bid,))

    def _update_actions(self):
        b = self._selected_batch() if hasattr(self, "table") else None
        has = b is not None
        for btn in (self.btn_edit_med, self.btn_edit_batch, self.btn_adjust, self.btn_recall_all):
            btn.setEnabled(has)
        today = datetime.now().strftime("%Y-%m-%d")
        self.btn_archive.setEnabled(has and (b["expiry_date"] < today or b["quantity"] <= 0))
        self.btn_recall.setEnabled(has and not b["recalled"])

    def _need_selection(self):
        b = self._selected_batch()
        if b is None:
            toast(self, "Select a batch in the table first.", "warning")
        return b

    def _edit_medicine(self):
        b = self._need_selection()
        if b and MedicineDialog(self, self.db, b["medicine_id"]).exec() == QDialog.Accepted:
            toast(self, "Medicine updated")
            self.refresh()

    def _edit_batch(self):
        b = self._need_selection()
        if b and BatchDialog(self, self.db, b["id"]).exec() == QDialog.Accepted:
            toast(self, "Batch updated")
            self.refresh()

    def _adjust_stock(self):
        b = self._need_selection()
        if b and AdjustStockDialog(self, self.db, b["id"]).exec() == QDialog.Accepted:
            toast(self, "Stock adjusted and logged")
            self.refresh()

    def archive_selected(self):
        b = self._need_selection()
        if not b:
            return
        today = datetime.now().strftime("%Y-%m-%d")
        if b["expiry_date"] >= today and b["quantity"] > 0:
            QMessageBox.warning(self, "Can't archive", "Only expired or empty batches can be archived.")
            return
        extra = f"\n\n{b['quantity']} unit(s) are still recorded — dispose of them first." if b["quantity"] else ""
        if not confirm(self, "Archive batch?", f"Hide batch {b['batch_number'] or '-'} from stock lists?{extra}",
                       ok_text="Archive"):
            return
        self.db.execute("UPDATE batches SET archived = 1 WHERE id = ?", (b["id"],))
        self.db.log_activity(CurrentUser.id(), "BATCH_ARCHIVED", f"batch_id={b['id']}")
        toast(self, "Batch archived")
        self.refresh()

    def recall_selected_batch(self):
        b = self._need_selection()
        if not b:
            return
        med = self.db.get_medicine(b["medicine_id"])
        dlg = RecallDialog(self, "Recall batch",
                           f"{med['medicine_name']} · batch {b['batch_number'] or '-'} will be blocked from billing.")
        if dlg.exec() != QDialog.Accepted:
            return
        reason, notes = dlg.get_values()
        self.db.create_recall(b["medicine_id"], b["id"], reason, notes, CurrentUser.id())
        toast(self, "Batch recalled — it can no longer be billed", "warning")
        self.refresh()

    def recall_all_for_medicine(self):
        b = self._need_selection()
        if not b:
            return
        med = self.db.get_medicine(b["medicine_id"])
        dlg = RecallDialog(self, "Recall all batches",
                           f"Every current batch of {med['medicine_name']} will be blocked from billing.")
        if dlg.exec() != QDialog.Accepted:
            return
        reason, notes = dlg.get_values()
        self.db.create_recall(b["medicine_id"], None, reason, notes, CurrentUser.id())
        toast(self, f"All batches of {med['medicine_name']} recalled", "warning")
        self.refresh()

    def _export_csv(self):
        if not self._rows:
            toast(self, "Nothing to export with the current filter.", "warning")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export inventory", "inventory.csv", "CSV Files (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["Medicine", "Generic", "Batch", "Expiry", "Qty", "MRP", "Selling", "Purchase", "GST %",
                        "Schedule", "Box", "Supplier", "Recalled"])
            for r in self._rows:
                w.writerow([r["medicine_name"], r["generic_name"] or "", r["batch_number"] or "", r["expiry_date"],
                            r["quantity"], r["mrp"], r["selling_price"], r["purchase_price"], r["gst_rate"],
                            r["schedule_type"], r["box_number"] or "", r["supplier"] or "",
                            "Yes" if r["recalled"] else ""])
        toast(self, f"Exported {len(self._rows)} row(s)")

    # ------------------------------------------------------------ recalls
    def _build_recall_history_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 14, 0, 0)
        self.recall_history_table = DataTable(["Date", "Medicine", "Batch", "Reason", "Notes"], stretch_col=3,
                                              empty_text="No recalls recorded.")
        self.recall_history_table.fit_columns({0: 170, 1: 220, 2: 120, 4: 240})
        lay.addWidget(self.recall_history_table)
        self._refresh_recall_history()
        return w

    def _refresh_recall_history(self):
        rows = self.db.recalls_report()
        self.recall_history_table.set_rows([
            [fmt_datetime_local(r["created_at"]), r["medicine_name"], r["batch_number"] or "All batches",
             r["reason"], r["notes"] or "-"] for r in rows
        ], sort_values=[{0: r["created_at"]} for r in rows])

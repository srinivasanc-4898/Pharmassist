"""
selftest.py - End-to-end check of a built PharmAssist (source or .exe).

    PharmAssist.exe --self-test [--report path\\to\\report.json]

Runs against a throwaway data folder (never the real database): creates the
schema, enters stock and a purchase invoice, opens every screen as an admin,
bills a sale (including the invoice PDF), takes and restores a backup, and
checks bundled assets. Exit code 0 = all passed. Used by the Windows build
pipeline (.github/workflows/build-windows.yml) and useful after installing
on a new PC.
"""
import json
import os
import sys
import tempfile
import time
import traceback
from datetime import date, timedelta


def run_self_test(report_path=None):
    import db as _db_probe
    tmp = (os.environ.get("PHARMASSIST_DATA_DIR") or os.environ.get("MEDBILL_DATA_DIR")
           or tempfile.mkdtemp(prefix="pharmassist_selftest_"))
    os.environ["PHARMASSIST_DATA_DIR"] = tmp
    if not str(_db_probe.DB_PATH).startswith(tmp):
        # db was imported before the throwaway folder was chosen: refuse rather
        # than write test data into a real pharmacy database.
        print(f"self-test refused: database path {_db_probe.DB_PATH} is not a test folder")
        return 2
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    results, started = [], time.time()

    def check(name, fn):
        try:
            detail = fn()
            results.append({"check": name, "ok": True, "detail": detail or ""})
        except Exception as exc:  # record and continue: one report shows every failure
            results.append({"check": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}",
                            "trace": traceback.format_exc()[-1500:]})

    from PySide6.QtWidgets import QApplication, QMessageBox
    popups = []
    for kind in ("information", "warning", "critical"):  # never block on a dialog
        setattr(QMessageBox, kind, staticmethod(lambda *a, k=kind, **kw: popups.append((k, a[1] if len(a) > 1 else ""))
                                                or QMessageBox.Ok))
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    from ui.theme import global_stylesheet, ASSETS_UI
    app.setStyleSheet(global_stylesheet())

    import db as dbmod
    from db import Database
    from auth import CurrentUser
    future = (date.today() + timedelta(days=400)).isoformat()
    state = {}

    def t_paths():
        assert str(dbmod.DB_PATH).startswith(tmp), f"data dir not isolated: {dbmod.DB_PATH}"
        missing = [n for n in ("chevron_down.svg", "chevron_up.svg", "check_white.svg")
                   if not os.path.exists(os.path.join(ASSETS_UI, n))]
        assert not missing, f"missing assets: {missing}"
        return f"data={tmp}"

    def t_db():
        d = Database()
        empty = {t: d.query_one(f"SELECT COUNT(*) AS c FROM {t}")["c"] for t in ("medicines", "sales", "customers")}
        assert not any(empty.values()), f"new install is not empty: {empty}"
        d.execute("UPDATE users SET must_change_password = 0")
        d.meta_set("setup_complete", "1")
        CurrentUser.set(d.query_one("SELECT * FROM users WHERE username = 'admin'"))
        state["db"] = d
        return f"empty new install, schema ok, version {Database.APP_VERSION}"

    def t_stock():
        d = state["db"]
        d.add_stock_entry(medicine_name="SelfTest Paracetamol", generic_name="Paracetamol 650", quantity=20,
                          expiry_date=future, mrp=30, batch_number="ST1")
        sid = d.save_supplier("SelfTest Distributor")
        r = d.record_purchase_invoice(supplier_id=sid, invoice_number="ST-1", invoice_date=date.today().isoformat(),
                                      lines=[dict(medicine_name="SelfTest Paracetamol", batch_number="ST2",
                                                  expiry_date=future, quantity=10, purchase_price=20, mrp=30,
                                                  gst_rate=12)])
        assert r["total"] == 224.0, r
        return "stock entry + purchase invoice"

    def t_nlem():
        n = state["db"].seed_nlem_medicines()
        assert n > 300, n
        return f"{n} NLEM medicines"

    def t_icons():
        from ui import icons
        pm = icons.pixmap("billing", "#0F766E", 18)
        assert not pm.isNull()
        return "SVG icons render"

    def t_screens():
        from ui.main_window import MainWindow
        w = MainWindow(on_logout=lambda: None)
        w.show()
        for key in list(w.page_order):
            w.go(key)
            app.processEvents()
        state["win"] = w
        return f"{len(w.page_order)} screens: " + ", ".join(w.page_order)

    def t_sale():
        w = state["win"]
        bw = w.pages["billing"]
        w.go("billing")
        med = state["db"].find_medicine_by_name("SelfTest Paracetamol")
        assert bw.add_medicine(med["id"], 3)
        bw.checkout()
        sale = state["db"].query_one("SELECT * FROM sales ORDER BY id DESC LIMIT 1")
        assert sale is not None, f"sale not saved; popups={popups[-3:]}"
        assert bw.last_invoice_path and os.path.exists(bw.last_invoice_path), "invoice PDF not created"
        return f"{sale['invoice_number']} {sale['grand_total']:.2f}, PDF ok"

    def t_v21():
        d = state["db"]
        d.update_settings(upi_id="selftest@upi", loyalty_enabled=1)
        sale = d.query_one("SELECT * FROM sales ORDER BY id DESC LIMIT 1")
        from ui.bill_tools import export_invoice
        path, err = export_invoice(d, sale["id"], os.path.join(tmp, "reprint"))
        assert path and not err, err
        from utils.accountant_export import export_accountant_workbook
        x = export_accountant_workbook(d, date.today().isoformat(), date.today().isoformat(),
                                       os.path.join(tmp, "accountant.xlsx"))
        assert os.path.getsize(x) > 4000
        from utils.printing import printer_names
        from PySide6.QtPdf import QPdfDocument                       # direct printing needs QtPdf in the build
        doc = QPdfDocument(None)
        doc.load(str(path))
        assert doc.pageCount() >= 1, "QtPdf couldn't read the invoice"
        from utils.i18n import set_language, tr
        set_language("ta"); ok_ta = tr("Billing") != "Billing"; set_language("en")
        assert ok_ta
        code = d.create_recovery_code()
        assert len(code) == 14
        return f"reprint+UPI QR, accountant workbook, QtPdf ok ({len(printer_names())} printers), Tamil, recovery code"

    def t_v22():
        d = state["db"]
        t = date.today().isoformat()
        p = d.profit_report(t, t)
        assert p and p[0]["sales"] > 0, "no profit row for today's test sale"
        ok, detail = d.integrity_ok()
        assert ok, detail
        d.purchase_order_lines()
        from utils.backup import mirror_backup, set_mirror_dir
        m = os.path.join(tmp, "second_copy")
        os.makedirs(m, exist_ok=True)
        set_mirror_dir(d, m)
        mirror_backup(d)
        set_mirror_dir(d, "")
        assert any(f.endswith(".pab") for f in os.listdir(m))
        return f"profit {p[0]['profit']:.2f} on {p[0]['sales']:.2f}, database check ok, second copy saved"

    def t_backup():
        from utils.backup import create_backup, export_backup, inspect_backup, restore_from_file
        d = state["db"]
        create_backup()                                   # automatic backup still works
        f = os.path.join(tmp, "usb", "selftest.pab")      # a backup file saved "to a USB drive"
        info = export_backup(f, d)
        assert info["medicines"] > 0 and inspect_backup(f)["bills"] >= 1
        d.add_stock_entry(medicine_name="After Backup", quantity=1, expiry_date=future, mrp=10, batch_number="X")
        d.close()
        restore_from_file(f)
        Database.reset_singleton()
        d2 = Database()
        assert d2.find_medicine_by_name("After Backup") is None
        assert d2.find_medicine_by_name("SelfTest Paracetamol") is not None
        return "backup file saved, checked and restored"

    for name, fn in (("paths & assets", t_paths), ("database", t_db), ("stock & purchases", t_stock),
                     ("NLEM catalogue", t_nlem), ("icons", t_icons), ("all screens", t_screens),
                     ("billing sale", t_sale), ("2.1 features", t_v21), ("2.2 features", t_v22),
                     ("backup/restore", t_backup)):
        check(name, fn)

    if "win" in state:
        state["win"]._closing_for_logout = True
        state["win"].close()
    ok = all(r["ok"] for r in results)
    report = {"ok": ok, "version": Database.APP_VERSION, "python": sys.version.split()[0],
              "frozen": bool(getattr(sys, "frozen", False)), "platform": sys.platform,
              "seconds": round(time.time() - started, 1), "results": results}
    text = json.dumps(report, indent=2)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(text)
    try:
        print(text)
    except Exception:
        pass  # windowed .exe has no console
    return 0 if ok else 1

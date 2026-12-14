# PharmAssist — Pharmacy Billing & Inventory Software

A working core application: login/roles, live dashboard, GST billing with
FIFO batch selection, stock entry, inventory with expiry alerts, and
sales/stock/GST reports — built in Python (PySide6 + SQLite + ReportLab),
packaged to a Windows `.exe` via PyInstaller.

## PharmAssist 2.2

2.2 comes from a full assessment with a year of a busy pharmacy's data: the
Customers screen (46 s) and refill check (1.9 s) are now instant, and it adds a
**Profit** report, an **automatic second backup copy** (USB / cloud folder), a
damaged-database check at startup, a **lock screen** that keeps an unsaved bill
(instead of signing out), **purchase orders on WhatsApp** from the reorder list
and MRP-change alerts. See [docs/RELEASE_NOTES_2.1.md](docs/RELEASE_NOTES_2.1.md).
219 automated tests pass.

## PharmAssist 2.1 (formerly MedBill Pro)

2.1 renames the product, fixes the taskbar icon, and adds: admin password
recovery code, **Find bill (F9)** to reprint/share any bill, cancel a wrong
purchase invoice, round-off to the rupee, single-copy lock, GST-by-HSN net of
returns, a cashier discount limit, direct printing with a UPI pay QR on
invoices, **refill reminders** with WhatsApp, an **Excel workbook for the
accountant** (B2B, B2CS, HSN, documents), a near-expiry report, Tamil and Hindi
menus/billing, saved doctors and prescription photos, and loyalty points with
customer credit limits. See [docs/RELEASE_NOTES_2.1.md](docs/RELEASE_NOTES_2.1.md).
194 automated tests pass.

## PharmAssist 2.0

2.0 adds what a pharmacy needs beyond the counter: **Purchases** (supplier
invoices with free units, input GST and duplicate protection), **Return
expired stock to supplier**, **Customers & credit** (collect payments,
statements), a faster counter (**barcode scan, same-salt substitutes,
hold/resume bills, WhatsApp bills**), **Day-end closing**, a **GST summary**
for GSTR-3B, a **first-run setup wizard**, an **Activity log** and **backup
restore**. See [docs/RELEASE_NOTES_2.0.md](docs/RELEASE_NOTES_2.0.md).
152 automated tests pass.

## Latest release: desktop UI/UX rework + full bug-fix pass

Every desktop screen has been redesigned (grouped sidebar with icons, a
keyboard-first billing screen, step-by-step stock entry, clickable dashboard,
edit and adjust tools in Inventory), and the bugs from a full audit are fixed.
Among them: Ctrl+S on Stock Entry ran the billing checkout, typed names
created duplicate medicines, admins couldn't see Inventory, scheduled backups
never started, credit sales were saved as paid, CGST+SGST didn't add up, and
the mobile API server crashed after its first requests. The full list, design
notes and upgrade notes are in **[docs/UI_UX_REWORK.md](docs/UI_UX_REWORK.md)**.
133 automated tests pass.

## Recently added: government medicine list, Amazon-style search, and fixes

- **National List of Essential Medicines (NLEM 2022) built in**: all 384
  medicines from India's official essential medicines list (Ministry of
  Health & Family Welfare, September 2022) are now available as a
  one-click starting catalog — Stock Entry > "Load Government Medicine
  List". Source: `utils/nlem_2022.py`, transcribed and cross-checked
  against the official CDSCO document
  (cdsco.gov.in/opencms/resources/UploadCDSCOWeb/2018/UploadConsumer/nlem2022.pdf),
  384/384 verified matched with zero duplicates. **Read the caveats in
  that file before relying on it**: NLEM spans all healthcare levels (not
  just retail — it includes hospital-only items like anaesthetics and
  chemotherapy agents you likely don't stock), lists generic names only
  (no starting stock, no brands — register those via Stock Entry's Other
  Names panel as you go), and every entry defaults to `Schedule H`
  (prescription required) as a **deliberately conservative placeholder**,
  not an official classification — NLEM and India's Schedule H/H1/X
  system (Drugs and Cosmetics Rules 1945) are separate government
  classifications, and you should review/correct the Schedule Type per
  medicine before billing. Seeding is idempotent — safe to run again,
  never duplicates or overwrites medicines you've already added under the
  same name.
- **Amazon/Flipkart-style search, confirmed working end-to-end**: typing
  any substring (not just a prefix) anywhere in a medicine's name, generic
  name, category, alias, or batch number surfaces it immediately — e.g.
  typing "cet" finds "Cetirizine" *and* "Acetazolamide" (substring
  match, not prefix-only). Category is now a searchable field too. New
  medicines you add (via Stock Entry, Bulk Import, or the API) join the
  searchable pool permanently and immediately, right alongside the NLEM
  base list — verified with a dedicated test (`test_nlem_seed.py`).
- **Fixed a real bug in `search_medicines()`**: one positional `?`
  parameter was silently receiving the wrong value (barcode search got an
  unwrapped exact-match string instead of a wildcarded pattern, so
  partial barcode search silently degraded to exact-match-only). Rewrote
  the query with **named** parameters specifically so this class of bug
  can't recur.
- **Finished the Bulk Excel Import feature** (previously a stub): now
  actually parses a distributor/vendor `.xlsx` stock list
  (`utils/bulk_import.py`), validates every row with a clear reason if
  something's wrong, previews before committing, handles multiple date
  formats including `DD-MM-YYYY` (common in Indian vendor sheets), and
  matches existing medicines by name so re-importing an updated vendor
  list tops up stock instead of creating duplicates.
- **Fixed window sizing**: the desktop app no longer opens larger than
  the actual screen on smaller displays — both windows now size
  themselves against `screen().availableGeometry()` and center properly,
  with a sane minimum size (980×620) so the layout never breaks.

## Recently added (ready for the client-server migration)

- **Smart medicine search (brand ↔ generic ↔ alias)**: a new
  `medicine_aliases` table lets one stock record be found under any name
  it's known by — its own name, its generic/chemical name (`generic_name`
  field), or any registered brand/alt-spelling alias. `db.search_medicines()`
  is the single search function used by both Billing and Stock Entry, so
  typing "Para" surfaces every Paracetamol form you stock (syrup/tablet,
  any strength), and typing a brand like "Dolo" or "Crocin" resolves to the
  same underlying record as searching "Paracetamol" would. Stock Entry has
  a live search-as-you-type box plus an "Other Names for This Medicine"
  panel to register new aliases in seconds whenever a customer asks for
  something under a name you haven't seen before — no need to duplicate
  the stock record.
  **Important caveat on medicine data**: `sample_data.py`'s
  `COMMON_MEDICINES` list is a small, illustrative starter set of
  well-known OTC brand↔generic pairs — it is NOT an exhaustive or verified
  pharmacy database, and there's no single authoritative public list of
  Indian brand names to draw from (India's official NLEM 2022 list covers
  384 *generic* names only, not brands — see cdsco.gov.in). For your real
  catalog, the fastest accurate path is importing your distributor's own
  price list (Step 5, Bulk Excel Upload) rather than hand-typing entries.
- Returns & Refunds, Supplier Ledger, Expiry-based reorder suggestions,
  ABC analysis, and the offline sync queue foundation — see the sections
  below for each.
- **Returns & Refunds**: look up any invoice by number, pick which line
  items and quantities are being returned, choose per-item whether it goes
  back on the shelf or is discarded (patient reaction / damaged / already
  expired), record the refund method, and stock + a `returns`/`return_items`
  audit trail update automatically. `ui/returns_widget.py`.
- **Supplier Ledger (Accounts Payable)**: track what you owe each
  distributor — record purchases-on-credit and payments, see outstanding
  balance per supplier and total payable across all of them.
  `ui/suppliers_widget.py`. Once the Purchase Invoice screen (roadmap Step 3)
  is built, wire it to call `db.record_purchase_on_ledger()` instead of the
  manual entry form here.
- **Expiry-based reorder suggestions**: a new Reports tab combining low
  stock, near-expiry batches, and 30-day sales velocity into a suggested
  reorder quantity per medicine. `db.reorder_suggestions()`.
- **ABC analysis**: a new Reports tab classifying medicines into A/B/C by
  revenue contribution over a chosen date range (A = top ~70% cumulative
  revenue, B = next ~20%, C = the rest), plus a `monthly_sales_trend()`
  helper for a future revenue-trend chart. `db.abc_analysis()`.
- **Offline sync queue (foundation for offline-first billing)**: every sale
  and stock entry is now also written to a local `sync_queue` table via
  `db.enqueue_sync()`. This does nothing on its own yet in the single-PC
  setup — it's the local queue that `utils/sync_manager.py` will flush to
  the central FastAPI server once it exists (see "Client-Server Migration"
  below), so billing keeps working even if the server is briefly
  unreachable, and catches up automatically once it's back. The sidebar
  now shows a live "Offline queue: N pending" count so you can see it
  working.

## What's fully working right now

- **Login & roles** (`admin`, `cashier`, `stock_operator`) with a permission
  matrix in `auth.py` — sidebar menu items hide/show per role automatically.
- **Dashboard**: today's sales, bill count, total medicines, low stock,
  expiring soon, out-of-stock, pending credit customers — all live queries.
- **Billing**: search by name/barcode/ID/batch, FIFO batch auto-selection,
  GST calculation (CGST+SGST split), discounts, customer capture, multiple
  payment methods, stock deduction on save, and PDF invoice generation
  (A4 or 80mm thermal, switchable in Settings table).
- **Stock Entry**: add new medicine or new batch to an existing medicine,
  batch-wise FIFO inventory.
- **Inventory**: searchable/filterable table, color-coded expiry
  (green/yellow/orange/red/grey), archive expired batches.
- **Reports**: Sales (date range, CSV export), Stock valuation, GST
  (HSN-wise taxable value + CGST/SGST).
- **Database**: full schema for every module in your spec (medicines,
  batches, sales, sale_items, purchases, purchase_items, customers, users,
  settings, inventory_log, activity_log) with foreign keys.
- **Backup/restore utility** (`utils/backup.py`) — file-copy based.
- **Sample data seeder** (`sample_data.py`) for instant testing.

## What's scaffolded but not fully wired (see roadmap below)

- Bulk Excel stock upload (UI + expected columns defined, parsing stubbed)
- Barcode label printing / shelf & expiry label generation
- Purchase Invoice module (schema + tables exist, no dedicated UI screen yet)
- Customer master screen (purchase history, outstanding credit — schema
  ready, sales already link to customers, but no dedicated browse screen)
- User management screen (create/edit users — schema + auth ready, no UI)
- Settings / first-run setup wizard UI (settings table exists and is used,
  but there's no in-app form to edit it yet — edit via Stock/Settings SQL
  or build the screen per Step 5 below)
- Activity log viewer (logging already happens everywhere; no viewer screen)
- Full keyboard shortcut set (F2 and Ctrl+S wired; F4/F8/Ctrl+P/Esc are not)

---

## Recently added: compliance, drug recalls, and automated tests

- **Schedule H/H1/X prescription enforcement**: `medicines.schedule_type`
  is now a real field (OTC / Schedule H / Schedule H1 / Schedule X /
  Schedule G). Billing blocks checkout on any restricted medicine without
  a Prescription No., and pops a dialog to capture patient name, doctor
  name, and doctor registration number (plus a patient ID reference for
  narcotics) for Schedule H1/X sales — written to dedicated
  `schedule_h1_register` / `narcotics_register` tables (the latter also
  tracks a running stock balance, as these registers typically require).
  A new Reports → "Compliance Registers" tab lets you pull these for
  audit. **This is not legal advice** — it gives you the structured
  fields commonly required; confirm exact register format and retention
  period with your State Drug Control authority.
- **Drug recall handling**: Inventory → "Recall Selected Batch" or
  "Recall ALL Batches of This Medicine" immediately blocks that stock from
  billing (even via FIFO auto-selection), independent of expiry — with a
  required reason, optional notes, and a Recall History tab.
- **Automated test suite** (`tests/`, pytest): 56 tests covering GST
  calculation, auth/permissions, the alias-aware search feature, returns,
  supplier ledger, reorder suggestions, ABC analysis (including the
  single-top-seller edge case), Schedule H1/X compliance, and recalls.
  Deliberately scoped to `db.py`/`auth.py`/`utils/` only — no PySide6
  imports — so it runs on a bare CI runner without needing Qt system
  libraries. Run with `pip install -r requirements-dev.txt && pytest`.
  A GitHub Actions workflow (`.github/workflows/tests.yml`) runs this on
  every push.
- **`db.py` is now testable**: `Database(db_path=...)` creates an
  isolated, non-singleton instance for tests, separate from the real
  app's `Database()` singleton — see `tests/conftest.py`.
- **See `INSTALL.md`** for fresh-laptop and fresh-phone install steps.

## Running it in development (any OS with Python 3.11+)

```bash
cd medbill_pro
python -m venv venv
source venv/bin/activate        # venv\Scripts\activate on Windows
pip install -r requirements.txt
python sample_data.py           # optional: seed demo data
python main.py
```

Default login: `admin` / `admin123` (change this immediately in production —
see Step 6 below, since there's no "force password change" flow yet).

If you ran `sample_data.py`, you also get `cashier1`/`cashier123` and
`stock1`/`stock123` to test role restrictions.

## Building the Windows .exe

**Must be run on a real Windows machine or VM** — PyInstaller builds for
the OS it runs on; it does not cross-compile from Linux/Mac to Windows.

```powershell
cd medbill_pro
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
pyinstaller build.spec
```

Output: `dist\PharmAssist\PharmAssist.exe`. Zip the whole `dist\PharmAssist`
folder (not just the .exe) when distributing — it needs the bundled DLLs
next to it. The database is created automatically on first run at
`%APPDATA%\PharmAssist\medbill.db`, so the install folder itself can be
read-only.

To get a proper Windows installer (Start Menu shortcut, Desktop shortcut,
uninstaller) rather than just a folder, see Step 7 below.

---

## Step-by-step roadmap for what to build next

Work through these roughly in order — each one is scoped to a single
sitting and builds on files that already exist.

### Step 1 — Settings screen (do this first)
Right now store details (GSTIN, address, invoice prefix, printer mode,
thresholds) only change via direct SQL on the `settings` table. Build
`ui/settings_widget.py`: a form bound to the single `settings` row, using
the same `QFormLayout` pattern as `stock_entry_widget.py`. Gate it behind
`CurrentUser.can("settings")`. Add it to the sidebar in `main_window.py`
the same way the other five pages are added.

### Step 2 — User management screen
`auth.py` and the `users` table already support this. Build a table view
(list users, active/inactive toggle) + an "Add User" form that calls
`auth.hash_password()` before inserting. Restrict to `admin` only via
`CurrentUser.can("user_management")`.

### Step 3 — Purchase Invoice screen
The `purchases` / `purchase_items` tables exist but nothing writes to them
yet — `stock_entry_widget.py` currently updates `batches` directly. Build
`ui/purchase_widget.py` modeled on `billing_widget.py`'s cart pattern:
supplier fields → line items → on save, insert into `purchases` +
`purchase_items`, then call `db.adjust_batch_stock()` per line (same
helper billing already uses) so GST input-credit tracking and stock stay
in sync.

### Step 4 — Customer master screen
Add a browse/search screen over the `customers` table showing purchase
history (`JOIN sales`) and outstanding credit (reuse the SQL in
`db.pending_credit_customers()`), plus visit count and last purchase date
(`MAX(created_at)` grouped by customer).

### Step 5 — Bulk Excel import (finish the stub)
`ui/stock_entry_widget.py` already has the file picker and preview table;
`openpyxl` is already in `requirements.txt`. Wire `_pick_excel()`:
```python
from openpyxl import load_workbook
wb = load_workbook(path)
ws = wb.active
for row in ws.iter_rows(min_row=2, values_only=True):
    name, batch, expiry, qty, pp, mrp, gst = row
    # validate, then populate self.bulk_preview table
```
Then implement the "Import Rows Into Stock" button to loop the parsed
rows through the same insert logic as `save_entry()`.

### Step 6 — Security hardening
- Add a "force password change on first login" flag on the `users` table
  and check it right after `LoginWindow.attempt_login()` succeeds.
- `auth.py` uses PBKDF2-SHA256 (stdlib only, no extra dependency) — fine
  for this use case; swap to `argon2-cffi` if you want stronger KDF later.
- Add session auto-lock: a `QTimer` in `main_window.py` that shows the
  login screen again after N minutes of inactivity.
- Gate "delete invoice" behind an admin password re-prompt, per your
  original spec ("Admin approval for deleting invoices").

### Step 7 — Real Windows installer
`pyinstaller build.spec` gives you a folder, not an installer. Feed that
folder into **Inno Setup** (free, most common choice for this):
1. Install Inno Setup on the Windows build machine.
2. Write a `.iss` script pointing `Source: "dist\PharmAssist\*"` into
   `{app}`, with `Name: "{userdesktop}\PharmAssist"` and
   `Name: "{group}\PharmAssist"` shortcut entries.
3. Compile → get `PharmAssist-Setup.exe`, a proper installer with
   uninstall support in Add/Remove Programs.
(Ask me for a ready-to-use `.iss` file when you get here — happy to
write one against your exact folder layout.)

### Step 8 — Barcode & label printing
- **Scanning**: USB barcode scanners act as keyboards (HID mode) — no
  special driver needed. The `search_input` field in `billing_widget.py`
  already receives scanned input as fast keystrokes + Enter; you just
  need to confirm the scan ends in Enter and auto-selects the top result.
- **Label printing**: use `reportlab.graphics.barcode.code128` (already
  hinted in `build.spec`'s hiddenimports) to render Code128 barcodes onto
  small label-sized PDFs — same `SimpleDocTemplate` pattern as
  `utils/invoice_pdf.py`, just with a label-sized page (e.g. 50mm x 25mm).

### Step 9 — Reports polish
- Add PDF export to the Sales/GST report tabs (CSV export already works)
  using the same ReportLab `Table` pattern from `invoice_pdf.py`.
- Add the dashboard charts module (Sales Trend, Top Medicines, Monthly
  Revenue) using `PySide6.QtCharts` — install `PySide6-Addons` if it's
  not already bundled, then swap the KPI-card row for a chart widget.

### Step 10 — Scaling up (optional, later)
If a second store/laptop needs to share data, `db.py` isolates all SQL
behind one class — swapping SQLite for PostgreSQL means changing the
connection setup in `Database._init()` and adjusting the handful of
SQLite-specific bits (`datetime('now')`, `AUTOINCREMENT`) to Postgres
equivalents. Nothing in the UI layer touches SQL directly, so this is a
contained change.

---

## Client-Server Migration (local server, phone access from shop WiFi)

This is the recommended next architecture once the desktop-only roadmap
above is done: a Postgres + FastAPI server on a PC inside your shop (not
the cloud), so billing keeps working even if your internet is down, and
your phone can reach stock/inventory screens over shop WiFi.

1. **Server machine**: any always-on Windows/Linux PC or mini-PC on your
   shop WiFi. Install PostgreSQL 16, create a `medbill` database, give the
   machine a static local IP (DHCP reservation on your router) so clients
   always find it at the same address, e.g. `192.168.1.50`.

2. **Port the schema**: take `schema.sql` and swap the SQLite-specific
   syntax for Postgres — `INTEGER PRIMARY KEY AUTOINCREMENT` →
   `SERIAL PRIMARY KEY`, `TEXT DEFAULT (datetime('now'))` →
   `TIMESTAMP DEFAULT NOW()`. Everything else (foreign keys, CHECK
   constraints, indexes) carries over almost unchanged. Run it once
   against the new Postgres database.

3. **Build the FastAPI backend** (`medbill_server/`), mirroring this
   project's structure — `database.py` (SQLAlchemy engine), `models.py`
   (mirrors `schema.sql`), `auth.py` (same PBKDF2 hashing, now issuing
   JWTs), and a `routers/` package with one file per module (billing,
   inventory, stock_entry, returns, suppliers, dashboard, reports). Your
   `utils/gst_engine.py` and `utils/invoice_pdf.py` need almost no
   changes — they're pure calculation/rendering logic with no SQL in them.
   The FIFO batch-selection + stock-deduction logic currently in
   `billing_widget.py`/`db.py` moves into a `POST /sales` endpoint that
   does the same thing inside a Postgres transaction, so two people
   billing against the same batch at once can't oversell it.

   Wire up matching endpoints for the sync queue's `entity_type` values
   (see `utils/sync_manager.py`'s `endpoint_map`):
   `/sync/sales`, `/sync/stock-entries`, `/sync/returns`,
   `/sync/supplier-payments`.

4. **Add JWT auth**: `POST /login` verifies credentials and returns a
   token; every other endpoint requires `Authorization: Bearer <token>`
   and re-checks the role/permission server-side using the same
   `PERMISSIONS` dict from `auth.py` — this is the one place enforcement
   has to move from client to server, since a phone browser can't be
   trusted the way the compiled desktop app was.

5. **Convert the desktop app into a client**: replace direct
   `Database()` calls in each widget with HTTP calls (`httpx`, already in
   `requirements.txt`) to the FastAPI server. The UI code barely changes —
   only the data-fetching layer does. Printing stays exactly as-is (local
   ReportLab PDF generation on whichever desktop is billing).

6. **Activate offline fallback**: point `SyncManager` (already built,
   currently inert) at the server —
   ```python
   sync_manager = SyncManager(api_base_url="http://192.168.1.50:8000", auth_token=token)
   sync_timer = QTimer(); sync_timer.timeout.connect(lambda: sync_manager.flush())
   sync_timer.start(30_000)
   ```
   Add this to `main.py`'s `AppController` after login. From then on, if
   the server PC is briefly down, sales/stock-entries/returns keep writing
   to the local `sync_queue` and get pushed through automatically once
   it's reachable again — no separate offline-mode toggle needed.

7. **Build the mobile web app**: a lightweight responsive page (plain
   HTML/JS or a small React app) served from the same FastAPI server,
   covering stock entry, inventory browsing, and expiry/low-stock alerts.
   Hits the same endpoints the desktop app uses. Open
   `http://192.168.1.50:8000` on your phone's browser while on shop WiFi.

8. **Lock down the network**: bind FastAPI to the LAN interface only, not
   exposed to the public internet. If remote access is ever needed later,
   route it through a VPN into the shop network rather than opening the
   server directly to the internet.

9. **Test concurrent access**: two people billing from the same batch at
   once should never oversell — confirm the `POST /sales` transaction
   actually enforces this under load.

10. **Backups**: scheduled `pg_dump` (Task Scheduler on Windows, cron on
    Linux) to a backup folder, same idea as `utils/backup.py` does for
    SQLite today.

11. **Run as a persistent service**: a Windows Service (via `nssm`) or a
    `systemd` unit running `uvicorn main:app`, so the API survives reboots.

12. **Package the mobile web app as an installable `.apk`** (optional, once
    Step 7's mobile web app exists): a true native Android rebuild of this
    codebase isn't practical (PySide6 doesn't run on Android at all — it
    would mean rewriting the whole UI in Flutter/Kivy/React Native as a
    separate project). The realistic path is wrapping the mobile web app
    from Step 7 in a thin native shell using **Capacitor**, so you get a
    real home-screen icon and `.apk` file without a second codebase:
    ```bash
    npm install -g @capacitor/cli @capacitor/core @capacitor/android
    npx cap init MedBillPro com.yourshop.medbillpro
    npx cap add android
    # edit capacitor.config.json: point server.url at http://192.168.1.50:8000
    npx cap open android   # Android Studio opens -> Build > Generate Signed Bundle/APK
    ```
    Install the resulting `.apk` via USB or file transfer. This app is a
    *client* of your shop server, same as the desktop app — it needs shop
    WiFi to work, same as the offline-fallback discussion in Step 6. A
    fully offline-capable Android app with its own local database (no
    dependency on the shop server at all) is a legitimately separate,
    larger project — worth considering later, not a natural next step now.

---

## Project structure
```
medbill_pro/
├── main.py                  # entry point
├── db.py                    # all SQL lives here
├── auth.py                  # password hashing, roles/permissions
├── schema.sql                # full DB schema
├── sample_data.py           # demo data seeder
├── requirements.txt
├── build.spec                # PyInstaller config
├── utils/
│   ├── gst_engine.py         # GST math
│   ├── invoice_pdf.py        # A4 + thermal invoice rendering
│   └── backup.py             # backup/restore
└── ui/
    ├── login_window.py
    ├── main_window.py        # sidebar + role-based navigation
    ├── dashboard_widget.py
    ├── billing_widget.py      # core billing screen
    ├── stock_entry_widget.py
    ├── inventory_widget.py
    └── reports_widget.py
```

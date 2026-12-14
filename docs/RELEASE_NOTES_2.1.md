# PharmAssist 2.1 / 2.2 — release notes

## 2.2.0 — assessment release (load, safety and owner features)

Found by a full assessment: a load test with a year of a busy pharmacy's data
(5,000 medicines, 4,000 customers, 58,560 bills), a static code scan, a
security scan and a screen-by-screen review.

| Area | Found | Fixed in 2.2 |
|---|---|---|
| Speed | Customers screen took **46 s** to open; refill check **1.9 s** (it runs on the dashboard and at billing) | 12 missing database indexes added (existing databases get them on first start); customer list rewritten as one pass: **0.05 s** and **0.02 s** |
| Profit | No way to see what the pharmacy earned | **Reports → Profit** by day or by medicine: sales without GST minus the real cost (after purchase discount), net of returns. Stock entered without a purchase price is shown separately, never as 100% profit. Today's profit and margin on the dashboard (admins only) |
| Backup | All backups were on the same disk as the data | **Automatic second copy** to a folder you choose (USB drive or Google Drive / OneDrive folder), one file per weekday so 7 days are kept; failures shown on the dashboard |
| Power cuts | A damaged database wasn't detected | **Startup check**; if the data is damaged, offers to restore the newest intact automatic backup (the damaged file is kept) |
| Idle counter | After 15 idle minutes the app **signed out and discarded any unsaved bill** | **Lock screen** instead: the same user unlocks with their password and the bill is still there; 5 wrong tries signs out. Time is set in Settings (or Never) |
| Ordering | Reorder report couldn't place an order | **Create purchase orders**: one per supplier (the one each medicine last came from), sent on WhatsApp or copied |
| Prices | MRP changes on a new delivery went unnoticed | Stock Entry shows "MRP up 10% from ₹110"; the Excel preview flags rows whose MRP changed |
| Security | Scan flagged 8 dynamic SQL lines | All use fixed column lists with values passed safely; the two that put numbers into SQL now force them to be numbers |
| Display | Backup status kept a warning icon when up to date | Status boxes now change icon and colour together |

Tests: 219 automated tests (10 new) on Python 3.13 and 3.11; 105 end-to-end
screen checks; the packaged app's self-test passes 10 of 10, including a 2.2
check (profit, database check, second copy).


## 2.1.1 — stock entry: schedule, manufacturer and discounts

- **Excel import reads Schedule and Manufacturer.** Schedule accepts OTC, H, H1,
  X or G (also "Sch H1", "Schedule H1"); a blank cell means OTC for a new
  medicine and leaves an existing medicine's schedule unchanged. A value that
  isn't a schedule is flagged in the preview and the row is skipped.
  Manufacturer also matches "Manufacturer Name", "Mfr", "Company".
- **Download template** on the Bulk import tab: an Excel sheet with every
  column in order, an example row, a Schedule dropdown, 0–100 checks on the
  discount columns and a "How to fill" sheet.
- **Discounts at stock entry**, on screen and in Excel:
  - *Customer discount %*: saved on the medicine and applied automatically at
    billing (cashiers are still limited by Settings → cashier discount limit).
  - *Purchase discount %*: the supplier's discount; the batch's cost is saved
    after it, so margins, stock value and reports use the real cost.
  - The margin line shows cost after the purchase discount, what the customer
    pays after their discount, and warns when that is below cost.
- **Excel import now uses the same checks as Stock Entry.** Rows without an MRP
  or with zero quantity are flagged instead of creating stock that bills at
  ₹0, and re-importing the same batch number tops it up instead of creating a
  duplicate. The preview shows Schedule, Manufacturer, net cost and Disc %.
- 209 automated tests (15 new).


MedBill Pro is now **PharmAssist**. Version 2.1 fixes the gaps found in the
2.0.2 review and adds the use cases that bring a neighbourhood pharmacy repeat
business and save the owner time at month-end.

Upgrading from MedBill Pro 2.0 keeps everything: on first start, the data in
`%APPDATA%\MedBillPro` is copied to `%APPDATA%\PharmAssist` (the old folder is
left as it was), and older `.mbk` backup files can still be restored. The
installer has the same AppId, so it upgrades the old program in place.

## Name, icon and taskbar

- New name and mark (a teal tile with a white cross and capsule) on the
  window, sign-in screen, sidebar, installer, shortcuts and `.exe`.
- **Taskbar icon fixed.** Windows grouped the app under the Python host
  process, so the taskbar showed a blank or Python icon. PharmAssist now sets
  its own AppUserModelID and a multi-size `.ico` (16–256 px) on the
  application and on every window.
- Backup files are now `.pab` (PharmAssist backup); invoices are saved in
  `Documents\PharmAssist Invoices`.

## Fixes

| # | Problem in 2.0.2 | What 2.1 does |
|---|---|---|
| 1 | A forgotten admin password locked the owner out for good: each PC is standalone, so there's no reset email. | A one-time **admin recovery code** is shown at setup (and once after upgrading). **Forgot admin password?** on the sign-in screen resets it; the code is stored only as a hash, is single-use (a new one is issued) and locks for 15 minutes after 5 wrong tries. Users → *New admin recovery code* replaces it. |
| 2 | Only the last invoice could be printed. | **Find bill (F9)**: search any bill by number, customer, mobile, doctor, Rx number or date; reprint (the PDF is rebuilt from the saved bill), open, WhatsApp, or see its prescription photos. Double-clicking a bill in Reports → Sales opens it too. |
| 3 | A purchase invoice entered by mistake could not be undone. | Purchases → register → **Cancel invoice** (with a reason): removes the stock it added, posts a debit note to the supplier, drops it from input GST and lets the invoice number be entered again. Refused, with the batches named, if any of that stock was already sold. |
| 4 | Bills ended in paise (₹337.12). | **Round-off to the nearest rupee** (Settings, on by default), shown on screen and on the invoice; returns refund their share of the round-off, and a bill can never refund more than was charged. |
| 5 | Two copies of the app could run against the same database. | **Single copy**: a second launch says PharmAssist is already open. The lock clears itself if the app crashes. |
| 6 | GST by HSN ignored returns. | Now **net of returns** made in the period, with a "Returns deducted" column (GSTR-1 table 12). |
| 7 | Any cashier could give any discount. | **Cashier discount limit** in Settings (default 10%); admins and pharmacists are not limited. Enforced in the database, not just the screen. |
| 8 | Printing meant opening the PDF and printing from the viewer. | **Direct printing** to a chosen printer (Settings → Printing, with a test page), optional **auto-print** after each bill. Falls back to the PDF viewer if the printer isn't available. |
| — | "[ QR Code Placeholder ]" printed on every A4 invoice. | Replaced by a **UPI scan-to-pay QR** for the balance due when a UPI ID is set in Settings (nothing is printed otherwise). Invoices also gained batch and expiry per line, customer, doctor and Rx number, points used and balance due. |
| — | The PyInstaller build only worked when started as `python -m PyInstaller`; `pyinstaller build.spec` (as the Windows build used) silently left out every screen. | `build.spec` now finds the screens however PyInstaller is started and stops with a clear message if it can't. Found while rebuilding 2.1. |

Checkout is now a single tested function in the database layer
(`Database.create_sale`), so every rule above (expiry, recall, stock,
prescription, H1/X register, discount limit, credit limit, points) is checked
in one transaction: if anything is wrong, nothing is saved.

## New use cases

1. **Refill reminders.** In Customers → *Medicines & refills*, set "refill
   every N days" for a regular patient's medicine (PharmAssist suggests the
   interval from their purchase history). The new **Refill reminders**
   screen and the dashboard list who is due, with a one-click WhatsApp
   reminder. Billing also shows "Refill due: …" when that customer's mobile is
   entered.
2. **Accountant export.** Reports → GST summary → *Export for accountant
   (Excel)*: one workbook with Summary, Sales register, Sales items (HSN,
   batch, rate, tax), Credit notes, Purchases, **B2B** (customers with a GSTIN),
   **B2CS** by rate, **HSN** (net of returns) and **Documents** (invoice and
   credit-note number ranges, cancelled count). It's an organised working file
   for the accountant, not a GST-portal JSON upload.
3. **Near-expiry report.** Reports → *Near expiry* (30/60/90/180 days) with
   value at cost and supplier, and a button to go straight to *Return to
   supplier* (which then shows unexpired batches too).
4. **Tamil and Hindi** for the sidebar menu, sign-in and billing (Settings →
   Language; applies at the next sign-in). Invoices stay in English. The
   translations need checking by native speakers before wide release.
5. **Doctors and prescription photos.** Doctors typed at billing are saved,
   offered as you type next time, and their registration number is filled into
   the H1/X register. A new **Doctors** screen to correct details and see bills
   per doctor. **Attach Rx photo** at billing stores the scanned or photographed
   prescription (resized) inside the database, so it's included in backups;
   view it later from Find bill or the patient's history.
6. **Loyalty points and credit limits.** Optional points for saved customers
   (e.g. 1 point per ₹100, 1 point = ₹1, minimum to use), used as a payment at
   billing; points used are not counted as cash at day-end, and a return takes
   back points earned on what was refunded. A **credit limit** per customer
   stops credit bills that would go over it, with the amount to collect.
   Customers can also have a GSTIN (for B2B bills).

## Not built (and why)

- **Several billing counters sharing one database.** 2.x is deliberately one
  PC with its own data. SQLite on a shared network folder isn't safe for
  several writers, so this needs a different design (a local server on the
  main PC). It's the main item for 3.0.
- **Direct GST-portal filing / Tally import file.** The accountant workbook
  covers the data; a native Tally XML or GSTR-1 JSON is a later item.

## Quality checks run for this release

- 194 automated tests, 30 of them new in 2.1 (recovery code, bill finder,
  purchase cancel, checkout rules, round-off and refunds, doctors, Rx photos,
  refills, loyalty, credit limit, near-expiry, accountant workbook, invoice PDF
  with UPI QR, Tamil fallback, upgrade of an older database), passing on
  Python 3.13 / PySide6 6.12 and Python 3.11 / PySide6 6.7.2.
- 37 new end-to-end screen checks driving the real UI (billing with points,
  credit limit and cashier cap, Find bill, purchase cancel, refills and
  WhatsApp, reports, Users recovery code, forgot password, Tamil), plus the
  earlier 2.0 flow scripts.
- The packaged app (PyInstaller, Linux) passes its built-in self-test 9/9,
  including the 2.1 features. The Windows `.exe` still has to be built on
  Windows (see WINDOWS_BUILD.md).

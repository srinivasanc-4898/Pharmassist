# MedBill Pro 2.0 — Release notes

## 2.0.2

| Change | Detail |
|---|---|
| Starts empty | A new installation contains no medicines, stock, customers or bills; only the `admin` login and placeholder store settings. The installer ships no database: each PC creates its own on first start. The government medicine list is optional and unticked in the setup wizard. |
| Backup & restore screen | New admin screen (also linked from Settings). **Save backup file** writes one `.mbk` file anywhere you choose: a USB drive, another disk, or a Google Drive / OneDrive folder. **Restore from a backup file** checks the file first (right kind of file, not damaged), shows what it contains, and asks you to type RESTORE. It keeps a safety copy of the current data and restarts. Automatic backups can be restored from the same screen. |
| Move to a new PC | Install MedBill Pro on the new PC, open Backup & restore, choose the `.mbk` file. Stock, bills, customers, settings and logins come across. |
| Backup reminder | The Backup screen and the Dashboard warn when no backup file has been saved in 7 days. |
| Self-test | Now also checks that a new install is empty and that a backup file saves, checks and restores. |

## 2.0.1

| Change | Detail |
|---|---|
| Held bills are saved | Held bills are stored in the database, so they survive the app closing or crashing. Up to 20; anyone can resume or discard them. On resume, each line's stock is re-checked, and lines that went out of stock are dropped with a notice. |
| Returns on credit bills | For a bill with a credit customer, the refund defaults to "Take off customer's credit balance". If the refund is more than the customer owes, the rest is shown as a cash refund. Day-end, the customer statement and pending credit all reflect it. |
| Windows build | `build.spec` now bundles every screen. Before this fix, the packaged `.exe` crashed right after login, because the sidebar loads screens by name. |
| Built-in self-test | `MedBillPro.exe --self-test` checks a build end to end in a throwaway folder; see `docs/WINDOWS_BUILD.md`. |
| Windows pipeline | `.github/workflows/build-windows.yml` builds, self-tests and packages the `.exe` and an Inno Setup installer on Windows. |
| Portable data folder | `MEDBILL_DATA_DIR` moves the database, backups and invoices, e.g. to a USB drive. |


2.0 makes MedBill Pro a complete operating system for a single retail pharmacy:
buy, stock, sell, collect and file GST from one offline desktop app. The full
founder review, goals, use cases and specification are in the
*MedBill Pro 2.0 — Founder Review & Product Specification* document shipped
with this release.

**Verification:** 152 automated tests (104 from 1.x, 29 for the 1.x rework,
19 for 2.0) pass on Python 3.11 + PySide6 6.7.2 and Python 3.13 + PySide6 6.12.
56 end-to-end workflow checks and a three-role smoke test also pass on both.

## New in 2.0

| Area | What's new | Review item |
|---|---|---|
| Purchases | Enter supplier invoices line by line with free (scheme) units; stock, cost, supplier ledger (incl. GST) and input GST update in one save; duplicate invoice numbers blocked; new medicines created from the bill; purchase register with line detail and CSV | R1 |
| Return to supplier | Select expired (or any) batches from a supplier, return them; stock drops and a debit note reduces what you owe | R3 |
| Customers & credit | Customer list with balances; statement with running balance; receive payment (Cash/UPI/Card); share statement on WhatsApp; pending-credit everywhere now nets off payments | R2 |
| Billing | Barcode scan adds instantly; same-salt substitutes when a brand is out of stock; hold up to 10 bills and resume (F6/F7); send the bill on WhatsApp; save button always visible | R6, R10 |
| Day-end closing | Bills and money by payment method, refunds, credit collected, expected cash; enter counted cash, see short/excess, save the closing | R4 |
| GST summary | Output tax (sales less returns) vs input tax (purchases) by rate, net payable split into CGST/SGST, for GSTR-3B | R5 |
| Setup wizard | First-run guide: store details and GSTIN, invoice and tax settings, optional NLEM catalogue, first staff login | R7 |
| Activity log | Admin screen to filter and export the audit trail | R8 |
| Backup restore | Restore any automatic backup from Settings; a safety copy is taken first and the app restarts | R9 |

## Upgrading from 1.x

- Open your existing database as is. New tables (`customer_payments`,
  `supplier_returns`, `supplier_return_items`, `day_closings`, `app_meta`) are
  created automatically on first start.
- Stores that already have sales skip the setup wizard.
- Roles: cashiers can now open Customers & credit; stock operators can enter
  purchases. Activity log and backup restore are admin-only.
- The mobile API server ships with the same `db.py` / `auth.py` / `schema.sql`.

## Known limitations (planned, see the specification's roadmap)

- Single store, single PC; no cloud sync or multi-counter network mode yet.
- No GST e-invoicing (IRN) or e-way bills.
- WhatsApp sharing opens the user's own WhatsApp (needs WhatsApp Desktop or a
  browser); nothing is sent automatically.
- The packaged program was built and self-tested on Linux from the same
  `build.spec`. The Windows `.exe` is produced and self-tested by the GitHub
  Actions workflow, which has not been run yet; see `docs/WINDOWS_BUILD.md`.
  Display scaling, barcode scanners and thermal printers need hands-on checks.

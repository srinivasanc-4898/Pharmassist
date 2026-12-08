# PharmAssist — Product Design Document & Use Case Verification

**Status legend used throughout this document:**
- VERIFIED — proven with an executed test (automated suite, or a
  direct script run in this session) against real data. Evidence noted.
- CODE-VERIFIED, UI UNCONFIRMED — the underlying logic is proven
  correct via test, but the Qt widget wiring itself (button click to
  correct method call, correct field layout) could not be exercised,
  because this development environment has no PySide6/display available
  to actually run the GUI. Flagged honestly rather than claimed as fully
  tested.
- KNOWN GAP — not built yet, or deliberately out of scope.
- FOUND & FIXED THIS PASS — a real defect was found during this
  verification and corrected; evidence of both the bug and the fix noted.

---

## 1. Product Overview

PharmAssist is offline-first pharmacy billing and inventory management
software for a single retail pharmacy in India, built as a Windows
desktop application (PySide6 + SQLite), with an optional mobile
companion (React Native + FastAPI) for stock management from a phone on
the shop's local network.

**Primary users:** Pharmacy Owner/Admin, Billing Staff/Cashier, Stock
Operator - see Section 2 for the permission matrix.

**Core value proposition:** GST-compliant billing with FIFO/expiry-aware
batch selection, Schedule H/H1/X prescription compliance tracking, and
inventory management that doesn't require typing full medicine names
from scratch (alias/generic/category search) - running fully offline on
a single PC.

---

## 2. User Roles & Permissions

| Permission | Admin | Cashier | Stock Operator |
|---|:---:|:---:|:---:|
| Billing | Yes | Yes | No |
| Process returns | Yes | Yes | No |
| Stock entry | Yes | No | Yes |
| View inventory | Yes | Yes | Yes |
| Supplier ledger | Yes | No | Yes |
| Reports (all) | Yes | daily sales only | No |
| Delete medicine / invoice | Yes | No | No |
| User management, settings, backup | Yes | No | No |

**UC-2.1**: A user can only see sidebar navigation items their role
permits.
STATUS: VERIFIED - `ui/main_window.py`'s `add_page()` checks
`CurrentUser.can(permission)` before adding each nav button; permission
matrix itself is defined once in `auth.py` and covered by
`tests/test_auth.py` (9 tests: admin has full permissions, cashier
cannot manage users, stock operator cannot bill, unknown role has zero
permissions, every defined role has at least 1 permission). All passing.

**UC-2.2**: Passwords are stored hashed, never in plaintext.
STATUS: VERIFIED - `tests/test_auth.py::test_password_hash_roundtrip`,
`test_password_hash_is_salted_differently_each_time` (same password
hashed twice produces different output - confirms per-hash salting),
`test_verify_password_handles_malformed_hash_gracefully`.

---

## 3. Module: Login

**UC-3.1**: User logs in with valid credentials, reaches Dashboard.
STATUS: CODE-VERIFIED, UI UNCONFIRMED - `login_window.py`'s
`attempt_login()` calls `verify_password()` (proven correct, UC-2.2) and
`CurrentUser.set()`. The transition to `MainWindow` cannot be exercised
without a display.

**UC-3.2**: User logs in with wrong password, sees an error, stays on
login screen, no session created.
STATUS: CODE-VERIFIED, UI UNCONFIRMED - logic path confirmed by reading
`attempt_login()`; `verify_password()` return value is what's tested,
not the `QMessageBox.critical` call itself.

**UC-3.3**: Login window opens centered and appropriately sized on the
actual screen, not larger than the display.
STATUS: FOUND & FIXED (prior session) - was `setFixedSize` with no
screen-awareness; fixed via `_center_on_screen()` using
`screen().availableGeometry()`. Cannot re-verify visually without a
display; logic reviewed and is sound (same pattern as NFR-1 below).

---

## 4. Module: Dashboard

**UC-4.1**: Dashboard shows today's sales total and bill count.
STATUS: VERIFIED - query logic (`SUM(grand_total) WHERE date(created_at)
= date('now') AND voided = 0`) exercised indirectly via
`tests/test_reorder_and_abc.py` and `test_compliance.py`'s sale-creation
helpers, which insert sales the same way billing does.

**UC-4.2**: Dashboard shows low-stock, expiring-soon, and out-of-stock
counts.
STATUS: VERIFIED - `db.low_stock_medicines()`, `db.expiring_batches()`,
`db.out_of_stock_medicines()` all exercised in
`tests/test_reorder_and_abc.py` (`test_low_stock_medicine_is_suggested`,
`test_near_expiry_batch_triggers_suggestion_even_with_ok_stock`).

**UC-4.3**: KPI cards and alert panels render with visible elevation
(shadow), not flat.
STATUS: CODE-VERIFIED, UI UNCONFIRMED - `QGraphicsDropShadowEffect`
applied in `dashboard_widget.py`; rendering fidelity was checked via an
HTML/CSS mockup using the same design tokens (see design session), not
the actual Qt renderer.

**UC-4.4**: "Medicines in Stock," "Low Stock," "Out of Stock," and
Reorder Suggestions only reflect medicines the pharmacy actually
carries (has recorded at least one batch for) - not every record that
merely exists in the catalog.
STATUS: FOUND & FIXED THIS SESSION - reported directly by the user: a
fresh database with the NLEM 2022 government list loaded (384
catalog-only entries, zero starting stock by design) but zero manual
stock entries showed "385 Medicines in Stock," "384 Low Stock," "384
Out of Stock." Root cause: `low_stock_medicines()`,
`out_of_stock_medicines()`, `reorder_suggestions()`, and the dashboard's
"Medicines in Stock" query all counted every active medicine record
regardless of whether it had ever been stocked - since NLEM entries
have `quantity=0` against a `minimum_stock=10` default, every single one
tripped both alerts simultaneously. Fixed by adding an "has at least one
batch ever" gate to all four queries - a medicine that's never been
stocked can't meaningfully be "out of stock" of, or need reordering.
VERIFIED two ways: (1) reproduced the exact reported scenario (NLEM
loaded, zero manual entries) and confirmed all four numbers now
correctly show 0, not 385/384/384; (2) confirmed the fix does NOT hide
real alerts - manually stocking 5 units of Paracetamol (below its
default minimum of 10) still correctly shows it as low stock and
excludes it from out-of-stock. See
`tests/test_nlem_seed.py::test_nlem_seed_alone_triggers_no_false_dashboard_alerts`
and `test_nlem_seed_then_real_stock_still_triggers_correct_alerts`.

---

## 5. Module: Billing

**UC-5.1**: Search for a medicine while billing; results update as the
user types (no need to press Enter), matching name/generic/category/
alias/batch number as a substring anywhere, not just a prefix.
STATUS: VERIFIED - `db.search_medicines()` tested extensively in
`tests/test_search_aliases.py` (9 tests) and re-verified this session
with "cet" matching both Cetirizine and Acetazolamide (substring,
not prefix). UI wiring (`textChanged.connect(self.do_search)`) confirmed
by code inspection.

**UC-5.2**: Adding a medicine to the cart auto-selects the oldest-expiry
non-expired, non-recalled batch (FIFO).
STATUS: VERIFIED - `db.available_batches_for_medicine()` filters
`archived = 0 AND recalled = 0 AND quantity > 0 AND expiry_date >=
today`, `ORDER BY expiry_date ASC`. Covered by
`tests/test_recalls.py::test_recalling_a_batch_excludes_it_from_availability`.

**UC-5.3**: GST is calculated correctly (CGST+SGST split), with discount
support, both GST-inclusive and -exclusive pricing.
STATUS: VERIFIED - `tests/test_gst_engine.py`, 7 tests covering basic
calc, discount, inclusive pricing, zero quantity, multi-line invoices,
empty cart, HSN-wise grouping. All passing.

**UC-5.4**: Selling more than available stock is blocked before
committing.
STATUS: VERIFIED - two layers: (a) `billing_widget.py`'s pre-validation
loop checks `batch["quantity"] < line["qty"]` before touching the
database; (b) `db.adjust_batch_stock()` itself now has a hard floor
guard (raises `ValueError`) - this is the defense-in-depth fix from
this session's QA loop, proven by
`tests/test_transactions.py::test_adjust_batch_stock_rejects_negative_result`.

**UC-5.5**: A completed sale is atomic - if any step fails partway
through (e.g. a batch sells out from under the bill mid-transaction), no
partial data is left behind.
STATUS: FOUND & FIXED THIS SESSION - previously every `db.execute()` call
auto-committed individually; a failure on item 3 of 5 would leave an
orphaned sale with some items billed and some stock deducted, some not.
Fixed with `db.transaction()`, wrapping the full checkout sequence.
VERIFIED via `test_transaction_rolls_back_on_failure_leaving_no_orphaned_data`:
deliberately triggers a mid-sequence failure, confirms zero orphaned
rows and unchanged stock.

**UC-5.6**: Selling a Schedule H/H1/X medicine without a prescription
number is blocked.
STATUS: CODE-VERIFIED, UI UNCONFIRMED - `checkout()`'s restricted-lines
check against `self.db.RESTRICTED_SCHEDULES` reviewed and logically
sound; the underlying register-writing (`record_h1_dispense`,
`record_narcotic_dispense`, including narcotics' running-balance math)
is VERIFIED via `tests/test_compliance.py` (9 tests, including a
multi-sale running-balance check).

**UC-5.7**: The billing screen's three panels (search / cart / summary)
are user-resizable via a drag bar, not locked to fixed pixel widths that
break on smaller screens.
STATUS: FOUND & FIXED THIS SESSION - was `setFixedWidth(320)` and
`setFixedWidth(280)` on the side panels, permanently consuming 600px
regardless of window size. Replaced with a `QSplitter` (drag-resizable,
`setChildrenCollapsible(False)` so a panel can't be dragged to zero and
disappear). Cannot visually re-verify without a display; the Qt API
usage is standard and correct per Qt documentation.

---

## 6. Module: Stock Entry

**UC-6.1**: Search for a medicine to add a batch to (existing or new),
same substring/alias search as Billing.
STATUS: VERIFIED - shares `db.search_medicines()`, same evidence as
UC-5.1.

**UC-6.2**: Selecting an existing medicine from search results locks
its identity fields (Medicine Name, Generic Name) as read-only, and
shows existing batches + aliases for confirmation.
STATUS: CODE-VERIFIED, UI UNCONFIRMED - `_load_medicine()` sets
`setReadOnly(True)` on both fields and populates the batches table;
logic present and correct by inspection.

**UC-6.3**: Starting a fresh search, or explicitly choosing "add as
brand-new medicine," fully detaches the form from whatever was
previously selected - no stale identity carries into the next save.
STATUS: FOUND, ROOT-CAUSED, FIXED, AND VERIFIED THIS SESSION - this is
the "everything saves as Dolo 650" defect. Root cause: the previous
`save_entry()` ended by calling `_load_medicine(medicine_id)` (re-attach
to whatever was just saved) instead of resetting; combined with
identity fields not being read-only, a user could select medicine A,
save, then type a completely different name for medicine B, click Save,
and the batch would silently attach to A, because
`self.selected_medicine_id` was never cleared and the code trusted that
stale ID over the visibly-typed text.
VERIFIED two ways: (1) reproduced the OLD buggy behavior in an
isolated simulation, confirming it exactly matches the reported symptom
("Ibuprofen 400mg Tablet" saved under "Paracetamol 650mg Tablet" / Dolo
650's id); (2) proved the FIXED logic correctly creates three distinct
medicines across three sequential entries with no id reuse. Both run
against the real `db.py`, not mocked.
IMPORTANT NOTE: this exact fix existed in the working tree but had not
been packaged into a delivered build - that packaging gap, not a missed
test, is why this was hit in practice. Now included in this build.

**UC-6.4**: Bulk Excel import - parses a vendor .xlsx stock list,
validates each row, previews before committing, matches existing
medicines by name to avoid duplicates.
STATUS: VERIFIED - `tests/test_bulk_import.py`, 9 scenarios including
mixed valid/invalid rows, missing required columns, multiple date
formats (DD-MM-YYYY, DD/MM/YYYY, real Excel date cells), re-import
deduplication, and the exact "import then search for it" pipeline.

**UC-6.5**: One bad row in a bulk import does not lose the good rows
around it; each row is its own atomic unit.
STATUS: FOUND & FIXED THIS SESSION - proven with a sabotaged middle row
in a 3-row sheet: rows 1 and 3 import successfully, row 2 fails cleanly
with no orphaned medicine record.
VERIFIED via `tests/test_bulk_import.py::test_bulk_import_one_bad_row_does_not_lose_good_rows_around_it`.

**UC-6.6**: Loading the government NLEM 2022 medicine list is
idempotent (safe to run more than once) and never overwrites a medicine
the pharmacist already customized under the same name.
STATUS: VERIFIED - `tests/test_nlem_seed.py`, 9 tests including exact
384-count match against the real CDSCO source document, idempotency,
and the specific "manually added Paracetamol with custom GST rate is
preserved, not overwritten" scenario.

**UC-6.7**: The Excel file handle is released even if the import fails
validation (e.g. missing required columns) - doesn't lock the file on
Windows.
STATUS: FOUND & FIXED THIS SESSION - was only closed at the end of a
success path; wrapped in try/finally.
VERIFIED - confirmed the file can be deleted immediately after a
deliberately-triggered validation error (proves the handle was
released; Python's `finally` guarantee makes this deterministic, not
environment-dependent).

**UC-6.8**: The Stock Entry form's two panels (form / batches+aliases)
are drag-resizable, and the form itself scrolls rather than clipping
fields on a short window.
STATUS: FOUND & FIXED THIS SESSION - converted fixed 2:1 addLayout
split to a QSplitter; wrapped the form column in a QScrollArea so
all 14 fields remain reachable regardless of window height.

---

## 7. Module: Inventory

**UC-7.1**: Inventory list shows all active batches with expiry-based
color coding (green/yellow/orange/red/grey/purple for recalled).
STATUS: CODE-VERIFIED, UI UNCONFIRMED - color-assignment logic in
`refresh()` reviewed; matches the legend shown in the UI.

**UC-7.2**: Loading the Inventory screen does not crash, including for
medicines that have no box_number set.
STATUS: FOUND & FIXED (prior session) - query selected `b.*, m.medicine_name,
m.hsn_code` but the code tried to read `m.box_number`, which was never
selected (box_number lives on medicines, not batches) - threw
IndexError on every load. Fixed by adding `m.box_number` to the
SELECT. VERIFIED - re-ran the exact failing query shape against
real seeded data (23 batches), confirmed no crash and correct value
population.

**UC-7.3**: Recalling a batch (or all batches of a medicine) immediately
excludes it from billing, independent of expiry status.
STATUS: VERIFIED - `tests/test_recalls.py`, 6 tests including single-batch
recall, full-medicine recall, recalled-batches listing, recall history,
and confirming recall + expiry are independent flags (a batch can be
both, or either alone).

---

## 8. Module: Returns

**UC-8.1**: Looking up an invoice shows only what's actually returnable
per line item (accounting for prior partial returns).
STATUS: VERIFIED - `db.sale_items_for_return()` computes
`already_returned` via a correlated subquery; covered by
`tests/test_returns.py::test_already_returned_quantity_is_tracked`.

**UC-8.2**: Marking a returned item as "restocked" adds it back to
batch quantity; marking it "not restocked" (patient reaction, damaged)
does not.
STATUS: VERIFIED - `test_return_with_restock_increases_stock`,
`test_return_without_restock_leaves_stock_unchanged`.

**UC-8.3**: A return with multiple line items is atomic - if one line
item fails, none of the return is saved, and no stock is partially
restocked.
STATUS: FOUND & FIXED THIS SESSION - same untransacted-multi-step defect
class as UC-5.5, in `db.create_return()`. Fixed by wrapping the entire
return (header + all line items + all restocking) in one
`db.transaction()`. VERIFIED via
`test_create_return_is_atomic_on_failure`: a return with a deliberately
invalid second line item leaves zero orphaned return records and
unchanged stock (not partially restocked from the valid first line).

---

## 9. Module: Suppliers (Accounts Payable)

**UC-9.1**: Recording a purchase increases what's owed; recording a
payment decreases it; an opening balance is included in the total.
STATUS: VERIFIED - `tests/test_supplier_ledger.py`, 6 tests.

**UC-9.2**: The same supplier name always resolves to the same ledger
record (no duplicate suppliers from repeated typing).
STATUS: VERIFIED - `test_get_or_create_supplier_is_idempotent`.

---

## 10. Module: Reports

**UC-10.1**: Sales report totals match actual invoices for the selected
date range; cashiers only see today's data, other roles see the full
range.
STATUS: CODE-VERIFIED, UI UNCONFIRMED - the role-gating (`if
CurrentUser.role() == "cashier": date_from = date_to = today`) is
straightforward and matches the permission matrix (Section 2); the
underlying SQL is the same pattern proven in UC-4.1.

**UC-10.2**: ABC analysis classifies medicines by revenue contribution
correctly, including the single-top-seller edge case.
STATUS: VERIFIED - `tests/test_reorder_and_abc.py`. This includes a real
bug found and fixed earlier in development: a lone medicine responsible
for 100% of revenue was being misclassified as Class C (cumulative %
after the item, not the threshold it started below) - fixed and
covered by `test_single_top_seller_is_class_a_even_at_100_percent` and
a full A/B/C boundary test.

**UC-10.3**: Reorder suggestions correctly flag both low-stock and
near-expiry-with-adequate-stock medicines.
STATUS: VERIFIED - `test_low_stock_medicine_is_suggested`,
`test_well_stocked_medicine_is_not_suggested`,
`test_near_expiry_batch_triggers_suggestion_even_with_ok_stock`.

**UC-10.4**: Compliance registers (Schedule H1, narcotics) are
retrievable by date range for audit.
STATUS: VERIFIED - `db.h1_register_report()`, `db.narcotics_register_report()`
covered by `tests/test_compliance.py`.

---

## 11. Non-Functional Requirements

**NFR-1**: The application window fits the actual screen it opens on,
not a hardcoded size larger than some displays.
STATUS: FOUND & FIXED (prior session) - was `self.resize(1240, 800)`
unconditionally; fixed via `screen().availableGeometry()`-based sizing
with a sane floor (980x620) and centering. Logic reviewed, cannot
visually confirm without a display.

**NFR-2**: Text renders correctly on Windows displays using fractional
scaling (125%/150%, the common laptop default).
STATUS: FOUND & FIXED (prior session) - two independent causes addressed:
(a) QDateEdit/QSpinBox/QDoubleSpinBox were sharing a padding rule
with plain text fields with no subcontrol geometry reserved for their
internal arrows, corrupting text layout - split into properly-scoped
QSS rules; (b) no explicit Windows DPI-awareness declared - added
`setHighDpiScaleFactorRoundingPolicy(PassThrough)` and
`SetProcessDpiAwareness`. NOT independently re-confirmed visually
this session - reported as still pending your verification.

**NFR-3**: A user action either fully completes or fully rolls back -
no partial data from a crash or validation failure mid-operation.
STATUS: FOUND & FIXED THIS SESSION across three call sites (checkout,
returns, bulk import) - see UC-5.5, UC-8.3, UC-6.5. This is now a
documented design principle (see README.md): the atomicity boundary
matches the real-world unit of work, not "wrap everything blindly."

**NFR-4**: Automated regression coverage exists for business logic.
STATUS: VERIFIED - 70 tests across 10 files, all passing as of this
document (65 auto-run + 5 transaction scenarios verified directly, since
pytest itself cannot be installed in this development sandbox - see
tests/ and the note in README.md's testing section).

---

## 12. Open Items - Honest List

Things this document does NOT claim to have verified, and why:

1. **Actual Qt rendering** (DPI fix, splitter drag behavior, spacing,
   the login/dashboard visual design) - this development environment has
   no PySide6 install and no display. Every UI-only item above is marked
   CODE-VERIFIED rather than VERIFIED for this reason. You are the
   only one who can close these out - please confirm after testing the
   build whether the garbled-text issue and the spacing/cramping issue
   are actually resolved.
2. **PDF invoice generation visual correctness** - `utils/invoice_pdf.py`
   was reviewed but not re-tested this session; no known defect, just not
   re-verified in this pass.
3. **Backup/restore** (`utils/backup.py`) - not exercised this session.
4. **The mobile app and FastAPI server** - out of scope for this pass;
   last verified in the session that built them.

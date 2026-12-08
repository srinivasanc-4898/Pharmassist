# PharmAssist — Desktop UI/UX rework and bug-fix release

This release redesigns every desktop screen and fixes the functional bugs found
in a full audit (stock entry, shortcuts, settings that did nothing, billing,
returns, permissions, and the mobile API server).

**Verification:** 133 automated tests pass (104 existing + 29 new regression
tests in `tests/test_rework_fixes.py`) on Python 3.11 + PySide6 6.7.2 and on
Python 3.13 + PySide6 6.12. Every screen was also driven end to end
(receive stock → bill → return → void → inventory edits) for all three roles.

---

## 1. Bugs fixed

### Stock entry (the reported "error when entering stock")
| Problem before | Now |
|---|---|
| **Ctrl+S on Stock Entry ran the *Billing* checkout** and showed "Empty bill"; **Esc** silently emptied the billing cart from any screen | Shortcuts go only to the screen that's open (`MainWindow._dispatch`) |
| Typing a medicine's name (instead of searching) created a **duplicate medicine** | Existing names are detected as you type, and the batch is added to the existing medicine |
| Typing in the search box **wiped** the name/generic/HSN you had already typed | The search no longer touches the form |
| **Box Number** was shown but never saved | Saved to the medicine |
| Quantity 0, price 0 (bills at ₹0), manufacture date after expiry, selling price above MRP — all accepted | Rejected, with the problem shown next to the field |
| Re-using a batch number created a second batch with the same number | You're asked whether to top up the existing batch (with a warning if the expiry differs) |
| Medicine, batch and stock were saved in 3 separate commits (an error left empty records) | One transaction: `db.add_stock_entry()` |

### App-wide
| Problem before | Now |
|---|---|
| **Admin couldn't see Inventory** (the role lacked `view_stock`) | Fixed; admin is always a superset of the other roles |
| `QTimer` was never imported in `main.py`, so right after login the app raised `NameError` and **the 24-hour and on-exit backups were never scheduled** | Fixed. Backups now use SQLite's backup API, which is safe while the database is open |
| The login window stayed open behind the main window | Closed on sign-in |
| Closing the window any way other than logging out could crash later | The idle-logout monitor is detached on close |
| Bills made between midnight and 5:30 AM IST were counted on the previous day | All date filters use local time |

### Settings that were saved but never used
Low stock threshold, Expiry alert days, GST enabled and Currency symbol were
stored and then ignored. They're now applied: as the default minimum stock for
new medicines, in the dashboard and inventory expiry alerts, when billing
(0% GST when off), and on amounts shown in the app.

### Billing
- Quantity and discount are editable on each line. Before, the only way to sell 10 was to double-click 10 times, and edits to the table's Qty cell were silently ignored.
- When the earliest-expiry batch runs out, adding more moves on to the next batch automatically (FIFO).
- **Credit sales were recorded as fully paid**, because "Amount paid" was pre-filled with the total. They now default to ₹0 paid, need a customer name, and show up under Pending credit.
- Change to return is calculated; underpayment marks the bill Partial.
- The customer record is saved in the same transaction as the bill, and repeat customers are matched by mobile number instead of being duplicated.
- "Split" was removed: it was saved exactly like Cash.
- **CGST + SGST didn't add up to the tax** on about half of all amounts (each half was rounded up separately). Fixed, with half-up rounding to the paisa.

### Returns, inventory, reports, users, suppliers
- **Voiding an invoice after a partial return restocked the returned items a second time.** This is now refused. Return quantities are also checked in the data layer.
- Restock defaults to *Discard* for damaged items, patient reactions and expired items. Before, it always defaulted to *Restock*.
- Inventory: Edit medicine (including schedule and *Discontinued*), Edit batch, and Adjust stock (logged with a reason) were added. Other screens told users to do these things in Inventory, but there was no way to. The GST% column always showed "-"; it now shows the rate.
- **Cashiers could recall/archive batches and open GST, stock-value and the Schedule H1/narcotics registers (patient data).** These now require the right role.
- Reports re-run when opened (before, they showed figures from login time). Every tab has CSV export. The sales CSV wrote customer IDs instead of names.
- "Expiring soon" no longer counts already-expired batches, and stock counts ignore expired and recalled batches.
- Invoice and return numbers skip numbers already in use (changing the invoice prefix or start number used to make saving a bill fail).
- The last active admin can't be deactivated or demoted.
- Supplier names match case-insensitively, contact details are kept, and debit notes are supported.

### Mobile API server (`medbill_server`)
- Crashed after the first request or two (the SQLite connection was shared across threads). It now opens one connection per request.
- Admin got 403 on stock endpoints (see the permissions fix above).
- Login now enforces the lockout and the first-login password change, as the desktop does.
- Stock entry validates its input and is atomic (a negative quantity used to leave orphan records and return a 500).
- The JWT signing secret is no longer hard-coded. It comes from `MEDBILL_JWT_SECRET`, or a random key generated on first start.
- Mobile app: a wrong password showed "Session expired"; it now shows the real message.

---

## 2. Design changes

- **Design system** (`ui/theme.py`, `ui/components.py`, `ui/icons.py`): one stylesheet, shared Page/Card/Field/Table/Toast components, a line-icon set, and button hierarchy (one primary action per screen). Drop shadows were removed because they blur text at 125%/150% Windows scaling.
- **Navigation**: grouped sidebar (Sales / Stock / Insights / Admin) with icons, status bar, **Ctrl+1–9** to switch screens, **F1** for a shortcut list, and a warning before discarding an unsaved bill.
- **Dashboard**: clickable KPI tiles that open the matching filtered list, a 7-day sales chart, a prioritised *Needs attention* list, recent bills, and a setup checklist for new installs.
- **Billing**: keyboard-first (F2 search → ↓/Enter add → +/− quantity → F8 payment → Ctrl+S save), segmented payment buttons, and a large total.
- **Stock Entry**: step-by-step cards (medicine → batch & price), a context panel showing current batches and other names, and "Received recently". The supplier/manufacturer you entered are kept for the next line from the same invoice, and suppliers and manufacturers autocomplete.
- **Tables**: read-only, sortable (numbers and dates sort correctly), status pills, empty-state messages, and Enter/double-click to open.
- **Feedback**: routine saves show a brief toast instead of an OK popup; destructive actions ask with a clearly labelled red button.
- **Login**: two-panel layout, inline errors, and the default-password hint shown only until it's changed.

## 3. Upgrade notes

- No database migration is needed; existing `medbill.db` files work as they are.
- `requirements.txt` now allows `PySide6>=6.7.2` (6.7.2 doesn't install on Python 3.13).
- `build.spec` adds `PySide6.QtSvg`, and the new `assets/ui/*.svg` files ship inside `assets`.
- Invoice PDFs are now saved to `Documents\MedBill Invoices\`.
- After upgrading the server, phones need to log in again (new signing key).

# PharmAssist — Product Owner Assessment: Market Positioning & Gap Analysis

## Verdict

**Not best-in-market, and honest about why.** PharmAssist has genuinely
unusual engineering quality for its stage — atomic transactions with
proven rollback, real Schedule H/H1/X compliance tracking (most budget
pharmacy software skips this entirely), alias-aware search backed by the
actual government medicine list, and 67 passing automated tests. That's
more rigor than most single-store pharmacy software ships with.

But "best in market" is measured against Marg ERP, RetailGraph, GoFrugal
Pharmacy, and Vasyerp — mature products with a decade of refinement,
support teams, and feature breadth this hasn't had time to build. The gap
isn't in code quality; it's in **product completeness and polish**.

---

## Gap Analysis by Category

### 1. Design & Branding
| Have | Missing |
|---|---|
| A real logo, cohesive teal/slate design system, elevation/shadows | No first-run setup wizard — a new pharmacy owner lands on a login screen with `admin/admin123` and has to know to change it |
| DPI-aware, screen-size-aware windows | No dark mode; no accessibility pass (screen reader labels, keyboard-only navigation audit) |

### 2. UI/UX
| Have | Missing |
|---|---|
| Alias-aware live search, color-coded expiry, resizable/scrollable forms | **No Settings screen** — pharmacy name, GSTIN, drug license, invoice prefix, thresholds are only editable via raw SQL. This is the single most glaring gap for a "real product." |
| Role-based sidebar | **No User Management screen** — adding a cashier or stock operator login requires SQL. |
| F2/Ctrl+S shortcuts work | F4 (new bill), F8 (payment), Ctrl+P (print), Esc (cancel) are documented in the UX spec but never wired |
| Confirmation dialogs on destructive actions | No undo for any action; no "are you sure" on bulk import |

### 3. Database Schema
| Have | Missing |
|---|---|
| Proper foreign keys, indexes on hot paths, audit trail (`activity_log`, `inventory_log`) | No `updated_at` timestamps on `medicines`/`batches` (only `created_at`) — can't tell when a price was last changed |
| Compliance registers (H1, narcotics) with correct running-balance math | No price history table — GST audits often want to see historical selling price, not just current |
| Multi-store-ready in principle (documented) | No `store_id` anywhere yet — genuinely single-store only |
| Transaction support (`db.transaction()`) | No soft-delete pattern — "deleting" a medicine isn't really supported, only `Discontinued` status |

### 4. User-Friendliness
| Have | Missing |
|---|---|
| Search that doesn't require exact names | No onboarding — first login gives you an empty dashboard with no guidance |
| Clear error messages on validation failures | No "getting started" checklist (add your first medicine, set up your store details, add staff) |
| Compliance caveats documented in-app (NLEM caveats shown before loading) | No contextual help/tooltips beyond a few `setToolTip()` calls |

### 5. Purpose Clarity
The product **does** know what it is — a single-store retail pharmacy
billing tool — and doesn't try to be a hospital system or a distributor
platform. That focus is a strength, not a gap. Commercial competitors
often bloat into "one tool for everything" and confuse their own users;
PharmAssist's tight scope is worth preserving, not fixing.

### 6. Security
| Have | Missing |
|---|---|
| Hashed + salted passwords, role-based permissions | **No forced password change on first login** — `admin/admin123` can persist indefinitely if nobody thinks to change it |
| Prescription enforcement for Schedule H/H1/X | No session timeout/auto-lock; no failed-login rate limiting; no 2FA option |

### 7. Business Completeness
| Have | Missing |
|---|---|
| Billing, Returns, Stock Entry, Bulk Import, Suppliers, Reports, Compliance, Recalls | **No formal Purchase Invoice module** — stock currently comes in via Stock Entry/Bulk Import without a proper purchase-order-to-invoice-to-GST-input-credit trail, which real pharmacies need for GST filing |
| GST calculation, HSN-wise summary | No GST e-invoicing (IRN generation) — required once turnover crosses the threshold |
| Reorder suggestions, ABC analysis | No loyalty/CRM, no scheme/trade discounts ("buy 10 get 1 free" — very common from distributors) |

### 8. Integrations & Ecosystem
| Have | Missing |
|---|---|
| Mobile stock-management app + API server (built, needs your own deployment) | No payment gateway (UPI/card auto-reconciliation is manual today) |
| Excel import for vendor stock lists | No WhatsApp/SMS invoice delivery; no accounting software export (Tally, Zoho Books) |

---

## Prioritized Roadmap

**Built this session** (see below): Settings screen, User Management
screen, forced password change on first login. These three close the
single biggest "this doesn't feel like a real product" gap — a store
owner should never need SQL to configure their own pharmacy or staff.

**Next priority** (not built this session, highest value after the above):
1. Purchase Invoice module with proper supplier-ledger integration
2. Session timeout + login rate limiting
3. GST e-invoicing (IRN) once you're near the turnover threshold
4. Price history tracking

**Later** (real value, bigger lift, sequence after the above):
5. Scheme/trade discounts in the GST engine
6. WhatsApp/SMS invoice delivery
7. Multi-store support (schema is documented-ready; not implemented)
8. Onboarding wizard / first-run checklist

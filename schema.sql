-- PharmAssist - SQLite Schema
PRAGMA foreign_keys = ON;

-- ================= USERS =================
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'cashier', 'stock_operator')),
    full_name TEXT,
    active INTEGER DEFAULT 1,
    must_change_password INTEGER DEFAULT 0,  -- forces a password change on next login
    failed_login_attempts INTEGER DEFAULT 0,
    locked_until TEXT,  -- NULL = not locked; a datetime string while a lockout is active
    created_at TEXT DEFAULT (datetime('now'))
);

-- ================= SETTINGS (single-row store config) =================
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    pharmacy_name TEXT,
    gst_number TEXT,
    drug_license_number TEXT,
    owner_name TEXT,
    address TEXT,
    phone TEXT,
    email TEXT,
    invoice_prefix TEXT DEFAULT 'INV',
    invoice_start_number INTEGER DEFAULT 1,
    gst_enabled INTEGER DEFAULT 1,
    printer_mode TEXT DEFAULT 'A4',           -- 'A4' or 'THERMAL'
    low_stock_threshold INTEGER DEFAULT 20,
    expiry_alert_days INTEGER DEFAULT 90,
    currency_symbol TEXT DEFAULT '₹'
);

-- ================= MEDICINE MASTER =================
CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_name TEXT NOT NULL,
    generic_name TEXT,
    brand_name TEXT,
    barcode TEXT UNIQUE,
    hsn_code TEXT,
    category TEXT,
    -- OTC = no restriction. Schedule H/H1 = prescription required (H1 additionally
    -- needs a register entry per the Drugs & Cosmetics Rules). Schedule X = narcotic/
    -- psychotropic, requires the stricter NDPS Act register. Schedule G is included
    -- for completeness (hazardous substances requiring a caution label) but is not
    -- separately enforced here.
    schedule_type TEXT DEFAULT 'OTC'
        CHECK (schedule_type IN ('OTC','Schedule H','Schedule H1','Schedule X','Schedule G')),
    requires_prescription INTEGER DEFAULT 0,   -- 1 for H / H1 / X; kept as its own flag so
                                                -- billing can check one boolean instead of
                                                -- string-comparing schedule_type everywhere
    gst_rate REAL DEFAULT 12.0,
    discount_allowed REAL DEFAULT 0,
    minimum_stock INTEGER DEFAULT 10,
    storage_location TEXT,
    box_number TEXT,
    status TEXT DEFAULT 'Active' CHECK (status IN ('Active','Discontinued')),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_medicines_name ON medicines(medicine_name);
CREATE INDEX IF NOT EXISTS idx_medicines_barcode ON medicines(barcode);

-- ================= MEDICINE ALIASES (brand <-> generic <-> alt spelling) =================
-- Lets one medicine record be found under whichever name the customer or
-- staff uses. e.g. medicine_name='Paracetamol 500mg Tablet' can carry
-- aliases 'Dolo 650', 'Crocin Advance', 'Calpol' (brand), or 'PCM',
-- 'Acetaminophen' (generic/alt spelling) -- searching ANY of those finds
-- the same underlying stock record.
CREATE TABLE IF NOT EXISTS medicine_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id INTEGER NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    alias_type TEXT DEFAULT 'brand' CHECK (alias_type IN ('brand','generic','alt_spelling','other'))
);
CREATE INDEX IF NOT EXISTS idx_medicine_aliases_alias ON medicine_aliases(alias);
CREATE INDEX IF NOT EXISTS idx_medicine_aliases_medicine ON medicine_aliases(medicine_id);

-- ================= BATCHES (one medicine -> many batches) =================
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id INTEGER NOT NULL REFERENCES medicines(id) ON DELETE CASCADE,
    batch_number TEXT,
    manufacturer TEXT,
    manufacture_date TEXT,
    expiry_date TEXT NOT NULL,
    supplier TEXT,
    purchase_price REAL DEFAULT 0,
    selling_price REAL DEFAULT 0,
    mrp REAL DEFAULT 0,
    quantity INTEGER NOT NULL DEFAULT 0,
    free_quantity INTEGER NOT NULL DEFAULT 0,  -- scheme/trade discount units received free
                                                -- (e.g. distributor's "buy 10 get 1 free") --
                                                -- already included in `quantity` (sellable
                                                -- stock is the same regardless of how it was
                                                -- priced); kept separately so the true cost
                                                -- per sellable unit can be computed as
                                                -- (purchase_price * quantity) / (quantity + free_quantity)
    archived INTEGER DEFAULT 0,
    recalled INTEGER DEFAULT 0,        -- 1 = pulled for safety; excluded from billing
                                        -- regardless of expiry/quantity. See `recalls` table
                                        -- for the reason/date/who-recalled-it audit trail.
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_batches_medicine ON batches(medicine_id);
CREATE INDEX IF NOT EXISTS idx_batches_expiry ON batches(expiry_date);

-- ================= CUSTOMERS =================
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    mobile TEXT,
    address TEXT,
    gst_number TEXT,
    customer_type TEXT DEFAULT 'Walk-in',   -- Walk-in / Registered
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_customers_mobile ON customers(mobile);

-- ================= SALES (invoice header) =================
CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_number TEXT UNIQUE NOT NULL,
    customer_id INTEGER REFERENCES customers(id),
    doctor_name TEXT,
    prescription_number TEXT,
    subtotal REAL NOT NULL DEFAULT 0,
    discount_total REAL NOT NULL DEFAULT 0,
    cgst_total REAL NOT NULL DEFAULT 0,
    sgst_total REAL NOT NULL DEFAULT 0,
    grand_total REAL NOT NULL DEFAULT 0,
    payment_method TEXT,                 -- Cash / UPI / Card / Credit / Split
    payment_status TEXT DEFAULT 'Paid',  -- Paid / Credit / Partial
    amount_paid REAL DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now')),
    voided INTEGER DEFAULT 0,
    void_reason TEXT,
    voided_by INTEGER REFERENCES users(id),
    voided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(created_at);

-- ================= SALE ITEMS =================
CREATE TABLE IF NOT EXISTS sale_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    quantity INTEGER NOT NULL,
    rate REAL NOT NULL,
    gst_rate REAL NOT NULL,
    discount_pct REAL DEFAULT 0,
    tax_amount REAL NOT NULL,
    total REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(sale_id);

-- ================= PURCHASES (header) =================
CREATE TABLE IF NOT EXISTS purchases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id INTEGER REFERENCES suppliers(id),   -- links to the ledger; nullable for ad-hoc purchases
    supplier_name TEXT NOT NULL,
    supplier_gst_number TEXT,
    invoice_number TEXT,
    invoice_date TEXT,
    total_amount REAL DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);

-- ================= PURCHASE ITEMS =================
CREATE TABLE IF NOT EXISTS purchase_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    batch_id INTEGER REFERENCES batches(id),
    quantity INTEGER NOT NULL,
    purchase_price REAL NOT NULL,
    gst_rate REAL DEFAULT 0
);

-- ================= INVENTORY TRANSACTION LOG =================
CREATE TABLE IF NOT EXISTS inventory_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    change_qty INTEGER NOT NULL,       -- positive = stock in, negative = stock out
    reason TEXT NOT NULL,              -- 'SALE', 'PURCHASE', 'ADJUSTMENT', 'ARCHIVE_EXPIRED'
    reference_id INTEGER,              -- sale_id or purchase_id
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);

-- ================= ACTIVITY LOG (audit trail) =================
CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    action TEXT NOT NULL,              -- LOGIN, BILL_DELETED, STOCK_UPDATED, PRICE_CHANGED...
    details TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

-- ================= RETURNS / REFUNDS =================
CREATE TABLE IF NOT EXISTS returns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    return_number TEXT UNIQUE NOT NULL,
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    reason TEXT NOT NULL,              -- Wrong medicine / Patient reaction / Damaged / Expired / Other
    refund_method TEXT,                -- Cash / UPI / Card / Credit Note
    refund_amount REAL NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_returns_sale ON returns(sale_id);

CREATE TABLE IF NOT EXISTS return_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    return_id INTEGER NOT NULL REFERENCES returns(id) ON DELETE CASCADE,
    sale_item_id INTEGER NOT NULL REFERENCES sale_items(id),
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    quantity INTEGER NOT NULL,
    rate REAL NOT NULL,
    gst_rate REAL NOT NULL,
    tax_amount REAL NOT NULL,
    total REAL NOT NULL,
    restocked INTEGER NOT NULL DEFAULT 1   -- 0 if medicine was destroyed/not fit for resale
);

-- ================= SUPPLIER LEDGER (accounts payable) =================
CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    gst_number TEXT,
    phone TEXT,
    address TEXT,
    opening_balance REAL DEFAULT 0,   -- what you owed them before using this system
    created_at TEXT DEFAULT (datetime('now'))
);

-- transaction_type: 'PURCHASE' increases what you owe, 'PAYMENT' decreases it,
-- 'DEBIT_NOTE' decreases it (e.g. returned goods to supplier)
CREATE TABLE IF NOT EXISTS supplier_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('PURCHASE','PAYMENT','DEBIT_NOTE')),
    reference_id INTEGER,             -- purchases.id when transaction_type = 'PURCHASE'
    amount REAL NOT NULL,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_supplier_txn_supplier ON supplier_transactions(supplier_id);

-- ================= OFFLINE SYNC QUEUE =================
-- Populated by the desktop client for actions performed while the future
-- central server (see README "Client-Server Migration") is unreachable.
-- Not used yet in the single-PC/SQLite setup; safe to leave empty.
CREATE TABLE IF NOT EXISTS sync_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL,         -- 'sale', 'stock_entry', 'return', 'supplier_payment', ...
    payload TEXT NOT NULL,             -- JSON snapshot of the record to replay against the API
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','SYNCED','FAILED')),
    error_message TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    synced_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_queue_status ON sync_queue(status);

-- ================= COMPLIANCE: SCHEDULE H1 REGISTER =================
-- Rule 65(11A) of the Drugs & Cosmetics Rules requires a separate register
-- for Schedule H1 drugs (certain antibiotics/habit-forming drugs), retained
-- for 3 years, recording the prescriber and patient for every sale.
-- IMPORTANT: this app provides the structured fields commonly required —
-- it is not legal advice, and exact register format/retention requirements
-- should be confirmed with your State Drug Control authority.
CREATE TABLE IF NOT EXISTS schedule_h1_register (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    quantity INTEGER NOT NULL,
    patient_name TEXT NOT NULL,
    doctor_name TEXT NOT NULL,
    doctor_registration_no TEXT NOT NULL,
    prescription_number TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_h1_register_sale ON schedule_h1_register(sale_id);

-- ================= COMPLIANCE: NARCOTICS (SCHEDULE X / NDPS) REGISTER =================
-- The NDPS Act / Schedule X requires a stricter register than H1, typically
-- including a running balance and an ID reference for the patient. As above:
-- structured fields provided in good faith, not a substitute for legal
-- guidance on your state's exact register requirements.
CREATE TABLE IF NOT EXISTS narcotics_register (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    quantity INTEGER NOT NULL,
    balance_after INTEGER NOT NULL,       -- running stock balance at time of dispense
    patient_name TEXT NOT NULL,
    patient_id_reference TEXT NOT NULL,   -- e.g. ID type + last 4 digits; pharmacist's note
    doctor_name TEXT NOT NULL,
    doctor_registration_no TEXT NOT NULL,
    prescription_number TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_narcotics_register_sale ON narcotics_register(sale_id);

-- ================= DRUG RECALLS =================
CREATE TABLE IF NOT EXISTS recalls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    batch_id INTEGER REFERENCES batches(id),   -- NULL = every batch of this medicine recalled
    reason TEXT NOT NULL,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_recalls_medicine ON recalls(medicine_id);

-- ================= 2.0: CUSTOMER CREDIT PAYMENTS =================
-- Money a credit customer pays later against their outstanding bills.
CREATE TABLE IF NOT EXISTS customer_payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    amount REAL NOT NULL CHECK (amount > 0),
    method TEXT NOT NULL DEFAULT 'Cash',      -- Cash / UPI / Card
    reference TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_customer_payments_customer ON customer_payments(customer_id);

-- ================= 2.0: RETURNS TO SUPPLIER (expired / damaged stock) =================
CREATE TABLE IF NOT EXISTS supplier_returns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    debit_amount REAL NOT NULL DEFAULT 0,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS supplier_return_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    return_id INTEGER NOT NULL REFERENCES supplier_returns(id) ON DELETE CASCADE,
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    quantity INTEGER NOT NULL,
    rate REAL NOT NULL
);

-- ================= 2.0: DAY-END CLOSING =================
CREATE TABLE IF NOT EXISTS day_closings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    close_date TEXT UNIQUE NOT NULL,           -- local YYYY-MM-DD
    expected_cash REAL NOT NULL,
    counted_cash REAL NOT NULL,
    difference REAL NOT NULL,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);

-- ================= 2.0: APP METADATA (setup wizard state, schema version) =================
CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_customers_name ON customers(name);
CREATE INDEX IF NOT EXISTS idx_purchases_supplier ON purchases(supplier_id);
CREATE INDEX IF NOT EXISTS idx_activity_log_date ON activity_log(created_at);

-- ================= 2.0.1: HELD (PARKED) BILLS =================
-- Bills put on hold at the counter. Saved so they survive the app closing;
-- stock is re-checked when a held bill is finally saved.
CREATE TABLE IF NOT EXISTS held_bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payload TEXT NOT NULL,          -- JSON snapshot of the cart and customer fields
    customer TEXT,
    total REAL DEFAULT 0,
    lines INTEGER DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);

-- ================= 2.1 (PharmAssist): doctors, prescriptions, refills, loyalty =================
CREATE TABLE IF NOT EXISTS doctors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    registration_no TEXT,
    clinic TEXT,
    phone TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_doctors_name ON doctors(name COLLATE NOCASE);

-- Prescription photos are stored INSIDE the database (resized JPEG), so a
-- backup file always carries them.
CREATE TABLE IF NOT EXISTS prescription_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER REFERENCES sales(id),
    customer_id INTEGER REFERENCES customers(id),
    image BLOB NOT NULL,
    mime TEXT DEFAULT 'image/jpeg',
    note TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_rx_images_sale ON prescription_images(sale_id);

-- A chronic patient's regular medicine: remind them before it runs out.
CREATE TABLE IF NOT EXISTS refill_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    medicine_id INTEGER NOT NULL REFERENCES medicines(id),
    every_days INTEGER NOT NULL CHECK (every_days BETWEEN 1 AND 365),
    active INTEGER NOT NULL DEFAULT 1,
    last_reminded_at TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE (customer_id, medicine_id)
);

CREATE TABLE IF NOT EXISTS loyalty_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    sale_id INTEGER REFERENCES sales(id),
    points INTEGER NOT NULL,              -- + earned, - redeemed / reversed
    reason TEXT NOT NULL,                 -- EARNED / REDEEMED / RETURN / ADJUSTMENT
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_loyalty_customer ON loyalty_ledger(customer_id);

-- 2.2: indexes found missing by a load test with a year of data (58k bills,
-- 4k customers). Without them the Customers screen took 46 s to open and the
-- refill check ~2 s. CREATE INDEX IF NOT EXISTS also upgrades existing databases.
CREATE INDEX IF NOT EXISTS idx_sales_customer ON sales(customer_id);
CREATE INDEX IF NOT EXISTS idx_sale_items_medicine ON sale_items(medicine_id);
CREATE INDEX IF NOT EXISTS idx_sale_items_batch ON sale_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_inventory_log_batch ON inventory_log(batch_id);
CREATE INDEX IF NOT EXISTS idx_return_items_return ON return_items(return_id);
CREATE INDEX IF NOT EXISTS idx_return_items_sale_item ON return_items(sale_item_id);
CREATE INDEX IF NOT EXISTS idx_purchase_items_purchase ON purchase_items(purchase_id);
CREATE INDEX IF NOT EXISTS idx_purchase_items_batch ON purchase_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_loyalty_sale ON loyalty_ledger(sale_id);
CREATE INDEX IF NOT EXISTS idx_rx_images_customer ON prescription_images(customer_id);
CREATE INDEX IF NOT EXISTS idx_refill_plans_active ON refill_plans(active, customer_id);

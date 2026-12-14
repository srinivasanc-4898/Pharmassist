"""
db.py - Central SQLite access layer for PharmAssist.

All modules should go through Database(), never open sqlite3 connections
directly. Keeping every query in one place makes it easy to later swap
SQLite for PostgreSQL (see README "Scaling up" section).
"""
import sqlite3
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path


def app_data_dir() -> Path:
    """Where the live database lives (writable, survives app updates).
    MEDBILL_DATA_DIR overrides it (used by --self-test, and handy for a
    portable install on a USB drive)."""
    override = (os.environ.get("PHARMASSIST_DATA_DIR") or os.environ.get("MEDBILL_DATA_DIR") or "").strip()
    if override:
        d = Path(override)
        d.mkdir(parents=True, exist_ok=True)
        return d
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", str(Path.home()))
    else:
        base = str(Path.home())
    d = Path(base) / "PharmAssist"
    legacy = Path(base) / "MedBillPro"   # folder used before the rename to PharmAssist
    if not d.exists() and (legacy / "medbill.db").exists():
        # First start after upgrading: COPY (never move) the old data across,
        # so the old folder stays as an extra safety copy.
        import shutil
        shutil.copytree(legacy, d)
    d.mkdir(parents=True, exist_ok=True)
    return d


DB_PATH = app_data_dir() / "medbill.db"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"


class Database:
    """
    Singleton for normal app use: Database() with no args always returns
    the same connection to the real on-disk database.

    For tests, pass an explicit db_path (Database(db_path=...)) to get an
    isolated, non-singleton instance pointed at a throwaway file -- this
    never touches or is affected by the real app database. See tests/conftest.py.
    """
    _instance = None

    def __new__(cls, db_path=None):
        if db_path is not None:
            instance = super().__new__(cls)
            instance._init(db_path)
            return instance
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init(None)
        return cls._instance

    @classmethod
    def reset_singleton(cls):
        """Test/dev use only: forces the next Database() call to reinitialize."""
        cls._instance = None

    def _init(self, db_path):
        self._db_path = Path(db_path) if db_path is not None else DB_PATH
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._in_transaction = False
        first_run = not self._db_path.exists()
        self.conn = sqlite3.connect(str(self._db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # The desktop app and the mobile API server can share this file.
        # Without a busy timeout, a write from one while the other is mid-
        # write fails instantly with "database is locked" instead of
        # waiting a moment for the lock to clear.
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self._apply_schema()
        if first_run:
            self._seed_defaults()
        try:
            self.stamp_version()
        except sqlite3.Error:
            pass

    # Columns added after a table first shipped. CREATE TABLE IF NOT EXISTS
    # can't add columns to an existing database, so they're added here --
    # this is what lets a 1.x / 2.0 database open in 2.1 with no manual step.
    MIGRATIONS = [
        ("batches", "trade_discount", "REAL DEFAULT 0"),      # 2.1.1: supplier's discount % on this batch
        ("settings", "round_off", "INTEGER DEFAULT 1"),
        ("settings", "cashier_max_discount", "REAL DEFAULT 10"),
        ("settings", "upi_id", "TEXT"),
        ("settings", "language", "TEXT DEFAULT 'en'"),
        ("settings", "auto_print", "INTEGER DEFAULT 0"),
        ("settings", "printer_name", "TEXT"),
        ("settings", "loyalty_enabled", "INTEGER DEFAULT 0"),
        ("settings", "loyalty_rupees_per_point", "REAL DEFAULT 100"),
        ("settings", "loyalty_point_value", "REAL DEFAULT 1"),
        ("settings", "loyalty_min_redeem", "INTEGER DEFAULT 50"),
        ("settings", "near_expiry_days", "INTEGER DEFAULT 90"),
        ("sales", "round_off", "REAL DEFAULT 0"),
        ("sales", "points_redeemed", "INTEGER DEFAULT 0"),
        ("sales", "points_value", "REAL DEFAULT 0"),
        ("sales", "doctor_id", "INTEGER"),
        ("customers", "credit_limit", "REAL DEFAULT 0"),
        ("customers", "date_of_birth", "TEXT"),
        ("purchases", "cancelled", "INTEGER DEFAULT 0"),
        ("purchases", "cancel_reason", "TEXT"),
        ("purchases", "cancelled_at", "TEXT"),
        ("settings", "auto_lock_minutes", "INTEGER DEFAULT 15"),   # 2.2: 0 = never lock
    ]

    def _apply_schema(self):
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            self.conn.executescript(f.read())
        for table, column, ddl in self.MIGRATIONS:
            cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        # indexes on columns that only exist after the migrations above
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_sales_doctor ON sales(doctor_id)")
        self.conn.commit()

    def close(self):
        """Test/dev use only: closes the underlying sqlite3 connection."""
        self.conn.close()

    def _seed_defaults(self):
        # Default settings row
        self.conn.execute(
            "INSERT OR IGNORE INTO settings (id, pharmacy_name) VALUES (1, 'My Pharmacy')"
        )
        # Default admin user: username=admin password=admin123, MUST be
        # changed on first login (must_change_password=1) -- a comment
        # here previously claimed this was already enforced; it wasn't.
        # See ui/login_window.py's post-login check for the actual gate.
        from auth import hash_password
        self.conn.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, role, full_name, must_change_password) "
            "VALUES (?, ?, 'admin', 'Administrator', 1)",
            ("admin", hash_password("admin123")),
        )
        self.conn.commit()

    # ---------- generic helpers ----------
    def query(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        return cur.fetchall()

    def query_one(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        return cur.fetchone()

    def execute(self, sql, params=()):
        cur = self.conn.execute(sql, params)
        if not self._in_transaction:
            self.conn.commit()
        return cur.lastrowid

    @contextmanager
    def transaction(self):
        """
        Groups multiple execute() calls into one atomic unit: either all of
        them commit together, or none do. Use for multi-step business
        operations where a failure partway through must not leave orphaned
        data -- e.g. billing a sale is sale row + sale_items + stock
        deductions + compliance register entries; without this, an error on
        step 3 of 5 would leave a sale on the books with some items billed,
        some stock deducted, and some not, since execute() otherwise commits
        after every single call.

        Nested use collapses into the outer transaction (only the outermost
        commits/rolls back), so code that already runs inside a transaction
        can safely call another method that also opens one.

        Usage:
            with db.transaction():
                db.execute(...)
                db.execute(...)
                # if anything raises here, both statements above roll back
        """
        already_in_transaction = self._in_transaction
        self._in_transaction = True
        try:
            yield self
            if not already_in_transaction:
                self.conn.commit()
        except Exception:
            if not already_in_transaction:
                self.conn.rollback()
            raise
        finally:
            self._in_transaction = already_in_transaction

    def executemany(self, sql, seq_of_params):
        cur = self.conn.executemany(sql, seq_of_params)
        self.conn.commit()
        return cur.rowcount

    def log_activity(self, user_id, action, details=""):
        self.execute(
            "INSERT INTO activity_log (user_id, action, details) VALUES (?, ?, ?)",
            (user_id, action, details),
        )

    # ---------- inventory helpers ----------
    def search_medicines(self, text, limit=30):
        """
        Single search function used by both Billing and Stock Entry, so
        typing part of a BRAND name, the GENERIC/chemical name, a
        registered alias, or the medicine's CATEGORY all resolve to the
        same underlying medicine. Matches (in this order of relevance):
        medicine_name prefix, medicine_name contains, generic_name,
        brand_name, batch number, category, and anything in
        medicine_aliases (brand/generic/alt spelling).
        Returns distinct medicines, best match first.

        Uses NAMED parameters (:prefix, :like, ...) rather than positional
        `?` on purpose -- this query binds the same few values many times
        over, and an earlier version of this method had a real bug where
        one positional `?` silently received the wrong variable (barcode
        search got an unwrapped exact-match string instead of a wildcarded
        LIKE pattern) because two params of the same length are easy to
        miscount by eye. Named params make that class of bug impossible:
        each placeholder says exactly what value it wants.
        """
        text = (text or "").strip()
        if not text:
            return []
        params = {
            "prefix": f"{text}%",
            "like": f"%{text}%",
            "exact": text,
            "limit": limit,
        }
        rows = self.query(
            """
            SELECT m.*,
                   CASE
                       WHEN m.medicine_name LIKE :prefix THEN 1
                       WHEN m.medicine_name LIKE :like THEN 2
                       WHEN m.generic_name LIKE :like OR m.brand_name LIKE :like THEN 3
                       WHEN EXISTS (SELECT 1 FROM medicine_aliases a
                                    WHERE a.medicine_id = m.id AND a.alias LIKE :like) THEN 4
                       WHEN EXISTS (SELECT 1 FROM batches b
                                    WHERE b.medicine_id = m.id AND b.batch_number LIKE :like) THEN 5
                       WHEN m.category LIKE :like THEN 6
                       ELSE 9
                   END AS match_rank
            FROM medicines m
            WHERE m.status = 'Active' AND (
                m.medicine_name LIKE :like OR m.generic_name LIKE :like OR m.brand_name LIKE :like
                OR m.barcode LIKE :like OR CAST(m.id AS TEXT) = :exact OR m.category LIKE :like
                OR EXISTS (SELECT 1 FROM medicine_aliases a WHERE a.medicine_id = m.id AND a.alias LIKE :like)
                OR EXISTS (SELECT 1 FROM batches b WHERE b.medicine_id = m.id AND b.batch_number LIKE :like)
            )
            ORDER BY match_rank ASC, m.medicine_name ASC
            LIMIT :limit
            """,
            params,
        )
        return rows

    def get_or_create_medicine_by_name(self, medicine_name, generic_name="", gst_rate=12.0,
                                        hsn_code="", schedule_type="OTC", minimum_stock=None):
        """
        Case-insensitive exact match on medicine_name; creates a new medicine
        record if none exists. Used by bulk import so re-running an import
        (or importing overlapping vendor lists) tops up existing medicines
        instead of creating duplicates for the same drug.
        """
        existing = self.query_one(
            "SELECT * FROM medicines WHERE LOWER(medicine_name) = LOWER(?)", (medicine_name,)
        )
        if existing:
            return existing["id"], False
        if minimum_stock is None:
            minimum_stock = self.default_minimum_stock()
        requires_rx = 1 if schedule_type in ("Schedule H", "Schedule H1", "Schedule X") else 0
        medicine_id = self.execute(
            """INSERT INTO medicines (medicine_name, generic_name, gst_rate, hsn_code,
                                       schedule_type, requires_prescription, minimum_stock)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (medicine_name, generic_name, gst_rate, hsn_code, schedule_type, requires_rx, minimum_stock),
        )
        return medicine_id, True

    def seed_nlem_medicines(self):
        """
        Seeds India's National List of Essential Medicines (NLEM 2022) --
        see utils/nlem_2022.py for source, caveats, and why schedule_type
        defaults to 'Schedule H' here (conservative default, not an
        official classification -- read the module docstring).

        Safe to call more than once: reuses get_or_create_medicine_by_name,
        so medicines already present (whether from a prior seed run or
        added manually/via Stock Entry/bulk import under the same name)
        are left alone rather than duplicated. Returns the count actually
        created (not the total NLEM list size).
        """
        from utils.nlem_2022 import NLEM_2022_MEDICINES
        created = 0
        for generic_name, category in NLEM_2022_MEDICINES:
            medicine_id, was_created = self.get_or_create_medicine_by_name(
                generic_name, generic_name=generic_name, schedule_type="Schedule H",
            )
            if was_created:
                self.execute("UPDATE medicines SET category = ? WHERE id = ?", (category, medicine_id))
                created += 1
        return created

    def add_medicine_alias(self, medicine_id, alias, alias_type="brand"):
        alias = alias.strip()
        if not alias:
            return None
        existing = self.query_one(
            "SELECT id FROM medicine_aliases WHERE medicine_id = ? AND alias = ?",
            (medicine_id, alias),
        )
        if existing:
            return existing["id"]
        return self.execute(
            "INSERT INTO medicine_aliases (medicine_id, alias, alias_type) VALUES (?, ?, ?)",
            (medicine_id, alias, alias_type),
        )

    def aliases_for_medicine(self, medicine_id):
        return self.query(
            "SELECT * FROM medicine_aliases WHERE medicine_id = ? ORDER BY alias_type, alias",
            (medicine_id,),
        )

    def remove_medicine_alias(self, alias_id):
        self.execute("DELETE FROM medicine_aliases WHERE id = ?", (alias_id,))

    def available_batches_for_medicine(self, medicine_id):
        """Non-expired, non-archived, non-recalled batches with stock, oldest expiry first (FIFO)."""
        today = datetime.now().strftime("%Y-%m-%d")
        return self.query(
            """SELECT * FROM batches
               WHERE medicine_id = ? AND archived = 0 AND recalled = 0 AND quantity > 0
                     AND expiry_date >= ?
               ORDER BY expiry_date ASC""",
            (medicine_id, today),
        )

    def adjust_batch_stock(self, batch_id, delta, reason, reference_id=None, user_id=None):
        """
        delta negative = stock out (sale), positive = stock in (purchase).
        ADDS delta to whatever quantity is already on the row -- so when
        creating a brand-new batch, insert it with quantity=0 and call this
        to set the real starting quantity. Inserting the real quantity AND
        then calling this double-counts it (a real bug fixed in
        stock_entry_widget.py/sample_data.py -- see git history/README).

        Raises ValueError if the result would go negative. Physical stock
        can never be negative, so this is enforced here at the data layer
        rather than relying on every caller to check first -- callers that
        sell stock (billing) should still pre-validate for a better error
        message before the user fills in a whole cart, but this guard is
        what actually protects data integrity if a future caller (a new
        feature, the eventual server /sales endpoint, a bug) forgets to.
        """
        current = self.query_one("SELECT quantity FROM batches WHERE id = ?", (batch_id,))
        if current is None:
            raise ValueError(f"No batch with id={batch_id}")
        if current["quantity"] + delta < 0:
            raise ValueError(
                f"Cannot adjust batch {batch_id} by {delta}: only {current['quantity']} "
                f"in stock. Stock can never go negative."
            )
        self.execute(
            "UPDATE batches SET quantity = quantity + ? WHERE id = ?",
            (delta, batch_id),
        )
        self.execute(
            "INSERT INTO inventory_log (batch_id, change_qty, reason, reference_id, created_by) "
            "VALUES (?, ?, ?, ?, ?)",
            (batch_id, delta, reason, reference_id, user_id),
        )

    # ---------- settings ----------
    def get_settings(self):
        return self.query_one("SELECT * FROM settings WHERE id = 1")

    def update_settings(self, **fields):
        """
        Updates only the columns passed as keyword arguments, e.g.
        db.update_settings(pharmacy_name="My Pharmacy", gst_number="...").
        Column names are validated against a known-safe allowlist before
        being interpolated into SQL -- fields come from a UI form, not
        directly from user-typed SQL, but this keeps it safe even if a
        caller passes something unexpected.
        """
        allowed = {
            "pharmacy_name", "gst_number", "drug_license_number", "owner_name",
            "address", "phone", "email", "invoice_prefix", "invoice_start_number",
            "gst_enabled", "printer_mode", "low_stock_threshold", "expiry_alert_days",
            "currency_symbol",
            # 2.1
            "round_off", "cashier_max_discount", "upi_id", "language", "auto_print", "printer_name",
            "loyalty_enabled", "loyalty_rupees_per_point", "loyalty_point_value", "loyalty_min_redeem",
            "near_expiry_days", "auto_lock_minutes",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        self.execute(f"UPDATE settings SET {set_clause} WHERE id = 1", tuple(updates.values()))

    # ---------- user management ----------
    def list_users(self):
        return self.query("SELECT * FROM users ORDER BY active DESC, username ASC")

    def create_user(self, username, password, role, full_name="", must_change_password=True):
        from auth import hash_password
        existing = self.query_one("SELECT id FROM users WHERE username = ?", (username,))
        if existing:
            raise ValueError(f"Username '{username}' already exists.")
        return self.execute(
            "INSERT INTO users (username, password_hash, role, full_name, must_change_password) "
            "VALUES (?, ?, ?, ?, ?)",
            (username, hash_password(password), role, full_name, 1 if must_change_password else 0),
        )

    def set_user_active(self, user_id, active):
        self.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))

    def admin_reset_password(self, user_id, new_password):
        """Admin-initiated reset -- always forces a change on next login,
        so the admin never needs to know what the user's real password ends
        up being."""
        from auth import hash_password
        self.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
            (hash_password(new_password), user_id),
        )

    def change_own_password(self, user_id, new_password):
        """Self-service change (including the mandatory first-login change) --
        clears must_change_password since the user just did it themselves."""
        from auth import hash_password
        self.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(new_password), user_id),
        )

    # ---------- login rate limiting ----------
    MAX_FAILED_LOGIN_ATTEMPTS = 5
    LOCKOUT_MINUTES = 5

    def is_account_locked(self, username):
        """Returns (is_locked, unlock_time_str_or_None). Persisted in the
        database (not in-memory) so a lockout survives the app being
        restarted -- an in-memory-only lockout would let someone bypass it
        just by relaunching."""
        user = self.query_one("SELECT locked_until FROM users WHERE username = ?", (username,))
        if user is None or not user["locked_until"]:
            return False, None
        row = self.query_one(
            "SELECT (? > datetime('now')) AS still_locked, ? AS until",
            (user["locked_until"], user["locked_until"]),
        )
        return bool(row["still_locked"]), user["locked_until"]

    def record_failed_login(self, username):
        """Increments the failure counter and locks the account once the
        threshold is hit. A nonexistent username is a safe no-op (doesn't
        reveal whether the username exists via a different code path)."""
        user = self.query_one("SELECT * FROM users WHERE username = ?", (username,))
        if user is None:
            return
        attempts = (user["failed_login_attempts"] or 0) + 1
        if attempts >= self.MAX_FAILED_LOGIN_ATTEMPTS:
            self.execute(
                "UPDATE users SET failed_login_attempts = ?, "
                "locked_until = datetime('now', ?) WHERE id = ?",
                (attempts, f"+{self.LOCKOUT_MINUTES} minutes", user["id"]),
            )
        else:
            self.execute(
                "UPDATE users SET failed_login_attempts = ? WHERE id = ?",
                (attempts, user["id"]),
            )

    def reset_failed_login(self, username):
        self.execute(
            "UPDATE users SET failed_login_attempts = 0, locked_until = NULL WHERE username = ?",
            (username,),
        )

    def next_invoice_number(self):
        settings = self.query_one("SELECT * FROM settings WHERE id = 1")
        prefix = settings["invoice_prefix"] or "INV"
        start = settings["invoice_start_number"] or 1
        row = self.query_one("SELECT COUNT(*) AS c FROM sales")
        seq = start + row["c"]
        # COUNT-based numbering alone collides after a prefix/start-number
        # change in Settings (or any manual cleanup) -- the UNIQUE constraint
        # then rejects the sale outright. Skip forward past any number
        # that's already taken.
        while self.query_one("SELECT 1 FROM sales WHERE invoice_number = ?",
                             (f"{prefix}-{seq:05d}",)):
            seq += 1
        return f"{prefix}-{seq:05d}"

    def void_sale(self, sale_id, reason, user_id):
        """
        Voids an invoice: restocks every line item's batch and marks the
        sale voided, atomically. `sales.voided` has existed in the schema
        since the first build with nothing ever setting it -- this is the
        first actual implementation. Restocking uses adjust_batch_stock's
        existing negative-quantity guard, so voiding an invoice can never
        push a batch negative (it only ever adds stock back).

        Refuses to void an already-voided sale (no-op protection against
        double-restocking the same items).
        """
        sale = self.query_one("SELECT * FROM sales WHERE id = ?", (sale_id,))
        if sale is None:
            raise ValueError(f"No sale with id={sale_id}")
        if sale["voided"]:
            raise ValueError(f"Invoice {sale['invoice_number']} is already voided.")

        returned = self.query_one(
            "SELECT COUNT(*) AS c FROM returns WHERE sale_id = ?", (sale_id,))
        if returned["c"]:
            # Voiding restocks every line in full. If part of the bill was
            # already returned (and restocked), that stock would be added
            # back a second time. Refuse; return the remaining items instead.
            raise ValueError(
                f"Invoice {sale['invoice_number']} already has a return recorded against it, so it "
                f"can't be voided. Process the remaining items as a return instead."
            )

        items = self.query("SELECT * FROM sale_items WHERE sale_id = ?", (sale_id,))

        with self.transaction():
            for item in items:
                self.adjust_batch_stock(item["batch_id"], item["quantity"], "VOID",
                                         reference_id=sale_id, user_id=user_id)
            self.execute(
                """UPDATE sales SET voided = 1, void_reason = ?, voided_by = ?,
                                     voided_at = datetime('now')
                   WHERE id = ?""",
                (reason, user_id, sale_id),
            )
            self.log_activity(user_id, "INVOICE_VOIDED",
                               f"{sale['invoice_number']}: {reason}")
            self.enqueue_sync("void", {"sale_id": sale_id, "invoice_number": sale["invoice_number"]})

    def voided_sales_report(self, date_from, date_to):
        return self.query(
            """SELECT s.*, u.username AS voided_by_username FROM sales s
               LEFT JOIN users u ON u.id = s.voided_by
               WHERE s.voided = 1 AND date(s.voided_at, 'localtime') BETWEEN ? AND ?
               ORDER BY s.voided_at DESC""",
            (date_from, date_to),
        )

    def low_stock_medicines(self):
        """
        Only alerts for medicines the pharmacy actually stocks -- i.e. has
        had at least one batch recorded for, ever (ADD_STOCK_HISTORY_GATE
        below). Without this, catalog-only entries with no real inventory
        (e.g. every medicine loaded from NLEM 2022, which is a reference
        list with zero starting stock by design -- see utils/nlem_2022.py)
        would ALL trip this alert at once, since 0 <= any positive
        minimum_stock. That made the dashboard meaningless the moment
        anyone loaded the government list: hundreds of "low stock" alerts
        for medicines nobody ever intended to carry.
        """
        return self.query(
            """SELECT m.id, m.medicine_name, m.minimum_stock,
                      COALESCE(SUM(b.quantity), 0) AS total_qty
               FROM medicines m
               LEFT JOIN batches b ON b.medicine_id = m.id AND b.archived = 0
                                  AND b.recalled = 0 AND b.expiry_date >= ?
               WHERE m.status = 'Active'
                     AND EXISTS (SELECT 1 FROM batches b2 WHERE b2.medicine_id = m.id)
               GROUP BY m.id
               HAVING total_qty <= m.minimum_stock
               ORDER BY total_qty ASC, m.medicine_name""",
            (self._today(),),
        )

    def out_of_stock_medicines(self):
        """Same "has ever had a batch" gate as low_stock_medicines() -- see
        that docstring. A medicine you've never stocked can't meaningfully
        be "out of stock"."""
        return self.query(
            """SELECT m.id, m.medicine_name,
                      COALESCE(SUM(b.quantity), 0) AS total_qty
               FROM medicines m
               LEFT JOIN batches b ON b.medicine_id = m.id AND b.archived = 0
                                  AND b.recalled = 0 AND b.expiry_date >= ?
               WHERE m.status = 'Active'
                     AND EXISTS (SELECT 1 FROM batches b2 WHERE b2.medicine_id = m.id)
               GROUP BY m.id
               HAVING total_qty <= 0
               ORDER BY m.medicine_name""",
            (self._today(),),
        )

    def expiring_batches(self, days=None, include_expired=False):
        """Batches with stock that expire within `days` (default: the
        Settings "Expiry Alert" value). Already-expired batches are
        excluded unless include_expired=True -- previously they were always
        included, so "Expiring Soon" double-counted stock that had already
        expired."""
        if days is None:
            days = self.setting("expiry_alert_days", 90)
        today = datetime.now()
        cutoff = (today + timedelta(days=days)).strftime("%Y-%m-%d")
        lower = "0000-00-00" if include_expired else today.strftime("%Y-%m-%d")
        return self.query(
            """SELECT b.*, m.medicine_name FROM batches b
               JOIN medicines m ON m.id = b.medicine_id
               WHERE b.archived = 0 AND b.quantity > 0
                     AND b.expiry_date <= ? AND b.expiry_date >= ?
               ORDER BY b.expiry_date ASC""",
            (cutoff, lower),
        )

    def expired_batches(self):
        today = datetime.now().strftime("%Y-%m-%d")
        return self.query(
            """SELECT b.*, m.medicine_name FROM batches b
               JOIN medicines m ON m.id = b.medicine_id
               WHERE b.archived = 0 AND b.quantity > 0 AND b.expiry_date < ?
               ORDER BY b.expiry_date ASC""",
            (today,),
        )

    def pending_credit_customers(self):
        return self.query(
            """SELECT c.id, c.name, c.mobile,
                      SUM(s.grand_total - s.amount_paid - COALESCE(s.points_value, 0))
                      - (SELECT COALESCE(SUM(p.amount), 0) FROM customer_payments p WHERE p.customer_id = c.id)
                      AS outstanding
               FROM sales s JOIN customers c ON c.id = s.customer_id
               WHERE s.payment_status IN ('Credit', 'Partial') AND s.voided = 0
               GROUP BY c.id
               HAVING outstanding > 0.005"""
        )

    # ---------- returns / refunds ----------
    def next_return_number(self):
        row = self.query_one("SELECT COUNT(*) AS c FROM returns")
        seq = row["c"] + 1
        while self.query_one("SELECT 1 FROM returns WHERE return_number = ?", (f"RET-{seq:05d}",)):
            seq += 1
        return f"RET-{seq:05d}"

    def sale_items_for_return(self, sale_id):
        """Sale items with how much of each has already been returned, so the
        Returns screen can cap the returnable quantity."""
        return self.query(
            """SELECT si.*, m.medicine_name, b.batch_number, b.expiry_date,
                      COALESCE((SELECT SUM(ri.quantity) FROM return_items ri
                                WHERE ri.sale_item_id = si.id), 0) AS already_returned
               FROM sale_items si
               JOIN medicines m ON m.id = si.medicine_id
               JOIN batches b ON b.id = si.batch_id
               WHERE si.sale_id = ?""",
            (sale_id,),
        )

    def refund_for(self, sale_id, lines_total):
        """Money to give back for returned lines worth `lines_total`. A
        rounded-off bill refunds its share of the round-off too, and a sale
        never refunds more than was charged (less loyalty points used, which
        aren't paid back as money)."""
        sale = self.query_one("SELECT grand_total, COALESCE(points_value, 0) AS pv FROM sales WHERE id = ?", (sale_id,))
        amount = round(lines_total or 0, 2)
        if sale is None:
            return amount
        items_total = self.query_one("SELECT COALESCE(SUM(total), 0) AS t FROM sale_items WHERE sale_id = ?",
                                     (sale_id,))["t"] or 0
        if items_total > 0 and abs(items_total - (sale["grand_total"] or 0)) >= 0.005:
            amount = round(amount * (sale["grand_total"] or 0) / items_total, 2)
        refunded = self.query_one("SELECT COALESCE(SUM(refund_amount), 0) AS t FROM returns WHERE sale_id = ?",
                                  (sale_id,))["t"] or 0
        return max(0.0, min(amount, round((sale["grand_total"] or 0) - sale["pv"] - refunded, 2)))

    def create_return(self, sale_id, reason, refund_method, line_items, user_id):
        """
        line_items: list of dicts with sale_item_id, batch_id, quantity, rate,
                    gst_rate, tax_amount, total, restocked (bool)
        Restocked items go back into batch quantity; non-restocked (e.g. patient
        reaction / damaged) reduce the audit trail only, not stock.
        Returns the new return_id.
        """
        sale = self.query_one("SELECT voided, customer_id, grand_total, COALESCE(points_value, 0) AS points_value "
                              "FROM sales WHERE id = ?", (sale_id,))
        if sale is None:
            raise ValueError(f"No sale with id={sale_id}")
        if sale["voided"]:
            raise ValueError("This invoice has been voided; nothing can be returned against it.")
        if refund_method == self.CREDIT_ADJUSTMENT and not sale["customer_id"]:
            raise ValueError("This bill has no customer, so the refund can't be taken off a credit balance.")
        remaining = {r["id"]: r["quantity"] - r["already_returned"] for r in self.sale_items_for_return(sale_id)}
        for li in line_items:
            if li["sale_item_id"] not in remaining:
                raise ValueError("A returned item doesn't belong to this invoice.")
            if li["quantity"] <= 0 or li["quantity"] > remaining[li["sale_item_id"]]:
                raise ValueError(f"Return quantity {li['quantity']} is more than what's left to return "
                                 f"({remaining[li['sale_item_id']]}).")
        return_number = self.next_return_number()
        refund_amount = self.refund_for(sale_id, sum(li["total"] for li in line_items))
        with self.transaction():
            return_id = self.execute(
                """INSERT INTO returns (return_number, sale_id, reason, refund_method,
                                         refund_amount, created_by)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (return_number, sale_id, reason, refund_method, refund_amount, user_id),
            )
            for li in line_items:
                self.execute(
                    """INSERT INTO return_items (return_id, sale_item_id, batch_id, quantity,
                                                  rate, gst_rate, tax_amount, total, restocked)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (return_id, li["sale_item_id"], li["batch_id"], li["quantity"], li["rate"],
                     li["gst_rate"], li["tax_amount"], li["total"], 1 if li["restocked"] else 0),
                )
                if li["restocked"]:
                    self.adjust_batch_stock(li["batch_id"], li["quantity"], "RETURN",
                                             reference_id=return_id, user_id=user_id)
            if sale["customer_id"]:
                earned = self.query_one("SELECT COALESCE(SUM(points), 0) AS p FROM loyalty_ledger WHERE sale_id = ? "
                                        "AND reason IN ('EARNED', 'RETURN')", (sale_id,))["p"] or 0
                take_back = min(int(earned), self.points_to_earn(refund_amount)) if earned > 0 else 0
                if take_back > 0:
                    self.execute("INSERT INTO loyalty_ledger (customer_id, sale_id, points, reason) VALUES (?, ?, ?, 'RETURN')",
                                 (sale["customer_id"], sale_id, -take_back))
            if refund_method == self.CREDIT_ADJUSTMENT:
                # Take the refund off what the customer owes instead of paying
                # out cash. Anything beyond the balance is still refunded in
                # cash (day_summary counts that part as a cash refund).
                adj = min(refund_amount, max(0.0, self.customer_balance(sale["customer_id"])))
                if adj > 0:
                    self.execute(
                        "INSERT INTO customer_payments (customer_id, amount, method, reference, created_by) "
                        "VALUES (?, ?, 'Return', ?, ?)", (sale["customer_id"], round(adj, 2), return_number, user_id))
            self.log_activity(user_id, "RETURN_PROCESSED", f"{return_number} for sale_id={sale_id}")
            self.enqueue_sync("return", {"return_id": return_id, "return_number": return_number})
        return return_id

    def returns_report(self, date_from, date_to):
        return self.query(
            """SELECT r.*, s.invoice_number FROM returns r
               JOIN sales s ON s.id = r.sale_id
               WHERE date(r.created_at, 'localtime') BETWEEN ? AND ?
               ORDER BY r.created_at DESC""",
            (date_from, date_to),
        )

    # ---------- supplier ledger (accounts payable) ----------
    def get_or_create_supplier(self, name, gst_number="", phone="", address=""):
        existing = self.query_one("SELECT * FROM suppliers WHERE LOWER(name) = LOWER(?)", (name,))
        if existing:
            # Fill in contact details that were blank before, without
            # overwriting anything already on file.
            for col, val in (("gst_number", gst_number), ("phone", phone), ("address", address)):
                if val and not existing[col]:
                    self.execute(f"UPDATE suppliers SET {col} = ? WHERE id = ?", (val, existing["id"]))
            return existing["id"]
        return self.execute(
            "INSERT INTO suppliers (name, gst_number, phone, address) VALUES (?, ?, ?, ?)",
            (name, gst_number, phone, address),
        )

    def record_purchase_on_ledger(self, supplier_id, purchase_id, amount, user_id):
        self.execute(
            """INSERT INTO supplier_transactions (supplier_id, transaction_type, reference_id,
                                                    amount, notes, created_by)
               VALUES (?, 'PURCHASE', ?, ?, ?, ?)""",
            (supplier_id, purchase_id, amount, f"Purchase #{purchase_id}", user_id),
        )

    def purchase_invoice_number_exists(self, supplier_id, invoice_number):
        """Guards against entering the same distributor invoice twice --
        a real, common data-entry mistake with no detection today."""
        if not invoice_number:
            return False
        existing = self.query_one(
            "SELECT id FROM purchases WHERE supplier_id = ? AND invoice_number = ? AND COALESCE(cancelled, 0) = 0",
            (supplier_id, invoice_number),
        )
        return existing is not None

    def create_purchase_invoice(self, supplier_id, supplier_name, supplier_gst_number,
                                 invoice_number, invoice_date, line_items, user_id):
        """
        Records a full distributor purchase invoice: the purchase header,
        one purchase_items row and one stock-in per line item, and the
        corresponding supplier ledger entry -- all as ONE atomic unit (a
        purchase invoice is a single real-world document; a failure on
        line 3 of 5 must not leave 2 lines' worth of stock silently added
        with no invoice to match it against).

        line_items: list of dicts with medicine_id, batch_number,
        manufacturer, expiry_date, quantity, free_quantity, purchase_price,
        selling_price, mrp, gst_rate.

        Returns the new purchase_id.
        """
        if self.purchase_invoice_number_exists(supplier_id, invoice_number):
            raise ValueError(
                f"Invoice {invoice_number!r} has already been recorded for this supplier."
            )

        total_amount = round(sum(li["quantity"] * li["purchase_price"] for li in line_items), 2)

        with self.transaction():
            purchase_id = self.execute(
                """INSERT INTO purchases (supplier_id, supplier_name, supplier_gst_number,
                                           invoice_number, invoice_date, total_amount, created_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (supplier_id, supplier_name, supplier_gst_number, invoice_number,
                 invoice_date, total_amount, user_id),
            )

            for li in line_items:
                batch_id = self.execute(
                    """INSERT INTO batches (medicine_id, batch_number, manufacturer, expiry_date,
                                             supplier, purchase_price, selling_price, mrp,
                                             quantity, free_quantity)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                    (li["medicine_id"], li.get("batch_number", ""), li.get("manufacturer", ""),
                     li["expiry_date"], supplier_name, li["purchase_price"],
                     li.get("selling_price", 0), li.get("mrp", 0), li.get("free_quantity", 0)),
                )
                total_units = li["quantity"] + li.get("free_quantity", 0)
                self.adjust_batch_stock(batch_id, total_units, "PURCHASE",
                                         reference_id=purchase_id, user_id=user_id)
                self.execute(
                    """INSERT INTO purchase_items (purchase_id, medicine_id, batch_id, quantity,
                                                     purchase_price, gst_rate)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (purchase_id, li["medicine_id"], batch_id, li["quantity"],
                     li["purchase_price"], li.get("gst_rate", 0)),
                )

            if supplier_id is not None:
                self.record_purchase_on_ledger(supplier_id, purchase_id, total_amount, user_id)

            self.log_activity(user_id, "PURCHASE_RECORDED",
                               f"invoice={invoice_number} supplier={supplier_name} total={total_amount}")
            self.enqueue_sync("purchase", {"purchase_id": purchase_id, "invoice_number": invoice_number})

        return purchase_id

    def purchase_invoice_detail(self, purchase_id):
        header = self.query_one("SELECT * FROM purchases WHERE id = ?", (purchase_id,))
        items = self.query(
            """SELECT pi.*, m.medicine_name FROM purchase_items pi
               JOIN medicines m ON m.id = pi.medicine_id
               WHERE pi.purchase_id = ?""",
            (purchase_id,),
        )
        return header, items

    def purchases_report(self, date_from, date_to, supplier_id=None):
        if supplier_id:
            return self.query(
                """SELECT * FROM purchases WHERE date(created_at, 'localtime') BETWEEN ? AND ?
                   AND supplier_id = ? ORDER BY created_at DESC""",
                (date_from, date_to, supplier_id),
            )
        return self.query(
            "SELECT * FROM purchases WHERE date(created_at, 'localtime') BETWEEN ? AND ? ORDER BY created_at DESC",
            (date_from, date_to),
        )

    def record_supplier_payment(self, supplier_id, amount, notes, user_id):
        self.execute(
            """INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by)
               VALUES (?, 'PAYMENT', ?, ?, ?)""",
            (supplier_id, amount, notes, user_id),
        )
        self.log_activity(user_id, "SUPPLIER_PAYMENT", f"supplier_id={supplier_id} amount={amount}")

    def supplier_balances(self):
        """Positive outstanding = amount you owe that supplier."""
        return self.query(
            """SELECT s.id, s.name, s.phone, s.opening_balance,
                      s.opening_balance
                      + COALESCE(SUM(CASE WHEN t.transaction_type = 'PURCHASE' THEN t.amount ELSE 0 END), 0)
                      - COALESCE(SUM(CASE WHEN t.transaction_type IN ('PAYMENT','DEBIT_NOTE') THEN t.amount ELSE 0 END), 0)
                      AS outstanding
               FROM suppliers s
               LEFT JOIN supplier_transactions t ON t.supplier_id = s.id
               GROUP BY s.id
               ORDER BY outstanding DESC"""
        )

    def supplier_ledger(self, supplier_id):
        return self.query(
            "SELECT * FROM supplier_transactions WHERE supplier_id = ? ORDER BY created_at",
            (supplier_id,),
        )

    # ---------- expiry-based reorder suggestions ----------
    def reorder_suggestions(self, sales_window_days=30):
        """
        Combines: current stock <= minimum_stock, OR stock expiring soon,
        with recent sale velocity, to suggest a reorder quantity.
        Suggested qty = (avg daily sales over the window * 30) - current stock,
        floored at the medicine's minimum_stock.

        Same "has ever had a batch" gate as low_stock_medicines() /
        out_of_stock_medicines() -- a catalog-only medicine (e.g. every
        NLEM 2022 entry, seeded with zero starting stock by design) can't
        meaningfully be "reordered," since nothing was ever ordered for it
        in the first place. Without this, loading NLEM would flood this
        report with hundreds of suggestions for medicines nobody stocks.
        """
        sales_window_days = int(sales_window_days)   # only ever a number in the SQL below
        return self.query(
            f"""
            WITH stock AS (
                SELECT medicine_id, SUM(quantity) AS qty
                FROM batches WHERE archived = 0
                GROUP BY medicine_id
            ),
            recent_sales AS (
                SELECT si.medicine_id, SUM(si.quantity) AS sold_qty
                FROM sale_items si
                JOIN sales s ON s.id = si.sale_id
                WHERE s.voided = 0 AND date(s.created_at, 'localtime') >= date('now', 'localtime', '-{sales_window_days} days')
                GROUP BY si.medicine_id
            ),
            soon_expiring AS (
                SELECT medicine_id, MIN(expiry_date) AS nearest_expiry
                FROM batches
                WHERE archived = 0 AND quantity > 0
                      AND expiry_date <= date('now', '+90 days')
                GROUP BY medicine_id
            )
            SELECT m.id, m.medicine_name, m.minimum_stock,
                   COALESCE(st.qty, 0) AS current_stock,
                   COALESCE(rs.sold_qty, 0) AS sold_last_{sales_window_days}d,
                   se.nearest_expiry,
                   MAX(
                       m.minimum_stock - COALESCE(st.qty, 0),
                       CAST(COALESCE(rs.sold_qty, 0) AS REAL) / {sales_window_days} * 30 - COALESCE(st.qty, 0)
                   ) AS suggested_reorder_qty
            FROM medicines m
            LEFT JOIN stock st ON st.medicine_id = m.id
            LEFT JOIN recent_sales rs ON rs.medicine_id = m.id
            LEFT JOIN soon_expiring se ON se.medicine_id = m.id
            WHERE m.status = 'Active'
                  AND EXISTS (SELECT 1 FROM batches b3 WHERE b3.medicine_id = m.id)
                  AND (COALESCE(st.qty, 0) <= m.minimum_stock OR se.nearest_expiry IS NOT NULL)
            ORDER BY suggested_reorder_qty DESC
            """
        )

    # ---------- ABC analysis / demand forecasting ----------
    def abc_analysis(self, date_from, date_to):
        """
        Revenue-based ABC classification over the given date range:
        A = top medicines making up to 70% of cumulative revenue,
        B = next up to 90%, C = remaining 10%.
        Returns rows with a 'class' field already assigned.
        """
        rows = self.query(
            """SELECT m.id, m.medicine_name, SUM(si.total) AS revenue, SUM(si.quantity) AS units_sold
               FROM sale_items si
               JOIN sales s ON s.id = si.sale_id
               JOIN medicines m ON m.id = si.medicine_id
               WHERE s.voided = 0 AND date(s.created_at, 'localtime') BETWEEN ? AND ?
               GROUP BY m.id
               ORDER BY revenue DESC""",
            (date_from, date_to),
        )
        total_revenue = sum(r["revenue"] for r in rows) or 1.0
        result = []
        cumulative = 0.0
        for r in rows:
            # Classify by where the cumulative stood BEFORE this item, so the
            # single item that pushes the total past a threshold (including a
            # lone top-seller that is 100% of revenue on its own) is still
            # counted in the class it belongs to rather than the one it lands
            # in after being added.
            pct_before = cumulative / total_revenue * 100
            cls = "A" if pct_before < 70 else ("B" if pct_before < 90 else "C")
            cumulative += r["revenue"]
            pct_cumulative = cumulative / total_revenue * 100
            result.append({
                "medicine_name": r["medicine_name"],
                "revenue": round(r["revenue"], 2),
                "units_sold": r["units_sold"],
                "pct_of_revenue": round(r["revenue"] / total_revenue * 100, 2),
                "cumulative_pct": round(pct_cumulative, 2),
                "class": cls,
            })
        return result

    def monthly_sales_trend(self, months=6):
        months = int(months)   # only ever a number in the SQL below
        return self.query(
            f"""SELECT strftime('%Y-%m', created_at) AS month,
                       SUM(grand_total) AS revenue, COUNT(*) AS bill_count
                FROM sales
                WHERE voided = 0 AND date(created_at, 'localtime') >= date('now', 'localtime', '-{months} months')
                GROUP BY month
                ORDER BY month"""
        )

    # ---------- offline sync queue (for future client-server setup) ----------
    def enqueue_sync(self, entity_type, payload_dict):
        """
        Records a local action so it can be replayed against the central API
        once the client-server migration (see README) is in place. In the
        current single-PC/SQLite setup this is just an audit trail; the
        SyncManager in utils/sync_manager.py is what actually pushes queued
        rows to the server once one exists.
        """
        import json
        self.execute(
            "INSERT INTO sync_queue (entity_type, payload) VALUES (?, ?)",
            (entity_type, json.dumps(payload_dict, default=str)),
        )

    def pending_sync_count(self):
        row = self.query_one("SELECT COUNT(*) AS c FROM sync_queue WHERE status = 'PENDING'")
        return row["c"]

    def pending_sync_rows(self, limit=100):
        return self.query(
            "SELECT * FROM sync_queue WHERE status = 'PENDING' ORDER BY created_at LIMIT ?",
            (limit,),
        )

    def mark_sync_row(self, row_id, status, error_message=None):
        self.execute(
            "UPDATE sync_queue SET status = ?, error_message = ?, synced_at = datetime('now') WHERE id = ?",
            (status, error_message, row_id),
        )

    # ---------- compliance: Schedule H / H1 / X prescription enforcement ----------
    RESTRICTED_SCHEDULES = {"Schedule H", "Schedule H1", "Schedule X"}
    REGISTER_REQUIRED_SCHEDULES = {"Schedule H1", "Schedule X"}  # need the extra register entry

    def medicine_schedule_info(self, medicine_id):
        row = self.query_one(
            "SELECT schedule_type, requires_prescription FROM medicines WHERE id = ?",
            (medicine_id,),
        )
        return dict(row) if row else {"schedule_type": "OTC", "requires_prescription": 0}

    def record_h1_dispense(self, sale_id, medicine_id, quantity, patient_name,
                            doctor_name, doctor_registration_no, prescription_number, user_id):
        return self.execute(
            """INSERT INTO schedule_h1_register (sale_id, medicine_id, quantity, patient_name,
                                                   doctor_name, doctor_registration_no,
                                                   prescription_number, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (sale_id, medicine_id, quantity, patient_name, doctor_name,
             doctor_registration_no, prescription_number, user_id),
        )

    def record_narcotic_dispense(self, sale_id, medicine_id, quantity, patient_name,
                                  patient_id_reference, doctor_name, doctor_registration_no,
                                  prescription_number, user_id):
        remaining = self.query_one(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM batches WHERE medicine_id = ? AND archived = 0 AND recalled = 0",
            (medicine_id,),
        )
        return self.execute(
            """INSERT INTO narcotics_register (sale_id, medicine_id, quantity, balance_after,
                                                patient_name, patient_id_reference, doctor_name,
                                                doctor_registration_no, prescription_number, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sale_id, medicine_id, quantity, remaining["qty"], patient_name, patient_id_reference,
             doctor_name, doctor_registration_no, prescription_number, user_id),
        )

    def h1_register_report(self, date_from, date_to):
        return self.query(
            """SELECT r.*, m.medicine_name, s.invoice_number FROM schedule_h1_register r
               JOIN medicines m ON m.id = r.medicine_id
               JOIN sales s ON s.id = r.sale_id
               WHERE date(r.created_at, 'localtime') BETWEEN ? AND ?
               ORDER BY r.created_at DESC""",
            (date_from, date_to),
        )

    def narcotics_register_report(self, date_from, date_to):
        return self.query(
            """SELECT r.*, m.medicine_name, s.invoice_number FROM narcotics_register r
               JOIN medicines m ON m.id = r.medicine_id
               JOIN sales s ON s.id = r.sale_id
               WHERE date(r.created_at, 'localtime') BETWEEN ? AND ?
               ORDER BY r.created_at DESC""",
            (date_from, date_to),
        )

    # ---------- drug recalls ----------
    def create_recall(self, medicine_id, batch_id, reason, notes, user_id):
        """batch_id=None recalls every current batch of this medicine."""
        recall_id = self.execute(
            "INSERT INTO recalls (medicine_id, batch_id, reason, notes, created_by) VALUES (?, ?, ?, ?, ?)",
            (medicine_id, batch_id, reason, notes, user_id),
        )
        if batch_id is not None:
            self.execute("UPDATE batches SET recalled = 1 WHERE id = ?", (batch_id,))
        else:
            self.execute(
                "UPDATE batches SET recalled = 1 WHERE medicine_id = ? AND archived = 0",
                (medicine_id,),
            )
        self.log_activity(user_id, "DRUG_RECALLED",
                           f"medicine_id={medicine_id} batch_id={batch_id or 'ALL'} reason={reason}")
        return recall_id

    def recalled_batches(self):
        return self.query(
            """SELECT b.*, m.medicine_name,
                      (SELECT reason FROM recalls r WHERE r.batch_id = b.id ORDER BY r.created_at DESC LIMIT 1) AS reason
               FROM batches b JOIN medicines m ON m.id = b.medicine_id
               WHERE b.recalled = 1
               ORDER BY b.medicine_id"""
        )

    def recalls_report(self):
        return self.query(
            """SELECT r.*, m.medicine_name, b.batch_number FROM recalls r
               JOIN medicines m ON m.id = r.medicine_id
               LEFT JOIN batches b ON b.id = r.batch_id
               ORDER BY r.created_at DESC"""
        )

    # =====================================================================
    # Helpers added in the UI/UX rework. Every screen goes through these
    # instead of hand-writing INSERT/UPDATE statements in widget code, so
    # validation and atomicity live in ONE place that the desktop app,
    # the mobile API and the tests all share.
    # =====================================================================
    SCHEDULE_TYPES = ["OTC", "Schedule H", "Schedule H1", "Schedule X", "Schedule G"]

    @staticmethod
    def _today():
        return datetime.now().strftime("%Y-%m-%d")

    @staticmethod
    def requires_prescription_for(schedule_type):
        return 1 if schedule_type in ("Schedule H", "Schedule H1", "Schedule X") else 0

    def setting(self, key, default=None):
        row = self.get_settings()
        if row is None or key not in row.keys() or row[key] is None:
            return default
        return row[key]

    def default_minimum_stock(self):
        """Settings > Low Stock Threshold: the minimum stock given to a new
        medicine when none is specified. This setting used to be saved and
        then never read anywhere."""
        return int(self.setting("low_stock_threshold", 10) or 10)

    def gst_enabled(self):
        return bool(self.setting("gst_enabled", 1))

    def currency(self):
        return self.setting("currency_symbol", "\u20b9") or "\u20b9"

    # ---------- medicines ----------
    def find_medicine_by_name(self, name):
        name = (name or "").strip()
        if not name:
            return None
        return self.query_one(
            "SELECT * FROM medicines WHERE LOWER(TRIM(medicine_name)) = LOWER(?)", (name,)
        )

    def get_medicine(self, medicine_id):
        return self.query_one("SELECT * FROM medicines WHERE id = ?", (medicine_id,))

    def medicine_stock_summary(self, medicine_id):
        """Sellable quantity (not expired, not recalled) plus the nearest
        expiry and price of the batch billing would pick first (FIFO)."""
        batches = self.available_batches_for_medicine(medicine_id)
        total = sum(b["quantity"] for b in batches)
        first = batches[0] if batches else None
        return {
            "sellable_qty": total,
            "next_expiry": first["expiry_date"] if first else None,
            "price": (first["selling_price"] or first["mrp"]) if first else None,
            "batches": batches,
        }

    MEDICINE_EDITABLE = {
        "medicine_name", "generic_name", "brand_name", "barcode", "hsn_code", "category",
        "schedule_type", "gst_rate", "discount_allowed", "minimum_stock",
        "storage_location", "box_number", "status",
    }

    def update_medicine(self, medicine_id, user_id=None, **fields):
        updates = {k: v for k, v in fields.items() if k in self.MEDICINE_EDITABLE}
        if not updates:
            return
        if "medicine_name" in updates:
            name = (updates["medicine_name"] or "").strip()
            if not name:
                raise ValueError("Medicine name cannot be empty.")
            clash = self.find_medicine_by_name(name)
            if clash and clash["id"] != medicine_id:
                raise ValueError(f"Another medicine is already called '{clash['medicine_name']}'.")
            updates["medicine_name"] = name
        if "schedule_type" in updates:
            if updates["schedule_type"] not in self.SCHEDULE_TYPES:
                raise ValueError(f"Unknown schedule type {updates['schedule_type']!r}.")
            updates["requires_prescription"] = self.requires_prescription_for(updates["schedule_type"])
        if "barcode" in updates and not (updates["barcode"] or "").strip():
            updates["barcode"] = None  # UNIQUE column: blank must be NULL, not ''
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        self.execute(f"UPDATE medicines SET {set_clause} WHERE id = ?",
                     tuple(updates.values()) + (medicine_id,))
        self.log_activity(user_id, "MEDICINE_UPDATED",
                          f"medicine_id={medicine_id} fields={','.join(sorted(updates))}")

    def batch_by_number(self, medicine_id, batch_number):
        batch_number = (batch_number or "").strip()
        if not batch_number:
            return None
        return self.query_one(
            "SELECT * FROM batches WHERE medicine_id = ? AND LOWER(batch_number) = LOWER(?) "
            "AND archived = 0",
            (medicine_id, batch_number),
        )

    def add_stock_entry(self, *, medicine_name, quantity, expiry_date, medicine_id=None,
                        generic_name="", hsn_code="", gst_rate=12.0, schedule_type="OTC",
                        box_number="", batch_number="", manufacturer="", supplier="",
                        manufacture_date=None, purchase_price=0.0, selling_price=0.0, mrp=0.0,
                        top_up_existing_batch=False, user_id=None, source="desktop",
                        discount_pct=None, trade_discount_pct=0.0, update_schedule=False):
        """
        Records stock received, as ONE atomic unit: creates the medicine if
        it doesn't exist yet, creates the batch (or tops up an existing one
        with the same batch number when top_up_existing_batch=True) and
        logs the stock movement. Previously each of these was committed
        separately from widget code, so a failure part-way through left a
        medicine or an empty batch behind with no stock.

        Validates everything the old screen let through: zero/negative
        quantity, past expiry, manufacture date after expiry, negative
        prices, selling price above MRP, typing an existing medicine's name
        (which used to create a duplicate medicine), and re-using a batch
        number that already exists for that medicine.

        2.1.1 discounts:
          discount_pct        customer discount % billing applies to this
                              medicine by default (medicines.discount_allowed).
                              None = leave the medicine's current discount.
          trade_discount_pct  the supplier's discount % on the purchase price;
                              the batch's purchase_price is stored net of it,
                              so margins and stock value use the real cost.
        update_schedule=True also changes an existing medicine's schedule
        (bulk import uses it when the sheet has a Schedule column).

        Returns dict(medicine_id, batch_id, created_medicine, topped_up).
        Raises ValueError with a message suitable for showing to the user.
        """
        medicine_name = (medicine_name or "").strip()
        if medicine_id is None and not medicine_name:
            raise ValueError("Medicine name is required.")
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            raise ValueError("Quantity must be a whole number.")
        if quantity <= 0:
            raise ValueError("Quantity must be at least 1.")
        if not expiry_date:
            raise ValueError("Expiry date is required.")
        try:
            exp = datetime.strptime(expiry_date, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("Expiry date must be in YYYY-MM-DD format.")
        if exp < datetime.now().date():
            raise ValueError("Expiry date cannot be in the past.")
        if manufacture_date:
            try:
                mfg = datetime.strptime(manufacture_date, "%Y-%m-%d").date()
            except ValueError:
                raise ValueError("Manufacture date must be in YYYY-MM-DD format.")
            if mfg > exp:
                raise ValueError("Manufacture date cannot be after the expiry date.")
            if mfg > datetime.now().date():
                raise ValueError("Manufacture date cannot be in the future.")
        purchase_price = float(purchase_price or 0)
        selling_price = float(selling_price or 0)
        mrp = float(mrp or 0)
        if min(purchase_price, selling_price, mrp) < 0:
            raise ValueError("Prices cannot be negative.")
        if mrp > 0 and selling_price > mrp:
            raise ValueError(f"Selling price ({selling_price:.2f}) cannot be higher than MRP ({mrp:.2f}).")
        if selling_price <= 0 and mrp > 0:
            selling_price = mrp  # bill at MRP unless a lower price was given
        if selling_price <= 0:
            raise ValueError("Enter a selling price or MRP -- otherwise this stock would bill at 0.")
        if schedule_type not in self.SCHEDULE_TYPES:
            raise ValueError(f"Unknown schedule type {schedule_type!r}.")
        try:
            trade_discount_pct = float(trade_discount_pct or 0)
            discount_pct = None if discount_pct in (None, "") else float(discount_pct)
        except (TypeError, ValueError):
            raise ValueError("Discount must be a number between 0 and 100.")
        if not 0 <= trade_discount_pct < 100:
            raise ValueError("Purchase discount must be between 0 and 99.99%.")
        if discount_pct is not None and not 0 <= discount_pct <= 100:
            raise ValueError("Customer discount must be between 0 and 100%.")
        net_purchase_price = round(purchase_price * (1 - trade_discount_pct / 100), 4)

        created_medicine = False
        topped_up = False
        with self.transaction():
            if medicine_id is None:
                existing = self.find_medicine_by_name(medicine_name)
                if existing:
                    medicine_id = existing["id"]
                else:
                    medicine_id = self.execute(
                        """INSERT INTO medicines (medicine_name, generic_name, hsn_code, gst_rate,
                                                   minimum_stock, schedule_type, requires_prescription,
                                                   box_number, discount_allowed)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (medicine_name, (generic_name or "").strip(), (hsn_code or "").strip(),
                         float(gst_rate), self.default_minimum_stock(), schedule_type,
                         self.requires_prescription_for(schedule_type), (box_number or "").strip(),
                         discount_pct or 0),
                    )
                    created_medicine = True
                    self.log_activity(user_id, "MEDICINE_ADDED", f"{medicine_name} (via {source})")
            elif self.get_medicine(medicine_id) is None:
                raise ValueError(f"No medicine with id={medicine_id}.")
            if not created_medicine and (box_number or "").strip():
                self.execute("UPDATE medicines SET box_number = ? WHERE id = ?",
                             (box_number.strip(), medicine_id))
            if not created_medicine:
                med = self.get_medicine(medicine_id)
                changes = {}
                if discount_pct is not None and abs((med["discount_allowed"] or 0) - discount_pct) > 1e-9:
                    changes["discount_allowed"] = discount_pct
                if update_schedule and med["schedule_type"] != schedule_type:
                    changes["schedule_type"] = schedule_type
                if changes:
                    self.update_medicine(medicine_id, user_id=user_id, **changes)

            existing_batch = self.batch_by_number(medicine_id, batch_number)
            if existing_batch is not None:
                if not top_up_existing_batch:
                    raise ValueError(
                        f"Batch {existing_batch['batch_number']} already exists for this medicine "
                        f"(expiry {existing_batch['expiry_date']}, {existing_batch['quantity']} in stock). "
                        f"Top it up instead, or use a different batch number."
                    )
                batch_id = existing_batch["id"]
                topped_up = True
            else:
                batch_id = self.execute(
                    """INSERT INTO batches (medicine_id, batch_number, manufacturer, manufacture_date,
                                             expiry_date, supplier, purchase_price, selling_price, mrp,
                                             quantity, trade_discount)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                    (medicine_id, (batch_number or "").strip(), (manufacturer or "").strip(),
                     manufacture_date or None, expiry_date, (supplier or "").strip(),
                     net_purchase_price, selling_price, mrp, trade_discount_pct),
                )
            self.adjust_batch_stock(batch_id, quantity, "PURCHASE", user_id=user_id)
            self.log_activity(user_id, "STOCK_UPDATED",
                              f"medicine_id={medicine_id} batch_id={batch_id} qty={quantity} (via {source})")
            self.enqueue_sync("stock_entry", {"medicine_id": medicine_id, "batch_id": batch_id,
                                              "qty": quantity})
        return {"medicine_id": medicine_id, "batch_id": batch_id,
                "created_medicine": created_medicine, "topped_up": topped_up}

    # ---------- batches ----------
    BATCH_EDITABLE = {
        "batch_number", "manufacturer", "manufacture_date", "expiry_date", "supplier",
        "purchase_price", "selling_price", "mrp",
    }

    def update_batch(self, batch_id, user_id=None, **fields):
        updates = {k: v for k, v in fields.items() if k in self.BATCH_EDITABLE}
        if not updates:
            return
        batch = self.query_one("SELECT * FROM batches WHERE id = ?", (batch_id,))
        if batch is None:
            raise ValueError(f"No batch with id={batch_id}")
        merged = dict(batch)
        merged.update(updates)
        if not merged["expiry_date"]:
            raise ValueError("Expiry date is required.")
        if merged["manufacture_date"] and merged["manufacture_date"] > merged["expiry_date"]:
            raise ValueError("Manufacture date cannot be after the expiry date.")
        for col in ("purchase_price", "selling_price", "mrp"):
            if float(merged[col] or 0) < 0:
                raise ValueError("Prices cannot be negative.")
        if float(merged["mrp"] or 0) > 0 and float(merged["selling_price"] or 0) > float(merged["mrp"]):
            raise ValueError("Selling price cannot be higher than MRP.")
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        self.execute(f"UPDATE batches SET {set_clause} WHERE id = ?",
                     tuple(updates.values()) + (batch_id,))
        self.log_activity(user_id, "BATCH_UPDATED",
                          f"batch_id={batch_id} fields={','.join(sorted(updates))}")

    def set_batch_quantity(self, batch_id, new_quantity, reason, user_id=None):
        """Physical stock-count correction (damaged, lost, miscounted).
        Logged as an ADJUSTMENT with the reason, never a silent overwrite."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("A reason is required for a stock adjustment.")
        new_quantity = int(new_quantity)
        if new_quantity < 0:
            raise ValueError("Stock can't be negative.")
        batch = self.query_one("SELECT quantity FROM batches WHERE id = ?", (batch_id,))
        if batch is None:
            raise ValueError(f"No batch with id={batch_id}")
        delta = new_quantity - batch["quantity"]
        if delta == 0:
            return 0
        with self.transaction():
            self.adjust_batch_stock(batch_id, delta, "ADJUSTMENT", user_id=user_id)
            self.log_activity(user_id, "STOCK_ADJUSTED",
                              f"batch_id={batch_id} {batch['quantity']}->{new_quantity}: {reason}")
        return delta

    def inventory_rows(self, search=""):
        like = f"%{(search or '').strip()}%"
        return self.query(
            """SELECT b.*, m.medicine_name, m.generic_name, m.hsn_code, m.box_number,
                      m.gst_rate, m.schedule_type, m.status AS medicine_status
               FROM batches b JOIN medicines m ON m.id = b.medicine_id
               WHERE b.archived = 0 AND (
                     m.medicine_name LIKE :q OR m.generic_name LIKE :q OR b.batch_number LIKE :q
                     OR b.manufacturer LIKE :q OR b.supplier LIKE :q OR m.box_number LIKE :q
                     OR EXISTS (SELECT 1 FROM medicine_aliases a
                                WHERE a.medicine_id = m.id AND a.alias LIKE :q))
               ORDER BY b.expiry_date ASC, m.medicine_name""",
            {"q": like},
        )

    # ---------- dashboard / reporting ----------
    def today_sales_summary(self):
        return self.query_one(
            "SELECT COALESCE(SUM(grand_total),0) AS total, COUNT(*) AS cnt "
            "FROM sales WHERE date(created_at, 'localtime') = date('now', 'localtime') AND voided = 0"
        )

    def medicines_in_stock_count(self):
        row = self.query_one(
            """SELECT COUNT(*) AS c FROM (
                   SELECT m.id FROM medicines m
                   JOIN batches b ON b.medicine_id = m.id AND b.archived = 0
                                 AND b.recalled = 0 AND b.expiry_date >= ?
                   WHERE m.status = 'Active'
                   GROUP BY m.id HAVING SUM(b.quantity) > 0)""",
            (self._today(),),
        )
        return row["c"]

    def daily_sales(self, days=7):
        """[(YYYY-MM-DD, total)] for the last `days` days including today,
        zero-filled so a chart always has one bar per day."""
        start = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
        rows = self.query(
            """SELECT date(created_at, 'localtime') AS d, SUM(grand_total) AS total
               FROM sales WHERE voided = 0 AND date(created_at, 'localtime') >= ?
               GROUP BY d""",
            (start,),
        )
        by_day = {r["d"]: r["total"] or 0 for r in rows}
        out = []
        for i in range(days):
            d = (datetime.now() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
            out.append((d, round(by_day.get(d, 0.0), 2)))
        return out

    def recent_sales(self, limit=8):
        return self.query(
            """SELECT s.*, c.name AS customer_name FROM sales s
               LEFT JOIN customers c ON c.id = s.customer_id
               WHERE s.voided = 0 ORDER BY s.id DESC LIMIT ?""",
            (limit,),
        )

    def find_sale_by_invoice(self, invoice_number):
        return self.query_one(
            "SELECT * FROM sales WHERE UPPER(invoice_number) = UPPER(?)",
            ((invoice_number or "").strip(),),
        )

    # ---------- users ----------
    def count_active_admins(self, excluding_user_id=None):
        row = self.query_one(
            "SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
            (excluding_user_id or -1,),
        )
        return row["c"]

    def update_user(self, user_id, full_name=None, role=None):
        user = self.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
        if user is None:
            raise ValueError("User not found.")
        if role is not None and role != user["role"]:
            if role not in ("admin", "cashier", "stock_operator"):
                raise ValueError(f"Unknown role {role!r}.")
            if user["role"] == "admin" and user["active"] and self.count_active_admins(user_id) == 0:
                raise ValueError("This is the only active admin. Make someone else an admin first.")
            self.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
        if full_name is not None:
            self.execute("UPDATE users SET full_name = ? WHERE id = ?", (full_name.strip(), user_id))

    def safe_set_user_active(self, user_id, active):
        """set_user_active plus the guard that matters: never deactivate the
        last active admin (that locks everyone out of Settings/Users)."""
        user = self.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
        if user is None:
            raise ValueError("User not found.")
        if not active and user["role"] == "admin" and self.count_active_admins(user_id) == 0:
            raise ValueError("This is the only active admin account and can't be deactivated.")
        self.set_user_active(user_id, active)

    # ---------- suppliers ----------
    def save_supplier(self, name, phone="", gst_number="", address="", opening_balance=0.0, supplier_id=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("Supplier name is required.")
        clash = self.query_one("SELECT id FROM suppliers WHERE LOWER(name) = LOWER(?)", (name,))
        if clash and clash["id"] != supplier_id:
            raise ValueError(f"A supplier called '{name}' already exists.")
        if supplier_id is None:
            return self.execute(
                "INSERT INTO suppliers (name, phone, gst_number, address, opening_balance) VALUES (?, ?, ?, ?, ?)",
                (name, phone.strip(), gst_number.strip(), address.strip(), float(opening_balance or 0)))
        self.execute(
            "UPDATE suppliers SET name = ?, phone = ?, gst_number = ?, address = ?, opening_balance = ? WHERE id = ?",
            (name, phone.strip(), gst_number.strip(), address.strip(), float(opening_balance or 0), supplier_id))
        return supplier_id

    def record_supplier_transaction(self, supplier_id, transaction_type, amount, notes, user_id):
        if transaction_type not in ("PURCHASE", "PAYMENT", "DEBIT_NOTE"):
            raise ValueError(f"Unknown transaction type {transaction_type!r}.")
        amount = float(amount or 0)
        if amount <= 0:
            raise ValueError("Amount must be more than zero.")
        with self.transaction():
            tid = self.execute(
                """INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by)
                   VALUES (?, ?, ?, ?, ?)""",
                (supplier_id, transaction_type, amount, (notes or "").strip(), user_id))
            self.log_activity(user_id, f"SUPPLIER_{transaction_type}", f"supplier_id={supplier_id} amount={amount}")
            self.enqueue_sync("supplier_transaction", {"supplier_id": supplier_id, "type": transaction_type,
                                                       "amount": amount})
        return tid

    # =====================================================================
    # 2.0 features: purchases, customer credit, supplier returns, day-end,
    # GST summary, activity log, app metadata. All multi-step writes are
    # single transactions.
    # =====================================================================
    APP_VERSION = "2.2.0"

    # ---------- app metadata ----------
    def meta_get(self, key, default=None):
        row = self.query_one("SELECT value FROM app_meta WHERE key = ?", (key,))
        return row["value"] if row else default

    def meta_set(self, key, value):
        self.execute("INSERT INTO app_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))

    def stamp_version(self):
        """Records which app version last opened this database (shown when a
        backup made from it is restored)."""
        if self.meta_get("app_version") != self.APP_VERSION:
            self.meta_set("app_version", self.APP_VERSION)

    def setup_needed(self):
        """True for a fresh install that hasn't completed (or skipped) the
        setup wizard. A store that already has sales is never sent to it."""
        if self.meta_get("setup_complete") == "1":
            return False
        return self.query_one("SELECT COUNT(*) AS c FROM sales")["c"] == 0

    # ---------- barcode / substitutes ----------
    def find_by_barcode(self, code):
        code = (code or "").strip()
        if not code:
            return None
        return self.query_one("SELECT * FROM medicines WHERE barcode = ? AND status = 'Active'", (code,))

    def substitutes(self, medicine_id, limit=8):
        """Active medicines with the SAME generic name (salt) and sellable
        stock -- what a pharmacist offers when a brand is out of stock."""
        med = self.get_medicine(medicine_id)
        if not med or not (med["generic_name"] or "").strip():
            return []
        rows = self.query(
            """SELECT m.*, SUM(b.quantity) AS stock, MIN(b.expiry_date) AS next_expiry,
                      MIN(COALESCE(NULLIF(b.selling_price, 0), b.mrp)) AS price
               FROM medicines m JOIN batches b ON b.medicine_id = m.id
               WHERE LOWER(TRIM(m.generic_name)) = LOWER(TRIM(?)) AND m.id != ? AND m.status = 'Active'
                     AND b.archived = 0 AND b.recalled = 0 AND b.quantity > 0 AND b.expiry_date >= ?
               GROUP BY m.id ORDER BY price ASC, stock DESC LIMIT ?""",
            (med["generic_name"], medicine_id, self._today(), limit))
        return rows

    # ---------- purchases (v2) ----------
    def record_purchase_invoice(self, *, supplier_id, invoice_number, invoice_date, lines, user_id=None, notes=""):
        """
        Saves a distributor invoice in ONE transaction: purchase header,
        lines, stock-in per line (new batch, or top-up when the batch number
        already exists for that medicine), and the supplier ledger entry for
        the full amount INCLUDING GST (what you actually owe).

        lines: dicts with medicine_id OR medicine_name (+ generic_name,
        schedule_type, hsn_code for a new medicine), batch_number,
        expiry_date, quantity, free_quantity, purchase_price, mrp,
        selling_price, gst_rate, manufacturer.
        Returns dict(purchase_id, taxable, tax, total).
        """
        supplier = self.query_one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
        if supplier is None:
            raise ValueError("Choose a supplier.")
        invoice_number = (invoice_number or "").strip()
        if not invoice_number:
            raise ValueError("Enter the supplier's invoice number.")
        if self.purchase_invoice_number_exists(supplier_id, invoice_number):
            raise ValueError(f"Invoice {invoice_number} from {supplier['name']} has already been entered.")
        if not lines:
            raise ValueError("Add at least one line.")
        today = datetime.now().date()
        clean = []
        for n, li in enumerate(lines, start=1):
            qty = int(li.get("quantity") or 0)
            free = int(li.get("free_quantity") or 0)
            rate = float(li.get("purchase_price") or 0)
            mrp = float(li.get("mrp") or 0)
            sp = float(li.get("selling_price") or 0) or mrp
            gst = float(li.get("gst_rate") or 0)
            name = (li.get("medicine_name") or "").strip()
            if not li.get("medicine_id") and not name:
                raise ValueError(f"Line {n}: choose a medicine.")
            if not (li.get("batch_number") or "").strip():
                raise ValueError(f"Line {n}: batch number is required.")
            if qty <= 0:
                raise ValueError(f"Line {n}: quantity must be at least 1.")
            if free < 0 or rate < 0 or mrp < 0:
                raise ValueError(f"Line {n}: values can't be negative.")
            if mrp <= 0:
                raise ValueError(f"Line {n}: enter the MRP.")
            if sp > mrp:
                raise ValueError(f"Line {n}: selling price can't be higher than MRP.")
            if not 0 <= gst <= 28:
                raise ValueError(f"Line {n}: GST must be between 0 and 28%.")
            try:
                exp = datetime.strptime(li.get("expiry_date") or "", "%Y-%m-%d").date()
            except ValueError:
                raise ValueError(f"Line {n}: expiry date is required.")
            if exp < today:
                raise ValueError(f"Line {n}: this batch has already expired.")
            clean.append(dict(li, quantity=qty, free_quantity=free, purchase_price=rate, mrp=mrp,
                              selling_price=sp, gst_rate=gst, medicine_name=name))
        taxable = round(sum(l["quantity"] * l["purchase_price"] for l in clean), 2)
        tax = round(sum(l["quantity"] * l["purchase_price"] * l["gst_rate"] / 100 for l in clean), 2)
        total = round(taxable + tax, 2)
        with self.transaction():
            purchase_id = self.execute(
                """INSERT INTO purchases (supplier_id, supplier_name, supplier_gst_number, invoice_number,
                                           invoice_date, total_amount, created_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (supplier_id, supplier["name"], supplier["gst_number"], invoice_number, invoice_date, total, user_id))
            for l in clean:
                mid = l.get("medicine_id")
                if not mid:
                    found = self.find_medicine_by_name(l["medicine_name"])
                    if found:
                        mid = found["id"]
                    else:
                        sch = l.get("schedule_type") or "OTC"
                        mid = self.execute(
                            """INSERT INTO medicines (medicine_name, generic_name, hsn_code, gst_rate, minimum_stock,
                                                       schedule_type, requires_prescription)
                               VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            (l["medicine_name"], (l.get("generic_name") or "").strip(), (l.get("hsn_code") or "").strip(),
                             l["gst_rate"], self.default_minimum_stock(), sch, self.requires_prescription_for(sch)))
                        self.log_activity(user_id, "MEDICINE_ADDED", f"{l['medicine_name']} (via purchase {invoice_number})")
                units = l["quantity"] + l["free_quantity"]
                existing = self.batch_by_number(mid, l["batch_number"])
                if existing is not None:
                    batch_id = existing["id"]
                    self.execute("UPDATE batches SET free_quantity = free_quantity + ?, purchase_price = ?, mrp = ?, "
                                 "selling_price = ? WHERE id = ?",
                                 (l["free_quantity"], l["purchase_price"], l["mrp"], l["selling_price"], batch_id))
                else:
                    batch_id = self.execute(
                        """INSERT INTO batches (medicine_id, batch_number, manufacturer, expiry_date, supplier,
                                                 purchase_price, selling_price, mrp, quantity, free_quantity)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                        (mid, l["batch_number"].strip(), (l.get("manufacturer") or "").strip(), l["expiry_date"],
                         supplier["name"], l["purchase_price"], l["selling_price"], l["mrp"], l["free_quantity"]))
                self.adjust_batch_stock(batch_id, units, "PURCHASE", reference_id=purchase_id, user_id=user_id)
                self.execute(
                    """INSERT INTO purchase_items (purchase_id, medicine_id, batch_id, quantity, purchase_price, gst_rate)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (purchase_id, mid, batch_id, l["quantity"], l["purchase_price"], l["gst_rate"]))
            self.execute(
                """INSERT INTO supplier_transactions (supplier_id, transaction_type, reference_id, amount, notes, created_by)
                   VALUES (?, 'PURCHASE', ?, ?, ?, ?)""",
                (supplier_id, purchase_id, total, f"Invoice {invoice_number}" + (f" — {notes}" if notes else ""), user_id))
            self.log_activity(user_id, "PURCHASE_RECORDED", f"invoice={invoice_number} supplier={supplier['name']} total={total}")
            self.enqueue_sync("purchase", {"purchase_id": purchase_id, "invoice_number": invoice_number})
        return {"purchase_id": purchase_id, "taxable": taxable, "tax": tax, "total": total}

    def purchase_register(self, date_from, date_to, supplier_id=None):
        sql = """SELECT p.*, COUNT(pi.id) AS lines,
                        COALESCE(SUM(pi.quantity * pi.purchase_price), 0) AS taxable,
                        COALESCE(SUM(pi.quantity * pi.purchase_price * pi.gst_rate / 100.0), 0) AS tax
                 FROM purchases p LEFT JOIN purchase_items pi ON pi.purchase_id = p.id
                 WHERE COALESCE(p.invoice_date, date(p.created_at, 'localtime')) BETWEEN ? AND ?"""
        params = [date_from, date_to]
        if supplier_id:
            sql += " AND p.supplier_id = ?"
            params.append(supplier_id)
        sql += " GROUP BY p.id ORDER BY COALESCE(p.invoice_date, p.created_at) DESC, p.id DESC"
        return self.query(sql, tuple(params))

    def purchase_lines(self, purchase_id):
        return self.query(
            """SELECT pi.*, m.medicine_name, b.batch_number, b.expiry_date, b.free_quantity, b.mrp
               FROM purchase_items pi JOIN medicines m ON m.id = pi.medicine_id
               LEFT JOIN batches b ON b.id = pi.batch_id WHERE pi.purchase_id = ?""", (purchase_id,))

    # ---------- returns to supplier ----------
    def returnable_batches(self, supplier_name=None, expired_only=True):
        sql = """SELECT b.*, m.medicine_name FROM batches b JOIN medicines m ON m.id = b.medicine_id
                 WHERE b.archived = 0 AND b.quantity > 0"""
        params = []
        if expired_only:
            sql += " AND b.expiry_date < ?"
            params.append(self._today())
        if supplier_name:
            sql += " AND LOWER(COALESCE(b.supplier, '')) = LOWER(?)"
            params.append(supplier_name)
        sql += " ORDER BY b.expiry_date, m.medicine_name"
        return self.query(sql, tuple(params))

    def return_to_supplier(self, supplier_id, items, notes="", user_id=None):
        """items: [{batch_id, quantity}] -> removes the stock (SUPPLIER_RETURN)
        and posts a DEBIT_NOTE on the supplier ledger at purchase rate."""
        if not items:
            raise ValueError("Select at least one batch to return.")
        supplier = self.query_one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
        if supplier is None:
            raise ValueError("Choose a supplier.")
        total = 0.0
        with self.transaction():
            rid = self.execute("INSERT INTO supplier_returns (supplier_id, debit_amount, notes, created_by) "
                               "VALUES (?, 0, ?, ?)", (supplier_id, notes, user_id))
            for it in items:
                b = self.query_one("SELECT * FROM batches WHERE id = ?", (it["batch_id"],))
                qty = int(it["quantity"])
                if b is None or qty <= 0 or qty > b["quantity"]:
                    raise ValueError("A return quantity is more than the stock in that batch.")
                rate = float(b["purchase_price"] or 0)
                total += qty * rate
                self.execute("INSERT INTO supplier_return_items (return_id, batch_id, quantity, rate) VALUES (?, ?, ?, ?)",
                             (rid, b["id"], qty, rate))
                self.adjust_batch_stock(b["id"], -qty, "SUPPLIER_RETURN", reference_id=rid, user_id=user_id)
            total = round(total, 2)
            self.execute("UPDATE supplier_returns SET debit_amount = ? WHERE id = ?", (total, rid))
            if total > 0:
                self.execute(
                    """INSERT INTO supplier_transactions (supplier_id, transaction_type, reference_id, amount, notes, created_by)
                       VALUES (?, 'DEBIT_NOTE', ?, ?, ?, ?)""",
                    (supplier_id, rid, total, f"Stock returned (return #{rid})" + (f" — {notes}" if notes else ""), user_id))
            self.log_activity(user_id, "SUPPLIER_RETURN", f"supplier_id={supplier_id} return_id={rid} value={total}")
        return {"return_id": rid, "debit_amount": total}

    # ---------- customers & credit ----------
    def customer_list(self, search=""):
        """One pass over sales and payments (2.2): the old per-customer
        subqueries took 46 s with 4,000 customers and a year of bills."""
        like = f"%{(search or '').strip()}%"
        return self.query(
            """WITH s AS (
                   SELECT customer_id, COUNT(*) AS bills, SUM(grand_total) AS spent,
                          SUM(CASE WHEN payment_status IN ('Credit','Partial')
                                   THEN grand_total - amount_paid - COALESCE(points_value, 0) ELSE 0 END) AS owed,
                          MAX(created_at) AS last_bill
                   FROM sales WHERE voided = 0 AND customer_id IS NOT NULL GROUP BY customer_id),
                 p AS (SELECT customer_id, SUM(amount) AS paid FROM customer_payments GROUP BY customer_id)
               SELECT c.*, COALESCE(s.bills, 0) AS bills, COALESCE(s.spent, 0) AS spent,
                      COALESCE(s.owed, 0) - COALESCE(p.paid, 0) AS outstanding, s.last_bill
               FROM customers c LEFT JOIN s ON s.customer_id = c.id LEFT JOIN p ON p.customer_id = c.id
               WHERE c.name LIKE :q OR COALESCE(c.mobile, '') LIKE :q
               ORDER BY outstanding DESC, last_bill DESC""", {"q": like})

    def customer_balance(self, customer_id):
        row = self.query_one(
            """SELECT (SELECT COALESCE(SUM(grand_total - amount_paid - COALESCE(points_value, 0)), 0) FROM sales
                       WHERE customer_id = ? AND voided = 0 AND payment_status IN ('Credit','Partial'))
                    - (SELECT COALESCE(SUM(amount), 0) FROM customer_payments WHERE customer_id = ?) AS bal""",
            (customer_id, customer_id))
        return round(row["bal"] or 0, 2)

    def customer_statement(self, customer_id):
        """Bills and payments in date order with a running balance of what's owed."""
        sales = self.query("SELECT * FROM sales WHERE customer_id = ? AND voided = 0", (customer_id,))
        pays = self.query("SELECT * FROM customer_payments WHERE customer_id = ?", (customer_id,))
        entries = []
        for s in sales:
            due = (round((s["grand_total"] or 0) - (s["amount_paid"] or 0) - (s["points_value"] or 0), 2)
                   if s["payment_status"] in ("Credit", "Partial") else 0)
            entries.append({"date": s["created_at"], "kind": "Bill", "ref": s["invoice_number"],
                            "amount": s["grand_total"], "paid": s["amount_paid"], "due": due, "method": s["payment_method"]})
        for p in pays:
            entries.append({"date": p["created_at"], "kind": "Return" if p["method"] == "Return" else "Payment",
                            "ref": p["reference"] or "",
                            "amount": p["amount"], "paid": p["amount"], "due": -p["amount"], "method": p["method"]})
        entries.sort(key=lambda e: e["date"] or "")
        bal = 0.0
        for e in entries:
            bal = round(bal + e["due"], 2)
            e["balance"] = bal
        return entries

    def receive_customer_payment(self, customer_id, amount, method="Cash", reference="", user_id=None):
        amount = round(float(amount or 0), 2)
        if amount <= 0:
            raise ValueError("Enter the amount received.")
        if method not in ("Cash", "UPI", "Card"):
            raise ValueError("Payment method must be Cash, UPI or Card.")
        bal = self.customer_balance(customer_id)
        if amount > bal + 0.005:
            raise ValueError(f"That's more than the balance due ({bal:.2f}).")
        with self.transaction():
            pid = self.execute("INSERT INTO customer_payments (customer_id, amount, method, reference, created_by) "
                               "VALUES (?, ?, ?, ?, ?)", (customer_id, amount, method, (reference or "").strip(), user_id))
            self.log_activity(user_id, "CREDIT_COLLECTED", f"customer_id={customer_id} amount={amount} via {method}")
            self.enqueue_sync("customer_payment", {"customer_id": customer_id, "amount": amount})
        return pid

    def save_customer(self, name, mobile="", address="", customer_id=None, credit_limit=None, date_of_birth=None,
                      gst_number=None):
        if credit_limit is not None and float(credit_limit) < 0:
            raise ValueError("Credit limit can't be negative.")
        if gst_number and len(gst_number.strip()) != 15:
            raise ValueError("A GSTIN has 15 characters.")
        name = (name or "").strip()
        if not name:
            raise ValueError("Customer name is required.")
        mobile = (mobile or "").strip()
        if mobile:
            clash = self.query_one("SELECT id FROM customers WHERE mobile = ? AND id != ?", (mobile, customer_id or -1))
            if clash:
                raise ValueError("Another customer already has this mobile number.")
        if customer_id is None:
            customer_id = self.execute("INSERT INTO customers (name, mobile, address, customer_type) VALUES (?, ?, ?, ?)",
                                       (name, mobile, (address or "").strip(), "Registered" if mobile else "Walk-in"))
        else:
            self.execute("UPDATE customers SET name = ?, mobile = ?, address = ? WHERE id = ?",
                         (name, mobile, (address or "").strip(), customer_id))
        if credit_limit is not None:
            self.execute("UPDATE customers SET credit_limit = ? WHERE id = ?", (float(credit_limit), customer_id))
        if date_of_birth is not None:
            self.execute("UPDATE customers SET date_of_birth = ? WHERE id = ?", (date_of_birth or None, customer_id))
        if gst_number is not None:
            g = (gst_number or "").strip().upper()
            self.execute("UPDATE customers SET gst_number = ? WHERE id = ?", (g, customer_id))
        return customer_id

    # ---------- day-end closing ----------
    def day_summary(self, day):
        """Money for one local date. Paid-now amounts on credit bills are
        treated as cash; change returned is never counted (amount_paid is
        capped at the bill total when saved)."""
        sales = self.query(
            """SELECT payment_method AS method, COUNT(*) AS bills, SUM(grand_total) AS total, SUM(amount_paid) AS paid,
                      SUM(COALESCE(points_value, 0)) AS points
               FROM sales WHERE voided = 0 AND date(created_at, 'localtime') = ? GROUP BY payment_method""", (day,))
        refunds = self.query(
            """SELECT COALESCE(refund_method, 'Cash') AS method, COUNT(*) AS n, SUM(refund_amount) AS total
               FROM returns WHERE date(created_at, 'localtime') = ? GROUP BY refund_method""", (day,))
        collections = self.query(
            """SELECT method, COUNT(*) AS n, SUM(amount) AS total FROM customer_payments
               WHERE date(created_at, 'localtime') = ? AND method != 'Return' GROUP BY method""", (day,))
        adjusted = self.query_one(
            """SELECT COALESCE(SUM(r.refund_amount - COALESCE(
                          (SELECT SUM(p.amount) FROM customer_payments p
                           WHERE p.method = 'Return' AND p.reference = r.return_number), 0)), 0) AS cash_part
               FROM returns r WHERE r.refund_method = ? AND date(r.created_at, 'localtime') = ?""",
            (self.CREDIT_ADJUSTMENT, day))
        voided = self.query_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(grand_total), 0) AS total FROM sales "
            "WHERE voided = 1 AND date(voided_at, 'localtime') = ?", (day,))

        def by(rows, key, field):
            return {r[key] or "Other": round(r[field] or 0, 2) for r in rows}
        paid = by(sales, "method", "paid")
        cash_in = paid.get("Cash", 0) + paid.get("Credit", 0)
        cash_collected = by(collections, "method", "total").get("Cash", 0)
        cash_refunds = by(refunds, "method", "total").get("Cash", 0) + round(adjusted["cash_part"] or 0, 2)
        closing = self.query_one("SELECT * FROM day_closings WHERE close_date = ?", (day,))
        return {
            "date": day, "sales": sales, "refunds": refunds, "collections": collections, "voided": voided,
            "bills": sum(r["bills"] for r in sales), "revenue": round(sum(r["total"] or 0 for r in sales), 2),
            "credit_given": round(sum((r["total"] or 0) - (r["paid"] or 0) - (r["points"] or 0) for r in sales), 2),
            "points_redeemed_value": round(sum(r["points"] or 0 for r in sales), 2),
            "expected_cash": round(cash_in + cash_collected - cash_refunds, 2),
            "closing": closing,
        }

    def save_day_closing(self, day, counted_cash, notes="", user_id=None):
        s = self.day_summary(day)
        counted = round(float(counted_cash or 0), 2)
        diff = round(counted - s["expected_cash"], 2)
        self.execute(
            """INSERT INTO day_closings (close_date, expected_cash, counted_cash, difference, notes, created_by)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(close_date) DO UPDATE SET expected_cash = excluded.expected_cash,
                   counted_cash = excluded.counted_cash, difference = excluded.difference,
                   notes = excluded.notes, created_by = excluded.created_by, created_at = datetime('now')""",
            (day, s["expected_cash"], counted, diff, (notes or "").strip(), user_id))
        self.log_activity(user_id, "DAY_CLOSED", f"{day} expected={s['expected_cash']} counted={counted} diff={diff}")
        return diff

    # ---------- GST summary (GSTR-3B style) ----------
    def gst_summary(self, date_from, date_to):
        """Per GST rate: output (sales less returns) and input (purchases)."""
        out_rows = self.query(
            """SELECT si.gst_rate AS rate, SUM(si.total - si.tax_amount) AS taxable, SUM(si.tax_amount) AS tax
               FROM sale_items si JOIN sales s ON s.id = si.sale_id
               WHERE s.voided = 0 AND date(s.created_at, 'localtime') BETWEEN ? AND ? GROUP BY si.gst_rate""",
            (date_from, date_to))
        ret_rows = self.query(
            """SELECT ri.gst_rate AS rate, SUM(ri.total - ri.tax_amount) AS taxable, SUM(ri.tax_amount) AS tax
               FROM return_items ri JOIN returns r ON r.id = ri.return_id
               WHERE date(r.created_at, 'localtime') BETWEEN ? AND ? GROUP BY ri.gst_rate""",
            (date_from, date_to))
        in_rows = self.query(
            """SELECT pi.gst_rate AS rate, SUM(pi.quantity * pi.purchase_price) AS taxable,
                      SUM(pi.quantity * pi.purchase_price * pi.gst_rate / 100.0) AS tax
               FROM purchase_items pi JOIN purchases p ON p.id = pi.purchase_id
               WHERE COALESCE(p.invoice_date, date(p.created_at, 'localtime')) BETWEEN ? AND ?
                     AND COALESCE(p.cancelled, 0) = 0
               GROUP BY pi.gst_rate""", (date_from, date_to))
        rates = sorted({r["rate"] for r in list(out_rows) + list(ret_rows) + list(in_rows)})
        o = {r["rate"]: r for r in out_rows}
        rt = {r["rate"]: r for r in ret_rows}
        i = {r["rate"]: r for r in in_rows}
        result = []
        for rate in rates:
            out_taxable = (o[rate]["taxable"] if rate in o else 0) - (rt[rate]["taxable"] if rate in rt else 0)
            out_tax = (o[rate]["tax"] if rate in o else 0) - (rt[rate]["tax"] if rate in rt else 0)
            in_taxable = i[rate]["taxable"] if rate in i else 0
            in_tax = i[rate]["tax"] if rate in i else 0
            result.append({"rate": rate, "out_taxable": round(out_taxable, 2), "out_tax": round(out_tax, 2),
                           "in_taxable": round(in_taxable, 2), "in_tax": round(in_tax, 2),
                           "net_tax": round(out_tax - in_tax, 2)})
        return result

    # ---------- activity log ----------
    def activity(self, date_from, date_to, user_id=None, action=None, text="", limit=2000):
        sql = """SELECT a.*, u.username FROM activity_log a LEFT JOIN users u ON u.id = a.user_id
                 WHERE date(a.created_at, 'localtime') BETWEEN ? AND ?"""
        params = [date_from, date_to]
        if user_id:
            sql += " AND a.user_id = ?"
            params.append(user_id)
        if action:
            sql += " AND a.action = ?"
            params.append(action)
        if text:
            sql += " AND (a.details LIKE ? OR a.action LIKE ?)"
            params += [f"%{text}%", f"%{text}%"]
        sql += " ORDER BY a.id DESC LIMIT ?"
        params.append(limit)
        return self.query(sql, tuple(params))

    def activity_actions(self):
        return [r["action"] for r in self.query("SELECT DISTINCT action FROM activity_log ORDER BY action")]

    # ---------- returns against credit bills ----------
    CREDIT_ADJUSTMENT = "Credit adjustment"

    def credit_adjustment_split(self, sale_id, refund_amount):
        """(taken off balance, refunded in cash) if this refund were adjusted
        against the bill's customer's credit balance."""
        sale = self.query_one("SELECT customer_id FROM sales WHERE id = ?", (sale_id,))
        if not sale or not sale["customer_id"]:
            return 0.0, round(refund_amount, 2)
        adj = round(min(refund_amount, max(0.0, self.customer_balance(sale["customer_id"]))), 2)
        return adj, round(refund_amount - adj, 2)

    # ---------- held bills (saved, survive a restart) ----------
    MAX_HELD_BILLS = 20

    def hold_bill(self, snapshot, user_id=None):
        import json
        n = self.query_one("SELECT COUNT(*) AS c FROM held_bills")["c"]
        if n >= self.MAX_HELD_BILLS:
            raise ValueError(f"{n} bills are already on hold. Resume or discard one first.")
        if not snapshot.get("cart"):
            raise ValueError("There's nothing on this bill to hold.")
        return self.execute(
            "INSERT INTO held_bills (payload, customer, total, lines, created_by) VALUES (?, ?, ?, ?, ?)",
            (json.dumps(snapshot, default=str), snapshot.get("customer") or "", float(snapshot.get("total") or 0),
             len(snapshot["cart"]), user_id))

    def held_bills(self):
        return self.query(
            "SELECT h.id, h.customer, h.total, h.lines, h.created_at, u.username FROM held_bills h "
            "LEFT JOIN users u ON u.id = h.created_by ORDER BY h.id")

    def take_held_bill(self, held_id):
        """Returns the saved snapshot and removes it from the hold list."""
        import json
        row = self.query_one("SELECT payload FROM held_bills WHERE id = ?", (held_id,))
        if row is None:
            raise ValueError("That held bill is no longer there (someone may have resumed it).")
        self.execute("DELETE FROM held_bills WHERE id = ?", (held_id,))
        return json.loads(row["payload"])

    def discard_held_bill(self, held_id, user_id=None):
        self.execute("DELETE FROM held_bills WHERE id = ?", (held_id,))
        self.log_activity(user_id, "HELD_BILL_DISCARDED", f"held_id={held_id}")

    # =====================================================================
    # 2.1 (PharmAssist)
    # =====================================================================
    # ---------- admin recovery code ----------
    RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I lookalikes

    def create_recovery_code(self, user_id=None):
        """New one-time code that lets an admin reset their password if they
        forget it (each PC is standalone, so there's no "email me a link").
        Only a hash is stored; the code is shown once to write down."""
        import secrets
        from auth import hash_password
        raw = "".join(secrets.choice(self.RECOVERY_ALPHABET) for _ in range(12))
        code = f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"
        self.meta_set("recovery_hash", hash_password(raw))
        self.meta_set("recovery_created_at", datetime.now().isoformat(timespec="seconds"))
        self.meta_set("recovery_failures", "0")
        self.log_activity(user_id, "RECOVERY_CODE_CREATED", "new admin recovery code issued")
        return code

    def has_recovery_code(self):
        return bool(self.meta_get("recovery_hash"))

    @classmethod
    def _normalise_code(cls, code):
        return "".join(ch for ch in (code or "").upper() if ch in cls.RECOVERY_ALPHABET)

    def recover_admin(self, code, username, new_password):
        """Resets an admin's password with the recovery code. The code is
        used up; returns a NEW code to write down. 5 wrong tries lock
        recovery for 15 minutes."""
        from auth import hash_password, verify_password
        locked_until = self.meta_get("recovery_locked_until")
        if locked_until and locked_until > datetime.now().isoformat(timespec="seconds"):
            raise ValueError("Too many wrong recovery codes. Try again in 15 minutes.")
        stored = self.meta_get("recovery_hash")
        if not stored:
            raise ValueError("No recovery code was set up on this PC. Restore a backup, or contact support.")
        if len(new_password or "") < 6:
            raise ValueError("The new password needs at least 6 characters.")
        user = self.query_one("SELECT * FROM users WHERE username = ? AND role = 'admin'", ((username or "").strip(),))
        if not verify_password(self._normalise_code(code), stored) or user is None:
            fails = int(self.meta_get("recovery_failures", "0") or 0) + 1
            self.meta_set("recovery_failures", str(fails))
            if fails >= 5:
                self.meta_set("recovery_locked_until",
                              (datetime.now() + timedelta(minutes=15)).isoformat(timespec="seconds"))
                self.meta_set("recovery_failures", "0")
            raise ValueError("That recovery code or admin username isn't right.")
        self.execute("UPDATE users SET password_hash = ?, must_change_password = 0, active = 1, "
                     "failed_login_attempts = 0, locked_until = NULL WHERE id = ?",
                     (hash_password(new_password), user["id"]))
        self.meta_set("recovery_failures", "0")
        self.log_activity(user["id"], "PASSWORD_RECOVERED", f"admin {user['username']} reset with recovery code")
        return self.create_recovery_code(user["id"])

    # ---------- find any bill ----------
    def find_bills(self, text="", limit=200):
        q = (text or "").strip()
        like = f"%{q}%"
        return self.query(
            """SELECT s.*, c.name AS customer_name, c.mobile AS customer_mobile FROM sales s
               LEFT JOIN customers c ON c.id = s.customer_id
               WHERE (:q = '' OR s.invoice_number LIKE :like OR c.name LIKE :like OR c.mobile LIKE :like
                      OR s.doctor_name LIKE :like OR s.prescription_number LIKE :like
                      OR date(s.created_at, 'localtime') = :q)
               ORDER BY s.id DESC LIMIT :limit""", {"q": q, "like": like, "limit": limit})

    def sale_items_for_print(self, sale_id):
        return self.query(
            """SELECT m.medicine_name, m.hsn_code, si.quantity, si.rate, si.gst_rate, si.tax_amount, si.total,
                      b.batch_number, b.expiry_date
               FROM sale_items si JOIN medicines m ON m.id = si.medicine_id
               LEFT JOIN batches b ON b.id = si.batch_id WHERE si.sale_id = ? ORDER BY si.id""", (sale_id,))

    # ---------- cancel a purchase invoice ----------
    def cancel_purchase(self, purchase_id, reason, user_id=None):
        """Reverses a purchase entered by mistake: removes the units it added
        to stock and posts a debit note for its full amount. Refused if any of
        those units have already been sold or returned (stock is lower than
        what the invoice added) -- then fix it with a stock adjustment."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("Give a reason for cancelling.")
        p = self.query_one("SELECT * FROM purchases WHERE id = ?", (purchase_id,))
        if p is None:
            raise ValueError("Purchase not found.")
        if p["cancelled"]:
            raise ValueError("This purchase is already cancelled.")
        lines = self.query(
            """SELECT pi.*, b.quantity AS in_stock, b.free_quantity, b.batch_number, m.medicine_name
               FROM purchase_items pi JOIN batches b ON b.id = pi.batch_id
               JOIN medicines m ON m.id = pi.medicine_id WHERE pi.purchase_id = ?""", (purchase_id,))
        # units this invoice added per batch (paid qty + any free qty logged on this purchase)
        added = {}
        for l in lines:
            logged = self.query_one(
                "SELECT COALESCE(SUM(change_qty), 0) AS q FROM inventory_log WHERE batch_id = ? AND reason = 'PURCHASE' "
                "AND reference_id = ?", (l["batch_id"], purchase_id))["q"]
            added[l["batch_id"]] = (logged or l["quantity"], l)
        short = [f"{l['medicine_name']} batch {l['batch_number']}: {qty} received, {l['in_stock']} left"
                 for qty, l in added.values() if l["in_stock"] < qty]
        if short:
            raise ValueError("Some of this stock has already been sold, so the invoice can't be cancelled:\n"
                             + "\n".join(short) + "\n\nCorrect the stock with Inventory → Adjust stock instead.")
        with self.transaction():
            for batch_id, (qty, _l) in added.items():
                self.adjust_batch_stock(batch_id, -qty, "PURCHASE_CANCELLED", reference_id=purchase_id, user_id=user_id)
            if p["supplier_id"]:
                self.execute(
                    """INSERT INTO supplier_transactions (supplier_id, transaction_type, reference_id, amount, notes, created_by)
                       VALUES (?, 'DEBIT_NOTE', ?, ?, ?, ?)""",
                    (p["supplier_id"], purchase_id, p["total_amount"],
                     f"Cancelled invoice {p['invoice_number']}: {reason}", user_id))
            self.execute("UPDATE purchases SET cancelled = 1, cancel_reason = ?, cancelled_at = datetime('now') WHERE id = ?",
                         (reason, purchase_id))
            self.log_activity(user_id, "PURCHASE_CANCELLED", f"invoice={p['invoice_number']} reason={reason}")

    # ---------- doctors ----------
    def save_doctor(self, name, registration_no="", clinic="", phone="", doctor_id=None):
        name = (name or "").strip()
        if not name:
            raise ValueError("Doctor's name is required.")
        existing = self.query_one("SELECT * FROM doctors WHERE name = ? COLLATE NOCASE", (name,))
        if doctor_id is None and existing:
            # fill in details that were missing, never overwrite
            for col, val in (("registration_no", registration_no), ("clinic", clinic), ("phone", phone)):
                if (val or "").strip() and not existing[col]:
                    self.execute(f"UPDATE doctors SET {col} = ? WHERE id = ?", (val.strip(), existing["id"]))
            return existing["id"]
        if doctor_id is None:
            return self.execute("INSERT INTO doctors (name, registration_no, clinic, phone) VALUES (?, ?, ?, ?)",
                                (name, (registration_no or "").strip(), (clinic or "").strip(), (phone or "").strip()))
        self.execute("UPDATE doctors SET name = ?, registration_no = ?, clinic = ?, phone = ? WHERE id = ?",
                     (name, (registration_no or "").strip(), (clinic or "").strip(), (phone or "").strip(), doctor_id))
        return doctor_id

    def doctors(self, search=""):
        like = f"%{(search or '').strip()}%"
        return self.query(
            """SELECT d.*, (SELECT COUNT(*) FROM sales s WHERE s.doctor_id = d.id) AS bills
               FROM doctors d WHERE d.name LIKE ? OR COALESCE(d.registration_no,'') LIKE ? OR COALESCE(d.clinic,'') LIKE ?
               ORDER BY bills DESC, d.name""", (like, like, like))

    def find_doctor(self, name):
        return self.query_one("SELECT * FROM doctors WHERE name = ? COLLATE NOCASE", ((name or "").strip(),))

    # ---------- prescription photos ----------
    MAX_RX_IMAGE_BYTES = 3 * 1024 * 1024

    def add_rx_image(self, image_bytes, sale_id=None, customer_id=None, note="", user_id=None):
        if not image_bytes:
            raise ValueError("The image is empty.")
        if len(image_bytes) > self.MAX_RX_IMAGE_BYTES:
            raise ValueError("The image is too large (over 3 MB after resizing).")
        return self.execute(
            "INSERT INTO prescription_images (sale_id, customer_id, image, note, created_by) VALUES (?, ?, ?, ?, ?)",
            (sale_id, customer_id, sqlite3.Binary(image_bytes), note, user_id))

    def rx_images(self, sale_id=None, customer_id=None):
        if sale_id:
            return self.query("SELECT * FROM prescription_images WHERE sale_id = ? ORDER BY id", (sale_id,))
        return self.query("SELECT * FROM prescription_images WHERE customer_id = ? ORDER BY id DESC", (customer_id,))

    # ---------- patient history & refill reminders ----------
    def customer_medicine_history(self, customer_id):
        return self.query(
            """SELECT m.id AS medicine_id, m.medicine_name, m.generic_name, COUNT(DISTINCT s.id) AS times,
                      SUM(si.quantity) AS units, MAX(s.created_at) AS last_bought, MIN(s.created_at) AS first_bought,
                      (SELECT rp.every_days FROM refill_plans rp WHERE rp.customer_id = ? AND rp.medicine_id = m.id
                       AND rp.active = 1) AS refill_every
               FROM sale_items si JOIN sales s ON s.id = si.sale_id JOIN medicines m ON m.id = si.medicine_id
               WHERE s.customer_id = ? AND s.voided = 0
               GROUP BY m.id ORDER BY last_bought DESC""", (customer_id, customer_id))

    def save_refill_plan(self, customer_id, medicine_id, every_days):
        every_days = int(every_days)
        if not 1 <= every_days <= 365:
            raise ValueError("Refill interval must be between 1 and 365 days.")
        self.execute(
            """INSERT INTO refill_plans (customer_id, medicine_id, every_days, active) VALUES (?, ?, ?, 1)
               ON CONFLICT(customer_id, medicine_id) DO UPDATE SET every_days = excluded.every_days, active = 1""",
            (customer_id, medicine_id, every_days))

    def stop_refill_plan(self, customer_id, medicine_id):
        self.execute("UPDATE refill_plans SET active = 0 WHERE customer_id = ? AND medicine_id = ?",
                     (customer_id, medicine_id))

    def suggest_refills(self, customer_id):
        """Medicines this customer bought on 2+ separate days, with the average
        gap between purchases as a suggested interval."""
        rows = self.query(
            """SELECT si.medicine_id, m.medicine_name, date(s.created_at, 'localtime') AS d
               FROM sale_items si JOIN sales s ON s.id = si.sale_id JOIN medicines m ON m.id = si.medicine_id
               WHERE s.customer_id = ? AND s.voided = 0 ORDER BY si.medicine_id, d""", (customer_id,))
        by_med = {}
        for r in rows:
            by_med.setdefault((r["medicine_id"], r["medicine_name"]), []).append(r["d"])
        out = []
        for (mid, name), dates in by_med.items():
            days = sorted(set(dates))
            if len(days) < 2:
                continue
            gaps = [(datetime.strptime(b, "%Y-%m-%d") - datetime.strptime(a, "%Y-%m-%d")).days
                    for a, b in zip(days, days[1:])]
            avg = max(1, min(365, round(sum(gaps) / len(gaps))))
            out.append({"medicine_id": mid, "medicine_name": name, "purchases": len(days), "suggested_days": avg})
        return out

    def refills_due(self, within_days=3):
        """Active refill plans whose next due date (last purchase + interval)
        is within `within_days` from today, or already past."""
        rows = self.query(
            """SELECT rp.*, c.name AS customer_name, c.mobile, m.medicine_name,
                      (SELECT MAX(date(s.created_at, 'localtime')) FROM sale_items si JOIN sales s ON s.id = si.sale_id
                       WHERE s.customer_id = rp.customer_id AND si.medicine_id = rp.medicine_id AND s.voided = 0) AS last_bought
               FROM refill_plans rp JOIN customers c ON c.id = rp.customer_id JOIN medicines m ON m.id = rp.medicine_id
               WHERE rp.active = 1""")
        today = datetime.now().date()
        out = []
        for r in rows:
            if not r["last_bought"]:
                continue
            due = datetime.strptime(r["last_bought"], "%Y-%m-%d").date() + timedelta(days=r["every_days"])
            if (due - today).days <= within_days:
                d = dict(r)
                d["due_date"] = due.isoformat()
                d["days_left"] = (due - today).days
                out.append(d)
        return sorted(out, key=lambda x: x["due_date"])

    def mark_refill_reminded(self, plan_id):
        self.execute("UPDATE refill_plans SET last_reminded_at = datetime('now') WHERE id = ?", (plan_id,))

    # ---------- loyalty & credit limit ----------
    def loyalty_settings(self):
        s = self.get_settings()
        return {"enabled": bool(s["loyalty_enabled"]), "rupees_per_point": float(s["loyalty_rupees_per_point"] or 100),
                "point_value": float(s["loyalty_point_value"] or 1), "min_redeem": int(s["loyalty_min_redeem"] or 0)}

    def points_balance(self, customer_id):
        if not customer_id:
            return 0
        return int(self.query_one("SELECT COALESCE(SUM(points), 0) AS p FROM loyalty_ledger WHERE customer_id = ?",
                                  (customer_id,))["p"] or 0)

    def points_to_earn(self, amount):
        ls = self.loyalty_settings()
        if not ls["enabled"] or ls["rupees_per_point"] <= 0:
            return 0
        return int(max(0.0, amount) // ls["rupees_per_point"])

    def record_loyalty(self, customer_id, sale_id, earned, redeemed):
        """Called inside the sale transaction."""
        if redeemed:
            self.execute("INSERT INTO loyalty_ledger (customer_id, sale_id, points, reason) VALUES (?, ?, ?, 'REDEEMED')",
                         (customer_id, sale_id, -int(redeemed)))
        if earned:
            self.execute("INSERT INTO loyalty_ledger (customer_id, sale_id, points, reason) VALUES (?, ?, ?, 'EARNED')",
                         (customer_id, sale_id, int(earned)))

    def credit_room(self, customer_id):
        """(limit, balance, room). limit 0 = no limit set."""
        row = self.query_one("SELECT credit_limit FROM customers WHERE id = ?", (customer_id,))
        limit = float(row["credit_limit"] or 0) if row else 0.0
        bal = self.customer_balance(customer_id) if customer_id else 0.0
        return limit, bal, (limit - bal if limit > 0 else None)

    # ---------- near-expiry ----------
    def near_expiry(self, days=None):
        if days is None:
            days = int(self.setting("near_expiry_days", 90) or 90)
        cutoff = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
        return self.query(
            """SELECT b.*, m.medicine_name, m.discount_allowed, m.id AS medicine_id,
                      CAST(julianday(b.expiry_date) - julianday(?) AS INTEGER) AS days_left,
                      b.quantity * b.purchase_price AS value_at_cost
               FROM batches b JOIN medicines m ON m.id = b.medicine_id
               WHERE b.archived = 0 AND b.recalled = 0 AND b.quantity > 0 AND b.expiry_date >= ? AND b.expiry_date <= ?
               ORDER BY b.expiry_date, m.medicine_name""", (self._today(), self._today(), cutoff))

    # ---------- checkout (2.1: one tested path for every sale) ----------
    def max_discount_for(self, role):
        """Highest line discount % this role may give. Admins/pharmacists
        aren't capped; 0 or empty setting = no cap."""
        if role in ("admin", "pharmacist"):
            return 100.0
        cap = float(self.setting("cashier_max_discount", 0) or 0)
        return cap if cap > 0 else 100.0

    def find_or_create_customer(self, name, mobile):
        name, mobile = (name or "").strip(), (mobile or "").strip()
        if not name and not mobile:
            return None
        if mobile:
            row = self.query_one("SELECT id, name FROM customers WHERE mobile = ? ORDER BY id DESC LIMIT 1", (mobile,))
            if row:
                if name and name != row["name"]:
                    self.execute("UPDATE customers SET name = ? WHERE id = ?", (name, row["id"]))
                return row["id"]
        if not name:
            return None
        return self.execute("INSERT INTO customers (name, mobile, customer_type) VALUES (?, ?, ?)",
                            (name, mobile, "Registered" if mobile else "Walk-in"))

    def bill_totals(self, lines):
        """Totals for cart lines (dicts with qty, rate, gst_rate, discount_pct),
        including round-off when it's switched on in Settings."""
        from utils.gst_engine import LineItemCalc, round_bill, summarize_invoice
        calcs = [LineItemCalc(quantity=l["qty"], rate=l["rate"], gst_rate=l["gst_rate"],
                              discount_pct=l.get("discount_pct", 0) or 0) for l in lines]
        t = summarize_invoice(calcs)
        t["exact_total"] = t["grand_total"]
        t["round_off"] = 0.0
        if lines and int(self.setting("round_off", 1) or 0):
            t["grand_total"], t["round_off"] = round_bill(t["grand_total"])
        t["calcs"] = calcs
        return t

    def create_sale(self, lines, *, user_id, role="admin", customer_name="", customer_mobile="",
                    doctor_name="", doctor_reg_no="", prescription_number="", payment_method="Cash",
                    amount_received=None, points_to_redeem=0, register_details=None, rx_images=()):
        """Saves a bill atomically and returns the new sales row id.

        amount_received: cash/UPI/card taken now. None = exactly what's due.
        For Credit, it's what was paid now (the rest goes on the customer's
        account). Points are a tender: their value reduces what's collected.
        Raises ValueError (nothing saved) for any rule broken."""
        if not lines:
            raise ValueError("Add at least one medicine to the bill.")
        today = self._today()
        cap = self.max_discount_for(role)
        for l in lines:
            if (l.get("discount_pct") or 0) > cap + 1e-9:
                raise ValueError(f"Discount on {l['medicine_name']} is {l['discount_pct']:g}%. "
                                 f"Your limit is {cap:g}% — ask the pharmacist or admin.")
            b = self.query_one("SELECT * FROM batches WHERE id = ?", (l["batch_id"],))
            if b is None or b["expiry_date"] < today:
                raise ValueError(f"{l['medicine_name']} batch {l.get('batch_number') or ''} has expired and can't be sold.")
            if b["recalled"]:
                raise ValueError(f"{l['medicine_name']} batch {b['batch_number']} has been recalled and can't be sold.")
            if b["quantity"] < l["qty"]:
                raise ValueError(f"Only {b['quantity']} left of {l['medicine_name']} (batch {b['batch_number']}).")
        restricted = [l for l in lines if l.get("schedule_type") in self.RESTRICTED_SCHEDULES]
        if restricted and not (prescription_number or "").strip():
            raise ValueError("This bill has prescription-only medicine. Enter the prescription number.")
        needs_register = [l for l in lines if l.get("schedule_type") in self.REGISTER_REQUIRED_SCHEDULES]
        if needs_register and not register_details:
            raise ValueError("Schedule H1 / X medicines need the register details.")

        t = self.bill_totals(lines)
        grand = t["grand_total"]
        with self.transaction():
            customer_id = self.find_or_create_customer(customer_name, customer_mobile)
            # loyalty points as a tender
            points_to_redeem = int(points_to_redeem or 0)
            points_value = 0.0
            if points_to_redeem:
                ls = self.loyalty_settings()
                if not ls["enabled"] or not customer_id:
                    raise ValueError("Loyalty points can only be used for a saved customer when loyalty is on.")
                bal = self.points_balance(customer_id)
                if points_to_redeem > bal:
                    raise ValueError(f"The customer has only {bal} points.")
                if points_to_redeem < ls["min_redeem"]:
                    raise ValueError(f"At least {ls['min_redeem']} points must be used at a time.")
                points_value = round(points_to_redeem * ls["point_value"], 2)
                if points_value > grand + 1e-9:
                    raise ValueError("Points used are worth more than the bill.")
            to_collect = round(grand - points_value, 2)
            if payment_method == "Credit":
                paid = min(float(amount_received or 0), to_collect)
                status = "Credit" if paid <= 0 and points_value <= 0 else ("Paid" if paid >= to_collect - 0.005 else "Partial")
                if paid <= 0 and points_value > 0 and to_collect > 0:
                    status = "Partial"
            else:
                received = to_collect if amount_received in (None, 0) else float(amount_received)
                paid = min(received, to_collect)          # change handed back isn't revenue
                status = "Paid" if paid >= to_collect - 0.005 else "Partial"
            due = round(to_collect - paid, 2)
            if due > 0.005:
                if not customer_id or not (customer_name or "").strip():
                    raise ValueError("Enter the customer's name so the unpaid balance can be tracked.")
                limit, bal, room = self.credit_room(customer_id)
                if room is not None and due > room + 0.005:
                    raise ValueError(f"This takes {customer_name.strip()} over their credit limit of "
                                     f"₹{limit:,.2f} (already owes ₹{bal:,.2f}). Collect at least "
                                     f"₹{due - max(room, 0):,.2f} more, or raise the limit in Customers.")
            doctor_id = None
            if (doctor_name or "").strip():
                doctor_id = self.save_doctor(doctor_name, registration_no=doctor_reg_no or
                                             (register_details or {}).get("doctor_registration_no", ""))
            invoice_number = self.next_invoice_number()
            sale_id = self.execute(
                """INSERT INTO sales (invoice_number, customer_id, doctor_name, prescription_number, subtotal,
                                      discount_total, cgst_total, sgst_total, grand_total, payment_method,
                                      payment_status, amount_paid, created_by, round_off, points_redeemed,
                                      points_value, doctor_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (invoice_number, customer_id, (doctor_name or "").strip(), (prescription_number or "").strip(),
                 t["subtotal"], t["discount_total"], t["cgst_total"], t["sgst_total"], grand, payment_method,
                 status, paid, user_id, t["round_off"], points_to_redeem, points_value, doctor_id))
            for l, calc in zip(lines, t["calcs"]):
                self.execute(
                    """INSERT INTO sale_items (sale_id, medicine_id, batch_id, quantity, rate, gst_rate, discount_pct,
                                                tax_amount, total) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (sale_id, l["medicine_id"], l["batch_id"], l["qty"], l["rate"], l["gst_rate"],
                     l.get("discount_pct", 0) or 0, calc.tax_amount, calc.total))
                self.adjust_batch_stock(l["batch_id"], -l["qty"], "SALE", reference_id=sale_id, user_id=user_id)
                if register_details and l.get("schedule_type") in self.REGISTER_REQUIRED_SCHEDULES:
                    rd = register_details
                    if l["schedule_type"] == "Schedule X":
                        self.record_narcotic_dispense(sale_id, l["medicine_id"], l["qty"], rd["patient_name"],
                                                      rd.get("patient_id_reference", ""), rd["doctor_name"],
                                                      rd["doctor_registration_no"], prescription_number, user_id)
                    else:
                        self.record_h1_dispense(sale_id, l["medicine_id"], l["qty"], rd["patient_name"], rd["doctor_name"],
                                                rd["doctor_registration_no"], prescription_number, user_id)
            if customer_id:
                earned = self.points_to_earn(to_collect)
                self.record_loyalty(customer_id, sale_id, earned, points_to_redeem)
            for img in rx_images or ():
                self.add_rx_image(img, sale_id=sale_id, customer_id=customer_id, user_id=user_id)
            self.log_activity(user_id, "BILL_CREATED", invoice_number)
            self.enqueue_sync("sale", {"sale_id": sale_id, "invoice_number": invoice_number})
        return sale_id

    # ---------- GST by HSN (net of returns) & accountant exports ----------
    def gst_by_hsn(self, date_from, date_to):
        """Outward supplies by HSN + rate for GSTR-1 table 12: sales in the
        period minus returns made in the period (credit notes)."""
        sales = self.query(
            """SELECT COALESCE(NULLIF(m.hsn_code, ''), '-') AS hsn, si.gst_rate AS rate, SUM(si.quantity) AS qty,
                      SUM(si.total - si.tax_amount) AS taxable, SUM(si.tax_amount) AS tax, SUM(si.total) AS total
               FROM sale_items si JOIN sales s ON s.id = si.sale_id JOIN medicines m ON m.id = si.medicine_id
               WHERE date(s.created_at, 'localtime') BETWEEN ? AND ? AND s.voided = 0
               GROUP BY hsn, si.gst_rate""", (date_from, date_to))
        rets = self.query(
            """SELECT COALESCE(NULLIF(m.hsn_code, ''), '-') AS hsn, ri.gst_rate AS rate, SUM(ri.quantity) AS qty,
                      SUM(ri.total - ri.tax_amount) AS taxable, SUM(ri.tax_amount) AS tax, SUM(ri.total) AS total
               FROM return_items ri JOIN returns r ON r.id = ri.return_id
               JOIN sale_items si ON si.id = ri.sale_item_id JOIN medicines m ON m.id = si.medicine_id
               WHERE date(r.created_at, 'localtime') BETWEEN ? AND ?
               GROUP BY hsn, ri.gst_rate""", (date_from, date_to))
        out = {}
        for r in sales:
            out[(r["hsn"], r["rate"])] = {"hsn": r["hsn"], "rate": r["rate"], "qty": r["qty"] or 0,
                                          "taxable": r["taxable"] or 0, "tax": r["tax"] or 0, "total": r["total"] or 0,
                                          "returned": 0.0}
        for r in rets:
            d = out.setdefault((r["hsn"], r["rate"]), {"hsn": r["hsn"], "rate": r["rate"], "qty": 0, "taxable": 0.0,
                                                       "tax": 0.0, "total": 0.0, "returned": 0.0})
            d["qty"] -= r["qty"] or 0
            d["taxable"] -= r["taxable"] or 0
            d["tax"] -= r["tax"] or 0
            d["total"] -= r["total"] or 0
            d["returned"] += r["total"] or 0
        rows = sorted(out.values(), key=lambda x: (x["hsn"], x["rate"]))
        for d in rows:
            for k in ("taxable", "tax", "total", "returned"):
                d[k] = round(d[k], 2)
        return rows

    def sales_register(self, date_from, date_to):
        return self.query(
            """SELECT s.*, c.name AS customer_name, c.mobile AS customer_mobile, c.gst_number AS customer_gstin
               FROM sales s LEFT JOIN customers c ON c.id = s.customer_id
               WHERE date(s.created_at, 'localtime') BETWEEN ? AND ? ORDER BY s.id""", (date_from, date_to))

    def doc_summary(self, date_from, date_to):
        """GSTR-1 table 13: invoice number range, total issued, cancelled."""
        row = self.query_one(
            """SELECT MIN(invoice_number) AS first, MAX(invoice_number) AS last, COUNT(*) AS total,
                      SUM(CASE WHEN voided = 1 THEN 1 ELSE 0 END) AS cancelled
               FROM sales WHERE date(created_at, 'localtime') BETWEEN ? AND ?""", (date_from, date_to))
        ret = self.query_one(
            """SELECT MIN(return_number) AS first, MAX(return_number) AS last, COUNT(*) AS total
               FROM returns WHERE date(created_at, 'localtime') BETWEEN ? AND ?""", (date_from, date_to))
        return {"invoices": dict(row), "credit_notes": dict(ret)}

    # =====================================================================
    # 2.2
    # =====================================================================
    # ---------- profit ----------
    def profit_report(self, date_from, date_to):
        """Gross profit = sales value without GST minus what that stock cost
        (the batch's purchase price, after purchase discount), net of returns.
        Lines whose batch has no purchase price are counted in `no_cost_sales`
        and left out of the margin, so a missing cost never shows as profit."""
        days = self.query(
            """SELECT date(s.created_at, 'localtime') AS d,
                      SUM(si.total - si.tax_amount) AS sales,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN si.total - si.tax_amount ELSE 0 END) AS costed_sales,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN si.quantity * b.purchase_price ELSE 0 END) AS cost,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN 0 ELSE si.total - si.tax_amount END) AS no_cost_sales,
                      COUNT(DISTINCT s.id) AS bills
               FROM sale_items si JOIN sales s ON s.id = si.sale_id LEFT JOIN batches b ON b.id = si.batch_id
               WHERE s.voided = 0 AND date(s.created_at, 'localtime') BETWEEN ? AND ?
               GROUP BY d ORDER BY d""", (date_from, date_to))
        rets = {r["d"]: r for r in self.query(
            """SELECT date(r.created_at, 'localtime') AS d,
                      SUM(ri.total - ri.tax_amount) AS sales,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN ri.quantity * b.purchase_price ELSE 0 END) AS cost,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN ri.total - ri.tax_amount ELSE 0 END) AS costed_sales
               FROM return_items ri JOIN returns r ON r.id = ri.return_id LEFT JOIN batches b ON b.id = ri.batch_id
               WHERE date(r.created_at, 'localtime') BETWEEN ? AND ? GROUP BY d""", (date_from, date_to))}
        out = []
        all_days = sorted(set([r["d"] for r in days]) | set(rets))
        by_day = {r["d"]: r for r in days}
        for d in all_days:
            s, r = by_day.get(d), rets.get(d)
            sales = (s["sales"] if s else 0) - (r["sales"] if r else 0)
            costed = (s["costed_sales"] if s else 0) - (r["costed_sales"] if r else 0)
            cost = (s["cost"] if s else 0) - (r["cost"] if r else 0)
            out.append({"date": d, "bills": s["bills"] if s else 0, "sales": round(sales, 2),
                        "cost": round(cost, 2), "profit": round(costed - cost, 2),
                        "margin_pct": round((costed - cost) / costed * 100, 1) if costed > 0 else None,
                        "no_cost_sales": round(s["no_cost_sales"] if s else 0, 2)})
        return out

    def profit_by_medicine(self, date_from, date_to, limit=500):
        return self.query(
            """SELECT m.medicine_name, SUM(si.quantity) AS qty, SUM(si.total - si.tax_amount) AS sales,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN si.quantity * b.purchase_price END) AS cost,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0
                               THEN si.total - si.tax_amount - si.quantity * b.purchase_price END) AS profit,
                      SUM(CASE WHEN COALESCE(b.purchase_price, 0) > 0 THEN 0 ELSE 1 END) AS uncosted_lines
               FROM sale_items si JOIN sales s ON s.id = si.sale_id JOIN medicines m ON m.id = si.medicine_id
               LEFT JOIN batches b ON b.id = si.batch_id
               WHERE s.voided = 0 AND date(s.created_at, 'localtime') BETWEEN ? AND ?
               GROUP BY m.id ORDER BY profit DESC LIMIT ?""", (date_from, date_to, limit))

    def today_profit(self):
        t = self._today()
        rows = self.profit_report(t, t)
        return rows[0] if rows else {"sales": 0, "cost": 0, "profit": 0, "margin_pct": None, "no_cost_sales": 0}

    # ---------- purchase orders ----------
    def last_supplier_for(self, medicine_id):
        row = self.query_one(
            """SELECT su.id, su.name, su.phone FROM purchase_items pi JOIN purchases p ON p.id = pi.purchase_id
               JOIN suppliers su ON su.id = p.supplier_id
               WHERE pi.medicine_id = ? AND COALESCE(p.cancelled, 0) = 0 ORDER BY p.id DESC LIMIT 1""", (medicine_id,))
        if row:
            return dict(row)
        b = self.query_one("SELECT supplier FROM batches WHERE medicine_id = ? AND COALESCE(supplier, '') != '' "
                           "ORDER BY id DESC LIMIT 1", (medicine_id,))
        if b:
            su = self.query_one("SELECT id, name, phone FROM suppliers WHERE name = ? COLLATE NOCASE", (b["supplier"],))
            return dict(su) if su else {"id": None, "name": b["supplier"], "phone": None}
        return None

    def purchase_order_lines(self, sales_window_days=30):
        """Reorder suggestions grouped by the supplier each medicine last came
        from: {supplier name: {"supplier": {...}|None, "lines": [...]}}."""
        groups = {}
        for r in self.reorder_suggestions(sales_window_days):
            qty = max(0, round(r["suggested_reorder_qty"] or 0))
            if qty <= 0 and (r["current_stock"] or 0) > (r["minimum_stock"] or 0):
                continue
            qty = qty or max(1, int(r["minimum_stock"] or 1))
            sup = self.last_supplier_for(r["id"]) if "id" in r.keys() else None
            key = sup["name"] if sup else "No supplier on record"
            g = groups.setdefault(key, {"supplier": sup, "lines": []})
            g["lines"].append({"medicine_id": r["id"] if "id" in r.keys() else None,
                               "medicine_name": r["medicine_name"], "qty": int(qty),
                               "in_stock": r["current_stock"]})
        return groups

    def purchase_order_text(self, supplier_name, lines):
        s = self.get_settings()
        out = [f"Purchase order from {s['pharmacy_name'] or 'our pharmacy'}",
               f"Date: {datetime.now().strftime('%d %b %Y')}", f"To: {supplier_name}", ""]
        for i, l in enumerate(lines, 1):
            out.append(f"{i}. {l['medicine_name']} — {l['qty']}")
        out += ["", "Please confirm availability, rate and delivery time."]
        if s["drug_license_number"]:
            out.append(f"Drug licence: {s['drug_license_number']}")
        if s["gst_number"]:
            out.append(f"GSTIN: {s['gst_number']}")
        if s["phone"]:
            out.append(f"Phone: {s['phone']}")
        return "\n".join(out)

    # ---------- MRP change ----------
    def last_mrp(self, medicine_id):
        row = self.query_one("SELECT mrp, batch_number, created_at FROM batches WHERE medicine_id = ? AND mrp > 0 "
                             "ORDER BY id DESC LIMIT 1", (medicine_id,))
        return dict(row) if row else None

    # ---------- database health ----------
    def integrity_ok(self):
        """Fast check that the database file isn't damaged (e.g. by a power
        cut mid-write). Returns (ok, detail)."""
        try:
            rows = self.conn.execute("PRAGMA quick_check").fetchall()
        except sqlite3.DatabaseError as exc:
            return False, str(exc)
        detail = "; ".join(r[0] for r in rows[:5])
        return detail == "ok", detail

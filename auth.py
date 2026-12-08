"""
auth.py - Password hashing and login/permission checks.

Uses hashlib PBKDF2 (stdlib only, no extra dependency needed for the
.exe build). Good enough for a single-store offline app; see README
"Security hardening" section for upgrade notes (bcrypt/argon2).
"""
import hashlib
import os
import binascii
import hmac

PBKDF2_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"{binascii.hexlify(salt).decode()}${binascii.hexlify(dk).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, hash_hex = stored_hash.split("$")
        salt = binascii.unhexlify(salt_hex)
        expected = binascii.unhexlify(hash_hex)
    except (ValueError, binascii.Error):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return hmac.compare_digest(dk, expected)


# ---------------- Role permission matrix ----------------
# Central place to define what each role can do. UI code should check
# `can(role, action)` rather than hard-coding role names, so adding a
# new role later means editing only this dict.
PERMISSIONS = {
    "admin": {
        "billing", "inventory", "view_stock", "purchase_entry", "reports_all",
        "reports_daily_sales", "reports_stock", "gst_setup", "user_management",
        "product_management", "backup_restore", "settings", "delete_medicine",
        "delete_invoice", "void_invoice", "edit_stock_manual", "stock_entry",
        "manage_inventory", "recall_batch", "process_return", "supplier_ledger",
        "print_invoice",
    },
    "cashier": {
        "billing", "view_stock", "print_invoice", "reports_daily_sales",
        "process_return", "customer_credit",
    },
    "stock_operator": {
        "stock_entry", "view_stock", "add_medicine", "add_batch",
        "update_expiry", "supplier_ledger", "manage_inventory", "recall_batch",
        "reports_stock", "purchase_entry",
    },
}

# Admin previously lacked "view_stock" -- which silently hid the Inventory
# page from admins and made every stock endpoint of the mobile API return
# 403 for them. Admin is meant to be a superset of the other roles; this
# check keeps it that way if someone adds a permission to another role
# later and forgets admin.
for _role, _actions in PERMISSIONS.items():
    if _role != "admin":
        PERMISSIONS["admin"] |= _actions


def can(role: str, action: str) -> bool:
    return action in PERMISSIONS.get(role, set())


def can_any(role: str, *actions: str) -> bool:
    return any(can(role, a) for a in actions)


class CurrentUser:
    """Simple singleton holding the logged-in user for the session."""
    _user = None

    @classmethod
    def set(cls, user_row):
        cls._user = dict(user_row) if user_row else None

    @classmethod
    def get(cls):
        return cls._user

    @classmethod
    def role(cls):
        return cls._user["role"] if cls._user else None

    @classmethod
    def id(cls):
        return cls._user["id"] if cls._user else None

    @classmethod
    def can(cls, action: str) -> bool:
        return can(cls.role(), action) if cls._user else False

    @classmethod
    def can_any(cls, *actions: str) -> bool:
        return can_any(cls.role(), *actions) if cls._user else False

    @classmethod
    def display_name(cls):
        if not cls._user:
            return ""
        return cls._user.get("full_name") or cls._user.get("username") or ""

    @classmethod
    def logout(cls):
        cls._user = None

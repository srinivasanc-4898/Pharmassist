import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auth import hash_password, verify_password, can, PERMISSIONS


def test_password_hash_roundtrip():
    hashed = hash_password("correct-horse-battery-staple")
    assert verify_password("correct-horse-battery-staple", hashed)


def test_password_hash_rejects_wrong_password():
    hashed = hash_password("correct-horse-battery-staple")
    assert not verify_password("wrong-password", hashed)


def test_password_hash_is_salted_differently_each_time():
    h1 = hash_password("same-password")
    h2 = hash_password("same-password")
    assert h1 != h2  # different salt each call
    assert verify_password("same-password", h1)
    assert verify_password("same-password", h2)


def test_verify_password_handles_malformed_hash_gracefully():
    assert not verify_password("anything", "not-a-real-hash-format")


def test_admin_has_full_permissions():
    for action in ("billing", "stock_entry", "user_management", "process_return", "supplier_ledger"):
        assert can("admin", action)


def test_cashier_cannot_manage_users():
    assert can("cashier", "billing")
    assert not can("cashier", "user_management")
    assert not can("cashier", "delete_medicine")


def test_stock_operator_cannot_bill():
    assert can("stock_operator", "stock_entry")
    assert not can("stock_operator", "billing")


def test_unknown_role_has_no_permissions():
    assert not can("nonexistent_role", "billing")


def test_permission_matrix_has_no_empty_roles():
    for role, actions in PERMISSIONS.items():
        assert len(actions) > 0, f"role {role} has no permissions defined"

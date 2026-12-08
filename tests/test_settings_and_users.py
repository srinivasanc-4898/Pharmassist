from auth import verify_password


def test_default_admin_requires_password_change(db):
    admin = db.query_one("SELECT * FROM users WHERE username = 'admin'")
    assert admin["must_change_password"] == 1


def test_update_settings_only_touches_allowed_columns(db):
    db.update_settings(pharmacy_name="Test Pharmacy", gst_number="33ABCDE1234F1Z5")
    s = db.get_settings()
    assert s["pharmacy_name"] == "Test Pharmacy"
    assert s["gst_number"] == "33ABCDE1234F1Z5"


def test_update_settings_ignores_disallowed_columns(db):
    # 'id' is not in the allowlist -- passing it must not change the row's id
    # or raise, it should just be silently dropped from the update.
    db.update_settings(pharmacy_name="Still Fine", id=999)
    s = db.get_settings()
    assert s["id"] == 1
    assert s["pharmacy_name"] == "Still Fine"


def test_update_settings_with_no_valid_fields_is_a_safe_no_op(db):
    before = dict(db.get_settings())
    db.update_settings(nonexistent_field="x")
    after = dict(db.get_settings())
    assert before == after


def test_create_user_sets_must_change_password_by_default(db):
    user_id = db.create_user("cashier2", "temp123", "cashier", "Test Cashier")
    u = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    assert u["must_change_password"] == 1
    assert verify_password("temp123", u["password_hash"])


def test_create_user_rejects_duplicate_username(db):
    db.create_user("cashier2", "temp123", "cashier")
    try:
        db.create_user("cashier2", "other", "cashier")
        assert False, "expected ValueError for duplicate username"
    except ValueError:
        pass


def test_set_user_active_toggles_correctly(db):
    user_id = db.create_user("cashier3", "temp123", "cashier")
    db.set_user_active(user_id, False)
    assert db.query_one("SELECT active FROM users WHERE id = ?", (user_id,))["active"] == 0
    db.set_user_active(user_id, True)
    assert db.query_one("SELECT active FROM users WHERE id = ?", (user_id,))["active"] == 1


def test_admin_reset_password_forces_change_on_next_login(db):
    user_id = db.create_user("cashier4", "temp123", "cashier")
    db.change_own_password(user_id, "userchosen")  # simulate they already changed it once
    assert db.query_one("SELECT must_change_password FROM users WHERE id = ?", (user_id,))["must_change_password"] == 0

    db.admin_reset_password(user_id, "newtemp456")
    u = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    assert verify_password("newtemp456", u["password_hash"])
    assert u["must_change_password"] == 1


def test_change_own_password_clears_must_change_flag(db):
    user_id = db.create_user("cashier5", "temp123", "cashier")
    db.change_own_password(user_id, "userchosen789")
    u = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    assert verify_password("userchosen789", u["password_hash"])
    assert u["must_change_password"] == 0


def test_list_users_includes_all_active_states(db):
    db.create_user("active_user", "temp123", "cashier")
    inactive_id = db.create_user("inactive_user", "temp123", "cashier")
    db.set_user_active(inactive_id, False)

    users = db.list_users()
    usernames = {u["username"] for u in users}
    assert "active_user" in usernames
    assert "inactive_user" in usernames  # still listed, just inactive

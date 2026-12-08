"""
sample_data.py - Seeds the database with a few medicines, batches, and users
so you can try billing/inventory/reports immediately.

Also seeds a STARTER reference set of common Indian OTC/prescription
medicines with generic<->brand aliases (see COMMON_MEDICINES below), so the
type-ahead search (type "Para" -> see all Paracetamol forms; type "Dolo" ->
find the same stock under its generic entry) has something to demonstrate
with out of the box.

IMPORTANT: COMMON_MEDICINES is a small, illustrative starter list of
well-known OTC brand<->generic pairs -- NOT an exhaustive or verified
pharmacy database. There is no single authoritative public list of Indian
brand-name medicines. India's official NLEM 2022 list (384 generic names)
IS now available in this codebase -- see utils/nlem_2022.py and
db.seed_nlem_medicines() -- but is loaded separately from this demo seed
(via Stock Entry > "Load Government Medicine List" in the app, or by
calling db.seed_nlem_medicines() directly), not bundled in here, so a
quick demo run stays small and readable.
Before relying on this for real billing:
  - Verify every strength/formulation/price against your actual purchase
    invoices -- don't bill from this seed data as-is.
  - For your REAL catalog, the fastest accurate source is your own
    distributor's price list (usually an Excel/Tally export covering
    everything you actually stock) -- wire that into Stock Entry's
    "Bulk Excel Upload" tab (see README Step 5) rather than typing
    thousands of entries by hand.
  - Add more aliases over time via the Stock Entry screen's "Other Names"
    panel whenever a customer asks for a medicine by a brand you haven't
    registered yet -- it takes seconds and improves search permanently.
Run once:
    python sample_data.py
"""
from datetime import date, timedelta

from db import Database
from auth import hash_password

# name, generic_name, hsn, category, gst, min_stock, [ (alias, alias_type), ... ]
COMMON_MEDICINES = [
    ("Paracetamol 500mg Tablet", "Paracetamol", "30049099", "Analgesic", 12, 30,
     [("Dolo 650", "brand"), ("Crocin Advance", "brand"), ("Calpol", "brand"), ("PCM", "generic")]),
    ("Paracetamol 650mg Tablet", "Paracetamol", "30049099", "Analgesic", 12, 30,
     [("Dolo 650", "brand")]),
    ("Paracetamol 250mg Syrup", "Paracetamol", "30049099", "Analgesic", 12, 20,
     [("Crocin Syrup", "brand"), ("Calpol Syrup", "brand")]),
    ("Ibuprofen 400mg Tablet", "Ibuprofen", "30049099", "NSAID", 12, 25,
     [("Brufen", "brand")]),
    ("Ibuprofen + Paracetamol Tablet", "Ibuprofen+Paracetamol", "30049099", "NSAID", 12, 25,
     [("Combiflam", "brand")]),
    ("Amoxicillin 500mg Capsule", "Amoxicillin", "30041000", "Antibiotic", 5, 15,
     [("Novamox", "brand"), ("Mox", "brand")]),
    ("Amoxicillin + Clavulanic Acid 625mg", "Amoxicillin+Clavulanate", "30041000", "Antibiotic", 5, 15,
     [("Augmentin 625", "brand")]),
    ("Azithromycin 500mg Tablet", "Azithromycin", "30041000", "Antibiotic", 5, 15,
     [("Azithral 500", "brand"), ("Azee 500", "brand")]),
    ("Cetirizine 10mg Tablet", "Cetirizine", "30049099", "Antihistamine", 12, 25,
     [("Cetrizine", "alt_spelling"), ("Zyrtec", "brand")]),
    ("Levocetirizine 5mg Tablet", "Levocetirizine", "30049099", "Antihistamine", 12, 20,
     [("Levocet", "brand")]),
    ("Fexofenadine 120mg Tablet", "Fexofenadine", "30049099", "Antihistamine", 12, 15,
     [("Allegra 120", "brand")]),
    ("Pantoprazole 40mg Tablet", "Pantoprazole", "30049099", "Antacid/PPI", 12, 25,
     [("Pantocid", "brand"), ("Pan 40", "brand")]),
    ("Omeprazole 20mg Capsule", "Omeprazole", "30049099", "Antacid/PPI", 12, 20,
     [("Omez", "brand")]),
    ("Domperidone 10mg Tablet", "Domperidone", "30049099", "Antiemetic", 12, 20,
     [("Domstal", "brand")]),
    ("Metformin 500mg Tablet", "Metformin", "30049099", "Antidiabetic", 5, 20,
     [("Glycomet 500", "brand")]),
    ("Amlodipine 5mg Tablet", "Amlodipine", "30049099", "Antihypertensive", 5, 20,
     [("Amlong 5", "brand"), ("Amlopres 5", "brand")]),
    ("Losartan 50mg Tablet", "Losartan", "30049099", "Antihypertensive", 5, 20,
     [("Losar 50", "brand")]),
    ("Atorvastatin 10mg Tablet", "Atorvastatin", "30049099", "Statin", 5, 20,
     [("Atorva 10", "brand"), ("Storvas 10", "brand")]),
    ("Aspirin 75mg Tablet", "Aspirin", "30049099", "Antiplatelet", 5, 20,
     [("Ecosprin 75", "brand")]),
    ("Diclofenac Gel", "Diclofenac", "30049099", "Topical NSAID", 12, 15,
     [("Volini Gel", "brand"), ("Voveran Gel", "brand")]),
    ("ORS Sachet", "Oral Rehydration Salts", "30049099", "Electrolyte", 5, 40,
     [("Electral", "brand")]),
]


def run():
    db = Database()

    # Extra demo users (admin/admin123 already exists from first run)
    for username, password, role, name in [
        ("cashier1", "cashier123", "cashier", "Priya (Cashier)"),
        ("stock1", "stock123", "stock_operator", "Ravi (Stock Operator)"),
    ]:
        db.execute(
            "INSERT OR IGNORE INTO users (username, password_hash, role, full_name) VALUES (?, ?, ?, ?)",
            (username, hash_password(password), role, name),
        )

    db.execute(
        """UPDATE settings SET pharmacy_name=?, gst_number=?, drug_license_number=?,
           owner_name=?, address=?, phone=?, email=? WHERE id = 1""",
        ("Sri Sai Medicals", "33ABCDE1234F1Z5", "TN-DL-2024-00123", "S. Kumar",
         "12 Anna Salai, Chennai, TN 600002", "+91 98765 43210", "srisaimedicals@example.com"),
    )

    today = date.today()

    for name, generic, hsn, category, gst, min_stock, aliases in COMMON_MEDICINES:
        mid = db.execute(
            """INSERT INTO medicines (medicine_name, generic_name, hsn_code, category,
                                       gst_rate, minimum_stock, schedule_type)
               VALUES (?, ?, ?, ?, ?, ?, 'OTC')""",
            (name, generic, hsn, category, gst, min_stock),
        )
        for alias, alias_type in aliases:
            db.add_medicine_alias(mid, alias, alias_type)
        # give every seeded medicine one starter batch so search/billing has stock to show
        batch_id = db.execute(
            """INSERT INTO batches (medicine_id, batch_number, expiry_date, purchase_price,
                                     selling_price, mrp, quantity, manufacturer, supplier)
               VALUES (?, ?, ?, ?, ?, ?, 0, 'Generic Pharma Ltd', 'Chennai Distributors')""",
            (mid, f"BATCH-{mid:04d}", (today + timedelta(days=400)).strftime("%Y-%m-%d"),
             5.0, 8.0, 10.0),
        )
        db.adjust_batch_stock(batch_id, 50, "PURCHASE")

    # A couple of medicines from the earlier example, with a low-stock and an expiring batch
    # so Dashboard / Reorder Suggestions / Inventory alerts have something to show.
    medicines = [
        ("Crocin Advance (legacy demo entry)", "Paracetamol", "30049099", "Analgesic", 12, 20),
    ]
    med_ids = {}
    for name, generic, hsn, cat, gst, min_stock in medicines:
        mid = db.execute(
            """INSERT INTO medicines (medicine_name, generic_name, hsn_code, category,
                                       gst_rate, minimum_stock, schedule_type)
               VALUES (?, ?, ?, ?, ?, ?, 'OTC')""",
            (name, generic, hsn, cat, gst, min_stock),
        )
        med_ids[name] = mid

    batches = [
        ("Crocin Advance (legacy demo entry)", "CRN-B201", today + timedelta(days=300), 18.0, 25.0, 28.0, 12),
        ("Crocin Advance (legacy demo entry)", "CRN-B202", today + timedelta(days=25), 18.0, 25.0, 28.0, 10),
    ]
    for name, batch_no, expiry, pp, sp, mrp, qty in batches:
        batch_id = db.execute(
            """INSERT INTO batches (medicine_id, batch_number, expiry_date, purchase_price,
                                     selling_price, mrp, quantity, manufacturer, supplier)
               VALUES (?, ?, ?, ?, ?, ?, 0, 'Generic Pharma Ltd', 'Chennai Distributors')""",
            (med_ids[name], batch_no, expiry.strftime("%Y-%m-%d"), pp, sp, mrp),
        )
        db.adjust_batch_stock(batch_id, qty, "PURCHASE")

    # Sample suppliers + ledger transactions
    supplier_id_1 = db.get_or_create_supplier("Chennai Distributors", "33XYZAB1111C1Z1", "+91 90000 11111")
    supplier_id_2 = db.get_or_create_supplier("Tamilnadu Pharma Agencies", "33XYZAB2222D1Z2", "+91 90000 22222")
    db.execute(
        "INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by) "
        "VALUES (?, 'PURCHASE', 18500, 'Opening stock purchase', NULL)", (supplier_id_1,),
    )
    db.execute(
        "INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by) "
        "VALUES (?, 'PAYMENT', 10000, 'Partial payment via NEFT', NULL)", (supplier_id_1,),
    )
    db.execute(
        "INSERT INTO supplier_transactions (supplier_id, transaction_type, amount, notes, created_by) "
        "VALUES (?, 'PURCHASE', 7200, 'Monthly restock', NULL)", (supplier_id_2,),
    )

    print(f"Sample data seeded: {len(COMMON_MEDICINES) + 1} medicines with aliases, 2 suppliers.")
    print("Login as admin/admin123, cashier1/cashier123, or stock1/stock123.")
    print("Try typing 'Para', 'Dolo', or 'Crocin' in Billing/Stock Entry search to see alias matching.")


if __name__ == "__main__":
    run()

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

# Isolate test DB and deterministic credentials BEFORE importing app
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["MAISON_DB_PATH"] = os.path.join(_TMP_DIR.name, "test_maison.db")
os.environ["MAISON_ENV"] = "development"
os.environ["MAISON_SECRET_KEY"] = "test-secret-key-for-unit-tests-123456"
os.environ["MAISON_ADMIN_USER"] = "admin"
os.environ["MAISON_ADMIN_PASSWORD"] = "AdminPass123!"
os.environ["MAISON_KITCHEN_USER"] = "kitchen"
os.environ["MAISON_KITCHEN_PASSWORD"] = "KitchenPass123!"
os.environ["MAISON_OPEN_TIME"] = "08:00"
os.environ["MAISON_CLOSE_TIME"] = "22:30"
os.environ["MAISON_RESERVATION_DURATION_MIN"] = "90"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402
from config import CONFIG  # noqa: E402
from database import backup_db, get_connection, init_db  # noqa: E402


class MaisonBistroV31Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        _TMP_DIR.cleanup()

    def _login(self, username: str, password: str) -> TestClient:
        c = TestClient(app)
        res = c.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(res.status_code, 200, res.text)
        return c

    def _qr_session(self, table_slug: str = "table-14"):
        res = self.client.get(f"/api/qr-info/{table_slug}")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def _future_date(self, days_ahead: int = 5) -> str:
        return (datetime.now(CONFIG.tz).date() + timedelta(days=days_ahead)).isoformat()

    # ---------------------------------------------------------
    # ORIGINAL 8 CORE TESTS (PRESERVED & UPDATED FOR v3.1.0)
    # ---------------------------------------------------------
    def test_01_health_and_config_ssr(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["version"], "3.1.0")
        self.assertEqual(r.json()["database"], "connected")

        cfg = self.client.get("/api/config").json()
        self.assertEqual(cfg["open_time"], "08:00")
        self.assertEqual(cfg["close_time"], "22:30")
        self.assertFalse(cfg["online_payment_configured"])

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertNotIn("Loading verified address", home.text)
        self.assertNotIn("Loading phone", home.text)
        self.assertIn("Menu Browse Mode", home.text)
        self.assertIn("Content-Security-Policy", home.headers)

    def test_02_auth_guards_and_rbac(self):
        self.assertEqual(self.client.get("/api/admin/summary").status_code, 401)
        self.assertEqual(self.client.get("/api/kitchen/orders").status_code, 401)
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 302)
        self.assertEqual(self.client.get("/kitchen", follow_redirects=False).status_code, 302)

        kitchen = self._login("kitchen", "KitchenPass123!")
        self.assertEqual(kitchen.get("/api/kitchen/orders").status_code, 200)
        self.assertEqual(kitchen.get("/api/admin/summary").status_code, 403)
        kitchen.close()

    def test_03_menu_cart_and_order_lifecycle(self):
        menu = self.client.get("/api/menu").json()
        self.assertGreaterEqual(len(menu["categories"]), 4)
        first_item = menu["categories"][0]["items"][0]

        qr = self._qr_session("table-1")
        headers = {"X-Table-Sig": qr["sig"]}

        add = self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": qr["session_id"], "menu_item_id": first_item["id"], "quantity": 2},
        )
        self.assertEqual(add.status_code, 200, add.text)
        cart = add.json()
        self.assertEqual(cart["item_count"], 2)
        self.assertEqual(cart["table_label"], "Table 1")

        order_res = self.client.post(
            "/api/orders",
            headers=headers,
            json={
                "session_id": qr["session_id"],
                "table_number": qr["table_label"],
                "tip_percent": 10,
                "idempotency_key": "core-order-lifecycle-1",
            },
        )
        self.assertEqual(order_res.status_code, 200, order_res.text)
        order = order_res.json()["order"]
        self.assertEqual(order["payment_status"], "PAY_AT_TABLE")
        self.assertEqual(order["status"], "CONFIRMED")
        self.assertEqual(order_res.json()["cart"]["item_count"], 0)

    def test_04_checkout_idempotency_retries(self):
        menu = self.client.get("/api/menu").json()
        item_id = menu["categories"][0]["items"][0]["id"]
        qr = self._qr_session("table-4")
        headers = {"X-Table-Sig": qr["sig"]}

        self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": qr["session_id"], "menu_item_id": item_id, "quantity": 1},
        )
        payload = {
            "session_id": qr["session_id"],
            "table_number": qr["table_label"],
            "tip_percent": 5,
            "idempotency_key": "retry-key-unique-42",
        }
        r1 = self.client.post("/api/orders", headers=headers, json=payload)
        r2 = self.client.post("/api/orders", headers=headers, json=payload)
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r1.json()["order"]["order_number"], r2.json()["order"]["order_number"])
        self.assertEqual(r1.json()["order"]["id"], r2.json()["order"]["id"])

    def test_05_reservation_create_and_authorized_cancel(self):
        d = self._future_date(6)
        r = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Aarav Mehta",
                "guest_phone": "+91 98765 11111",
                "party_size": 2,
                "reservation_date": d,
                "reservation_time": "19:00",
                "seating_preference": "Oak Dining Room",
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        res_data = r.json()["reservation"]
        self.assertIsNotNone(res_data["table_id"])
        code = res_data["confirmation_code"]

        # Unauthenticated cancel without phone -> 403
        unauth = self.client.patch(f"/api/reservations/{code}/cancel")
        self.assertEqual(unauth.status_code, 403)

        # Wrong phone -> 403
        wrong = self.client.patch(f"/api/reservations/{code}/cancel", json={"guest_phone": "+91 99999 00000"})
        self.assertEqual(wrong.status_code, 403)

        # Matching phone (different formatting) -> 200
        ok = self.client.patch(f"/api/reservations/{code}/cancel", json={"guest_phone": "919876511111"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["status"], "CANCELLED")

    def test_06_kitchen_websocket_sync_and_origin_check(self):
        # Unauthenticated WS rejected
        with self.assertRaises(Exception):
            with self.client.websocket_connect("/ws/kitchen"):
                pass

        # Authenticated WS connects, responds to ping, rejects bad origin
        kitchen = self._login("kitchen", "KitchenPass123!")
        with self.assertRaises(Exception):
            with kitchen.websocket_connect("/ws/kitchen", headers={"Origin": "https://evil.example.com"}):
                pass

        with kitchen.websocket_connect("/ws/kitchen") as ws:
            ws.send_text("ping")
            msg = ws.receive_json()
            self.assertEqual(msg["type"], "pong")
        kitchen.close()

    def test_07_admin_summary_and_csv_export(self):
        admin = self._login("admin", "AdminPass123!")
        summary = admin.get("/api/admin/summary")
        self.assertEqual(summary.status_code, 200)
        body = summary.json()
        self.assertIn("collected_revenue", body)
        self.assertIn("unpaid_order_value", body)
        self.assertIn("total_reservations", body)

        csv_res = admin.get("/api/admin/export/orders.csv")
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn("Order Number,Table,Subtotal,Tax,Tip,Total", csv_res.text)
        admin.close()

    def test_08_unavailable_item_blocked_in_cart_and_checkout(self):
        admin = self._login("admin", "AdminPass123!")
        qr = self._qr_session("table-7")
        headers = {"X-Table-Sig": qr["sig"]}

        # Add item 1 while available
        add = self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": qr["session_id"], "menu_item_id": 1, "quantity": 1},
        )
        self.assertEqual(add.status_code, 200)

        # Mark item 1 unavailable AFTER it was added to cart
        toggle = admin.patch("/api/admin/menu/1/availability", json={"is_available": False})
        self.assertEqual(toggle.status_code, 200)

        # Adding unavailable item -> 409
        add_blocked = self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": qr["session_id"], "menu_item_id": 1, "quantity": 1},
        )
        self.assertEqual(add_blocked.status_code, 409)

        # Checkout with unavailable item in cart MUST return 409 (never silently drop!)
        checkout = self.client.post(
            "/api/orders",
            headers=headers,
            json={
                "session_id": qr["session_id"],
                "table_number": qr["table_label"],
                "tip_percent": 0,
                "idempotency_key": "unavail-checkout-key",
            },
        )
        self.assertEqual(checkout.status_code, 409)

        # Restore item 1 availability
        admin.patch("/api/admin/menu/1/availability", json={"is_available": True})
        self.client.delete(f"/api/cart?session_id={qr['session_id']}", headers=headers)
        admin.close()

    # ---------------------------------------------------------
    # TASK 10 REGRESSION TESTS (ALL REQUIRED SCENARIOS)
    # ---------------------------------------------------------
    def test_09_oversized_reservation_rejected_never_null_table(self):
        d = self._future_date(7)
        # Largest seeded table is capacity 8; party_size 12 must be rejected with 409
        r = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Large Party",
                "guest_phone": "+91 98111 22222",
                "party_size": 12,
                "reservation_date": d,
                "reservation_time": "19:30",
                "seating_preference": "Oak Dining Room",
            },
        )
        self.assertEqual(r.status_code, 409)
        conn = get_connection()
        null_confirmed = conn.execute(
            "SELECT COUNT(*) FROM reservations WHERE status = 'CONFIRMED' AND table_id IS NULL"
        ).fetchone()[0]
        conn.close()
        self.assertEqual(null_confirmed, 0)

    def test_10_overlapping_intervals_and_seating_preference_enforced(self):
        d = self._future_date(8)
        # Sunset Terrace has 1 table (table-7, capacity 4). Book 19:00 (90-min duration -> 19:00..20:30).
        r1 = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Terrace Guest One",
                "guest_phone": "+91 98222 11111",
                "party_size": 2,
                "reservation_date": d,
                "reservation_time": "19:00",
                "seating_preference": "Sunset Terrace",
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)

        # Overlapping booking at 19:45 in Sunset Terrace -> MUST be rejected (409), not silently moved to Oak Dining Room
        r2 = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Terrace Guest Two",
                "guest_phone": "+91 98222 22222",
                "party_size": 2,
                "reservation_date": d,
                "reservation_time": "19:45",
                "seating_preference": "Sunset Terrace",
            },
        )
        self.assertEqual(r2.status_code, 409)

        # Non-overlapping booking at 20:30 in Sunset Terrace -> succeeds
        r3 = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Terrace Guest Three",
                "guest_phone": "+91 98222 33333",
                "party_size": 2,
                "reservation_date": d,
                "reservation_time": "20:30",
                "seating_preference": "Sunset Terrace",
            },
        )
        self.assertEqual(r3.status_code, 200, r3.text)

    def test_11_earlier_same_day_reservation_rejected(self):
        now = datetime.now(CONFIG.tz)
        today = now.date().isoformat()
        # Choose a time guaranteed to be earlier than now (if after 08:01), else test outside opening hours
        if now.hour > 8 or (now.hour == 8 and now.minute >= 5):
            earlier = (now - timedelta(minutes=5)).strftime("%H:%M")
            if earlier < CONFIG.open_time:
                earlier = CONFIG.open_time
            r = self.client.post(
                "/api/reservations",
                json={
                    "guest_name": "Too Late Guest",
                    "guest_phone": "+91 98333 11111",
                    "party_size": 2,
                    "reservation_date": today,
                    "reservation_time": earlier,
                    "seating_preference": "Oak Dining Room",
                },
            )
            self.assertEqual(r.status_code, 422)
        else:
            # Before opening hours, verify yesterday is rejected
            yesterday = (now.date() - timedelta(days=1)).isoformat()
            r = self.client.post(
                "/api/reservations",
                json={
                    "guest_name": "Past Day Guest",
                    "guest_phone": "+91 98333 11111",
                    "party_size": 2,
                    "reservation_date": yesterday,
                    "reservation_time": "19:00",
                    "seating_preference": "Oak Dining Room",
                },
            )
            self.assertEqual(r.status_code, 422)

    def test_12_duplicate_booking_normalized_phone_formats(self):
        d = self._future_date(9)
        r1 = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Priya Sharma",
                "guest_phone": "+91 98444-55555",
                "party_size": 2,
                "reservation_date": d,
                "reservation_time": "18:00",
                "seating_preference": "Oak Dining Room",
            },
        )
        self.assertEqual(r1.status_code, 200)

        # Equivalent phone without spaces/dashes/plus -> 409 duplicate
        r2 = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Priya Sharma",
                "guest_phone": "919844455555",
                "party_size": 2,
                "reservation_date": d,
                "reservation_time": "18:00",
                "seating_preference": "Oak Dining Room",
            },
        )
        self.assertEqual(r2.status_code, 409)

    def test_13_invalid_tables_and_dining_session_isolation(self):
        # Nonexistent table rejected
        self.assertEqual(self.client.get("/api/qr-info/table-999").status_code, 404)

        # Get active session for table-14, add item to cart
        s1 = self._qr_session("table-14")
        h1 = {"X-Table-Sig": s1["sig"]}
        self.assertEqual(
            self.client.post(
                "/api/cart",
                headers=h1,
                json={"session_id": s1["session_id"], "menu_item_id": 2, "quantity": 1},
            ).status_code,
            200,
        )

        # Staff rotates table-14 to a new dining session
        admin = self._login("admin", "AdminPass123!")
        rot = admin.post("/api/staff/tables/table-14/session")
        self.assertEqual(rot.status_code, 201)
        s2 = rot.json()
        self.assertNotEqual(s1["session_id"], s2["session_id"])

        # New session has isolated empty cart
        c2 = self.client.get(f"/api/cart?session_id={s2['session_id']}", headers={"X-Table-Sig": s2["sig"]})
        self.assertEqual(c2.status_code, 200)
        self.assertEqual(c2.json()["item_count"], 0)

        # Previous closed session is rejected (403)
        old_cart = self.client.get(f"/api/cart?session_id={s1['session_id']}", headers=h1)
        self.assertEqual(old_cart.status_code, 410)
        admin.close()

    def test_14_mismatched_order_table_reference_rejected(self):
        s = self._qr_session("table-20")
        headers = {"X-Table-Sig": s["sig"]}
        self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": s["session_id"], "menu_item_id": 2, "quantity": 1},
        )
        # Attempt to spoof table_number as "Table 1" while using Table 20's session -> 400
        bad = self.client.post(
            "/api/orders",
            headers=headers,
            json={
                "session_id": s["session_id"],
                "table_number": "Table 1",
                "tip_percent": 0,
                "idempotency_key": "mismatch-table-test",
            },
        )
        self.assertEqual(bad.status_code, 400)
        self.client.delete(f"/api/cart?session_id={s['session_id']}", headers=headers)

    def test_15_persisted_receipt_and_unpaid_vs_paid_revenue(self):
        admin = self._login("admin", "AdminPass123!")
        before = admin.get("/api/admin/summary").json()

        s = self._qr_session("table-20")
        headers = {"X-Table-Sig": s["sig"]}
        self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": s["session_id"], "menu_item_id": 3, "quantity": 2},
        )
        ord_res = self.client.post(
            "/api/orders",
            headers=headers,
            json={
                "session_id": s["session_id"],
                "table_number": s["table_label"],
                "tip_percent": 0,
                "idempotency_key": "receipt-and-revenue-test",
            },
        )
        self.assertEqual(ord_res.status_code, 200)
        order = ord_res.json()["order"]
        order_num = order["order_number"]

        # Add a DIFFERENT item to cart to prove receipt reads persisted order, not current cart
        self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": s["session_id"], "menu_item_id": 4, "quantity": 1},
        )
        rec = self.client.get(
            f"/api/orders/{order_num}?session_id={s['session_id']}",
            headers=headers,
        )
        self.assertEqual(rec.status_code, 200)
        receipt = rec.json()["receipt"]
        self.assertEqual(receipt["order_number"], order_num)
        self.assertEqual(len(receipt["items"]), 1)
        self.assertEqual(receipt["items"][0]["menu_item_id"], 3)
        self.assertEqual(receipt["payment_status"], "PAY_AT_TABLE")

        # Unpaid order MUST NOT increase collected_revenue; it increases unpaid_order_value
        mid = admin.get("/api/admin/summary").json()
        self.assertAlmostEqual(mid["collected_revenue"], before["collected_revenue"], places=2)
        self.assertGreater(mid["unpaid_order_value"], before["unpaid_order_value"])

        # Staff settles pay-at-table payment -> PAID
        pay = admin.patch(f"/api/orders/{order_num}/payment", json={"payment_status": "PAID"})
        self.assertEqual(pay.status_code, 200)
        self.assertEqual(pay.json()["order"]["payment_status"], "PAID")

        after = admin.get("/api/admin/summary").json()
        self.assertAlmostEqual(
            after["collected_revenue"],
            round(before["collected_revenue"] + order["total"], 2),
            places=2,
        )
        self.client.delete(f"/api/cart?session_id={s['session_id']}", headers=headers)
        admin.close()

    def test_16_invalid_order_status_transitions_rejected(self):
        admin = self._login("admin", "AdminPass123!")
        s = self._qr_session("table-1")
        headers = {"X-Table-Sig": s["sig"]}
        self.client.post(
            "/api/cart",
            headers=headers,
            json={"session_id": s["session_id"], "menu_item_id": 2, "quantity": 1},
        )
        order_num = self.client.post(
            "/api/orders",
            headers=headers,
            json={
                "session_id": s["session_id"],
                "table_number": s["table_label"],
                "tip_percent": 0,
                "idempotency_key": "state-machine-test",
            },
        ).json()["order"]["order_number"]

        # CONFIRMED -> COMPLETED directly is invalid (409)
        bad_jump = admin.patch(f"/api/orders/{order_num}/status", json={"status": "COMPLETED"})
        self.assertEqual(bad_jump.status_code, 409)

        # Valid sequence: CONFIRMED -> PREPARING -> READY -> COMPLETED
        self.assertEqual(admin.patch(f"/api/orders/{order_num}/status", json={"status": "PREPARING"}).status_code, 200)
        self.assertEqual(admin.patch(f"/api/orders/{order_num}/status", json={"status": "READY"}).status_code, 200)
        self.assertEqual(admin.patch(f"/api/orders/{order_num}/status", json={"status": "COMPLETED"}).status_code, 200)

        # Terminal state COMPLETED -> PREPARING is invalid (409)
        reopen = admin.patch(f"/api/orders/{order_num}/status", json={"status": "PREPARING"})
        self.assertEqual(reopen.status_code, 409)
        admin.close()

    def test_17_admin_date_filtering_menu_edit_and_csv_sanitization(self):
        admin = self._login("admin", "AdminPass123!")
        # Invalid date range -> 400
        self.assertEqual(
            admin.get("/api/admin/summary?date_from=2026-12-20&date_to=2026-12-01").status_code,
            400,
        )
        # Future empty date range -> 0 orders & 0 revenue
        empty = admin.get("/api/admin/summary?date_from=2099-01-01&date_to=2099-01-02").json()
        self.assertEqual(empty["total_orders"], 0)
        self.assertEqual(empty["collected_revenue"], 0.0)
        self.assertEqual(empty["top_dishes"], [])

        # Authorized menu item editing
        edit = admin.patch("/api/admin/menu/2", json={"price": 450.0, "allergens": "Gluten, Dairy"})
        self.assertEqual(edit.status_code, 200)
        self.assertEqual(edit.json()["item"]["price_minor"], 45000)

        # CSV formula injection neutralization
        from security import sanitize_csv_cell
        self.assertEqual(sanitize_csv_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(sanitize_csv_cell("+1+1"), "'+1+1")
        admin.close()

    def test_18_session_revocation_and_disabled_staff_rejected(self):
        kitchen = self._login("kitchen", "KitchenPass123!")
        from security import SESSION_COOKIE_NAME
        cookie_val = kitchen.cookies.get(SESSION_COOKIE_NAME)
        self.assertTrue(cookie_val)
        self.assertEqual(kitchen.get("/api/kitchen/orders").status_code, 200)

        # Logout revokes jti in DB
        self.assertEqual(kitchen.post("/api/auth/logout").status_code, 200)

        # Replaying old cookie after logout MUST be rejected (401)
        replay = TestClient(app)
        replay.cookies.set(SESSION_COOKIE_NAME, cookie_val)
        self.assertEqual(replay.get("/api/kitchen/orders").status_code, 401)
        replay.close()
        kitchen.close()

    def test_19_legacy_database_migration_preserves_existing_records(self):
        legacy_path = os.path.join(_TMP_DIR.name, "legacy_v2.db")
        conn = sqlite3.connect(legacy_path)
        conn.executescript(
            """
            CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, subtitle TEXT NOT NULL, description TEXT NOT NULL, theme_class TEXT NOT NULL, accent_color TEXT DEFAULT '#d68248', sort_order INTEGER NOT NULL);
            CREATE TABLE menu_items (id INTEGER PRIMARY KEY AUTOINCREMENT, category_id INTEGER NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, price REAL NOT NULL, rating REAL DEFAULT 4.8, prep_time TEXT DEFAULT '15 min', dietary_tag TEXT DEFAULT '', model_type TEXT NOT NULL, image_url TEXT DEFAULT '', accent_hex TEXT DEFAULT '#d68248', is_featured INTEGER DEFAULT 0, is_available INTEGER DEFAULT 1);
            CREATE TABLE cart_items (id INTEGER PRIMARY KEY, session_id TEXT, menu_item_id INTEGER, quantity INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE orders (id INTEGER PRIMARY KEY, order_number TEXT UNIQUE, session_id TEXT, table_number TEXT, subtotal REAL, tax REAL, tip_amount REAL, total REAL, status TEXT, payment_status TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE order_items (id INTEGER PRIMARY KEY, order_id INTEGER, menu_item_id INTEGER, item_name TEXT, unit_price REAL, quantity INTEGER, line_total REAL);
            CREATE TABLE reservations (id INTEGER PRIMARY KEY, guest_name TEXT, guest_phone TEXT, party_size INTEGER, reservation_date TEXT, reservation_time TEXT, seating_preference TEXT, special_requests TEXT, status TEXT, confirmation_code TEXT UNIQUE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            INSERT INTO orders (order_number, session_id, table_number, subtotal, tax, tip_amount, total, status, payment_status)
              VALUES ('MB-LEGACY01', 'table-14', 'Table 14', 500.0, 25.0, 0.0, 525.0, 'COMPLETED', 'PAID');
            INSERT INTO reservations (guest_name, guest_phone, party_size, reservation_date, reservation_time, seating_preference, special_requests, status, confirmation_code)
              VALUES ('Legacy Guest', '+91 98000 12345', 2, '2026-12-30', '19:00', 'Oak Dining Room', '', 'CONFIRMED', 'RES-LEG001');
            """
        )
        conn.commit()
        conn.close()

        # Run v3.1.0 init_db() against the legacy DB
        import database
        orig_path = database.DB_PATH
        database.DB_PATH = Path(legacy_path)
        try:
            init_db()
            c2 = sqlite3.connect(legacy_path)
            c2.row_factory = sqlite3.Row
            ord_row = c2.execute("SELECT * FROM orders WHERE order_number = 'MB-LEGACY01'").fetchone()
            res_row = c2.execute("SELECT * FROM reservations WHERE confirmation_code = 'RES-LEG001'").fetchone()
            self.assertIsNotNone(ord_row)
            self.assertEqual(ord_row["total_minor"], 52500)
            self.assertIsNotNone(res_row)
            self.assertEqual(res_row["guest_phone_normalized"], "9800012345")
            c2.close()
        finally:
            database.DB_PATH = orig_path

    def test_20_persistence_backup_and_production_secret_guard(self):
        # Verify backup_db creates a readable SQLite copy with persisted records
        backup_path = os.path.join(_TMP_DIR.name, "backup_maison.db")
        backup_db(backup_path)
        self.assertTrue(os.path.exists(backup_path))
        bconn = sqlite3.connect(backup_path)
        cnt = bconn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        bconn.close()
        self.assertGreaterEqual(cnt, 1)

        # Verify production startup fails fast if MAISON_SECRET_KEY is missing
        env = os.environ.copy()
        env["MAISON_ENV"] = "production"
        env.pop("MAISON_SECRET_KEY", None)
        proc = subprocess.run(
            [sys.executable, "-c", "import security"],
            cwd=str(Path(__file__).resolve().parent.parent),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("MAISON_SECRET_KEY", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)

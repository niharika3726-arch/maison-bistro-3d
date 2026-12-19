"""Automated end-to-end API, security, billing, and WebSocket tests for Maison Bistro v3.0.0."""

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

# Set deterministic test environment BEFORE importing app/database/config
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["MAISON_DB_PATH"] = str(Path(_TMP_DIR.name) / "test_maison.db")
os.environ["MAISON_SECRET_KEY"] = "test-secret-key-maison-bistro-3"
os.environ["MAISON_ADMIN_USERNAME"] = "admin"
os.environ["MAISON_ADMIN_PASSWORD"] = "AdminPass!123"
os.environ["MAISON_KITCHEN_USERNAME"] = "kitchen"
os.environ["MAISON_KITCHEN_PASSWORD"] = "KitchenPass!123"
os.environ["MAISON_WHATSAPP_NUMBER"] = "919876543210"
os.environ["MAISON_ENV"] = "test"

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

import app as maison_app  # noqa: E402
import database  # noqa: E402


class MaisonBistroTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.DB_PATH = Path(os.environ["MAISON_DB_PATH"])
        cls.client_ctx = TestClient(maison_app.app)
        cls.client = cls.client_ctx.__enter__()
        cls.sig_14 = cls.client.get("/api/qr-info/table-14").json()["sig"]

    @classmethod
    def tearDownClass(cls):
        cls.client_ctx.__exit__(None, None, None)
        _TMP_DIR.cleanup()

    def _headers(self, sig=None):
        return {"X-Table-Sig": sig or self.sig_14}

    def test_01_public_pages_and_security_headers(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Maison Bistro", r.text)
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        self.assertNotIn("Michelin Recommended", r.text)

        self.assertEqual(self.client.get("/robots.txt").status_code, 200)
        self.assertEqual(self.client.get("/sitemap.xml").status_code, 200)

        h = self.client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.json()["status"], "ok")

    def test_02_config_and_menu(self):
        cfg = self.client.get("/api/config").json()
        self.assertEqual(cfg["currency_code"], "INR")
        self.assertEqual(cfg["currency_symbol"], "₹")
        self.assertTrue(cfg["whatsapp_configured"])
        self.assertEqual(cfg["payment_mode"], "pay_at_table")

        menu = self.client.get("/api/menu").json()
        self.assertEqual(len(menu["categories"]), 4)
        total_items = sum(len(c["items"]) for c in menu["categories"])
        self.assertEqual(total_items, 24)
        first = menu["categories"][0]["items"][0]
        self.assertIn("is_veg", first)
        self.assertIn("allergens", first)
        self.assertIn("price_minor", first)

    def test_03_protected_routes_redirect_or_401(self):
        self.assertEqual(self.client.get("/kitchen", follow_redirects=False).status_code, 302)
        self.assertEqual(self.client.get("/admin", follow_redirects=False).status_code, 302)
        self.assertEqual(self.client.get("/api/kitchen/orders").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/summary").status_code, 401)

    def test_04_qr_signature_enforcement(self):
        self.assertEqual(self.client.get("/api/cart?session_id=table-14").status_code, 403)
        self.assertEqual(
            self.client.get("/api/cart?session_id=table-14", headers={"X-Table-Sig": "bad-sig"}).status_code,
            403,
        )
        ok = self.client.get("/api/cart?session_id=table-14", headers=self._headers())
        self.assertEqual(ok.status_code, 200)

    def test_05_cart_minor_unit_billing_and_idempotent_order(self):
        menu = self.client.get("/api/menu").json()
        dish_id = menu["categories"][0]["items"][0]["id"]
        price_minor = menu["categories"][0]["items"][0]["price_minor"]

        add = self.client.post(
            "/api/cart",
            headers=self._headers(),
            json={"session_id": "table-14", "menu_item_id": dish_id, "quantity": 2},
        )
        self.assertEqual(add.status_code, 200)
        cart = add.json()
        self.assertEqual(cart["subtotal_minor"], price_minor * 2)
        self.assertEqual(cart["item_count"], 2)

        # Invalid negative quantity rejected by Pydantic
        bad_qty = self.client.patch(
            f"/api/cart/{cart['items'][0]['cart_item_id']}",
            headers=self._headers(),
            json={"quantity": -1},
        )
        self.assertEqual(bad_qty.status_code, 422)

        # Place order with idempotency key
        idem = "idem-test-key-0001"
        ord_res = self.client.post(
            "/api/orders",
            headers=self._headers(),
            json={"session_id": "table-14", "table_number": "Table 14", "tip_percent": 10, "idempotency_key": idem},
        )
        self.assertEqual(ord_res.status_code, 200)
        order = ord_res.json()["order"]
        self.assertEqual(order["payment_status"], "PAY_AT_TABLE")
        self.assertEqual(order["status"], "CONFIRMED")

        # Duplicate submit with same idempotency key returns existing order
        dup = self.client.post(
            "/api/orders",
            headers=self._headers(),
            json={"session_id": "table-14", "table_number": "Table 14", "tip_percent": 10, "idempotency_key": idem},
        )
        self.assertEqual(dup.status_code, 200)
        self.assertTrue(dup.json().get("duplicate"))
        self.assertEqual(dup.json()["order"]["order_number"], order["order_number"])

        # Guest-safe order status polling works with table signature
        st = self.client.get(
            f"/api/orders/{order['order_number']}/status?session_id=table-14",
            headers=self._headers(),
        )
        self.assertEqual(st.status_code, 200)
        self.assertEqual(st.json()["status"], "CONFIRMED")

        # Store for kitchen/admin tests
        self.__class__.order_number = order["order_number"]

    def test_06_reservations_validation_overlap_and_cancel(self):
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        yesterday = (date.today() - timedelta(days=1)).isoformat()

        # Past date rejected
        past = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Aarav Test",
                "guest_phone": "+919876543210",
                "party_size": 2,
                "reservation_date": yesterday,
                "reservation_time": "19:30",
            },
        )
        self.assertEqual(past.status_code, 422)

        # Invalid phone rejected
        bad_phone = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Aarav Test",
                "guest_phone": "123",
                "party_size": 2,
                "reservation_date": tomorrow,
                "reservation_time": "19:30",
            },
        )
        self.assertEqual(bad_phone.status_code, 422)

        # Valid reservation succeeds
        ok = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Aarav Test",
                "guest_phone": "+919876543210",
                "party_size": 2,
                "reservation_date": tomorrow,
                "reservation_time": "19:30",
                "seating_preference": "Oak Dining Room",
            },
        )
        self.assertEqual(ok.status_code, 200)
        code = ok.json()["reservation"]["confirmation_code"]
        self.assertTrue(ok.json()["whatsapp_url"].startswith("https://wa.me/"))

        # Duplicate reservation blocked (409)
        dup = self.client.post(
            "/api/reservations",
            json={
                "guest_name": "Aarav Test",
                "guest_phone": "+919876543210",
                "party_size": 2,
                "reservation_date": tomorrow,
                "reservation_time": "19:30",
            },
        )
        self.assertEqual(dup.status_code, 409)

        # Cancel reservation
        canc = self.client.patch(f"/api/reservations/{code}/cancel")
        self.assertEqual(canc.status_code, 200)
        self.assertEqual(canc.json()["status"], "CANCELLED")

    def test_07_unauthenticated_kitchen_ws_rejected(self):
        with self.assertRaises(WebSocketDisconnect) as ctx:
            with self.client.websocket_connect("/ws/kitchen"):
                pass
        self.assertEqual(ctx.exception.code, 4401)

    def test_08_staff_rbac_kitchen_ws_and_admin_controls(self):
        # Kitchen login
        k_login = self.client.post(
            "/api/auth/login",
            json={"username": "kitchen", "password": "KitchenPass!123"},
        )
        self.assertEqual(k_login.status_code, 200)
        # Kitchen user can access /api/kitchen/orders and WS, but NOT /api/admin/summary
        self.assertEqual(self.client.get("/api/kitchen/orders").status_code, 200)
        self.assertEqual(self.client.get("/api/admin/summary").status_code, 403)

        with self.client.websocket_connect("/ws/kitchen") as ws:
            upd = self.client.patch(
                f"/api/orders/{self.order_number}/status",
                json={"status": "PREPARING"},
            )
            self.assertEqual(upd.status_code, 200)
            msg = ws.receive_json()
            self.assertEqual(msg["type"], "status_update")
            self.assertEqual(msg["order"]["status"], "PREPARING")

        # Logout & login as admin
        self.client.post("/api/auth/logout")
        a_login = self.client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "AdminPass!123"},
        )
        self.assertEqual(a_login.status_code, 200)
        summary = self.client.get("/api/admin/summary")
        self.assertEqual(summary.status_code, 200)
        self.assertGreaterEqual(summary.json()["total_orders"], 1)

        csv_res = self.client.get("/api/admin/export/orders.csv")
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn("Order Number", csv_res.text)

        # Toggle menu item unavailable and verify cart blocks it
        item_id = summary.json()["menu_items"][0]["id"]
        t_off = self.client.patch(
            f"/api/admin/menu/{item_id}/availability",
            json={"is_available": False},
        )
        self.assertEqual(t_off.status_code, 200)
        blocked = self.client.post(
            "/api/cart",
            headers=self._headers(),
            json={"session_id": "table-14", "menu_item_id": item_id, "quantity": 1},
        )
        self.assertEqual(blocked.status_code, 409)
        self.client.patch(
            f"/api/admin/menu/{item_id}/availability",
            json={"is_available": True},
        )


if __name__ == "__main__":
    unittest.main()

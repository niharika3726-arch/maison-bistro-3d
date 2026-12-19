import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _make_driver(width: int = 1280, height: int = 800) -> webdriver.Chrome:
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-proxy-server")
    opts.add_argument(f"--window-size={width},{height}")
    for binary in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"):
        if os.path.exists(binary):
            opts.binary_location = binary
            break
    for driver_path in ("/usr/bin/chromedriver", "/usr/lib/chromium/chromedriver", "/usr/lib/chromium-browser/chromedriver"):
        if os.path.exists(driver_path):
            return webdriver.Chrome(service=Service(driver_path), options=opts)
    return webdriver.Chrome(options=opts)


class MaisonBistroBrowserE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

        env = os.environ.copy()
        env["MAISON_DB_PATH"] = os.path.join(cls.tmp_dir.name, "e2e_maison.db")
        env["MAISON_ENV"] = "development"
        env["MAISON_SECRET_KEY"] = "e2e-browser-test-secret-key-987654"
        env["MAISON_ADMIN_USER"] = "admin"
        env["MAISON_ADMIN_PASSWORD"] = "AdminPass123!"
        env["MAISON_KITCHEN_USER"] = "kitchen"
        env["MAISON_KITCHEN_PASSWORD"] = "KitchenPass123!"

        project_dir = str(Path(__file__).resolve().parent.parent)
        cls.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=project_dir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        # Wait for server to be ready
        import urllib.request
        deadline = time.time() + 15
        ready = False
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{cls.base_url}/api/health", timeout=2) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        if not ready:
            cls.server.terminate()
            raise RuntimeError("Uvicorn E2E server did not start in time")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "server") and cls.server:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=5)
            except Exception:
                cls.server.kill()
        cls.tmp_dir.cleanup()

    def test_01_desktop_browse_mode_menu_and_modal_focus(self):
        driver = _make_driver(1280, 800)
        try:
            driver.get(self.base_url)
            wait = WebDriverWait(driver, 10)
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".cat-tab")) >= 4)

            body_text = driver.find_element(By.TAG_NAME, "body").text
            self.assertNotIn("Loading verified address", body_text)
            self.assertNotIn("Loading phone", body_text)
            self.assertEqual(driver.find_element(By.ID, "hero-table-badge").text, "Menu Browse Mode")

            # Open reservation modal, verify focus moved inside, close with Escape
            open_btn = driver.find_element(By.ID, "btn-open-reserve")
            open_btn.click()
            modal = driver.find_element(By.ID, "reserve-modal")
            self.assertNotIn("hidden", modal.get_attribute("class"))
            driver.switch_to.active_element.send_keys(Keys.ESCAPE)
            self.assertIn("hidden", modal.get_attribute("class"))
        finally:
            driver.quit()

    def test_02_qr_session_order_refresh_persisted_receipt_and_dashboards(self):
        import json
        import urllib.request

        with urllib.request.urlopen(f"{self.base_url}/api/qr-info/table-14", timeout=5) as r:
            qr = json.loads(r.read().decode("utf-8"))

        driver = _make_driver(1280, 800)
        try:
            wait = WebDriverWait(driver, 10)
            driver.get(qr["signed_url"])
            wait.until(lambda d: "Table 14 Active" in d.find_element(By.ID, "hero-table-badge").text)
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".add-dish-btn")) >= 1)

            # Add dish to table
            add_btn = driver.find_element(By.CSS_SELECTOR, ".add-dish-btn")
            driver.execute_script("arguments[0].click();", add_btn)
            wait.until(lambda d: d.find_element(By.ID, "nav-cart-count").text == "1")

            # Place order
            place_btn = driver.find_element(By.ID, "btn-place-order")
            driver.execute_script("arguments[0].click();", place_btn)
            wait.until(lambda d: "MB-" in d.find_element(By.ID, "check-status").text)

            # Refresh page -> active order tracking restores automatically
            driver.refresh()
            wait.until(lambda d: "MB-" in d.find_element(By.ID, "check-status").text)

            # Open persisted receipt modal
            receipt_btn = driver.find_element(By.ID, "btn-print-check")
            driver.execute_script("arguments[0].click();", receipt_btn)
            wait.until(lambda d: "PAY_AT_TABLE" in d.find_element(By.ID, "receipt-body").text)

            # Log in to Admin dashboard and settle payment
            driver.get(f"{self.base_url}/login?next=/admin")
            wait.until(EC.presence_of_element_located((By.ID, "username")))
            driver.find_element(By.ID, "username").send_keys("admin")
            driver.find_element(By.ID, "password").send_keys("AdminPass123!")
            driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()

            wait.until(lambda d: "/admin" in d.current_url)
            wait.until(lambda d: "collected revenue (paid)" in d.find_element(By.ID, "kpi-grid").text.lower())
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "[data-mark-paid]")) >= 1)
            mark_paid = driver.find_element(By.CSS_SELECTOR, "[data-mark-paid]")
            driver.execute_script("arguments[0].click();", mark_paid)
            wait.until(lambda d: "1 paid" in d.find_element(By.ID, "kpi-grid").text)

            # Navigate to Kitchen dashboard & verify WebSocket live connection + active ticket
            driver.get(f"{self.base_url}/kitchen")
            wait.until(lambda d: "Connected (Live)" in d.find_element(By.ID, "ws-status").text)
            wait.until(lambda d: d.find_element(By.ID, "active-count").text == "1")
            prep_btn = driver.find_element(By.CSS_SELECTOR, "button[data-status='PREPARING']")
            driver.execute_script("arguments[0].click();", prep_btn)
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "button[data-status='READY']")) >= 1)
        finally:
            driver.quit()

    def test_03_mobile_viewport_layout_and_interaction(self):
        driver = _make_driver(375, 812)
        try:
            wait = WebDriverWait(driver, 10)
            driver.get(self.base_url)
            wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, ".cat-tab")) >= 4)

            # Check no severe horizontal overflow on mobile 375px
            overflow = driver.execute_script(
                "return document.documentElement.scrollWidth - document.documentElement.clientWidth;"
            )
            self.assertLessEqual(overflow, 4, f"Mobile horizontal overflow detected: {overflow}px")

            # Tap QR button on mobile -> modal opens cleanly
            qr_btn = driver.find_element(By.ID, "btn-open-qr")
            driver.execute_script("arguments[0].click();", qr_btn)
            wait.until(lambda d: "hidden" not in d.find_element(By.ID, "qr-modal").get_attribute("class"))
            wait.until(lambda d: "session=" in d.find_element(By.ID, "qr-url-preview").text)
        finally:
            driver.quit()


if __name__ == "__main__":
    unittest.main(verbosity=2)

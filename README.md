# Maison Bistro v3.1.0 — 3D Interactive Dining & Artisan Bakery

Full-stack restaurant platform built with **FastAPI**, **SQLite (WAL mode + integer minor-unit money)**, **Three.js**, **WebSockets**, and **HTML/CSS/JavaScript**, preserving the Sunset Scroll atmosphere, CSS book-flip E-Menu, 3D oak dining table cart, and live Paper Check.

## What's New in v3.1.0
- **Reservation Integrity:** Rejects oversized parties (`409`, never confirms with `table_id = NULL`), checks overlapping duration intervals (`MAISON_RESERVATION_DURATION_MIN`, default `90` min), strictly enforces seating preference, validates timezone-aware same-day past times (`422`), normalizes phone numbers before duplicate checks, and requires phone verification or staff authentication for cancellations.
- **Unique Dining Sessions & Browse Mode:** Ordinary website visitors start in **Menu Browse Mode** (no shared `table-14` session). Dine-in ordering uses database-validated active tables and staff-rotatable unique signed sessions (`dining_sessions` table + `POST /api/staff/tables/{table_slug}/session`).
- **Cart, Idempotency & Persisted Receipts:** Serialized cart updates with error feedback, confirmation on destructive `Clear Table`, `409` rejection of unavailable dishes at checkout (never silently dropped), session-scoped atomic checkout idempotency persisted across retries, active order restoration across page refreshes, and official persisted receipts from `GET /api/orders/{order_number}`.
- **Pay-at-Table Settlement & Revenue Accuracy:** Unpaid `PAY_AT_TABLE` orders are tracked separately under **Unpaid Order Value** and only move to **Collected Revenue (Paid)** after staff mark them `PAID` via `PATCH /api/orders/{order_number}/payment`.
- **Kitchen State Machine & Live WS Sync:** Enforces valid status transitions (`PENDING → CONFIRMED → PREPARING → READY → COMPLETED` or `CANCELLED`), separates Active / Completed / Cancelled tickets, validates WebSocket `Origin` and live session revocation, and replaces local state cleanly on reconnect.
- **Admin Operations:** Timezone-aware date range validation & filtering across revenue, top dishes, orders, reservations, and CSV export (with formula-injection sanitization), server-side search & pagination, authorized menu item editing (`PATCH /api/admin/menu/{item_id}`), and table QR session rotation.
- **Security & Safe Migrations:** Revocable `jti` staff sessions, live DB `is_active`/`role` checks, CSP header, `MAISON_TRUST_PROXY` client IP handling, SQLite-safe idempotent migrations preserving legacy records, `backup_db()` helper, and fail-fast startup if `MAISON_ENV=production` lacks `MAISON_SECRET_KEY`.

## Local Setup
```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
uvicorn app:app --reload
```
Open `http://127.0.0.1:8000` (storefront), `/login` (staff login), `/kitchen` (live KDS), and `/admin` (operations dashboard).

## Running Automated & Browser Tests
```bash
pip install -r requirements-dev.txt
# 20 backend, security, WebSocket & legacy DB migration tests:
python -m unittest tests.test_maison_bistro -v
# Real headless Chromium desktop + mobile (375x812) E2E browser tests:
python -m unittest tests.test_browser_e2e -v
```

## Safe Render Deployment
1. Set `MAISON_ENV=production`, `MAISON_TRUST_PROXY=true`, and a strong 32+ char `MAISON_SECRET_KEY` (auto-generated via `render.yaml`).
2. Set `MAISON_ADMIN_PASSWORD`, `MAISON_KITCHEN_PASSWORD`, `MAISON_ADDRESS`, and `MAISON_PHONE_DISPLAY` in Render Environment Variables.
3. **Database Durability:** Render Free tier uses an ephemeral disk that resets on redeploy/sleep. For durable production storage, attach a Render Persistent Disk mounted at `/var/data` and set `MAISON_DB_PATH=/var/data/maison_bistro.db` (or migrate to managed PostgreSQL).

# Maison Bistro — 3D Interactive Dining & Artisan Bakery (v3.0.0)

Full-stack restaurant application built with **FastAPI**, **SQLite (WAL mode)**, **Three.js**, **CSS 3D Book-Flip E-Menu**, **HMAC-signed QR Table Ordering**, **WebSocket Kitchen Display**, and **Role-Based Admin Dashboard**.

## Quick Start (Local Development)

1. Install dependencies:
   ```bash
   python -m pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` (or export environment variables):
   ```bash
   MAISON_SECRET_KEY=replace-with-random-secret
   MAISON_ADMIN_PASSWORD=your-strong-admin-password
   MAISON_KITCHEN_PASSWORD=your-strong-kitchen-password
   ```
3. Run the server:
   ```bash
   python -m uvicorn app:app --reload --port 8000
   ```
4. Open:
   - Customer Site: `http://localhost:8000/`
   - Staff Login: `http://localhost:8000/login`
   - Kitchen Display (staff login required): `http://localhost:8000/kitchen`
   - Admin Dashboard (admin login required): `http://localhost:8000/admin`
   - Health Check: `http://localhost:8000/api/health`

## Running Automated Tests

```bash
python -m unittest tests/test_maison_bistro.py -v
```

## Environment Configuration (Required Before Live Launch)

| Variable | Description | Default |
|---|---|---|
| `MAISON_BRAND_NAME` | Restaurant name | `Maison Bistro` |
| `MAISON_ADDRESS` | Verified street address | Placeholder until set |
| `MAISON_COUNTRY` | ISO country code | `IN` |
| `MAISON_TIMEZONE` | IANA timezone | `Asia/Kolkata` |
| `MAISON_CURRENCY` / `MAISON_CURRENCY_SYMBOL` | Currency code & symbol | `INR` / `₹` |
| `MAISON_TAX_RATE` / `MAISON_TAX_LABEL` | Tax rate & label | `0.05` / `Tax (GST 5%)` |
| `MAISON_HOURS` | Opening hours display | `08:00 – 22:30 Daily` |
| `MAISON_PHONE_DISPLAY` | Verified phone number | Placeholder until set |
| `MAISON_WHATSAPP_NUMBER` | Digits-only WhatsApp number (e.g. `919876543210`) | Disabled if empty |
| `MAISON_SECRET_KEY` | Signing secret for sessions & QR codes | Ephemeral CSPRNG |
| `MAISON_ADMIN_USERNAME` / `MAISON_ADMIN_PASSWORD` | Seeds `admin` account | Not seeded if password empty |
| `MAISON_KITCHEN_USERNAME` / `MAISON_KITCHEN_PASSWORD` | Seeds `kitchen` account | Not seeded if password empty |
| `MAISON_COOKIE_SECURE` | Set `true` behind HTTPS (Render) | `auto` |
| `MAISON_PAYMENT_PROVIDER` | `pay_at_table`, `razorpay`, or `stripe` | `pay_at_table` |

## Deployment (Render)

1. Push this repository to GitHub.
2. In Render, deploy via Blueprint (`render.yaml`) or a Python Web Service with start command:
   `uvicorn app:app --host 0.0.0.0 --port $PORT`
3. Set `MAISON_ADMIN_PASSWORD`, `MAISON_KITCHEN_PASSWORD`, `MAISON_ADDRESS`, `MAISON_PHONE_DISPLAY`, and `MAISON_WHATSAPP_NUMBER` in Render Environment Variables.
4. For persistent SQLite across restarts/redeploys, attach a Render Disk or migrate to managed PostgreSQL.

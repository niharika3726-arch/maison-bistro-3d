"""Maison Bistro — Production-Hardened FastAPI Backend (v3.1.0)."""

import csv
import html
import io
import json
import logging
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote, urlparse

from fastapi import (
    Body,
    Cookie,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from config import CONFIG
from database import dict_from_row, get_connection, init_db, list_from_rows
from models import (
    CartAddRequest,
    CartUpdateRequest,
    LoginRequest,
    MenuAvailabilityUpdate,
    MenuItemEditRequest,
    OrderCreateRequest,
    OrderPaymentUpdateRequest,
    OrderStatusUpdateRequest,
    ReservationCancelRequest,
    ReservationCreateRequest,
    StaffUserCreateRequest,
    StaffUserStatusUpdate,
)
from security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    SlidingWindowRateLimiter,
    create_session_token,
    hash_password,
    normalize_phone,
    sanitize_csv_cell,
    sign_table,
    verify_password,
    verify_session_token,
    verify_table_signature,
)

BASE_DIR = Path(__file__).resolve().parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("maison_bistro")

login_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
write_limiter = SlidingWindowRateLimiter(max_requests=30, window_seconds=60)

ALLOWED_STATUS_TRANSITIONS: Dict[str, Set[str]] = {
    "PENDING": {"CONFIRMED", "CANCELLED"},
    "CONFIRMED": {"PREPARING", "CANCELLED"},
    "PREPARING": {"READY", "CANCELLED"},
    "READY": {"COMPLETED", "CANCELLED"},
    "COMPLETED": set(),
    "CANCELLED": set(),
}


def _minor_to_major(minor: int) -> float:
    return float((Decimal(minor) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _calc_bill_minor(subtotal_minor: int, tax_rate: float, tip_percent: float) -> Dict[str, int]:
    sub = Decimal(subtotal_minor)
    tax = (sub * Decimal(str(tax_rate))).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    tip = (sub * (Decimal(str(tip_percent)) / Decimal("100"))).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    total = sub + tax + tip
    return {
        "subtotal_minor": int(sub),
        "tax_minor": int(tax),
        "tip_minor": int(tip),
        "total_minor": int(total),
    }


def _client_ip(request: Request) -> str:
    if CONFIG.trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _time_to_minutes(hhmm: str) -> int:
    hh, mm = map(int, hhmm.split(":"))
    return hh * 60 + mm


def _validate_date_range(date_from: Optional[str], date_to: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    start_utc = None
    end_utc = None
    d_from = None
    d_to = None
    if date_from:
        try:
            d_from = datetime.strptime(date_from, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_from format (use YYYY-MM-DD)")
        local_start = datetime(d_from.year, d_from.month, d_from.day, 0, 0, 0, tzinfo=CONFIG.tz)
        start_utc = local_start.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if date_to:
        try:
            d_to = datetime.strptime(date_to, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_to format (use YYYY-MM-DD)")
        local_end = datetime(d_to.year, d_to.month, d_to.day, 23, 59, 59, tzinfo=CONFIG.tz)
        end_utc = local_end.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if d_from and d_to and d_from > d_to:
        raise HTTPException(status_code=400, detail="date_from cannot be after date_to")
    return start_utc, end_utc


class KitchenConnectionManager:
    def __init__(self) -> None:
        self.active: List[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, message: Dict[str, Any]) -> None:
        dead: List[WebSocket] = []
        for ws in self.active:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


kitchen_ws = KitchenConnectionManager()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    logger.info("Maison Bistro initialized (env=%s, currency=%s)", CONFIG.env, CONFIG.currency_code)
    yield


app = FastAPI(
    title=f"{CONFIG.brand_name} — {CONFIG.tagline}",
    version="3.1.0",
    lifespan=lifespan,
)

origins = [o.strip() for o in CONFIG.allowed_origins.split(",") if o.strip()]
if origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Table-Sig"],
    )


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: blob:; "
        "connect-src 'self' ws: wss:;"
    )
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    else:
        response.headers["Cache-Control"] = "public, max-age=3600"
    return response


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _validate_live_staff_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    payload = verify_session_token(token)
    if not payload:
        return None
    jti = payload.get("jti")
    username = payload.get("u")
    if not username:
        return None

    conn = get_connection()
    try:
        if jti:
            revoked = conn.execute("SELECT 1 FROM revoked_sessions WHERE jti = ?", (str(jti),)).fetchone()
            if revoked:
                return None
        user_row = conn.execute(
            "SELECT username, role, display_name, is_active FROM users WHERE username = ?",
            (str(username),),
        ).fetchone()
        if not user_row or not user_row["is_active"]:
            return None
        return {
            "u": user_row["username"],
            "r": user_row["role"],
            "display_name": user_row["display_name"],
            "jti": jti,
            "exp": payload.get("exp"),
        }
    finally:
        conn.close()


def _get_current_user(
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> Optional[Dict[str, Any]]:
    return _validate_live_staff_token(session_cookie)


def _require_staff(user: Optional[Dict[str, Any]] = Depends(_get_current_user)) -> Dict[str, Any]:
    if not user or user.get("r") not in ("admin", "kitchen"):
        raise HTTPException(status_code=401, detail="Staff authentication required")
    return user


def _require_admin(user: Optional[Dict[str, Any]] = Depends(_get_current_user)) -> Dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="Admin authentication required")
    if user.get("r") != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required")
    return user


def _resolve_active_dining_session(session_id: str, sig: Optional[str]) -> Dict[str, Any]:
    """Verify HMAC signature AND confirm session belongs to an active DB dining session & table."""
    if not verify_table_signature(session_id, sig):
        raise HTTPException(status_code=403, detail="Invalid or missing table QR signature")

    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT ds.id, ds.session_id, ds.table_id, ds.table_slug, ds.table_label, ds.is_active AS session_active,
                   rt.is_active AS table_active
            FROM dining_sessions ds
            JOIN restaurant_tables rt ON rt.id = ds.table_id
            WHERE ds.session_id = ?
            """,
            (session_id,),
        ).fetchone()
        if row:
            if not row["session_active"] or not row["table_active"]:
                raise HTTPException(status_code=410, detail="This dining session has ended. Please scan the current table QR code.")
            return dict_from_row(row)

        # Support legacy table-slug sessions ONLY if that slug is an active DB table
        table = conn.execute(
            "SELECT id, slug, label, is_active FROM restaurant_tables WHERE slug = ?",
            (session_id,),
        ).fetchone()
        if not table or not table["is_active"]:
            raise HTTPException(status_code=404, detail="Invalid or inactive restaurant table session")
        return {
            "session_id": session_id,
            "table_id": table["id"],
            "table_slug": table["slug"],
            "table_label": table["label"],
        }
    finally:
        conn.close()


def _get_or_create_table_session(table_slug: str, force_new: bool = False) -> Dict[str, Any]:
    clean_slug = table_slug.strip().lower()
    if not clean_slug.startswith("table-"):
        clean_slug = f"table-{clean_slug}"
    if not all(ch.isalnum() or ch == "-" for ch in clean_slug):
        raise HTTPException(status_code=400, detail="Invalid table identifier")

    conn = get_connection()
    try:
        table = conn.execute(
            "SELECT id, slug, label, capacity, seating_area, is_active FROM restaurant_tables WHERE slug = ?",
            (clean_slug,),
        ).fetchone()
        if not table or not table["is_active"]:
            raise HTTPException(status_code=404, detail="Restaurant table not found or inactive")

        if force_new:
            conn.execute(
                "UPDATE dining_sessions SET is_active = 0, closed_at = CURRENT_TIMESTAMP WHERE table_id = ? AND is_active = 1",
                (table["id"],),
            )

        active = conn.execute(
            "SELECT * FROM dining_sessions WHERE table_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1",
            (table["id"],),
        ).fetchone()

        if active and not force_new:
            session_id = active["session_id"]
        else:
            session_id = f"ds-{table['slug']}-{secrets.token_hex(4)}"
            conn.execute(
                """
                INSERT INTO dining_sessions (session_id, table_id, table_slug, table_label, is_active)
                VALUES (?, ?, ?, ?, 1)
                """,
                (session_id, table["id"], table["slug"], table["label"]),
            )
            conn.commit()

        return {
            "session_id": session_id,
            "table_id": table["id"],
            "table_slug": table["slug"],
            "table_label": table["label"],
            "capacity": table["capacity"],
            "seating_area": table["seating_area"],
        }
    finally:
        conn.close()


def _build_cart_payload(session_info: Dict[str, Any]) -> Dict[str, Any]:
    session_id = session_info["session_id"]
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT
            c.id AS cart_item_id,
            c.session_id,
            c.menu_item_id,
            c.quantity,
            c.notes,
            m.name,
            m.description,
            m.price,
            m.price_minor,
            m.is_veg,
            m.is_available,
            m.model_type,
            m.image_url,
            m.accent_hex,
            cat.slug AS category_slug,
            cat.name AS category_name
        FROM cart_items c
        JOIN menu_items m ON m.id = c.menu_item_id
        JOIN categories cat ON cat.id = m.category_id
        WHERE c.session_id = ?
        ORDER BY c.added_at ASC, c.id ASC
        """,
        (session_id,),
    ).fetchall()
    order_count = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    conn.close()

    items = list_from_rows(rows)
    subtotal_minor = 0
    item_count = 0
    unavailable_items: List[str] = []
    for item in items:
        unit_minor = item["price_minor"] or int(round(item["price"] * 100))
        item["price_minor"] = unit_minor
        item["price"] = _minor_to_major(unit_minor)
        item["line_total_minor"] = unit_minor * item["quantity"]
        item["line_total"] = _minor_to_major(item["line_total_minor"])
        if item["is_available"]:
            subtotal_minor += item["line_total_minor"]
            item_count += item["quantity"]
        else:
            unavailable_items.append(item["name"])

    bill = _calc_bill_minor(subtotal_minor, CONFIG.tax_rate, 0.0)
    return {
        "session_id": session_id,
        "table_label": session_info["table_label"],
        "table_slug": session_info["table_slug"],
        "table_number": session_info["table_label"],
        "check_number": 2408 + order_count,
        "currency_code": CONFIG.currency_code,
        "currency_symbol": CONFIG.currency_symbol,
        "items": items,
        "unavailable_items": unavailable_items,
        "item_count": item_count,
        "subtotal_minor": bill["subtotal_minor"],
        "subtotal": _minor_to_major(bill["subtotal_minor"]),
        "tax_rate": CONFIG.tax_rate,
        "tax_label": CONFIG.tax_label,
        "tax_minor": bill["tax_minor"],
        "tax": _minor_to_major(bill["tax_minor"]),
    }


def _read_template(name: str) -> str:
    return (BASE_DIR / "templates" / name).read_text(encoding="utf-8")


def _render_index_html() -> str:
    raw = _read_template("index.html")
    jsonld: Dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Restaurant",
        "name": CONFIG.brand_name,
        "description": CONFIG.tagline,
        "openingHours": CONFIG.hours_display,
        "priceRange": CONFIG.currency_symbol,
    }
    if "pending verification" not in CONFIG.address.lower():
        jsonld["address"] = CONFIG.address
    if "pending verification" not in CONFIG.phone_display.lower() and "set maison_" not in CONFIG.phone_display.lower():
        jsonld["telephone"] = CONFIG.phone_display

    replacements = {
        "{{BRAND_NAME}}": html.escape(CONFIG.brand_name),
        "{{OPENING_HOURS}}": html.escape(CONFIG.hours_display),
        "{{OPEN_TIME}}": html.escape(CONFIG.open_time),
        "{{CLOSE_TIME}}": html.escape(CONFIG.close_time),
        "{{ADDRESS}}": html.escape(CONFIG.address),
        "{{TIMEZONE}}": html.escape(CONFIG.timezone_name),
        "{{PHONE_DISPLAY}}": html.escape(CONFIG.phone_display),
        "{{TAX_LABEL}}": html.escape(CONFIG.tax_label),
        "{{CURRENCY_SYMBOL}}": html.escape(CONFIG.currency_symbol),
        "{{PAYMENT_LABEL}}": "Pay at Table",
        "{{PAYMENT_NOTE}}": "Payment is settled at the table with your server.",
        "{{JSONLD_RESTAURANT}}": json.dumps(jsonld, ensure_ascii=False),
    }
    for k, v in replacements.items():
        raw = raw.replace(k, v)
    return raw


# =========================================================
# PUBLIC PAGES & SEO
# =========================================================
@app.get("/", response_class=HTMLResponse)
async def home():
    return HTMLResponse(content=_render_index_html())


@app.get("/login", response_class=HTMLResponse)
async def login_page():
    return HTMLResponse(content=_read_template("login.html"))


@app.get("/kitchen")
async def kitchen_dashboard(user: Optional[Dict[str, Any]] = Depends(_get_current_user)):
    if not user or user.get("r") not in ("admin", "kitchen"):
        return RedirectResponse(url="/login?next=/kitchen", status_code=302)
    return HTMLResponse(content=_read_template("kitchen.html"))


@app.get("/admin")
async def admin_dashboard(user: Optional[Dict[str, Any]] = Depends(_get_current_user)):
    if not user or user.get("r") != "admin":
        return RedirectResponse(url="/login?next=/admin", status_code=302)
    return HTMLResponse(content=_read_template("admin.html"))


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt():
    return "User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /kitchen\nDisallow: /login\nDisallow: /api/\n"


@app.get("/sitemap.xml")
async def sitemap_xml(request: Request):
    base = str(request.base_url).rstrip("/")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"<url><loc>{base}/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>"
        "</urlset>"
    )
    return Response(content=xml, media_type="application/xml")


# =========================================================
# HEALTH, CONFIG & ACTIVE TABLES
# =========================================================
@app.get("/api/health")
async def health():
    try:
        conn = get_connection()
        conn.execute("SELECT 1").fetchone()
        conn.close()
        db_ok = True
    except Exception:
        db_ok = False
    status_code = 200 if db_ok else 503
    return JSONResponse(
        status_code=status_code,
        content={
            "status": "ok" if db_ok else "degraded",
            "database": "connected" if db_ok else "error",
            "service": CONFIG.brand_name,
            "version": "3.1.0",
        },
    )


@app.get("/api/config")
async def get_config():
    cfg = CONFIG.public_dict()
    if CONFIG.whatsapp_configured:
        greeting = quote(f"Hi {CONFIG.brand_name}! I'd like to ask about table availability or the menu.")
        cfg["whatsapp_url"] = f"https://wa.me/{CONFIG.whatsapp_digits}?text={greeting}"
    else:
        cfg["whatsapp_url"] = ""
    return cfg


@app.get("/api/tables")
async def list_active_tables():
    conn = get_connection()
    rows = list_from_rows(
        conn.execute(
            "SELECT id, slug, slug AS table_slug, label, capacity, seating_area FROM restaurant_tables WHERE is_active = 1 ORDER BY id ASC"
        ).fetchall()
    )
    conn.close()
    return {"tables": rows}


# =========================================================
# AUTHENTICATION (REVOCABLE STAFF SESSIONS)
# =========================================================
@app.post("/api/auth/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    if not login_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many login attempts. Please wait a minute.")

    conn = get_connection()
    user = conn.execute(
        "SELECT username, password_hash, role, display_name, is_active FROM users WHERE username = ?",
        (payload.username.strip().lower(),),
    ).fetchone()
    conn.close()

    if not user or not user["is_active"] or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token, _, _ = create_session_token(user["username"], user["role"])
    is_https = CONFIG.cookie_secure or request.url.scheme == "https" or (
        CONFIG.trust_proxy and request.headers.get("x-forwarded-proto") == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    return {
        "user": {
            "username": user["username"],
            "role": user["role"],
            "display_name": user["display_name"],
        }
    }


@app.post("/api/auth/logout")
async def logout(
    response: Response,
    session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME),
):
    payload = verify_session_token(session_cookie)
    if payload and payload.get("jti"):
        conn = get_connection()
        conn.execute(
            "INSERT OR IGNORE INTO revoked_sessions (jti, exp) VALUES (?, ?)",
            (str(payload["jti"]), int(payload.get("exp", time.time()))),
        )
        conn.execute("DELETE FROM revoked_sessions WHERE exp < ?", (int(time.time()),))
        conn.commit()
        conn.close()
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
async def auth_me(user: Dict[str, Any] = Depends(_require_staff)):
    return {"username": user["u"], "role": user["r"], "display_name": user.get("display_name")}


# =========================================================
# QR E-MENU & UNIQUE DINING SESSIONS
# =========================================================
@app.get("/api/qr-info/{table_slug}")
async def get_qr_info(table_slug: str, request: Request):
    info = _get_or_create_table_session(table_slug, force_new=False)
    sig = sign_table(info["session_id"])
    base = str(request.base_url).rstrip("/")
    signed_url = f"{base}/?table={info['table_slug']}&session={info['session_id']}&sig={sig}#menu"
    return {
        "table_slug": info["table_slug"],
        "table_label": info["table_label"],
        "session_id": info["session_id"],
        "sig": sig,
        "signed_url": signed_url,
    }


@app.post("/api/staff/tables/{table_slug}/session", status_code=201)
async def rotate_table_session(
    table_slug: str,
    request: Request,
    _: Dict[str, Any] = Depends(_require_staff),
):
    """Staff-controlled unique dining session rotation (closes prior session for this table)."""
    info = _get_or_create_table_session(table_slug, force_new=True)
    sig = sign_table(info["session_id"])
    base = str(request.base_url).rstrip("/")
    signed_url = f"{base}/?table={info['table_slug']}&session={info['session_id']}&sig={sig}#menu"
    return {
        "table_slug": info["table_slug"],
        "table_label": info["table_label"],
        "session_id": info["session_id"],
        "sig": sig,
        "signed_url": signed_url,
    }


@app.get("/api/qr/{table_slug}")
async def get_qr_svg(table_slug: str, request: Request):
    info = _get_or_create_table_session(table_slug, force_new=False)
    sig = sign_table(info["session_id"])
    base = str(request.base_url).rstrip("/")
    signed_url = f"{base}/?table={info['table_slug']}&session={info['session_id']}&sig={sig}#menu"

    try:
        import qrcode
        import qrcode.image.svg

        qr = qrcode.QRCode(box_size=8, border=2)
        qr.add_data(signed_url)
        qr.make(fit=True)
        img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        buf = io.BytesIO()
        img.save(buf)
        return Response(
            content=buf.getvalue(),
            media_type="image/svg+xml",
            headers={"Content-Disposition": f'inline; filename="{info["table_slug"]}-qr.svg"'},
        )
    except ImportError:
        raise HTTPException(status_code=501, detail="Install qrcode package for SVG generation")


# =========================================================
# DIGITAL MENU & CART
# =========================================================
@app.get("/api/menu")
async def get_menu(include_unavailable: bool = Query(default=False)):
    conn = get_connection()
    categories = list_from_rows(
        conn.execute("SELECT * FROM categories ORDER BY sort_order ASC").fetchall()
    )
    query = "SELECT * FROM menu_items"
    if not include_unavailable:
        query += " WHERE is_available = 1"
    query += " ORDER BY is_featured DESC, id ASC"
    items = list_from_rows(conn.execute(query).fetchall())
    conn.close()

    items_by_cat: Dict[int, List[Dict[str, Any]]] = {}
    for item in items:
        unit_minor = item["price_minor"] or int(round(item["price"] * 100))
        item["price_minor"] = unit_minor
        item["price"] = _minor_to_major(unit_minor)
        items_by_cat.setdefault(item["category_id"], []).append(item)

    for cat in categories:
        cat["items"] = items_by_cat.get(cat["id"], [])

    return {
        "currency_code": CONFIG.currency_code,
        "currency_symbol": CONFIG.currency_symbol,
        "categories": categories,
    }


@app.get("/api/cart")
async def get_cart(
    session_id: str = Query(..., min_length=3),
    sig: Optional[str] = Query(default=None),
    x_table_sig: Optional[str] = Header(default=None),
):
    session_info = _resolve_active_dining_session(session_id, x_table_sig or sig)
    return _build_cart_payload(session_info)


@app.post("/api/cart")
async def add_to_cart(
    payload: CartAddRequest,
    x_table_sig: Optional[str] = Header(default=None),
):
    session_info = _resolve_active_dining_session(payload.session_id, x_table_sig)
    conn = get_connection()
    try:
        menu_item = conn.execute(
            "SELECT id, is_available FROM menu_items WHERE id = ?",
            (payload.menu_item_id,),
        ).fetchone()
        if menu_item is None:
            raise HTTPException(status_code=404, detail="Menu item not found")
        if not menu_item["is_available"]:
            raise HTTPException(status_code=409, detail="This item is currently unavailable")

        conn.execute(
            """
            INSERT INTO cart_items (session_id, menu_item_id, quantity, notes)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(session_id, menu_item_id) DO UPDATE SET
                quantity = MIN(20, cart_items.quantity + excluded.quantity),
                notes = COALESCE(NULLIF(excluded.notes, ''), cart_items.notes)
            """,
            (payload.session_id, payload.menu_item_id, payload.quantity, payload.notes.strip()),
        )
        conn.commit()
    finally:
        conn.close()
    return _build_cart_payload(session_info)


@app.patch("/api/cart/{cart_item_id}")
async def update_cart_item(
    cart_item_id: int,
    payload: CartUpdateRequest,
    x_table_sig: Optional[str] = Header(default=None),
):
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, session_id FROM cart_items WHERE id = ?", (cart_item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Cart item not found")

        session_info = _resolve_active_dining_session(row["session_id"], x_table_sig)

        if payload.quantity <= 0:
            conn.execute("DELETE FROM cart_items WHERE id = ?", (cart_item_id,))
        elif payload.notes is not None:
            conn.execute(
                "UPDATE cart_items SET quantity = ?, notes = ? WHERE id = ?",
                (payload.quantity, payload.notes.strip(), cart_item_id),
            )
        else:
            conn.execute("UPDATE cart_items SET quantity = ? WHERE id = ?", (payload.quantity, cart_item_id))

        conn.commit()
    finally:
        conn.close()
    return _build_cart_payload(session_info)


@app.delete("/api/cart/{cart_item_id}")
async def remove_cart_item(
    cart_item_id: int,
    x_table_sig: Optional[str] = Header(default=None),
):
    conn = get_connection()
    try:
        row = conn.execute("SELECT session_id FROM cart_items WHERE id = ?", (cart_item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Cart item not found")

        session_info = _resolve_active_dining_session(row["session_id"], x_table_sig)
        conn.execute("DELETE FROM cart_items WHERE id = ?", (cart_item_id,))
        conn.commit()
    finally:
        conn.close()
    return _build_cart_payload(session_info)


@app.delete("/api/cart")
async def clear_cart(
    session_id: str = Query(..., min_length=3),
    x_table_sig: Optional[str] = Header(default=None),
):
    session_info = _resolve_active_dining_session(session_id, x_table_sig)
    conn = get_connection()
    conn.execute("DELETE FROM cart_items WHERE session_id = ?", (session_id,))
    conn.commit()
    conn.close()
    return _build_cart_payload(session_info)


# =========================================================
# ORDERS, ATOMIC IDEMPOTENCY, RECEIPTS & PAY-AT-TABLE SETTLEMENT
# =========================================================
@app.post("/api/orders")
async def create_order(
    payload: OrderCreateRequest,
    request: Request,
    x_table_sig: Optional[str] = Header(default=None),
):
    if not write_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many requests. Please wait.")

    session_info = _resolve_active_dining_session(payload.session_id, x_table_sig)
    trusted_table_label = session_info["table_label"]
    trusted_table_id = session_info["table_id"]

    # Reject explicit mismatched table references instead of silently accepting client claims
    if payload.table_number and payload.table_number.strip().lower() != trusted_table_label.lower():
        raise HTTPException(
            status_code=400,
            detail=f"Table reference mismatch: session belongs to {trusted_table_label}",
        )

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Atomic session-scoped idempotency check inside BEGIN IMMEDIATE
        if payload.idempotency_key:
            existing = conn.execute(
                "SELECT * FROM orders WHERE session_id = ? AND idempotency_key = ?",
                (payload.session_id, payload.idempotency_key),
            ).fetchone()
            if existing:
                order_row = dict_from_row(existing)
                order_row["items"] = list_from_rows(
                    conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_row["id"],)).fetchall()
                )
                pay = conn.execute("SELECT transaction_ref FROM payments WHERE order_id = ?", (order_row["id"],)).fetchone()
                order_row["transaction_ref"] = pay["transaction_ref"] if pay else ""
                conn.rollback()
                return {"order": order_row, "cart": _build_cart_payload(session_info), "duplicate": True}

        cart_rows = conn.execute(
            """
            SELECT c.menu_item_id, c.quantity, c.notes, m.name, m.price, m.price_minor, m.is_available
            FROM cart_items c
            JOIN menu_items m ON m.id = c.menu_item_id
            WHERE c.session_id = ?
            """,
            (payload.session_id,),
        ).fetchall()

        if not cart_rows:
            conn.rollback()
            raise HTTPException(status_code=400, detail="Your dining table has no items")

        unavailable = [r["name"] for r in cart_rows if not r["is_available"]]
        if unavailable:
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"Remove unavailable items before placing order: {', '.join(unavailable)}",
            )

        subtotal_minor = sum(
            (r["price_minor"] or int(round(r["price"] * 100))) * r["quantity"]
            for r in cart_rows
        )
        bill = _calc_bill_minor(subtotal_minor, CONFIG.tax_rate, payload.tip_percent)

        cur = conn.cursor()
        order_id = None
        order_number = ""
        for _ in range(5):
            order_number = f"MB-{secrets.randbelow(900000) + 100000}"
            try:
                cur.execute(
                    """
                    INSERT INTO orders (
                        order_number, idempotency_key, session_id, table_id, table_number,
                        subtotal, tax, tip_percent, tip_amount, total,
                        subtotal_minor, tax_minor, tip_minor, total_minor,
                        payment_status, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PAY_AT_TABLE', 'CONFIRMED')
                    """,
                    (
                        order_number,
                        payload.idempotency_key,
                        payload.session_id,
                        trusted_table_id,
                        trusted_table_label,
                        _minor_to_major(bill["subtotal_minor"]),
                        _minor_to_major(bill["tax_minor"]),
                        payload.tip_percent,
                        _minor_to_major(bill["tip_minor"]),
                        _minor_to_major(bill["total_minor"]),
                        bill["subtotal_minor"],
                        bill["tax_minor"],
                        bill["tip_minor"],
                        bill["total_minor"],
                    ),
                )
                order_id = cur.lastrowid
                break
            except sqlite3.IntegrityError:
                continue

        if order_id is None:
            conn.rollback()
            raise HTTPException(status_code=500, detail="Could not generate unique order reference")

        for r in cart_rows:
            unit_minor = r["price_minor"] or int(round(r["price"] * 100))
            cur.execute(
                """
                INSERT INTO order_items (order_id, menu_item_id, item_name, unit_price, unit_price_minor, quantity, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (order_id, r["menu_item_id"], r["name"], _minor_to_major(unit_minor), unit_minor, r["quantity"], r["notes"] or ""),
            )

        txn_ref = f"TXN-{secrets.token_hex(5).upper()}"
        cur.execute(
            """
            INSERT INTO payments (order_id, transaction_ref, provider, amount_minor, currency, status)
            VALUES (?, ?, 'pay_at_table', ?, ?, 'PENDING')
            """,
            (order_id, txn_ref, bill["total_minor"], CONFIG.currency_code),
        )

        cur.execute("DELETE FROM cart_items WHERE session_id = ?", (payload.session_id,))
        conn.commit()

        order_row = dict_from_row(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
        order_row["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
        )
        order_row["transaction_ref"] = txn_ref
        order_row["currency_symbol"] = CONFIG.currency_symbol
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        logger.exception("Order creation failed")
        raise HTTPException(status_code=500, detail="Could not place order. Please try again.")
    finally:
        conn.close()

    await kitchen_ws.broadcast({"type": "new_order", "order": order_row})
    return {"order": order_row, "cart": _build_cart_payload(session_info)}


@app.get("/api/orders")
async def list_orders(
    session_id: str = Query(..., min_length=3),
    x_table_sig: Optional[str] = Header(default=None),
):
    _resolve_active_dining_session(session_id, x_table_sig)
    conn = get_connection()
    orders = list_from_rows(
        conn.execute(
            "SELECT * FROM orders WHERE session_id = ? ORDER BY created_at DESC, id DESC LIMIT 10",
            (session_id,),
        ).fetchall()
    )
    for order in orders:
        order["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order["id"],)).fetchall()
        )
        pay = conn.execute("SELECT transaction_ref, status FROM payments WHERE order_id = ?", (order["id"],)).fetchone()
        order["transaction_ref"] = pay["transaction_ref"] if pay else ""
    conn.close()
    return {"orders": orders, "currency_symbol": CONFIG.currency_symbol}


@app.get("/api/orders/{order_number}")
async def get_persisted_receipt(
    order_number: str,
    session_id: Optional[str] = Query(default=None),
    x_table_sig: Optional[str] = Header(default=None),
    user: Optional[Dict[str, Any]] = Depends(_get_current_user),
):
    """Fetch a persisted order receipt (authorized by table session OR staff login)."""
    is_staff = bool(user and user.get("r") in ("admin", "kitchen"))
    if not is_staff:
        if not session_id:
            raise HTTPException(status_code=403, detail="Table session signature required")
        _resolve_active_dining_session(session_id, x_table_sig)

    conn = get_connection()
    try:
        if is_staff:
            row = conn.execute("SELECT * FROM orders WHERE order_number = ?", (order_number.strip().upper(),)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM orders WHERE order_number = ? AND session_id = ?",
                (order_number.strip().upper(), session_id),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Order receipt not found")
        order = dict_from_row(row)
        order["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order["id"],)).fetchall()
        )
        pay = conn.execute("SELECT transaction_ref, provider, status, amount_minor, currency FROM payments WHERE order_id = ?", (order["id"],)).fetchone()
        order["payment"] = dict_from_row(pay) if pay else None
        order["currency_symbol"] = CONFIG.currency_symbol
        order["tax_label"] = CONFIG.tax_label
        order["brand_name"] = CONFIG.brand_name
        return {"receipt": order}
    finally:
        conn.close()


@app.get("/api/orders/{order_number}/status")
async def get_guest_order_status(
    order_number: str,
    session_id: str = Query(..., min_length=3),
    x_table_sig: Optional[str] = Header(default=None),
):
    """Table-scoped read-only status endpoint for guest order polling."""
    _resolve_active_dining_session(session_id, x_table_sig)
    conn = get_connection()
    row = conn.execute(
        "SELECT order_number, table_number, status, payment_status, updated_at FROM orders WHERE order_number = ? AND session_id = ?",
        (order_number.strip().upper(), session_id),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found for this table session")
    return dict_from_row(row)


# =========================================================
# KITCHEN LIVE DASHBOARD & ORDER STATUS TRANSITIONS
# =========================================================
@app.get("/api/kitchen/orders")
async def list_kitchen_orders(_: Dict[str, Any] = Depends(_require_staff)):
    conn = get_connection()
    orders = list_from_rows(
        conn.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 60").fetchall()
    )
    for order in orders:
        order["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order["id"],)).fetchall()
        )
        order["allowed_next"] = sorted(ALLOWED_STATUS_TRANSITIONS.get(order["status"], set()))
    conn.close()
    return {"orders": orders}


@app.patch("/api/orders/{order_number}/status")
async def update_order_status(
    order_number: str,
    payload: OrderStatusUpdateRequest,
    _: Dict[str, Any] = Depends(_require_staff),
):
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, status FROM orders WHERE order_number = ?", (order_number,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Order not found")

        current_status = row["status"]
        if payload.status != current_status:
            allowed = ALLOWED_STATUS_TRANSITIONS.get(current_status, set())
            if payload.status not in allowed:
                raise HTTPException(
                    status_code=409,
                    detail=f"Invalid order transition from {current_status} to {payload.status}",
                )

        conn.execute(
            "UPDATE orders SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE order_number = ?",
            (payload.status, order_number),
        )
        conn.commit()
        order_row = dict_from_row(conn.execute("SELECT * FROM orders WHERE order_number = ?", (order_number,)).fetchone())
        order_row["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_row["id"],)).fetchall()
        )
        order_row["allowed_next"] = sorted(ALLOWED_STATUS_TRANSITIONS.get(order_row["status"], set()))
    finally:
        conn.close()

    await kitchen_ws.broadcast({"type": "status_update", "order": order_row})
    return {"order": order_row}


@app.patch("/api/orders/{order_number}/payment")
async def settle_order_payment(
    order_number: str,
    payload: OrderPaymentUpdateRequest,
    _: Dict[str, Any] = Depends(_require_staff),
):
    """Staff-authorized pay-at-table settlement (marks PAID or REFUNDED explicitly)."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT id, status FROM orders WHERE order_number = ?", (order_number,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Order not found")
        if row["status"] == "CANCELLED" and payload.payment_status == "PAID":
            raise HTTPException(status_code=409, detail="Cannot mark a cancelled order as PAID")

        conn.execute(
            "UPDATE orders SET payment_status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (payload.payment_status, row["id"]),
        )
        pay_state = "COMPLETED" if payload.payment_status == "PAID" else (
            "REFUNDED" if payload.payment_status == "REFUNDED" else "PENDING"
        )
        conn.execute(
            "UPDATE payments SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE order_id = ?",
            (pay_state, row["id"]),
        )
        conn.commit()
        order_row = dict_from_row(conn.execute("SELECT * FROM orders WHERE id = ?", (row["id"],)).fetchone())
        order_row["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_row["id"],)).fetchall()
        )
    finally:
        conn.close()

    await kitchen_ws.broadcast({"type": "payment_update", "order": order_row})
    return {"order": order_row}


def _ws_origin_allowed(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if not origin:
        return True  # Non-browser / TestClient connections without Origin header
    if origins:
        return origin in origins
    host = ws.headers.get("host", "")
    parsed = urlparse(origin)
    return parsed.netloc == host


@app.websocket("/ws/kitchen")
async def kitchen_websocket(ws: WebSocket):
    if not _ws_origin_allowed(ws):
        await ws.close(code=4403)
        return
    token = ws.cookies.get(SESSION_COOKIE_NAME)
    user = _validate_live_staff_token(token)
    if not user or user.get("r") not in ("admin", "kitchen"):
        await ws.close(code=4401)
        return
    await kitchen_ws.connect(ws)
    try:
        while True:
            msg = await ws.receive_text()
            # Re-validate live session / revocation / expiry on activity
            if not _validate_live_staff_token(token):
                await ws.close(code=4401)
                kitchen_ws.disconnect(ws)
                return
            if msg.strip().lower() == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        kitchen_ws.disconnect(ws)
    except Exception:
        kitchen_ws.disconnect(ws)


# =========================================================
# ADMIN DASHBOARD (COLLECTED REVENUE, PAGINATION, MENU EDIT, STAFF)
# =========================================================
@app.get("/api/admin/summary")
async def admin_summary(
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=80),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: Dict[str, Any] = Depends(_require_admin),
):
    start_utc, end_utc = _validate_date_range(date_from, date_to)
    offset = (page - 1) * page_size
    search_like = f"%{q.strip()}%" if q and q.strip() else None

    conn = get_connection()
    try:
        o_where = "WHERE 1=1"
        o_params: List[Any] = []
        if start_utc:
            o_where += " AND created_at >= ?"
            o_params.append(start_utc)
        if end_utc:
            o_where += " AND created_at <= ?"
            o_params.append(end_utc)

        # Separate ACTUAL COLLECTED revenue (PAID) from unpaid order value
        rev_row = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_orders,
                SUM(CASE WHEN payment_status = 'PAID' AND status != 'CANCELLED' THEN 1 ELSE 0 END) AS paid_orders,
                COALESCE(SUM(CASE WHEN payment_status = 'PAID' AND status != 'CANCELLED' THEN total_minor ELSE 0 END), 0) AS collected_minor,
                COALESCE(SUM(CASE WHEN payment_status != 'PAID' AND status != 'CANCELLED' THEN total_minor ELSE 0 END), 0) AS unpaid_minor
            FROM orders
            {o_where} AND status != 'CANCELLED'
            """,
            o_params,
        ).fetchone()

        top_where = "WHERE o.status != 'CANCELLED'"
        top_params: List[Any] = []
        if start_utc:
            top_where += " AND o.created_at >= ?"
            top_params.append(start_utc)
        if end_utc:
            top_where += " AND o.created_at <= ?"
            top_params.append(end_utc)

        top_dishes = list_from_rows(
            conn.execute(
                f"""
                SELECT oi.item_name, SUM(oi.quantity) AS total_qty
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                {top_where}
                GROUP BY oi.item_name
                ORDER BY total_qty DESC
                LIMIT 8
                """,
                top_params,
            ).fetchall()
        )

        # Filtered + paginated orders
        list_o_where = o_where
        list_o_params = list(o_params)
        if search_like:
            list_o_where += " AND (order_number LIKE ? OR table_number LIKE ? OR status LIKE ? OR payment_status LIKE ?)"
            list_o_params.extend([search_like, search_like, search_like, search_like])

        orders_total_filtered = conn.execute(
            f"SELECT COUNT(*) FROM orders {list_o_where}", list_o_params
        ).fetchone()[0]
        recent_orders = list_from_rows(
            conn.execute(
                f"""
                SELECT order_number, table_number, total, total_minor, status, payment_status, created_at
                FROM orders {list_o_where}
                ORDER BY id DESC LIMIT ? OFFSET ?
                """,
                list_o_params + [page_size, offset],
            ).fetchall()
        )

        # Filtered + paginated reservations + independent totals
        r_where = "WHERE 1=1"
        r_params: List[Any] = []
        if date_from:
            r_where += " AND reservation_date >= ?"
            r_params.append(date_from)
        if date_to:
            r_where += " AND reservation_date <= ?"
            r_params.append(date_to)

        res_counts = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_reservations,
                SUM(CASE WHEN status = 'CONFIRMED' THEN 1 ELSE 0 END) AS confirmed_reservations,
                SUM(CASE WHEN status = 'CANCELLED' THEN 1 ELSE 0 END) AS cancelled_reservations
            FROM reservations {r_where}
            """,
            r_params,
        ).fetchone()

        list_r_where = r_where
        list_r_params = list(r_params)
        if search_like:
            list_r_where += " AND (guest_name LIKE ? OR guest_phone LIKE ? OR confirmation_code LIKE ?)"
            list_r_params.extend([search_like, search_like, search_like])

        reservations = list_from_rows(
            conn.execute(
                f"""
                SELECT r.*, rt.label AS table_label
                FROM reservations r
                LEFT JOIN restaurant_tables rt ON rt.id = r.table_id
                {list_r_where}
                ORDER BY r.reservation_date DESC, r.reservation_time DESC
                LIMIT ? OFFSET ?
                """,
                list_r_params + [page_size, offset],
            ).fetchall()
        )

        menu_items = list_from_rows(
            conn.execute(
                "SELECT id, name, description, price, price_minor, is_veg, allergens, is_available FROM menu_items ORDER BY category_id, id"
            ).fetchall()
        )
    finally:
        conn.close()

    total_orders = rev_row["total_orders"] or 0
    paid_orders = rev_row["paid_orders"] or 0
    collected_minor = rev_row["collected_minor"] or 0
    unpaid_minor = rev_row["unpaid_minor"] or 0
    avg_paid_minor = int(round(collected_minor / paid_orders)) if paid_orders else 0

    return {
        "currency_symbol": CONFIG.currency_symbol,
        "total_orders": total_orders,
        "paid_orders": paid_orders,
        "collected_revenue": _minor_to_major(collected_minor),
        "total_revenue": _minor_to_major(collected_minor),  # Backward-compatible alias (PAID only)
        "unpaid_order_value": _minor_to_major(unpaid_minor),
        "avg_check": _minor_to_major(avg_paid_minor),
        "total_reservations": res_counts["total_reservations"] or 0,
        "confirmed_reservations": res_counts["confirmed_reservations"] or 0,
        "cancelled_reservations": res_counts["cancelled_reservations"] or 0,
        "top_dishes": top_dishes,
        "reservations": reservations,
        "recent_orders": recent_orders,
        "orders_total_filtered": orders_total_filtered,
        "page": page,
        "page_size": page_size,
        "menu_items": menu_items,
    }


@app.patch("/api/admin/menu/{item_id}/availability")
async def toggle_menu_item_availability(
    item_id: int,
    payload: MenuAvailabilityUpdate,
    _: Dict[str, Any] = Depends(_require_admin),
):
    conn = get_connection()
    row = conn.execute("SELECT id FROM menu_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Menu item not found")
    conn.execute("UPDATE menu_items SET is_available = ? WHERE id = ?", (1 if payload.is_available else 0, item_id))
    conn.commit()
    conn.close()
    return {"id": item_id, "is_available": payload.is_available}


@app.patch("/api/admin/menu/{item_id}")
async def edit_menu_item(
    item_id: int,
    payload: MenuItemEditRequest,
    _: Dict[str, Any] = Depends(_require_admin),
):
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM menu_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Menu item not found")
        updates: List[str] = []
        params: List[Any] = []
        if payload.name is not None:
            updates.append("name = ?")
            params.append(payload.name.strip())
        if payload.description is not None:
            updates.append("description = ?")
            params.append(payload.description.strip())
        resolved_price_minor = payload.price_minor
        if resolved_price_minor is None and payload.price is not None:
            resolved_price_minor = int(round(payload.price * 100))
        if resolved_price_minor is not None:
            updates.append("price_minor = ?")
            params.append(resolved_price_minor)
            updates.append("price = ?")
            params.append(_minor_to_major(resolved_price_minor))
        if payload.is_veg is not None:
            updates.append("is_veg = ?")
            params.append(1 if payload.is_veg else 0)
        if payload.allergens is not None:
            updates.append("allergens = ?")
            params.append(payload.allergens.strip())
        if payload.is_available is not None:
            updates.append("is_available = ?")
            params.append(1 if payload.is_available else 0)
        if updates:
            params.append(item_id)
            conn.execute(f"UPDATE menu_items SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
        updated = dict_from_row(conn.execute("SELECT * FROM menu_items WHERE id = ?", (item_id,)).fetchone())
        return {"item": updated}
    finally:
        conn.close()


@app.get("/api/admin/export/orders.csv")
async def export_orders_csv(
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    _: Dict[str, Any] = Depends(_require_admin),
):
    start_utc, end_utc = _validate_date_range(date_from, date_to)
    where = "WHERE 1=1"
    params: List[Any] = []
    if start_utc:
        where += " AND created_at >= ?"
        params.append(start_utc)
    if end_utc:
        where += " AND created_at <= ?"
        params.append(end_utc)

    conn = get_connection()
    rows = conn.execute(
        f"SELECT order_number, table_number, subtotal, tax, tip_amount, total, status, payment_status, created_at FROM orders {where} ORDER BY id DESC",
        params,
    ).fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Order Number", "Table", "Subtotal", "Tax", "Tip", "Total", "Status", "Payment Status", "Created At"])
    for r in rows:
        writer.writerow([
            sanitize_csv_cell(r["order_number"]),
            sanitize_csv_cell(r["table_number"]),
            sanitize_csv_cell(r["subtotal"]),
            sanitize_csv_cell(r["tax"]),
            sanitize_csv_cell(r["tip_amount"]),
            sanitize_csv_cell(r["total"]),
            sanitize_csv_cell(r["status"]),
            sanitize_csv_cell(r["payment_status"]),
            sanitize_csv_cell(r["created_at"]),
        ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="maison-bistro-orders.csv"'},
    )


@app.get("/api/admin/users")
async def list_staff_users(_: Dict[str, Any] = Depends(_require_admin)):
    conn = get_connection()
    users = list_from_rows(
        conn.execute(
            "SELECT id, username, role, display_name, is_active, created_at FROM users ORDER BY id ASC"
        ).fetchall()
    )
    conn.close()
    return {"users": users}


@app.post("/api/admin/users", status_code=201)
async def create_staff_user(
    payload: StaffUserCreateRequest,
    _: Dict[str, Any] = Depends(_require_admin),
):
    conn = get_connection()
    existing = conn.execute("SELECT id FROM users WHERE username = ?", (payload.username,)).fetchone()
    if existing:
        conn.close()
        raise HTTPException(status_code=409, detail="Username already exists")
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (username, password_hash, role, display_name, is_active) VALUES (?, ?, ?, ?, 1)",
        (payload.username, hash_password(payload.password), payload.role, payload.display_name.strip()),
    )
    uid = cur.lastrowid
    conn.commit()
    user = dict_from_row(
        conn.execute("SELECT id, username, role, display_name, is_active, created_at FROM users WHERE id = ?", (uid,)).fetchone()
    )
    conn.close()
    return {"user": user}


@app.patch("/api/admin/users/{user_id}/status")
async def update_staff_user_status(
    user_id: int,
    payload: StaffUserStatusUpdate,
    current_user: Dict[str, Any] = Depends(_require_admin),
):
    conn = get_connection()
    row = conn.execute("SELECT id, username FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Staff account not found")
    if row["username"] == current_user.get("u") and not payload.is_active:
        conn.close()
        raise HTTPException(status_code=400, detail="You cannot deactivate your own admin account")
    conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1 if payload.is_active else 0, user_id))
    conn.commit()
    conn.close()
    return {"id": user_id, "is_active": payload.is_active}


# =========================================================
# RESERVATIONS (INTERVAL OVERLAP, SEATING PREF, PHONE NORMALIZATION & AUTH CANCEL)
# =========================================================
@app.post("/api/reservations")
async def create_reservation(payload: ReservationCreateRequest, request: Request):
    if not write_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many reservation attempts. Please wait.")

    norm_phone = normalize_phone(payload.guest_phone)
    req_start = _time_to_minutes(payload.reservation_time)
    req_duration = CONFIG.reservation_duration_minutes
    req_end = req_start + req_duration

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Duplicate booking guard using normalized phone + overlapping interval on same date
        existing_guest = conn.execute(
            """
            SELECT confirmation_code, reservation_time, duration_minutes
            FROM reservations
            WHERE guest_phone_normalized = ? AND reservation_date = ? AND status = 'CONFIRMED'
            """,
            (norm_phone, payload.reservation_date),
        ).fetchall()
        for ex in existing_guest:
            ex_start = _time_to_minutes(ex["reservation_time"])
            ex_end = ex_start + (ex["duration_minutes"] or req_duration)
            if req_start < ex_end and ex_start < req_end:
                conn.rollback()
                raise HTTPException(
                    status_code=409,
                    detail=f"You already have an overlapping reservation on this date (code {ex['confirmation_code']}).",
                )

        # Enforce seating preference AND capacity; NEVER confirm without a real table!
        tables = conn.execute(
            """
            SELECT id, label, capacity, seating_area
            FROM restaurant_tables
            WHERE is_active = 1 AND capacity >= ? AND seating_area = ?
            ORDER BY capacity ASC
            """,
            (payload.party_size, payload.seating_preference),
        ).fetchall()

        if not tables:
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"No table in {payload.seating_preference} can accommodate {payload.party_size} guests.",
            )

        chosen_table = None
        for t in tables:
            existing_slots = conn.execute(
                """
                SELECT reservation_time, duration_minutes
                FROM reservations
                WHERE table_id = ? AND reservation_date = ? AND status = 'CONFIRMED'
                """,
                (t["id"], payload.reservation_date),
            ).fetchall()
            overlaps = False
            for slot in existing_slots:
                s_start = _time_to_minutes(slot["reservation_time"])
                s_end = s_start + (slot["duration_minutes"] or req_duration)
                if req_start < s_end and s_start < req_end:
                    overlaps = True
                    break
            if not overlaps:
                chosen_table = t
                break

        if chosen_table is None:
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"All suitable tables in {payload.seating_preference} are booked during this time window. Please choose another time or seating area.",
            )

        code = f"RES-{secrets.token_hex(3).upper()}"
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO reservations (
                guest_name, guest_phone, guest_phone_normalized, party_size,
                reservation_date, reservation_time, duration_minutes, table_id,
                seating_preference, special_requests, confirmation_code, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED')
            """,
            (
                payload.guest_name,
                payload.guest_phone,
                norm_phone,
                payload.party_size,
                payload.reservation_date,
                payload.reservation_time,
                req_duration,
                chosen_table["id"],
                payload.seating_preference,
                payload.special_requests.strip(),
                code,
            ),
        )
        res_id = cur.lastrowid
        conn.commit()
        reservation = dict_from_row(conn.execute("SELECT * FROM reservations WHERE id = ?", (res_id,)).fetchone())
        reservation["table_label"] = chosen_table["label"]
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        logger.exception("Reservation failed")
        raise HTTPException(status_code=500, detail="Could not create reservation. Please try again.")
    finally:
        conn.close()

    wa_url = ""
    if CONFIG.whatsapp_configured:
        wa_msg = quote(
            f"Hello {CONFIG.brand_name}! Reservation confirmed.\n"
            f"Code: {code}\n"
            f"Table: {reservation['table_label']} ({payload.seating_preference})\n"
            f"Name: {payload.guest_name}\n"
            f"Phone: {payload.guest_phone}\n"
            f"Guests: {payload.party_size}\n"
            f"Date: {payload.reservation_date} at {payload.reservation_time}"
        )
        wa_url = f"https://wa.me/{CONFIG.whatsapp_digits}?text={wa_msg}"

    return {"reservation": reservation, "whatsapp_url": wa_url}


@app.patch("/api/reservations/{confirmation_code}/cancel")
async def cancel_reservation(
    confirmation_code: str,
    guest_phone: Optional[str] = Query(default=None),
    payload: Optional[ReservationCancelRequest] = Body(default=None),
    user: Optional[Dict[str, Any]] = Depends(_get_current_user),
):
    """Cancel a reservation. Requires staff auth OR matching normalized guest phone."""
    code = confirmation_code.strip().upper()
    is_staff = bool(user and user.get("r") in ("admin", "kitchen"))
    provided_phone = (payload.guest_phone if payload and payload.guest_phone else None) or guest_phone

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT id, status, guest_phone, guest_phone_normalized FROM reservations WHERE confirmation_code = ?",
            (code,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Reservation code not found")

        if not is_staff:
            if not provided_phone:
                raise HTTPException(
                    status_code=403,
                    detail="Enter the phone number used for this reservation to cancel it.",
                )
            stored_norm = row["guest_phone_normalized"] or normalize_phone(row["guest_phone"])
            if normalize_phone(provided_phone) != stored_norm:
                raise HTTPException(status_code=403, detail="Phone number does not match this reservation.")

        if row["status"] == "CANCELLED":
            return {"confirmation_code": code, "status": "CANCELLED"}

        conn.execute("UPDATE reservations SET status = 'CANCELLED' WHERE id = ?", (row["id"],))
        conn.commit()
        return {"confirmation_code": code, "status": "CANCELLED"}
    finally:
        conn.close()

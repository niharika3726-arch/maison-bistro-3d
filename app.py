"""Maison Bistro — Production-Hardened FastAPI Backend."""

import csv
import io
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import (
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
    OrderCreateRequest,
    OrderStatusUpdateRequest,
    ReservationCreateRequest,
)
from security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    SlidingWindowRateLimiter,
    create_session_token,
    sign_table,
    verify_password,
    verify_session_token,
    verify_table_signature,
)

BASE_DIR = Path(__file__).resolve().parent
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("maison_bistro")

login_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
write_limiter = SlidingWindowRateLimiter(max_requests=25, window_seconds=60)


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
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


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
    version="3.0.0",
    lifespan=lifespan,
)

# Restrict CORS in production when MAISON_ALLOWED_ORIGINS is configured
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
    return response


app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _get_current_user(session_cookie: Optional[str] = Cookie(default=None, alias=SESSION_COOKIE_NAME)) -> Optional[Dict[str, Any]]:
    return verify_session_token(session_cookie)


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


def _verify_table_sig_or_403(session_id: str, sig: Optional[str]) -> None:
    if not verify_table_signature(session_id, sig):
        raise HTTPException(status_code=403, detail="Invalid or missing table QR signature")


def _build_cart_payload(session_id: str) -> Dict[str, Any]:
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
    for item in items:
        unit_minor = item["price_minor"] or int(round(item["price"] * 100))
        item["price_minor"] = unit_minor
        item["price"] = _minor_to_major(unit_minor)
        item["line_total_minor"] = unit_minor * item["quantity"]
        item["line_total"] = _minor_to_major(item["line_total_minor"])
        if item["is_available"]:
            subtotal_minor += item["line_total_minor"]
            item_count += item["quantity"]

    bill = _calc_bill_minor(subtotal_minor, CONFIG.tax_rate, 0.0)
    return {
        "session_id": session_id,
        "table_number": session_id.replace("-", " ").title(),
        "check_number": 2408 + order_count,
        "currency_code": CONFIG.currency_code,
        "currency_symbol": CONFIG.currency_symbol,
        "items": items,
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


# =========================================================
# PUBLIC PAGES & SEO
# =========================================================
@app.get("/", response_class=HTMLResponse)
async def home():
    return HTMLResponse(content=_read_template("index.html"))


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
# HEALTH & PUBLIC BUSINESS CONFIG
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
            "version": "3.0.0",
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


# =========================================================
# AUTHENTICATION (STAFF LOGIN / LOGOUT)
# =========================================================
@app.post("/api/auth/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    if not login_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many login attempts. Please wait a minute.")

    conn = get_connection()
    user = conn.execute(
        "SELECT username, password_hash, role, display_name, is_active FROM users WHERE username = ?",
        (payload.username.strip(),),
    ).fetchone()
    conn.close()

    if not user or not user["is_active"] or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = create_session_token(user["username"], user["role"])
    is_https = CONFIG.cookie_secure or request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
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
async def logout(response: Response):
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
async def auth_me(user: Dict[str, Any] = Depends(_require_staff)):
    return {"username": user["u"], "role": user["r"]}


# =========================================================
# QR E-MENU (HMAC SIGNED)
# =========================================================
@app.get("/api/qr-info/{table_slug}")
async def get_qr_info(table_slug: str, request: Request):
    clean_slug = table_slug.strip().lower()
    if not clean_slug.startswith("table-"):
        clean_slug = f"table-{clean_slug}"
    if not all(ch.isalnum() or ch == "-" for ch in clean_slug):
        raise HTTPException(status_code=400, detail="Invalid table identifier")
    sig = sign_table(clean_slug)
    base = str(request.base_url).rstrip("/")
    signed_url = f"{base}/?table={clean_slug}&sig={sig}#menu"
    return {
        "table_slug": clean_slug,
        "table_label": clean_slug.replace("-", " ").title(),
        "sig": sig,
        "signed_url": signed_url,
    }


@app.get("/api/qr/{table_slug}")
async def get_qr_svg(table_slug: str, request: Request):
    clean_slug = table_slug.strip().lower()
    if not clean_slug.startswith("table-"):
        clean_slug = f"table-{clean_slug}"
    sig = sign_table(clean_slug)
    base = str(request.base_url).rstrip("/")
    signed_url = f"{base}/?table={clean_slug}&sig={sig}#menu"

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
            headers={"Content-Disposition": f'inline; filename="{clean_slug}-qr.svg"'},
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
    session_id: str = Query(default="table-14", min_length=1),
    sig: Optional[str] = Query(default=None),
    x_table_sig: Optional[str] = Header(default=None),
):
    _verify_table_sig_or_403(session_id, x_table_sig or sig)
    return _build_cart_payload(session_id)


@app.post("/api/cart")
async def add_to_cart(
    payload: CartAddRequest,
    x_table_sig: Optional[str] = Header(default=None),
):
    _verify_table_sig_or_403(payload.session_id, x_table_sig)
    conn = get_connection()
    menu_item = conn.execute(
        "SELECT id, is_available FROM menu_items WHERE id = ?",
        (payload.menu_item_id,),
    ).fetchone()
    if menu_item is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Menu item not found")
    if not menu_item["is_available"]:
        conn.close()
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
    conn.close()
    return _build_cart_payload(payload.session_id)


@app.patch("/api/cart/{cart_item_id}")
async def update_cart_item(
    cart_item_id: int,
    payload: CartUpdateRequest,
    x_table_sig: Optional[str] = Header(default=None),
):
    conn = get_connection()
    row = conn.execute("SELECT id, session_id FROM cart_items WHERE id = ?", (cart_item_id,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Cart item not found")

    session_id = row["session_id"]
    _verify_table_sig_or_403(session_id, x_table_sig)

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
    conn.close()
    return _build_cart_payload(session_id)


@app.delete("/api/cart/{cart_item_id}")
async def remove_cart_item(
    cart_item_id: int,
    x_table_sig: Optional[str] = Header(default=None),
):
    conn = get_connection()
    row = conn.execute("SELECT session_id FROM cart_items WHERE id = ?", (cart_item_id,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Cart item not found")

    session_id = row["session_id"]
    _verify_table_sig_or_403(session_id, x_table_sig)
    conn.execute("DELETE FROM cart_items WHERE id = ?", (cart_item_id,))
    conn.commit()
    conn.close()
    return _build_cart_payload(session_id)


@app.delete("/api/cart")
async def clear_cart(
    session_id: str = Query(default="table-14", min_length=1),
    x_table_sig: Optional[str] = Header(default=None),
):
    _verify_table_sig_or_403(session_id, x_table_sig)
    conn = get_connection()
    conn.execute("DELETE FROM cart_items WHERE session_id = ?", (session_id,))
    conn.commit()
    conn.close()
    return _build_cart_payload(session_id)


# =========================================================
# ORDERS, MINOR-UNIT BILLING & PAYMENT RECORDS
# =========================================================
@app.post("/api/orders")
async def create_order(
    payload: OrderCreateRequest,
    request: Request,
    x_table_sig: Optional[str] = Header(default=None),
):
    if not write_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many requests. Please wait.")
    _verify_table_sig_or_403(payload.session_id, x_table_sig)

    conn = get_connection()
    try:
        # Idempotency check prevents duplicate orders on double-clicks or retries
        if payload.idempotency_key:
            existing = conn.execute(
                "SELECT * FROM orders WHERE idempotency_key = ?",
                (payload.idempotency_key,),
            ).fetchone()
            if existing:
                order_row = dict_from_row(existing)
                order_row["items"] = list_from_rows(
                    conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_row["id"],)).fetchall()
                )
                return {"order": order_row, "cart": _build_cart_payload(payload.session_id), "duplicate": True}

        conn.execute("BEGIN IMMEDIATE")
        cart_rows = conn.execute(
            """
            SELECT c.menu_item_id, c.quantity, c.notes, m.name, m.price, m.price_minor, m.is_available
            FROM cart_items c
            JOIN menu_items m ON m.id = c.menu_item_id
            WHERE c.session_id = ?
            """,
            (payload.session_id,),
        ).fetchall()

        available_rows = [r for r in cart_rows if r["is_available"]]
        if not available_rows:
            conn.rollback()
            raise HTTPException(status_code=400, detail="Your dining table has no available items")

        subtotal_minor = sum(
            (r["price_minor"] or int(round(r["price"] * 100))) * r["quantity"]
            for r in available_rows
        )
        bill = _calc_bill_minor(subtotal_minor, CONFIG.tax_rate, payload.tip_percent)
        order_number = f"MB-{secrets.randbelow(90000) + 10000}"
        txn_ref = f"TXN-{secrets.token_hex(4).upper()}"
        payment_status = "PAYMENT_PENDING" if CONFIG.online_payment_configured else "PAY_AT_TABLE"

        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO orders (
                order_number, idempotency_key, session_id, table_number,
                subtotal, tax, tip_percent, tip_amount, total,
                subtotal_minor, tax_minor, tip_minor, total_minor,
                payment_status, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED')
            """,
            (
                order_number,
                payload.idempotency_key,
                payload.session_id,
                payload.table_number,
                _minor_to_major(bill["subtotal_minor"]),
                _minor_to_major(bill["tax_minor"]),
                payload.tip_percent,
                _minor_to_major(bill["tip_minor"]),
                _minor_to_major(bill["total_minor"]),
                bill["subtotal_minor"],
                bill["tax_minor"],
                bill["tip_minor"],
                bill["total_minor"],
                payment_status,
            ),
        )
        order_id = cur.lastrowid

        for r in available_rows:
            unit_minor = r["price_minor"] or int(round(r["price"] * 100))
            cur.execute(
                """
                INSERT INTO order_items (order_id, menu_item_id, item_name, unit_price, unit_price_minor, quantity, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (order_id, r["menu_item_id"], r["name"], _minor_to_major(unit_minor), unit_minor, r["quantity"], r["notes"] or ""),
            )

        # Honest payment transaction record (never marked PAID without gateway verification)
        cur.execute(
            """
            INSERT INTO payments (order_id, transaction_ref, provider, amount_minor, currency, status)
            VALUES (?, ?, ?, ?, ?, 'PENDING')
            """,
            (
                order_id,
                txn_ref,
                CONFIG.payment_provider if CONFIG.online_payment_configured else "pay_at_table",
                bill["total_minor"],
                CONFIG.currency_code,
            ),
        )

        cur.execute("DELETE FROM cart_items WHERE session_id = ?", (payload.session_id,))
        conn.commit()

        order_row = dict_from_row(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
        order_row["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
        )
        order_row["transaction_ref"] = txn_ref
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        logger.exception("Order creation failed")
        raise HTTPException(status_code=500, detail="Could not place order. Please try again.")
    finally:
        conn.close()

    await kitchen_ws.broadcast({"type": "new_order", "order": order_row})
    return {"order": order_row, "cart": _build_cart_payload(payload.session_id)}


@app.get("/api/orders")
async def list_orders(
    session_id: str = Query(default="table-14", min_length=1),
    x_table_sig: Optional[str] = Header(default=None),
):
    _verify_table_sig_or_403(session_id, x_table_sig)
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
    conn.close()
    return {"orders": orders}


# =========================================================
# KITCHEN LIVE DASHBOARD (STAFF AUTH REQUIRED)
# =========================================================
@app.get("/api/orders/{order_number}/status")
async def get_guest_order_status(
    order_number: str,
    session_id: str = Query(..., min_length=1),
    x_table_sig: Optional[str] = Header(default=None),
):
    """Table-scoped read-only status endpoint for guest order polling."""
    _verify_table_sig_or_403(session_id, x_table_sig)
    conn = get_connection()
    row = conn.execute(
        "SELECT order_number, table_number, status, payment_status, updated_at FROM orders WHERE order_number = ? AND session_id = ?",
        (order_number.strip().upper(), session_id),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Order not found for this table")
    return dict_from_row(row)


@app.get("/api/kitchen/orders")
async def list_kitchen_orders(_: Dict[str, Any] = Depends(_require_staff)):
    conn = get_connection()
    orders = list_from_rows(
        conn.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 50").fetchall()
    )
    for order in orders:
        order["items"] = list_from_rows(
            conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order["id"],)).fetchall()
        )
    conn.close()
    return {"orders": orders}


@app.patch("/api/orders/{order_number}/status")
async def update_order_status(
    order_number: str,
    payload: OrderStatusUpdateRequest,
    _: Dict[str, Any] = Depends(_require_staff),
):
    conn = get_connection()
    row = conn.execute("SELECT id FROM orders WHERE order_number = ?", (order_number,)).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Order not found")

    conn.execute(
        "UPDATE orders SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE order_number = ?",
        (payload.status, order_number),
    )
    conn.commit()
    order_row = dict_from_row(conn.execute("SELECT * FROM orders WHERE order_number = ?", (order_number,)).fetchone())
    order_row["items"] = list_from_rows(
        conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_row["id"],)).fetchall()
    )
    conn.close()

    await kitchen_ws.broadcast({"type": "status_update", "order": order_row})
    return {"order": order_row}


@app.websocket("/ws/kitchen")
async def kitchen_websocket(ws: WebSocket):
    # Authenticate staff session cookie for full kitchen feed
    token = ws.cookies.get(SESSION_COOKIE_NAME)
    user = verify_session_token(token)
    if not user or user.get("r") not in ("admin", "kitchen"):
        await ws.close(code=4401)
        return
    await kitchen_ws.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        kitchen_ws.disconnect(ws)


# =========================================================
# ADMIN DASHBOARD (ADMIN AUTH REQUIRED)
# =========================================================
@app.get("/api/admin/summary")
async def admin_summary(
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    _: Dict[str, Any] = Depends(_require_admin),
):
    conn = get_connection()
    where_clause = "WHERE status != 'CANCELLED'"
    params: List[Any] = []
    if date_from:
        where_clause += " AND date(created_at) >= ?"
        params.append(date_from)
    if date_to:
        where_clause += " AND date(created_at) <= ?"
        params.append(date_to)

    stats = conn.execute(
        f"SELECT COUNT(*) AS total_orders, COALESCE(SUM(total_minor), 0) AS revenue_minor FROM orders {where_clause}",
        params,
    ).fetchone()
    top_dishes = list_from_rows(
        conn.execute(
            """
            SELECT oi.item_name, SUM(oi.quantity) AS total_qty
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE o.status != 'CANCELLED'
            GROUP BY oi.item_name
            ORDER BY total_qty DESC
            LIMIT 8
            """
        ).fetchall()
    )
    reservations = list_from_rows(
        conn.execute("SELECT * FROM reservations ORDER BY reservation_date DESC, reservation_time DESC LIMIT 50").fetchall()
    )
    recent_orders = list_from_rows(
        conn.execute("SELECT order_number, table_number, total, total_minor, status, payment_status, created_at FROM orders ORDER BY id DESC LIMIT 20").fetchall()
    )
    menu_items = list_from_rows(
        conn.execute("SELECT id, name, price, is_veg, is_available FROM menu_items ORDER BY category_id, id").fetchall()
    )
    conn.close()

    total_orders = stats["total_orders"]
    revenue_minor = stats["revenue_minor"]
    avg_minor = int(round(revenue_minor / total_orders)) if total_orders else 0
    return {
        "currency_symbol": CONFIG.currency_symbol,
        "total_orders": total_orders,
        "total_revenue": _minor_to_major(revenue_minor),
        "avg_check": _minor_to_major(avg_minor),
        "top_dishes": top_dishes,
        "reservations": reservations,
        "recent_orders": recent_orders,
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


@app.get("/api/admin/export/orders.csv")
async def export_orders_csv(_: Dict[str, Any] = Depends(_require_admin)):
    conn = get_connection()
    rows = conn.execute(
        "SELECT order_number, table_number, subtotal, tax, tip_amount, total, status, payment_status, created_at FROM orders ORDER BY id DESC"
    ).fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Order Number", "Table", "Subtotal", "Tax", "Tip", "Total", "Status", "Payment Status", "Created At"])
    for r in rows:
        writer.writerow([r["order_number"], r["table_number"], r["subtotal"], r["tax"], r["tip_amount"], r["total"], r["status"], r["payment_status"], r["created_at"]])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="maison-bistro-orders.csv"'},
    )


# =========================================================
# RESERVATIONS (OVERLAP CHECK, CANCELLATION & WHATSAPP)
# =========================================================
@app.post("/api/reservations")
async def create_reservation(payload: ReservationCreateRequest, request: Request):
    if not write_limiter.allow(_client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many reservation attempts. Please wait.")

    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Duplicate booking guard (same phone + date + time)
        dup = conn.execute(
            """
            SELECT confirmation_code FROM reservations
            WHERE guest_phone = ? AND reservation_date = ? AND reservation_time = ? AND status = 'CONFIRMED'
            """,
            (payload.guest_phone, payload.reservation_date, payload.reservation_time),
        ).fetchone()
        if dup:
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail=f"You already have a reservation at this time (code {dup['confirmation_code']}).",
            )

        # Find an available table matching party size and not overlapping this time slot
        tables = conn.execute(
            "SELECT id, label, capacity FROM restaurant_tables WHERE is_active = 1 AND capacity >= ? ORDER BY capacity ASC",
            (payload.party_size,),
        ).fetchall()
        chosen_table = None
        for t in tables:
            conflict = conn.execute(
                """
                SELECT id FROM reservations
                WHERE table_id = ? AND reservation_date = ? AND reservation_time = ? AND status = 'CONFIRMED'
                """,
                (t["id"], payload.reservation_date, payload.reservation_time),
            ).fetchone()
            if not conflict:
                chosen_table = t
                break

        if tables and chosen_table is None:
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail="No tables are available for that date and time. Please choose another slot.",
            )

        code = f"RES-{secrets.token_hex(3).upper()}"
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO reservations (
                guest_name, guest_phone, party_size,
                reservation_date, reservation_time, table_id,
                seating_preference, special_requests, confirmation_code, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED')
            """,
            (
                payload.guest_name,
                payload.guest_phone,
                payload.party_size,
                payload.reservation_date,
                payload.reservation_time,
                chosen_table["id"] if chosen_table else None,
                payload.seating_preference,
                payload.special_requests.strip(),
                code,
            ),
        )
        res_id = cur.lastrowid
        conn.commit()
        reservation = dict_from_row(conn.execute("SELECT * FROM reservations WHERE id = ?", (res_id,)).fetchone())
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
            f"Name: {payload.guest_name}\n"
            f"Phone: {payload.guest_phone}\n"
            f"Guests: {payload.party_size}\n"
            f"Date: {payload.reservation_date} at {payload.reservation_time}\n"
            f"Seating: {payload.seating_preference}"
        )
        wa_url = f"https://wa.me/{CONFIG.whatsapp_digits}?text={wa_msg}"

    return {"reservation": reservation, "whatsapp_url": wa_url}


@app.patch("/api/reservations/{confirmation_code}/cancel")
async def cancel_reservation(confirmation_code: str):
    code = confirmation_code.strip().upper()
    conn = get_connection()
    row = conn.execute("SELECT id, status FROM reservations WHERE confirmation_code = ?", (code,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Reservation code not found")
    if row["status"] == "CANCELLED":
        conn.close()
        return {"confirmation_code": code, "status": "CANCELLED"}

    conn.execute("UPDATE reservations SET status = 'CANCELLED' WHERE id = ?", (row["id"],))
    conn.commit()
    conn.close()
    return {"confirmation_code": code, "status": "CANCELLED"}

import hashlib
import hmac
import io
import os
import secrets
from urllib.parse import quote
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from database import dict_from_row, get_connection, init_db, list_from_rows
from models import (
    CartAddRequest,
    CartUpdateRequest,
    OrderCreateRequest,
    OrderStatusUpdateRequest,
    ReservationCreateRequest,
)

BASE_DIR = Path(__file__).resolve().parent
TAX_RATE = 0.085
SIGNING_SECRET = os.getenv("MAISON_HMAC_SECRET", "maison-bistro-2026-hmac-secret")
WHATSAPP_NUMBER = os.getenv("MAISON_WHATSAPP_NUMBER", "919999999999")


def sign_table(session_id: str) -> str:
    return hmac.new(
        SIGNING_SECRET.encode("utf-8"),
        session_id.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]


def verify_table_sig(session_id: str, sig: Optional[str]) -> None:
    if not sig or not hmac.compare_digest(sign_table(session_id), sig):
        raise HTTPException(
            status_code=403,
            detail="Invalid or missing table QR signature",
        )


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
    yield


app = FastAPI(
    title="Maison Bistro — 3D Gastronomy & Artisan Bakery",
    version="2.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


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
    subtotal = round(sum(item["price"] * item["quantity"] for item in items), 2)
    tax = round(subtotal * TAX_RATE, 2)
    item_count = sum(item["quantity"] for item in items)

    return {
        "session_id": session_id,
        "table_number": session_id.replace("-", " ").title(),
        "check_number": 2408 + order_count,
        "items": items,
        "item_count": item_count,
        "subtotal": subtotal,
        "tax_rate": TAX_RATE,
        "tax": tax,
    }


@app.get("/", response_class=HTMLResponse)
async def home():
    html = (BASE_DIR / "templates" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@app.get("/kitchen", response_class=HTMLResponse)
async def kitchen_dashboard():
    html = (BASE_DIR / "templates" / "kitchen.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@app.get("/api/config")
async def get_config():
    greeting = quote("Hi Maison Bistro! I'd like to ask about table availability or the menu.")
    return {
        "whatsapp_number": WHATSAPP_NUMBER,
        "whatsapp_url": f"https://wa.me/{WHATSAPP_NUMBER}?text={greeting}",
    }


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "Maison Bistro", "version": "2.0.0"}


@app.get("/api/qr-info/{table_slug}")
async def get_qr_info(table_slug: str, request: Request):
    clean_slug = table_slug.strip().lower()
    if not clean_slug.startswith("table-"):
        clean_slug = f"table-{clean_slug}"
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
        raise HTTPException(
            status_code=501,
            detail="Install qrcode package (pip install qrcode) for server SVG generation",
        )


@app.get("/api/menu")
async def get_menu():
    conn = get_connection()
    categories = list_from_rows(
        conn.execute("SELECT * FROM categories ORDER BY sort_order ASC").fetchall()
    )
    items = list_from_rows(
        conn.execute("SELECT * FROM menu_items ORDER BY is_featured DESC, id ASC").fetchall()
    )
    conn.close()

    items_by_cat: Dict[int, List[Dict[str, Any]]] = {}
    for item in items:
        items_by_cat.setdefault(item["category_id"], []).append(item)

    for cat in categories:
        cat["items"] = items_by_cat.get(cat["id"], [])

    return {"categories": categories}


@app.get("/api/cart")
async def get_cart(
    session_id: str = Query(default="table-14", min_length=1),
    sig: Optional[str] = Query(default=None),
    x_table_sig: Optional[str] = Header(default=None),
):
    verify_table_sig(session_id, x_table_sig or sig)
    return _build_cart_payload(session_id)


@app.post("/api/cart")
async def add_to_cart(
    payload: CartAddRequest,
    x_table_sig: Optional[str] = Header(default=None),
):
    verify_table_sig(payload.session_id, x_table_sig)
    conn = get_connection()
    menu_item = conn.execute(
        "SELECT id FROM menu_items WHERE id = ?",
        (payload.menu_item_id,),
    ).fetchone()
    if menu_item is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Menu item not found")

    # Atomic upsert to avoid race conditions on rapid taps
    conn.execute(
        """
        INSERT INTO cart_items (session_id, menu_item_id, quantity, notes)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(session_id, menu_item_id) DO UPDATE SET
            quantity = MIN(20, cart_items.quantity + excluded.quantity),
            notes = COALESCE(NULLIF(excluded.notes, ''), cart_items.notes)
        """,
        (payload.session_id, payload.menu_item_id, payload.quantity, payload.notes),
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
    row = conn.execute(
        "SELECT id, session_id FROM cart_items WHERE id = ?",
        (cart_item_id,),
    ).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Cart item not found")

    session_id = row["session_id"]
    verify_table_sig(session_id, x_table_sig)

    if payload.quantity <= 0:
        conn.execute("DELETE FROM cart_items WHERE id = ?", (cart_item_id,))
    else:
        if payload.notes is not None:
            conn.execute(
                "UPDATE cart_items SET quantity = ?, notes = ? WHERE id = ?",
                (payload.quantity, payload.notes, cart_item_id),
            )
        else:
            conn.execute(
                "UPDATE cart_items SET quantity = ? WHERE id = ?",
                (payload.quantity, cart_item_id),
            )

    conn.commit()
    conn.close()
    return _build_cart_payload(session_id)


@app.delete("/api/cart/{cart_item_id}")
async def remove_cart_item(
    cart_item_id: int,
    x_table_sig: Optional[str] = Header(default=None),
):
    conn = get_connection()
    row = conn.execute(
        "SELECT session_id FROM cart_items WHERE id = ?",
        (cart_item_id,),
    ).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Cart item not found")

    session_id = row["session_id"]
    verify_table_sig(session_id, x_table_sig)
    conn.execute("DELETE FROM cart_items WHERE id = ?", (cart_item_id,))
    conn.commit()
    conn.close()
    return _build_cart_payload(session_id)


@app.delete("/api/cart")
async def clear_cart(
    session_id: str = Query(default="table-14", min_length=1),
    x_table_sig: Optional[str] = Header(default=None),
):
    verify_table_sig(session_id, x_table_sig)
    conn = get_connection()
    conn.execute("DELETE FROM cart_items WHERE session_id = ?", (session_id,))
    conn.commit()
    conn.close()
    return _build_cart_payload(session_id)


@app.post("/api/orders")
async def create_order(
    payload: OrderCreateRequest,
    x_table_sig: Optional[str] = Header(default=None),
):
    verify_table_sig(payload.session_id, x_table_sig)
    cart = _build_cart_payload(payload.session_id)
    if not cart["items"]:
        raise HTTPException(status_code=400, detail="Your dining table is empty")

    subtotal = cart["subtotal"]
    tax = cart["tax"]
    tip_amount = round(subtotal * (payload.tip_percent / 100.0), 2)
    total = round(subtotal + tax + tip_amount, 2)
    order_number = f"MB-{secrets.randbelow(9000) + 1000}"

    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO orders (
            order_number, session_id, table_number,
            subtotal, tax, tip_percent, tip_amount, total, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CONFIRMED')
        """,
        (
            order_number,
            payload.session_id,
            payload.table_number,
            subtotal,
            tax,
            payload.tip_percent,
            tip_amount,
            total,
        ),
    )
    order_id = cur.lastrowid

    for item in cart["items"]:
        cur.execute(
            """
            INSERT INTO order_items (order_id, menu_item_id, item_name, unit_price, quantity)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                order_id,
                item["menu_item_id"],
                item["name"],
                item["price"],
                item["quantity"],
            ),
        )

    cur.execute("DELETE FROM cart_items WHERE session_id = ?", (payload.session_id,))
    conn.commit()

    order_row = dict_from_row(
        cur.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    )
    order_items = list_from_rows(
        cur.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
    )
    conn.close()

    order_row["items"] = order_items
    await kitchen_ws.broadcast({"type": "new_order", "order": order_row})
    return {"order": order_row, "cart": _build_cart_payload(payload.session_id)}


@app.get("/api/orders")
async def list_orders(
    session_id: str = Query(default="table-14", min_length=1),
    x_table_sig: Optional[str] = Header(default=None),
):
    verify_table_sig(session_id, x_table_sig)
    conn = get_connection()
    orders = list_from_rows(
        conn.execute(
            "SELECT * FROM orders WHERE session_id = ? ORDER BY created_at DESC, id DESC LIMIT 10",
            (session_id,),
        ).fetchall()
    )
    for order in orders:
        order["items"] = list_from_rows(
            conn.execute(
                "SELECT * FROM order_items WHERE order_id = ?",
                (order["id"],),
            ).fetchall()
        )
    conn.close()
    return {"orders": orders}


@app.get("/api/kitchen/orders")
async def list_kitchen_orders():
    conn = get_connection()
    orders = list_from_rows(
        conn.execute(
            "SELECT * FROM orders ORDER BY id DESC LIMIT 30"
        ).fetchall()
    )
    for order in orders:
        order["items"] = list_from_rows(
            conn.execute(
                "SELECT * FROM order_items WHERE order_id = ?",
                (order["id"],),
            ).fetchall()
        )
    conn.close()
    return {"orders": orders}


@app.patch("/api/orders/{order_number}/status")
async def update_order_status(order_number: str, payload: OrderStatusUpdateRequest):
    conn = get_connection()
    row = conn.execute(
        "SELECT id FROM orders WHERE order_number = ?",
        (order_number,),
    ).fetchone()
    if row is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Order not found")

    conn.execute(
        "UPDATE orders SET status = ? WHERE order_number = ?",
        (payload.status, order_number),
    )
    conn.commit()
    order_row = dict_from_row(
        conn.execute("SELECT * FROM orders WHERE order_number = ?", (order_number,)).fetchone()
    )
    order_row["items"] = list_from_rows(
        conn.execute("SELECT * FROM order_items WHERE order_id = ?", (order_row["id"],)).fetchall()
    )
    conn.close()

    await kitchen_ws.broadcast({"type": "status_update", "order": order_row})
    return {"order": order_row}


@app.websocket("/ws/kitchen")
async def kitchen_websocket(ws: WebSocket):
    await kitchen_ws.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        kitchen_ws.disconnect(ws)




@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard():
    html = (BASE_DIR / "templates" / "admin.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@app.get("/api/admin/summary")
async def admin_summary():
    conn = get_connection()
    stats = conn.execute(
        "SELECT COUNT(*) AS total_orders, COALESCE(SUM(total), 0) AS total_revenue FROM orders"
    ).fetchone()
    top_dishes = list_from_rows(
        conn.execute(
            """
            SELECT item_name, SUM(quantity) AS total_qty
            FROM order_items
            GROUP BY item_name
            ORDER BY total_qty DESC
            LIMIT 8
            """
        ).fetchall()
    )
    reservations = list_from_rows(
        conn.execute(
            "SELECT * FROM reservations ORDER BY id DESC LIMIT 20"
        ).fetchall()
    )
    conn.close()

    total_orders = stats["total_orders"]
    total_revenue = round(stats["total_revenue"], 2)
    avg_check = round(total_revenue / total_orders, 2) if total_orders else 0.0
    return {
        "total_orders": total_orders,
        "total_revenue": total_revenue,
        "avg_check": avg_check,
        "top_dishes": top_dishes,
        "reservations": reservations,
    }


@app.post("/api/reservations")
async def create_reservation(payload: ReservationCreateRequest):
    code = f"RES-{secrets.token_hex(2).upper()}"
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO reservations (
            guest_name, guest_phone, party_size,
            reservation_date, reservation_time,
            seating_preference, special_requests, confirmation_code
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            payload.guest_name,
            payload.guest_phone,
            payload.party_size,
            payload.reservation_date,
            payload.reservation_time,
            payload.seating_preference,
            payload.special_requests,
            code,
        ),
    )
    res_id = cur.lastrowid
    conn.commit()
    reservation = dict_from_row(
        cur.execute("SELECT * FROM reservations WHERE id = ?", (res_id,)).fetchone()
    )
    conn.close()
    wa_msg = quote(
        f"Hello Maison Bistro! I reserved a table.\n"
        f"Code: {code}\n"
        f"Name: {payload.guest_name}\n"
        f"Phone: {payload.guest_phone}\n"
        f"Guests: {payload.party_size}\n"
        f"Date: {payload.reservation_date} at {payload.reservation_time}\n"
        f"Seating: {payload.seating_preference}"
    )
    return {
        "reservation": reservation,
        "whatsapp_url": f"https://wa.me/{WHATSAPP_NUMBER}?text={wa_msg}",
    }

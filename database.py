"""SQLite database layer with SQLite-compatible additive migrations, dining sessions, and revocable auth."""

import os
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Set

from security import hash_password, normalize_phone

DB_PATH = Path(
    os.getenv("MAISON_DB_PATH", str(Path(__file__).resolve().parent / "maison_bistro.db"))
)


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def backup_db(destination) -> Path:
    """Create a consistent online SQLite backup using SQLite's backup API."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = get_connection()
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return destination


def _table_columns(cur: sqlite3.Cursor, table_name: str) -> Set[str]:
    return {row["name"] for row in cur.execute(f"PRAGMA table_info({table_name})").fetchall()}


def _add_column_if_missing(cur: sqlite3.Cursor, table: str, column: str, definition: str) -> None:
    if column not in _table_columns(cur, table):
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    conn = get_connection()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'kitchen')),
            display_name TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS revoked_sessions (
            jti TEXT PRIMARY KEY,
            exp INTEGER NOT NULL,
            revoked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS restaurant_tables (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            label TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 4,
            seating_area TEXT NOT NULL DEFAULT 'Oak Dining Room',
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS dining_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT UNIQUE NOT NULL,
            table_id INTEGER NOT NULL,
            table_slug TEXT NOT NULL,
            table_label TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            closed_at TIMESTAMP,
            FOREIGN KEY (table_id) REFERENCES restaurant_tables(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            subtitle TEXT NOT NULL,
            theme_class TEXT NOT NULL,
            accent_color TEXT NOT NULL,
            description TEXT NOT NULL,
            sort_order INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS menu_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            price REAL NOT NULL,
            price_minor INTEGER NOT NULL DEFAULT 0,
            rating REAL NOT NULL DEFAULT 0.0,
            dietary_tag TEXT DEFAULT '',
            is_veg INTEGER NOT NULL DEFAULT 1,
            allergens TEXT DEFAULT '',
            is_available INTEGER NOT NULL DEFAULT 1,
            model_type TEXT NOT NULL,
            image_url TEXT NOT NULL DEFAULT '/static/images/pasta.png',
            accent_hex TEXT NOT NULL,
            is_featured INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS cart_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            menu_item_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity >= 1 AND quantity <= 20),
            notes TEXT DEFAULT '',
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(session_id, menu_item_id),
            FOREIGN KEY (menu_item_id) REFERENCES menu_items(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_number TEXT UNIQUE NOT NULL,
            idempotency_key TEXT,
            session_id TEXT NOT NULL,
            table_id INTEGER,
            table_number TEXT NOT NULL DEFAULT 'Table 14',
            subtotal REAL NOT NULL,
            tax REAL NOT NULL,
            tip_percent REAL NOT NULL,
            tip_amount REAL NOT NULL,
            total REAL NOT NULL,
            subtotal_minor INTEGER NOT NULL DEFAULT 0,
            tax_minor INTEGER NOT NULL DEFAULT 0,
            tip_minor INTEGER NOT NULL DEFAULT 0,
            total_minor INTEGER NOT NULL DEFAULT 0,
            payment_status TEXT NOT NULL DEFAULT 'PAY_AT_TABLE',
            status TEXT NOT NULL DEFAULT 'PENDING',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (table_id) REFERENCES restaurant_tables(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            menu_item_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            unit_price REAL NOT NULL,
            unit_price_minor INTEGER NOT NULL DEFAULT 0,
            quantity INTEGER NOT NULL CHECK(quantity >= 1),
            notes TEXT DEFAULT '',
            FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            transaction_ref TEXT UNIQUE NOT NULL,
            provider TEXT NOT NULL DEFAULT 'pay_at_table',
            amount_minor INTEGER NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            status TEXT NOT NULL DEFAULT 'PENDING',
            raw_reference TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP,
            FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guest_name TEXT NOT NULL,
            guest_phone TEXT NOT NULL DEFAULT '',
            guest_phone_normalized TEXT NOT NULL DEFAULT '',
            party_size INTEGER NOT NULL CHECK(party_size >= 1 AND party_size <= 16),
            reservation_date TEXT NOT NULL,
            reservation_time TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 90,
            table_id INTEGER,
            seating_preference TEXT DEFAULT 'Oak Dining Room',
            special_requests TEXT DEFAULT '',
            confirmation_code TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL DEFAULT 'CONFIRMED',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (table_id) REFERENCES restaurant_tables(id) ON DELETE SET NULL
        );
        """
    )

    # SQLite-compatible additive migrations (NEVER uses UNIQUE or non-constant DEFAULT in ALTER TABLE)
    _add_column_if_missing(cur, "menu_items", "price_minor", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(cur, "menu_items", "is_veg", "INTEGER NOT NULL DEFAULT 1")
    _add_column_if_missing(cur, "menu_items", "allergens", "TEXT DEFAULT ''")
    _add_column_if_missing(cur, "menu_items", "is_available", "INTEGER NOT NULL DEFAULT 1")
    _add_column_if_missing(cur, "menu_items", "image_url", "TEXT NOT NULL DEFAULT '/static/images/pasta.png'")

    _add_column_if_missing(cur, "orders", "idempotency_key", "TEXT")
    _add_column_if_missing(cur, "orders", "table_id", "INTEGER")
    _add_column_if_missing(cur, "orders", "subtotal_minor", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(cur, "orders", "tax_minor", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(cur, "orders", "tip_minor", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(cur, "orders", "total_minor", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(cur, "orders", "payment_status", "TEXT NOT NULL DEFAULT 'PAY_AT_TABLE'")
    _add_column_if_missing(cur, "orders", "updated_at", "TIMESTAMP")

    _add_column_if_missing(cur, "order_items", "unit_price_minor", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(cur, "order_items", "notes", "TEXT DEFAULT ''")

    _add_column_if_missing(cur, "payments", "updated_at", "TIMESTAMP")

    _add_column_if_missing(cur, "reservations", "guest_phone", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing(cur, "reservations", "guest_phone_normalized", "TEXT NOT NULL DEFAULT ''")
    _add_column_if_missing(cur, "reservations", "duration_minutes", "INTEGER NOT NULL DEFAULT 90")
    _add_column_if_missing(cur, "reservations", "table_id", "INTEGER")
    _add_column_if_missing(cur, "reservations", "status", "TEXT NOT NULL DEFAULT 'CONFIRMED'")

    # Backfill integer minor units & timestamps for legacy rows (preserves all existing records)
    cur.execute(
        "UPDATE menu_items SET price_minor = CAST(ROUND(price * 100) AS INTEGER) WHERE price_minor = 0 AND price > 0"
    )
    cur.execute(
        """
        UPDATE orders
        SET subtotal_minor = CAST(ROUND(subtotal * 100) AS INTEGER),
            tax_minor = CAST(ROUND(tax * 100) AS INTEGER),
            tip_minor = CAST(ROUND(tip_amount * 100) AS INTEGER),
            total_minor = CAST(ROUND(total * 100) AS INTEGER)
        WHERE total_minor = 0 AND total > 0
        """
    )
    cur.execute("UPDATE orders SET updated_at = created_at WHERE updated_at IS NULL")
    cur.execute(
        "UPDATE order_items SET unit_price_minor = CAST(ROUND(unit_price * 100) AS INTEGER) WHERE unit_price_minor = 0 AND unit_price > 0"
    )

    # Backfill normalized phones on legacy reservations
    legacy_res = cur.execute(
        "SELECT id, guest_phone FROM reservations WHERE guest_phone_normalized = '' AND guest_phone != ''"
    ).fetchall()
    for r in legacy_res:
        cur.execute(
            "UPDATE reservations SET guest_phone_normalized = ? WHERE id = ?",
            (normalize_phone(r["guest_phone"]), r["id"]),
        )

    # Performance & integrity indexes (including session-scoped idempotency uniqueness)
    cur.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_cart_session ON cart_items(session_id);
        CREATE INDEX IF NOT EXISTS idx_orders_session_created ON orders(session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_session_idem
            ON orders(session_id, idempotency_key)
            WHERE idempotency_key IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_reservations_slot ON reservations(reservation_date, reservation_time, status);
        CREATE INDEX IF NOT EXISTS idx_reservations_phone ON reservations(guest_phone_normalized, reservation_date);
        CREATE INDEX IF NOT EXISTS idx_menu_category ON menu_items(category_id, is_available);
        CREATE INDEX IF NOT EXISTS idx_dining_sessions_table ON dining_sessions(table_slug, is_active);
        """
    )

    # Seed restaurant tables if empty
    if cur.execute("SELECT COUNT(*) FROM restaurant_tables").fetchone()[0] == 0:
        cur.executemany(
            "INSERT INTO restaurant_tables (slug, label, capacity, seating_area) VALUES (?, ?, ?, ?)",
            [
                ("table-1", "Table 1", 2, "Oak Dining Room"),
                ("table-4", "Table 4", 4, "Oak Dining Room"),
                ("table-7", "Table 7", 4, "Sunset Terrace"),
                ("table-14", "Table 14", 6, "Oak Dining Room"),
                ("table-20", "Table 20", 8, "Chef's Wood-Fired Counter"),
            ],
        )

    # Seed env-configured staff accounts individually (works even if other users already exist)
    admin_pw = os.getenv("MAISON_ADMIN_PASSWORD", "").strip()
    admin_user = os.getenv("MAISON_ADMIN_USERNAME", "admin").strip().lower()
    if admin_pw and admin_user:
        exists = cur.execute("SELECT id FROM users WHERE username = ?", (admin_user,)).fetchone()
        if not exists:
            cur.execute(
                "INSERT INTO users (username, password_hash, role, display_name) VALUES (?, ?, 'admin', 'Restaurant Manager')",
                (admin_user, hash_password(admin_pw)),
            )

    kitchen_pw = os.getenv("MAISON_KITCHEN_PASSWORD", "").strip()
    kitchen_user = os.getenv("MAISON_KITCHEN_USERNAME", "kitchen").strip().lower()
    if kitchen_pw and kitchen_user:
        exists = cur.execute("SELECT id FROM users WHERE username = ?", (kitchen_user,)).fetchone()
        if not exists:
            cur.execute(
                "INSERT INTO users (username, password_hash, role, display_name) VALUES (?, ?, 'kitchen', 'Head Chef')",
                (kitchen_user, hash_password(kitchen_pw)),
            )

    # Seed menu categories and items ONLY if empty (never wipe existing production records!)
    if cur.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        categories_seed = [
            ("starters", "Starters", "Fresh Herb Slate // Hors d'œuvres", "theme-starters", "#7a9a7e", "Delicate cold and warm plates finished with cold-pressed olive oil, sea salt flakes, and garden herbs.", 1),
            ("wood-fired", "Wood-Fired", "Embers & Hearth // Mains", "theme-wood-fired", "#e06d3b", "Slow-kissed over seasoned oak and cherrywood embers for deep smoky aroma and caramelized edges.", 2),
            ("bakery", "Bakery", "Artisan Flour & Boulangerie", "theme-bakery", "#d4a359", "Stone-milled organic flour, 48-hour wild levain fermentation, and cultured butter.", 3),
            ("desserts", "Desserts", "Dark Cocoa & Pâtisserie", "theme-desserts", "#a85c4f", "Single-origin 72% dark couverture, roasted hazelnuts, and seasonal berries.", 4),
        ]
        cur.executemany(
            "INSERT INTO categories (slug, name, subtitle, theme_class, accent_color, description, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
            categories_seed,
        )

    if cur.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 0:
        cat_map = {row["slug"]: row["id"] for row in cur.execute("SELECT id, slug FROM categories").fetchall()}
        menu_seed = [
            ("starters", "Heirloom Burrata & Basil Oil", "Creamy burrata, charred cherry tomatoes, micro basil, aged balsamic pearls.", 480.00, "Vegetarian", 1, "Dairy", "salad_bowl", "/static/images/burrata.png", "#7a9a7e", 1),
            ("starters", "Hand-Cut Beef Tartare", "Cornichon, shallot, cured egg yolk, smoked aioli, toasted brioche.", 620.00, "Chef's Pick", 0, "Egg, Gluten", "tartare_plate", "/static/images/burrata.png", "#a85c4f", 0),
            ("starters", "Hokkaido Scallop Crudo", "Yuzu kosho vinaigrette, crisp radish, cold-pressed herb oil, sea fennel.", 690.00, "Gluten-Free", 0, "Shellfish", "crudo_plate", "/static/images/seabass.png", "#d4a359", 0),
            ("starters", "Truffle Wild Mushroom Arancini", "Crisp risotto spheres, aged cheese core, black garlic emulsion.", 440.00, "Vegetarian", 1, "Dairy, Gluten", "salad_bowl", "/static/images/burrata.png", "#8c7a5b", 0),
            ("starters", "Charred Leek & Hazelnut Velouté", "Roasted baby leeks, toasted hazelnuts, chive oil.", 390.00, "Vegan", 1, "Tree Nuts", "salad_bowl", "/static/images/burrata.png", "#7a9a7e", 0),
            ("starters", "Whipped Ricotta & Fig Crostini", "Fresh figs, wildflower honey, rosemary sea salt on sourdough.", 460.00, "Vegetarian", 1, "Dairy, Gluten", "sourdough_board", "/static/images/bakery.png", "#c98a42", 0),

            ("wood-fired", "Black Truffle Tagliatelle", "Hand-rolled egg pasta, shaved black truffle, aged cheese crema, herb butter.", 780.00, "Signature", 1, "Dairy, Egg, Gluten", "pasta_bowl", "/static/images/pasta.png", "#d4a359", 1),
            ("wood-fired", "Ember-Roasted Sea Bass", "Crispy skin sea bass, fennel pollen, charred lemon, saffron beurre blanc.", 940.00, "Gluten-Free", 0, "Fish, Dairy", "hearth_plate", "/static/images/seabass.png", "#e06d3b", 0),
            ("wood-fired", "Oak-Fired Duck Breast", "Spiced cherry glaze, smoked parsnip purée, crispy sage leaves.", 990.00, "Chef's Pick", 0, "", "steak_plate", "/static/images/seabass.png", "#c44d34", 0),
            ("wood-fired", "Roasted Garlic & Herb Ribeye", "Dry-aged ribeye, herb jus, blistered vine tomatoes.", 1350.00, "Gluten-Free", 0, "Dairy", "steak_plate", "/static/images/seabass.png", "#b54832", 0),
            ("wood-fired", "Saffron Lobster Linguine", "Butter-poached lobster, San Marzano confit, sweet basil.", 1220.00, "Signature", 0, "Shellfish, Dairy, Gluten", "pasta_bowl", "/static/images/pasta.png", "#d97b3e", 0),
            ("wood-fired", "Hearth-Charred Cauliflower Steak", "Tahini herb crema, pomegranate seeds, toasted pine nuts.", 620.00, "Vegan", 1, "Sesame, Tree Nuts", "hearth_plate", "/static/images/burrata.png", "#7a9a7e", 0),

            ("bakery", "Country Sourdough & Cultured Butter", "48-hour fermented stone-milled boule served warm with sea-salt butter.", 290.00, "Vegan Option", 1, "Gluten, Dairy", "sourdough_board", "/static/images/bakery.png", "#d4a359", 1),
            ("bakery", "27-Layer Butter Croissant", "Laminated with cultured butter, honeycomb crumb, flaky golden crust.", 220.00, "Fresh Baked", 1, "Gluten, Dairy, Egg", "croissant_plate", "/static/images/bakery.png", "#e2b165", 0),
            ("bakery", "Single-Origin Espresso & Brioche", "Double-shot espresso paired with warm cardamom sugar brioche.", 260.00, "Cafe Pairing", 1, "Gluten, Dairy, Egg", "espresso_cup", "/static/images/espresso.png", "#6b4423", 0),
            ("bakery", "Velvet Flat White & Almond Bostock", "Silky micro-foam espresso with toasted almond frangipane brioche.", 280.00, "Barista Pick", 1, "Gluten, Dairy, Tree Nuts", "espresso_cup", "/static/images/espresso.png", "#8f562b", 0),
            ("bakery", "Pistachio Kouign-Amann", "Caramelized Breton laminated pastry with crushed pistachios.", 240.00, "Fresh Baked", 1, "Gluten, Dairy, Tree Nuts", "croissant_plate", "/static/images/bakery.png", "#c98a42", 0),
            ("bakery", "Rosemary Focaccia & Olive Dip", "Cold-fermented olive oil focaccia with aged balsamic & herb oil.", 310.00, "Vegan", 1, "Gluten", "sourdough_board", "/static/images/bakery.png", "#7a9a7e", 0),

            ("desserts", "72% Dark Cocoa Ganache Tart", "Crisp cocoa sablé, salted caramel core, fresh raspberries.", 390.00, "Signature", 1, "Gluten, Dairy, Egg", "chocolate_tart", "/static/images/tart.png", "#5c3328", 1),
            ("desserts", "Vanilla Bean Mille-Feuille", "Caramelized puff pastry with vanilla bean diplomat cream.", 410.00, "Vegetarian", 1, "Gluten, Dairy, Egg", "pastry_plate", "/static/images/bakery.png", "#d4a359", 0),
            ("desserts", "Roasted Hazelnut Paris-Brest", "Choux crown, praline mousseline, toasted hazelnuts.", 380.00, "Contains Nuts", 1, "Gluten, Dairy, Egg, Tree Nuts", "berry_tart", "/static/images/tart.png", "#a85c4f", 0),
            ("desserts", "Espresso Mascarpone Tiramisu", "Savoiardi soaked in espresso, cocoa dust, mascarpone cream.", 420.00, "House Classic", 1, "Gluten, Dairy, Egg", "chocolate_tart", "/static/images/tart.png", "#6b4423", 0),
            ("desserts", "Burnt Basque Cheesecake", "Caramelized crust, creamy vanilla-bean center, macerated berries.", 395.00, "Gluten-Free", 1, "Dairy, Egg", "berry_tart", "/static/images/tart.png", "#c98a42", 0),
            ("desserts", "Affogato al Caffè & Biscotti", "Gelato drowned in hot ristretto with almond cantucci.", 320.00, "Cafe Classic", 1, "Dairy, Gluten, Tree Nuts", "espresso_cup", "/static/images/espresso.png", "#7a4622", 0),
        ]
        cur.executemany(
            """
            INSERT INTO menu_items (
                category_id, name, description, price, price_minor, rating,
                dietary_tag, is_veg, allergens, is_available,
                model_type, image_url, accent_hex, is_featured
            )
            VALUES (?, ?, ?, ?, ?, 0.0, ?, ?, ?, 1, ?, ?, ?, ?)
            """,
            [
                (
                    cat_map[cat], name, desc, price, int(round(price * 100)),
                    tag, is_veg, allergens, model, image, accent, featured,
                )
                for (cat, name, desc, price, tag, is_veg, allergens, model, image, accent, featured) in menu_seed
            ],
        )

    conn.commit()
    conn.close()


def dict_from_row(row: sqlite3.Row) -> Dict[str, Any]:
    return dict(row) if row is not None else {}


def list_from_rows(rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]

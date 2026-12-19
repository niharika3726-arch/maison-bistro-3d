import sqlite3
from pathlib import Path
from typing import Any, Dict, List

DB_PATH = Path(__file__).resolve().parent / "maison_bistro.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    conn = get_connection()
    cur = conn.cursor()

    cur.executescript(
        """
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
            rating REAL NOT NULL DEFAULT 4.9,
            dietary_tag TEXT DEFAULT '',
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
            quantity INTEGER NOT NULL DEFAULT 1,
            notes TEXT DEFAULT '',
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(session_id, menu_item_id),
            FOREIGN KEY (menu_item_id) REFERENCES menu_items(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_number TEXT UNIQUE NOT NULL,
            session_id TEXT NOT NULL,
            table_number TEXT NOT NULL DEFAULT 'Table 14',
            subtotal REAL NOT NULL,
            tax REAL NOT NULL,
            tip_percent REAL NOT NULL,
            tip_amount REAL NOT NULL,
            total REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'CONFIRMED',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            menu_item_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            unit_price REAL NOT NULL,
            quantity INTEGER NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS reservations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guest_name TEXT NOT NULL,
            guest_phone TEXT NOT NULL DEFAULT '',
            party_size INTEGER NOT NULL,
            reservation_date TEXT NOT NULL,
            reservation_time TEXT NOT NULL,
            seating_preference TEXT DEFAULT 'Oak Dining Room',
            special_requests TEXT DEFAULT '',
            confirmation_code TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    # Ensure image_url column exists if upgrading an older DB
    cols = [r["name"] for r in cur.execute("PRAGMA table_info(menu_items)").fetchall()]
    if "image_url" not in cols:
        cur.execute("ALTER TABLE menu_items ADD COLUMN image_url TEXT NOT NULL DEFAULT '/static/images/pasta.png'")

    existing_items = cur.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0]
    if existing_items < 24:
        cur.execute("DELETE FROM cart_items")
        cur.execute("DELETE FROM menu_items")
        cur.execute("DELETE FROM categories")

        categories_seed = [
            (
                "starters",
                "Starters",
                "Fresh Herb Slate // Hors d'œuvres",
                "theme-starters",
                "#7a9a7e",
                "Delicate cold and warm plates finished with cold-pressed olive oil, sea salt flakes, and garden herbs.",
                1,
            ),
            (
                "wood-fired",
                "Wood-Fired",
                "Embers & Hearth // Mains",
                "theme-wood-fired",
                "#e06d3b",
                "Slow-kissed over seasoned oak and cherrywood embers for deep smoky aroma and caramelized edges.",
                2,
            ),
            (
                "bakery",
                "Bakery",
                "Artisan Flour & Boulangerie",
                "theme-bakery",
                "#d4a359",
                "Stone-milled organic flour, 48-hour wild levain fermentation, and cultured Normandy butter.",
                3,
            ),
            (
                "desserts",
                "Desserts",
                "Dark Cocoa & Pâtisserie",
                "theme-desserts",
                "#a85c4f",
                "Single-origin 72% dark couverture, roasted hazelnuts, and jewel-toned seasonal berries.",
                4,
            ),
        ]
        cur.executemany(
            """
            INSERT INTO categories (slug, name, subtitle, theme_class, accent_color, description, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            categories_seed,
        )

        cat_map = {
            row["slug"]: row["id"]
            for row in cur.execute("SELECT id, slug FROM categories").fetchall()
        }

        menu_seed = [
            # Starters (6 dishes)
            (cat_map["starters"], "Heirloom Burrata & Basil Oil", "Creamy Pugliese burrata, charred cherry tomatoes, micro basil, aged balsamic pearls.", 16.50, 4.9, "Vegetarian", "salad_bowl", "/static/images/burrata.png", "#7a9a7e", 1),
            (cat_map["starters"], "Hand-Cut Beef Tartare", "Cornichon, shallot, cured egg yolk, smoked bone-marrow aioli, toasted brioche.", 19.00, 4.8, "Chef's Pick", "tartare_plate", "/static/images/burrata.png", "#a85c4f", 0),
            (cat_map["starters"], "Hokkaido Scallop Crudo", "Yuzu kosho vinaigrette, crisp radish, cold-pressed herb oil, sea fennel.", 21.00, 4.9, "Gluten-Free", "crudo_plate", "/static/images/seabass.png", "#d4a359", 0),
            (cat_map["starters"], "Truffle Wild Mushroom Arancini", "Crisp risotto spheres, aged Comté core, black garlic emulsion.", 15.00, 4.8, "Vegetarian", "salad_bowl", "/static/images/burrata.png", "#8c7a5b", 0),
            (cat_map["starters"], "Charred Leek & Hazelnut Velouté", "Roasted baby leeks, toasted Piedmont hazelnuts, chive oil.", 14.00, 4.7, "Vegan", "salad_bowl", "/static/images/burrata.png", "#7a9a7e", 0),
            (cat_map["starters"], "Whipped Ricotta & Fig Crostini", "Black mission figs, wildflower honey, rosemary sea salt on sourdough.", 15.50, 4.9, "Vegetarian", "sourdough_board", "/static/images/bakery.png", "#c98a42", 0),

            # Wood-Fired (6 dishes)
            (cat_map["wood-fired"], "Périgord Truffle Tagliatelle", "Hand-rolled egg pasta, shaved black truffle, Parmigiano crema, charred herb butter.", 28.00, 5.0, "Signature", "pasta_bowl", "/static/images/pasta.png", "#d4a359", 1),
            (cat_map["wood-fired"], "Ember-Roasted Sea Bass", "Crispy skin wild bass, fennel pollen, charred lemon, saffron beurre blanc.", 34.00, 4.9, "Gluten-Free", "hearth_plate", "/static/images/seabass.png", "#e06d3b", 0),
            (cat_map["wood-fired"], "Oak-Fired Duck Breast", "Spiced cherry glaze, smoked parsnip purée, crispy sage leaves.", 36.00, 4.8, "Chef's Pick", "steak_plate", "/static/images/seabass.png", "#c44d34", 0),
            (cat_map["wood-fired"], "Roasted Garlic & Herb Ribeye", "35-day dry-aged ribeye, bone marrow jus, blistered vine tomatoes.", 46.00, 4.9, "Gluten-Free", "steak_plate", "/static/images/seabass.png", "#b54832", 0),
            (cat_map["wood-fired"], "Saffron Lobster Linguine", "Butter-poached Maine lobster, San Marzano confit, sweet basil.", 39.00, 5.0, "Signature", "pasta_bowl", "/static/images/pasta.png", "#d97b3e", 0),
            (cat_map["wood-fired"], "Hearth-Charred Cauliflower Steak", "Tahini herb crema, pomegranate jewel seeds, toasted pine nuts.", 24.00, 4.8, "Vegan", "hearth_plate", "/static/images/burrata.png", "#7a9a7e", 0),

            # Bakery & Cafe (6 dishes)
            (cat_map["bakery"], "Country Sourdough & Cultured Butter", "48-hour fermented stone-milled boule served warm with whipped sea-salt butter.", 9.50, 4.9, "Vegan Option", "sourdough_board", "/static/images/bakery.png", "#d4a359", 1),
            (cat_map["bakery"], "27-Layer Butter Croissant", "Laminated with French AOP butter, honeycomb crumb, flaky golden crust.", 6.50, 4.9, "Fresh Baked", "croissant_plate", "/static/images/bakery.png", "#e2b165", 0),
            (cat_map["bakery"], "Single-Origin Espresso & Brioche", "Double-shot velvety espresso paired with warm cardamom sugar brioche.", 8.50, 4.8, "Cafe Pairing", "espresso_cup", "/static/images/espresso.png", "#6b4423", 0),
            (cat_map["bakery"], "Velvet Flat White & Almond Bostock", "Silky micro-foam espresso with toasted almond frangipane brioche.", 9.00, 4.9, "Barista Pick", "espresso_cup", "/static/images/espresso.png", "#8f562b", 0),
            (cat_map["bakery"], "Pistachio & Rosewater Kouign-Amann", "Caramelized Breton laminated pastry with crushed Bronte pistachios.", 7.50, 4.9, "Fresh Baked", "croissant_plate", "/static/images/bakery.png", "#c98a42", 0),
            (cat_map["bakery"], "Rosemary Focaccia & Olive Dip", "Cold-fermented olive oil focaccia with aged balsamic & herb oil.", 10.00, 4.8, "Vegan", "sourdough_board", "/static/images/bakery.png", "#7a9a7e", 0),

            # Desserts (6 dishes)
            (cat_map["desserts"], "72% Dark Cocoa Ganache Tart", "Crisp cocoa sablé, salted caramel core, fresh raspberries, gold leaf.", 13.50, 5.0, "Signature", "chocolate_tart", "/static/images/tart.png", "#5c3328", 1),
            (cat_map["desserts"], "Tahitian Vanilla Mille-Feuille", "Caramelized puff pastry, Madagascar vanilla bean diplomat cream.", 14.00, 4.9, "Vegetarian", "pastry_plate", "/static/images/bakery.png", "#d4a359", 0),
            (cat_map["desserts"], "Roasted Hazelnut Paris-Brest", "Choux crown, praline mousseline, toasted Piedmont hazelnuts.", 13.00, 4.8, "Nut-Rich", "berry_tart", "/static/images/tart.png", "#a85c4f", 0),
            (cat_map["desserts"], "Espresso Mascarpone Tiramisu", "Savoiardi soaked in single-origin espresso, cocoa dust, marsala zabaglione.", 14.50, 4.9, "House Classic", "chocolate_tart", "/static/images/tart.png", "#6b4423", 0),
            (cat_map["desserts"], "Burnt Basque Cheesecake", "Caramelized crust, molten vanilla-bean center, macerated berries.", 13.50, 4.9, "Gluten-Free", "berry_tart", "/static/images/tart.png", "#c98a42", 0),
            (cat_map["desserts"], "Affogato al Caffè & Biscotti", "Fior di latte gelato drowned in hot ristretto with almond cantucci.", 11.50, 4.8, "Cafe Classic", "espresso_cup", "/static/images/espresso.png", "#7a4622", 0),
        ]
        cur.executemany(
            """
            INSERT INTO menu_items (
                category_id, name, description, price, rating,
                dietary_tag, model_type, image_url, accent_hex, is_featured
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            menu_seed,
        )

    res_cols = [r["name"] for r in cur.execute("PRAGMA table_info(reservations)").fetchall()]
    if "guest_phone" not in res_cols:
        cur.execute("ALTER TABLE reservations ADD COLUMN guest_phone TEXT NOT NULL DEFAULT ''")

    conn.commit()
    conn.close()


def dict_from_row(row: sqlite3.Row) -> Dict[str, Any]:
    return dict(row) if row is not None else {}


def list_from_rows(rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]

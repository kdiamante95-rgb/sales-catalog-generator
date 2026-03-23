import os
import sqlite3
import threading
from datetime import datetime, timezone


_DB_LOCK = threading.Lock()


def initialize_catalog_storage(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                codice TEXT PRIMARY KEY,
                nome TEXT NOT NULL,
                descr TEXT NOT NULL,
                url_img TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                parent INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS product_categories (
                codice TEXT NOT NULL,
                category_id INTEGER NOT NULL,
                PRIMARY KEY (codice, category_id)
            );

            CREATE TABLE IF NOT EXISTS product_prices (
                codice TEXT NOT NULL,
                listino_key TEXT NOT NULL,
                price REAL,
                PRIMARY KEY (codice, listino_key)
            );

            CREATE TABLE IF NOT EXISTS sync_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        conn.commit()


def replace_catalog(db_path, products, category_hierarchy):
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    categories = _flatten_categories(category_hierarchy)

    with _DB_LOCK, _connect(db_path) as conn:
        conn.execute("DELETE FROM product_prices")
        conn.execute("DELETE FROM product_categories")
        conn.execute("DELETE FROM products")
        conn.execute("DELETE FROM categories")

        conn.executemany(
            """
            INSERT INTO products (codice, nome, descr, url_img, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    product.get("codice", ""),
                    product.get("nome", ""),
                    product.get("descr", ""),
                    product.get("url_img", ""),
                    updated_at,
                )
                for product in products
                if product.get("codice")
            ],
        )

        if categories:
            conn.executemany(
                """
                INSERT INTO categories (id, name, parent)
                VALUES (?, ?, ?)
                """,
                [(category["id"], category["name"], category["parent"]) for category in categories],
            )

        product_categories = []
        product_prices = []
        for product in products:
            code = product.get("codice")
            if not code:
                continue

            for category_id in product.get("category_ids", []):
                product_categories.append((code, int(category_id)))

            for listino_key, price in (product.get("prices") or {}).items():
                product_prices.append((code, listino_key, price))

        if product_categories:
            conn.executemany(
                """
                INSERT INTO product_categories (codice, category_id)
                VALUES (?, ?)
                """,
                product_categories,
            )

        if product_prices:
            conn.executemany(
                """
                INSERT INTO product_prices (codice, listino_key, price)
                VALUES (?, ?, ?)
                """,
                product_prices,
            )

        conn.execute(
            """
            INSERT INTO sync_state (key, value)
            VALUES ('last_full_sync', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (updated_at,),
        )
        conn.commit()


def get_sync_info(db_path):
    with _DB_LOCK, _connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM sync_state WHERE key = 'last_full_sync'"
        ).fetchone()
        count_row = conn.execute("SELECT COUNT(*) AS total FROM products").fetchone()

    return {
        "last_full_sync": row["value"] if row else None,
        "product_count": count_row["total"] if count_row else 0,
    }


def list_all_catalog_data(db_path):
    with _DB_LOCK, _connect(db_path) as conn:
        product_rows = conn.execute(
            """
            SELECT codice, nome, descr, url_img
            FROM products
            ORDER BY nome COLLATE NOCASE
            """
        ).fetchall()
        category_rows = conn.execute(
            """
            SELECT id, name, parent
            FROM categories
            ORDER BY name COLLATE NOCASE
            """
        ).fetchall()
        product_category_rows = conn.execute(
            "SELECT codice, category_id FROM product_categories"
        ).fetchall()
        price_rows = conn.execute(
            "SELECT codice, listino_key, price FROM product_prices"
        ).fetchall()

    return _assemble_catalog(product_rows, category_rows, product_category_rows, price_rows)


def get_products_by_codes(db_path, codes):
    unique_codes = [code for code in dict.fromkeys(code for code in codes if code)]
    if not unique_codes:
        return []

    placeholders = ",".join("?" for _ in unique_codes)
    with _DB_LOCK, _connect(db_path) as conn:
        product_rows = conn.execute(
            f"""
            SELECT codice, nome, descr, url_img
            FROM products
            WHERE codice IN ({placeholders})
            """,
            tuple(unique_codes),
        ).fetchall()
        product_category_rows = conn.execute(
            f"SELECT codice, category_id FROM product_categories WHERE codice IN ({placeholders})",
            tuple(unique_codes),
        ).fetchall()
        price_rows = conn.execute(
            f"SELECT codice, listino_key, price FROM product_prices WHERE codice IN ({placeholders})",
            tuple(unique_codes),
        ).fetchall()

    products_by_code = {
        row["codice"]: {
            "nome": row["nome"],
            "descr": row["descr"],
            "url_img": row["url_img"],
            "codice": row["codice"],
            "category_ids": [],
            "prices": {},
            "selected_listino": None,
            "custom_price": None,
        }
        for row in product_rows
    }

    for row in product_category_rows:
        product = products_by_code.get(row["codice"])
        if product is not None:
            product["category_ids"].append(row["category_id"])

    for row in price_rows:
        product = products_by_code.get(row["codice"])
        if product is not None:
            product["prices"][row["listino_key"]] = row["price"]

    return [products_by_code[code] for code in unique_codes if code in products_by_code]


def _assemble_catalog(product_rows, category_rows, product_category_rows, price_rows):
    products_by_code = {
        row["codice"]: {
            "nome": row["nome"],
            "descr": row["descr"],
            "url_img": row["url_img"],
            "codice": row["codice"],
            "category_ids": [],
            "prices": {},
            "selected_listino": None,
            "custom_price": None,
        }
        for row in product_rows
    }

    for row in product_category_rows:
        product = products_by_code.get(row["codice"])
        if product is not None:
            product["category_ids"].append(row["category_id"])

    for row in price_rows:
        product = products_by_code.get(row["codice"])
        if product is not None:
            product["prices"][row["listino_key"]] = row["price"]

    categories = {
        row["id"]: {"id": row["id"], "name": row["name"], "parent": row["parent"], "children": []}
        for row in category_rows
    }
    hierarchy = {}
    for category in categories.values():
        if category["parent"] == 0 or category["parent"] not in categories:
            hierarchy[category["id"]] = category
        else:
            categories[category["parent"]]["children"].append(category)

    return list(products_by_code.values()), hierarchy


def _flatten_categories(category_hierarchy):
    flattened = []

    def visit(node):
        flattened.append({"id": node["id"], "name": node["name"], "parent": node["parent"]})
        for child in node.get("children", []):
            visit(child)

    for category in category_hierarchy.values():
        visit(category)

    return flattened


def _connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn
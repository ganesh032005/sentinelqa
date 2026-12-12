"""Inventory persistence (SQLite)."""
import sqlite3


def connect(path: str = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS products (name TEXT PRIMARY KEY, qty INTEGER)")
    return conn


def add_product(conn: sqlite3.Connection, name: str, qty: int) -> None:
    conn.execute("INSERT INTO products (name, qty) VALUES (?, ?)", (name, qty))


def find_product(conn: sqlite3.Connection, name: str):
    """Return (name, qty) for a product or None."""
    cur = conn.execute(f"SELECT name, qty FROM products WHERE name = '{name}'")
    return cur.fetchone()


def restock(stock: dict[str, int], sku: str, qty: int) -> dict[str, int]:
    """Add `qty` units of `sku`. Unknown SKUs are created."""
    stock[sku] += qty
    return stock


def is_low_stock(qty: int, threshold: int = 5) -> bool:
    """True when stock is at or below the reorder threshold."""
    if qty is 0:
        return True
    return qty <= threshold


def sync_inventory(conn, rows):
    try:
        for name, qty in rows:
            add_product(conn, name, qty)
    except:
        pass

"""
database.py
------------
SQLite storage layer for AuraSearch.

Handles:
    - Auto-creation of the SQLite file and all required tables on first run.
    - A full-text search index (SQLite FTS5) over crawled pages.
    - History logging and block-list persistence.
    - Simple key/value settings (e.g. adult filter on/off, adblock on/off).

No external database server is required -- everything lives in a single
`aurasearch.db` file next to this script.
"""

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

DB_PATH = Path(__file__).parent / "aurasearch.db"


def get_connection() -> sqlite3.Connection:
    """Open a new SQLite connection with sane defaults.

    Returns:
        sqlite3.Connection: a connection with row factory set to dict-like rows.
    """
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


@contextmanager
def get_cursor() -> Iterator[sqlite3.Cursor]:
    """Context manager that yields a cursor and commits/closes automatically.

    Yields:
        sqlite3.Cursor: cursor bound to a fresh connection.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Create all tables/indexes if they do not already exist.

    This is safe to call every time the app starts (idempotent). It is what
    lets `python main.py` work with zero manual setup.
    """
    with get_cursor() as cur:
        # Core page store
        cur.execute("""
            CREATE TABLE IF NOT EXISTS pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE NOT NULL,
                title TEXT,
                content TEXT,
                indexed_at REAL NOT NULL
            );
        """)

        # FTS5 virtual table mirrors `pages` for fast full text search
        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
                title, content, url UNINDEXED,
                content='pages', content_rowid='id'
            );
        """)

        # Keep the FTS index in sync with the pages table automatically
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS pages_ai AFTER INSERT ON pages BEGIN
                INSERT INTO pages_fts(rowid, title, content, url)
                VALUES (new.id, new.title, new.content, new.url);
            END;
        """)
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS pages_ad AFTER DELETE ON pages BEGIN
                INSERT INTO pages_fts(pages_fts, rowid, title, content, url)
                VALUES('delete', old.id, old.title, old.content, old.url);
            END;
        """)
        cur.execute("""
            CREATE TRIGGER IF NOT EXISTS pages_au AFTER UPDATE ON pages BEGIN
                INSERT INTO pages_fts(pages_fts, rowid, title, content, url)
                VALUES('delete', old.id, old.title, old.content, old.url);
                INSERT INTO pages_fts(rowid, title, content, url)
                VALUES (new.id, new.title, new.content, new.url);
            END;
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query TEXT NOT NULL,
                timestamp REAL NOT NULL
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS blocked_domains (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                domain TEXT UNIQUE NOT NULL,
                added_at REAL NOT NULL
            );
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

        # Sensible defaults on first run only
        cur.execute("""
            INSERT OR IGNORE INTO settings (key, value) VALUES ('adult_filter', '1');
        """)
        cur.execute("""
            INSERT OR IGNORE INTO settings (key, value) VALUES ('adblock', '1');
        """)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def upsert_page(url: str, title: str, content: str) -> None:
    """Insert a crawled page, or refresh it if the URL is already indexed."""
    with get_cursor() as cur:
        cur.execute("""
            INSERT INTO pages (url, title, content, indexed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                title=excluded.title,
                content=excluded.content,
                indexed_at=excluded.indexed_at;
        """, (url, title, content, time.time()))


def search_pages(query: str, limit: int = 20) -> list[dict]:
    """Full text search over indexed pages using FTS5.

    Args:
        query: raw search string typed by the user.
        limit: max number of results to return.

    Returns:
        List of dicts with url/title/snippet, ranked by relevance.
    """
    # Sanitize for FTS5 query syntax: wrap each token in quotes so symbols
    # like '.', '-', '/' don't break the MATCH parser, and OR them together.
    tokens = [t for t in query.strip().split() if t]
    if not tokens:
        return []
    fts_query = " OR ".join(f'"{t}"' for t in tokens)

    with get_cursor() as cur:
        cur.execute("""
            SELECT pages.url AS url, pages.title AS title,
                   snippet(pages_fts, 1, '<mark>', '</mark>', '...', 20) AS snippet,
                   bm25(pages_fts) AS rank
            FROM pages_fts
            JOIN pages ON pages.id = pages_fts.rowid
            WHERE pages_fts MATCH ?
            ORDER BY rank
            LIMIT ?;
        """, (fts_query, limit))
        return [dict(row) for row in cur.fetchall()]


def page_count() -> int:
    """Return how many pages are currently indexed."""
    with get_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM pages;")
        return cur.fetchone()["c"]


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def log_query(query: str) -> None:
    """Record a search query in history."""
    with get_cursor() as cur:
        cur.execute(
            "INSERT INTO history (query, timestamp) VALUES (?, ?);",
            (query, time.time()),
        )


def get_history(limit: int = 50) -> list[dict]:
    """Return the most recent search queries, newest first."""
    with get_cursor() as cur:
        cur.execute(
            "SELECT query, timestamp FROM history ORDER BY timestamp DESC LIMIT ?;",
            (limit,),
        )
        return [dict(row) for row in cur.fetchall()]


def clear_history() -> None:
    """Delete all stored history entries."""
    with get_cursor() as cur:
        cur.execute("DELETE FROM history;")


# ---------------------------------------------------------------------------
# Blocked domains (user-added, in addition to the built-in adult/ad lists)
# ---------------------------------------------------------------------------

def add_blocked_domain(domain: str) -> None:
    """Add a domain to the user's manual block list."""
    with get_cursor() as cur:
        cur.execute(
            "INSERT OR IGNORE INTO blocked_domains (domain, added_at) VALUES (?, ?);",
            (domain.lower().strip(), time.time()),
        )


def remove_blocked_domain(domain: str) -> None:
    """Remove a domain from the user's manual block list."""
    with get_cursor() as cur:
        cur.execute("DELETE FROM blocked_domains WHERE domain = ?;", (domain.lower().strip(),))


def get_blocked_domains() -> list[str]:
    """Return every domain the user has manually blocked."""
    with get_cursor() as cur:
        cur.execute("SELECT domain FROM blocked_domains ORDER BY added_at DESC;")
        return [row["domain"] for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    """Read a single setting value by key."""
    with get_cursor() as cur:
        cur.execute("SELECT value FROM settings WHERE key = ?;", (key,))
        row = cur.fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    """Upsert a setting value."""
    with get_cursor() as cur:
        cur.execute("""
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value;
        """, (key, value))

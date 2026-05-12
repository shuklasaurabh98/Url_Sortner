"""Simple URL shortener built with Flask.

Storage backend:
    - MySQL (recommended for use with MySQL Workbench) if you fill in the
      MYSQL_* constants below.
    - SQLite (file `urls.db`) is used automatically as a fallback if
      `MYSQL_USER` is left blank.

Run locally:
    pip install -r requirements.txt
    python app.py

Then open http://127.0.0.1:5000 in your browser.
"""

from __future__ import annotations

import secrets
import sqlite3
import string
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)

# ---------------------------------------------------------------------------
# Database configuration
# ---------------------------------------------------------------------------
# To use MySQL (the same server your MySQL Workbench is connected to), fill
# in MYSQL_USER and MYSQL_PASSWORD below. The app will create the database
# and table automatically on first run.
#
# Leave MYSQL_USER blank ("") to keep using the local SQLite file.

MYSQL_HOST = "localhost"
MYSQL_PORT = 3306
MYSQL_USER = ""          # e.g. "root"
MYSQL_PASSWORD = ""      # your MySQL password
MYSQL_DATABASE = "url_shortener"

USE_MYSQL = bool(MYSQL_USER)

BASE_DIR = Path(__file__).resolve().parent
SQLITE_PATH = BASE_DIR / "urls.db"

# The hostname baked into the short URL stored in the database.
# Change this if you run the app on a different port/host. Existing rows in
# the DB will NOT be rewritten automatically.
BASE_URL = "http://127.0.0.1:5000"

SHORT_CODE_LENGTH = 6
SHORT_CODE_ALPHABET = string.ascii_letters + string.digits


def build_short_url(code: str) -> str:
    """Combine BASE_URL and a slug into the full short URL we store in the DB."""
    return f"{BASE_URL.rstrip('/')}/{code}"

app = Flask(__name__)
# Used by Flask's `flash` helper. Fine for a local dev app; rotate before deploying.
app.secret_key = "dev-secret-change-me"


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
# We support two backends behind a tiny abstraction so the route code can stay
# identical. The differences we paper over:
#
#   * SQL placeholder: sqlite3 uses "?", PyMySQL uses "%s".
#   * Cursor style:    sqlite3 connections have .execute(); PyMySQL needs an
#                      explicit cursor.
#   * Row access:      both backends return dict-like rows (sqlite3.Row and
#                      pymysql.cursors.DictCursor), so templates work as-is.


def _connect_mysql():
    import pymysql
    from pymysql.cursors import DictCursor

    return pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DATABASE,
        cursorclass=DictCursor,
        autocommit=False,
        charset="utf8mb4",
    )


def get_db():
    """Return a per-request DB connection (MySQL or SQLite)."""
    if "db" not in g:
        if USE_MYSQL:
            g.db = _connect_mysql()
        else:
            conn = sqlite3.connect(SQLITE_PATH)
            conn.row_factory = sqlite3.Row
            g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(exception: BaseException | None = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def query(db, sql: str, params: tuple = (), *, fetch: str | None = None):
    """Run a SQL statement against either backend.

    `sql` is written with sqlite-style `?` placeholders; they're rewritten to
    `%s` automatically for MySQL.

    `fetch` may be "one", "all", or None (for write statements).
    """
    if USE_MYSQL:
        sql = sql.replace("?", "%s")
        with db.cursor() as cur:
            cur.execute(sql, params)
            if fetch == "one":
                return cur.fetchone()
            if fetch == "all":
                return cur.fetchall()
            return None
    else:
        cur = db.execute(sql, params)
        if fetch == "one":
            return cur.fetchone()
        if fetch == "all":
            return cur.fetchall()
        return None


_EXPECTED_COLUMNS = {"id", "short_url", "long_url", "created_at", "clicks"}


def _verify_mysql_schema(conn) -> None:
    """Make sure an existing `urls` table actually has our expected columns.

    `CREATE TABLE IF NOT EXISTS` is a no-op if a (possibly older / unrelated)
    `urls` table already exists. Catch that case early with a useful error
    instead of crashing later on a SELECT.
    """
    with conn.cursor() as cur:
        cur.execute("SHOW COLUMNS FROM urls")
        rows = cur.fetchall()
    # DictCursor returns {"Field": ...}; default cursor returns tuples.
    actual = {row["Field"] if isinstance(row, dict) else row[0] for row in rows}
    missing = _EXPECTED_COLUMNS - actual
    if missing:
        raise RuntimeError(
            "An existing `urls` table in MySQL schema "
            f"`{MYSQL_DATABASE}` is missing expected columns: "
            f"{sorted(missing)}.\n"
            f"Found columns: {sorted(actual)}.\n\n"
            "It looks like a different `urls` table already existed in "
            "this database. To fix, run these statements in MySQL Workbench "
            "(this DELETES the existing table's data):\n"
            f"    USE {MYSQL_DATABASE};\n"
            "    DROP TABLE urls;\n"
            "Then restart this app and a correct table will be created."
        )


def _verify_sqlite_schema(conn: sqlite3.Connection) -> None:
    """Same idea as `_verify_mysql_schema` but for the SQLite file."""
    rows = conn.execute("PRAGMA table_info(urls)").fetchall()
    actual = {row[1] for row in rows}
    missing = _EXPECTED_COLUMNS - actual
    if missing:
        raise RuntimeError(
            f"`urls` table in `{SQLITE_PATH.name}` is missing expected "
            f"columns: {sorted(missing)}. Found: {sorted(actual)}.\n"
            f"Delete the file and restart the app:\n"
            f"    rm {SQLITE_PATH}\n"
        )


def init_db() -> None:
    """Create the database (MySQL only) and the urls table if missing."""
    if USE_MYSQL:
        import pymysql

        # First connect WITHOUT a database to create it if needed.
        bootstrap = pymysql.connect(
            host=MYSQL_HOST,
            port=MYSQL_PORT,
            user=MYSQL_USER,
            password=MYSQL_PASSWORD,
            charset="utf8mb4",
        )
        try:
            with bootstrap.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{MYSQL_DATABASE}` "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            bootstrap.commit()
        finally:
            bootstrap.close()

        conn = _connect_mysql()
        try:
            with conn.cursor() as cur:
                # short_url is VARCHAR(255) because MySQL's UNIQUE index over
                # utf8mb4 caps the indexed key at ~768 chars; 255 is the safe
                # default that always works regardless of MySQL version.
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS urls (
                        id          INT           AUTO_INCREMENT PRIMARY KEY,
                        short_url   VARCHAR(255)  NOT NULL UNIQUE,
                        long_url    VARCHAR(2048) NOT NULL,
                        created_at  VARCHAR(32)   NOT NULL,
                        clicks      INT           NOT NULL DEFAULT 0
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                    """
                )
            conn.commit()
            _verify_mysql_schema(conn)
        finally:
            conn.close()
    else:
        with sqlite3.connect(SQLITE_PATH) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS urls (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    short_url   TEXT    NOT NULL UNIQUE,
                    long_url    TEXT    NOT NULL,
                    created_at  TEXT    NOT NULL,
                    clicks      INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.commit()
            _verify_sqlite_schema(conn)


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

def normalize_url(raw_url: str) -> str | None:
    """Ensure URL has a scheme; return None if it looks invalid."""
    url = raw_url.strip()
    if not url or any(ch.isspace() for ch in url):
        return None
    # Prepend http:// if the user typed something like "example.com"
    if "://" not in url:
        url = "http://" + url
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    # Require a dot in the host or explicit localhost. Avoids accepting junk
    # like "http://hello" which is technically a valid URL but never intended.
    host = parsed.hostname or ""
    if "." not in host and host != "localhost":
        return None
    return url


def generate_short_code(db) -> str:
    """Generate a unique short code (slug), retrying on the rare collision.

    Uniqueness is checked against the full stored `short_url` so that two
    different BASE_URLs could in principle share the same slug — though we
    only ever use one BASE_URL at a time.
    """
    for _ in range(10):
        code = "".join(secrets.choice(SHORT_CODE_ALPHABET) for _ in range(SHORT_CODE_LENGTH))
        existing = query(
            db,
            "SELECT 1 FROM urls WHERE short_url = ?",
            (build_short_url(code),),
            fetch="one",
        )
        if existing is None:
            return code
    raise RuntimeError("Could not generate a unique short code after several attempts.")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/", methods=["GET", "POST"])
def index():
    db = get_db()

    if request.method == "POST":
        long_url = normalize_url(request.form.get("long_url", ""))
        if not long_url:
            flash("Please enter a valid URL (e.g. https://example.com).", "error")
            return redirect(url_for("index"))

        # Reuse an existing short URL if this long URL has been shortened before.
        existing = query(
            db,
            "SELECT short_url FROM urls WHERE long_url = ?",
            (long_url,),
            fetch="one",
        )
        if existing:
            short_url = existing["short_url"]
        else:
            short_url = build_short_url(generate_short_code(db))
            query(
                db,
                "INSERT INTO urls (short_url, long_url, created_at) VALUES (?, ?, ?)",
                (short_url, long_url, datetime.utcnow().isoformat(timespec="seconds")),
            )
            db.commit()

        flash(short_url, "success")
        return redirect(url_for("index"))

    rows = query(
        db,
        "SELECT short_url, long_url, created_at, clicks FROM urls ORDER BY id DESC LIMIT 50",
        fetch="all",
    )
    return render_template("index.html", urls=rows or [])


@app.route("/<string:short_code>")
def follow(short_code: str):
    db = get_db()
    # Look up by the full short URL because that's what's now stored.
    short_url = build_short_url(short_code)
    row = query(
        db,
        "SELECT long_url FROM urls WHERE short_url = ?",
        (short_url,),
        fetch="one",
    )
    if row is None:
        abort(404)
    query(
        db,
        "UPDATE urls SET clicks = clicks + 1 WHERE short_url = ?",
        (short_url,),
    )
    db.commit()
    return redirect(row["long_url"])


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    backend = f"MySQL ({MYSQL_USER}@{MYSQL_HOST}/{MYSQL_DATABASE})" if USE_MYSQL else f"SQLite ({SQLITE_PATH})"
    print(f"[snip] Using storage backend: {backend}")
    init_db()
    app.run(debug=True)

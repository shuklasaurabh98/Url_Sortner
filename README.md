# Snip — Flask URL Shortener

A small, self-contained URL shortener built with Flask. It has a modern web UI,
click tracking, and supports **two storage backends** that you can swap
without changing any of the application code:

- **MySQL** (recommended if you have MySQL Workbench running locally)
- **SQLite** (zero-config fallback, stored in `urls.db` next to the app)

## Features

- Paste a long URL → get a short link instantly
- Recent links list with click counts
- One-click copy to clipboard
- Reuses the same short code if you submit the same URL twice
- Safe URL handling (auto-prefixes `http://`, validates scheme)
- Pretty 404 page for unknown short codes
- Auto-creates the database and table on first run

## Requirements

- Python 3.10 or newer
- (Optional) A local MySQL server — the same one MySQL Workbench connects to

## Setup

```bash
cd url_sortner

python3 -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt
```

## Choose your storage backend

Open `app.py` and find this block near the top:

```python
MYSQL_HOST = "localhost"
MYSQL_PORT = 3306
MYSQL_USER = ""          # e.g. "root"
MYSQL_PASSWORD = ""      # your MySQL password
MYSQL_DATABASE = "url_shortener"
```

### Option A — SQLite (default, no setup)

Leave `MYSQL_USER = ""`. The app will create and use a file called `urls.db`
in the project folder. Nothing else to do.

### Option B — MySQL (via MySQL Workbench's server)

1. Make sure your MySQL server is running. In MySQL Workbench you should be
   able to connect to it (usually `localhost:3306`).
2. Fill in your credentials in `app.py`:

   ```python
   MYSQL_USER = "root"            # whatever you use in Workbench
   MYSQL_PASSWORD = "your-password"
   MYSQL_DATABASE = "url_shortener"   # any name you want
   ```

3. That's it. The app will:
   - Create the database `url_shortener` if it doesn't exist.
   - Create the `urls` table inside it on first run.

You don't need to run any SQL manually. After you start the app and shorten a
link, refresh the **Schemas** panel in MySQL Workbench — you'll see the new
`url_shortener` schema with the `urls` table inside.

#### View / query your data in Workbench

```sql
USE url_shortener;
SELECT short_code, long_url, clicks, created_at
FROM urls
ORDER BY id DESC;
```

## Run

```bash
python app.py
```

When it starts, you'll see one of these lines in the terminal so you know
which backend it's using:

```
[snip] Using storage backend: SQLite (/path/to/urls.db)
[snip] Using storage backend: MySQL (root@localhost/url_shortener)
```

Then open <http://127.0.0.1:5000> in your browser.

## How it works

| Route | Method | Description |
| --- | --- | --- |
| `/` | GET  | Home page with shorten form and recent links |
| `/` | POST | Creates a new short code for the submitted URL |
| `/<short_code>` | GET | Redirects to the original URL and increments the click counter |

Short codes are 6 random characters from `[A-Za-z0-9]`, giving ~57 billion
possible codes — collisions are checked at insert time.

### The `urls` table

| Column | SQLite type | MySQL type | Purpose |
| --- | --- | --- | --- |
| `id` | INTEGER PK AUTOINCREMENT | INT AUTO_INCREMENT PK | Internal row id |
| `short_url` | TEXT UNIQUE | VARCHAR(255) UNIQUE | Full short URL, e.g. `http://127.0.0.1:5000/abc123` |
| `long_url` | TEXT | VARCHAR(2048) | Original URL |
| `created_at` | TEXT | VARCHAR(32) | ISO-8601 timestamp |
| `clicks` | INTEGER | INT | Times the short URL has been hit |

The hostname in `short_url` is set by the `BASE_URL` constant at the top of
`app.py`. Change `BASE_URL` if you run on a different port/host (note:
already-stored rows will keep their original URL).

## Project structure

```
url_sortner/
├── app.py              # Flask app + routes + DB abstraction
├── requirements.txt    # Flask, PyMySQL
├── templates/
│   ├── index.html      # Main UI
│   └── 404.html        # Not-found page
└── urls.db             # Only created if you use the SQLite backend
```

## Switching backends later

You can switch from SQLite → MySQL (or back) at any time by editing the
config block in `app.py`. Each backend keeps its own data; the app does not
copy rows between them.

## Notes

- This is set up for **local development**. Before deploying anywhere,
  change `app.secret_key` in `app.py`, turn off `debug=True`, and move
  credentials out of source code (use environment variables instead).

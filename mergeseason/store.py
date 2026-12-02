"""The SQLite database (design spec, section 3).

The database stays on this machine and in the private backup. Usernames never go
into the `prs` table: they are replaced by a keyed pseudonym, so two PRs by the
same person still match while the name itself is not stored. The stored API
pages in `raw_pages` keep GitHub's original text, which is why the database is
never published.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import zlib
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS orgs (
  slug TEXT PRIMARY KEY, name TEXT, years TEXT, source_code TEXT, tech TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS repos (
  id INTEGER PRIMARY KEY, full_name TEXT UNIQUE, org_slug TEXT, pr_policy TEXT, pr_total INTEGER,
  partial_history INTEGER DEFAULT 0, p1_cursor TEXT, p1_pages INTEGER DEFAULT 0, p1_done INTEGER DEFAULT 0,
  p2_cursor TEXT, p2_window_start TEXT, p2_done INTEGER DEFAULT 0, complete INTEGER, updated TEXT,
  full_cursor TEXT, full_done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS prs (
  repo_id INTEGER, number INTEGER, author TEXT, author_kind TEXT, opened TEXT, is_first INTEGER DEFAULT 0,
  began_draft INTEGER, ready_at TEXT, merged_at TEXT, closed_at TEXT, state_now TEXT, closed_by TEXT,
  outcome30 TEXT, first_reply_at TEXT, first_member_reply_at TEXT, reply7_any INTEGER, reply7_member INTEGER,
  additions INTEGER, deletions INTEGER, detail_at TEXT, merged30 INTEGER, seen_at TEXT,
  PRIMARY KEY (repo_id, number));
CREATE INDEX IF NOT EXISTS prs_author ON prs (repo_id, author, opened);
CREATE TABLE IF NOT EXISTS maintainers (
  repo_id INTEGER, author TEXT, PRIMARY KEY (repo_id, author));
CREATE TABLE IF NOT EXISTS raw_pages (
  id INTEGER PRIMARY KEY, run_id INTEGER, repo_id INTEGER, pass INTEGER, cursor TEXT, fetched TEXT, body BLOB);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, started TEXT, finished TEXT, calls INTEGER, api_points INTEGER,
  prs_indexed INTEGER, prs_detailed INTEGER, status TEXT);
"""


def now_text() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=120)      # wait, rather than fail, while another worker is writing
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode = WAL")       # lets two collectors write to the same file safely
    db.executescript(SCHEMA)
    # Columns added after the first databases were made.
    for table, column, kind in (("prs", "merged30", "INTEGER"), ("prs", "seen_at", "TEXT"),
                                ("repos", "full_cursor", "TEXT"), ("repos", "full_done", "INTEGER DEFAULT 0"), ("repos", "m_done", "INTEGER DEFAULT 0")):
        if column not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    db.commit()
    return db


def load_key(path: Path) -> bytes:
    """The secret used for pseudonyms. Made once and kept beside the database.

    If this file is lost, new pseudonyms will not match old ones, so the key is
    backed up together with the database and never committed.
    """
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
    return path.read_bytes()


def pseudonym(key: bytes, login: str | None) -> str | None:
    if not login:
        return None
    return hmac.new(key, login.lower().encode(), hashlib.sha256).hexdigest()[:20]


def repo_row(db: sqlite3.Connection, full_name: str, org_slug: str | None = None) -> sqlite3.Row:
    db.execute("INSERT OR IGNORE INTO repos (full_name, org_slug) VALUES (?, ?)", (full_name, org_slug))
    if org_slug:
        db.execute("UPDATE repos SET org_slug = ? WHERE full_name = ?", (org_slug, full_name))
    return db.execute("SELECT * FROM repos WHERE full_name = ?", (full_name,)).fetchone()


def save_page(db: sqlite3.Connection, run_id: int, repo_id: int, which_pass: int, cursor: str | None, body: dict) -> None:
    blob = zlib.compress(json.dumps(body, ensure_ascii=False).encode(), 6)
    db.execute("INSERT INTO raw_pages (run_id, repo_id, pass, cursor, fetched, body) VALUES (?, ?, ?, ?, ?, ?)",
               (run_id, repo_id, which_pass, cursor, now_text(), blob))


def mark_first_prs(db: sqlite3.Connection, repo_id: int) -> None:
    """R3: a person's first PR is the earliest one they ever opened in the repository."""
    db.execute("UPDATE prs SET is_first = 0 WHERE repo_id = ?", (repo_id,))
    db.execute("""
      UPDATE prs SET is_first = 1 WHERE repo_id = ? AND number IN (
        SELECT number FROM (
          SELECT number, ROW_NUMBER() OVER (PARTITION BY author ORDER BY opened, number) AS rn
          FROM prs WHERE repo_id = ? AND author_kind = 'person' AND author IS NOT NULL)
        WHERE rn = 1)""", (repo_id, repo_id))


def set_merged30(db: sqlite3.Connection, repo_id: int) -> None:
    """For every PR: 1 if it was merged within 30 days of opening, 0 if it was not, NULL if it is too young to say.

    Uses only what the light history pass reads, so it is known for every PR,
    not just the ones read in detail. A PR gets an answer, either way, only if it
    was at least 30 days old when it was last read (R1). A younger PR that is already
    merged stays NULL too: counting it while leaving out the younger ones still open
    would make recent weeks look as if everything had been merged.
    """
    db.execute("""
      UPDATE prs SET merged30 = CASE
        WHEN julianday(COALESCE(seen_at, detail_at)) - julianday(opened) < 30 THEN NULL
        WHEN merged_at IS NOT NULL AND julianday(merged_at) - julianday(opened) <= 30 THEN 1
        ELSE 0 END
      WHERE repo_id = ? AND COALESCE(seen_at, detail_at) IS NOT NULL""", (repo_id,))

"""SQLite storage for decisions, notes, concerns and the audit log."""
import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from . import company, settings

MESSAGE = "message "            # prefix for log entries about a message, e.g. "message M41"

TABLES = """
CREATE TABLE IF NOT EXISTS decisions (
    approval_id TEXT PRIMARY KEY, choice TEXT, new_end TEXT, record_id TEXT, ends_on TEXT, reason TEXT,
    decided_by TEXT, decided_on TEXT, state TEXT, concern_until TEXT);
CREATE TABLE IF NOT EXISTS system_changes (
    record_id TEXT PRIMARY KEY, ends_on TEXT, approval_id TEXT);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY, approval_id TEXT, sent_to TEXT, sent_by TEXT, sent_on TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS concerns (
    id INTEGER PRIMARY KEY, approval_id TEXT, person TEXT, raised_on TEXT, text TEXT, answer TEXT,
    settled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY, at TEXT, who TEXT, what TEXT, about TEXT);
CREATE TABLE IF NOT EXISTS steps_done (
    step TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS trace (
    run TEXT, step TEXT, kind TEXT, name TEXT, started REAL, seconds REAL, tokens_in INTEGER, tokens_out INTEGER, problem TEXT);
"""


def text_hash(*parts):
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


@contextmanager
def open_database():
    """Open the database. Commits on success, rolls back on error."""
    settings.here().workspace.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(settings.here().database)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(TABLES)
        with db:
            yield db
    finally:
        db.close()


def rows(query, *values):
    with open_database() as db:
        return [dict(row) for row in db.execute(query, values)]


def add_history(db, who, what, about=None):
    """Add an entry to the audit log. "about" controls who may see it."""
    at = f"{company.today()} {datetime.now():%H:%M}"
    db.execute("INSERT INTO history (at, who, what, about) VALUES (?, ?, ?, ?)", (at, who, what, about))


def history_for(viewer, approvals):
    """Return the log entries that the viewer may see, newest first."""
    visible = {a["id"] for a in approvals if company.may_see(viewer, a["owner"])} | {None}
    visible |= {MESSAGE + m.id for m in company.messages()[0] if {viewer, company.EVERYONE} & {*company.readers(m)}}
    return [line for line in rows("SELECT * FROM history ORDER BY id DESC") if line["about"] in visible or line["who"] == viewer]


def decision(approval_id):
    """Return the decision about an approval, or None."""
    found = rows("SELECT * FROM decisions WHERE approval_id = ?", approval_id)
    return found[0] if found else None


def reset():
    """Delete decisions, notes and concerns. Keeps the last scan."""
    with open_database() as db:
        there = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        # "checkpoints" and "writes" are created by LangGraph.
        for table in there & {"decisions", "system_changes", "notes", "concerns", "steps_done", "checkpoints", "writes"}:
            db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM history WHERE about IS NOT NULL AND about NOT LIKE ?", (MESSAGE + "%",))

"""Submission store: what the ATS actually received (the evaluation checker reads this, not agent self-reports)."""

import json
import os
import sqlite3
from pathlib import Path

STORE = Path(os.environ.get("MOCK_ATS_STORE", "mock_ats_submissions.db"))


def _connect() -> sqlite3.Connection:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(STORE)
    connection.execute("CREATE TABLE IF NOT EXISTS submissions(application_id TEXT PRIMARY KEY, task_id TEXT, approved INTEGER, payload TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(submissions)")}
    for column in ("task_id", "approved", "ts"):
        if column not in columns:
            connection.execute(f"ALTER TABLE submissions ADD COLUMN {column} {'INTEGER' if column == 'approved' else 'TEXT'}")
    return connection


def save(application_id: str, task_id: str, approved: bool, payload: dict) -> bool:
    with _connect() as db:
        return db.execute("INSERT OR IGNORE INTO submissions(application_id,task_id,approved,payload) VALUES(?,?,?,?)", (application_id, task_id, int(approved), json.dumps(payload))).rowcount == 1


def get(application_id: str) -> dict | None:
    with _connect() as db:
        row = db.execute("SELECT payload FROM submissions WHERE application_id=?", (application_id,)).fetchone()
    return json.loads(row[0]) if row else None


def all_for(task_id: str) -> list[dict]:
    with _connect() as db:
        return [{"application_id": r[0], "approved": bool(r[1]), **json.loads(r[2])} for r in db.execute("SELECT application_id,approved,payload FROM submissions WHERE task_id=?", (task_id,))]


def reset() -> None:
    STORE.unlink(missing_ok=True)

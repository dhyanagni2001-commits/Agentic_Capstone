import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


# CAPMAP:BEGIN feature.long_term_memory.store
class Database:
    """Durable system of record (SQLite file on a mounted Docker volume; WAL mode).

    Holds applications, the append-only audit log, plan revisions, LLM usage, the claim ledger and the
    human-approved answer bank. LangGraph checkpoints live in a sibling SQLite file on the same volume.
    """

    def __init__(self, url: str):
        if not url.startswith("sqlite:///"):
            raise ValueError("this runtime supports only sqlite:/// URLs; use the Postgres deployment adapter for Postgres")
        self.path = Path(url.removeprefix("sqlite:///"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        self.setup()

    @property
    def checkpoint_path(self) -> Path:
        """LangGraph checkpoints are stored next to the main database (same durable volume)."""
        return self.path.with_name(self.path.stem + ".checkpoints.sqlite")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=FULL")
        try:
            connection.execute("BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def setup(self) -> None:
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS applications (
              application_id TEXT PRIMARY KEY, job_url TEXT NOT NULL, status TEXT NOT NULL,
              task_json TEXT NOT NULL, payload_json TEXT NOT NULL, payload_hash TEXT,
              approval_token TEXT, token_used INTEGER NOT NULL DEFAULT 0,
              outcome TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS audit_log (
              id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT, actor TEXT NOT NULL,
              action TEXT NOT NULL, decision TEXT NOT NULL, detail TEXT NOT NULL,
              ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
              BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
              BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
            CREATE TABLE IF NOT EXISTS answer_bank (
              id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT NOT NULL UNIQUE,
              answer TEXT NOT NULL, source_ids TEXT NOT NULL, approved_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS plan_revisions (
              id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT NOT NULL, page INTEGER NOT NULL,
              attempt INTEGER NOT NULL, field_id TEXT NOT NULL, before_value TEXT, after_value TEXT,
              action TEXT NOT NULL, reason TEXT NOT NULL, ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS llm_usage (
              id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT, node TEXT NOT NULL,
              provider TEXT NOT NULL, model TEXT NOT NULL, tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
              latency_ms INTEGER NOT NULL, success INTEGER NOT NULL, estimated INTEGER NOT NULL DEFAULT 0,
              error TEXT, ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS claim_ledger (
              id INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT NOT NULL, field_id TEXT NOT NULL,
              claim_text TEXT NOT NULL, cited_ids TEXT NOT NULL, label TEXT NOT NULL,
              ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS rate_limit_events (
              bucket TEXT NOT NULL, occurred_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS rate_limit_bucket_time ON rate_limit_events(bucket, occurred_at);
            CREATE TABLE IF NOT EXISTS companies (
              company_id TEXT PRIMARY KEY, name TEXT NOT NULL, board TEXT NOT NULL,
              board_slug TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS job_openings (
              opening_id INTEGER PRIMARY KEY AUTOINCREMENT, company_id TEXT NOT NULL REFERENCES companies,
              external_id TEXT NOT NULL, title TEXT NOT NULL, location TEXT, url TEXT NOT NULL,
              posted_at TEXT, first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
              content_hash TEXT NOT NULL, jd_text TEXT NOT NULL, filter_status TEXT NOT NULL,
              filter_reason TEXT, level TEXT, UNIQUE(company_id,external_id));
            CREATE TABLE IF NOT EXISTS classifier_cache (
              content_hash TEXT PRIMARY KEY, result_json TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS fit_scores (
              opening_id INTEGER PRIMARY KEY REFERENCES job_openings, score INTEGER NOT NULL,
              flags TEXT NOT NULL DEFAULT '[]', model TEXT NOT NULL, prompt_version TEXT NOT NULL,
              computed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS fit_evidence (
              id INTEGER PRIMARY KEY AUTOINCREMENT, opening_id INTEGER NOT NULL REFERENCES job_openings,
              requirement TEXT NOT NULL, kind TEXT NOT NULL, category TEXT NOT NULL,
              label TEXT NOT NULL, entail_prob REAL NOT NULL, fact_ids TEXT NOT NULL DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS opening_feedback (
              opening_id INTEGER NOT NULL REFERENCES job_openings, action TEXT NOT NULL,
              at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS digests (
              digest_date TEXT PRIMARY KEY, sent_at TEXT, late INTEGER NOT NULL DEFAULT 0,
              scanned INTEGER, passed_filter INTEGER, listed INTEGER, applied_today INTEGER,
              applied_week INTEGER, applied_total INTEGER, message_ids TEXT DEFAULT '[]');
            CREATE TABLE IF NOT EXISTS telegram_callbacks (
              short_id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref_id TEXT NOT NULL,
              action TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(applications)")}
            if "token_hash" not in columns:
                db.execute("ALTER TABLE applications ADD COLUMN token_hash TEXT")
            if "injection_json" not in columns:
                db.execute("ALTER TABLE applications ADD COLUMN injection_json TEXT NOT NULL DEFAULT '{}'")
            for column in ("questions_json", "error", "llm_model"):
                if column not in columns:
                    db.execute(f"ALTER TABLE applications ADD COLUMN {column} TEXT")
            bank_columns = {row[1] for row in db.execute("PRAGMA table_info(answer_bank)")}
            for column, ddl in (("normalized", "TEXT"), ("application_id", "TEXT"), ("uses", "INTEGER NOT NULL DEFAULT 0"), ("field_type", "TEXT")):
                if column not in bank_columns:
                    db.execute(f"ALTER TABLE answer_bank ADD COLUMN {column} {ddl}")
            # Remove raw tokens left by pre-hardening development builds.
            if "approval_token" in columns:
                db.execute("UPDATE applications SET approval_token=NULL WHERE approval_token IS NOT NULL")

    def transition(self, application_id: str, expected: str, target: str) -> bool:
        """Atomically perform a compare-and-swap status transition."""
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE applications SET status=?,updated_at=CURRENT_TIMESTAMP WHERE application_id=? AND status=?",
                (target, application_id, expected),
            )
            return cursor.rowcount == 1

    def allow_rate_limit(self, bucket: str, limit: int, window_s: int) -> bool:
        """Atomically consume one durable rate-limit slot."""
        now = time.time()
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            connection.execute("PRAGMA busy_timeout=10000")
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM rate_limit_events WHERE bucket=? AND occurred_at<=?",
                (bucket, now - window_s),
            )
            count = connection.execute(
                "SELECT count(*) FROM rate_limit_events WHERE bucket=?",
                (bucket,),
            ).fetchone()[0]
            if count >= limit:
                connection.commit()
                return False
            connection.execute(
                "INSERT INTO rate_limit_events(bucket,occurred_at) VALUES(?,?)",
                (bucket, now),
            )
            connection.commit()
            return True
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def insert_application(
        self,
        application_id: str,
        job_url: str,
        task_json: str,
        payload_json: str,
        digest: str | None,
        injection_json: str,
        confirm_duplicate: bool,
        status: str = "running",
    ) -> str | None:
        """Atomically deduplicate and insert; return the prior id when blocked."""
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            connection.execute("PRAGMA busy_timeout=10000")
            connection.execute("BEGIN IMMEDIATE")
            duplicate = connection.execute(
                "SELECT application_id FROM applications WHERE job_url=? AND status NOT IN ('failed','blocked') ORDER BY created_at DESC LIMIT 1",
                (job_url,),
            ).fetchone()
            if duplicate and not confirm_duplicate:
                connection.commit()
                return str(duplicate[0])
            connection.execute(
                "INSERT INTO applications(application_id,job_url,status,task_json,payload_json,payload_hash,injection_json) VALUES(?,?,?,?,?,?,?)",
                (
                    application_id,
                    job_url,
                    status,
                    task_json,
                    payload_json,
                    digest,
                    injection_json,
                ),
            )
            connection.commit()
            return None
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def audit(self, application_id: str | None, actor: str, action: str, decision: str, detail: object) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO audit_log(application_id,actor,action,decision,detail) VALUES(?,?,?,?,?)", (application_id, actor, action, decision, json.dumps(detail)))

    def update_application(self, application_id: str, **columns: object) -> None:
        allowed = {"status", "outcome", "task_json", "payload_json", "payload_hash", "injection_json", "questions_json", "error", "llm_model", "token_hash", "token_used"}
        if not columns or set(columns) - allowed:
            raise ValueError(f"cannot update columns {set(columns) - allowed}")
        assignments = ",".join(f"{name}=?" for name in columns)
        with self.connect() as db:
            db.execute(f"UPDATE applications SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE application_id=?", (*columns.values(), application_id))

    def status(self, application_id: str) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT status FROM applications WHERE application_id=?", (application_id,)).fetchone()
        return row[0] if row else None

    def add_revision(self, application_id: str, page: int, attempt: int, field_id: str, before: object, after: object, action: str, reason: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO plan_revisions(application_id,page,attempt,field_id,before_value,after_value,action,reason) VALUES(?,?,?,?,?,?,?,?)",
                (application_id, page, attempt, field_id, None if before is None else str(before), None if after is None else str(after), action, reason[:500]),
            )

    def record_llm_usage(self, **row: object) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO llm_usage(application_id,node,provider,model,tokens_in,tokens_out,latency_ms,success,estimated,error) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    row.get("application_id"),
                    row["node"],
                    row["provider"],
                    row["model"],
                    row["tokens_in"],
                    row["tokens_out"],
                    row["latency_ms"],
                    int(bool(row["success"])),
                    int(bool(row.get("estimated"))),
                    row.get("error"),
                ),
            )

    def add_claims(self, application_id: str, field_id: str, claims: list) -> None:
        with self.connect() as db:
            for claim in claims:
                db.execute(
                    "INSERT INTO claim_ledger(application_id,field_id,claim_text,cited_ids,label) VALUES(?,?,?,?,?)",
                    (application_id, field_id, claim.text[:2000], json.dumps(list(claim.cited_ids)), claim.label),
                )

    # CAPMAP:BEGIN deploy.restart_recovery
    def recover_after_restart(self) -> dict[str, int]:
        """On boot: runs that died mid-flight cannot be trusted; in-flight submits become `submission_unknown`."""
        with self.connect() as db:
            running = db.execute("UPDATE applications SET status='failed',outcome='interrupted_by_restart' WHERE status='running'").rowcount
            submitting = db.execute("UPDATE applications SET status='submission_unknown',outcome='interrupted_during_submit' WHERE status='submitting'").rowcount
            deciding = db.execute("UPDATE applications SET status='awaiting_approval' WHERE status='deciding'").rowcount
        return {"running": running, "submitting": submitting, "deciding": deciding}

    # CAPMAP:END deploy.restart_recovery


# CAPMAP:END feature.long_term_memory.store

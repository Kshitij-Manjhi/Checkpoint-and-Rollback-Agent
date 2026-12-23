from __future__ import annotations
"""Content-addressed artifact store with SQLite or optional MySQL metadata."""
import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .models import Checkpoint

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS checkpoints (
 checkpoint_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, label TEXT NOT NULL,
 accepted INTEGER NOT NULL, artifact_hash TEXT NOT NULL, artifact_path TEXT NOT NULL,
 parent_checkpoint_id TEXT, validation_json TEXT NOT NULL, metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
 event_id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
 event_type TEXT NOT NULL, checkpoint_id TEXT, details_json TEXT NOT NULL
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class _MySQLAdapter:
    """Small DB-API adapter so the store can share parameterized SQL with SQLite."""
    def __init__(self, connection, prefix: str):
        self.connection = connection
        self.prefix = prefix
        self.checkpoints_table = f"{prefix}_checkpoints"
        self.events_table = f"{prefix}_events"

    def execute(self, sql: str, params=()):
        sql = re.sub(r"(?<![A-Za-z0-9_])checkpoints(?![A-Za-z0-9_])", self.checkpoints_table, sql)
        sql = re.sub(r"(?<![A-Za-z0-9_])events(?![A-Za-z0-9_])", self.events_table, sql)
        sql = sql.replace("?", "%s")
        cursor = self.connection.cursor()
        cursor.execute(sql, params)
        return cursor

    def commit(self): self.connection.commit()
    def rollback(self): self.connection.rollback()
    def close(self): self.connection.close()


class CheckpointManager:
    def __init__(self, root: str | Path = ".rollback_agent", database: str | None = None):
        self.root = Path(root).resolve()
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir(parents=True, exist_ok=True)
        self.database = (database or os.getenv("ROLLBACK_AGENT_DB", "sqlite")).strip().lower()
        # Each workspace gets distinct MySQL tables, retaining the app's workspace isolation.
        self._mysql_prefix = "ra_" + hashlib.sha256(str(self.root).encode("utf-8")).hexdigest()[:12]
        self.db_path = self.root / "metadata.sqlite3"
        if self.database not in {"sqlite", "mysql"}:
            raise ValueError("ROLLBACK_AGENT_DB must be 'sqlite' or 'mysql'.")
        if self.database == "mysql":
            with self._connect() as db:
                db.execute(f"""CREATE TABLE IF NOT EXISTS {self._mysql_prefix}_checkpoints (
                    checkpoint_id VARCHAR(64) PRIMARY KEY, created_at VARCHAR(40) NOT NULL,
                    label TEXT NOT NULL, accepted TINYINT(1) NOT NULL, artifact_hash CHAR(64) NOT NULL,
                    artifact_path TEXT NOT NULL, parent_checkpoint_id VARCHAR(64) NULL,
                    validation_json LONGTEXT NOT NULL, metadata_json LONGTEXT NOT NULL,
                    INDEX idx_created_at (created_at), INDEX idx_accepted (accepted)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
                db.execute(f"""CREATE TABLE IF NOT EXISTS {self._mysql_prefix}_events (
                    event_id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, timestamp VARCHAR(40) NOT NULL,
                    event_type VARCHAR(100) NOT NULL, checkpoint_id VARCHAR(64) NULL,
                    details_json LONGTEXT NOT NULL, INDEX idx_event_checkpoint (checkpoint_id),
                    INDEX idx_event_type (event_type)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
        else:
            with self._connect() as db:
                db.executescript(SQLITE_SCHEMA)

    @contextmanager
    def _connect(self):
        """Yield a transaction connection and always close it, including on Windows."""
        if self.database == "mysql":
            try:
                import pymysql
                from pymysql.cursors import DictCursor
            except ImportError as exc:
                raise RuntimeError("MySQL backend requires PyMySQL. Install with: pip install -e '.[mysql]'") from exc
            required = ["MYSQL_HOST", "MYSQL_USER", "MYSQL_PASSWORD", "MYSQL_DATABASE"]
            missing = [key for key in required if not os.getenv(key)]
            if missing:
                raise RuntimeError("MySQL configuration missing environment variable(s): " + ", ".join(missing))
            raw = pymysql.connect(
                host=os.environ["MYSQL_HOST"],
                port=int(os.getenv("MYSQL_PORT", "3306")),
                user=os.environ["MYSQL_USER"],
                password=os.environ["MYSQL_PASSWORD"],
                database=os.environ["MYSQL_DATABASE"],
                charset=os.getenv("MYSQL_CHARSET", "utf8mb4"),
                cursorclass=DictCursor,
                autocommit=False,
            )
            db = _MySQLAdapter(raw, self._mysql_prefix)
        else:
            raw = sqlite3.connect(self.db_path)
            raw.row_factory = sqlite3.Row
            db = raw
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _hash(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def create(self, content: str, label: str, accepted: bool, validation: dict,
               parent_checkpoint_id: str | None = None, metadata: dict | None = None) -> Checkpoint:
        digest = self._hash(content)
        artifact = self.artifacts / f"{digest}.txt"
        if not artifact.exists():
            artifact.write_text(content, encoding="utf-8")
        cp = Checkpoint(
            checkpoint_id=f"cp_{uuid.uuid4().hex[:12]}", created_at=utc_now(), label=label,
            accepted=accepted, artifact_hash=digest, artifact_path=str(artifact),
            parent_checkpoint_id=parent_checkpoint_id, validation=validation, metadata=metadata or {}
        )
        with self._connect() as db:
            db.execute("INSERT INTO checkpoints VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                cp.checkpoint_id, cp.created_at, cp.label, int(cp.accepted), cp.artifact_hash,
                cp.artifact_path, cp.parent_checkpoint_id, json.dumps(cp.validation), json.dumps(cp.metadata)
            ))
            self._event(db, "CHECKPOINT_CREATED", cp.checkpoint_id, {"label": label, "accepted": accepted, "hash": digest})
        return cp

    def _event(self, db, event_type: str, checkpoint_id: str | None, details: dict):
        db.execute("INSERT INTO events(timestamp,event_type,checkpoint_id,details_json) VALUES(?,?,?,?)",
                   (utc_now(), event_type, checkpoint_id, json.dumps(details)))

    def get(self, checkpoint_id: str) -> Checkpoint:
        with self._connect() as db:
            row = db.execute("SELECT * FROM checkpoints WHERE checkpoint_id=?", (checkpoint_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown checkpoint: {checkpoint_id}")
        return self._row_to_checkpoint(row)

    def _row_to_checkpoint(self, row) -> Checkpoint:
        return Checkpoint(row["checkpoint_id"], row["created_at"], row["label"], bool(row["accepted"]),
                          row["artifact_hash"], row["artifact_path"], row["parent_checkpoint_id"],
                          json.loads(row["validation_json"]), json.loads(row["metadata_json"]))

    def list(self, accepted_only: bool = False) -> list[Checkpoint]:
        with self._connect() as db:
            sql = "SELECT * FROM checkpoints" + (" WHERE accepted=1" if accepted_only else "") + " ORDER BY created_at"
            rows = db.execute(sql).fetchall()
        return [self._row_to_checkpoint(r) for r in rows]

    def latest_safe(self) -> Checkpoint | None:
        cps = self.list(accepted_only=True)
        return cps[-1] if cps else None

    def review_checkpoint(self, checkpoint_id: str, accepted: bool, reviewer_note: str = "") -> dict:
        """Record a human decision; preserve the original validator result separately."""
        cp = self.get(checkpoint_id)
        if cp.accepted:
            raise ValueError("This checkpoint is already accepted; no review decision is needed.")
        existing_review = (cp.validation or {}).get("human_review", {})
        if existing_review:
            raise ValueError("A human review decision is already recorded for this candidate.")
        status = str(cp.validation.get("status", "UNKNOWN")).upper()
        decision = "ACCEPTED_BY_HUMAN" if accepted else "REJECTED_BY_HUMAN"
        validation = dict(cp.validation)
        validation["human_review"] = {"decision": decision, "reviewer_note": reviewer_note.strip(),
            "reviewed_at": utc_now(), "original_validator_status": status}
        with self._connect() as db:
            db.execute("UPDATE checkpoints SET accepted=?, validation_json=? WHERE checkpoint_id=?",
                       (int(accepted), json.dumps(validation), checkpoint_id))
            self._event(db, "HUMAN_REVIEW_DECISION", checkpoint_id, {"decision": decision,
                "accepted": bool(accepted), "reviewer_note": reviewer_note.strip()})
        updated = self.get(checkpoint_id)
        safe = self.latest_safe()
        return {"checkpoint": updated.to_dict(), "decision": decision,
                "latest_safe_checkpoint_id": safe.checkpoint_id if safe else None}

    def restore(self, checkpoint_id: str, destination: str | Path) -> dict:
        cp = self.get(checkpoint_id)
        if not cp.accepted:
            raise ValueError("Refusing to restore a checkpoint that was not accepted as safe.")
        source = Path(cp.artifact_path)
        content = source.read_text(encoding="utf-8")
        actual_hash = self._hash(content)
        if actual_hash != cp.artifact_hash:
            raise IOError("Artifact hash mismatch; refusing to restore corrupted content.")
        dest = Path(destination).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        with self._connect() as db:
            self._event(db, "ROLLBACK_RESTORED", cp.checkpoint_id, {"destination": str(dest), "hash_verified": True})
        return {"checkpoint_id": cp.checkpoint_id, "destination": str(dest), "artifact_hash": actual_hash, "hash_verified": True}

    def log_event(self, event_type: str, checkpoint_id: str | None, details: dict):
        """Append a structured event to the audit log."""
        with self._connect() as db:
            self._event(db, event_type, checkpoint_id, details)

    def events(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM events ORDER BY event_id").fetchall()
        return [{"event_id": r["event_id"], "timestamp": r["timestamp"], "event_type": r["event_type"],
                 "checkpoint_id": r["checkpoint_id"], "details": json.loads(r["details_json"])} for r in rows]

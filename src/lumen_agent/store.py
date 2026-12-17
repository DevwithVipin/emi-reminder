"""Outcome store: one SQLite database plus an append-only JSONL file under runs/.

SQLite is for querying (latency per turn, outcome mix); the JSONL file is for reading by eye
and diffing. Both live in runs/, which is git-ignored because transcripts contain the
borrower's verification answers.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lumen_agent.config import RUNS_DIR
from lumen_agent.flow.state import OutcomeRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    call_id TEXT PRIMARY KEY,
    borrower_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    verified INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    promise_to_pay_date TEXT,
    payment_link_sent INTEGER NOT NULL,
    escalate_to_human INTEGER NOT NULL,
    language_final TEXT,
    end_reason TEXT,
    duration_s REAL,
    record_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
    call_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    speaker TEXT NOT NULL,
    text TEXT NOT NULL,
    lang TEXT,
    at_s REAL,
    interrupted INTEGER DEFAULT 0,
    latency_ms REAL,
    PRIMARY KEY (call_id, idx)
);
CREATE TABLE IF NOT EXISTS tool_calls (
    call_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    name TEXT NOT NULL,
    args_json TEXT,
    result_json TEXT,
    duration_ms REAL,
    error TEXT,
    PRIMARY KEY (call_id, idx)
);
"""

# Tool arguments that carry verification answers are never written to disk.
REDACTED_ARGS = {"dob", "last4", "phone_last4"}


@dataclass
class Turn:
    speaker: str  # "agent" | "borrower"
    text: str
    lang: str | None = None
    at_s: float = 0.0  # seconds since call start
    interrupted: bool = False
    latency_ms: float | None = None  # for agent turns: borrower stop -> agent audio start


@dataclass
class ToolCall:
    name: str
    args: dict = field(default_factory=dict)
    result: object = None
    duration_ms: float = 0.0
    error: str | None = None

    def redacted_args(self) -> dict:
        return {k: ("<redacted>" if k in REDACTED_ARGS else v) for k, v in self.args.items()}


class OutcomeStore:
    def __init__(self, root: Path | None = None):
        self.root = root or RUNS_DIR
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "lumen.db"
        self.jsonl_path = self.root / "outcomes.jsonl"
        with self._connect() as db:
            db.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def save(
        self,
        record: OutcomeRecord,
        turns: list[Turn] | None = None,
        tool_calls: list[ToolCall] | None = None,
    ) -> None:
        record_json = record.model_dump_json()
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record.call_id,
                    record.borrower_id,
                    record.started_at.isoformat(),
                    int(record.verified),
                    record.outcome,
                    record.promise_to_pay_date.isoformat() if record.promise_to_pay_date else None,
                    int(record.payment_link_sent),
                    int(record.escalate_to_human),
                    record.language_final,
                    record.end_reason,
                    record.duration_s,
                    record_json,
                ),
            )
            for i, t in enumerate(turns or []):
                db.execute(
                    "INSERT OR REPLACE INTO turns VALUES (?,?,?,?,?,?,?,?)",
                    (record.call_id, i, t.speaker, t.text, t.lang, t.at_s, int(t.interrupted), t.latency_ms),
                )
            for i, c in enumerate(tool_calls or []):
                db.execute(
                    "INSERT OR REPLACE INTO tool_calls VALUES (?,?,?,?,?,?,?)",
                    (
                        record.call_id,
                        i,
                        c.name,
                        json.dumps(c.redacted_args(), ensure_ascii=False, default=str),
                        json.dumps(c.result, ensure_ascii=False, default=str),
                        c.duration_ms,
                        c.error,
                    ),
                )
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            line = json.loads(record_json)
            line["transcript"] = [asdict(t) for t in turns or []]
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    def get(self, call_id: str) -> OutcomeRecord | None:
        with self._connect() as db:
            row = db.execute("SELECT record_json FROM calls WHERE call_id = ?", (call_id,)).fetchone()
        return OutcomeRecord.model_validate_json(row[0]) if row else None

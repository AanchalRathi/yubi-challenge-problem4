"""Idempotent SQLite audit store.

Guarantees (tested in tests/test_store.py and tests/test_pipeline.py):
  I1  A call_id is ingested once; replays are ignored, and a replay with
      different content is recorded as a conflict, never silently overwritten.
  I2  No call is lost: every ingested call is pending, processing, done or failed.
  I3  A call gets at most one verdict, however many times it is processed.
  I4  A call whose audit keeps crashing ends 'failed', never recorded as clean.
  I5  Violation counts are derived from stored rows, so replays cannot inflate them.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from enum import Enum
from typing import Callable, Iterable, Iterator

from voiceaudit.models import Call, Severity, Verdict, Violation

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    call_id       TEXT PRIMARY KEY,
    content_hash  TEXT NOT NULL,
    payload       TEXT NOT NULL,
    status        TEXT NOT NULL
                  CHECK (status IN ('pending','processing','done','failed')),
    lease_expires REAL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    ingested_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calls_status ON calls(status, ingested_at);

CREATE TABLE IF NOT EXISTS verdicts (
    call_id    TEXT PRIMARY KEY REFERENCES calls(call_id),
    passed     INTEGER NOT NULL,
    audited_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS violations (
    call_id    TEXT NOT NULL REFERENCES calls(call_id),
    rule_id    TEXT NOT NULL,
    tier       INTEGER NOT NULL,
    turn_index INTEGER,
    severity   TEXT NOT NULL,
    evidence   TEXT NOT NULL,
    PRIMARY KEY (call_id, rule_id, tier)
);

CREATE TABLE IF NOT EXISTS conflicts (
    call_id      TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    seen_at      REAL NOT NULL
);
"""

STATUSES = ("pending", "processing", "done", "failed")


class IngestResult(str, Enum):
    NEW = "new"
    DUPLICATE = "duplicate"  # same call_id, same content: ignored
    CONFLICT = "conflict"  # same call_id, different content: original kept


def _serialize(call: Call) -> tuple[str, str]:
    payload = json.dumps(
        call.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return payload, hashlib.sha256(payload.encode("utf-8")).hexdigest()


class AuditStore:
    """One instance per thread or process (SQLite connections are not shared)."""

    def __init__(
        self,
        path: str = ":memory:",
        *,
        clock: Callable[[], float] = time.time,
        max_attempts: int = 3,
    ) -> None:
        self._clock = clock
        self._max_attempts = max_attempts
        self._conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
        self._conn.execute("PRAGMA foreign_keys=ON")
        if str(path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    #  ingestion
    def ingest_many(self, calls: Iterable[Call]) -> dict[IngestResult, int]:
        out = {r: 0 for r in IngestResult}
        now = self._clock()
        with self._tx() as c:
            for call in calls:
                payload, digest = _serialize(call)
                row = c.execute(
                    "SELECT content_hash FROM calls WHERE call_id = ?", (call.call_id,)
                ).fetchone()
                if row is None:
                    c.execute(
                        "INSERT INTO calls (call_id, content_hash, payload, status, ingested_at)"
                        " VALUES (?, ?, ?, 'pending', ?)",
                        (call.call_id, digest, payload, now),
                    )
                    out[IngestResult.NEW] += 1
                elif row[0] == digest:
                    out[IngestResult.DUPLICATE] += 1
                else:
                    c.execute(
                        "INSERT INTO conflicts (call_id, content_hash, seen_at) VALUES (?, ?, ?)",
                        (call.call_id, digest, now),
                    )
                    out[IngestResult.CONFLICT] += 1
        return out

    
    def claim(self, limit: int, lease_seconds: float = 30.0) -> list[Call]:
        """Atomically lease up to `limit` calls. Expired leases are reclaimed."""
        now = self._clock()
        with self._tx() as c:
            # A call that has crashed its workers max_attempts times is parked
            # as 'failed' (visible, never clean) instead of retried forever.
            c.execute(
                "UPDATE calls SET status='failed', lease_expires=NULL,"
                " last_error='lease expired after max attempts'"
                " WHERE status='processing' AND lease_expires < ? AND attempts >= ?",
                (now, self._max_attempts),
            )
            rows = c.execute(
                "SELECT call_id, payload FROM calls"
                " WHERE status='pending' OR (status='processing' AND lease_expires < ?)"
                " ORDER BY ingested_at, call_id LIMIT ?",
                (now, limit),
            ).fetchall()
            for call_id, _ in rows:
                c.execute(
                    "UPDATE calls SET status='processing', lease_expires=?,"
                    " attempts=attempts+1 WHERE call_id=?",
                    (now + lease_seconds, call_id),
                )
        return [Call.from_dict(json.loads(payload)) for _, payload in rows]

    def complete_many(self, verdicts: Iterable[Verdict]) -> int:
        """Record verdicts. Returns how many were newly recorded.

        Idempotent: a call that is already done is skipped, so duplicates,
        retries and late workers can never double-count. First write wins.
        """
        now = self._clock()
        recorded = 0
        with self._tx() as c:
            for v in verdicts:
                row = c.execute(
                    "SELECT status FROM calls WHERE call_id = ?", (v.call_id,)
                ).fetchone()
                if row is None:
                    raise KeyError(f"unknown call_id {v.call_id!r}")
                if row[0] == "done":
                    continue
                c.execute(
                    "INSERT INTO verdicts (call_id, passed, audited_at) VALUES (?, ?, ?)",
                    (v.call_id, int(v.passed), now),
                )
                for x in v.violations:
                    c.execute(
                        "INSERT OR IGNORE INTO violations"
                        " (call_id, rule_id, tier, turn_index, severity, evidence)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        (v.call_id, x.rule_id, x.tier, x.turn_index, x.severity.value, x.evidence),
                    )
                c.execute(
                    "UPDATE calls SET status='done', lease_expires=NULL, last_error=NULL"
                    " WHERE call_id=?",
                    (v.call_id,),
                )
                recorded += 1
        return recorded

    def complete(self, verdict: Verdict) -> bool:
        return self.complete_many([verdict]) == 1

    def fail(self, call_id: str, error: str) -> str:
        """Record a processing error. Retry until max_attempts, then park as failed."""
        with self._tx() as c:
            row = c.execute(
                "SELECT status, attempts FROM calls WHERE call_id = ?", (call_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown call_id {call_id!r}")
            if row[0] == "done":
                return "done"
            new_status = "failed" if row[1] >= self._max_attempts else "pending"
            c.execute(
                "UPDATE calls SET status=?, lease_expires=NULL, last_error=? WHERE call_id=?",
                (new_status, error[:500], call_id),
            )
        return new_status

    def status_counts(self) -> dict[str, int]:
        counts = {s: 0 for s in STATUSES}
        for status, n in self._conn.execute(
            "SELECT status, COUNT(*) FROM calls GROUP BY status"
        ):
            counts[status] = n
        return counts

    def violation_counts(self) -> dict[str, int]:
        """Calls flagged per rule, derived from stored rows (I5)."""
        return dict(
            self._conn.execute(
                "SELECT rule_id, COUNT(DISTINCT call_id) FROM violations GROUP BY rule_id"
            ).fetchall()
        )

    def conflict_count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM conflicts").fetchone()[0]

    def failed_calls(self) -> list[tuple[str, str]]:
        return self._conn.execute(
            "SELECT call_id, COALESCE(last_error, '') FROM calls"
            " WHERE status='failed' ORDER BY call_id"
        ).fetchall()

    def get_verdict(self, call_id: str) -> Verdict | None:
        row = self._conn.execute(
            "SELECT passed FROM verdicts WHERE call_id = ?", (call_id,)
        ).fetchone()
        if row is None:
            return None
        rows = self._conn.execute(
            "SELECT rule_id, tier, turn_index, severity, evidence FROM violations"
            " WHERE call_id = ? ORDER BY rule_id, tier",
            (call_id,),
        ).fetchall()
        return Verdict(
            call_id,
            tuple(
                Violation(
                    rule_id=rule_id,
                    call_id=call_id,
                    turn_index=turn_index,
                    severity=Severity(severity),
                    evidence=evidence,
                    tier=tier,
                )
                for rule_id, tier, turn_index, severity, evidence in rows
            ),
        )

    def iter_verdicts(self) -> Iterator[Verdict]:
        ids = [r[0] for r in self._conn.execute("SELECT call_id FROM verdicts ORDER BY call_id")]
        for call_id in ids:
            yield self.get_verdict(call_id)
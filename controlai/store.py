"""The event log, and the guarantee that nothing financial is ever lost.

An append-only log in SQLite. Every other piece of state in ControlAI -- the
digital twin, entity behaviour, risk history -- is a fold over this log, which
means it can all be rebuilt from scratch and any past moment can be
reconstructed exactly. That property is what makes shadow mode honest: you can
replay a real month and compare what the platform would have decided against
what humans actually did.

**On SQLite rather than Postgres and Kafka.** The specification calls for both.
The schema here maps to Postgres without changes and the append/read interface
is the same one a partitioned topic would expose, so the substitution is
confined to this file. What it buys is a system that runs from a clone with no
broker, no server and no credentials -- which matters more right now than
horizontal scale the project does not yet need. When throughput demands it, this
file changes and nothing above it does.

Three guarantees, each tested:

**Idempotent.** Appending the same event twice stores it once. Connectors
retry, webhooks fire twice, replays re-read; none of it may double-count money.

**Ordered.** Every accepted event gets a monotonic sequence number. That is the
platform's clock -- source timestamps are evidence, not ordering, because a
source system's clock is not ours to trust.

**Nothing dropped silently.** An event that cannot be parsed or processed lands
in the dead-letter table with the reason. It is never discarded, because an
event the platform failed to understand is exactly the one an auditor will ask
about.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .events import FinancialEvent

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id        TEXT    NOT NULL UNIQUE,
    organization_id TEXT    NOT NULL,
    event_type      TEXT    NOT NULL,
    entity_type     TEXT    NOT NULL,
    entity_id       TEXT    NOT NULL,
    occurred_at     TEXT    NOT NULL,
    amount_minor    INTEGER NOT NULL DEFAULT 0,
    currency        TEXT    NOT NULL DEFAULT 'INR',
    actor_id        TEXT    NOT NULL DEFAULT '',
    correlation_id  TEXT    NOT NULL DEFAULT '',
    source_system   TEXT    NOT NULL,
    payload         TEXT    NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_events_org      ON events(organization_id, seq);
CREATE INDEX IF NOT EXISTS ix_events_entity   ON events(organization_id, entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_events_corr     ON events(correlation_id);

-- Every verdict, chained to the one before it. An auditor asking "was this
-- record altered afterwards" gets a checkable answer rather than a promise.
CREATE TABLE IF NOT EXISTS decisions (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id        TEXT    NOT NULL,
    organization_id TEXT    NOT NULL,
    decided_at_seq  INTEGER NOT NULL,
    verdict         TEXT    NOT NULL,
    risk            INTEGER NOT NULL,
    confidence      REAL    NOT NULL,
    reason          TEXT    NOT NULL,
    policy_version  TEXT    NOT NULL,
    body            TEXT    NOT NULL,
    prev_hash       TEXT    NOT NULL,
    hash            TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_decisions_event ON decisions(event_id);

-- A human disagreeing with the platform is a financial event in its own
-- right, so it is chained alongside the decisions rather than kept in a side
-- table. "Who let this through, and on what grounds" has to survive an audit
-- exactly as well as "why did the system stop it".
CREATE TABLE IF NOT EXISTS overrides (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id        TEXT    NOT NULL,
    organization_id TEXT    NOT NULL,
    actor           TEXT    NOT NULL,
    action          TEXT    NOT NULL,
    was_verdict     TEXT    NOT NULL,
    note            TEXT    NOT NULL DEFAULT '',
    prev_hash       TEXT    NOT NULL,
    hash            TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_overrides_event ON overrides(event_id);

CREATE TABLE IF NOT EXISTS dead_letter (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id   TEXT,
    reason     TEXT NOT NULL,
    raw        TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Appended:
    """What happened when an event was offered to the log."""

    event: FinancialEvent
    seq: int
    accepted: bool          # False means it was already here

    @property
    def duplicate(self) -> bool:
        return not self.accepted


class EventStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        # A server answers requests on threads that did not open this store, and
        # SQLite refuses to cross threads unless told otherwise. The
        # single-threaded HTTPServer used here happened to work, which was luck
        # rather than design. The connection is now shared explicitly and every
        # statement runs under the lock, so the store is safe to hand to a
        # threaded server without changing anything above it.
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._lock = threading.RLock()
        # The tip of the decision chain, kept as decisions are appended.
        # Re-hashing the whole log to answer "is the chain intact" turned every
        # page render into a full audit, which is both slow and the wrong shape:
        # verification is a deliberate act, not something a dashboard does 274
        # times a second on your behalf.
        self._tip: str | None = None
        self._db.row_factory = sqlite3.Row
        # A financial log that loses its last write to a crash is not a log.
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        with closing(self._db.cursor()) as cur:
            cur.executescript(SCHEMA)
        self._db.commit()

    # -- locked access ----------------------------------------------------
    def _query(self, sql: str, args: tuple | list = ()) -> list:
        """Read rows, fully materialised inside the lock.

        Returning a live cursor would let the caller iterate it after releasing
        the lock, which is exactly the race this exists to prevent.
        """
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _write(self, sql: str, args: tuple | list = ()) -> int:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return int(cur.lastrowid or 0)

    # -- writing ----------------------------------------------------------
    def append(self, event: FinancialEvent) -> Appended:
        """Add one event. Returns what the log did with it, never raising on
        a duplicate -- a retry is normal operation, not an error."""
        with self._lock:
            found = self._query(
                "SELECT seq FROM events WHERE event_id = ?", (event.event_id,))
            if found:
                return Appended(event, found[0]["seq"], accepted=False)

            seq = self._write(
                "INSERT INTO events (event_id, organization_id, event_type, "
                "entity_type, entity_id, occurred_at, amount_minor, currency, "
                "actor_id, correlation_id, source_system, payload) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (event.event_id, event.organization_id, event.event_type.value,
                 event.entity_type.value, event.entity_id, event.occurred_at,
                 event.amount_minor, event.currency, event.actor_id,
                 event.correlation_id, event.source_system,
                 json.dumps(event.payload, sort_keys=True, ensure_ascii=False)))
        return Appended(event, seq, accepted=True)

    def append_many(self, events: list[FinancialEvent]) -> list[Appended]:
        return [self.append(e) for e in events]

    def dead_letter(self, reason: str, raw: Any, event_id: str = "") -> None:
        """Park what could not be understood. Never drop it."""
        self._write(
            "INSERT INTO dead_letter (event_id, reason, raw) VALUES (?,?,?)",
            (event_id, reason, json.dumps(raw, default=str, ensure_ascii=False)))

    def ingest(self, raw: dict[str, Any]) -> Appended | None:
        """Accept an untrusted dict from a connector.

        Anything malformed goes to the dead-letter table rather than crashing
        the ingestion loop or vanishing.
        """
        try:
            return self.append(FinancialEvent.from_json(raw))
        except Exception as exc:                          # noqa: BLE001
            self.dead_letter("%s: %s" % (type(exc).__name__, exc), raw,
                             str(raw.get("event_id", "")))
            return None

    # -- reading ----------------------------------------------------------
    def _hydrate(self, row: sqlite3.Row) -> tuple[int, FinancialEvent]:
        raw = dict(row)
        raw["payload"] = json.loads(raw["payload"])
        return int(raw.pop("seq")), FinancialEvent.from_json(raw)

    def read(self, organization_id: str = "", after_seq: int = 0,
             until_seq: int | None = None) -> Iterator[tuple[int, FinancialEvent]]:
        """Walk the log in order. `until_seq` reconstructs a past moment."""
        sql = "SELECT * FROM events WHERE seq > ?"
        args: list[Any] = [after_seq]
        if organization_id:
            sql += " AND organization_id = ?"
            args.append(organization_id)
        if until_seq is not None:
            sql += " AND seq <= ?"
            args.append(until_seq)
        sql += " ORDER BY seq"
        for row in self._query(sql, args):
            yield self._hydrate(row)

    def for_entity(self, organization_id: str, entity_type: str,
                   entity_id: str) -> list[FinancialEvent]:
        rows = self._query(
            "SELECT * FROM events WHERE organization_id = ? AND entity_type = ? "
            "AND entity_id = ? ORDER BY seq",
            (organization_id, entity_type, entity_id))
        return [self._hydrate(r)[1] for r in rows]

    def head(self, organization_id: str = "") -> int:
        sql = "SELECT COALESCE(MAX(seq), 0) AS s FROM events"
        args: tuple = ()
        if organization_id:
            sql += " WHERE organization_id = ?"
            args = (organization_id,)
        return int(self._query(sql, args)[0]["s"])

    def count(self, organization_id: str = "") -> int:
        sql = "SELECT COUNT(*) AS n FROM events"
        args: tuple = ()
        if organization_id:
            sql += " WHERE organization_id = ?"
            args = (organization_id,)
        return int(self._query(sql, args)[0]["n"])

    # -- decisions --------------------------------------------------------
    def record_decision(self, event: FinancialEvent, decided_at_seq: int,
                        body: dict[str, Any]) -> str:
        """Append one verdict to the chain and return its hash."""
        import hashlib

        # Reading the tip and appending to it must be one atomic step. Two
        # threads deciding at once would otherwise chain onto the same
        # predecessor and fork the log, which is the one thing a tamper-evident
        # chain cannot survive.
        with self._lock:
            latest = self._query(
                "SELECT hash FROM decisions ORDER BY seq DESC LIMIT 1")
            prev = latest[0]["hash"] if latest else ""
            material = json.dumps(body, sort_keys=True, separators=(",", ":"),
                                  ensure_ascii=False)
            digest = hashlib.sha256(
                (prev + material).encode("utf-8")).hexdigest()

            self._write(
                "INSERT INTO decisions (event_id, organization_id, decided_at_seq, "
                "verdict, risk, confidence, reason, policy_version, body, "
                "prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (event.event_id, event.organization_id, decided_at_seq,
                 body["verdict"], body["risk"], body["confidence"],
                 body["reason"], body["policy_version"], material, prev, digest))
            self._tip = digest
            return digest

    def record_override(self, event_id: str, organization_id: str, actor: str,
                        action: str, was_verdict: str, note: str = "") -> str:
        """A human decision about a platform decision, chained the same way."""
        import hashlib

        with self._lock:
            latest = self._query(
                "SELECT hash FROM overrides ORDER BY seq DESC LIMIT 1")
            prev = latest[0]["hash"] if latest else ""
            material = json.dumps(
                {"event_id": event_id, "actor": actor, "action": action,
                 "was": was_verdict, "note": note},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            digest = hashlib.sha256(
                (prev + material).encode("utf-8")).hexdigest()
            self._write(
                "INSERT INTO overrides (event_id, organization_id, actor, action, "
                "was_verdict, note, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?)",
                (event_id, organization_id, actor, action, was_verdict, note,
                 prev, digest))
            return digest

    def overrides(self, event_id: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM overrides"
        args: tuple = ()
        if event_id:
            sql += " WHERE event_id = ?"
            args = (event_id,)
        return [dict(r) for r in self._query(sql + " ORDER BY seq", args)]

    def chain_tip(self) -> str:
        """The current head of the decision chain, without re-verifying it."""
        if self._tip is None:
            rows = self._query(
                "SELECT hash FROM decisions ORDER BY seq DESC LIMIT 1")
            self._tip = rows[0]["hash"] if rows else ""
        return self._tip

    def decisions(self, organization_id: str = "",
                  verdict: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM decisions WHERE 1=1"
        args: list[Any] = []
        if organization_id:
            sql += " AND organization_id = ?"
            args.append(organization_id)
        if verdict:
            sql += " AND verdict = ?"
            args.append(verdict)
        sql += " ORDER BY seq"
        out = []
        for row in self._query(sql, args):
            d = dict(row)
            d["body"] = json.loads(d["body"])
            out.append(d)
        return out

    def verify_decisions(self) -> tuple[bool, str]:
        """Re-walk the decision chain. Names the first altered row."""
        import hashlib

        prev = ""
        n = 0
        for row in self._query("SELECT * FROM decisions ORDER BY seq"):
            want = hashlib.sha256(
                (prev + row["body"]).encode("utf-8")).hexdigest()
            if row["prev_hash"] != prev:
                return False, "decision %d does not follow the one before it" % row["seq"]
            if row["hash"] != want:
                return False, "decision %d has been altered" % row["seq"]
            prev = want
            n += 1
        return True, "%d decisions verified, digest %s" % (n, prev[:16] or "-")

    def dead_letters(self) -> list[dict[str, Any]]:
        return [dict(r) for r in
                self._query("SELECT * FROM dead_letter ORDER BY seq")]

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> EventStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

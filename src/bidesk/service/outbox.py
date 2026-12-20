"""SQLite transactional outbox for the one write integration: pushing the award recommendation to the ERP.

States: PENDING -> SENT | PENDING_RETRY | FAILED_NEEDS_HUMAN. The payload is serialized once at enqueue and the
same bytes are sent on every attempt under Idempotency-Key = idempotency_key(solicitation_id, worksheet_hash,
decision-log head), so a retry after a commit-then-timeout, or after a crash between the send and the state update,
replays the ERP's original record instead of creating a second one. The attempt counter is committed before each
send, so the five-attempt cap holds across restarts. Only 429, 503 and timeouts are retried; everything else, 409
included, goes to FAILED_NEEDS_HUMAN. Attempts on one database file are serialized in this process, the lock is never
held while waiting to retry, and a state update never overwrites SENT.
"""

import random
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx
from pydantic import AwareDatetime, JsonValue, TypeAdapter

from bidesk.contracts.base import Contract, canonical_json, sha256_hex
from bidesk.service.retry import RetryPolicy, retry_after_seconds, retry_delay

OutboxState = Literal["PENDING", "SENT", "PENDING_RETRY", "FAILED_NEEDS_HUMAN"]
AWARD_ROUTE = "/award-recommendations"
REPLAYED_HEADER = "Idempotent-Replayed"
JSON_OBJECT_ADAPTER = TypeAdapter(dict[str, JsonValue])

SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    idempotency_key TEXT PRIMARY KEY,
    solicitation_id TEXT NOT NULL,
    decision_log_head TEXT NOT NULL,
    payload TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('PENDING', 'SENT', 'PENDING_RETRY', 'FAILED_NEEDS_HUMAN')),
    attempts INTEGER NOT NULL DEFAULT 0,
    response TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox_attempts (
    idempotency_key TEXT NOT NULL REFERENCES outbox (idempotency_key),
    attempt INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    PRIMARY KEY (idempotency_key, attempt)
);
"""


def idempotency_key(solicitation_id: str, worksheet_hash: str, decision_log_head: str) -> str:
    """Distinct per worksheet: a re-review that leaves the log head unchanged, a zero-finding one for instance, must
    never replay the award drafted from the previous worksheet."""
    return sha256_hex(canonical_json([solicitation_id, worksheet_hash, decision_log_head]))


_drain_locks: dict[Path, threading.Lock] = {}
_drain_locks_guard = threading.Lock()


def _drain_lock(path: Path) -> threading.Lock:
    with _drain_locks_guard:
        return _drain_locks.setdefault(path.resolve(), threading.Lock())


class OutboxEntry(Contract):
    idempotency_key: str
    solicitation_id: str
    decision_log_head: str
    payload: dict[str, JsonValue]
    state: OutboxState
    attempts: int
    response: dict[str, JsonValue] | None
    created_at: AwareDatetime
    updated_at: AwareDatetime


class OutboxAttempt(Contract):
    """outcome is "started" until the attempt resolves; a row left at "started" marks a crash mid-send."""

    attempt: int
    started_at: AwareDatetime
    outcome: str
    detail: str | None


class OutboxConflict(Exception):
    """The same key was enqueued again with a different payload, or the payload names a different worksheet."""


class Outbox:
    def __init__(
        self,
        path: Path,
        max_attempts: int = 5,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        random_source: random.Random | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._path = path
        self._max_attempts = max_attempts
        self._retry_policy = retry_policy or RetryPolicy()
        self._sleep = sleep
        self._random_source = random_source or random.Random()
        self._now = now
        # shortcut: when an entry is next due is remembered in memory, so a restart retries a waiting entry at once
        # (one attempt early); persist a next_attempt_at column if the ERP's limits must survive restarts.
        self._not_before: dict[str, datetime] = {}
        with self._transaction() as connection:
            connection.executescript(SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=30)) as connection, connection:
            connection.row_factory = sqlite3.Row
            yield connection

    def _timestamp(self) -> str:
        return self._now().isoformat()

    def enqueue(
        self, solicitation_id: str, worksheet_hash: str, decision_log_head: str, payload: dict[str, JsonValue]
    ) -> OutboxEntry:
        """Idempotent: enqueuing the same payload again returns the existing entry in whatever state it is in."""
        if payload.get("worksheet_hash") != worksheet_hash:
            raise OutboxConflict(f"payload names worksheet {payload.get('worksheet_hash')!r}, not {worksheet_hash}")
        key = idempotency_key(solicitation_id, worksheet_hash, decision_log_head)
        payload_text = canonical_json(payload).decode()
        timestamp = self._timestamp()
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO outbox (idempotency_key, solicitation_id, decision_log_head, payload, state, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, 'PENDING', ?, ?) ON CONFLICT (idempotency_key) DO NOTHING",
                (key, solicitation_id, decision_log_head, payload_text, timestamp, timestamp),
            )
            stored = connection.execute("SELECT payload FROM outbox WHERE idempotency_key = ?", (key,)).fetchone()
        if stored["payload"] != payload_text:
            raise OutboxConflict(f"outbox entry {key} already holds a different payload")
        return self.require(key)

    def get(self, key: str) -> OutboxEntry | None:
        with self._transaction() as connection:
            row = connection.execute("SELECT * FROM outbox WHERE idempotency_key = ?", (key,)).fetchone()
        return _entry(row) if row else None

    def require(self, key: str) -> OutboxEntry:
        entry = self.get(key)
        if entry is None:
            raise KeyError(f"no outbox entry {key}")
        return entry

    def entries(self, solicitation_id: str | None = None) -> list[OutboxEntry]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM outbox WHERE ? IS NULL OR solicitation_id = ? ORDER BY created_at, idempotency_key",
                (solicitation_id, solicitation_id),
            ).fetchall()
        return [_entry(row) for row in rows]

    def attempts(self, key: str) -> list[OutboxAttempt]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT attempt, started_at, outcome, detail FROM outbox_attempts WHERE idempotency_key = ?"
                " ORDER BY attempt",
                (key,),
            ).fetchall()
        return [OutboxAttempt.model_validate(dict(row)) for row in rows]

    def deliver_due(self, client: httpx.Client, key: str | None = None) -> list[OutboxEntry]:
        """One attempt for every due PENDING and PENDING_RETRY entry, or only for `key`. Never waits: a retryable
        outcome records when the entry is next due and returns, so a later call makes the next attempt."""
        # shortcut: attempts are serialized within one process only. A second process delivering from the same file
        # stays harmless to the ERP (the same key replays, SENT is never overwritten) but can over-count attempts; add
        # a lease column before delivering from several processes.
        with _drain_lock(self._path):
            return [self._attempt(client, due_key)[0] for due_key in self._due_keys(key)]

    def drain(self, client: httpx.Client) -> list[OutboxEntry]:
        """Delivers every due entry until it settles or waits on a Retry-After longer than the policy allows,
        sleeping out shorter waits with the lock released. It blocks for whole retry sequences, so it suits a
        scripted run; the service calls deliver_due. Safe to kill at any point and run again."""
        settled: list[OutboxEntry] = []
        for key in self._due_keys():
            while True:
                with _drain_lock(self._path):
                    entry, wait_seconds = self._attempt(client, key)
                if wait_seconds is None:
                    break
                self._sleep(wait_seconds)
            settled.append(entry)
        return settled

    def _due_keys(self, key: str | None = None) -> list[str]:
        now = self._now()
        return [
            entry.idempotency_key
            for entry in self.entries()
            if (key is None or entry.idempotency_key == key)
            and entry.state in ("PENDING", "PENDING_RETRY")
            and self._not_before.get(entry.idempotency_key, now) <= now
        ]

    def _attempt(self, client: httpx.Client, key: str) -> tuple[OutboxEntry, float | None]:
        """One send. Returns the entry and, when it should be retried within the policy, the seconds to wait first.
        Every retryable outcome records when the entry is next due; a longer Retry-After keeps it waiting until then."""
        entry = self.require(key)
        if entry.state not in ("PENDING", "PENDING_RETRY"):
            return entry, None
        if entry.attempts >= self._max_attempts:
            return self._resolve(key, entry.attempts, "FAILED_NEEDS_HUMAN", "abandoned", "attempt budget spent"), None
        attempt = self._begin_attempt(key)
        if attempt is None:
            return self.require(key), None
        response: httpx.Response | None = None
        try:
            response = client.post(
                AWARD_ROUTE,
                content=canonical_json(entry.payload),
                headers={"Idempotency-Key": key, "Content-Type": "application/json"},
            )
        except httpx.TimeoutException as error:
            entry = self._resolve_retryable(key, attempt, "timeout", str(error))
        except httpx.TransportError as error:
            return self._resolve(key, attempt, "FAILED_NEEDS_HUMAN", type(error).__name__, str(error)), None
        else:
            entry = self._resolve_response(key, attempt, response)
        if entry.state != "PENDING_RETRY":
            return entry, None
        delay = retry_delay(self._retry_policy, attempt - 1, response, self._random_source)
        retry_after = retry_after_seconds(response) if response is not None else None
        self._not_before[key] = self._now() + timedelta(seconds=delay if delay is not None else retry_after or 0)
        return entry, delay

    def _begin_attempt(self, key: str) -> int | None:
        """The attempt number, or None when the entry is no longer due (another process resolved it)."""
        with self._transaction() as connection:
            updated = connection.execute(
                "UPDATE outbox SET attempts = attempts + 1, updated_at = ?"
                " WHERE idempotency_key = ? AND state IN ('PENDING', 'PENDING_RETRY')",
                (self._timestamp(), key),
            )
            if updated.rowcount == 0:
                return None
            attempt: int = connection.execute(
                "SELECT attempts FROM outbox WHERE idempotency_key = ?", (key,)
            ).fetchone()["attempts"]
            connection.execute(
                "INSERT INTO outbox_attempts (idempotency_key, attempt, started_at, outcome)"
                " VALUES (?, ?, ?, 'started')",
                (key, attempt, self._timestamp()),
            )
        return attempt

    def _resolve_response(self, key: str, attempt: int, response: httpx.Response) -> OutboxEntry:
        status = response.status_code
        if status in (200, 201):
            detail = "replayed by ERP" if response.headers.get(REPLAYED_HEADER) == "true" else None
            return self._resolve(
                key, attempt, "SENT", str(status), detail, JSON_OBJECT_ADAPTER.validate_json(response.content)
            )
        if status in self._retry_policy.retry_statuses:
            return self._resolve_retryable(key, attempt, str(status), response.text)
        return self._resolve(key, attempt, "FAILED_NEEDS_HUMAN", str(status), response.text)

    def _resolve_retryable(self, key: str, attempt: int, outcome: str, detail: str) -> OutboxEntry:
        state: OutboxState = "PENDING_RETRY" if attempt < self._max_attempts else "FAILED_NEEDS_HUMAN"
        return self._resolve(key, attempt, state, outcome, detail)

    def _resolve(
        self,
        key: str,
        attempt: int,
        state: OutboxState,
        outcome: str,
        detail: str | None,
        response: dict[str, JsonValue] | None = None,
    ) -> OutboxEntry:
        with self._transaction() as connection:
            connection.execute(
                "UPDATE outbox SET state = ?, response = ?, updated_at = ?"
                " WHERE idempotency_key = ? AND state != 'SENT'",
                (state, canonical_json(response).decode() if response is not None else None, self._timestamp(), key),
            )
            connection.execute(
                "UPDATE outbox_attempts SET outcome = ?, detail = ? WHERE idempotency_key = ? AND attempt = ?",
                (outcome, detail, key, attempt),
            )
        return self.require(key)


def _entry(row: sqlite3.Row) -> OutboxEntry:
    return OutboxEntry(
        idempotency_key=row["idempotency_key"],
        solicitation_id=row["solicitation_id"],
        decision_log_head=row["decision_log_head"],
        payload=JSON_OBJECT_ADAPTER.validate_json(row["payload"]),
        state=row["state"],
        attempts=row["attempts"],
        response=JSON_OBJECT_ADAPTER.validate_json(row["response"]) if row["response"] else None,
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )

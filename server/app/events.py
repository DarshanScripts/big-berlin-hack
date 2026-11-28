from __future__ import annotations

import asyncio
import json
import sqlite3
from collections import defaultdict
from typing import Any

from app.contracts import SseEventEnvelope, SseEventType, to_rfc3339, utc_now
from app.db import Database, new_id


class EventBroker:
    def __init__(self, db: Database, max_persisted_replay: int = 500) -> None:
        self.db = db
        self.max_persisted_replay = max_persisted_replay
        self._subscribers: dict[str, set[asyncio.Queue[tuple[str | None, SseEventEnvelope]]]] = (
            defaultdict(set)
        )
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def record_sse_event(
        self,
        conn: sqlite3.Connection,
        *,
        org_id: str,
        case_id: str,
        event_type: SseEventType,
        data: dict[str, Any],
        event_id: str | None = None,
        occurred_at: str | None = None,
    ) -> tuple[str, SseEventEnvelope]:
        eid = event_id or new_id("sse")
        ts = occurred_at or to_rfc3339(utc_now()) or ""
        cursor = conn.execute(
            """
            INSERT INTO sse_events(event_id, case_id, org_id, event_type, occurred_at, data_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (eid, case_id, org_id, event_type, ts, json.dumps(data)),
        )
        stream_id = str(cursor.lastrowid)
        envelope = SseEventEnvelope(
            event_id=eid,
            type=event_type,
            case_id=case_id,
            occurred_at=ts,
            data=data,
        )
        return stream_id, envelope

    def publish(self, case_id: str, stream_id: str | None, envelope: SseEventEnvelope) -> None:
        queues = list(self._subscribers.get(case_id, ()))
        if not queues:
            return
        for queue in queues:
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._offer, queue, (stream_id, envelope))
            else:
                self._offer(queue, (stream_id, envelope))

    def publish_transient(
        self,
        case_id: str,
        event_type: SseEventType,
        data: dict[str, Any],
    ) -> SseEventEnvelope:
        envelope = SseEventEnvelope(
            event_id=None,
            type=event_type,
            case_id=case_id,
            occurred_at=to_rfc3339(utc_now()) or "",
            data=data,
        )
        self.publish(case_id, None, envelope)
        return envelope

    @staticmethod
    def _offer(
        queue: asyncio.Queue[tuple[str | None, SseEventEnvelope]],
        item: tuple[str | None, SseEventEnvelope],
    ) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def subscribe(self, case_id: str) -> asyncio.Queue[tuple[str | None, SseEventEnvelope]]:
        queue: asyncio.Queue[tuple[str | None, SseEventEnvelope]] = asyncio.Queue(maxsize=256)
        self._subscribers[case_id].add(queue)
        return queue

    def unsubscribe(
        self, case_id: str, queue: asyncio.Queue[tuple[str | None, SseEventEnvelope]]
    ) -> None:
        subs = self._subscribers.get(case_id)
        if subs and queue in subs:
            subs.remove(queue)
            if not subs:
                self._subscribers.pop(case_id, None)

    def replay_since(
        self, org_id: str, case_id: str, last_event_id: str | None
    ) -> tuple[bool, list[tuple[str, SseEventEnvelope]]]:
        with self.db.read() as conn:
            if not last_event_id:
                rows = conn.execute(
                    """
                    SELECT seq, event_id, event_type, occurred_at, data_json
                    FROM sse_events
                    WHERE org_id = ? AND case_id = ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (org_id, case_id, self.max_persisted_replay),
                ).fetchall()
                return False, [self._row_to_item(case_id, row) for row in rows]

            seq_cursor: int | None = None
            if last_event_id.isdigit():
                row = conn.execute(
                    "SELECT seq FROM sse_events WHERE org_id = ? AND case_id = ? AND seq = ?",
                    (org_id, case_id, int(last_event_id)),
                ).fetchone()
                if row is not None:
                    seq_cursor = int(row["seq"])
            else:
                row = conn.execute(
                    "SELECT seq FROM sse_events WHERE org_id = ? AND case_id = ? AND event_id = ?",
                    (org_id, case_id, last_event_id),
                ).fetchone()
                if row is not None:
                    seq_cursor = int(row["seq"])

            if seq_cursor is None:
                return True, []

            rows = conn.execute(
                """
                SELECT seq, event_id, event_type, occurred_at, data_json
                FROM sse_events
                WHERE org_id = ? AND case_id = ? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (org_id, case_id, seq_cursor, self.max_persisted_replay),
            ).fetchall()
            return False, [self._row_to_item(case_id, row) for row in rows]

    @staticmethod
    def _row_to_item(case_id: str, row: sqlite3.Row) -> tuple[str, SseEventEnvelope]:
        return (
            str(row["seq"]),
            SseEventEnvelope(
                event_id=row["event_id"],
                type=row["event_type"],
                case_id=case_id,
                occurred_at=row["occurred_at"],
                data=json.loads(row["data_json"]),
            ),
        )

    @staticmethod
    def format_sse(stream_id: str | None, envelope: SseEventEnvelope) -> str:
        lines: list[str] = []
        if stream_id is not None:
            lines.append(f"id: {stream_id}")
        lines.append(f"event: {envelope.type}")
        lines.append(f"data: {envelope.model_dump_json(by_alias=True)}")
        return "\n".join(lines) + "\n\n"

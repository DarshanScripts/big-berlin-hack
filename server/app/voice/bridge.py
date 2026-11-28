from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from fastapi import WebSocket

from app.assistant.executor import CaseEventExecutor
from app.case_service import CaseService, redact_text
from app.config import Settings
from app.contracts import TranscriptSegment, to_rfc3339, utc_now
from app.db import Database, new_id
from app.events import EventBroker
from app.voice.gradium_adapter import GradiumSpeechAdapter

MAX_AUDIO_FRAME_BYTES = 32768


@dataclass
class ActiveCallMedia:
    call_id: str
    external_ws: WebSocket | None = None
    staff_ws: WebSocket | None = None
    mode: str = "autonomous"
    tts_task: asyncio.Task[None] | None = None
    suggestion_task: asyncio.Task[None] | None = None
    stt_queues: dict[str, asyncio.Queue[bytes | None]] = field(default_factory=dict)
    stt_tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    sequence: int = 0
    buffer_cleared_count: int = 0
    relayed_to_staff_bytes: int = 0
    relayed_to_external_bytes: int = 0


class VoiceBridgeManager:
    def __init__(
        self,
        db: Database,
        broker: EventBroker,
        settings: Settings,
        case_service: CaseService,
        executor: CaseEventExecutor,
        speech: GradiumSpeechAdapter,
    ) -> None:
        self.db = db
        self.broker = broker
        self.settings = settings
        self.case_service = case_service
        self.executor = executor
        self.speech = speech
        self._sessions: dict[str, ActiveCallMedia] = {}

    def get_session(self, call_id: str) -> ActiveCallMedia:
        if call_id not in self._sessions:
            self._sessions[call_id] = ActiveCallMedia(call_id=call_id)
        return self._sessions[call_id]

    async def attach_leg(self, call_id: str, leg_role: str, ws: WebSocket) -> ActiveCallMedia:
        session = self.get_session(call_id)
        with self.db.read() as conn:
            row = conn.execute("SELECT mode FROM calls WHERE call_id = ?", (call_id,)).fetchone()
        if row:
            session.mode = row["mode"]

        if leg_role == "external":
            session.external_ws = ws
            if session.mode in ("autonomous", "staff_assist"):
                self._start_stt(session, "caller")
        elif leg_role == "staff":
            session.staff_ws = ws
            await self.cutover_to_staff(call_id, session.mode)
        return session

    async def cutover_to_staff(self, call_id: str, target_mode: str) -> None:
        session = self.get_session(call_id)
        session.mode = target_mode

        if session.tts_task is not None and not session.tts_task.done():
            session.tts_task.cancel()
            try:
                await session.tts_task
            except (asyncio.CancelledError, Exception):
                pass
            session.tts_task = None

        if session.external_ws is not None:
            try:
                await session.external_ws.send_text(json.dumps({"action": "clear"}))
                session.buffer_cleared_count += 1
            except Exception:
                pass

        if target_mode == "staff_assist":
            self._start_stt(session, "caller")
            self._start_stt(session, "staff")
        else:
            self.pause_assist(call_id)

    def pause_assist(self, call_id: str) -> None:
        session = self._sessions.get(call_id)
        if session is None:
            return
        session.mode = "staff_only"
        if session.suggestion_task is not None and not session.suggestion_task.done():
            session.suggestion_task.cancel()
            session.suggestion_task = None
        for speaker, q in list(session.stt_queues.items()):
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass
            session.stt_queues.pop(speaker, None)
        for speaker, task in list(session.stt_tasks.items()):
            if not task.done():
                task.cancel()
            session.stt_tasks.pop(speaker, None)

    async def handle_audio_frame(self, call_id: str, leg_role: str, frame: bytes) -> None:
        if not frame or len(frame) > MAX_AUDIO_FRAME_BYTES:
            return
        session = self._sessions.get(call_id)
        if session is None:
            return

        if session.mode in ("staff_assist", "staff_only"):
            if leg_role == "external" and session.staff_ws is not None:
                try:
                    await session.staff_ws.send_bytes(frame)
                    session.relayed_to_staff_bytes += len(frame)
                except Exception:
                    pass
            elif leg_role == "staff" and session.external_ws is not None:
                try:
                    await session.external_ws.send_bytes(frame)
                    session.relayed_to_external_bytes += len(frame)
                except Exception:
                    pass

        if session.mode in ("autonomous", "staff_assist"):
            speaker = "caller" if leg_role == "external" else "staff"
            queue = session.stt_queues.get(speaker)
            if queue is not None:
                try:
                    queue.put_nowait(frame)
                except asyncio.QueueFull:
                    pass

    async def speak_autonomous(self, call_id: str, text: str) -> bool:
        session = self.get_session(call_id)
        if session.mode != "autonomous" or session.external_ws is None:
            return False

        async def _stream() -> None:
            assert session.external_ws is not None
            async for pcm_chunk in self.speech.synthesize_pcm16k_chunks(text):
                if session.mode != "autonomous":
                    return
                await session.external_ws.send_bytes(pcm_chunk)
                await asyncio.sleep(0)

        if session.tts_task and not session.tts_task.done():
            session.tts_task.cancel()
        session.tts_task = asyncio.create_task(_stream())
        try:
            await session.tts_task
            return True
        except asyncio.CancelledError:
            return False

    async def handle_transcript_segment(
        self,
        *,
        call_id: str,
        speaker: str,
        text: str,
        is_final: bool,
    ) -> TranscriptSegment | None:
        session = self.get_session(call_id)
        with self.db.read() as conn:
            call_row = conn.execute(
                "SELECT org_id, case_id, mode, consent_json FROM calls WHERE call_id = ?",
                (call_id,),
            ).fetchone()
        if call_row is None or call_row["mode"] in ("staff_only", "ended"):
            return None

        consent = json.loads(call_row["consent_json"])
        caller_ok = bool(consent.get("caller", {}).get("transcription"))
        if not caller_ok:
            return None
        if call_row["mode"] == "staff_assist":
            staff_ok = bool(consent.get("staff", {}).get("transcription"))
            if not staff_ok:
                return None

        session.sequence += 1
        now = utc_now()
        now_iso = to_rfc3339(now) or ""
        redacted = redact_text(text)
        segment = TranscriptSegment(
            segment_id=new_id("seg"),
            call_id=call_id,
            speaker=speaker,  # type: ignore[arg-type]
            sequence=session.sequence,
            occurred_at=now_iso,
            text=redacted,
            is_final=is_final,
        )

        case_id = call_row["case_id"]
        if not is_final:
            if case_id:
                self.broker.publish_transient(
                    case_id,
                    "transcript.segment",
                    segment.model_dump(by_alias=True),
                )
            return segment

        retention_until = to_rfc3339(
            now + timedelta(days=self.settings.transcript_retention_days)
        ) or now_iso
        published: list[tuple[str, str | None, Any]] = []
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO transcript_segments(
                    segment_id, call_id, case_id, org_id, speaker, sequence,
                    occurred_at, text, is_final, retention_until
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    segment.segment_id,
                    call_id,
                    case_id,
                    call_row["org_id"],
                    speaker,
                    segment.sequence,
                    now_iso,
                    redacted,
                    retention_until,
                ),
            )
            if case_id:
                stream_id, env = self.broker.record_sse_event(
                    conn,
                    org_id=call_row["org_id"],
                    case_id=case_id,
                    event_type="transcript.segment",
                    data=segment.model_dump(by_alias=True),
                    occurred_at=now_iso,
                )
                published.append((case_id, stream_id, env))

        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)

        if call_row["mode"] == "staff_assist" and case_id:
            if session.suggestion_task and not session.suggestion_task.done():
                session.suggestion_task.cancel()
            session.suggestion_task = asyncio.create_task(
                self._run_suggestion_safe(
                    org_id=call_row["org_id"],
                    case_id=case_id,
                    call_id=call_id,
                    segment_id=segment.segment_id,
                    text=redacted,
                )
            )
            await session.suggestion_task

        elif call_row["mode"] == "autonomous" and speaker == "caller":
            await self._handle_autonomous_caller_turn(
                org_id=call_row["org_id"],
                call_id=call_id,
                case_id=case_id,
                text=redacted,
                segment_id=segment.segment_id,
            )

        return segment

    async def _run_suggestion_safe(
        self,
        *,
        org_id: str,
        case_id: str,
        call_id: str,
        segment_id: str,
        text: str,
    ) -> None:
        try:
            with self.db.read() as conn:
                row = conn.execute("SELECT mode FROM calls WHERE call_id = ?", (call_id,)).fetchone()
            if row is None or row["mode"] != "staff_assist":
                return
            await self.executor.generate_live_suggestion(
                org_id=org_id,
                case_id=case_id,
                call_id=call_id,
                question=text,
                final_segment_id=segment_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            return

    async def _handle_autonomous_caller_turn(
        self,
        *,
        org_id: str,
        call_id: str,
        case_id: str | None,
        text: str,
        segment_id: str,
    ) -> None:
        now_iso = to_rfc3339(utc_now()) or ""
        if case_id is None:
            with self.db.read() as conn:
                c_row = conn.execute(
                    "SELECT verified_reservation_id FROM calls WHERE call_id = ?",
                    (call_id,),
                ).fetchone()
            if c_row is None or not c_row["verified_reservation_id"]:
                return
            from app.contracts import CreateGuestCaseRequest, SessionIdentity

            identity = SessionIdentity(
                role="guest",
                org_id=org_id,
                reservation_id=c_row["verified_reservation_id"],
            )
            _, created = self.case_service.create_guest_case(
                identity,
                CreateGuestCaseRequest(
                    request_id=f"call_open:{call_id}",
                    issue_type="phone",
                    text=text,
                ),
            )
            case_id = created.case_id
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE calls SET case_id = ?, version = version + 1, updated_at = ? WHERE call_id = ?",
                    (case_id, now_iso, call_id),
                )
        else:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, 'guest', 'guest', 'phone_turn', ?, '[]')
                    """,
                    (
                        segment_id,
                        case_id,
                        org_id,
                        f"voice:{segment_id}",
                        now_iso,
                        json.dumps({"text": text, "channel": "phone", "callId": call_id}),
                    ),
                )

        proposal = self.executor.process_case_trigger(
            org_id=org_id,
            case_id=case_id,
            trigger_event_id=segment_id,
            channel="phone",
            mode="autonomous",
        )
        if proposal is None:
            return
        if proposal.action.type == "request_handoff":
            await self.transition_to_handoff_pending(
                org_id=org_id,
                call_id=call_id,
                case_id=case_id,
                reason=proposal.action.data.reason,
                evidence_ids=proposal.evidence_ids,
            )
        if proposal.reply_draft:
            await self.speak_autonomous(call_id, proposal.reply_draft)

    async def transition_to_handoff_pending(
        self,
        *,
        org_id: str,
        call_id: str,
        case_id: str | None,
        reason: str,
        evidence_ids: list[str],
    ) -> None:
        now_iso = to_rfc3339(utc_now()) or ""
        summary = f"Handoff requested ({reason})."
        published: list[tuple[str, str | None, Any]] = []
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE calls
                SET mode = 'handoff_pending', summary = ?, evidence_ids_json = ?,
                    version = version + 1, updated_at = ?
                WHERE call_id = ?
                """,
                (summary, json.dumps(evidence_ids), now_iso, call_id),
            )
            if case_id:
                call_rec = self.case_service._load_call_record(conn, call_id)
                sid, env = self.broker.record_sse_event(
                    conn,
                    org_id=org_id,
                    case_id=case_id,
                    event_type="handoff.requested",
                    data={
                        "callId": call_id,
                        "caseId": case_id,
                        "version": call_rec.version,
                        "mode": "handoff_pending",
                        "summary": summary,
                        "evidenceIds": evidence_ids,
                    },
                    occurred_at=now_iso,
                )
                published.append((case_id, sid, env))
        session = self.get_session(call_id)
        session.mode = "handoff_pending"
        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)

    def handle_staff_no_answer(self, call_id: str, reason: str = "staff_no_answer") -> str | None:
        now = utc_now()
        now_iso = to_rfc3339(now) or ""
        due_iso = to_rfc3339(now + timedelta(minutes=15)) or now_iso
        published: list[tuple[str, str | None, Any]] = []
        work_id: str | None = None
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM calls WHERE call_id = ?", (call_id,)).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE calls
                SET mode = 'handoff_pending', staff_id = NULL, staff_leg_uuid = NULL,
                    terminal_reason = ?, version = version + 1, updated_at = ?
                WHERE call_id = ?
                """,
                (reason, now_iso, call_id),
            )
            if row["case_id"]:
                work_id = self.case_service.upsert_work_item(
                    conn,
                    org_id=row["org_id"],
                    case_id=row["case_id"],
                    incident_id=f"inc_callback_{call_id}",
                    scope="reservation",
                    scope_id=row["verified_reservation_id"] or row["case_id"],
                    kind="guest_callback",
                    owner_team=row["assigned_team"],
                    due_at=due_iso,
                    blocking=True,
                )
                conn.execute(
                    """
                    INSERT INTO case_events(
                        event_id, case_id, org_id, source_key, occurred_at, actor,
                        visibility, kind, data_json, evidence_ids_json
                    ) VALUES (?, ?, ?, ?, ?, 'system', 'guest', 'callback_scheduled', ?, '[]')
                    """,
                    (
                        new_id("evt"),
                        row["case_id"],
                        row["org_id"],
                        f"callback:{call_id}:{reason}",
                        now_iso,
                        json.dumps(
                            {
                                "text": "No team member was able to join right away. We scheduled a priority callback for you.",
                                "workId": work_id,
                                "reason": reason,
                            }
                        ),
                    ),
                )
                call_rec = self.case_service._load_call_record(conn, call_id)
                sid, env = self.broker.record_sse_event(
                    conn,
                    org_id=row["org_id"],
                    case_id=row["case_id"],
                    event_type="call.state",
                    data=call_rec.model_dump(by_alias=True),
                    occurred_at=now_iso,
                )
                published.append((row["case_id"], sid, env))
        for cid, sid, env in published:
            self.broker.publish(cid, sid, env)
        return work_id

    async def detach_leg(self, call_id: str, leg_role: str) -> None:
        session = self._sessions.get(call_id)
        if session is None:
            return
        if leg_role == "external":
            session.external_ws = None
        else:
            session.staff_ws = None

        if session.external_ws is None and session.staff_ws is None:
            self.pause_assist(call_id)
            self._sessions.pop(call_id, None)
            now_iso = to_rfc3339(utc_now()) or ""
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE calls
                    SET mode = 'ended', terminal_reason = COALESCE(terminal_reason, 'normal_hangup'),
                        version = version + 1, updated_at = ?
                    WHERE call_id = ? AND mode != 'ended'
                    """,
                    (now_iso, call_id),
                )

    def _start_stt(self, session: ActiveCallMedia, speaker: str) -> None:
        if speaker in session.stt_tasks and not session.stt_tasks[speaker].done():
            return
        q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=128)
        session.stt_queues[speaker] = q

        async def _cb(text: str, is_final: bool) -> None:
            await self.handle_transcript_segment(
                call_id=session.call_id,
                speaker=speaker,
                text=text,
                is_final=is_final,
            )

        session.stt_tasks[speaker] = asyncio.create_task(self.speech.run_stt_stream(q, _cb))

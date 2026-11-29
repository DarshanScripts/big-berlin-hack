from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from app.store import Problem, new_id, now, settings, transaction
from app.voice.dtmf import InbandDtmfDecoder
from app.voice.gradium_adapter import GradiumSpeechAdapter
from app.voice.livekit_bridge import LiveKitSipBridge
from app.voice.playbooks import (
    boiler_fault_reply,
    build_call_suggestion,
    classify_issue,
    draft_autonomous_reply,
    redact_text,
)
from app.voice.vonage import (
    VonageVoiceClient,
    consume_media_token,
    issue_media_token,
    ncco_collect_consent,
    ncco_connect_websocket,
    ncco_inbound_disclosure,
    ncco_outbound_disclosure,
    verify_vonage_signature,
)

MAX_AUDIO_FRAME_BYTES = 32768


@dataclass
class VoiceCallSession:
    call_id: str
    org_id: str
    case_id: str | None = None
    reservation_id: str | None = None
    mode: str = "intake"
    version: int = 1
    summary: str = "Inbound caller."
    evidence_ids: list[str] = field(default_factory=list)
    caller_consented: bool = False
    staff_allow_live_assist: bool = False
    external_leg_uuid: str | None = None
    staff_leg_uuid: str | None = None
    external_leg_token: str | None = None
    staff_leg_token: str | None = None
    staff_bridge_uri: str | None = None
    staff_connect_actions: list[dict[str, Any]] | None = None
    outbound_job_id: str | None = None
    outbound_purpose: str | None = None
    outbound_message: str | None = None
    external_ws: WebSocket | None = None
    staff_ws: WebSocket | None = None
    tts_task: asyncio.Task[None] | None = None
    suggestion_task: asyncio.Task[None] | None = None
    stt_queues: dict[str, asyncio.Queue[bytes | None]] = field(default_factory=dict)
    stt_tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    stt_last_start: dict[str, float] = field(default_factory=dict)
    sequence: int = 0
    buffer_cleared_count: int = 0
    dtmf_decoder: InbandDtmfDecoder = field(default_factory=InbandDtmfDecoder)
    inband_digits: str = ""
    transport: str = "ws"
    livekit_room: str | None = None
    livekit_bridge_trunk_id: str | None = None
    livekit_bridge_rule_id: str | None = None


log = logging.getLogger(__name__)

SPOKEN_DIGITS = {
    "zero": "0", "oh": "0", "o": "0",
    "one": "1", "won": "1",
    "two": "2", "to": "2", "too": "2",
    "three": "3", "tree": "3",
    "four": "4", "for": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8", "ate": "8",
    "nine": "9",
}


def _spoken_to_digits(text: str) -> str:
    digits: list[str] = []
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        if token.isdigit():
            digits.append(token)
        elif token in SPOKEN_DIGITS:
            digits.append(SPOKEN_DIGITS[token])
    return "".join(digits)


def _extract_input_digits(payload: dict[str, Any], *, allow_yes_no: bool = False) -> str:
    dtmf = payload.get("dtmf") or {}
    raw_dtmf = str(dtmf.get("digits") if isinstance(dtmf, dict) else dtmf or "")
    cleaned = re.sub(r"[^0-9]", "", raw_dtmf)
    if cleaned:
        return cleaned
    speech = payload.get("speech") or {}
    results = speech.get("results") if isinstance(speech, dict) else []
    if not isinstance(results, list) or not results:
        return ""
    text = str((results[0] or {}).get("text") or "").lower().strip()
    if not text:
        return ""
    if allow_yes_no:
        if any(w in text.split() for w in ("yes", "accept", "agree", "confirm", "yeah", "ok", "okay")):
            return "1"
        if any(w in text.split() for w in ("no", "decline", "cancel", "nope")):
            return "2"
    digits: list[str] = []
    for token in re.findall(r"[a-z0-9]+", text):
        if token.isdigit():
            digits.append(token)
        elif token in SPOKEN_DIGITS:
            digits.append(SPOKEN_DIGITS[token])
    return "".join(digits)


class VoiceService:
    def __init__(
        self,
        app: FastAPI,
        *,
        vonage_client: VonageVoiceClient | None = None,
        speech: GradiumSpeechAdapter | None = None,
        livekit_bridge: LiveKitSipBridge | None = None,
        enable_llm: bool = True,
    ) -> None:
        self.app = app
        self.vonage = vonage_client or VonageVoiceClient()
        self.speech = speech or GradiumSpeechAdapter()
        self.livekit = livekit_bridge or LiveKitSipBridge()
        self.enable_llm = enable_llm
        self.sessions: dict[str, VoiceCallSession] = {}
        self.by_leg_token: dict[str, str] = {}
        self.by_leg_uuid: dict[str, str] = {}
        self._seen_events: set[str] = set()

    def _wss_base(self) -> str:
        parsed = urlparse(settings.public_webhook_base_url)
        scheme = "wss" if parsed.scheme in ("https", "wss") else "ws"
        return f"{scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"

    def _client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {settings.voice_service_token}"}
        if settings.voice_case_api_url:
            return httpx.AsyncClient(
                base_url=settings.voice_case_api_url.rstrip("/"),
                headers=headers,
                timeout=15.0,
            )
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://voice.internal",
            headers=headers,
            timeout=15.0,
        )

    async def poll_loop(self) -> None:
        while True:
            if not settings.enable_voice_worker or not settings.voice_service_token:
                await asyncio.sleep(0.5)
                continue
            try:
                claimed = await self.process_next_job()
            except asyncio.CancelledError:
                raise
            except Exception:
                claimed = False
            if not claimed:
                await asyncio.sleep(0.35)

    async def process_next_job(self) -> bool:
        if not settings.voice_service_token:
            return False
        async with self._client() as client:
            resp = await client.post("/api/internal/voice/jobs/claim")
            if resp.status_code != 200:
                return False
            job = resp.json()
            if not job:
                return False
            job_id = job["jobId"]
            kind = job["kind"]
            case_id = job["caseId"]
            org_id = job["orgId"]
            payload = job["payload"]
            status = "done"
            try:
                if kind == "assistant_turn":
                    await self._handle_assistant_turn(client, org_id, case_id, payload)
                elif kind == "accept_call":
                    await self._handle_accept_call_job(client, org_id, case_id, payload)
                elif kind == "pause_assist":
                    self._pause_session_assist(payload["callId"])
                elif kind == "request_lookup":
                    await self._handle_request_lookup_job(client, org_id, case_id, payload)
                elif kind == "outbound_phone":
                    status = await self._handle_outbound_phone_job(client, job_id, org_id, case_id, payload)
            except Exception:
                log.exception("Voice job failed id=%s kind=%s", job_id, kind)
                status = "failed"
            await client.post(
                f"/api/internal/voice/jobs/{job_id}/finish",
                json={"status": status},
            )
            return True

    async def _handle_assistant_turn(
        self,
        client: httpx.AsyncClient,
        org_id: str,
        case_id: str,
        payload: dict[str, Any],
    ) -> None:
        case_resp = await client.get(f"/api/internal/voice/cases/{case_id}", params={"orgId": org_id})
        if case_resp.status_code != 200:
            return
        snapshot = case_resp.json()
        if snapshot.get("replyOwner") != "assistant" or snapshot.get("status") == "closed":
            return
        inbound_msgs = [
            m for m in snapshot.get("messages", [])
            if m.get("direction") == "inbound" and m.get("channel") != "phone"
        ]
        if not inbound_msgs:
            return
        latest_text = inbound_msgs[-1]["text"]

        ev_resp = await client.post(
            f"/api/internal/voice/cases/{case_id}/evidence",
            json={"orgId": org_id, "query": latest_text or "support"},
        )
        version = snapshot["version"]
        combined_evidence = list(snapshot.get("evidence", []))
        if ev_resp.status_code == 200:
            ev_data = ev_resp.json()
            version = ev_data["version"]
            known = {e["evidenceId"] for e in combined_evidence}
            for e in ev_data.get("evidence", []):
                if e["evidenceId"] not in known:
                    combined_evidence.append(e)

        reply_text, handoff_reason, cited = draft_autonomous_reply(
            case_snapshot=snapshot,
            evidence=combined_evidence,
            latest_guest_text=latest_text,
            enable_llm=self.enable_llm,
        )
        await client.post(
            f"/api/internal/voice/cases/{case_id}/reply",
            json={
                "orgId": org_id,
                "requestId": f"reply:{payload.get('eventId', new_id())}",
                "expectedVersion": version,
                "text": reply_text,
            },
        )
        if handoff_reason:
            call_id = (snapshot.get("activeCall") or {}).get("callId")
            if call_id and call_id in self.sessions:
                await self._request_handoff(client, self.sessions[call_id], handoff_reason, cited)

    async def _handle_accept_call_job(
        self,
        client: httpx.AsyncClient,
        org_id: str,
        case_id: str,
        payload: dict[str, Any],
    ) -> None:
        call_id = payload["callId"]
        staff_id = payload["staffId"]
        allow_live = bool(payload.get("allowLiveAssist", False))
        version = int(payload["version"])

        session = self.sessions.get(call_id)
        if session is None:
            session = VoiceCallSession(
                call_id=call_id,
                org_id=org_id,
                case_id=case_id,
                mode="handoff_pending",
                version=version,
                caller_consented=True,
            )
            self.sessions[call_id] = session
        session.version = max(session.version, version)
        session.staff_allow_live_assist = allow_live

        phone_resp = await client.get(
            f"/api/internal/voice/staff/{staff_id}/phone",
            params={"orgId": org_id},
        )
        if phone_resp.status_code != 200:
            await self._publish_staff_callback(client, session, "staff_phone_missing")
            return

        staff_phone = phone_resp.json()["phone"]
        staff_token = secrets.token_urlsafe(18)
        if session.staff_leg_token:
            self.by_leg_token.pop(session.staff_leg_token, None)
        if session.staff_leg_uuid:
            self.by_leg_uuid.pop(session.staff_leg_uuid, None)
        session.staff_leg_uuid = None
        session.staff_leg_token = staff_token
        session.staff_connect_actions = None
        self.by_leg_token[staff_token] = call_id
        try:
            if session.livekit_room:
                if not self.livekit.is_configured:
                    raise RuntimeError("LiveKit is unavailable for staff handoff.")
                route = await self.livekit.create_direct_room_bridge(
                    room_name=session.livekit_room,
                    allowed_caller=settings.vonage_voice_number,
                )
                session.livekit_bridge_trunk_id = route["trunkId"]
                session.livekit_bridge_rule_id = route["ruleId"]
                session.staff_bridge_uri = route["sipUri"]
                await self.livekit.send_room_control(
                    session.livekit_room,
                    {
                        "type": "staff_accepting",
                        "callId": call_id,
                        "staffId": staff_id,
                        "allowLiveAssist": allow_live,
                        "version": session.version,
                    },
                )
            result = await self.vonage.dial_staff(to_number=staff_phone, leg_token=staff_token)
        except (httpx.HTTPError, RuntimeError):
            await self._finish_staff_attempt(client, session, "staff_dial_failed")
            raise
        if session.staff_leg_token != staff_token:
            return
        if result.get("providerId"):
            session.staff_leg_uuid = str(result["providerId"])
            self.by_leg_uuid[session.staff_leg_uuid] = call_id
        elif not session.staff_leg_uuid:
            await self._finish_staff_attempt(client, session, "staff_dial_unconfirmed")

    async def _handle_request_lookup_job(
        self,
        client: httpx.AsyncClient,
        org_id: str,
        case_id: str,
        payload: dict[str, Any],
    ) -> None:
        call_id = payload["callId"]
        question = payload["question"]
        await self._publish_suggestion(client, org_id, case_id, call_id, question, None)

    async def _handle_outbound_phone_job(
        self,
        client: httpx.AsyncClient,
        job_id: str,
        org_id: str,
        case_id: str,
        payload: dict[str, Any],
    ) -> str:
        contact_id = payload["contactId"]
        purpose = payload.get("purpose", "support follow-up")
        message = payload.get("message", "")

        c_resp = await client.get(
            f"/api/internal/voice/cases/{case_id}/contacts/{contact_id}",
            params={"orgId": org_id},
        )
        if c_resp.status_code != 200:
            await client.post(
                f"/api/internal/voice/jobs/{job_id}/progress",
                json={"orgId": org_id, "requestId": f"prog:{job_id}:fail", "status": "failed"},
            )
            return "failed"

        to_number = c_resp.json()["phone"]
        leg_token = secrets.token_urlsafe(18)
        call_id = f"call-out-{new_id()[:10]}"
        session = VoiceCallSession(
            call_id=call_id,
            org_id=org_id,
            case_id=case_id,
            mode="intake",
            external_leg_token=leg_token,
            outbound_job_id=job_id,
            outbound_purpose=purpose,
            outbound_message=message,
            transport="livekit" if self.livekit.is_configured else "ws",
        )
        self.sessions[call_id] = session
        self.by_leg_token[leg_token] = call_id
        if self.livekit.is_configured:
            meta = json.dumps(
                {
                    "mode": "outbound_case",
                    "callId": call_id,
                    "jobId": job_id,
                    "orgId": org_id,
                    "caseId": case_id,
                    "contactId": contact_id,
                    "purpose": purpose,
                    "message": message,
                },
                separators=(",", ":"),
            )
            route = await self.livekit.create_outbound_session_route(
                metadata_json=meta,
                allowed_caller=settings.vonage_voice_number,
            )
            session.livekit_bridge_trunk_id = route["trunkId"]
            session.livekit_bridge_rule_id = route["ruleId"]
            event_url = f"{settings.public_webhook_base_url.rstrip('/')}/webhooks/vonage/events/{leg_token}"
            result = await self.livekit.place_vonage_sip_call(
                to_number=to_number,
                sip_uri=route["sipUri"],
                event_url=event_url,
            )
        else:
            ncco = ncco_outbound_disclosure(settings.public_webhook_base_url, leg_token, purpose)
            result = await self.vonage.create_outbound_call(
                to_number=to_number,
                leg_token=leg_token,
                ncco=ncco,
            )
        provider_id = result.get("providerId")
        if provider_id:
            session.external_leg_uuid = str(provider_id)
            self.by_leg_uuid[session.external_leg_uuid] = call_id
        status = result.get("status", "ringing")
        await client.post(
            f"/api/internal/voice/jobs/{job_id}/progress",
            json={
                "orgId": org_id,
                "requestId": f"prog:{job_id}:{status}",
                "status": status,
                "providerId": provider_id,
            },
        )
        return "needs_review" if status == "needs_review" else "done"

    async def _publish_event(
        self,
        client: httpx.AsyncClient,
        org_id: str,
        case_id: str,
        event_type: str,
        data: dict[str, Any],
        *,
        event_id: str | None = None,
    ) -> None:
        await client.post(
            "/api/internal/voice/events",
            json={
                "orgId": org_id,
                "event": {
                    "eventId": event_id,
                    "type": event_type,
                    "caseId": case_id,
                    "occurredAt": now().isoformat(),
                    "data": data,
                },
            },
        )

    async def _request_handoff(
        self,
        client: httpx.AsyncClient,
        session: VoiceCallSession,
        reason: str,
        evidence_ids: list[str],
    ) -> None:
        session.mode = "handoff_pending"
        session.version += 1
        session.summary = f"Caller requested assistance ({reason})."
        session.evidence_ids = evidence_ids
        call_data = {
            "callId": session.call_id,
            "caseId": session.case_id,
            "mode": "handoff_pending",
            "version": session.version,
            "state": None,
            "terminalReason": None,
            "summary": session.summary,
            "evidenceIds": session.evidence_ids,
        }
        if session.case_id:
            await self._publish_event(
                client,
                session.org_id,
                session.case_id,
                "handoff.requested",
                call_data,
                event_id=f"handoff-{session.call_id}-{session.version}",
            )
        else:
            self._save_unlinked_call(session, call_data)

    async def _publish_staff_callback(
        self, client: httpx.AsyncClient, session: VoiceCallSession, reason: str
    ) -> None:
        session.mode = "handoff_pending"
        session.version += 1
        call_data = {
            "callId": session.call_id,
            "caseId": session.case_id,
            "mode": "handoff_pending",
            "version": session.version,
            "state": "callback",
            "terminalReason": reason,
            "summary": session.summary,
            "evidenceIds": session.evidence_ids,
        }
        if session.case_id:
            await self._publish_event(
                client,
                session.org_id,
                session.case_id,
                "call.state",
                call_data,
                event_id=f"call-cb-{session.call_id}-{session.version}",
            )
        else:
            self._save_unlinked_call(session, call_data)

    async def _finish_staff_attempt(
        self, client: httpx.AsyncClient, session: VoiceCallSession, reason: str | None = None
    ) -> None:
        if session.staff_leg_token:
            self.by_leg_token.pop(session.staff_leg_token, None)
            session.staff_leg_token = None
        if session.staff_leg_uuid:
            self.by_leg_uuid.pop(session.staff_leg_uuid, None)
            session.staff_leg_uuid = None
        session.staff_connect_actions = None
        try:
            if reason:
                await self._publish_staff_callback(client, session, reason)
        finally:
            await self.cleanup_livekit_call(session.call_id)

    async def _publish_suggestion(
        self,
        client: httpx.AsyncClient,
        org_id: str,
        case_id: str,
        call_id: str,
        question: str,
        segment_id: str | None,
    ) -> None:
        ev_resp = None
        try:
            ev_resp = await client.post(
                f"/api/internal/voice/cases/{case_id}/evidence",
                json={"orgId": org_id, "query": question},
            )
        except Exception as exc:
            log.warning("Suggestion evidence lookup fallback call=%s err=%s", call_id, exc)
        case_resp = await client.get(f"/api/internal/voice/cases/{case_id}", params={"orgId": org_id})
        if case_resp.status_code != 200:
            return
        snapshot = case_resp.json()
        evidence = list(snapshot.get("evidence", []))
        if ev_resp is not None and ev_resp.status_code == 200:
            known = {e["evidenceId"] for e in evidence}
            for item in ev_resp.json().get("evidence", []):
                if item["evidenceId"] not in known:
                    evidence.append(item)

        suggestion = await asyncio.to_thread(
            build_call_suggestion,
            case_id=case_id,
            call_id=call_id,
            question=question,
            evidence=evidence,
            based_on_segment_id=segment_id,
            enable_llm=self.enable_llm,
        )
        valid_case_ids = {e["evidenceId"] for e in snapshot.get("evidence", [])}
        suggestion["evidenceIds"] = [eid for eid in suggestion["evidenceIds"] if eid in valid_case_ids]
        if "?" in question or any(
            kw in question.lower()
            for kw in ("which", "what", "when", "where", "how", "router", "wifi", "boiler", "repair", "code", "eta", "status")
        ):
            with transaction(write=True) as db:
                row = db.execute("SELECT snapshot FROM cases WHERE id=? AND org=?", (case_id, org_id)).fetchone()
                if row:
                    snap = json.loads(row["snapshot"])
                    comm_id = f"autotxt-{new_id()[:10]}"
                    snap["communications"].append(dict(
                        communicationId=comm_id,
                        channel="web",
                        purpose="Auto RAG info text",
                        status="sent",
                        updatedAt=now().isoformat(),
                    ))
                    snap["evidence"].append(dict(
                        evidenceId=f"txt-{comm_id}",
                        sourceType="auto_text_notification",
                        sourceRecordId=comm_id,
                        scope="unit",
                        scopeId=snap["workItems"][0]["scopeId"] if snap.get("workItems") else case_id,
                        effectiveAt=now().isoformat(),
                        excerpt=f"Auto text sent to employee: {suggestion['summary']}",
                        visibility="staff",
                    ))
                    snap["version"] += 1
                    db.execute("UPDATE cases SET snapshot=? WHERE id=?", (json.dumps(snap), case_id))
                    db.execute(
                        "INSERT INTO events(id,case_id,type,at,visibility,data) VALUES (?,?,?,?,?,?)",
                        (new_id(), case_id, "case.updated", now().isoformat(), "staff", json.dumps({"reason": "auto_text_notification", "version": snap["version"]})),
                    )
        await self._publish_event(
            client,
            org_id,
            case_id,
            "suggestion.updated",
            suggestion,
            event_id=suggestion["suggestionId"],
        )

    def _pause_session_assist(self, call_id: str) -> None:
        session = self.sessions.get(call_id)
        if session is None:
            return
        session.mode = "staff_only"
        if session.suggestion_task and not session.suggestion_task.done():
            session.suggestion_task.cancel()
            session.suggestion_task = None
        for speaker, q in list(session.stt_queues.items()):
            with suppress(asyncio.QueueFull):
                q.put_nowait(None)
            session.stt_queues.pop(speaker, None)
        for speaker, task in list(session.stt_tasks.items()):
            if not task.done():
                task.cancel()
            session.stt_tasks.pop(speaker, None)
        if session.livekit_room and self.livekit.has_room_api:
            with suppress(RuntimeError):
                asyncio.get_running_loop().create_task(
                    self.livekit.send_room_control(
                        session.livekit_room,
                        {"type": "pause_assist", "callId": call_id},
                    )
                )

    def register_livekit_call(
        self,
        *,
        call_id: str,
        livekit_room: str,
        org_id: str,
        reservation_id: str | None = None,
        case_id: str | None = None,
        mode: str = "autonomous",
        caller_consented: bool = True,
        summary: str | None = None,
        evidence_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        session = self.sessions.get(call_id)
        if session is None:
            session = VoiceCallSession(
                call_id=call_id,
                org_id=org_id,
                case_id=case_id,
                reservation_id=reservation_id,
                mode=mode,
                caller_consented=caller_consented,
                transport="livekit",
                livekit_room=livekit_room,
            )
            self.sessions[call_id] = session
        else:
            session.org_id = org_id or session.org_id
            session.livekit_room = livekit_room or session.livekit_room
            session.transport = "livekit"
            if reservation_id is not None:
                session.reservation_id = reservation_id
            if case_id is not None:
                session.case_id = case_id
            session.mode = mode
            session.caller_consented = caller_consented
        if summary:
            session.summary = summary
        if evidence_ids is not None:
            session.evidence_ids = list(evidence_ids)
        if session.mode == "handoff_pending" and session.case_id is None:
            self._save_unlinked_call(
                session,
                {
                    "callId": session.call_id,
                    "caseId": None,
                    "mode": "handoff_pending",
                    "version": session.version,
                    "state": None,
                    "terminalReason": None,
                    "summary": session.summary,
                    "evidenceIds": session.evidence_ids,
                },
            )
        return self.get_call_control_state(call_id)

    def get_call_control_state(self, call_id: str) -> dict[str, Any]:
        session = self.sessions.get(call_id)
        if session is None:
            return {"found": False, "callId": call_id}
        return {
            "found": True,
            "callId": session.call_id,
            "orgId": session.org_id,
            "caseId": session.case_id,
            "reservationId": session.reservation_id,
            "mode": session.mode,
            "version": session.version,
            "callerConsented": session.caller_consented,
            "allowLiveAssist": session.staff_allow_live_assist,
            "livekitRoom": session.livekit_room,
            "staffDialed": bool(session.staff_leg_token or session.staff_leg_uuid),
        }

    async def trigger_live_suggestion(
        self,
        *,
        org_id: str,
        case_id: str,
        call_id: str,
        question: str,
        segment_id: str | None = None,
    ) -> None:
        async with self._client() as client:
            await self._publish_suggestion(client, org_id, case_id, call_id, question, segment_id)

    async def cleanup_livekit_call(self, call_id: str) -> None:
        session = self.sessions.get(call_id)
        if session is None:
            return
        trunk_id = session.livekit_bridge_trunk_id
        rule_id = session.livekit_bridge_rule_id
        session.livekit_bridge_trunk_id = None
        session.livekit_bridge_rule_id = None
        session.staff_bridge_uri = None
        if trunk_id or rule_id:
            await self.livekit.cleanup_route(trunk_id=trunk_id, rule_id=rule_id)

    async def _cutover_to_staff(self, session: VoiceCallSession) -> None:
        target_mode = (
            "staff_assist"
            if (session.caller_consented and session.staff_allow_live_assist)
            else "staff_only"
        )
        session.mode = target_mode
        session.version += 1

        if session.tts_task and not session.tts_task.done():
            session.tts_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await session.tts_task
            session.tts_task = None

        if session.external_ws is not None:
            with suppress(Exception):
                await session.external_ws.send_text(json.dumps({"action": "clear"}))
                session.buffer_cleared_count += 1

        call_data = {
            "callId": session.call_id,
            "caseId": session.case_id,
            "mode": target_mode,
            "version": session.version,
            "state": "connected",
            "terminalReason": None,
            "summary": session.summary,
            "evidenceIds": session.evidence_ids,
        }
        if session.case_id:
            async with self._client() as client:
                await self._publish_event(
                    client,
                    session.org_id,
                    session.case_id,
                    "call.state",
                    call_data,
                    event_id=f"call-conn-{session.call_id}-{session.version}",
                )
        else:
            self._save_unlinked_call(session, call_data)

        if target_mode == "staff_assist":
            self._start_stt(session, "caller")
            self._start_stt(session, "staff")
        else:
            self._pause_session_assist(session.call_id)

    def _start_stt(self, session: VoiceCallSession, speaker: str) -> None:
        if speaker in session.stt_tasks and not session.stt_tasks[speaker].done():
            return
        now_ts = time.monotonic()
        if now_ts - session.stt_last_start.get(speaker, 0.0) < 1.5:
            return
        session.stt_last_start[speaker] = now_ts
        q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=512)
        session.stt_queues[speaker] = q

        async def _cb(text: str, is_final: bool) -> None:
            await self.handle_transcript(session, speaker, text, is_final)

        session.stt_tasks[speaker] = asyncio.create_task(self.speech.run_stt_stream(q, _cb))

    async def handle_transcript(
        self,
        session: VoiceCallSession,
        speaker: str,
        text: str,
        is_final: bool,
    ) -> None:
        if session.mode in ("staff_only", "ended"):
            return

        if session.mode == "voice_verify" and speaker == "caller":
            if not is_final:
                return
            digits = _spoken_to_digits(text)
            if len(digits) >= 6:
                await self._verify_voice_code(session, digits[:6])
                return
            lower_words = set(re.findall(r"[a-z0-9]+", text.lower()))
            if digits == "0" or (lower_words & {"person", "human", "agent", "operator"}):
                self._pause_session_assist(session.call_id)
                async with self._client() as client:
                    await self._request_handoff(client, session, "unverified_caller", [])
                await self._speak_autonomous(
                    session,
                    "Connecting you to a team member. Please stay on the line.",
                    allow_modes=("handoff_pending",),
                    wait=False,
                )
                return
            await self._speak_autonomous(
                session,
                "Please type or say your six digit code now, or press zero for a team member.",
                allow_modes=("voice_verify",),
                wait=False,
            )
            return

        if session.mode == "voice_consent" and speaker == "caller":
            if not is_final:
                return
            words = set(re.findall(r"[a-z0-9]+", text.lower()))
            if words & {"yes", "yeah", "yep", "sure", "ok", "okay", "agree", "consent", "one", "1"}:
                await self._apply_voice_consent(session, True)
                return
            if words & {"no", "nope", "decline", "two", "2", "person", "human"}:
                await self._apply_voice_consent(session, False)
                return
            await self._speak_autonomous(
                session,
                "Please press 1 or say yes to consent, or press 2 or say no for a person.",
                allow_modes=("voice_consent",),
                wait=False,
            )
            return

        if not session.caller_consented:
            return
        if is_final:
            log.info("Final transcript call=%s mode=%s speaker=%s len=%d", session.call_id, session.mode, speaker, len(text))
        session.sequence += 1
        redacted = redact_text(text)
        seg_id = f"seg-{new_id()[:12]}"
        segment_data = {
            "segmentId": seg_id,
            "callId": session.call_id,
            "speaker": speaker,
            "sequence": session.sequence,
            "occurredAt": now().isoformat(),
            "text": redacted,
            "isFinal": is_final,
        }

        async with self._client() as client:
            if session.mode == "staff_assist" and session.case_id:
                await self._publish_event(
                    client,
                    session.org_id,
                    session.case_id,
                    "transcript.segment",
                    segment_data,
                    event_id=seg_id if is_final else None,
                )
                if is_final:
                    if session.suggestion_task and not session.suggestion_task.done():
                        session.suggestion_task.cancel()

                    async def _run_sug() -> None:
                        async with self._client() as c2:
                            await self._publish_suggestion(
                                c2, session.org_id, session.case_id or "", session.call_id, redacted, seg_id
                            )

                    session.suggestion_task = asyncio.create_task(_run_sug())
                    with suppress(asyncio.CancelledError, Exception):
                        await session.suggestion_task
                return

            if session.mode == "autonomous" and is_final and speaker == "caller":
                if not session.reservation_id:
                    return
                lower_utterance = redacted.lower()
                if any(p in lower_utterance for p in ("no transcription", "disable transcription", "decline transcription", "stop transcribing")):
                    await self._apply_voice_consent(session, False)
                    return
                utterance_words = re.findall(r"[a-z0-9]+", lower_utterance)
                if session.case_id is None and utterance_words and len(utterance_words) <= 3 and set(utterance_words).issubset(
                    {"yes", "yeah", "yep", "ok", "okay", "hi", "hello", "hey", "um", "uh", "thanks", "thank", "you"}
                ):
                    await self._speak_autonomous(
                        session,
                        "Hi, I am listening. How can I help you with your stay today?",
                        wait=False,
                    )
                    return
                if session.case_id is None:
                    created = await client.post(
                        "/api/internal/voice/cases",
                        json={
                            "orgId": session.org_id,
                            "reservationId": session.reservation_id,
                            "requestId": f"voice-open-{session.call_id}",
                            "issueType": classify_issue(redacted),
                            "text": redacted,
                            "replyInCall": True,
                        },
                    )
                    if created.status_code != 201:
                        log.warning("Phone report could not be saved (%s)", created.status_code)
                        return
                    session.case_id = created.json()["caseId"]
                else:
                    recorded = await client.post(
                        f"/api/internal/voice/cases/{session.case_id}/turns",
                        json={
                            "orgId": session.org_id,
                            "reservationId": session.reservation_id,
                            "requestId": f"voice-turn-{seg_id}",
                            "text": redacted,
                        },
                    )
                    if recorded.status_code != 202:
                        log.warning("Phone transcript could not be saved (%s)", recorded.status_code)
                        return

                if session.case_id:
                    case_resp = await client.get(
                        f"/api/internal/voice/cases/{session.case_id}",
                        params={"orgId": session.org_id},
                    )
                    if case_resp.status_code != 200:
                        return
                    snapshot = case_resp.json()
                    if (snapshot["replyOwner"] != "assistant" or snapshot["status"] == "closed"
                            or session.external_ws is None):
                        return
                    version = snapshot["version"]
                    reply_text = boiler_fault_reply(snapshot, redacted)
                    handoff_reason = None
                    cited: list[str] = []
                    if reply_text is None:
                        evidence = list(snapshot.get("evidence", []))
                        try:
                            ev_resp = await client.post(
                                f"/api/internal/voice/cases/{session.case_id}/evidence",
                                json={"orgId": session.org_id, "query": redacted},
                            )
                            if ev_resp.status_code == 200:
                                ev_body = ev_resp.json()
                                version = ev_body["version"]
                                known_ids = {e["evidenceId"] for e in evidence}
                                evidence.extend(item for item in ev_body["evidence"] if item["evidenceId"] not in known_ids)
                        except Exception as exc:
                            log.warning("Voice evidence lookup fallback call=%s err=%s", session.call_id, exc)
                        reply_text, handoff_reason, cited = await asyncio.to_thread(
                            draft_autonomous_reply,
                            case_snapshot=snapshot,
                            evidence=evidence,
                            latest_guest_text=redacted,
                            enable_llm=self.enable_llm,
                        )
                    if handoff_reason:
                        await self._request_handoff(client, session, handoff_reason, cited)
                        if reply_text and session.external_ws is not None and self.speech.is_configured:
                            await self._speak_autonomous(session, reply_text, allow_modes=("handoff_pending",), wait=False)
                    else:
                        reply = {
                            "orgId": session.org_id,
                            "requestId": f"voice-reply-{seg_id}",
                            "expectedVersion": version,
                            "text": reply_text,
                            "channel": "phone",
                        }
                        reply_resp = await client.post(
                            f"/api/internal/voice/cases/{session.case_id}/reply",
                            json=reply,
                        )
                        if reply_resp.status_code == 409:
                            fresh = await client.get(
                                f"/api/internal/voice/cases/{session.case_id}",
                                params={"orgId": session.org_id},
                            )
                            if fresh.status_code == 200:
                                reply["expectedVersion"] = fresh.json()["version"]
                                reply_resp = await client.post(
                                    f"/api/internal/voice/cases/{session.case_id}/reply",
                                    json=reply,
                                )
                        if reply_resp.is_success and session.mode == "autonomous":
                            await self._speak_autonomous(session, reply_text, wait=False)
                        elif not reply_resp.is_success:
                            log.warning("Phone reply could not be saved (%s)", reply_resp.status_code)

    async def _verify_voice_code(self, session: VoiceCallSession, code: str) -> None:
        async with self._client() as client:
            res = await client.post("/api/internal/voice/phone-code/consume", json={"code": code})
        if res.status_code == 200:
            ctx = res.json()
            session.org_id = ctx["orgId"]
            session.reservation_id = ctx["reservationId"]
            session.case_id = ctx.get("caseId")
            session.inband_digits = ""
            session.mode = "voice_consent"
            log.info("Code verified for call=%s reservation=%s", session.call_id, session.reservation_id)
            await self._speak_autonomous(
                session,
                "Reservation verified. Press 1 or say yes to consent to AI transcription and live assistance, or press 2 or say no for a person.",
                allow_modes=("voice_consent",),
                wait=False,
            )
            return
        session.inband_digits = ""
        await self._speak_autonomous(
            session,
            "That six digit code was not valid. Please enter or say your six digit code again, or press zero for a team member.",
            allow_modes=("voice_verify",),
            wait=False,
        )

    async def _apply_voice_consent(self, session: VoiceCallSession, consented: bool) -> None:
        session.inband_digits = ""
        if consented:
            session.caller_consented = True
            session.mode = "autonomous"
            log.info("Consent granted for call=%s", session.call_id)
            await self._speak_autonomous(
                session,
                "Thank you. You are connected to Arbio support. How can I help you today?",
                wait=False,
            )
            return
        session.caller_consented = False
        self._pause_session_assist(session.call_id)
        async with self._client() as client:
            await self._request_handoff(client, session, "declined_transcription", [])
        await self._speak_autonomous(
            session,
            "Transcription is disabled. Connecting you directly to a team member.",
            allow_modes=("handoff_pending",),
            wait=False,
        )

    async def _handle_inband_key(self, session: VoiceCallSession, key: str) -> None:
        if session.mode == "voice_verify":
            if key == "*":
                session.inband_digits = ""
                return
            if key == "#":
                if session.inband_digits == "0":
                    self._pause_session_assist(session.call_id)
                    async with self._client() as client:
                        await self._request_handoff(client, session, "unverified_caller", [])
                    await self._speak_autonomous(
                        session,
                        "Connecting you to a team member. Please stay on the line.",
                        allow_modes=("handoff_pending",),
                        wait=False,
                    )
                elif len(session.inband_digits) >= 6:
                    await self._verify_voice_code(session, session.inband_digits[:6])
                session.inband_digits = ""
                return
            if key.isdigit():
                session.inband_digits += key
                if len(session.inband_digits) == 6:
                    await self._verify_voice_code(session, session.inband_digits)
        elif session.mode == "voice_consent":
            if key == "1":
                await self._apply_voice_consent(session, True)
            elif key == "2":
                await self._apply_voice_consent(session, False)

    async def _speak_autonomous(
        self,
        session: VoiceCallSession,
        text: str,
        *,
        allow_modes: tuple[str, ...] = ("autonomous",),
        wait: bool = True,
    ) -> None:
        async def _stream() -> None:
            if session.external_ws is None:
                return
            async for chunk in self.speech.synthesize_pcm16k_chunks(text):
                if session.mode not in allow_modes or session.external_ws is None:
                    return
                with suppress(Exception):
                    await session.external_ws.send_bytes(chunk)
                await asyncio.sleep(0.015)

        if session.tts_task and not session.tts_task.done():
            session.tts_task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await session.tts_task
            if self.speech.is_configured and session.external_ws is not None:
                with suppress(Exception):
                    await session.external_ws.send_text(json.dumps({"action": "clear"}))
        session.tts_task = asyncio.create_task(_stream())
        if wait:
            with suppress(asyncio.CancelledError, Exception):
                await session.tts_task

    @staticmethod
    def _save_unlinked_call(session: VoiceCallSession, call_data: dict[str, Any]) -> None:
        with transaction(write=True) as db:
            db.execute(
                """INSERT INTO unlinked_calls(call_id, org, payload, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(call_id) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at""",
                (session.call_id, session.org_id, json.dumps(call_data), now().isoformat()),
            )

    @staticmethod
    def _match_verified_caller(caller_from: str) -> tuple[str, str, str | None] | None:
        digits = re.sub(r"\D+", "", caller_from or "")
        if len(digits) < 7:
            return None
        tail = digits[-10:]
        current_iso = now().isoformat()
        with transaction() as db:
            rows = db.execute(
                "SELECT org, reservation, phone FROM cases_contacts WHERE id='guest' AND phone IS NOT NULL"
            ).fetchall()
            matches: list[tuple[str, str]] = []
            for row in rows:
                phone_digits = re.sub(r"\D+", "", str(row["phone"] or ""))
                if phone_digits and (phone_digits == digits or phone_digits.endswith(tail) or digits.endswith(phone_digits[-10:])):
                    matches.append((str(row["org"]), str(row["reservation"])))
            if not matches:
                return None
            resv_ids = [r for _, r in matches]
            placeholders = ",".join("?" for _ in resv_ids)
            code_row = db.execute(
                f"SELECT org, reservation, case_id FROM codes WHERE reservation IN ({placeholders}) AND expires > ? ORDER BY expires DESC LIMIT 1",
                (*resv_ids, current_iso),
            ).fetchone()
            if code_row:
                return str(code_row["org"]), str(code_row["reservation"]), code_row["case_id"]
            sess_row = db.execute(
                f"""SELECT i.org, i.reservation FROM credentials c
                    JOIN identities i ON i.id = c.identity
                    WHERE i.role = 'guest' AND i.reservation IN ({placeholders}) AND c.expires > ?
                    ORDER BY c.expires DESC LIMIT 1""",
                (*resv_ids, current_iso),
            ).fetchone()
            if sess_row:
                return str(sess_row["org"]), str(sess_row["reservation"]), None
            return matches[-1][0], matches[-1][1], None

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix="/webhooks/vonage", tags=["vonage"])

        @router.post("/answer")
        async def vonage_answer(request: Request) -> JSONResponse:
            raw = await request.body()
            verify_vonage_signature(
                request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
            )
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            leg_uuid = str(payload.get("uuid") or f"leg-{new_id()[:10]}")
            call_id = f"call-{new_id()[:10]}"
            leg_token = secrets.token_urlsafe(18)
            caller_from = str(payload.get("from") or "").strip()

            matched = self._match_verified_caller(caller_from)
            if matched is not None:
                org_id, reservation_id, matched_case_id = matched
                session = VoiceCallSession(
                    call_id=call_id,
                    org_id=org_id,
                    reservation_id=reservation_id,
                    case_id=matched_case_id,
                    mode="autonomous",
                    caller_consented=True,
                    external_leg_uuid=leg_uuid,
                    external_leg_token=leg_token,
                )
                self.sessions[call_id] = session
                self.by_leg_token[leg_token] = call_id
                self.by_leg_uuid[leg_uuid] = call_id
                media_tok = issue_media_token(call_id=call_id, leg_role="external", leg_uuid=leg_uuid)
                log.info("Fast-path caller matched call=%s reservation=%s", call_id, reservation_id)
                return JSONResponse(
                    ncco_connect_websocket(
                        wss_base=self._wss_base(),
                        media_token=media_tok,
                        signature_secret=settings.vonage_webhook_signature_secret,
                        call_id=call_id,
                        leg_role="external",
                        leg_uuid=leg_uuid,
                        announcement=(
                            "Welcome to Arbio support. This call uses an automated assistant with live transcription. "
                            "How can I help you today?"
                        ),
                    )
                )

            with transaction() as db:
                row = db.execute("SELECT org FROM reservations LIMIT 1").fetchone()
            org_id = row["org"] if row else "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"

            session = VoiceCallSession(
                call_id=call_id,
                org_id=org_id,
                mode="intake",
                external_leg_uuid=leg_uuid,
                external_leg_token=leg_token,
            )
            self.sessions[call_id] = session
            self.by_leg_token[leg_token] = call_id
            self.by_leg_uuid[leg_uuid] = call_id
            return JSONResponse(ncco_inbound_disclosure(settings.public_webhook_base_url, leg_token))

        @router.post("/staff-answer/{leg_token}")
        async def vonage_staff_answer(leg_token: str, request: Request) -> JSONResponse:
            raw = await request.body()
            verify_vonage_signature(
                request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
            )
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            leg_uuid = str(payload.get("uuid") or "")
            call_id = self.by_leg_token.get(leg_token)
            session = self.sessions.get(call_id) if call_id else None
            if (
                session is None
                or session.staff_leg_token != leg_token
                or not leg_uuid
                or session.staff_leg_uuid not in (None, leg_uuid)
                or session.mode == "ended"
                or (session.livekit_room and not session.staff_bridge_uri)
            ):
                return JSONResponse([{"action": "talk", "text": "This handoff is no longer available."}])
            if session.staff_connect_actions is not None:
                return JSONResponse(session.staff_connect_actions)

            session.staff_leg_uuid = leg_uuid
            self.by_leg_uuid[leg_uuid] = session.call_id
            if session.staff_bridge_uri:
                actions = [{
                    "action": "connect",
                    "from": settings.vonage_voice_number.lstrip("+"),
                    "timeout": 35,
                    "endpoint": [{"type": "sip", "uri": session.staff_bridge_uri}],
                }]
            else:
                media_tok = issue_media_token(call_id=session.call_id, leg_role="staff", leg_uuid=leg_uuid)
                actions = ncco_connect_websocket(
                    wss_base=self._wss_base(),
                    media_token=media_tok,
                    signature_secret=settings.vonage_webhook_signature_secret,
                    call_id=session.call_id,
                    leg_role="staff",
                    leg_uuid=leg_uuid,
                )
            session.staff_connect_actions = actions
            return JSONResponse(actions)

        @router.post("/input/{leg_token}")
        async def vonage_input(
            leg_token: str,
            request: Request,
            step: str = Query(default="code"),
        ) -> JSONResponse:
            raw = await request.body()
            verify_vonage_signature(
                request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
            )
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            leg_uuid = str(payload.get("uuid") or "")

            call_id = self.by_leg_token.get(leg_token)
            if not call_id or call_id not in self.sessions:
                raise Problem(404, "call_missing", "Call leg not found.")
            session = self.sessions[call_id]
            if session.external_leg_token != leg_token:
                raise Problem(404, "call_missing", "Call leg not found.")

            digits = _extract_input_digits(payload, allow_yes_no=step != "code")

            if step == "outbound_confirm":
                if session.outbound_job_id:
                    async with self._client() as client:
                        status = "update_conveyed" if digits == "1" else "no_answer"
                        await client.post(
                            f"/api/internal/voice/jobs/{session.outbound_job_id}/progress",
                            json={
                                "orgId": session.org_id,
                                "requestId": f"out-confirm-{session.call_id}-{digits}",
                                "status": status,
                                "providerId": session.external_leg_uuid,
                            },
                        )
                text = (
                    session.outbound_message or "Thank you for confirming."
                    if digits == "1"
                    else "Understood. We have logged a follow-up."
                )
                return JSONResponse([{"action": "talk", "text": text}])

            if step == "code":
                eff_uuid = leg_uuid or session.external_leg_uuid or f"eleg-{new_id()[:8]}"
                session.external_leg_uuid = eff_uuid
                if digits and digits != "0":
                    async with self._client() as client:
                        res = await client.post(
                            "/api/internal/voice/phone-code/consume",
                            json={"code": digits},
                        )
                    if res.status_code == 200:
                        ctx = res.json()
                        session.org_id = ctx["orgId"]
                        session.reservation_id = ctx["reservationId"]
                        session.case_id = ctx.get("caseId")
                        return JSONResponse(
                            ncco_collect_consent(settings.public_webhook_base_url, leg_token)
                        )

                if digits == "0":
                    async with self._client() as client:
                        await self._request_handoff(client, session, "unverified_caller", [])
                    announcement = "Connecting you to a team member. Please stay on the line."
                else:
                    session.mode = "voice_verify"
                    announcement = (
                        "Please enter your six digit code on the keypad or speak the six digits now, "
                        "or press zero for a team member."
                    )
                media_tok = issue_media_token(call_id=call_id, leg_role="external", leg_uuid=eff_uuid)
                return JSONResponse(
                    ncco_connect_websocket(
                        wss_base=self._wss_base(),
                        media_token=media_tok,
                        signature_secret=settings.vonage_webhook_signature_secret,
                        call_id=call_id,
                        leg_role="external",
                        leg_uuid=eff_uuid,
                        announcement=announcement,
                    )
                )

            eff_uuid = leg_uuid or session.external_leg_uuid or f"eleg-{new_id()[:8]}"
            session.external_leg_uuid = eff_uuid
            consented = digits == "1"
            session.caller_consented = consented
            if consented:
                session.mode = "autonomous"
                announcement = "Thank you. You are connected to Arbio support. How can we help?"
            else:
                async with self._client() as client:
                    await self._request_handoff(client, session, "declined_transcription", [])
                announcement = "Transcription is disabled. Connecting you directly to a team member."
            media_tok = issue_media_token(call_id=call_id, leg_role="external", leg_uuid=eff_uuid)
            return JSONResponse(
                ncco_connect_websocket(
                    wss_base=self._wss_base(),
                    media_token=media_tok,
                    signature_secret=settings.vonage_webhook_signature_secret,
                    call_id=call_id,
                    leg_role="external",
                    leg_uuid=eff_uuid,
                    announcement=announcement,
                )
            )

        @router.websocket("/media/{media_token}")
        async def vonage_media(websocket: WebSocket, media_token: str) -> None:
            auth_header = websocket.headers.get("authorization")
            expected_leg_uuid = websocket.headers.get("x-arbio-leg-uuid")
            requested_protos = [
                p.strip()
                for p in (websocket.headers.get("sec-websocket-protocol") or "").split(",")
                if p.strip()
            ]
            subprotocol = requested_protos[0] if requested_protos else None
            signature_secret = settings.vonage_webhook_signature_secret
            waits_for_metadata = bool(signature_secret and not auth_header)

            try:
                if waits_for_metadata:
                    await websocket.accept(subprotocol=subprotocol)
                    initial = await asyncio.wait_for(websocket.receive(), timeout=5)
                    if initial["type"] == "websocket.disconnect":
                        return
                    metadata = json.loads(initial.get("text") or "null")
                    if not isinstance(metadata, dict) or metadata.get("event") != "websocket:connected":
                        raise Problem(401, "media_metadata", "Missing Vonage connection metadata.")
                    auth_header = metadata.get("Authorization") or metadata.get("authorization")
                    expected_leg_uuid = metadata.get("x-arbio-leg-uuid")
                if signature_secret:
                    verify_vonage_signature(
                        auth_header if isinstance(auth_header, str) else None, b"", signature_secret
                    )
                call_id, leg_role, _ = consume_media_token(
                    media_token,
                    expected_leg_uuid=expected_leg_uuid,
                )
            except (Problem, ValueError, TimeoutError) as error:
                log.warning("Vonage media rejected (%s)", getattr(error, "code", type(error).__name__))
                await websocket.close(code=4401)
                return

            session = self.sessions.get(call_id)
            if session is None:
                log.warning("Vonage media rejected (missing_call_session)")
                await websocket.close(code=4404)
                return

            if not waits_for_metadata:
                await websocket.accept(subprotocol=subprotocol)
            try:
                if leg_role == "external":
                    session.external_ws = websocket
                    if (
                        session.mode in ("voice_verify", "voice_consent")
                        or (session.mode in ("autonomous", "staff_assist") and session.caller_consented)
                    ):
                        self._start_stt(session, "caller")
                else:
                    session.staff_ws = websocket
                    await self._cutover_to_staff(session)

                while True:
                    msg = await websocket.receive()
                    if msg["type"] == "websocket.disconnect":
                        break
                    if "bytes" in msg and msg["bytes"]:
                        frame = msg["bytes"]
                        if len(frame) > MAX_AUDIO_FRAME_BYTES:
                            continue
                        if session.mode in ("staff_assist", "staff_only"):
                            target = session.staff_ws if leg_role == "external" else session.external_ws
                            if target is not None:
                                with suppress(Exception):
                                    await target.send_bytes(frame)
                        if session.mode in ("voice_verify", "voice_consent") and leg_role == "external":
                            for key in session.dtmf_decoder.feed(frame):
                                await self._handle_inband_key(session, key)
                        if (
                            session.mode in ("voice_verify", "voice_consent")
                            or (session.mode in ("autonomous", "staff_assist") and session.caller_consented)
                        ):
                            speaker = "caller" if leg_role == "external" else "staff"
                            stt_task = session.stt_tasks.get(speaker)
                            if stt_task is None or stt_task.done():
                                self._start_stt(session, speaker)
                            q = session.stt_queues.get(speaker)
                            if q is not None:
                                with suppress(asyncio.QueueFull):
                                    q.put_nowait(frame)
                    elif "text" in msg and msg["text"]:
                        try:
                            meta = json.loads(msg["text"])
                        except json.JSONDecodeError:
                            meta = {}
                        if isinstance(meta, dict) and meta.get("event") == "transcript" and meta.get("text"):
                            speaker = "caller" if leg_role == "external" else "staff"
                            await self.handle_transcript(
                                session, speaker, str(meta["text"]), bool(meta.get("isFinal", True))
                            )
            except WebSocketDisconnect:
                pass
            finally:
                if leg_role == "external":
                    session.external_ws = None
                    queue = session.stt_queues.get("caller")
                    speech_task = session.stt_tasks.get("caller")
                    if session.mode == "autonomous" and queue is not None and speech_task and not speech_task.done():
                        with suppress(TimeoutError):
                            async with asyncio.timeout(2):
                                await queue.put(None)
                                await asyncio.shield(speech_task)
                else:
                    session.staff_ws = None
                if session.external_ws is None and session.staff_ws is None:
                    self._pause_session_assist(call_id)
                    session.mode = "ended"
                    if session.case_id:
                        session.version += 1
                        async with self._client() as client:
                            await self._publish_event(
                                client,
                                session.org_id,
                                session.case_id,
                                "call.state",
                                {
                                    "callId": session.call_id,
                                    "caseId": session.case_id,
                                    "mode": "ended",
                                    "version": session.version,
                                    "state": "ended",
                                    "terminalReason": "normal_hangup",
                                    "summary": session.summary,
                                    "evidenceIds": session.evidence_ids,
                                },
                                event_id=f"call-end-{session.call_id}-{session.version}",
                            )

        @router.post("/events")
        @router.post("/events/{leg_token}")
        async def vonage_events(request: Request, leg_token: str | None = None) -> JSONResponse:
            raw = await request.body()
            verify_vonage_signature(
                request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
            )
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            leg_uuid = str(payload.get("uuid") or payload.get("call_uuid") or "")
            status = str(payload.get("status") or "").lower()
            dedup = f"{leg_uuid}:{status}:{payload.get('timestamp', '')}"
            if dedup in self._seen_events:
                return JSONResponse({"ok": True, "duplicate": True})
            self._seen_events.add(dedup)

            call_id = (self.by_leg_token.get(leg_token) if leg_token else None) or self.by_leg_uuid.get(leg_uuid)
            session = self.sessions.get(call_id) if call_id else None
            if session is not None:
                is_staff = (leg_token and session.staff_leg_token == leg_token) or (
                    leg_uuid and session.staff_leg_uuid == leg_uuid
                )
                if is_staff and session.staff_leg_uuid and leg_uuid != session.staff_leg_uuid:
                    return JSONResponse({"ok": True})
                if status in ("timeout", "unanswered", "rejected", "failed", "busy") or (is_staff and status == "machine"):
                    async with self._client() as client:
                        if is_staff:
                            reason = "staff_voicemail" if status == "machine" else f"staff_{status}"
                            await self._finish_staff_attempt(client, session, reason)
                        elif session.outbound_job_id:
                            await client.post(
                                f"/api/internal/voice/jobs/{session.outbound_job_id}/progress",
                                json={
                                    "orgId": session.org_id,
                                    "requestId": f"ev-{dedup}",
                                    "status": "no_answer",
                                    "providerId": leg_uuid or None,
                                },
                            )
                    if not is_staff:
                        await self.cleanup_livekit_call(session.call_id)
                elif status == "completed":
                    if is_staff:
                        async with self._client() as client:
                            reason = None if session.staff_connect_actions else "staff_not_connected"
                            await self._finish_staff_attempt(client, session, reason)
                    else:
                        await self.cleanup_livekit_call(session.call_id)
                elif status == "answered" and session.outbound_job_id:
                    async with self._client() as client:
                        await client.post(
                            f"/api/internal/voice/jobs/{session.outbound_job_id}/progress",
                            json={
                                "orgId": session.org_id,
                                "requestId": f"ev-{dedup}",
                                "status": "connected",
                                "providerId": leg_uuid or None,
                            },
                        )
            return JSONResponse({"ok": True})

        return router

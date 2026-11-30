from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import AsyncIterable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import uuid4

from google.genai import types as genai_types
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    JobProcess,
    ModelSettings,
    StopResponse,
    cli,
    function_tool,
    llm,
    room_io,
    stt,
)
from livekit.plugins import google, gradium, openai, silero

from .arbio_client import (
    ArbioCaseClient,
    detect_handoff_reason,
    is_filler_greeting,
    redact_text,
    wants_disable_transcription,
)
from .settings import CALLBACK_METADATA, AgentSettings

GEMINI_COMPATIBILITY_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
log = logging.getLogger(__name__)

ARBIO_INBOUND_INSTRUCTIONS = (
    "You are Arbio's AI phone support assistant helping guests with their apartment stay. "
    "Speak in concise, natural, friendly plain spoken language without markdown, bullets, or symbols. "
    "Keep answers to 1 to 3 short spoken sentences and leave room for follow-up questions. "
    "Always call lookup_stay_and_knowledge as soon as the guest describes an apartment issue or asks a factual question so the case is logged and verified stay, equipment, repair, and knowledge records are retrieved. "
    "Ground every factual statement strictly in the verified Arbio stay, equipment, repair, and knowledge records supplied in context or returned by lookup_stay_and_knowledge. "
    "Always prefer current equipment and confirmed repair records over older knowledge notes. "
    "Never repeat a troubleshooting step the guest already tried. "
    "Never promise refunds, compensation, hotel relocation, or apartment entry approval; immediately call transfer_to_human when the caller requests a human or any of those decisions. "
    "If you are unsure or lack verified evidence, say so honestly and offer to connect a team member."
)

ARBIO_OUTBOUND_INSTRUCTIONS = (
    "You are Arbio property operations calling a verified contact regarding an active support case. "
    "Speak clearly and concisely in plain spoken language without markdown. "
    "Deliver the authorized update or dispatch request, ask for confirmation or an ETA, and listen to their reply. "
    "Once they confirm, give an ETA, or acknowledge the update, call confirm_outbound_outcome with a brief summary and thank them."
)

REHEARSAL_INSTRUCTIONS = (
    "You are an AI assistant speaking on a phone call. Answer in plain spoken language. "
    "Keep replies short and give the caller space to interrupt or ask a follow-up. "
    "Say when you are unsure and never invent a result."
)


@dataclass
class CallRuntimeState:
    call_id: str
    livekit_room: str
    org_id: str = ""
    reservation_id: str | None = None
    case_id: str | None = None
    unit_id: str | None = None
    unit_name: str | None = None
    guest_name: str | None = None
    stay_window: str | None = None
    last_caller_issue: str = ""
    mode: str = "unverified"
    version: int = 1
    caller_consented: bool = True
    allow_live_assist: bool = False
    staff_joined: bool = False
    autonomous_announced: bool = False
    sequence: int = 0
    summary: str = "Inbound caller."
    evidence_ids: list[str] = field(default_factory=list)
    facts: list[dict[str, Any]] = field(default_factory=list)
    outbound_job_id: str | None = None
    outbound_contact_id: str | None = None
    outbound_purpose: str | None = None
    outbound_message: str | None = None
    outbound_conveyed: bool = False


def extract_caller_phone(participant: Any) -> str:
    attrs = getattr(participant, "attributes", None) or {}
    for key in ("sip.phoneNumber", "sip.callerNumber", "phone_number"):
        val = str(attrs.get(key) or "").strip()
        if val:
            return val
    identity = str(getattr(participant, "identity", "") or "")
    match = re.search(r"(\+?\d{7,15})", identity)
    return match.group(1) if match else ""


def format_evidence_context(
    *,
    unit_name: str | None,
    evidence: list[dict[str, Any]],
    work_items: list[dict[str, Any]] | None = None,
) -> str:
    rank = {"equipment": 0, "technician_finding": 0, "guest_confirmation": 0, "repair": 1, "knowledge": 3}
    ordered = sorted(
        evidence,
        key=lambda item: (rank.get(str(item.get("sourceType", "")), 2), str(item.get("effectiveAt", ""))),
    )
    lines: list[str] = []
    if unit_name:
        lines.append(f"Verified unit: {unit_name}")
    if work_items:
        for item in work_items[:4]:
            lines.append(
                f"Work item [{item.get('status', 'open')}]: {item.get('kind', '')} assigned to {item.get('ownerTeam', 'Operations')}."
            )
    for rec in ordered[:8]:
        lines.append(f"[{rec.get('sourceType', 'record')}] {rec.get('excerpt', '')}")
    return "\n".join(lines)


class ArbioCallCoordinator:
    def __init__(self, *, client: ArbioCaseClient, call_id: str, livekit_room: str) -> None:
        self.client = client
        self.state = CallRuntimeState(call_id=call_id, livekit_room=livekit_room)

    async def initialize_inbound(self, caller_phone: str) -> str:
        resolved = await self.client.resolve_caller(caller_phone)
        self.state.org_id = str(resolved.get("orgId") or self.state.org_id)
        if resolved.get("matched"):
            self.state.reservation_id = resolved.get("reservationId")
            self.state.case_id = resolved.get("caseId")
            self.state.unit_id = resolved.get("unitId")
            self.state.unit_name = resolved.get("unitName") or resolved.get("listingName")
            self.state.guest_name = resolved.get("guestName")
            if resolved.get("arrivalDate") and resolved.get("departureDate"):
                self.state.stay_window = f"{resolved['arrivalDate']} to {resolved['departureDate']}"
            self.state.facts = list(resolved.get("facts") or [])
            self.state.evidence_ids = [str(f["evidenceId"]) for f in self.state.facts[:4] if f.get("evidenceId")]
            self.state.mode = "autonomous"
            self.state.caller_consented = True
            who = self.state.guest_name or "Verified caller"
            place = self.state.unit_name or self.state.reservation_id
            stay = f" ({self.state.stay_window})" if self.state.stay_window else ""
            await self.client.register_call(
                call_id=self.state.call_id,
                livekit_room=self.state.livekit_room,
                org_id=self.state.org_id,
                reservation_id=self.state.reservation_id,
                case_id=self.state.case_id,
                mode="autonomous",
                caller_consented=True,
                summary=f"{who} in {place}{stay}.",
                evidence_ids=self.state.evidence_ids,
            )
            log.info(
                "LiveKit caller resolved call=%s reservation=%s case=%s",
                self.state.call_id,
                self.state.reservation_id,
                self.state.case_id,
            )
            return (
                "Welcome to Arbio support. This call uses an automated assistant with live transcription. "
                "How can I help you today?"
            )
        self.state.mode = "unverified"
        self.state.caller_consented = True
        await self.client.register_call(
            call_id=self.state.call_id,
            livekit_room=self.state.livekit_room,
            org_id=self.state.org_id,
            mode="unverified",
            caller_consented=True,
            summary="Unverified inbound caller.",
        )
        return (
            "Welcome to Arbio support. This call uses an automated assistant. "
            "Please say your six digit reservation code, or ask for a team member."
        )

    async def initialize_outbound(self, metadata: dict[str, Any]) -> str:
        self.state.call_id = str(metadata.get("callId") or self.state.call_id)
        self.state.org_id = str(metadata.get("orgId") or "")
        self.state.case_id = metadata.get("caseId")
        self.state.outbound_job_id = metadata.get("jobId")
        self.state.outbound_contact_id = metadata.get("contactId")
        self.state.outbound_purpose = str(metadata.get("purpose") or "support follow-up")
        self.state.outbound_message = str(metadata.get("message") or "")
        self.state.mode = "outbound_case"
        self.state.caller_consented = True
        await self.client.register_call(
            call_id=self.state.call_id,
            livekit_room=self.state.livekit_room,
            org_id=self.state.org_id,
            case_id=self.state.case_id,
            mode="outbound_case",
            caller_consented=True,
            summary=f"Outbound call: {self.state.outbound_purpose}",
        )
        if self.state.outbound_job_id and self.state.org_id:
            await self.client.report_job_progress(
                org_id=self.state.org_id,
                job_id=self.state.outbound_job_id,
                status="connected",
                request_id=f"lk-conn-{self.state.outbound_job_id}",
            )
        return (
            f"Hello, this is Arbio property operations calling regarding {self.state.outbound_purpose}. "
            f"{self.state.outbound_message} Could you please confirm you received this and share your update or ETA?"
        )

    async def verify_code(self, code: str) -> str:
        digits = re.sub(r"\D+", "", code or "")
        if len(digits) < 6:
            return "Invalid code: please ask the caller for all six digits."
        ctx = await self.client.consume_phone_code(digits[:6])
        if not ctx:
            return "Code not found or expired. Ask the caller to repeat the six digit code or offer a human agent."
        self.state.org_id = str(ctx["orgId"])
        self.state.reservation_id = str(ctx["reservationId"])
        self.state.case_id = ctx.get("caseId")
        self.state.mode = "autonomous"
        self.state.caller_consented = True
        await self.client.register_call(
            call_id=self.state.call_id,
            livekit_room=self.state.livekit_room,
            org_id=self.state.org_id,
            reservation_id=self.state.reservation_id,
            case_id=self.state.case_id,
            mode="autonomous",
            caller_consented=True,
            summary=f"Code-verified caller for {self.state.reservation_id}.",
        )
        return f"Reservation verified ({self.state.reservation_id}). Ask how you can help with their stay."

    async def ensure_case_and_context(self, query: str) -> str:
        if not self.state.reservation_id and not self.state.case_id:
            return format_evidence_context(unit_name=self.state.unit_name, evidence=self.state.facts)
        if self.state.case_id is None and self.state.reservation_id:
            created = await self.client.create_case(
                org_id=self.state.org_id,
                reservation_id=self.state.reservation_id,
                request_id=f"lk-open-{self.state.call_id}",
                text=query,
            )
            if created and created.get("caseId"):
                self.state.case_id = str(created["caseId"])
                await self.client.register_call(
                    call_id=self.state.call_id,
                    livekit_room=self.state.livekit_room,
                    org_id=self.state.org_id,
                    reservation_id=self.state.reservation_id,
                    case_id=self.state.case_id,
                    mode=self.state.mode,
                    caller_consented=self.state.caller_consented,
                )
        if not self.state.case_id:
            return format_evidence_context(unit_name=self.state.unit_name, evidence=self.state.facts)
        ev_resp = await self.client.search_evidence(
            org_id=self.state.org_id,
            case_id=self.state.case_id,
            query=query,
        )
        snap = await self.client.get_case(org_id=self.state.org_id, case_id=self.state.case_id)
        evidence = list((snap or {}).get("evidence") or [])
        if ev_resp and ev_resp.get("evidence"):
            known = {e["evidenceId"] for e in evidence}
            evidence.extend(item for item in ev_resp["evidence"] if item["evidenceId"] not in known)
        if evidence:
            self.state.evidence_ids = [str(e["evidenceId"]) for e in evidence[:4] if e.get("evidenceId")]
        return format_evidence_context(
            unit_name=self.state.unit_name,
            evidence=evidence or self.state.facts,
            work_items=(snap or {}).get("workItems") or [],
        )

    async def request_handoff(self, reason: str) -> str:
        if self.state.mode in ("handoff_pending", "staff_assist", "staff_only", "ended"):
            return "Handoff already active."
        self.state.mode = "handoff_pending"
        self.state.version += 1
        who = self.state.guest_name or ("Verified caller" if self.state.reservation_id else "Unverified caller")
        place = f" · {self.state.unit_name}" if self.state.unit_name else ""
        stay = f" ({self.state.stay_window})" if self.state.stay_window else ""
        issue = f" — {self.state.last_caller_issue[:140]}" if self.state.last_caller_issue else ""
        self.state.summary = f"{who}{place}{stay}{issue} ({reason})."
        call_data = {
            "callId": self.state.call_id,
            "caseId": self.state.case_id,
            "mode": "handoff_pending",
            "version": self.state.version,
            "state": None,
            "terminalReason": None,
            "summary": self.state.summary,
            "evidenceIds": self.state.evidence_ids,
        }
        await self.client.register_call(
            call_id=self.state.call_id,
            livekit_room=self.state.livekit_room,
            org_id=self.state.org_id,
            reservation_id=self.state.reservation_id,
            case_id=self.state.case_id,
            mode="handoff_pending",
            caller_consented=self.state.caller_consented,
            summary=self.state.summary,
            evidence_ids=self.state.evidence_ids,
        )
        if self.state.case_id and self.state.org_id:
            await self.client.publish_event(
                org_id=self.state.org_id,
                case_id=self.state.case_id,
                event_type="handoff.requested",
                data=call_data,
                event_id=f"handoff-{self.state.call_id}-{self.state.version}",
            )
        return "Handoff requested. Tell the caller a team member is being connected and ask them to stay on the line."

    async def confirm_outbound_outcome(self, summary: str) -> str:
        if self.state.outbound_job_id and self.state.org_id and not self.state.outbound_conveyed:
            ok = await self.client.report_job_progress(
                org_id=self.state.org_id,
                job_id=self.state.outbound_job_id,
                status="update_conveyed",
                request_id=f"lk-conv-{self.state.outbound_job_id}",
            )
            self.state.outbound_conveyed = ok
        if self.state.case_id and self.state.org_id and self.state.reservation_id and summary.strip():
            await self.client.add_turn(
                org_id=self.state.org_id,
                reservation_id=self.state.reservation_id,
                case_id=self.state.case_id,
                request_id=f"lk-out-note-{uuid4().hex[:10]}",
                text=f"Outbound call confirmation: {summary.strip()}",
            )
        return "Outbound confirmation logged. Thank the contact politely."

    async def _publish_transcript(self, speaker: str, text: str, *, is_final: bool) -> str | None:
        if not (self.state.case_id and self.state.org_id and self.state.caller_consented):
            return None
        cleaned = redact_text(text.strip())
        if not cleaned:
            return None
        self.state.sequence += 1
        seg_id = f"seg-{uuid4().hex[:12]}"
        await self.client.publish_event(
            org_id=self.state.org_id,
            case_id=self.state.case_id,
            event_type="transcript.segment",
            data={
                "segmentId": seg_id,
                "callId": self.state.call_id,
                "speaker": speaker,
                "sequence": self.state.sequence,
                "occurredAt": self._now(),
                "text": cleaned,
                "isFinal": is_final,
            },
            event_id=seg_id if is_final else None,
        )
        return seg_id

    async def _publish_autonomous_call_state(self, summary: str) -> None:
        if not (self.state.case_id and self.state.org_id) or self.state.autonomous_announced:
            return
        self.state.autonomous_announced = True
        self.state.version += 1
        if summary and not self.state.summary:
            self.state.summary = summary[:180]
        await self.client.publish_event(
            org_id=self.state.org_id,
            case_id=self.state.case_id,
            event_type="call.state",
            data={
                "callId": self.state.call_id,
                "caseId": self.state.case_id,
                "mode": "autonomous",
                "version": self.state.version,
                "state": "connected",
                "terminalReason": None,
                "summary": self.state.summary or "Live voice agent conversation.",
                "evidenceIds": self.state.evidence_ids,
            },
            event_id=f"call-ai-{self.state.call_id}-{self.state.version}",
        )

    async def handle_caller_transcript(
        self,
        text: str,
        *,
        is_final: bool,
        speaker: str = "caller",
    ) -> dict[str, Any]:
        cleaned = text.strip()
        if not cleaned:
            return {"action": "none"}
        if self.state.mode in ("staff_only", "ended"):
            return {"action": "stop"}

        redacted = redact_text(cleaned)

        if self.state.mode == "staff_assist":
            seg_id = await self._publish_transcript(speaker, redacted, is_final=is_final)
            if is_final and seg_id and self.state.case_id and self.state.org_id:
                await self.client.trigger_suggestion(
                    org_id=self.state.org_id,
                    case_id=self.state.case_id,
                    call_id=self.state.call_id,
                    question=redacted,
                    segment_id=seg_id,
                )
            return {"action": "stop"}

        if not is_final:
            if self.state.mode in ("autonomous", "outbound_case") and self.state.case_id:
                await self._publish_transcript(speaker, redacted, is_final=False)
            return {"action": "none"}

        if self.state.mode == "handoff_pending":
            return {"action": "stop"}

        if self.state.mode == "outbound_case":
            await self._publish_autonomous_call_state(redacted)
            await self._publish_transcript(speaker, redacted, is_final=True)
            return {"action": "outbound"}

        if wants_disable_transcription(redacted):
            self.state.caller_consented = False
            await self.request_handoff("declined_transcription")
            return {"action": "decline_transcription"}

        if self.state.mode == "unverified":
            digits = re.sub(r"\D+", "", redacted)
            if len(digits) >= 6:
                await self.verify_code(digits[:6])
                return {"action": "autonomous", "context": await self.ensure_case_and_context("stay overview")}
            handoff_reason = detect_handoff_reason(redacted)
            if handoff_reason:
                await self.request_handoff("unverified_caller")
                return {"action": "handoff", "reason": "unverified_caller"}
            return {"action": "unverified"}

        if self.state.case_id is None and is_filler_greeting(redacted):
            return {"action": "filler"}

        if not is_filler_greeting(redacted):
            self.state.last_caller_issue = redacted

        handoff_reason = detect_handoff_reason(redacted)
        if self.state.case_id is None and self.state.reservation_id:
            created = await self.client.create_case(
                org_id=self.state.org_id,
                reservation_id=self.state.reservation_id,
                request_id=f"lk-open-{self.state.call_id}",
                text=redacted,
            )
            if created and created.get("caseId"):
                self.state.case_id = str(created["caseId"])
                await self.client.register_call(
                    call_id=self.state.call_id,
                    livekit_room=self.state.livekit_room,
                    org_id=self.state.org_id,
                    reservation_id=self.state.reservation_id,
                    case_id=self.state.case_id,
                    mode=self.state.mode,
                    caller_consented=self.state.caller_consented,
                )
                await self._publish_autonomous_call_state(redacted)
        elif self.state.case_id and self.state.reservation_id:
            await self.client.add_turn(
                org_id=self.state.org_id,
                reservation_id=self.state.reservation_id,
                case_id=self.state.case_id,
                request_id=f"lk-turn-{uuid4().hex[:12]}",
                text=redacted,
            )

        await self._publish_autonomous_call_state(redacted)
        await self._publish_transcript(speaker, redacted, is_final=True)
        context_text = await self.ensure_case_and_context(redacted)
        if handoff_reason:
            await self.request_handoff(handoff_reason)
            return {"action": "handoff", "reason": handoff_reason, "context": context_text}
        return {"action": "autonomous", "context": context_text}

    async def handle_assistant_reply(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or self.state.mode not in ("autonomous", "outbound_case") or not self.state.case_id or not self.state.org_id:
            return
        await self.client.post_reply(
            org_id=self.state.org_id,
            case_id=self.state.case_id,
            text=cleaned,
        )
        await self._publish_transcript("assistant", cleaned, is_final=True)

    async def on_staff_joined(self, *, allow_live_assist: bool | None = None) -> str:
        if allow_live_assist is None:
            remote = await self.client.get_call_state(self.state.call_id)
            if remote.get("found"):
                allow_live_assist = bool(remote.get("allowLiveAssist", False))
                self.state.version = max(self.state.version, int(remote.get("version", self.state.version)))
            else:
                allow_live_assist = self.state.allow_live_assist
        self.state.allow_live_assist = bool(allow_live_assist)
        target_mode = (
            "staff_assist"
            if (self.state.caller_consented and self.state.allow_live_assist)
            else "staff_only"
        )
        self.state.mode = target_mode
        self.state.staff_joined = True
        self.state.version += 1
        call_data = {
            "callId": self.state.call_id,
            "caseId": self.state.case_id,
            "mode": target_mode,
            "version": self.state.version,
            "state": "connected",
            "terminalReason": None,
            "summary": self.state.summary,
            "evidenceIds": self.state.evidence_ids,
        }
        await self.client.register_call(
            call_id=self.state.call_id,
            livekit_room=self.state.livekit_room,
            org_id=self.state.org_id,
            reservation_id=self.state.reservation_id,
            case_id=self.state.case_id,
            mode=target_mode,
            caller_consented=self.state.caller_consented,
            summary=self.state.summary,
            evidence_ids=self.state.evidence_ids,
        )
        if self.state.case_id and self.state.org_id:
            await self.client.publish_event(
                org_id=self.state.org_id,
                case_id=self.state.case_id,
                event_type="call.state",
                data=call_data,
                event_id=f"call-conn-{self.state.call_id}-{self.state.version}",
            )
        return target_mode

    def on_pause_assist(self) -> None:
        self.state.mode = "staff_only"
        self.state.allow_live_assist = False

    async def on_call_ended(self) -> None:
        if self.state.mode == "ended":
            return
        self.state.mode = "ended"
        self.state.version += 1
        if self.state.case_id and self.state.org_id:
            await self.client.publish_event(
                org_id=self.state.org_id,
                case_id=self.state.case_id,
                event_type="call.state",
                data={
                    "callId": self.state.call_id,
                    "caseId": self.state.case_id,
                    "mode": "ended",
                    "version": self.state.version,
                    "state": "ended",
                    "terminalReason": "normal_hangup",
                    "summary": self.state.summary,
                    "evidenceIds": self.state.evidence_ids,
                },
                event_id=f"call-end-{self.state.call_id}-{self.state.version}",
            )
        await self.client.cleanup_call(self.state.call_id)

    @staticmethod
    def _now() -> str:
        from .arbio_client import now_iso

        return now_iso()


class ArbioVoiceAgent(Agent):
    def __init__(
        self,
        *,
        coordinator: ArbioCallCoordinator,
        instructions: str,
        live_voice: bool = False,
    ) -> None:
        super().__init__(instructions=instructions)
        self.coordinator = coordinator
        self.live_voice = live_voice

    @function_tool()
    async def lookup_stay_and_knowledge(self, question: str) -> str:
        """Search Arbio's ClickHouse knowledge base and scoped unit equipment and repair records."""
        data = await self.coordinator.ensure_case_and_context(question)
        return f"{data}\n(Complete verified records returned — answer the caller directly in plain speech now.)"

    @function_tool()
    async def verify_reservation_code(self, code: str) -> str:
        """Verify a six digit guest reservation code spoken by an unverified caller."""
        return await self.coordinator.verify_code(code)

    @function_tool()
    async def transfer_to_human(self, reason: str) -> str:
        """Escalate the active call to an Arbio team member for takeover or approval."""
        return await self.coordinator.request_handoff(reason or "guest_requested_human")

    @function_tool()
    async def confirm_outbound_outcome(self, summary: str) -> str:
        """Record that an outbound contractor or guest call update was conveyed and confirmed."""
        return await self.coordinator.confirm_outbound_outcome(summary)

    async def llm_node(
        self,
        chat_ctx: llm.ChatContext,
        tools: list[llm.Tool],
        model_settings: ModelSettings,
    ) -> AsyncIterable[llm.ChatChunk | str]:
        if self.coordinator.state.mode in ("staff_assist", "staff_only", "ended", "handoff_pending"):
            return
        async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
            if self.coordinator.state.mode in ("staff_assist", "staff_only", "ended", "handoff_pending"):
                return
            yield chunk

    async def on_user_turn_completed(
        self,
        turn_ctx: llm.ChatContext,
        new_message: llm.ChatMessage,
    ) -> None:
        if self.live_voice:
            return
        user_text = (new_message.text_content or "").strip()
        if not user_text:
            raise StopResponse()
        directive = await self.coordinator.handle_caller_transcript(user_text, is_final=True)
        action = directive.get("action")
        if action == "stop":
            raise StopResponse()
        if action == "decline_transcription":
            with suppress(Exception):
                self.session.input.set_audio_enabled(False)
            self.session.say("Transcription is disabled. Connecting you directly to a team member.")
            raise StopResponse()
        if action == "handoff":
            self.session.say("I am connecting you with a team member right now. Please stay on the line.")
            raise StopResponse()
        if action == "filler":
            self.session.say("Hi, I am listening. How can I help you with your stay today?")
            raise StopResponse()
        context_text = directive.get("context")
        if context_text:
            turn_ctx.add_message(
                role="system",
                content=f"Verified Arbio case and unit records (ground your reply only in these facts):\n{context_text}",
            )


class StaffWebAgent(Agent):
    def __init__(self, ctx: JobContext, client: ArbioCaseClient, grant: str, participant: str) -> None:
        super().__init__(instructions="Be neutral and laconic. Lead with the answer. Use one short sentence when possible.")
        self.ctx = ctx
        self.client = client
        self.grant = grant
        self.participant = participant

    async def stt_node(
        self, audio: AsyncIterable[rtc.AudioFrame], model_settings: ModelSettings,
    ) -> AsyncIterable[stt.SpeechEvent]:
        fragments: list[str] = []
        async for event in Agent.default.stt_node(self, audio, model_settings):
            if event.type in (stt.SpeechEventType.START_OF_SPEECH, stt.SpeechEventType.FINAL_TRANSCRIPT):
                fragments.clear()
            if event.type == stt.SpeechEventType.INTERIM_TRANSCRIPT and event.alternatives:
                first, *other = event.alternatives
                fragments.append(first.text)
                first = replace(first, text=" ".join(fragments))
                event = replace(event, alternatives=[first, *other])
            yield event

    async def send_turn(self, turn: dict[str, Any]) -> None:
        try:
            await self.ctx.room.local_participant.send_text(
                json.dumps(turn, ensure_ascii=False),
                topic="arbio.voice", destination_identities=[self.participant],
            )
        except Exception:
            log.warning("Staff voice transcript could not be forwarded.")

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings,
    ) -> AsyncIterable[llm.ChatChunk | str]:
        turns = [
            {"role": "employee" if item.role == "user" else "assistant", "text": item.text_content}
            for item in chat_ctx.items
            if isinstance(item, llm.ChatMessage) and item.role in {"user", "assistant"} and item.text_content
        ]
        if not turns or turns[-1]["role"] != "employee":
            return
        question = turns[-1]["text"][:8000]
        turn = {"id": uuid4().hex, "role": "assistant"}
        partial = ""
        try:
            async with aclosing(self.client.stream_staff_chat(self.grant, question, turns[-7:-1])) as frames:
                async for frame in frames:
                    if frame["type"] == "text":
                        partial = frame["text"]
                        await self.send_turn({**turn, "text": partial, "final": False})
                    elif frame["type"] == "done":
                        result = frame["data"]
                        break
                else:
                    raise RuntimeError("Staff voice response ended before completion.")
        except asyncio.CancelledError:
            if partial:
                await self.send_turn({**turn, "text": partial, "final": True})
            raise
        except Exception as exc:
            response = getattr(exc, "response", None)
            log.warning("Staff voice retrieval failed: %s (HTTP %s)", type(exc).__name__,
                        getattr(response, "status_code", "unavailable"))
            result = {"reply": "The case lookup is unavailable.", "citations": [], "source": "rag_derived"}
        reply = result.get("reply") or "No matching record."
        await self.send_turn({**turn, "text": reply, "final": True, "answer": result})
        spoken = re.sub(r"(?m)^\s*(?:[-*]|\d+\.)\s+", "", reply)
        spoken = re.sub(r"\*\*(.+?)\*\*|`([^`]+)`", lambda match: match[1] or match[2], spoken)
        yield ". ".join(line.strip().rstrip(".") for line in spoken.splitlines() if line.strip())


def prewarm(process: JobProcess) -> None:
    process.userdata["vad"] = silero.VAD.load()


def create_server(settings: AgentSettings, *, staff_web: bool = False) -> AgentServer:
    server = AgentServer(
        host="127.0.0.1",
        port=0,
        num_idle_processes=1,
        ws_url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret.get_secret_value(),
    )
    server.setup_fnc = prewarm
    agent_name = settings.livekit_agent_name
    if staff_web:
        agent_name = settings.livekit_staff_agent_name or f"{agent_name}-staff"
    server.rtc_session(entrypoint, agent_name=agent_name)
    return server


def _parse_job_metadata(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text.startswith("{"):
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def uses_gemini_live(model_name: str) -> bool:
    return "live" in (model_name or "").strip().lower()


def build_agent_session(settings: AgentSettings, *, vad: Any, staff_web: bool = False) -> tuple[AgentSession, bool]:
    gradium_key = settings.gradium_api_key.get_secret_value()
    google_key = settings.google_api_key.get_secret_value()
    voice_model = (settings.gemini_voice_model or settings.gemini_model).strip()
    if not staff_web and uses_gemini_live(voice_model):
        session = AgentSession(
            llm=google.realtime.RealtimeModel(
                model=voice_model,
                api_key=google_key,
                api_version="v1beta",
                voice=settings.gemini_voice_name or "Puck",
                input_audio_transcription=genai_types.AudioTranscriptionConfig(),
                output_audio_transcription=genai_types.AudioTranscriptionConfig(),
            )
        )
        return session, True
    raw_effort = (settings.gemini_thinking_level or "none").strip().lower()
    effort = raw_effort if raw_effort in {"none", "minimal", "low", "medium", "high"} else "none"
    session = AgentSession(
        vad=vad,
        stt=gradium.STT(
            api_key=gradium_key,
            language=settings.gradium_staff_language if staff_web else settings.gradium_language,
        ),
        llm=openai.LLM(
            model=settings.gemini_model if staff_web else voice_model,
            api_key=google_key,
            base_url=GEMINI_COMPATIBILITY_URL,
            reasoning_effort=effort,
            _strict_tool_schema=False,
        ),
        tts=gradium.TTS(
            api_key=gradium_key,
            **({"voice_id": settings.gradium_voice_id} if settings.gradium_voice_id else {}),
        ),
    )
    return session, False


async def entrypoint(ctx: JobContext) -> None:
    settings = AgentSettings()
    await ctx.connect()
    dispatch_metadata = _parse_job_metadata(ctx.job.metadata) or {}
    is_staff_web = dispatch_metadata.get("mode") == "staff-web"
    grant = dispatch_metadata.get("grant")
    async with asyncio.timeout(45):
        if is_staff_web:
            participant = dispatch_metadata.get("participant")
            if not isinstance(participant, str) or not isinstance(grant, str):
                return
            caller = await ctx.wait_for_participant(identity=participant)
        else:
            caller = await ctx.wait_for_participant(kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP)

    gradium_key = settings.gradium_api_key.get_secret_value()
    session, is_live_voice = build_agent_session(settings, vad=ctx.proc.userdata["vad"], staff_web=is_staff_web)
    log.info(
        "LiveKit phone session initialized room=%s live_voice=%s model=%s",
        ctx.room.name,
        is_live_voice,
        settings.gemini_voice_model if is_live_voice else settings.gemini_model,
    )

    if is_staff_web:
        client = ArbioCaseClient(
            base_url=settings.api_internal_url,
            voice_token=settings.voice_service_token.get_secret_value(),
        )
        ctx.add_shutdown_callback(client.aclose)
        agent = StaffWebAgent(ctx, client, grant, caller.identity)
        await session.start(
            agent=agent,
            room=ctx.room,
            room_options=room_io.RoomOptions(participant_identity=caller.identity),
        )
        return

    if ctx.job.metadata == CALLBACK_METADATA:
        agent = Agent(instructions=REHEARSAL_INSTRUCTIONS)
        await session.start(
            agent=agent,
            room=ctx.room,
            room_options=room_io.RoomOptions(participant_identity=caller.identity),
        )
        if is_live_voice:
            session.generate_reply(
                instructions="Introduce yourself briefly, share one surprising, accurate fact, and invite a follow-up.",
            )
        else:
            opening = agent.chat_ctx.copy()
            opening.add_message(
                role="user",
                content="I requested an interactive callback. Start by sharing a random fact.",
            )
            session.generate_reply(
                chat_ctx=opening,
                instructions="Introduce yourself briefly, share one surprising, accurate fact, and invite a follow-up.",
                tool_choice="none",
            )
        return

    arbio = ArbioCaseClient(
        base_url=settings.api_internal_url,
        voice_token=settings.voice_service_token.get_secret_value(),
    )
    meta = _parse_job_metadata(ctx.job.metadata or "")
    is_outbound = bool(meta and meta.get("mode") == "outbound_case")
    call_id = str(meta.get("callId")) if is_outbound and meta and meta.get("callId") else ctx.room.name
    coordinator = ArbioCallCoordinator(
        client=arbio,
        call_id=call_id,
        livekit_room=ctx.room.name,
    )

    if is_outbound and meta:
        opening_text = await coordinator.initialize_outbound(meta)
        instructions = ARBIO_OUTBOUND_INSTRUCTIONS
    else:
        caller_phone = extract_caller_phone(caller)
        opening_text = await coordinator.initialize_inbound(caller_phone)
        facts_block = format_evidence_context(
            unit_name=coordinator.state.unit_name,
            evidence=coordinator.state.facts,
        )
        instructions = (
            f"{ARBIO_INBOUND_INSTRUCTIONS}\n\nInitial stay records:\n{facts_block}"
            if facts_block
            else ARBIO_INBOUND_INSTRUCTIONS
        )

    agent = ArbioVoiceAgent(coordinator=coordinator, instructions=instructions, live_voice=is_live_voice)
    end_event = asyncio.Event()
    track_stt_tasks: list[asyncio.Task[Any]] = []
    pending_staff_tracks: list[rtc.Track] = []
    caller_audio_tracks: list[rtc.Track] = []
    started_track_sids: set[str] = set()

    for pub in caller.track_publications.values():
        pub_track = getattr(pub, "track", None)
        if pub_track is not None and getattr(pub_track, "kind", None) == rtc.TrackKind.KIND_AUDIO:
            caller_audio_tracks.append(pub_track)

    def stop_track_stt() -> None:
        for task in list(track_stt_tasks):
            if not task.done():
                task.cancel()
        track_stt_tasks.clear()

    def start_track_stt(track: rtc.Track, *, speaker: str) -> None:
        sid = f"{speaker}:{getattr(track, 'sid', '') or id(track)}"
        if coordinator.state.mode != "staff_assist" or sid in started_track_sids:
            return
        started_track_sids.add(sid)

        async def _run_track_stt() -> None:
            language = settings.gradium_staff_language if speaker == "staff" else settings.gradium_language
            speaker_stt = gradium.STT(api_key=gradium_key, language=language)
            stt_stream = speaker_stt.stream()
            audio_stream = rtc.AudioStream(track, sample_rate=24000, num_channels=1)

            async def _push_frames() -> None:
                async for event in audio_stream:
                    if coordinator.state.mode != "staff_assist":
                        break
                    stt_stream.push_frame(event.frame)
                stt_stream.end_input()

            async def _read_events() -> None:
                async for ev in stt_stream:
                    if coordinator.state.mode != "staff_assist":
                        break
                    if not ev.alternatives:
                        continue
                    text = (ev.alternatives[0].text or "").strip()
                    if not text:
                        continue
                    if ev.type == stt.SpeechEventType.INTERIM_TRANSCRIPT:
                        await coordinator.handle_caller_transcript(text, is_final=False, speaker=speaker)
                    elif ev.type == stt.SpeechEventType.FINAL_TRANSCRIPT:
                        await coordinator.handle_caller_transcript(text, is_final=True, speaker=speaker)

            try:
                await asyncio.gather(_push_frames(), _read_events())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Track STT stream stopped call=%s speaker=%s err=%s", coordinator.state.call_id, speaker, exc)
            finally:
                with suppress(Exception):
                    await stt_stream.aclose()
                with suppress(Exception):
                    await audio_stream.aclose()

        track_stt_tasks.append(asyncio.create_task(_run_track_stt()))

    async def cutover_to_staff(allow_live: bool | None = None) -> None:
        if coordinator.state.staff_joined:
            return
        with suppress(Exception):
            await session.interrupt()
        with suppress(Exception):
            session.output.set_audio_enabled(False)
        if is_live_voice:
            with suppress(Exception):
                session.input.set_audio_enabled(False)
        mode = await coordinator.on_staff_joined(allow_live_assist=allow_live)
        if mode == "staff_only":
            stop_track_stt()
            with suppress(Exception):
                session.input.set_audio_enabled(False)
        else:
            if is_live_voice:
                for ctrack in list(caller_audio_tracks):
                    start_track_stt(ctrack, speaker="caller")
            for track in list(pending_staff_tracks):
                start_track_stt(track, speaker="staff")
            pending_staff_tracks.clear()
        log.info("LiveKit call cutover call=%s mode=%s live_voice=%s", coordinator.state.call_id, mode, is_live_voice)

    async def _handle_live_user_final(transcript: str) -> None:
        directive = await coordinator.handle_caller_transcript(transcript, is_final=True)
        action = directive.get("action")
        if action == "decline_transcription":
            with suppress(Exception):
                session.input.set_audio_enabled(False)
            with suppress(Exception):
                await session.interrupt()
            session.generate_reply(
                instructions="Say briefly: Transcription is disabled. Connecting you directly to a team member.",
            )
        elif action == "handoff":
            with suppress(Exception):
                await session.interrupt()
            session.generate_reply(
                instructions="Say briefly: I am connecting you with a team member right now. Please stay on the line.",
            )

    @session.on("conversation_item_added")
    def _on_item(ev: Any) -> None:
        item = getattr(ev, "item", None)
        if item is None:
            return
        role = getattr(item, "role", None)
        text = (getattr(item, "text_content", "") or "").strip()
        if role == "assistant" and text and text != opening_text:
            asyncio.create_task(coordinator.handle_assistant_reply(text))

    @session.on("user_input_transcribed")
    def _on_transcribed(ev: Any) -> None:
        transcript = str(getattr(ev, "transcript", "") or "").strip()
        if not transcript:
            return
        is_final = bool(getattr(ev, "is_final", False))
        mode = coordinator.state.mode
        if is_live_voice and is_final and mode in ("autonomous", "unverified", "outbound_case"):
            asyncio.create_task(_handle_live_user_final(transcript))
        if is_final or (is_live_voice and mode == "staff_assist"):
            return
        if mode in ("staff_assist", "autonomous", "outbound_case"):
            asyncio.create_task(
                coordinator.handle_caller_transcript(transcript, is_final=False)
            )

    @ctx.room.on("participant_connected")
    def _on_participant_connected(participant: rtc.RemoteParticipant) -> None:
        if participant.identity != caller.identity and participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            asyncio.create_task(cutover_to_staff())

    @ctx.room.on("track_subscribed")
    def _on_track_subscribed(
        track: rtc.Track,
        _publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if track.kind != rtc.TrackKind.KIND_AUDIO or participant.kind != rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
            return
        if participant.identity == caller.identity:
            if track not in caller_audio_tracks:
                caller_audio_tracks.append(track)
            if is_live_voice and coordinator.state.mode == "staff_assist":
                start_track_stt(track, speaker="caller")
            return
        if coordinator.state.mode == "staff_assist":
            start_track_stt(track, speaker="staff")
        else:
            pending_staff_tracks.append(track)
            if not coordinator.state.staff_joined:
                asyncio.create_task(cutover_to_staff())

    @ctx.room.on("participant_disconnected")
    def _on_participant_disconnected(participant: rtc.RemoteParticipant) -> None:
        sip_left = [
            p for p in ctx.room.remote_participants.values()
            if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP and p.identity != participant.identity
        ]
        if not sip_left:
            end_event.set()

    @ctx.room.on("data_received")
    def _on_data(packet: rtc.DataPacket) -> None:
        try:
            msg = json.loads(packet.data.decode("utf-8"))
        except Exception:
            return
        kind = msg.get("type")
        if kind == "staff_accepting":
            coordinator.state.allow_live_assist = bool(msg.get("allowLiveAssist", False))
        elif kind == "pause_assist":
            coordinator.on_pause_assist()
            stop_track_stt()
            with suppress(Exception):
                session.input.set_audio_enabled(False)

    async def poll_control_state() -> None:
        while not end_event.is_set():
            await asyncio.sleep(1.0)
            if coordinator.state.mode not in ("handoff_pending", "staff_assist"):
                continue
            remote = await arbio.get_call_state(coordinator.state.call_id)
            if not remote.get("found"):
                continue
            if remote.get("mode") == "staff_only" and coordinator.state.mode == "staff_assist":
                coordinator.on_pause_assist()
                stop_track_stt()
                with suppress(Exception):
                    session.input.set_audio_enabled(False)
            elif remote.get("allowLiveAssist") != coordinator.state.allow_live_assist:
                coordinator.state.allow_live_assist = bool(remote.get("allowLiveAssist", False))

    await session.start(
        agent=agent,
        room=ctx.room,
        room_options=room_io.RoomOptions(
            participant_identity=caller.identity,
            close_on_disconnect=False,
        ),
    )
    poll_task = asyncio.create_task(poll_control_state())
    try:
        if is_live_voice:
            session.generate_reply(
                instructions=f"Speak this greeting concisely and naturally: {opening_text}",
                allow_interruptions=True,
            )
        else:
            session.say(opening_text, allow_interruptions=True)
        await end_event.wait()
    finally:
        stop_track_stt()
        poll_task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await poll_task
        await coordinator.on_call_ended()
        with suppress(Exception):
            await session.aclose()
        with suppress(Exception):
            await arbio.aclose()


if __name__ == "__main__":
    cli.run_app(create_server(AgentSettings(), staff_web=os.environ.get("ARBIO_STAFF_VOICE_WORKER") == "1"))

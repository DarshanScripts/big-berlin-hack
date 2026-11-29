from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{7,}\d")
CODE_RE = re.compile(r"\b\d{6}\b")

FILLER_WORDS = frozenset(
    {"yes", "yeah", "yep", "ok", "okay", "hi", "hello", "hey", "um", "uh", "thanks", "thank", "you"}
)

STAFF_TRIGGERS = (
    "human",
    "person",
    "agent",
    "someone",
    "representative",
    "refund",
    "compensation",
    "money back",
    "hotel",
    "relocat",
    "move to another",
    "entry consent",
    "owner approval",
)


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def redact_text(text: str) -> str:
    masked = EMAIL_RE.sub("[redacted-email]", text)
    masked = PHONE_RE.sub("[redacted-phone]", masked)
    masked = CODE_RE.sub("[redacted-code]", masked)
    return masked


def classify_issue(text: str) -> str:
    lower = text.lower()
    if any(k in lower for k in ("wifi", "wi-fi", "internet", "router", "network", "fiber")):
        return "internet"
    if any(k in lower for k in ("heat", "boiler", "radiator", "hot water", "cold", "heater")):
        return "heating"
    return "other"


def detect_handoff_reason(text: str) -> str | None:
    lower = text.lower()
    for trigger in STAFF_TRIGGERS:
        if trigger in lower:
            if trigger in ("human", "person", "agent", "someone", "representative"):
                return "guest_requested_human"
            if trigger in ("refund", "compensation", "money back"):
                return "compensation_review_required"
            if trigger in ("hotel", "relocat", "move to another"):
                return "relocation_decision_required"
            return "staff_approval_required"
    return None


def wants_disable_transcription(text: str) -> bool:
    lower = text.lower()
    return any(
        phrase in lower
        for phrase in ("no transcription", "disable transcription", "decline transcription", "stop transcribing")
    )


def is_filler_greeting(text: str) -> bool:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return bool(words) and len(words) <= 3 and set(words).issubset(FILLER_WORDS)


class ArbioCaseClient:
    def __init__(
        self,
        *,
        base_url: str,
        voice_token: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.voice_token = voice_token
        self._external_client = http_client
        self._owned_client: httpx.AsyncClient | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.voice_token)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.voice_token}"}

    async def aclose(self) -> None:
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None

    def _client(self) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None or self._owned_client.is_closed:
            self._owned_client = httpx.AsyncClient(timeout=15.0)
        return self._owned_client

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return await self._client().request(
            method, f"{self.base_url}{path}", headers=self._headers(), **kwargs
        )

    async def stream_staff_chat(
        self, grant: str, message: str, history: list[dict[str, str]],
    ) -> AsyncGenerator[dict[str, Any], None]:
        async with self._client().stream(
            "POST", f"{self.base_url}/api/internal/voice/staff-chat",
            headers={**self._headers(), "Accept": "application/x-ndjson"},
            json={"grant": grant, "message": message, "history": history},
        ) as response:
            response.raise_for_status()
            if "application/x-ndjson" not in response.headers.get("content-type", ""):
                await response.aread()
                yield {"type": "done", "data": response.json()}
                return
            async for line in response.aiter_lines():
                if line.strip():
                    yield json.loads(line)

    async def resolve_caller(self, caller_phone: str) -> dict[str, Any]:
        if not self.is_configured:
            return {"matched": False, "orgId": "", "reservationId": None, "caseId": None, "facts": []}
        resp = await self._request(
            "POST", "/api/internal/voice/caller/resolve", json={"callerPhone": caller_phone}
        )
        resp.raise_for_status()
        return resp.json()

    async def consume_phone_code(self, code: str) -> dict[str, Any] | None:
        if not self.is_configured:
            return None
        resp = await self._request(
            "POST", "/api/internal/voice/phone-code/consume", json={"code": code}
        )
        if resp.status_code != 200:
            return None
        return resp.json()

    async def register_call(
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
        if not self.is_configured:
            return {"found": False}
        resp = await self._request(
            "POST",
            "/api/internal/voice/calls/register",
            json={
                "callId": call_id,
                "livekitRoom": livekit_room,
                "orgId": org_id,
                "reservationId": reservation_id,
                "caseId": case_id,
                "mode": mode,
                "callerConsented": caller_consented,
                "summary": summary,
                "evidenceIds": evidence_ids,
            },
        )
        resp.raise_for_status()
        return resp.json()

    async def get_call_state(self, call_id: str) -> dict[str, Any]:
        if not self.is_configured:
            return {"found": False}
        resp = await self._request("GET", f"/api/internal/voice/calls/{call_id}/state")
        if resp.status_code != 200:
            return {"found": False}
        return resp.json()

    async def create_case(
        self,
        *,
        org_id: str,
        reservation_id: str,
        request_id: str,
        text: str,
        issue_type: str | None = None,
    ) -> dict[str, Any] | None:
        if not self.is_configured:
            return None
        resp = await self._request(
            "POST",
            "/api/internal/voice/cases",
            json={
                "orgId": org_id,
                "reservationId": reservation_id,
                "requestId": request_id,
                "issueType": issue_type or classify_issue(text),
                "text": redact_text(text),
                "replyInCall": True,
            },
        )
        if resp.status_code != 201:
            return None
        return resp.json()

    async def add_turn(
        self,
        *,
        org_id: str,
        reservation_id: str,
        case_id: str,
        request_id: str,
        text: str,
    ) -> bool:
        if not self.is_configured:
            return False
        resp = await self._request(
            "POST",
            f"/api/internal/voice/cases/{case_id}/turns",
            json={
                "orgId": org_id,
                "reservationId": reservation_id,
                "requestId": request_id,
                "text": redact_text(text),
            },
        )
        return resp.status_code in (200, 202)

    async def get_case(self, *, org_id: str, case_id: str) -> dict[str, Any] | None:
        if not self.is_configured:
            return None
        resp = await self._request(
            "GET", f"/api/internal/voice/cases/{case_id}", params={"orgId": org_id}
        )
        if resp.status_code != 200:
            return None
        return resp.json()

    async def search_evidence(
        self, *, org_id: str, case_id: str, query: str
    ) -> dict[str, Any] | None:
        if not self.is_configured:
            return None
        resp = await self._request(
            "POST",
            f"/api/internal/voice/cases/{case_id}/evidence",
            json={"orgId": org_id, "query": redact_text(query)},
        )
        if resp.status_code != 200:
            return None
        return resp.json()

    async def post_reply(
        self,
        *,
        org_id: str,
        case_id: str,
        text: str,
        request_id: str | None = None,
    ) -> bool:
        if not self.is_configured:
            return False
        snapshot = await self.get_case(org_id=org_id, case_id=case_id)
        if not snapshot or snapshot.get("replyOwner") != "assistant" or snapshot.get("status") == "closed":
            return False
        req_id = request_id or f"lk-reply-{uuid4().hex[:12]}"
        resp = await self._request(
            "POST",
            f"/api/internal/voice/cases/{case_id}/reply",
            json={
                "orgId": org_id,
                "requestId": req_id,
                "expectedVersion": snapshot["version"],
                "text": redact_text(text),
            },
        )
        if resp.status_code == 409:
            fresh = await self.get_case(org_id=org_id, case_id=case_id)
            if not fresh or fresh.get("replyOwner") != "assistant" or fresh.get("status") == "closed":
                return False
            resp = await self._request(
                "POST",
                f"/api/internal/voice/cases/{case_id}/reply",
                json={
                    "orgId": org_id,
                    "requestId": f"{req_id}-r1",
                    "expectedVersion": fresh["version"],
                    "text": redact_text(text),
                },
            )
        return resp.status_code == 200

    async def publish_event(
        self,
        *,
        org_id: str,
        case_id: str,
        event_type: str,
        data: dict[str, Any],
        event_id: str | None = None,
    ) -> bool:
        if not self.is_configured:
            return False
        resp = await self._request(
            "POST",
            "/api/internal/voice/events",
            json={
                "orgId": org_id,
                "event": {
                    "eventId": event_id,
                    "type": event_type,
                    "caseId": case_id,
                    "occurredAt": now_iso(),
                    "data": data,
                },
            },
        )
        return resp.status_code in (200, 204)

    async def trigger_suggestion(
        self,
        *,
        org_id: str,
        case_id: str,
        call_id: str,
        question: str,
        segment_id: str | None = None,
    ) -> bool:
        if not self.is_configured:
            return False
        resp = await self._request(
            "POST",
            f"/api/internal/voice/calls/{call_id}/suggest",
            json={
                "orgId": org_id,
                "caseId": case_id,
                "question": redact_text(question),
                "segmentId": segment_id,
            },
        )
        return resp.status_code in (200, 204)

    async def report_job_progress(
        self,
        *,
        org_id: str,
        job_id: str,
        status: str,
        request_id: str | None = None,
        provider_id: str | None = None,
    ) -> bool:
        if not self.is_configured:
            return False
        resp = await self._request(
            "POST",
            f"/api/internal/voice/jobs/{job_id}/progress",
            json={
                "orgId": org_id,
                "requestId": request_id or f"lk-prog-{job_id}-{status}",
                "status": status,
                "providerId": provider_id,
            },
        )
        return resp.status_code in (200, 204)

    async def cleanup_call(self, call_id: str) -> None:
        if not self.is_configured:
            return
        try:
            await self._request("POST", f"/api/internal/voice/calls/{call_id}/cleanup")
        except Exception:
            return

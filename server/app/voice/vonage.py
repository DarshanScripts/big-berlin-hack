from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import jwt

from app.store import Problem, digest, now, settings, transaction


def verify_vonage_signature(
    authorization_header: str | None,
    raw_body: bytes,
    signature_secret: str,
) -> dict[str, Any]:
    if not signature_secret:
        raise Problem(503, "vonage_unconfigured", "Vonage webhook signature secret not configured.")
    if not authorization_header or not authorization_header.lower().startswith("bearer "):
        raise Problem(401, "signature_invalid", "Missing Vonage Bearer signature.")
    token = authorization_header.split(" ", 1)[1].strip()
    try:
        claims = jwt.decode(
            token,
            signature_secret,
            algorithms=["HS256"],
            leeway=30,
            options={"verify_aud": False},
        )
    except jwt.PyJWTError as exc:
        raise Problem(401, "signature_invalid", f"Invalid Vonage webhook signature: {exc}") from exc

    expected_hash = claims.get("payload_hash")
    if expected_hash is not None:
        actual_hash = hashlib.sha256(raw_body).hexdigest()
        if not hmac.compare_digest(str(expected_hash), actual_hash):
            raise Problem(401, "signature_invalid", "Vonage payload hash mismatch.")
    return claims


def build_vonage_ws_auth_token(signature_secret: str, call_id: str, leg_role: str) -> str:
    ts = int(time.time())
    payload = {
        "iat": ts,
        "exp": ts + 300,
        "sub": call_id,
        "leg_role": leg_role,
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, signature_secret, algorithm="HS256")


def build_vonage_app_jwt(application_id: str, private_key_path: str) -> str:
    private_key = Path(private_key_path).read_text(encoding="utf-8")
    ts = int(time.time())
    payload = {
        "application_id": application_id,
        "iat": ts,
        "exp": ts + 900,
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(payload, private_key, algorithm="RS256")


def issue_media_token(*, call_id: str, leg_role: str, leg_uuid: str, ttl_seconds: int = 120) -> str:
    raw = secrets.token_urlsafe(32)
    expires = (now() + timedelta(seconds=ttl_seconds)).isoformat()
    with transaction(write=True) as db:
        db.execute(
            "INSERT INTO media_tokens(digest, call_id, leg_role, leg_uuid, expires) VALUES (?, ?, ?, ?, ?)",
            (digest(raw), call_id, leg_role, leg_uuid, expires),
        )
    return raw


def consume_media_token(raw_token: str, *, expected_leg_uuid: str | None = None) -> tuple[str, str, str]:
    with transaction(write=True) as db:
        row = db.execute(
            """DELETE FROM media_tokens
               WHERE digest = ? AND expires > ?
               RETURNING call_id, leg_role, leg_uuid""",
            (digest(raw_token), now().isoformat()),
        ).fetchone()
    if row is None:
        raise Problem(401, "media_token_invalid", "Invalid or expired media token.")
    if expected_leg_uuid and row["leg_uuid"] != expected_leg_uuid:
        raise Problem(401, "media_leg_mismatch", "Media token does not match leg.")
    return str(row["call_id"]), str(row["leg_role"]), str(row["leg_uuid"])


def ncco_inbound_disclosure(webhook_base: str, leg_token: str) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    return [
        {
            "action": "talk",
            "text": (
                "Welcome to Arbio support. This call uses an automated assistant. "
                "Enter or say your six digit code now, or press zero for a team member."
            ),
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf", "speech"],
            "dtmf": {"maxDigits": 7, "submitOnHash": True, "timeOut": 10},
            "speech": {
                "language": "en-US",
                "endOnSilence": 2.0,
                "maxDuration": 10,
                "context": ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"],
            },
            "eventUrl": [f"{base}/webhooks/vonage/input/{leg_token}?step=code"],
            "eventMethod": "POST",
        },
    ]


def ncco_collect_consent(webhook_base: str, leg_token: str) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    return [
        {
            "action": "talk",
            "text": (
                "Reservation verified. Press or say 1 to consent to AI transcription and live assistance. "
                "Press or say 2 to decline and connect directly to a person."
            ),
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf", "speech"],
            "dtmf": {"maxDigits": 1, "timeOut": 10},
            "speech": {"language": "en-US", "endOnSilence": 1.5, "maxDuration": 8, "context": ["one", "two", "yes", "no"]},
            "eventUrl": [f"{base}/webhooks/vonage/input/{leg_token}?step=consent"],
            "eventMethod": "POST",
        },
    ]


def ncco_connect_websocket(
    *,
    wss_base: str,
    media_token: str,
    signature_secret: str,
    call_id: str,
    leg_role: str,
    leg_uuid: str,
    announcement: str | None = None,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    if announcement:
        actions.append({"action": "talk", "text": announcement})
    headers: dict[str, str] = {
        "x-arbio-call-id": call_id,
        "x-arbio-leg-role": leg_role,
        "x-arbio-leg-uuid": leg_uuid,
    }
    if signature_secret:
        headers["Authorization"] = f"Bearer {build_vonage_ws_auth_token(signature_secret, call_id, leg_role)}"
    actions.append(
        {
            "action": "connect",
            "endpoint": [
                {
                    "type": "websocket",
                    "uri": f"{wss_base.rstrip('/')}/webhooks/vonage/media/{media_token}",
                    "content-type": "audio/l16;rate=16000",
                    "headers": headers,
                }
            ],
        }
    )
    return actions


def ncco_staff_accept_prompt(webhook_base: str, leg_token: str, brief: str) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    safe_brief = brief[:280] if brief else "Verified guest waiting for handoff."
    return [
        {
            "action": "talk",
            "text": f"Arbio handoff brief. {safe_brief} Press or say 1 to accept and join the caller.",
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf", "speech"],
            "dtmf": {"maxDigits": 1, "timeOut": 10},
            "speech": {"language": "en-US", "endOnSilence": 1.5, "maxDuration": 8, "context": ["one", "yes", "accept", "two", "no"]},
            "eventUrl": [f"{base}/webhooks/vonage/input/{leg_token}?step=staff_accept"],
            "eventMethod": "POST",
        },
    ]


def ncco_outbound_disclosure(webhook_base: str, leg_token: str, purpose: str) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    return [
        {
            "action": "talk",
            "text": (
                f"Hello from Arbio property operations regarding {purpose}. "
                "Press or say 1 to confirm and hear the details, or press 2 to decline."
            ),
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf", "speech"],
            "dtmf": {"maxDigits": 1, "timeOut": 10},
            "speech": {"language": "en-US", "endOnSilence": 1.5, "maxDuration": 8, "context": ["one", "yes", "two", "no"]},
            "eventUrl": [f"{base}/webhooks/vonage/input/{leg_token}?step=outbound_confirm"],
            "eventMethod": "POST",
        },
    ]


class VonageVoiceClient:
    def __init__(self, *, http_client: httpx.AsyncClient | None = None) -> None:
        self._http = http_client

    async def create_outbound_call(
        self,
        *,
        to_number: str,
        leg_token: str,
        ncco: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not settings.vonage_application_id or not settings.vonage_private_key_path or not settings.vonage_voice_number:
            return {
                "providerId": f"von_sim_{secrets.token_hex(6)}",
                "status": "ringing",
                "simulated": True,
            }
        token = build_vonage_app_jwt(settings.vonage_application_id, settings.vonage_private_key_path)
        base = settings.public_webhook_base_url.rstrip("/")
        payload = {
            "to": [{"type": "phone", "number": to_number.lstrip("+")}],
            "from": {"type": "phone", "number": settings.vonage_voice_number.lstrip("+")},
            "ncco": ncco,
            "event_url": [f"{base}/webhooks/vonage/events/{leg_token}"],
            "event_method": "POST",
        }
        client = self._http or httpx.AsyncClient(timeout=10.0)
        close_after = self._http is None
        try:
            resp = await client.post(
                "https://api.nexmo.com/v1/calls",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "providerId": data.get("uuid") or data.get("conversation_uuid"),
                "status": "ringing",
            }
        except httpx.TimeoutException:
            return {"providerId": None, "status": "needs_review"}
        finally:
            if close_after:
                await client.aclose()

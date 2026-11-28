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

from app.config import Settings
from app.contracts import to_rfc3339, utc_now
from app.db import Database, hash_secret
from app.errors import unauthorized


def verify_vonage_signature(
    authorization_header: str | None,
    raw_body: bytes,
    signature_secret: str,
) -> dict[str, Any]:
    if not signature_secret:
        raise unauthorized("Vonage webhook signature secret not configured")
    if not authorization_header or not authorization_header.lower().startswith("bearer "):
        raise unauthorized("Missing Vonage Bearer signature")
    token = authorization_header.split(" ", 1)[1].strip()
    try:
        claims = jwt.decode(
            token,
            signature_secret,
            algorithms=["HS256"],
            options={"verify_aud": False},
        )
    except jwt.PyJWTError as exc:
        raise unauthorized(f"Invalid Vonage webhook signature: {exc}") from exc

    expected_hash = claims.get("payload_hash")
    if expected_hash is not None:
        actual_hash = hashlib.sha256(raw_body).hexdigest()
        if not hmac.compare_digest(str(expected_hash), actual_hash):
            raise unauthorized("Vonage payload hash mismatch")
    return claims


def build_vonage_ws_auth_token(signature_secret: str, call_id: str, leg_role: str) -> str:
    now = int(time.time())
    payload = {
        "iat": now,
        "exp": now + 300,
        "sub": call_id,
        "leg_role": leg_role,
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, signature_secret, algorithm="HS256")


def build_vonage_app_jwt(application_id: str, private_key_path: str) -> str:
    private_key = Path(private_key_path).read_text(encoding="utf-8")
    now = int(time.time())
    payload = {
        "application_id": application_id,
        "iat": now,
        "exp": now + 900,
        "jti": secrets.token_hex(12),
    }
    return jwt.encode(payload, private_key, algorithm="RS256")


def issue_media_token(
    db: Database,
    *,
    call_id: str,
    leg_role: str,
    leg_uuid: str,
    ttl_seconds: int = 120,
) -> str:
    raw = secrets.token_urlsafe(32)
    now = utc_now()
    expires = to_rfc3339(now + timedelta(seconds=ttl_seconds)) or ""
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO media_tokens(token_hash, call_id, leg_role, leg_uuid, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (hash_secret(raw), call_id, leg_role, leg_uuid, expires, to_rfc3339(now)),
        )
    return raw


def consume_media_token(
    db: Database,
    raw_token: str,
    *,
    expected_leg_uuid: str | None = None,
) -> tuple[str, str, str]:
    now = utc_now()
    now_iso = to_rfc3339(now) or ""
    token_hash = hash_secret(raw_token)
    with db.transaction() as conn:
        row = conn.execute(
            """
            SELECT call_id, leg_role, leg_uuid, expires_at, consumed_at
            FROM media_tokens
            WHERE token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None or row["consumed_at"] is not None:
            raise unauthorized("Invalid or already used media token")
        expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
        if expires <= now:
            raise unauthorized("Media token expired")
        if expected_leg_uuid and row["leg_uuid"] != expected_leg_uuid:
            raise unauthorized("Media token does not match call leg")
        updated = conn.execute(
            "UPDATE media_tokens SET consumed_at = ? WHERE token_hash = ? AND consumed_at IS NULL",
            (now_iso, token_hash),
        ).rowcount
        if updated != 1:
            raise unauthorized("Media token already consumed")
        return str(row["call_id"]), str(row["leg_role"]), str(row["leg_uuid"])


def ncco_inbound_disclosure(webhook_base: str, leg_token: str) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    return [
        {
            "action": "talk",
            "text": (
                "Welcome to Arbio guest support. This call uses an automated assistant. "
                "Enter your six digit reservation code followed by pound, or press zero to speak with a team member."
            ),
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf"],
            "dtmf": {"maxDigits": 6, "submitOnHash": True, "timeOut": 8},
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
                "Your reservation is verified. Press 1 to consent to AI transcription and live assistance "
                "with our assistant or staff. Press 2 to decline transcription and connect directly to a person."
            ),
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf"],
            "dtmf": {"maxDigits": 1, "timeOut": 8},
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
        headers["Authorization"] = (
            f"Bearer {build_vonage_ws_auth_token(signature_secret, call_id, leg_role)}"
        )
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


def ncco_staff_accept_prompt(
    webhook_base: str, leg_token: str, brief: str
) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    safe_brief = brief[:280] if brief else "Verified guest waiting for handoff."
    return [
        {
            "action": "talk",
            "text": f"Arbio handoff brief. {safe_brief} Press 1 to accept and join the caller.",
            "bargeIn": True,
        },
        {
            "action": "input",
            "type": ["dtmf"],
            "dtmf": {"maxDigits": 1, "timeOut": 10},
            "eventUrl": [f"{base}/webhooks/vonage/input/{leg_token}?step=staff_accept"],
            "eventMethod": "POST",
        },
    ]


def ncco_outbound_disclosure(
    webhook_base: str, leg_token: str, role: str
) -> list[dict[str, Any]]:
    base = webhook_base.rstrip("/")
    if role == "guest":
        prompt = (
            "Hello from Arbio support regarding your stay. "
            "Press 1 to consent to automated voice updates, or press 2 to request a staff callback."
        )
    else:
        prompt = (
            "Hello from Arbio property operations regarding an authorized maintenance request. "
            "Press 1 to confirm your availability and hear the work details, or press 2 to decline."
        )
    return [
        {"action": "talk", "text": prompt, "bargeIn": True},
        {
            "action": "input",
            "type": ["dtmf"],
            "dtmf": {"maxDigits": 1, "timeOut": 10},
            "eventUrl": [f"{base}/webhooks/vonage/input/{leg_token}?step=outbound_confirm"],
            "eventMethod": "POST",
        },
    ]


class VonageVoiceClient:
    def __init__(self, settings: Settings, *, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._http = http_client

    async def create_outbound_call(
        self,
        *,
        to_number: str,
        leg_token: str,
        ncco: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not self.settings.vonage_application_id or not self.settings.vonage_private_key_path:
            return {
                "providerId": f"von_sim_{secrets.token_hex(6)}",
                "status": "accepted",
                "acceptedAt": to_rfc3339(utc_now()),
                "simulated": True,
            }

        token = build_vonage_app_jwt(
            self.settings.vonage_application_id,
            self.settings.vonage_private_key_path,
        )
        base = self.settings.public_webhook_base_url.rstrip("/")
        payload = {
            "to": [{"type": "phone", "number": to_number.lstrip("+")}],
            "from": {"type": "phone", "number": self.settings.vonage_voice_number.lstrip("+")},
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
                "status": "accepted",
                "acceptedAt": to_rfc3339(utc_now()),
            }
        except httpx.TimeoutException:
            return {
                "providerId": None,
                "status": "uncertain",
                "acceptedAt": None,
            }
        finally:
            if close_after:
                await client.aclose()

    async def hangup_leg(self, leg_uuid: str) -> None:
        if (
            not leg_uuid
            or not self.settings.vonage_application_id
            or not self.settings.vonage_private_key_path
        ):
            return
        token = build_vonage_app_jwt(
            self.settings.vonage_application_id,
            self.settings.vonage_private_key_path,
        )
        client = self._http or httpx.AsyncClient(timeout=6.0)
        close_after = self._http is None
        try:
            await client.put(
                f"https://api.nexmo.com/v1/calls/{leg_uuid}",
                json={"action": "hangup"},
                headers={"Authorization": f"Bearer {token}"},
            )
        except Exception:
            pass
        finally:
            if close_after:
                await client.aclose()

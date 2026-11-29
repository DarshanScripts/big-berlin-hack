from __future__ import annotations

import base64
import json
import logging
import secrets
import time
from typing import Any

import httpx
import jwt

from app.store import settings
from app.voice.vonage import build_vonage_app_jwt

log = logging.getLogger(__name__)


class LiveKitSipBridge:
    def __init__(self, *, http_client: httpx.AsyncClient | None = None) -> None:
        self._http = http_client

    @property
    def is_configured(self) -> bool:
        return bool(
            settings.enable_vonage_sip
            and settings.livekit_url
            and settings.livekit_api_key
            and settings.livekit_api_secret
            and settings.livekit_sip_host
        )

    @property
    def has_room_api(self) -> bool:
        return bool(
            settings.livekit_url
            and settings.livekit_api_key
            and settings.livekit_api_secret
        )

    def _http_base(self) -> str:
        url = settings.livekit_url.strip().rstrip("/")
        if url.startswith("wss://"):
            return "https://" + url[len("wss://"):]
        if url.startswith("ws://"):
            return "http://" + url[len("ws://"):]
        return url

    def _token(self, *, room: str | None = None) -> str:
        now_ts = int(time.time())
        video: dict[str, Any] = {"roomAdmin": True, "roomList": True}
        if room:
            video["room"] = room
            video["roomJoin"] = True
            video["canPublishData"] = True
        payload = {
            "iss": settings.livekit_api_key,
            "nbf": now_ts - 5,
            "exp": now_ts + 180,
            "sip": {"admin": True, "call": True},
            "video": video,
        }
        return jwt.encode(payload, settings.livekit_api_secret, algorithm="HS256")

    async def _twirp(self, service: str, method: str, body: dict[str, Any], *, room: str | None = None) -> dict[str, Any]:
        url = f"{self._http_base()}/twirp/{service}/{method}"
        headers = {
            "Authorization": f"Bearer {self._token(room=room)}",
            "Content-Type": "application/json",
        }
        client = self._http or httpx.AsyncClient(timeout=15.0)
        close_after = self._http is None
        try:
            resp = await client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            return resp.json() if resp.content else {}
        finally:
            if close_after:
                await client.aclose()

    async def create_direct_room_bridge(self, *, room_name: str, allowed_caller: str) -> dict[str, str]:
        sip_user = f"arbio-join-{secrets.token_hex(8)}"
        trunk_resp = await self._twirp(
            "livekit.SIP",
            "CreateSIPInboundTrunk",
            {
                "trunk": {
                    "name": f"Arbio handoff {room_name[:24]}",
                    "numbers": [sip_user],
                    "allowed_numbers": [allowed_caller] if allowed_caller else [],
                    "max_call_duration": "900s",
                }
            },
        )
        trunk_id = str(trunk_resp.get("sip_trunk_id") or "")
        if not trunk_id:
            raise RuntimeError("LiveKit did not return sip_trunk_id for handoff bridge.")
        try:
            rule_resp = await self._twirp(
                "livekit.SIP",
                "CreateSIPDispatchRule",
                {
                    "dispatch_rule": {
                        "name": f"Arbio join {room_name[:24]}",
                        "trunk_ids": [trunk_id],
                        "hide_phone_number": False,
                        "rule": {"dispatch_rule_direct": {"room_name": room_name}},
                        "attributes": {"arbio.leg_role": "staff"},
                    }
                },
            )
            rule_id = str(rule_resp.get("sip_dispatch_rule_id") or "")
        except Exception:
            await self.cleanup_route(trunk_id=trunk_id, rule_id=None)
            raise
        return {
            "sipUser": sip_user,
            "sipUri": f"sip:{sip_user}@{settings.livekit_sip_host}",
            "trunkId": trunk_id,
            "ruleId": rule_id,
        }

    async def create_outbound_session_route(
        self,
        *,
        metadata_json: str,
        allowed_caller: str,
        agent_name: str | None = None,
    ) -> dict[str, str]:
        sip_user = f"arbio-out-{secrets.token_hex(8)}"
        target_agent = agent_name or settings.livekit_agent_name or "bbh-phone-agent"
        trunk_resp = await self._twirp(
            "livekit.SIP",
            "CreateSIPInboundTrunk",
            {
                "trunk": {
                    "name": f"Arbio outbound {sip_user}",
                    "numbers": [sip_user],
                    "allowed_numbers": [allowed_caller] if allowed_caller else [],
                    "max_call_duration": "600s",
                }
            },
        )
        trunk_id = str(trunk_resp.get("sip_trunk_id") or "")
        if not trunk_id:
            raise RuntimeError("LiveKit did not return sip_trunk_id for outbound route.")
        try:
            rule_resp = await self._twirp(
                "livekit.SIP",
                "CreateSIPDispatchRule",
                {
                    "dispatch_rule": {
                        "name": f"Arbio outbound {sip_user}",
                        "trunk_ids": [trunk_id],
                        "hide_phone_number": False,
                        "rule": {"dispatch_rule_individual": {"room_prefix": "sip-arbio-out-"}},
                        "room_config": {
                            "max_participants": 4,
                            "agents": [{"agent_name": target_agent, "metadata": metadata_json}],
                        },
                        "attributes": {"arbio.leg_role": "outbound"},
                    }
                },
            )
            rule_id = str(rule_resp.get("sip_dispatch_rule_id") or "")
        except Exception:
            await self.cleanup_route(trunk_id=trunk_id, rule_id=None)
            raise
        return {
            "sipUser": sip_user,
            "sipUri": f"sip:{sip_user}@{settings.livekit_sip_host}",
            "trunkId": trunk_id,
            "ruleId": rule_id,
        }

    async def cleanup_route(self, *, trunk_id: str | None, rule_id: str | None) -> None:
        if not self.has_room_api:
            return
        if rule_id:
            try:
                await self._twirp("livekit.SIP", "DeleteSIPDispatchRule", {"sip_dispatch_rule_id": rule_id})
            except Exception as exc:
                log.warning("LiveKit rule cleanup skipped rule=%s err=%s", rule_id, exc)
        if trunk_id:
            try:
                await self._twirp("livekit.SIP", "DeleteSIPTrunk", {"sip_trunk_id": trunk_id})
            except Exception as exc:
                log.warning("LiveKit trunk cleanup skipped trunk=%s err=%s", trunk_id, exc)

    async def dispatch_staff_voice(self, room: str, participant: str, grant: str) -> None:
        await self._twirp("livekit.AgentDispatchService", "CreateDispatch", {
            "agent_name": settings.livekit_staff_agent_name or f"{settings.livekit_agent_name}-staff",
            "room": room,
            "metadata": json.dumps({"mode": "staff-web", "participant": participant, "grant": grant}),
        }, room=room)

    async def send_room_control(self, room_name: str, payload: dict[str, Any]) -> bool:
        if not self.has_room_api or not room_name:
            return False
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        try:
            await self._twirp(
                "livekit.RoomService",
                "SendData",
                {
                    "room": room_name,
                    "data": base64.b64encode(raw).decode("ascii"),
                    "kind": "RELIABLE",
                    "topic": "arbio.control",
                },
                room=room_name,
            )
            return True
        except Exception as exc:
            log.warning("LiveKit room control skipped room=%s err=%s", room_name, exc)
            return False

    async def place_vonage_sip_call(
        self,
        *,
        to_number: str,
        sip_uri: str,
        announcement: str | None = None,
        event_url: str | None = None,
    ) -> dict[str, Any]:
        if not settings.vonage_application_id or not settings.vonage_private_key_path or not settings.vonage_voice_number:
            return {
                "providerId": f"von_sip_sim_{secrets.token_hex(6)}",
                "status": "ringing",
                "simulated": True,
            }
        token = build_vonage_app_jwt(settings.vonage_application_id, settings.vonage_private_key_path)
        source = settings.vonage_voice_number.lstrip("+")
        ncco: list[dict[str, Any]] = []
        if announcement:
            ncco.append({"action": "talk", "text": announcement})
        ncco.append(
            {
                "action": "connect",
                "from": source,
                "timeout": 35,
                "endpoint": [{"type": "sip", "uri": sip_uri}],
            }
        )
        body: dict[str, Any] = {
            "to": [{"type": "phone", "number": to_number.lstrip("+")}],
            "from": {"type": "phone", "number": source},
            "ringing_timer": 35,
            "length_timer": 600,
            "ncco": ncco,
        }
        if event_url and event_url.startswith("https://"):
            body["event_url"] = [event_url]
            body["event_method"] = "POST"
        client = self._http or httpx.AsyncClient(timeout=15.0)
        close_after = self._http is None
        try:
            resp = await client.post(
                "https://api.nexmo.com/v1/calls",
                json=body,
                headers={"Authorization": f"Bearer {token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            provider_id = data.get("uuid") or data.get("conversation_uuid")
            log.info("Vonage SIP call placed status=%s uuid=%s sip=%s", data.get("status"), provider_id, sip_uri)
            return {
                "providerId": provider_id,
                "status": "ringing",
            }
        except httpx.TimeoutException:
            return {"providerId": None, "status": "needs_review"}
        finally:
            if close_after:
                await client.aclose()

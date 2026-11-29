import asyncio
import json
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from livekit import api

from phone_agent.settings import CallbackSettings
from phone_agent.telephony import ensure_route, start_callback


def test_callback_connects_the_configured_handset_to_sip(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "voice.pem"
    path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))
    settings = CallbackSettings(
        _env_file=None,
        livekit_url="wss://example.livekit.cloud",
        livekit_api_key="fixture-key",
        livekit_api_secret="fixture-secret",
        livekit_sip_host="example.sip.livekit.cloud",
        livekit_callback_sip_user="bbh-facts-" + "a" * 32,
        vonage_voice_number="+12025550101",
        phone_agent_test_handset="+12025550102",
        vonage_application_id=UUID(int=1),
        vonage_private_key_path=path,
    )

    def respond(request):
        assert request.url == "https://api.nexmo.com/v1/calls"
        token = request.headers["Authorization"].removeprefix("Bearer ")
        assert jwt.decode(token, key.public_key(), algorithms=["RS256"])["application_id"] == str(
            settings.vonage_application_id
        )
        body = json.loads(request.content)
        assert body["to"] == [{"type": "phone", "number": "12025550102"}]
        assert body["from"]["number"] == "12025550101"
        assert body["ncco"] == [{
            "action": "connect",
            "from": "12025550101",
            "timeout": 35,
            "endpoint": [{"type": "sip", "uri": settings.callback_sip_uri}],
        }]
        return httpx.Response(201, json={"uuid": "call-fixture", "status": "started"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await start_callback(client, settings)

    assert asyncio.run(run()).uuid == "call-fixture"


def test_callback_route_is_caller_restricted_and_dispatches_the_opening():
    client = AsyncMock()
    client.sip.list_inbound_trunk.return_value = api.ListSIPInboundTrunkResponse()
    client.sip.create_inbound_trunk.return_value = api.SIPInboundTrunkInfo(sip_trunk_id="ST_fixture")
    client.sip.list_dispatch_rule.return_value = api.ListSIPDispatchRuleResponse()
    asyncio.run(ensure_route(
        client, agent_name="fixture-agent", destination="bbh-facts-fixture",
        allowed_caller="+12025550101", callback=True,
    ))
    trunk = client.sip.create_inbound_trunk.await_args.args[0].trunk
    rule = client.sip.create_dispatch_rule.await_args.args[0].dispatch_rule
    assert list(trunk.allowed_numbers) == ["+12025550101"]
    assert list(rule.trunk_ids) == ["ST_fixture"]
    assert rule.rule.dispatch_rule_individual.room_prefix == "sip-facts-"
    assert rule.room_config.agents[0].agent_name == "fixture-agent"
    assert rule.room_config.agents[0].metadata == "facts-callback"

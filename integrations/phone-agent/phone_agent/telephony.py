import argparse
import asyncio
import secrets
import time

import httpx
import jwt
from livekit import api
from pydantic import BaseModel

from .settings import (
    CALLBACK_METADATA,
    CALLBACK_ROOM_PREFIX,
    INBOUND_ROOM_PREFIX,
    CallbackRouteSettings,
    CallbackSettings,
    InboundSettings,
    LiveKitSettings,
    RouteSettings,
    VonageAccountSettings,
)


class CallReceipt(BaseModel):
    uuid: str
    status: str


def livekit(settings: LiveKitSettings) -> api.LiveKitAPI:
    return api.LiveKitAPI(
        settings.livekit_url,
        settings.livekit_api_key,
        settings.livekit_api_secret.get_secret_value(),
    )


async def ensure_route(
    client: api.LiveKitAPI,
    *,
    agent_name: str,
    destination: str,
    allowed_caller: str,
    callback: bool,
) -> None:
    name = f"{agent_name} {'callback' if callback else 'inbound'}"
    prefix = CALLBACK_ROOM_PREFIX if callback else INBOUND_ROOM_PREFIX
    dispatch = api.RoomAgentDispatch(
        agent_name=agent_name,
        metadata=CALLBACK_METADATA if callback else "",
    )

    existing = await client.sip.list_inbound_trunk(api.ListSIPInboundTrunkRequest(numbers=[destination]))
    trunks = [trunk for trunk in existing.items if destination in trunk.numbers]
    if not trunks:
        trunk = await client.sip.create_inbound_trunk(api.CreateSIPInboundTrunkRequest(
            trunk=api.SIPInboundTrunkInfo(
                name=name,
                numbers=[destination],
                allowed_numbers=[allowed_caller],
                max_call_duration={"seconds": 300},
            ),
        ))
    elif (
        len(trunks) == 1
        and trunks[0].name == name
        and list(trunks[0].numbers) == [destination]
        and list(trunks[0].allowed_numbers) == [allowed_caller]
        and trunks[0].max_call_duration.seconds == 300
    ):
        trunk = trunks[0]
    else:
        raise ValueError("An existing LiveKit trunk conflicts with this route. Review it in the dashboard.")

    rules = await client.sip.list_dispatch_rule(api.ListSIPDispatchRuleRequest(trunk_ids=[trunk.sip_trunk_id]))
    if not rules.items:
        await client.sip.create_dispatch_rule(api.CreateSIPDispatchRuleRequest(
            dispatch_rule=api.SIPDispatchRuleInfo(
                name=name,
                trunk_ids=[trunk.sip_trunk_id],
                hide_phone_number=True,
                rule=api.SIPDispatchRule(
                    dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix=prefix),
                ),
                room_config=api.RoomConfiguration(max_participants=2, agents=[dispatch]),
            ),
        ))
        return

    if len(rules.items) == 1:
        rule = rules.items[0]
        individual = rule.rule.dispatch_rule_individual
        if (
            rule.name == name
            and list(rule.trunk_ids) == [trunk.sip_trunk_id]
            and individual.room_prefix == prefix
            and not individual.pin
            and not individual.no_randomness
            and rule.hide_phone_number
            and rule.room_config.max_participants == 2
            and list(rule.room_config.agents) == [dispatch]
        ):
            return
    raise ValueError("An existing LiveKit dispatch rule conflicts with this route. Review it in the dashboard.")


async def configure_inbound(settings: InboundSettings) -> None:
    async with livekit(settings) as client:
        await ensure_route(
            client,
            agent_name=settings.livekit_agent_name,
            destination=settings.vonage_voice_number,
            allowed_caller=settings.phone_agent_test_handset,
            callback=False,
        )


async def configure_callback(settings: CallbackRouteSettings) -> None:
    async with livekit(settings) as client:
        await ensure_route(
            client,
            agent_name=settings.livekit_agent_name,
            destination=settings.livekit_callback_sip_user,
            allowed_caller=settings.vonage_voice_number,
            callback=True,
        )


async def forward_inbound(settings: VonageAccountSettings) -> None:
    number = settings.vonage_voice_number.removeprefix("+")
    destination = f"sip:{settings.vonage_voice_number}@{settings.livekit_sip_host}"
    auth = (settings.vonage_api_key, settings.vonage_api_secret.get_secret_value())
    async with httpx.AsyncClient(base_url="https://rest.nexmo.com", auth=auth, timeout=15) as client:
        async def number_record() -> dict:
            response = await client.get(
                "/account/numbers",
                params={"pattern": number, "search_pattern": 0},
            )
            response.raise_for_status()
            for item in response.json().get("numbers", []):
                if item.get("msisdn") == number and "VOICE" in item.get("features", []):
                    return item
            raise ValueError("Vonage did not list this number as owned and voice capable.")

        before = await number_record()
        already_forwarded = before.get("voiceCallbackType") == "sip" and before.get("voiceCallbackValue") == destination
        if not already_forwarded and (before.get("voiceCallbackValue") or before.get("app_id") or before.get("voiceCallbackType")):
            raise ValueError("This Vonage number has an existing route. Review it before changing forwarding.")

        await configure_inbound(settings)
        if already_forwarded:
            return
        response = await client.post("/number/update", data={
            "country": before["country"],
            "msisdn": number,
            "voiceCallbackType": "sip",
            "voiceCallbackValue": destination,
        })
        response.raise_for_status()
        if str(response.json().get("error-code")) != "200":
            raise ValueError("Vonage did not accept the inbound forwarding update.")

        for _ in range(5):
            after = await number_record()
            if after.get("voiceCallbackType") == "sip" and after.get("voiceCallbackValue") == destination:
                return
            await asyncio.sleep(1)
        raise ValueError("Vonage accepted the update but has not confirmed the new route. Check the dashboard.")


async def start_callback(client: httpx.AsyncClient, settings: CallbackSettings) -> CallReceipt:
    if settings.phone_agent_test_handset == settings.vonage_voice_number:
        raise ValueError("The callback handset must differ from the Vonage source number.")

    now = int(time.time())
    token = jwt.encode(
        {"application_id": str(settings.vonage_application_id), "iat": now, "exp": now + 180, "jti": secrets.token_hex(16)},
        settings.private_key_path.read_bytes(),
        algorithm="RS256",
    )
    source = settings.vonage_voice_number.removeprefix("+")
    response = await client.post(
        "https://api.nexmo.com/v1/calls",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "to": [{"type": "phone", "number": settings.phone_agent_test_handset.removeprefix("+")}],
            "from": {"type": "phone", "number": source},
            "ringing_timer": 35,
            "length_timer": 300,
            "ncco": [{
                "action": "connect",
                "from": source,
                "timeout": 35,
                "endpoint": [{"type": "sip", "uri": settings.callback_sip_uri}],
            }],
        },
    )
    response.raise_for_status()
    return CallReceipt.model_validate(response.json())


async def configure_arbio_inbound(settings: RouteSettings) -> None:
    async with livekit(settings) as client:
        existing = await client.sip.list_inbound_trunk(
            api.ListSIPInboundTrunkRequest(numbers=[settings.vonage_voice_number])
        )
        trunks = [t for t in existing.items if settings.vonage_voice_number in t.numbers]
        if trunks:
            trunk = trunks[0]
            trunk = await client.sip.update_inbound_trunk(
                trunk.sip_trunk_id,
                api.SIPInboundTrunkInfo(
                    sip_trunk_id=trunk.sip_trunk_id,
                    name=f"{settings.livekit_agent_name} inbound",
                    numbers=[settings.vonage_voice_number],
                    allowed_numbers=[],
                    max_call_duration={"seconds": 900},
                ),
            )
        else:
            trunk = await client.sip.create_inbound_trunk(
                api.CreateSIPInboundTrunkRequest(
                    trunk=api.SIPInboundTrunkInfo(
                        name=f"{settings.livekit_agent_name} inbound",
                        numbers=[settings.vonage_voice_number],
                        allowed_numbers=[],
                        max_call_duration={"seconds": 900},
                    )
                )
            )
        rules = await client.sip.list_dispatch_rule(
            api.ListSIPDispatchRuleRequest(trunk_ids=[trunk.sip_trunk_id])
        )
        for old in rules.items:
            await client.sip.delete_dispatch_rule(
                api.DeleteSIPDispatchRuleRequest(sip_dispatch_rule_id=old.sip_dispatch_rule_id)
            )
        await client.sip.create_dispatch_rule(
            api.CreateSIPDispatchRuleRequest(
                dispatch_rule=api.SIPDispatchRuleInfo(
                    name=f"{settings.livekit_agent_name} inbound",
                    trunk_ids=[trunk.sip_trunk_id],
                    hide_phone_number=False,
                    rule=api.SIPDispatchRule(
                        dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix=INBOUND_ROOM_PREFIX),
                    ),
                    room_config=api.RoomConfiguration(
                        max_participants=4,
                        agents=[api.RoomAgentDispatch(agent_name=settings.livekit_agent_name, metadata="")],
                    ),
                )
            )
        )


async def run(command: str) -> None:
    if command == "setup-arbio":
        await configure_arbio_inbound(RouteSettings())
        print("LiveKit Arbio inbound route ready (caller-ID visible, 4-party handoff enabled).")
    elif command == "setup-inbound":
        await configure_inbound(InboundSettings())
        print("LiveKit inbound route ready.")
    elif command == "forward-inbound":
        await forward_inbound(VonageAccountSettings())
        print("Vonage forwarding verified.")
    elif command == "setup-callback":
        await configure_callback(CallbackRouteSettings())
        print("LiveKit callback route ready.")
    else:
        async with httpx.AsyncClient(timeout=15) as client:
            receipt = await start_callback(client, CallbackSettings())
        print(f"Vonage callback {receipt.status}. Call ID: {receipt.uuid}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Configure the rehearsal routes or place an interactive callback.")
    parser.add_argument("command", choices=["setup-arbio", "setup-inbound", "forward-inbound", "setup-callback", "callback"])
    command = parser.parse_args().command
    try:
        asyncio.run(run(command))
    except httpx.HTTPStatusError as error:
        parser.exit(1, f"Vonage request failed with HTTP {error.response.status_code}. Check the provider dashboard.\n")
    except httpx.TransportError:
        parser.exit(1, "Vonage request outcome is uncertain. Check the provider dashboard before retrying.\n")
    except (ValueError, OSError, api.TwirpError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

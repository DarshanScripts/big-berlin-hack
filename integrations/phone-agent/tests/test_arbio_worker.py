import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from livekit import api

from phone_agent.arbio_client import (
    ArbioCaseClient,
    classify_issue,
    detect_handoff_reason,
    is_filler_greeting,
    redact_text,
)
from phone_agent.settings import RouteSettings
from phone_agent.telephony import configure_arbio_inbound
from phone_agent.worker import (
    ArbioCallCoordinator,
    build_agent_session,
    extract_caller_phone,
    format_evidence_context,
    uses_gemini_live,
)


class FakeArbioClient(ArbioCaseClient):
    def __init__(self) -> None:
        super().__init__(base_url="http://fake.local", voice_token="tok")
        self.resolved_map: dict[str, dict] = {}
        self.valid_codes: dict[str, dict] = {}
        self.registered: list[dict] = []
        self.created_cases: list[dict] = []
        self.turns: list[dict] = []
        self.replies: list[dict] = []
        self.events: list[dict] = []
        self.suggestions: list[dict] = []
        self.progress: list[dict] = []
        self.cleaned: list[str] = []
        self.remote_state: dict = {"found": True, "allowLiveAssist": True, "version": 3, "mode": "handoff_pending"}
        self.case_evidence: list[dict] = []
        self.case_work: list[dict] = []

    async def resolve_caller(self, caller_phone: str) -> dict:
        return self.resolved_map.get(
            caller_phone,
            {"matched": False, "orgId": "org-1", "reservationId": None, "caseId": None, "facts": []},
        )

    async def consume_phone_code(self, code: str) -> dict | None:
        return self.valid_codes.get(code)

    async def register_call(self, **kwargs) -> dict:
        self.registered.append(kwargs)
        return {"found": True, **kwargs}

    async def get_call_state(self, call_id: str) -> dict:
        return self.remote_state

    async def create_case(self, **kwargs) -> dict:
        self.created_cases.append(kwargs)
        return {"caseId": "case-new-1"}

    async def add_turn(self, **kwargs) -> bool:
        self.turns.append(kwargs)
        return True

    async def get_case(self, *, org_id: str, case_id: str) -> dict:
        return {
            "caseId": case_id,
            "version": 2,
            "replyOwner": "assistant",
            "status": "open",
            "evidence": list(self.case_evidence),
            "workItems": list(self.case_work),
        }

    async def search_evidence(self, *, org_id: str, case_id: str, query: str) -> dict:
        return {"version": 3, "evidence": list(self.case_evidence), "source": "clickhouse"}

    async def post_reply(self, **kwargs) -> bool:
        self.replies.append(kwargs)
        return True

    async def publish_event(self, **kwargs) -> bool:
        self.events.append(kwargs)
        return True

    async def trigger_suggestion(self, **kwargs) -> bool:
        self.suggestions.append(kwargs)
        return True

    async def report_job_progress(self, **kwargs) -> bool:
        self.progress.append(kwargs)
        return True

    async def cleanup_call(self, call_id: str) -> None:
        self.cleaned.append(call_id)


def test_scenario1_verified_s01_inbound_filler_guard_and_grounded_reply():
    client = FakeArbioClient()
    client.resolved_map["+4915560798341"] = {
        "matched": True,
        "orgId": "org-1",
        "reservationId": "rsv-3eeb36b503f1",
        "caseId": None,
        "unitId": "unt-a80ad179fd0b",
        "unitName": "Loft 31",
        "facts": [
            {"evidenceId": "equipment-heater", "sourceType": "equipment", "effectiveAt": "2026-11-10T00:00:00Z", "excerpt": "Rowenta electric heater"},
            {"evidenceId": "repair-f28", "sourceType": "repair", "effectiveAt": "2026-11-12T00:00:00Z", "excerpt": "Gas boiler F.28 no heating"},
        ],
    }
    client.case_evidence = client.resolved_map["+4915560798341"]["facts"]
    client.case_work = [{"kind": "Heating repair", "status": "open", "ownerTeam": "Berlin Property Management"}]

    participant = SimpleNamespace(identity="sip_anon", attributes={"sip.phoneNumber": "+4915560798341"})
    phone = extract_caller_phone(participant)
    assert phone == "+4915560798341"

    coord = ArbioCallCoordinator(client=client, call_id="sip-bbh-1", livekit_room="sip-bbh-1")
    greeting = asyncio.run(coord.initialize_inbound(phone))
    assert "automated assistant" in greeting
    assert coord.state.mode == "autonomous"
    assert coord.state.reservation_id == "rsv-3eeb36b503f1"

    filler = asyncio.run(coord.handle_caller_transcript("Hello", is_final=True))
    assert filler["action"] == "filler"
    assert coord.state.case_id is None
    assert len(client.created_cases) == 0

    turn = asyncio.run(
        coord.handle_caller_transcript("The gas boiler is showing error F.28 and radiators are cold.", is_final=True)
    )
    assert turn["action"] == "autonomous"
    assert coord.state.case_id == "case-new-1"
    assert "Rowenta electric heater" in turn["context"]
    assert "Berlin Property Management" in turn["context"]

    asyncio.run(coord.handle_assistant_reply("Berlin Property Management is tracking the F.28 boiler repair."))
    assert len(client.replies) == 1
    assert "F.28" in client.replies[0]["text"]


def test_scenario2_s09_evidence_priority_prefers_current_equipment_over_old_note():
    formatted = format_evidence_context(
        unit_name="Kanalblick 1.2",
        evidence=[
            {"sourceType": "knowledge", "effectiveAt": "2025-01-01T00:00:00Z", "excerpt": "Old Vodafone Station router."},
            {"sourceType": "equipment", "effectiveAt": "2026-11-10T00:00:00Z", "excerpt": "FRITZ!Box 5590 Fiber installed."},
            {"sourceType": "repair", "effectiveAt": "2026-11-11T00:00:00Z", "excerpt": "Replaced Vodafone with FRITZ!Box 5590 Fiber."},
        ],
    )
    assert formatted.index("FRITZ!Box 5590 Fiber installed.") < formatted.index("Old Vodafone Station router.")
    assert classify_issue("My Wi-Fi router is offline") == "internet"
    assert detect_handoff_reason("We want a hotel relocation") == "relocation_decision_required"
    assert is_filler_greeting("yes") is True
    assert "[redacted-email]" in redact_text("Contact me at guest@example.com or 123456")


def test_scenario3_unverified_caller_otp_verification_and_decline_transcription():
    client = FakeArbioClient()
    client.valid_codes["654321"] = {"orgId": "org-1", "reservationId": "rsv-s09", "caseId": "case-s09"}

    coord = ArbioCallCoordinator(client=client, call_id="sip-bbh-unv", livekit_room="sip-bbh-unv")
    greeting = asyncio.run(coord.initialize_inbound("+499990001111"))
    assert "six digit" in greeting
    assert coord.state.mode == "unverified"

    verify_msg = asyncio.run(coord.verify_code("654321"))
    assert "Reservation verified" in verify_msg
    assert coord.state.mode == "autonomous"
    assert coord.state.case_id == "case-s09"

    declined = asyncio.run(coord.handle_caller_transcript("Please disable transcription now.", is_final=True))
    assert declined["action"] == "decline_transcription"
    assert coord.state.caller_consented is False
    assert coord.state.mode == "handoff_pending"
    assert any(ev["event_type"] == "handoff.requested" for ev in client.events)


def test_scenario4_layer2_handoff_staff_takeover_live_assist_pause_and_cleanup():
    client = FakeArbioClient()
    client.resolved_map["+4915560798341"] = {
        "matched": True,
        "orgId": "org-1",
        "reservationId": "rsv-s01",
        "caseId": "case-s01",
        "unitName": "Loft 31",
        "guestName": "Lukas Weber",
        "arrivalDate": "2026-11-26",
        "departureDate": "2026-12-01",
        "facts": [],
    }
    coord = ArbioCallCoordinator(client=client, call_id="sip-bbh-l2", livekit_room="sip-bbh-l2")
    asyncio.run(coord.initialize_inbound("+4915560798341"))

    esc = asyncio.run(
        coord.handle_caller_transcript("This is urgent, connect me to a human agent right now.", is_final=True)
    )
    assert esc["action"] == "handoff"
    assert coord.state.mode == "handoff_pending"
    handoff_ev = next(ev for ev in client.events if ev["event_type"] == "handoff.requested")
    assert "Lukas Weber" in handoff_ev["data"]["summary"]
    assert "Loft 31" in handoff_ev["data"]["summary"]

    mode = asyncio.run(coord.on_staff_joined())
    assert mode == "staff_assist"
    assert coord.state.staff_joined is True
    assert any(ev["event_type"] == "call.state" and ev["data"]["mode"] == "staff_assist" for ev in client.events)

    mid = asyncio.run(
        coord.handle_caller_transcript("Which boiler repair happened earlier?", is_final=True)
    )
    assert mid["action"] == "stop"
    assert any(ev["event_type"] == "transcript.segment" and ev["data"]["speaker"] == "caller" for ev in client.events)
    assert len(client.suggestions) == 1
    assert "boiler repair" in client.suggestions[0]["question"]

    staff_mid = asyncio.run(
        coord.handle_caller_transcript("Let me check the heater model for you.", is_final=True, speaker="staff")
    )
    assert staff_mid["action"] == "stop"
    assert any(ev["event_type"] == "transcript.segment" and ev["data"]["speaker"] == "staff" for ev in client.events)
    assert len(client.suggestions) == 2

    asyncio.run(coord.handle_assistant_reply("Should never be persisted during staff_assist"))
    assert len(client.replies) == 0

    coord.on_pause_assist()
    paused = asyncio.run(coord.handle_caller_transcript("Private conversation after pause", is_final=True))
    assert paused["action"] == "stop"
    assert len(client.suggestions) == 2

    asyncio.run(coord.on_call_ended())
    assert coord.state.mode == "ended"
    assert "sip-bbh-l2" in client.cleaned
    assert any(ev["event_type"] == "call.state" and ev["data"]["state"] == "ended" for ev in client.events)


def test_scenario5_outbound_contractor_call_and_arbio_route_setup(monkeypatch):
    client = FakeArbioClient()
    coord = ArbioCallCoordinator(client=client, call_id="sip-out-room", livekit_room="sip-out-room")
    opening = asyncio.run(
        coord.initialize_outbound(
            {
                "mode": "outbound_case",
                "callId": "call-out-77",
                "jobId": "job-77",
                "orgId": "org-1",
                "caseId": "case-s01",
                "contactId": "contractor-heating",
                "purpose": "Boiler F.28 dispatch",
                "message": "Please confirm arrival ETA for Loft 31.",
            }
        )
    )
    assert "Boiler F.28 dispatch" in opening
    assert any(p["status"] == "connected" and p["job_id"] == "job-77" for p in client.progress)

    res = asyncio.run(coord.confirm_outbound_outcome("Technician confirmed arrival at 14:00."))
    assert "confirmed" in res.lower() or "logged" in res.lower()
    assert any(p["status"] == "update_conveyed" and p["job_id"] == "job-77" for p in client.progress)

    fake_lk = AsyncMock()
    fake_lk.__aenter__.return_value = fake_lk
    fake_lk.sip.list_inbound_trunk.return_value = api.ListSIPInboundTrunkResponse()
    fake_lk.sip.create_inbound_trunk.return_value = api.SIPInboundTrunkInfo(sip_trunk_id="ST_arbio")
    fake_lk.sip.list_dispatch_rule.return_value = api.ListSIPDispatchRuleResponse()

    import phone_agent.telephony as tel

    monkeypatch.setattr(tel, "livekit", lambda _s: fake_lk)
    route_settings = RouteSettings(
        _env_file=None,
        livekit_url="wss://example.livekit.cloud",
        livekit_api_key="k",
        livekit_api_secret="s",
        livekit_sip_host="example.sip.livekit.cloud",
        vonage_voice_number="+12018751226",
        livekit_agent_name="bbh-phone-agent",
    )
    asyncio.run(configure_arbio_inbound(route_settings))
    rule = fake_lk.sip.create_dispatch_rule.await_args.args[0].dispatch_rule
    assert rule.hide_phone_number is False
    assert rule.room_config.max_participants == 4
    assert rule.room_config.agents[0].agent_name == "bbh-phone-agent"


def test_scenario6_gemini_3_8_live_session_selection_and_fallback():
    import secrets

    from livekit.plugins import google as lk_google
    from pydantic import SecretStr
    from phone_agent.settings import AgentSettings

    assert uses_gemini_live("gemini-3.8-live") is True
    assert uses_gemini_live("gemini-3.8-flash") is False

    base_kwargs = dict(
        _env_file=None,
        livekit_url="wss://example.livekit.cloud",
        livekit_api_key=f"lk-{secrets.token_hex(4)}",
        livekit_api_secret=SecretStr(secrets.token_hex(16)),
        gradium_api_key=SecretStr(secrets.token_hex(12)),
        google_api_key=SecretStr(secrets.token_hex(16)),
        gemini_model="gemini-3.8-flash",
        gemini_thinking_level="NONE",
    )

    async def _check() -> None:
        live_settings = AgentSettings(**base_kwargs, gemini_voice_model="gemini-3.8-live", gemini_voice_name="Puck")
        live_session, is_live = build_agent_session(live_settings, vad=None)
        assert is_live is True
        assert isinstance(live_session.llm, lk_google.realtime.RealtimeModel)
        await live_session.aclose()

        pipe_settings = AgentSettings(**base_kwargs, gemini_voice_model="gemini-3.8-flash")
        pipe_session, is_pipe_live = build_agent_session(pipe_settings, vad=None)
        assert is_pipe_live is False
        assert not isinstance(pipe_session.llm, lk_google.realtime.RealtimeModel)
        await pipe_session.aclose()

    asyncio.run(_check())

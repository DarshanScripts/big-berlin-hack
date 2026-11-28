from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.contracts import (
    AttemptSummary,
    CallRecord,
    Communication,
    Evidence,
    GuestCase,
    GuestMessage,
    LegConsent,
    OpsCallListResponse,
    OpsCallOffer,
    OpsCase,
    SseEventEnvelope,
    Suggestion,
    TranscriptSegment,
    WorkItem,
)


def build_guest_case_fixture() -> GuestCase:
    return GuestCase(
        case_id="cas_s09demo0001",
        status="waiting",
        owner_team="Guest Communication",
        next_update_at="2026-11-28T11:30:00Z",
        messages=[
            GuestMessage(
                message_id="evt_guest0001",
                direction="inbound",
                text="Internet has been down since 08:30. I already restarted the FRITZ!Box and have a client call at 11:00.",
                occurred_at="2026-11-28T09:20:00Z",
            ),
            GuestMessage(
                message_id="evt_asst0002",
                direction="outbound",
                text="Thanks for confirming you already rebooted the FRITZ!Box 5590 Fiber. We opened connectivity tracking with Guest Communication and are checking the local fiber status; next update by 11:30 UTC.",
                occurred_at="2026-11-28T09:21:10Z",
            ),
        ],
    )


def build_ops_case_fixture() -> OpsCase:
    guest = build_guest_case_fixture()
    return OpsCase(
        case_id=guest.case_id,
        status=guest.status,
        owner_team=guest.owner_team,
        next_update_at=guest.next_update_at,
        messages=guest.messages,
        org_id="7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f",
        reservation_id="rsv-c3c3c18f9dec",
        unit_id="unt-467bd4d4d64f",
        playbook_id="S09",
        reply_owner="assistant",
        fix_evidence_id=None,
        closing_communication_id=None,
        version=4,
        attempts=[
            AttemptSummary(
                event_id="evt_attempt0001",
                occurred_at="2026-11-28T09:20:00Z",
                actor="guest",
                kind="prior_attempt",
                summary="Guest already rebooted the FRITZ!Box 5590 Fiber; Internet LED remained off.",
                evidence_ids=["evd_equip0001", "evd_repair0001"],
            )
        ],
        evidence=[
            Evidence(
                evidence_id="evd_equip0001",
                source_type="equipment",
                source_record_id="ame-5bdcdd085228",
                scope="unit",
                scope_id="unt-467bd4d4d64f",
                effective_at="2026-11-15T15:30:00Z",
                excerpt="Router: AVM FRITZ!Box 5590 Fiber (Hallway cupboard, top shelf). Replaced 15.11.2026; old one was a Vodafone Station.",
                visibility="staff",
            ),
            Evidence(
                evidence_id="evd_repair0001",
                source_type="repair",
                source_record_id="31906841",
                scope="unit",
                scope_id="unt-467bd4d4d64f",
                effective_at="2026-11-15T14:30:00Z",
                excerpt="Old Vodafone Station replaced by a FRITZ!Box 5590 Fiber. New network KB12-5G. 500 Mbit measured.",
                visibility="staff",
            ),
            Evidence(
                evidence_id="evd_know0001",
                source_type="knowledge",
                source_record_id="kne-4ce8284acf81",
                scope="unit",
                scope_id="unt-467bd4d4d64f",
                effective_at="2025-10-01T00:00:00Z",
                excerpt="Superseded note referenced old Vodafone Station and Kanalblick-12 network.",
                visibility="staff",
            ),
        ],
        work_items=[
            WorkItem(
                work_id="wrk_s09conn0001",
                incident_id="inc_s09_unt-467bd4d4d64f",
                scope="unit",
                scope_id="unt-467bd4d4d64f",
                kind="connectivity_monitoring",
                owner_team="Guest Communication",
                status="open",
                due_at="2026-11-28T13:00:00Z",
                blocking=True,
            )
        ],
        communications=[
            Communication(
                communication_id="com_email0001",
                case_id=guest.case_id,
                channel="email",
                direction="outbound",
                contact_id="cnt_guest_s09",
                purpose="connectivity_status_update",
                status="delivered",
                provider_id="re_demo_001",
                update_conveyed=True,
                created_at="2026-11-28T09:22:00Z",
                updated_at="2026-11-28T09:22:05Z",
            )
        ],
        active_call=CallRecord(
            call_id="call-001",
            case_id=guest.case_id,
            verified_reservation_id="rsv-c3c3c18f9dec",
            assigned_team="Guest Communication",
            version=7,
            mode="handoff_pending",
            staff_id=None,
            external_leg_uuid="leg-ext-demo-001",
            staff_leg_uuid=None,
            consent={
                "caller": LegConsent(
                    transcription=True,
                    live_assist=True,
                    recorded_at="2026-11-28T09:25:00Z",
                    actor="caller",
                )
            },
            terminal_reason=None,
        ),
        latest_suggestion=Suggestion(
            suggestion_id="sug_demo0001",
            case_id=guest.case_id,
            call_id="call-001",
            based_on_segment_id="seg_demo0002",
            summary="Current router is AVM FRITZ!Box 5590 Fiber (network KB12-5G), replacing the old Vodafone Station on 2026-11-15.",
            suggested_reply="Your apartment has the FRITZ!Box 5590 Fiber on network KB12-5G. Since you already rebooted it, we are tracking the local fiber outage and will update you at 11:30 UTC.",
            next_action="Confirm local ISP status and keep connectivity monitoring open until guest confirms service is restored.",
            evidence_ids=["evd_equip0001", "evd_repair0001"],
            created_at="2026-11-28T09:26:12Z",
        ),
    )


def build_handoff_offers_fixture() -> OpsCallListResponse:
    return OpsCallListResponse(
        items=[
            OpsCallOffer(
                call_id="call-001",
                case_id="cas_s09demo0001",
                version=7,
                mode="handoff_pending",
                summary="Verified stay Kanalblick Work and Stay. Internet down since 08:30; guest already rebooted FRITZ!Box 5590 Fiber; requests human assistance.",
                evidence_ids=["evd_equip0001", "evd_repair0001"],
            ),
            OpsCallOffer(
                call_id="call-002",
                case_id=None,
                version=1,
                mode="handoff_pending",
                summary="Unverified inbound caller requesting staff assistance. Verify reservation before sharing details.",
                evidence_ids=[],
            ),
        ],
        next_cursor=None,
    )


def build_staff_sse_events_fixture() -> list[SseEventEnvelope]:
    ops_case = build_ops_case_fixture()
    segment = TranscriptSegment(
        segment_id="seg_demo0002",
        call_id="call-001",
        speaker="caller",
        sequence=2,
        occurred_at="2026-11-28T09:26:10Z",
        text="Which router model is supposed to be in the cupboard?",
        is_final=True,
    )
    assert ops_case.active_call is not None
    assert ops_case.latest_suggestion is not None
    return [
        SseEventEnvelope(
            event_id="sse_0001",
            type="case.updated",
            case_id=ops_case.case_id,
            occurred_at="2026-11-28T09:21:10Z",
            data={"status": ops_case.status, "version": ops_case.version, "ownerTeam": ops_case.owner_team},
        ),
        SseEventEnvelope(
            event_id="sse_0002",
            type="handoff.requested",
            case_id=ops_case.case_id,
            occurred_at="2026-11-28T09:25:30Z",
            data=build_handoff_offers_fixture().items[0].model_dump(by_alias=True),
        ),
        SseEventEnvelope(
            event_id="sse_0003",
            type="call.state",
            case_id=ops_case.case_id,
            occurred_at="2026-11-28T09:26:00Z",
            data=ops_case.active_call.model_dump(by_alias=True),
        ),
        SseEventEnvelope(
            event_id="sse_0004",
            type="transcript.segment",
            case_id=ops_case.case_id,
            occurred_at=segment.occurred_at,
            data=segment.model_dump(by_alias=True),
        ),
        SseEventEnvelope(
            event_id="sse_0005",
            type="suggestion.updated",
            case_id=ops_case.case_id,
            occurred_at=ops_case.latest_suggestion.created_at,
            data=ops_case.latest_suggestion.model_dump(by_alias=True),
        ),
    ]


def export_contract_artifacts(openapi_schema: dict[str, Any], out_dir: Path) -> dict[str, Path]:
    examples_dir = out_dir / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, tuple[Path, Any]] = {
        "openapi": (out_dir / "openapi.json", openapi_schema),
        "guestCase": (
            examples_dir / "guest_case.json",
            build_guest_case_fixture().model_dump(by_alias=True),
        ),
        "opsCase": (
            examples_dir / "ops_case.json",
            build_ops_case_fixture().model_dump(by_alias=True),
        ),
        "handoffOffers": (
            examples_dir / "handoff_offers.json",
            build_handoff_offers_fixture().model_dump(by_alias=True),
        ),
        "staffSseEvents": (
            examples_dir / "staff_sse_events.json",
            [ev.model_dump(by_alias=True) for ev in build_staff_sse_events_fixture()],
        ),
    }
    written: dict[str, Path] = {}
    for key, (path, payload) in files.items():
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        written[key] = path
    return written

from __future__ import annotations

import json
import secrets
from typing import Any

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from app.contracts import to_rfc3339, utc_now
from app.db import new_id
from app.errors import not_found
from app.voice.vonage import (
    consume_media_token,
    issue_media_token,
    ncco_collect_consent,
    ncco_connect_websocket,
    ncco_inbound_disclosure,
    verify_vonage_signature,
)

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/vonage/answer")
async def vonage_answer(request: Request) -> JSONResponse:
    raw = await request.body()
    settings = request.app.state.settings
    verify_vonage_signature(
        request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
    )
    payload = json.loads(raw.decode("utf-8")) if raw else {}
    leg_uuid = str(payload.get("uuid") or payload.get("leg_uuid") or new_id("leg"))
    db = request.app.state.db

    now_iso = to_rfc3339(utc_now()) or ""
    call_id = new_id("call")
    leg_token = secrets.token_urlsafe(18)

    with db.transaction() as conn:
        org_row = conn.execute("SELECT org_id FROM organizations LIMIT 1").fetchone()
        org_id = org_row["org_id"] if org_row else "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
        conn.execute(
            """
            INSERT INTO calls(
                call_id, org_id, case_id, verified_reservation_id, assigned_team,
                version, mode, external_leg_uuid, leg_token_external, consent_json,
                summary, evidence_ids_json, created_at, updated_at
            ) VALUES (?, ?, NULL, NULL, 'Guest Communication', 1, 'intake', ?, ?, '{}',
                      'Inbound caller at verification prompt.', '[]', ?, ?)
            """,
            (call_id, org_id, leg_uuid, leg_token, now_iso, now_iso),
        )

    return JSONResponse(
        content=ncco_inbound_disclosure(settings.public_webhook_base_url, leg_token)
    )


@router.post("/vonage/input/{legToken}")
async def vonage_input(
    legToken: str,
    request: Request,
    step: str = Query(default="code"),
) -> JSONResponse:
    raw = await request.body()
    settings = request.app.state.settings
    verify_vonage_signature(
        request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
    )
    payload = json.loads(raw.decode("utf-8")) if raw else {}
    dtmf = payload.get("dtmf") or {}
    digits = str(dtmf.get("digits") if isinstance(dtmf, dict) else dtmf or "").strip()
    leg_uuid = str(payload.get("uuid") or payload.get("leg_uuid") or "")

    db = request.app.state.db
    case_service = request.app.state.case_service
    bridge = request.app.state.voice_bridge
    now_iso = to_rfc3339(utc_now()) or ""

    with db.read() as conn:
        call_row = conn.execute(
            """
            SELECT * FROM calls
            WHERE leg_token_external = ? OR leg_token_staff = ?
            """,
            (legToken, legToken),
        ).fetchone()
    if call_row is None:
        raise not_found("Call leg not found")

    call_id = call_row["call_id"]
    is_staff_leg = call_row["leg_token_staff"] == legToken

    if step == "staff_accept" or is_staff_leg:
        if digits == "1":
            effective_uuid = leg_uuid or call_row["staff_leg_uuid"] or new_id("sleg")
            with db.transaction() as conn:
                conn.execute(
                    "UPDATE calls SET staff_leg_uuid = ?, version = version + 1, updated_at = ? WHERE call_id = ?",
                    (effective_uuid, now_iso, call_id),
                )
            media_token = issue_media_token(
                db, call_id=call_id, leg_role="staff", leg_uuid=effective_uuid
            )
            return JSONResponse(
                content=ncco_connect_websocket(
                    wss_base=settings.media_wss_base_url,
                    media_token=media_token,
                    signature_secret=settings.vonage_webhook_signature_secret,
                    call_id=call_id,
                    leg_role="staff",
                    leg_uuid=effective_uuid,
                    announcement="Connecting you to the caller now.",
                )
            )
        bridge.handle_staff_no_answer(call_id, reason="staff_declined")
        return JSONResponse(
            content=[{"action": "talk", "text": "Handoff declined. Returning call to queue."}]
        )

    if step == "outbound_confirm":
        if digits == "1":
            with db.transaction() as conn:
                consent = json.loads(call_row["consent_json"])
                consent["caller"] = {
                    "transcription": True,
                    "liveAssist": True,
                    "recordedAt": now_iso,
                    "actor": "outbound_party",
                }
                conn.execute(
                    "UPDATE calls SET mode = 'autonomous', consent_json = ?, version = version + 1, updated_at = ? WHERE call_id = ?",
                    (json.dumps(consent), now_iso, call_id),
                )
                conn.execute(
                    """
                    UPDATE communications
                    SET update_conveyed = 1, status = 'delivered', updated_at = ?
                    WHERE provider_id = ?
                    """,
                    (now_iso, call_row["external_leg_uuid"]),
                )
            return JSONResponse(
                content=[
                    {
                        "action": "talk",
                        "text": call_row["summary"] or "Thank you for confirming. Our team will follow up by email with details.",
                    }
                ]
            )
        bridge.handle_staff_no_answer(call_id, reason="outbound_declined")
        return JSONResponse(
            content=[{"action": "talk", "text": "Thank you. We have logged a follow-up task."}]
        )

    if step == "code":
        if digits == "0" or not digits:
            effective_uuid = leg_uuid or call_row["external_leg_uuid"] or new_id("eleg")
            with db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE calls
                    SET mode = 'handoff_pending',
                        summary = 'Unverified inbound caller requesting staff assistance.',
                        evidence_ids_json = '[]',
                        version = version + 1,
                        updated_at = ?
                    WHERE call_id = ?
                    """,
                    (now_iso, call_id),
                )
            media_token = issue_media_token(
                db, call_id=call_id, leg_role="external", leg_uuid=effective_uuid
            )
            return JSONResponse(
                content=ncco_connect_websocket(
                    wss_base=settings.media_wss_base_url,
                    media_token=media_token,
                    signature_secret=settings.vonage_webhook_signature_secret,
                    call_id=call_id,
                    leg_role="external",
                    leg_uuid=effective_uuid,
                    announcement="Connecting you to a team member. Please stay on the line.",
                )
            )

        consumed = case_service.consume_phone_code(digits)
        if consumed is None:
            with db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE calls
                    SET mode = 'handoff_pending',
                        summary = 'Unverified caller (invalid code) requesting staff assistance.',
                        evidence_ids_json = '[]',
                        version = version + 1,
                        updated_at = ?
                    WHERE call_id = ?
                    """,
                    (now_iso, call_id),
                )
            effective_uuid = leg_uuid or call_row["external_leg_uuid"] or new_id("eleg")
            media_token = issue_media_token(
                db, call_id=call_id, leg_role="external", leg_uuid=effective_uuid
            )
            return JSONResponse(
                content=ncco_connect_websocket(
                    wss_base=settings.media_wss_base_url,
                    media_token=media_token,
                    signature_secret=settings.vonage_webhook_signature_secret,
                    call_id=call_id,
                    leg_role="external",
                    leg_uuid=effective_uuid,
                    announcement="Code could not be verified. Placing you in queue for a team member.",
                )
            )

        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE calls
                SET org_id = ?, verified_reservation_id = ?, case_id = ?,
                    version = version + 1, updated_at = ?
                WHERE call_id = ?
                """,
                (
                    consumed["orgId"],
                    consumed["reservationId"],
                    consumed["caseId"],
                    now_iso,
                    call_id,
                ),
            )
        return JSONResponse(
            content=ncco_collect_consent(settings.public_webhook_base_url, legToken)
        )

    consented = digits == "1"
    effective_uuid = leg_uuid or call_row["external_leg_uuid"] or new_id("eleg")
    target_mode = "autonomous" if consented else "handoff_pending"
    consent = json.loads(call_row["consent_json"])
    consent["caller"] = {
        "transcription": consented,
        "liveAssist": consented,
        "recordedAt": now_iso,
        "actor": "caller",
    }
    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE calls
            SET mode = ?, consent_json = ?,
                summary = ?,
                version = version + 1, updated_at = ?
            WHERE call_id = ?
            """,
            (
                target_mode,
                json.dumps(consent),
                "Verified caller connected to autonomous assistant."
                if consented
                else "Verified caller declined transcription; waiting for human relay only.",
                now_iso,
                call_id,
            ),
        )
    media_token = issue_media_token(
        db, call_id=call_id, leg_role="external", leg_uuid=effective_uuid
    )
    announcement = (
        "Thank you. You are connected to Arbio's assistant. How can we help?"
        if consented
        else "Understood. Transcription is disabled and we are connecting you to a team member."
    )
    return JSONResponse(
        content=ncco_connect_websocket(
            wss_base=settings.media_wss_base_url,
            media_token=media_token,
            signature_secret=settings.vonage_webhook_signature_secret,
            call_id=call_id,
            leg_role="external",
            leg_uuid=effective_uuid,
            announcement=announcement,
        )
    )


@router.websocket("/vonage/media/{mediaToken}")
async def vonage_media(websocket: WebSocket, mediaToken: str) -> None:
    settings = websocket.app.state.settings
    db = websocket.app.state.db
    bridge = websocket.app.state.voice_bridge

    auth_header = websocket.headers.get("authorization")
    expected_leg_uuid = websocket.headers.get("x-arbio-leg-uuid")
    try:
        if settings.vonage_webhook_signature_secret:
            verify_vonage_signature(auth_header, b"", settings.vonage_webhook_signature_secret)
        call_id, leg_role, _leg_uuid = consume_media_token(
            db, mediaToken, expected_leg_uuid=expected_leg_uuid
        )
    except Exception:
        await websocket.close(code=4401)
        return

    await websocket.accept()
    await bridge.attach_leg(call_id, leg_role, websocket)
    try:
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                break
            if "bytes" in message and message["bytes"]:
                await bridge.handle_audio_frame(call_id, leg_role, message["bytes"])
            elif "text" in message and message["text"]:
                try:
                    meta = json.loads(message["text"])
                except json.JSONDecodeError:
                    meta = {}
                if meta.get("event") == "transcript" and meta.get("text"):
                    speaker = "caller" if leg_role == "external" else "staff"
                    await bridge.handle_transcript_segment(
                        call_id=call_id,
                        speaker=speaker,
                        text=str(meta["text"]),
                        is_final=bool(meta.get("isFinal", True)),
                    )
    except WebSocketDisconnect:
        pass
    finally:
        await bridge.detach_leg(call_id, leg_role)


@router.post("/vonage/events")
@router.post("/vonage/events/{legToken}")
async def vonage_events(
    request: Request,
    legToken: str | None = None,
) -> JSONResponse:
    raw = await request.body()
    settings = request.app.state.settings
    verify_vonage_signature(
        request.headers.get("authorization"), raw, settings.vonage_webhook_signature_secret
    )
    payload = json.loads(raw.decode("utf-8")) if raw else {}
    leg_uuid = str(payload.get("uuid") or "")
    status = str(payload.get("status") or "").lower()
    timestamp = str(payload.get("timestamp") or to_rfc3339(utc_now()) or "")
    event_dedup_id = f"{leg_uuid}:{status}:{timestamp}"

    db = request.app.state.db
    bridge = request.app.state.voice_bridge
    now_iso = to_rfc3339(utc_now()) or ""

    with db.transaction() as conn:
        dup = conn.execute(
            "SELECT 1 FROM webhook_events WHERE provider = 'vonage' AND provider_event_id = ?",
            (event_dedup_id,),
        ).fetchone()
        if dup is not None:
            return JSONResponse(content={"ok": True, "duplicate": True})
        conn.execute(
            """
            INSERT INTO webhook_events(
                provider, provider_event_id, event_type, occurred_at, payload_json, processed_at
            ) VALUES ('vonage', ?, ?, ?, ?, ?)
            """,
            (event_dedup_id, status, timestamp, json.dumps(payload), now_iso),
        )

        call_row = None
        if legToken:
            call_row = conn.execute(
                "SELECT * FROM calls WHERE leg_token_external = ? OR leg_token_staff = ?",
                (legToken, legToken),
            ).fetchone()
        if call_row is None and leg_uuid:
            call_row = conn.execute(
                "SELECT * FROM calls WHERE external_leg_uuid = ? OR staff_leg_uuid = ?",
                (leg_uuid, leg_uuid),
            ).fetchone()

        if leg_uuid:
            conn.execute(
                """
                UPDATE communications
                SET status = CASE
                    WHEN ? IN ('answered', 'completed') THEN ?
                    WHEN ? IN ('ringing', 'started') AND status NOT IN ('answered', 'completed', 'delivered') THEN ?
                    WHEN ? IN ('timeout', 'unanswered', 'rejected', 'failed', 'busy') AND status NOT IN ('answered', 'completed', 'delivered') THEN 'no_answer'
                    ELSE status
                END,
                updated_at = ?
                WHERE provider_id = ?
                """,
                (status, status, status, status, status, now_iso, leg_uuid),
            )

    if call_row is not None:
        is_staff_leg = (legToken and call_row["leg_token_staff"] == legToken) or (
            leg_uuid and call_row["staff_leg_uuid"] == leg_uuid
        )
        if status in ("timeout", "unanswered", "rejected", "failed", "busy"):
            if is_staff_leg:
                bridge.handle_staff_no_answer(call_row["call_id"], reason=f"staff_{status}")
            elif call_row["case_id"]:
                bridge.handle_staff_no_answer(call_row["call_id"], reason=f"outbound_{status}")
        elif status == "completed" and not is_staff_leg:
            with db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE calls
                    SET mode = 'ended', terminal_reason = 'completed',
                        version = version + 1, updated_at = ?
                    WHERE call_id = ? AND mode != 'ended'
                    """,
                    (now_iso, call_row["call_id"]),
                )

    return JSONResponse(content={"ok": True})


@router.post("/resend")
async def resend_webhook(request: Request) -> JSONResponse:
    raw = await request.body()
    email_service = request.app.state.email_service
    payload = email_service.verify_webhook(raw, dict(request.headers))
    svix_id = request.headers.get("svix-id", new_id("svix"))
    result = await email_service.process_webhook(svix_id, payload)
    return JSONResponse(content={"ok": True, **result})

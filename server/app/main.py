import asyncio
import base64
import binascii
import hmac
import difflib
import json
import re
from collections import deque
from itertools import count
from threading import Event, Lock
import secrets
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field
import httpx
import jwt

from . import contracts as c, outreach
from .citation_sources import evidence_document, relevant_passage, source_text
from .case_context import build_case_context
from .intelligence import (
    Channel,
    EventState,
    Urgency,
    answer_employee_rag,
    classify_cluster,
    derive_case_title,
    propose_staff_actions,
    score_priority_urgency,
    synthesize_timeline_intelligence,
)
from .situations import situation_router, warm_all_apartments
from .store import (
    Problem,
    append_event,
    digest,
    encode,
    initialize,
    new_id,
    now,
    record_call_consent,
    record_outreach_audit,
    replay,
    settings,
    transaction,
)
from .voice.service import VoiceService

def phone_digest(code):
    return hmac.new(settings.voice_service_token.encode(), code.encode(), "sha256").hexdigest()


def _warm_clickhouse_vectors():
    from .knowledge import embedding, warm_cache

    warm_cache()
    if settings.google_api_key and settings.gemini_embedding_model:
        with suppress(Exception):
            embedding("status")


COOKIE = "arbio_session"
TEAM = "Guest Communication"
interim_events = deque(maxlen=256)
interim_ids = count(1)
interim_lock = Lock()


@asynccontextmanager
async def lifespan(_app):
    initialize()
    worker = asyncio.create_task(outreach.worker())
    voice_worker = (
        asyncio.create_task(voice_service.poll_loop())
        if settings.enable_voice_worker and settings.voice_service_token
        else None
    )
    warmer = asyncio.create_task(warm_all_apartments()) if settings.enable_voice_worker else None
    ch_warmer = (
        asyncio.create_task(asyncio.to_thread(_warm_clickhouse_vectors))
        if settings.enable_voice_worker and settings.clickhouse_host
        else None
    )
    try:
        yield
    finally:
        if ch_warmer is not None:
            ch_warmer.cancel()
            with suppress(asyncio.CancelledError):
                await ch_warmer
        if warmer is not None:
            warmer.cancel()
            with suppress(asyncio.CancelledError):
                await warmer
        if voice_worker is not None:
            voice_worker.cancel()
            with suppress(asyncio.CancelledError):
                await voice_worker
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker


app = FastAPI(title="Arbio Case API", lifespan=lifespan)
voice_service = VoiceService(app)
app.state.voice_service = voice_service
app.include_router(voice_service.build_router())


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


@app.exception_handler(Problem)
async def problem_handler(_request, problem):
    return JSONResponse({"error": {"code": problem.code, "message": problem.message}}, problem.status)


@app.exception_handler(RequestValidationError)
async def invalid_handler(_request, _error):
    return JSONResponse({"error": {"code": "invalid_request", "message": "Check the supplied fields."}}, 422)


def same_origin(request):
    origin = request.headers.get("origin")
    allowed = {settings.app_origin.rstrip("/")}
    if settings.app_origin in {"http://127.0.0.1:5173", "http://localhost:5173"}:
        allowed.update({"http://127.0.0.1:5173", "http://localhost:5173"})
    if origin not in allowed:
        raise Problem(403, "origin", "Use the support portal to submit changes.")


def _auto_identity(role: str):
    with transaction(write=True) as db:
        if role == "staff":
            row = db.execute("SELECT * FROM identities WHERE role='staff' ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                return dict(row)
            org_row = db.execute("SELECT DISTINCT org FROM source_records LIMIT 1").fetchone()
            org = org_row[0] if org_row else "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f"
            sid = new_id()
            db.execute("INSERT INTO identities VALUES (?,?,?,?,?)", (sid, "staff", org, TEAM, None))
            return {"id": sid, "role": "staff", "org": org, "team": TEAM, "reservation": None}
        resv = settings.arbio_guest_reservation or "rsv-c3c3c18f9dec"
        row = db.execute(
            "SELECT * FROM identities WHERE role='guest' AND reservation=? ORDER BY rowid DESC LIMIT 1",
            (resv,),
        ).fetchone()
        if row:
            return dict(row)
        rrow = db.execute("SELECT org, id FROM reservations WHERE id=?", (resv,)).fetchone()
        if not rrow:
            rrow = db.execute("SELECT org, id FROM reservations LIMIT 1").fetchone()
        if not rrow:
            return None
        gid = new_id()
        db.execute("INSERT INTO identities VALUES (?,?,?,?,?)", (gid, "guest", rrow["org"], None, rrow["id"]))
        return {"id": gid, "role": "guest", "org": rrow["org"], "team": None, "reservation": rrow["id"]}


def identity(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        if settings.arbio_auto_session:
            return None
        raise Problem(401, "enrollment_required", "Open your enrollment link to sign in.")
    with transaction() as db:
        user = db.execute(
            """SELECT i.* FROM identities i JOIN credentials c ON i.id=c.identity
               WHERE c.digest=? AND c.kind='session' AND c.expires>?""",
            (digest(token), now().isoformat()),
        ).fetchone()
    if not user:
        if settings.arbio_auto_session:
            return None
        raise Problem(401, "enrollment_required", "Open your enrollment link to sign in.")
    return dict(user)


def guest(user=Depends(identity)):
    if user and user["role"] == "guest":
        return user
    if settings.arbio_auto_session:
        auto = _auto_identity("guest")
        if auto:
            return auto
    raise Problem(403, "role", "A guest session is required.")


def staff(user=Depends(identity)):
    if user and user["role"] == "staff":
        return user
    if settings.arbio_auto_session:
        auto = _auto_identity("staff")
        if auto:
            return auto
    raise Problem(403, "role", "A staff session is required.")


app.include_router(situation_router(staff, same_origin))


@app.post("/api/session/enroll", status_code=204)
def enroll(body: c.Enroll, request: Request):
    same_origin(request)
    token = secrets.token_urlsafe(32)
    with transaction(write=True) as db:
        row = db.execute(
            "DELETE FROM credentials WHERE digest=? AND kind='enrollment' AND expires>? RETURNING identity",
            (digest(body.token), now().isoformat()),
        ).fetchone()
        if not row:
            raise Problem(403, "enrollment_invalid", "This enrollment link is invalid or has expired.")
        db.execute("INSERT INTO credentials VALUES (?,?,?,?)",
                   (digest(token), row["identity"], "session", (now() + timedelta(hours=12)).isoformat()))
    response = Response(status_code=204)
    response.set_cookie(COOKIE, token, secure=settings.app_origin.startswith("https://"),
                        httponly=True, samesite="strict", max_age=43200)
    return response


def unknown_case():
    return Problem(404, "case_missing", "Case not found.")


def case_record(db, case_id, user):
    row = db.execute("SELECT * FROM cases WHERE id=? AND org=?", (case_id, user["org"])).fetchone()
    if not row or (user["role"] == "guest" and user["reservation"] != row["reservation"]):
        raise unknown_case()
    item = json.loads(row["snapshot"])
    if user["role"] == "staff" and user["team"] != item["ownerTeam"]:
        raise unknown_case()
    return row, item


def public(item):
    return {key: item[key] for key in c.GuestCase.model_fields}


def message(text, direction, *, channel=None):
    return {"messageId": new_id(), "direction": direction, "text": text, "occurredAt": now().isoformat(),
            "channel": channel}


def evidence_for(db, user, unit):
    rows = db.execute(
        """SELECT * FROM source_records WHERE org=? AND unit=? AND kind IN ('repair', 'equipment')
           ORDER BY CASE kind WHEN 'repair' THEN 0 ELSE 1 END, effective_at DESC, id LIMIT 20""",
        (user["org"], unit),
    )
    evidence = []
    for row in rows:
        data = json.loads(row["data"])
        excerpt = " · ".join(str(data[key]) for key in ("name", "brand", "model", "statusName") if data.get(key))
        if excerpt:
            evidence.append(dict(evidenceId=f'{row["kind"]}-{row["id"]}', sourceType=row["kind"],
                                 sourceRecordId=row["id"], scope="unit", scopeId=unit,
                                 effectiveAt=row["effective_at"], excerpt=excerpt, visibility="staff"))
    return evidence


def save_case(db, item, reason, visibility="staff"):
    item["version"] += 1
    db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(item), item["caseId"]))
    return append_event(db, item["caseId"], "case.updated", {"reason": reason, "version": item["version"]}, visibility)


@app.post("/api/guest/cases", response_model=c.GuestCase, status_code=201)
def create_case(body: c.GuestReport, request: Request, user=Depends(guest)):
    same_origin(request)
    return create_report(body, user)


def create_report(body, user, *, channel=None, reply_in_call=False):
    with transaction(write=True) as db:
        def create():
            reservation = db.execute("SELECT unit FROM reservations WHERE id=? AND org=?",
                                     (user["reservation"], user["org"])).fetchone()
            if not reservation:
                raise Problem(409, "reservation_missing", "This reservation has not been imported.")
            case_id = new_id()
            next_update = (now() + timedelta(hours=1)).isoformat()
            playbook = {"internet": "S09", "heating": "S01", "other": "other"}[body.issueType]
            unit = reservation["unit"]
            evidence = evidence_for(db, user, unit)
            terms = {"internet": ("router", "wifi", "internet"), "heating": ("boiler", "heating", "heater")}.get(body.issueType, ())
            attempts = [dict(eventId=entry["evidenceId"], summary=entry["excerpt"],
                             occurredAt=entry["effectiveAt"], evidenceIds=[entry["evidenceId"]])
                        for entry in evidence if entry["sourceType"] == "repair"
                        and any(term in entry["excerpt"].lower() for term in terms)]
            item = dict(caseId=case_id, status="open", ownerTeam=TEAM, replyOwner="assistant",
                        version=1, nextUpdateAt=next_update, messages=[message(body.text, "inbound", channel=channel)],
                        attempts=attempts, evidence=evidence, workItems=[], communications=[],
                        activeCall=None, latestSuggestion=None)
            if body.issueType != "other":
                item["workItems"].append(dict(
                    workId=new_id(), incidentId=case_id, scope="unit", scopeId=unit, blocking=True,
                    kind="Heating repair" if body.issueType == "heating" else "Connectivity check",
                    ownerTeam="Berlin Property Management" if body.issueType == "heating" else TEAM,
                    status="open", dueAt=next_update))
            db.execute("INSERT INTO cases VALUES (?,?,?,?,?,?)",
                       (case_id, user["org"], user["reservation"], unit, playbook, encode(item)))
            event_id = append_event(db, case_id, "case.updated", {"reason": "guest_report", "version": 1}, "guest")
            if not reply_in_call:
                enqueue(db, "assistant_turn", case_id, {"eventId": event_id, "version": 1})
            return public(item)

        return replay(db, user["id"], "report", body, create)


@app.get("/api/guest/cases/{case_id}", response_model=c.GuestCase)
def get_guest_case(case_id: str, user=Depends(guest)):
    with transaction() as db:
        return public(case_record(db, case_id, user)[1])


@app.post("/api/guest/cases/{case_id}/turns", response_model=c.TurnReceipt, status_code=202)
def send_turn(case_id: str, body: c.GuestTurn, request: Request, user=Depends(guest)):
    same_origin(request)
    with transaction(write=True) as db:
        _, item = case_record(db, case_id, user)

        def send():
            was_closed = item["status"] == "closed"
            item["messages"].append(message(body.text, "inbound"))
            lower_msg = body.text.lower()
            comp_requested = any(k in lower_msg for k in ("compensation", "refund", "money back", "credit", "discount"))
            if comp_requested and not any(w.get("kind") == "Compensation review" for w in item["workItems"]):
                due_at = (now() + timedelta(hours=4)).isoformat()
                item["workItems"].append(dict(
                    workId=new_id(),
                    incidentId=case_id,
                    scope="reservation",
                    scopeId=user["reservation"],
                    kind="Compensation review",
                    detail=body.text[:180],
                    ownerTeam="Guest Experience",
                    status="open",
                    dueAt=due_at,
                    blocking=False,
                ))
                item["replyOwner"] = "staff"
                item["nextUpdateAt"] = due_at
            if was_closed:
                item["status"] = "open"
                item["nextUpdateAt"] = (now() + timedelta(hours=1)).isoformat()
                reason = "reopened"
            elif comp_requested:
                reason = "compensation_review"
            else:
                reason = "guest_message"
            event_id = save_case(db, item, reason, "guest")
            if item["replyOwner"] == "assistant":
                enqueue(db, "assistant_turn", case_id, {"eventId": event_id, "version": item["version"]})
            return dict(eventId=event_id, caseId=case_id)

        return replay(db, user["id"], f"turn:{case_id}", body, send)


@app.post("/api/guest/phone-code", response_model=c.PhoneCode)
def issue_phone_code(body: c.PhoneCodeRequest, request: Request, user=Depends(guest)):
    same_origin(request)
    if not settings.vonage_voice_number or not settings.voice_service_token:
        raise Problem(503, "phone_unavailable", "Phone support has not been configured.")
    with transaction(write=True) as db:
        if body.caseId:
            case_record(db, body.caseId, user)
        db.execute("DELETE FROM codes WHERE expires<=?", (now().isoformat(),))
        count = db.execute(
            "SELECT COUNT(*) FROM codes WHERE org=? AND reservation=?", (user["org"], user["reservation"])
        ).fetchone()[0]
        if count >= 3:
            raise Problem(429, "phone_code_limit", "Wait for an earlier code to expire before requesting another.")
        expiry = now() + timedelta(minutes=10)
        for _ in range(10):
            code = f"{secrets.randbelow(1000000):06}"
            result = db.execute("INSERT OR IGNORE INTO codes VALUES (?,?,?,?,?)",
                                (phone_digest(code), user["org"], user["reservation"], body.caseId, expiry.isoformat()))
            if result.rowcount:
                return c.PhoneCode(code=code, dialNumber=settings.vonage_voice_number, expiresAt=expiry)
    raise Problem(503, "phone_unavailable", "Could not issue a new code. Try again.")


@app.get("/api/ops/cases", response_model=c.CasePage)
def list_cases(status: c.Status | None = None, ownerTeam: str | None = None,
               cursor: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), user=Depends(staff)):
    with transaction() as db:
        rows = db.execute(
            """SELECT playbook,snapshot FROM cases WHERE org=?
               AND json_extract(snapshot,'$.ownerTeam')=?
               AND (? IS NULL OR json_extract(snapshot,'$.status')=?)
               AND (? IS NULL OR ?=?)
               ORDER BY json_extract(snapshot,'$.status')='closed',
                        json_extract(snapshot,'$.nextUpdateAt') IS NULL,
                        json_extract(snapshot,'$.nextUpdateAt'), id LIMIT ? OFFSET ?""",
            (user["org"], user["team"], status, status, ownerTeam, ownerTeam, user["team"], limit + 1, cursor),
        ).fetchall()
    items = []
    now_iso = now().isoformat()
    for row in rows[:limit]:
        snap = json.loads(row["snapshot"])
        title = derive_case_title(snap.get("workItems", []), snap.get("messages", []))
        texts = [m.get("text", "") for m in snap.get("messages", [])]
        work_kinds = [w.get("kind", "") for w in snap.get("workItems", [])]
        cl = classify_cluster(title, texts, work_kinds)
        overdue = bool(snap.get("nextUpdateAt") and snap.get("status") != "closed" and snap["nextUpdateAt"] < now_iso)
        urg, prio = score_priority_urgency(
            title=title,
            cluster=cl,
            texts=texts,
            work_items=snap.get("workItems", []),
            active_call=snap.get("activeCall"),
            status=snap.get("status", "open"),
            overdue=overdue,
        )
        items.append(c.CaseQueueItem.model_validate({
            **{key: snap[key] for key in c.CaseSummary.model_fields},
            "playbookId": row["playbook"],
            "title": title,
            "cluster": cl,
            "urgencyScore": urg,
            "priorityScore": prio,
        }))
    return c.CasePage(items=items, nextCursor=str(cursor + limit) if len(rows) > limit else None)


@app.get("/api/ops/cases/{case_id}", response_model=c.OpsCase, response_model_exclude_none=False)
def get_ops_case(case_id: str, user=Depends(staff)):
    with transaction() as db:
        return outreach.include_outbound_email_text(db, case_record(db, case_id, user)[1])


@app.get("/api/ops/cases/{case_id}/evidence/{evidence_id}/source")
def get_evidence_source(case_id: str, evidence_id: str, user=Depends(staff)):
    with transaction() as db:
        row, snapshot = case_record(db, case_id, user)
        evidence = next((item for item in snapshot["evidence"] if item["evidenceId"] == evidence_id), None)
        if evidence is None:
            raise Problem(404, "evidence_missing", "Evidence not found.")
        return evidence_document(db, row["org"], evidence)


@app.get("/api/ops/cases/{case_id}/context", response_model=c.CallerContextSummary)
def get_ops_case_context(case_id: str, user=Depends(staff)):
    with transaction() as db:
        row, snap = case_record(db, case_id, user)
        ctx = build_case_context(
            db,
            org_id=row["org"],
            case_id=case_id,
            reservation_id=row["reservation"],
            unit_id=row["unit"],
            snapshot=snap,
        )
    return c.CallerContextSummary.model_validate(ctx)


@app.post("/api/ops/cases/{case_id}/proposals", response_model=c.CaseProposalsResponse)
async def get_case_proposals(
    case_id: str,
    request: Request,
    body: c.ProposalRequest | None = None,
    user=Depends(staff),
):
    same_origin(request)
    force_refresh = bool(body.forceRefresh) if body is not None else False
    with transaction() as db:
        row, snap = case_record(db, case_id, user)
        seg_rows = db.execute(
            "SELECT id, at, data FROM events WHERE case_id=? AND type='transcript.segment' ORDER BY seq",
            (case_id,),
        ).fetchall()
        transcript = []
        for srow in seg_rows:
            sdata = json.loads(srow["data"])
            if sdata.get("isFinal"):
                transcript.append(sdata)
        contact_rows = db.execute(
            "SELECT id, email, phone FROM cases_contacts WHERE org=? AND reservation=? ORDER BY id",
            (row["org"], row["reservation"]),
        ).fetchall()
        verified_contacts = []
        for crow in contact_rows:
            channels = []
            if crow["email"]:
                channels.append("email")
            if crow["phone"]:
                channels.append("phone")
            if channels:
                verified_contacts.append({"contactId": crow["id"], "channels": channels, "email": crow["email"], "phone": crow["phone"]})
        eq_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='equipment' AND unit=? LIMIT 10",
            (row["org"], row["unit"]),
        ).fetchall()
        equipment = [json.loads(r["data"]) for r in eq_rows]
        pending_followups = {
            json.loads(job["payload"]).get("purpose", "").strip().casefold()
            for job in db.execute(
                "SELECT payload FROM jobs WHERE case_id=? AND kind='followup' AND state IN ('queued','claimed')",
                (case_id,),
            )
        }
    result = await asyncio.to_thread(
        propose_staff_actions,
        case_id=case_id,
        playbook=row["playbook"],
        snapshot=snap,
        transcript=transcript,
        verified_contacts=verified_contacts,
        equipment=equipment,
        email_configured=outreach.configured(),
        voice_configured=bool(settings.voice_service_token),
        allow_llm=True,
        force_refresh=force_refresh,
        instruction=body.instruction if body else None,
    )
    def still_needed(proposal):
        data = proposal.get("data", {})
        if proposal["actionType"] == "schedule_followup":
            return data.get("purpose", "").strip().casefold() not in pending_followups
        if proposal["actionType"] == "update_work":
            target = next((w for w in snap.get("workItems", []) if w["workId"] == data.get("workId")), None)
            if target:
                fields = ("status", "ownerTeam", "detail")
                if all(key not in data or data[key] == target.get(key) for key in fields):
                    return False
        return True

    result["proposals"] = [proposal for proposal in result["proposals"] if still_needed(proposal)]
    return c.CaseProposalsResponse.model_validate(result)


def record_work_change(db, item, work, operation, actor, reason=None):
    append_event(db, item["caseId"], "work.changed", {
        "workId": work["workId"], "kind": work["kind"], "operation": operation,
        "status": work["status"], "ownerTeam": work["ownerTeam"], "dueAt": work["dueAt"],
        "actor": actor, "reason": reason,
    })


@app.post("/api/ops/cases/{case_id}/actions", response_model=c.ActionReceipt, status_code=202)
def action(case_id: str, body: c.Action, request: Request, user=Depends(staff)):
    same_origin(request)
    with transaction(write=True) as db:
        row, item = case_record(db, case_id, user)

        def apply():
            if item["version"] != body.expectedVersion:
                raise Problem(409, "stale_case", "Case changed. Reload it and try again.")
            data = body.data
            communication_id = None
            if isinstance(body, c.TakeOver):
                item["replyOwner"] = "staff"
                db.execute(
                    "UPDATE jobs SET state='cancelled' WHERE case_id=? AND kind='assistant_turn' AND state='queued'",
                    (case_id,),
                )
            elif isinstance(body, c.SendUpdate) and data.channel == "web":
                item["messages"].append(message(data.text, "outbound"))
                communication_id = new_id()
                item["communications"].append(dict(communicationId=communication_id, channel="web",
                                                  purpose="Guest update", status="sent", updatedAt=now().isoformat()))
            elif isinstance(body, (c.SendUpdate, c.ContactParty)):
                contact_id = "guest" if isinstance(body, c.SendUpdate) else data.contactId
                contact = db.execute(
                    "SELECT email,phone FROM cases_contacts WHERE org=? AND reservation=? AND id=?",
                    (row["org"], row["reservation"], contact_id),
                ).fetchone()
                if not contact or not contact[data.channel]:
                    raise Problem(422, "contact_unverified", "No verified contact for that destination.")
                if data.channel == "email" and not outreach.configured():
                    raise Problem(503, "email_unavailable", "Email delivery has not been configured.")
                if data.channel == "phone" and not settings.voice_service_token:
                    raise Problem(503, "voice_unavailable", "Phone outreach has not been configured.")
                purpose = "Guest update" if isinstance(body, c.SendUpdate) else data.purpose
                window_start = (now() - timedelta(hours=24)).isoformat()
                attempt_count = db.execute(
                    """SELECT COUNT(*) FROM outreach_audit
                       WHERE case_id=? AND contact_id=? AND channel=? AND policy_decision='allowed' AND occurred_at>=?""",
                    (case_id, contact_id, data.channel, window_start),
                ).fetchone()[0]
                if attempt_count >= max(1, int(settings.max_outbound_attempts_per_contact)):
                    record_outreach_audit(
                        db,
                        case_id=case_id,
                        org=row["org"],
                        actor=user["id"],
                        contact_id=contact_id,
                        channel=data.channel,
                        purpose=purpose,
                        policy_decision="rate_limited",
                    )
                    db.commit()
                    raise Problem(429, "outbound_limit", "Outbound attempt limit reached for this contact on this case.")
                communication_id = new_id()
                record_outreach_audit(
                    db,
                    case_id=case_id,
                    org=row["org"],
                    actor=user["id"],
                    contact_id=contact_id,
                    channel=data.channel,
                    purpose=purpose,
                    policy_decision="allowed",
                    provider_id=communication_id,
                )
                item["communications"].append(dict(
                    communicationId=communication_id, channel=data.channel, purpose=purpose,
                    status="queued", updatedAt=now().isoformat(),
                ))
                enqueue(db, f"outbound_{data.channel}", case_id, {
                    "communicationId": communication_id, "contactId": contact_id,
                    "purpose": purpose, "message": data.text if isinstance(body, c.SendUpdate) else data.message,
                })
            elif isinstance(body, c.RequestLookup):
                call = item["activeCall"]
                if not settings.voice_service_token:
                    raise Problem(503, "voice_unavailable", "Voice service has not been configured.")
                if not call or call["callId"] != data.callId or call["mode"] not in {"staff_assist", "staff_only"}:
                    raise Problem(409, "call_unavailable", "This case has no connected staff call.")
                enqueue(db, "request_lookup", case_id, data.model_dump(mode="json"))
            elif isinstance(body, c.RecordObservation):
                item["evidence"].append(dict(
                    evidenceId=new_id(), sourceType=data.kind, sourceRecordId=data.sourceRef,
                    scope="unit", scopeId=row["unit"], effectiveAt=now().isoformat(),
                    excerpt=data.summary, visibility="staff"))
                low_obs = data.summary.lower()
                if data.kind == "technician_finding" and any(k in low_obs for k in ("part", "still needed", "not fixed", "ordered")):
                    if item["status"] != "closed":
                        item["status"] = "waiting"
                        item["nextUpdateAt"] = (now() + timedelta(hours=2)).isoformat()
            elif isinstance(body, c.UpdateWork):
                work = next((entry for entry in item["workItems"] if entry["workId"] == data.workId), None)
                if not work:
                    raise Problem(404, "work_missing", "Work item not found.")
                if not set(data.evidenceIds) <= {entry["evidenceId"] for entry in item["evidence"]}:
                    raise Problem(422, "evidence_invalid", "Select evidence linked to this case.")
                if data.dueAt.utcoffset() is None:
                    raise Problem(422, "due_at_invalid", "Supply a due time with a timezone.")
                prev_status = work["status"]
                prev_team = work["ownerTeam"]
                changes = dict(status=data.status, ownerTeam=data.ownerTeam, dueAt=data.dueAt.isoformat())
                if "detail" in data.model_fields_set:
                    changes["detail"] = data.detail
                work.update(changes)
                if data.status != "done" and data.ownerTeam != prev_team:
                    unit_row = db.execute(
                        "SELECT json_extract(data,'$.name') FROM source_records WHERE org=? AND kind='units' AND id=?",
                        (row["org"], row["unit"]),
                    ).fetchone()
                    outreach.notify_team_for_work(db, item, work, "reassigned", unit_row[0] if unit_row else "")
                if item["status"] != "closed":
                    item["status"] = "waiting" if data.status == "waiting" else "open"
                if row["reservation"] and prev_status != "done" and data.status == "done":
                    has_confirm = db.execute("SELECT 1 FROM resolution WHERE case_id=?", (case_id,)).fetchone()
                    if not has_confirm:
                        confirm_due = (now() + timedelta(minutes=15)).isoformat()
                        db.execute(
                            "UPDATE jobs SET state='cancelled' WHERE case_id=? AND kind='followup' AND state='queued' AND json_extract(payload,'$.purpose')='Confirm fix with guest'",
                            (case_id,),
                        )
                        enqueue(db, "followup", case_id, {"dueAt": confirm_due, "purpose": "Confirm fix with guest"})
                        item["nextUpdateAt"] = confirm_due
                record_work_change(db, item, work, "updated", user["id"])
                if work["scope"] == "building":
                    siblings = db.execute("SELECT id, snapshot FROM cases WHERE org=? AND id!=?", (row["org"], case_id)).fetchall()
                    for sib in siblings:
                        ssnap = json.loads(sib["snapshot"])
                        changed = False
                        for swork in ssnap.get("workItems", []):
                            if swork["workId"] == work["workId"]:
                                swork.update(changes)
                                record_work_change(db, ssnap, swork, "updated", user["id"])
                                changed = True
                        if changed:
                            outreach.apply_resolution(db, ssnap)
                            save_case(db, ssnap, "shared_work_updated")
            elif isinstance(body, c.DeleteWork):
                work = next((entry for entry in item["workItems"] if entry["workId"] == data.workId), None)
                if not work:
                    raise Problem(404, "work_missing", "Work item not found.")
                if work["scope"] == "building":
                    raise Problem(409, "shared_work", "Shared tickets must be updated across the building.")
                if not data.reason.strip():
                    raise Problem(422, "removal_reason", "Enter why this ticket should be deleted.")
                item["workItems"].remove(work)
                record_work_change(db, item, work, "deleted", user["id"], data.reason.strip())
                if item["nextUpdateAt"] == work["dueAt"]:
                    followups = db.execute(
                        """SELECT json_extract(payload,'$.dueAt') AS due FROM jobs
                           WHERE case_id=? AND kind='followup' AND state='queued'""",
                        (case_id,),
                    ).fetchall()
                    deadlines = [entry["dueAt"] for entry in item["workItems"] if entry["status"] != "done"]
                    deadlines.extend(row["due"] for row in followups if row["due"])
                    item["nextUpdateAt"] = min(deadlines, key=datetime.fromisoformat, default=None)
            elif isinstance(body, c.CreateWork):
                if data.scope == "reservation" and not row["reservation"]:
                    raise Problem(422, "reservation_missing", "This case has no guest reservation.")
                if not row["reservation"]:
                    item["status"] = "open"
                if data.dueAt.utcoffset() is None:
                    raise Problem(422, "due_at_invalid", "Supply a due time with a timezone.")
                scope_id = row["reservation"] if data.scope == "reservation" else row["unit"]
                if data.scope == "building":
                    unit_rec = db.execute(
                        "SELECT data FROM source_records WHERE org=? AND kind='units' AND id=?",
                        (row["org"], row["unit"]),
                    ).fetchone()
                    parent = json.loads(unit_rec["data"]).get("parent") if unit_rec else None
                    scope_id = str(parent) if parent is not None else row["unit"]
                work_id = new_id()
                incident_id = data.sharedIncidentId or case_id
                new_work = dict(
                    workId=work_id,
                    incidentId=incident_id,
                    scope=data.scope,
                    scopeId=scope_id,
                    kind=data.kind,
                    detail=data.detail,
                    ownerTeam=data.ownerTeam,
                    status="open",
                    dueAt=data.dueAt.isoformat(),
                    blocking=data.blocking,
                )
                item["workItems"].append(new_work)
                record_work_change(db, item, new_work, "created", user["id"])
                unit_row = db.execute(
                    "SELECT json_extract(data,'$.name') FROM source_records WHERE org=? AND kind='units' AND id=?",
                    (row["org"], row["unit"]),
                ).fetchone()
                outreach.notify_team_for_work(db, item, new_work, "created", unit_row[0] if unit_row else "")
                item["nextUpdateAt"] = data.dueAt.isoformat()
                item["evidence"].append(dict(
                    evidenceId=f"ticket-{work_id[:10]}",
                    sourceType="work_ticket",
                    sourceRecordId=work_id,
                    scope=data.scope,
                    scopeId=scope_id,
                    effectiveAt=now().isoformat(),
                    excerpt=" · ".join(filter(None, (data.kind, data.detail, data.ownerTeam, f"ETA {data.dueAt.isoformat()}"))),
                    visibility="staff",
                ))
                if data.scope == "building":
                    unit_rows = db.execute(
                        "SELECT id, data FROM source_records WHERE org=? AND kind='units'", (row["org"],)
                    ).fetchall()
                    same_building = {
                        ur["id"] for ur in unit_rows
                        if str(json.loads(ur["data"]).get("parent")) == scope_id
                    } or {row["unit"]}
                    siblings = db.execute(
                        "SELECT id, unit, snapshot FROM cases WHERE org=? AND id!=?", (row["org"], case_id)
                    ).fetchall()
                    for sib in siblings:
                        if sib["unit"] in same_building:
                            ssnap = json.loads(sib["snapshot"])
                            if ssnap.get("status") != "closed" and not any(w["workId"] == work_id for w in ssnap["workItems"]):
                                ssnap["workItems"].append(dict(new_work))
                                record_work_change(db, ssnap, new_work, "created", user["id"])
                                save_case(db, ssnap, "shared_work_linked")
            elif isinstance(body, c.ScheduleFollowup):
                if data.dueAt.utcoffset() is None:
                    raise Problem(422, "due_at_invalid", "Supply a due time with a timezone.")
                db.execute(
                    "UPDATE jobs SET state='cancelled' WHERE case_id=? AND kind='followup' AND state='queued' AND json_extract(payload,'$.purpose')=?",
                    (case_id, data.purpose),
                )
                enqueue(db, "followup", case_id, {"dueAt": data.dueAt.isoformat(), "purpose": data.purpose})
                item["nextUpdateAt"] = data.dueAt.isoformat()
            else:
                raise Problem(503, "provider_unavailable", "This action requires the provider integration.")
            if isinstance(body, c.RecordObservation) and data.kind == "guest_confirmation":
                evidence = item["evidence"][-1]
                db.execute(
                    """INSERT INTO resolution VALUES (?,?,?,NULL)
                       ON CONFLICT(case_id) DO UPDATE SET evidence_id=excluded.evidence_id,
                       confirmed_at=excluded.confirmed_at, communication_id=NULL""",
                    (case_id, evidence["evidenceId"], evidence["effectiveAt"]),
                )
            if not row["reservation"] and isinstance(body, (c.UpdateWork, c.DeleteWork)):
                outstanding = [work for work in item["workItems"] if work["status"] != "done"]
                item["status"] = ("waiting" if all(work["status"] == "waiting" for work in outstanding)
                                  else "open") if outstanding else "closed"
                item["nextUpdateAt"] = min((work["dueAt"] for work in outstanding),
                                           key=datetime.fromisoformat, default=None)
            elif not isinstance(body, c.DeleteWork):
                outreach.apply_resolution(db, item)
            event_id = save_case(db, item, body.type)
            return dict(eventId=event_id, caseId=case_id, version=item["version"], communicationId=communication_id)

        return replay(db, user["id"], f"action:{case_id}", body, apply)


def event_frame(row):
    envelope = dict(eventId=row["id"], type=row["type"], caseId=row["case_id"],
                    occurredAt=row["at"], data=json.loads(row["data"]))
    return f'id: {row["id"]}\nevent: {row["type"]}\ndata: {encode(envelope)}\n\n'


@app.get("/api/ops/cases/{case_id}/events", response_class=StreamingResponse)
async def events(case_id: str, request: Request, last_event_id: Annotated[str | None, Header()] = None,
                 user=Depends(staff)):
    with transaction() as db:
        case_record(db, case_id, user)
        cursor = db.execute("SELECT seq FROM events WHERE id=? AND case_id=?", (last_event_id, case_id)).fetchone()

    with interim_lock:
        interim_position = interim_events[-1][0] if interim_events else 0

    async def stream():
        interim_cursor = interim_position
        if last_event_id and cursor is None:
            yield "event: reset\ndata: {}\n\n"
            return
        position = cursor["seq"] if cursor else 0
        yield ": connected\n\n"
        while not await request.is_disconnected():
            with transaction() as db:
                rows = db.execute(
                    "SELECT * FROM events WHERE case_id=? AND seq>? ORDER BY seq LIMIT 100", (case_id, position)
                ).fetchall()
            for row in rows:
                yield event_frame(row)
                position = row["seq"]
            with interim_lock:
                for_interim = [item for item in interim_events if item[0] > interim_cursor]
            for sequence, org, envelope in for_interim:
                if org == user["org"] and envelope["caseId"] == case_id:
                    yield f'event: transcript.segment\ndata: {encode(envelope)}\n\n'
                interim_cursor = sequence
            if not rows:
                await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/ops/live", response_class=StreamingResponse)
async def ops_live(request: Request, user=Depends(staff)):
    def revision():
        with transaction() as db:
            cases = db.execute(
                """SELECT MAX(e.seq) FROM cases c JOIN events e ON e.case_id=c.id
                   WHERE c.org=? AND e.type IN ('case.updated','work.changed','call.state','handoff.requested','transcript.segment')""",
                (user["org"],),
            ).fetchone()[0]
            unlinked = db.execute(
                "SELECT payload FROM unlinked_calls WHERE org=? ORDER BY call_id", (user["org"],)
            ).fetchall()
            feed = db.execute(
                "SELECT MAX(rowid) FROM source_records WHERE org=? AND id GLOB 'feed-*'", (user["org"],)
            ).fetchone()[0]
        return cases, tuple(row["payload"] for row in unlinked), feed

    async def stream():
        previous = await asyncio.to_thread(revision)
        yield ": connected\n\n"
        heartbeat = 0
        while not await request.is_disconnected():
            await asyncio.sleep(1)
            current = await asyncio.to_thread(revision)
            heartbeat += 1
            if current != previous:
                previous = current
                yield "event: ops.changed\ndata: {}\n\n"
            elif heartbeat % 15 == 0:
                yield ": heartbeat\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class VoiceCode(c.Payload):
    code: str


class VoiceContext(c.Payload):
    orgId: str
    reservationId: str
    caseId: str | None


def voice(authorization: Annotated[str | None, Header()] = None):
    if not settings.voice_service_token or not hmac.compare_digest(
        (authorization or "").encode(), f"Bearer {settings.voice_service_token}".encode()
    ):
        raise Problem(401, "service_authentication", "Voice service authentication is required.")


@app.post("/api/internal/voice/phone-code/consume", response_model=VoiceContext, dependencies=[Depends(voice)])
def consume_phone_code(body: VoiceCode):
    with transaction(write=True) as db:
        row = db.execute(
            "DELETE FROM codes WHERE digest=? AND expires>? RETURNING org,reservation,case_id",
            (phone_digest(body.code), now().isoformat()),
        ).fetchone()
        if not row:
            raise Problem(404, "code_invalid", "Code expired or invalid.")
        return VoiceContext(orgId=row["org"], reservationId=row["reservation"], caseId=row["case_id"])


@app.get("/api/ops/calls", response_model=c.CallPage)
def list_calls(mode: c.CallMode | None = None, user=Depends(staff)):
    with transaction() as db:
        rows = db.execute(
            """SELECT id, org, reservation, unit, snapshot FROM cases WHERE org=? AND json_extract(snapshot,'$.ownerTeam')=?
               AND json_type(snapshot,'$.activeCall')='object'""", (user["org"], user["team"]),
        ).fetchall()
        unlinked = db.execute(
            "SELECT payload FROM unlinked_calls WHERE org=?", (user["org"],)
        ).fetchall()
        items = []
        for row in rows:
            snap = json.loads(row["snapshot"])
            call_data = dict(snap["activeCall"])
            call_data["callerContext"] = build_case_context(
                db,
                org_id=row["org"],
                case_id=row["id"],
                reservation_id=row["reservation"],
                unit_id=row["unit"],
                snapshot=snap,
            )
            items.append(c.CallState.model_validate(call_data))
        for row in unlinked:
            call_data = dict(json.loads(row["payload"]))
            call_data.setdefault("callerContext", {
                "problemSummary": call_data.get("summary") or "Unverified caller waiting for assistance.",
                "alreadyCovered": ["Caller is not linked to a reservation yet — ask for their 6-digit code, name, or apartment."],
            })
            items.append(c.CallState.model_validate(call_data))
    return c.CallPage(items=[item for item in items if not mode or item.mode == mode], nextCursor=None)


class VoiceEvent(c.Payload):
    orgId: str
    event: c.StaffEvent


@app.post("/api/internal/voice/events", status_code=204, dependencies=[Depends(voice)])
def ingest_voice_event(body: VoiceEvent):
    event = body.event
    data = event.data
    if isinstance(event, c.CaseUpdated):
        raise Problem(422, "voice_event_type", "Submit a call, transcript, or suggestion event.")
    if isinstance(event, c.TranscriptEvent) and not data.isFinal:
        with transaction() as db:
            _, item = case_record(db, event.caseId, {"org": body.orgId, "role": "voice"})
        call = item["activeCall"]
        if not call or call["callId"] != data.callId or call["mode"] not in {"staff_assist", "autonomous", "intake"}:
            raise Problem(409, "stale_call", "Live assist is no longer active on this call.")
        with interim_lock:
            interim_events.append((next(interim_ids), body.orgId, event.model_dump(mode="json") | {"eventId": None}))
        return Response(status_code=204)
    if event.eventId is None:
        raise Problem(422, "voice_event_id", "Submit final events with a stable event ID.")
    with transaction(write=True) as db:
        row, item = case_record(db, event.caseId, {"org": body.orgId, "role": "voice"})
        previous = db.execute("SELECT case_id,type,data FROM events WHERE id=?", (event.eventId,)).fetchone()
        payload = encode(data.model_dump(mode="json"))
        if previous:
            if (previous["case_id"], previous["type"], previous["data"]) != (event.caseId, event.type, payload):
                raise Problem(409, "event_conflict", "Event ID already used for different data.")
            return Response(status_code=204)
        call = item["activeCall"]
        if isinstance(event, c.CallEvent):
            if data.caseId != event.caseId:
                raise Problem(422, "voice_case", "Call case ID must match the event case.")
            if call and call["callId"] == data.callId and data.version < call["version"]:
                raise Problem(409, "stale_call", "Call changed. Reload its state.")
            if call and call["callId"] != data.callId and call["mode"] != "ended":
                raise Problem(409, "active_call", "A different call is already active on this case.")
            item["activeCall"] = data.model_dump(mode="json")
            if data.mode in {"staff_assist", "staff_only"}:
                item["replyOwner"] = "staff"
        else:
            if not call or call["callId"] != data.callId:
                raise Problem(409, "stale_call", "Call is no longer active on the case.")
            if isinstance(event, c.TranscriptEvent) and call["mode"] not in {"staff_assist", "autonomous", "intake"}:
                raise Problem(409, "stale_call", "Live assist is no longer active on this call.")
            if isinstance(event, c.SuggestionEvent):
                if data.caseId != event.caseId:
                    raise Problem(422, "voice_case", "Suggestion case ID must match the event case.")
                if not set(data.evidenceIds) <= {entry["evidenceId"] for entry in item["evidence"]}:
                    raise Problem(422, "evidence_invalid", "Suggestions must cite case evidence.")
                item["latestSuggestion"] = data.model_dump(mode="json")
        item["version"] += 1
        db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(item), row["id"]))
        db.execute("INSERT INTO events(id,case_id,type,at,visibility,data) VALUES (?,?,?,?,?,?)",
                   (event.eventId, event.caseId, event.type, event.occurredAt.isoformat(), "staff", payload))
    return Response(status_code=204)


def get_call(db, call_id, user):
    row = db.execute(
        """SELECT id FROM cases WHERE org=? AND json_extract(snapshot,'$.ownerTeam')=?
           AND json_extract(snapshot,'$.activeCall.callId')=?""",
        (user["org"], user["team"], call_id),
    ).fetchone()
    if not row:
        raise Problem(404, "call_missing", "Call not found.")
    return case_record(db, row["id"], user)[1]


def enqueue(db, kind, case_id, payload):
    job = new_id()
    db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?)",
               (job, kind, case_id, now().isoformat(), "queued", encode(payload)))
    return job


def control_call(call_id, body, user, kind):
    if not settings.voice_service_token:
        raise Problem(503, "voice_unavailable", "Voice service has not been configured.")
    with transaction(write=True) as db:
        item = get_call(db, call_id, user)

        def update():
            call = item["activeCall"]
            if call["version"] != body.expectedVersion:
                raise Problem(409, "stale_call", "Call changed. Reload it and try again.")
            if kind == "accept_call":
                if call["mode"] != "handoff_pending" or call.get("state"):
                    raise Problem(409, "call_unavailable", "This call is no longer available to accept.")
                if not db.execute("SELECT 1 FROM staff_phones WHERE staff_id=?", (user["id"],)).fetchone():
                    raise Problem(422, "staff_phone_missing", "Enroll this staff member with a verified phone first.")
                call["state"] = "ringing"
                if isinstance(body, c.AcceptCall):
                    record_call_consent(
                        db,
                        call_id=call_id,
                        case_id=item["caseId"],
                        org=user["org"],
                        actor=user["id"],
                        purpose="staff_live_assist",
                        granted=body.allowLiveAssist,
                    )
            else:
                if call["mode"] != "staff_assist":
                    raise Problem(409, "call_unavailable", "Assist is not active on this call.")
                call["mode"] = "staff_only"
            call["version"] += 1
            save_case(db, item, kind)
            append_event(db, item["caseId"], "call.state", call)
            enqueue(db, kind, item["caseId"], {
                "callId": call_id, "version": call["version"], "staffId": user["id"],
                **({"allowLiveAssist": body.allowLiveAssist} if isinstance(body, c.AcceptCall) else {}),
            })
            return call

        return replay(db, user["id"], f"{kind}:{call_id}", body, update)


@app.post("/api/ops/calls/{call_id}/accept", response_model=c.CallState, status_code=202)
def accept_call(call_id: str, body: c.AcceptCall, request: Request, user=Depends(staff)):
    same_origin(request)
    return control_call(call_id, body, user, "accept_call")


@app.post("/api/ops/calls/{call_id}/pause-assist", response_model=c.CallState)
def pause_assist(call_id: str, body: c.Versioned, request: Request, user=Depends(staff)):
    same_origin(request)
    return control_call(call_id, body, user, "pause_assist")


class VoiceJob(c.Payload):
    jobId: str
    caseId: str
    orgId: str
    kind: str
    payload: dict


@app.post("/api/internal/voice/jobs/claim", response_model=VoiceJob | None, dependencies=[Depends(voice)])
def claim_voice_job():
    with transaction(write=True) as db:
        row = db.execute(
            """UPDATE jobs SET state='claimed'
               WHERE id=(SELECT id FROM jobs WHERE state='queued'
                         AND kind IN ('accept_call','pause_assist','assistant_turn','request_lookup','outbound_phone')
                         ORDER BY created_at,id LIMIT 1) RETURNING *"""
        ).fetchone()
        if not row:
            return None
        org = db.execute("SELECT org FROM cases WHERE id=?", (row["case_id"],)).fetchone()["org"]
        return VoiceJob(jobId=row["id"], caseId=row["case_id"], orgId=org,
                        kind=row["kind"], payload=json.loads(row["payload"]))


class HistoryMonth(c.Payload):
    month: str
    repairs: int
    cleanings: int
    messages: int


class HistoryGroup(c.Payload):
    unitId: str
    repairs: int
    cleanings: int
    messages: int


class History(c.Payload):
    months: list[HistoryMonth]
    groups: list[HistoryGroup]
    reservations: int


class TimelineLabelInput(c.Payload):
    id: str
    kind: str
    title: str
    detail: str = ""
    timestamp: str = ""
    channel: str | None = None
    state: str | None = None


class TimelineLabelsRequest(c.Payload):
    events: list[TimelineLabelInput]


class TimelineLabelsResponse(c.Payload):
    labels: dict[str, str]


class TimelineIntelRequest(c.Payload):
    scopeId: str
    title: str
    caseId: str | None = None
    events: list[TimelineLabelInput]


class TimelineEventIntel(c.Payload):
    snap: str
    state: EventState
    channel: Channel


class TimelineIntelResponse(c.Payload):
    brief: str
    nextAction: str
    urgency: Urgency
    source: Literal["llm", "derived"]
    events: dict[str, TimelineEventIntel]


@app.post("/api/ops/timeline-labels", response_model=TimelineLabelsResponse)
async def timeline_labels(body: TimelineLabelsRequest, request: Request, user=Depends(staff)):
    same_origin(request)
    from .voice.playbooks import snap_timeline_labels

    payload = [item.model_dump() for item in body.events[:40]]
    labels = await asyncio.to_thread(snap_timeline_labels, payload)
    return TimelineLabelsResponse(labels=labels)


@app.post("/api/ops/timeline-intel", response_model=TimelineIntelResponse)
async def timeline_intel(body: TimelineIntelRequest, request: Request, user=Depends(staff)):
    same_origin(request)
    work_items: list[dict] = []
    equipment: list[dict] = []
    active_call = None
    if body.caseId:
        with transaction() as db:
            row, snap = case_record(db, body.caseId, user)
            work_items = snap.get("workItems", [])
            active_call = snap.get("activeCall")
            eq_rows = db.execute(
                "SELECT data FROM source_records WHERE org=? AND kind='equipment' AND unit=?",
                (user["org"], row["unit"]),
            ).fetchall()
            equipment = [json.loads(r["data"]) for r in eq_rows]
        pending_followups = {
            json.loads(job["payload"]).get("purpose", "").strip().casefold()
            for job in db.execute(
                "SELECT payload FROM jobs WHERE case_id=? AND kind='followup' AND state IN ('queued','claimed')",
                (case_id,),
            )
        }
    result = await asyncio.to_thread(
        synthesize_timeline_intelligence,
        scope_key=f"intel:{user['org']}:{body.scopeId}",
        title=body.title,
        events=[item.model_dump() for item in body.events[:40]],
        work_items=work_items,
        equipment=equipment,
        active_call=active_call,
        allow_llm=True,
    )
    return TimelineIntelResponse.model_validate(result)


class AgentChatTurn(c.Payload):
    role: Literal["employee", "assistant"]
    text: str


CHAT_FILE_BYTES = 5 * 1024 * 1024


class AgentChatAttachment(c.Payload):
    name: c.Key
    mimeType: Literal[
        "image/jpeg", "image/png", "image/webp", "application/pdf", "text/plain",
        "audio/wav", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/webm",
    ]
    data: str = Field(min_length=1, max_length=4 * ((CHAT_FILE_BYTES + 2) // 3))


class AgentChatRequest(c.Payload):
    scopeType: Literal["case", "situation", "global"] = "global"
    scopeId: str | None = None
    message: c.Text
    history: list[AgentChatTurn] = Field(default_factory=list, max_length=6)
    attachments: list[AgentChatAttachment] = Field(default_factory=list, max_length=3)


class CitationDocument(c.Payload):
    text: str
    passages: list[str]
    excerptOnly: bool


class AgentCitation(c.Payload):
    state: str | None = None
    id: str
    sourceType: str
    label: str
    excerpt: str
    document: CitationDocument | None = None
    occurredAt: str | None = None


class ChatTicketDraft(c.Payload):
    newUnitId: str | None = None
    caseId: str
    caseLabel: str
    caseVersion: int
    proposal: c.ProposedStaffAction


class NewStaffCase(c.Payload):
    requestId: c.Key
    unitId: c.Key
    ticket: c.NewWork


@app.post("/api/ops/cases", response_model=c.OpsCase, status_code=201)
def create_staff_case(body: NewStaffCase, request: Request, user=Depends(staff)):
    same_origin(request)
    if body.ticket.scope != "unit" or body.ticket.sharedIncidentId:
        raise Problem(422, "invalid_scope", "A new case without a reservation starts with a unit ticket.")
    with transaction(write=True) as db:
        def create():
            unit = db.execute(
                "SELECT id FROM source_records WHERE org=? AND kind='units' AND id=?",
                (user["org"], body.unitId),
            ).fetchone()
            if not unit:
                raise Problem(404, "unit_missing", "Unit not found.")
            case_id = new_id()
            ticket = body.ticket.model_dump(mode="json", exclude={"sharedIncidentId"})
            work = dict(**ticket, workId=new_id(), incidentId=case_id, scopeId=body.unitId, status="open")
            item = dict(caseId=case_id, status="open", ownerTeam=user["team"], replyOwner="staff",
                        version=1, nextUpdateAt=ticket["dueAt"], messages=[], attempts=[], evidence=[],
                        workItems=[work], communications=[], activeCall=None, latestSuggestion=None)
            unit_row = db.execute(
                "SELECT json_extract(data,'$.name') FROM source_records WHERE org=? AND kind='units' AND id=?",
                (user["org"], body.unitId),
            ).fetchone()
            outreach.notify_team_for_work(db, item, work, "created", unit_row[0] if unit_row else "")
            db.execute("INSERT INTO cases VALUES (?,?,?,?,?,?)",
                       (case_id, user["org"], "", body.unitId, "other", encode(item)))
            append_event(db, case_id, "case.updated", {"reason": "staff_report", "version": 1})
            record_work_change(db, item, work, "created", user["id"])
            return item

        return replay(db, user["id"], "staff-case", body, create)


class AgentChatResponse(c.Payload):
    reply: str
    citations: list[AgentCitation]
    suggestedNextStep: str | None = None
    source: Literal["rag_llm", "rag_derived"]
    ticketDraft: ChatTicketDraft | None = None


class StuckJobItem(c.Payload):
    jobId: str
    caseId: str
    kind: str
    createdAt: str


class HandoffFailureItem(c.Payload):
    callId: str
    caseId: str | None = None
    reason: str


class OpsMetricsResponse(c.Payload):
    totalCases: int
    eligibleRoutineStarted: int
    autonomousCompleted: int
    automationRate: float
    handoffCount: int
    handoffRate: float
    reopenedCount: int
    reopeningRate: float
    pendingFollowups: int
    stuckJobs: list[StuckJobItem] = []
    handoffFailures: list[HandoffFailureItem] = []
    inboundReviewCount: int = 0
    consentRecordsCount: int = 0
    outreachAuditCount: int = 0


class StaffVoiceScope(c.Payload):
    scopeType: Literal["case", "situation", "global"] = "global"
    scopeId: str | None = None


@app.post("/api/ops/agent/voice-session")
async def start_staff_voice(body: StaffVoiceScope, request: Request, user=Depends(staff)):
    from .voice.livekit_bridge import LiveKitSipBridge

    same_origin(request)
    bridge = LiveKitSipBridge()
    if not bridge.has_room_api or not settings.voice_service_token:
        raise Problem(503, "voice_unavailable", "Staff voice is unavailable.")
    with transaction() as db:
        ticket_units = {row["id"]: row["name"] for row in db.execute(
            """SELECT id, json_extract(data, '$.name') AS name FROM source_records
               WHERE org=? AND kind='units' ORDER BY id""", (user["org"],)
        ) if row["name"]}
        if body.scopeType == "case":
            case_record(db, body.scopeId, user)
        elif body.scopeType == "situation" and not db.execute(
            "SELECT 1 FROM source_records WHERE org=? AND kind='situation' AND id=?",
            (user["org"], body.scopeId),
        ).fetchone():
            raise Problem(404, "situation_missing", "Situation not found.")

    room = "arbio-staff-" + new_id()
    participant = "staff-" + new_id()
    issued = now()
    grant = jwt.encode({
        "sub": user["id"], "aud": "arbio-staff-voice", "exp": issued + timedelta(minutes=30),
        **body.model_dump(),
    }, settings.voice_service_token, algorithm="HS256")
    try:
        await bridge.dispatch_staff_voice(room, participant, grant)
    except httpx.HTTPError:
        raise Problem(503, "voice_dispatch", "Could not connect to the voice agent. Try again.") from None
    token = jwt.encode({
        "iss": settings.livekit_api_key, "sub": participant, "nbf": issued - timedelta(seconds=5),
        "exp": issued + timedelta(minutes=30), "video": {
            "room": room, "roomJoin": True, "canSubscribe": True, "canPublish": True,
            "canPublishSources": ["microphone"], "canPublishData": False,
        },
    }, settings.livekit_api_secret, algorithm="HS256")
    return {"url": settings.livekit_url, "token": token}


class StaffVoiceTurn(c.Payload):
    grant: str = Field(max_length=4096)
    message: c.Text
    history: list[AgentChatTurn] = Field(default_factory=list, max_length=6)


@app.post("/api/ops/agent/transcribe")
async def ops_agent_transcribe(request: Request, user=Depends(staff)):
    from .voice.gradium_adapter import GradiumSpeechAdapter

    same_origin(request)
    speech = GradiumSpeechAdapter()
    if not speech.is_configured:
        raise Problem(503, "transcription_unavailable", "Recording transcription is not configured. Type a question instead.")
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > 26 * 16000 * 2:
            raise Problem(413, "recording_too_long", "Record up to 25 seconds at a time.")
        audio.extend(chunk)
    if not audio or len(audio) % 2:
        raise Problem(422, "invalid_audio", "The recording did not contain readable audio.")
    queue: asyncio.Queue[bytes | None] = asyncio.Queue()
    queue.put_nowait(bytes(audio))
    queue.put_nowait(None)
    segments: list[str] = []
    interim = ""

    async def on_segment(text: str, final: bool):
        nonlocal interim
        if final:
            segments.append(text)
            interim = ""
        else:
            interim = text

    try:
        await asyncio.wait_for(
            speech.run_stt_stream(queue, on_segment, language=settings.gradium_staff_language), timeout=20,
        )
    except TimeoutError:
        raise Problem(503, "transcription_timeout", "Transcription timed out. Try a shorter recording.") from None
    text = " ".join(part for part in [*segments, interim] if part).strip()
    if not text:
        raise Problem(422, "no_transcript", "No speech was transcribed. Try again or type a question.")
    return {"text": text}


@app.post("/api/ops/agent/chat", response_model=AgentChatResponse)
async def ops_agent_chat(body: AgentChatRequest, request: Request, user=Depends(staff)):
    same_origin(request)
    return await answer_staff_chat(body, user, stream_reply="application/x-ndjson" in request.headers.get("accept", ""))


async def answer_staff_chat(body: AgentChatRequest, user: dict, *, stream_reply: bool = False):
    greeting = body.message.strip().casefold().rstrip("!?.")
    if not body.attachments and greeting in {"hi", "hello", "hey", "hallo"}:
        reply = "Hallo. Wie kann ich helfen?" if greeting == "hallo" else "Hi. How can I help?"
        return AgentChatResponse(reply=reply, citations=[], source="rag_derived")

    attachments = []
    byte_count = 0
    for attachment in body.attachments:
        try:
            decoded = base64.b64decode(attachment.data, validate=True)
        except binascii.Error:
            raise Problem(422, "invalid_attachment", "Could not read the uploaded file.") from None
        byte_count += len(decoded)
        if not decoded or byte_count > CHAT_FILE_BYTES:
            raise Problem(422, "invalid_attachment", "Attach up to 3 nonempty files totaling 5 MB.")
        attachments.append((attachment.name, attachment.mimeType, decoded))
    if attachments and not settings.google_api_key:
        raise Problem(503, "attachment_provider_unavailable", "File analysis requires a configured Gemini model.")
    from .import_pack import REVISION
    from .knowledge import embedding as ch_embed, search as ch_search

    use_ch = all((settings.clickhouse_host, settings.google_api_key, settings.gemini_embedding_model))
    embed_task = asyncio.create_task(asyncio.to_thread(ch_embed, body.message)) if use_ch else None

    scope_title = "Arbio operations"
    unit_ids: list[str] = []
    reservation_ids: list[str] = []
    work_items: list[dict] = []
    context_records: list[dict] = []
    ticket_cases: dict[str, dict] = {}

    with transaction() as db:
        ticket_units = {row["id"]: row["name"] for row in db.execute(
            """SELECT id, json_extract(data, '$.name') AS name FROM source_records
               WHERE org=? AND kind='units' ORDER BY id""", (user["org"],)
        ) if row["name"]}
        if body.scopeType == "case" and body.scopeId:
            row, snap = case_record(db, body.scopeId, user)
            scope_title = derive_case_title(snap.get("workItems", []), snap.get("messages", []))
            unit_ids = [row["unit"]]
            reservation_ids = [row["reservation"]]
            work_items = snap.get("workItems", [])
            case_ctx = build_case_context(
                db,
                org_id=row["org"],
                case_id=body.scopeId,
                reservation_id=row["reservation"],
                unit_id=row["unit"],
                snapshot=snap,
            )
            unit_name = case_ctx.get("unitName") or row["unit"]
            ticket_cases[row["id"]] = {"label": f"{scope_title} · {unit_name}", "snapshot": snap}
            res_summary_parts = [
                f"Guest: {case_ctx['guestName']}" if case_ctx.get("guestName") else None,
                f"Reservation: {row['reservation']}",
                f"Unit: {case_ctx['unitName']}" if case_ctx.get("unitName") else f"Unit: {row['unit']}",
                f"Stay: {case_ctx['arrivalDate']} to {case_ctx['departureDate']}" if case_ctx.get("arrivalDate") else None,
                f"Channel: {case_ctx['bookingChannel']}" if case_ctx.get("bookingChannel") else None,
                f"Phase: {case_ctx['stayPhase']}" if case_ctx.get("stayPhase") else None,
            ]
            context_records.append({
                "id": f"reservation-{row['reservation']}",
                "sourceType": "reservation",
                "label": f"Guest & stay ({case_ctx.get('guestName') or row['reservation']})",
                "excerpt": " · ".join(p for p in res_summary_parts if p),
            })
            seg_rows = db.execute(
                "SELECT id, data FROM events WHERE case_id=? AND type='transcript.segment' ORDER BY seq",
                (body.scopeId,),
            ).fetchall()
            transcript_rows = [(srow["id"], json.loads(srow["data"])) for srow in seg_rows]
            transcript_text = "\n\n".join(
                f"{segment.get('speaker', 'caller')}: {segment['text']}"
                for _, segment in transcript_rows if segment.get("isFinal") and segment.get("text")
            )
            for segment_id, sd in transcript_rows[-16:]:
                if sd.get("isFinal") and sd.get("text"):
                    context_records.append({
                        "id": f"tr-{segment_id[:8]}",
                        "sourceType": "transcript",
                        "label": f"Call transcript ({sd.get('speaker', 'caller')})",
                        "excerpt": sd["text"], "sourceText": transcript_text, "occurredAt": sd.get("occurredAt"),
                    })
            for ev in snap.get("evidence", [])[-10:]:
                context_records.append({
                    "id": ev["evidenceId"],
                    "sourceType": ev["sourceType"],
                    "label": ev["sourceRecordId"],
                    "excerpt": ev["excerpt"],
                    "occurredAt": ev.get("effectiveAt"),
                    "document": evidence_document(db, user["org"], ev, excerpt_limit=240),
                })
            for msg in snap.get("messages", [])[-8:]:
                context_records.append({
                    "id": f"msg-{msg['messageId'][:8]}",
                    "sourceType": "message",
                    "label": "Guest" if msg["direction"] == "inbound" else "Support",
                    "excerpt": msg["text"], "sourceText": msg["text"], "occurredAt": msg["occurredAt"],
                })
            contact_rows = db.execute(
                "SELECT id, email, phone FROM cases_contacts WHERE org=? AND reservation=?",
                (row["org"], row["reservation"]),
            ).fetchall()
            if contact_rows:
                clist = ", ".join(
                    f"{cr['id']} ({'/'.join(ch for ch in ('email' if cr['email'] else '', 'phone' if cr['phone'] else '') if ch)})"
                    for cr in contact_rows
                )
                context_records.append({
                    "id": f"contacts-{row['reservation'][:8]}",
                    "sourceType": "people",
                    "label": "Verified case contacts",
                    "excerpt": f"Verified reachable contacts for this case: {clist}",
                })
        elif body.scopeType == "situation" and body.scopeId:
            srow = db.execute(
                "SELECT data FROM source_records WHERE org=? AND kind='situation' AND id=?",
                (user["org"], body.scopeId),
            ).fetchone()
            if srow:
                sdata = json.loads(srow["data"])
                scope_title = sdata["title"]
                unit_ids = sdata.get("unitIds", [])
                reservation_ids = sdata.get("reservations", [])
        if body.scopeType == "global" and not unit_ids:
            utterance = " ".join([*(turn.text for turn in body.history[-4:] if turn.role == "employee"), body.message]).casefold()
            tokens = re.findall(r"[\wäöüß]+", utterance)
            ranked = []
            for unit_id, name in ticket_units.items():
                words = re.findall(r"[\wäöüß]+", name.casefold())
                if not words:
                    continue
                score = sum(max((difflib.SequenceMatcher(None, word, token).ratio() for token in tokens), default=0)
                            for word in words) / len(words)
                if score >= 0.78:
                    ranked.append((score, unit_id))
            ranked.sort(reverse=True)
            if ranked and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.08):
                unit_ids = [ranked[0][1]]
        if unit_ids:
            reservation_rows = db.execute(
                """SELECT id,data,effective_at FROM source_records
                   WHERE org=? AND kind='reservation' AND unit IN (SELECT value FROM json_each(?))
                   ORDER BY json_extract(data, '$.arrivalDate') DESC LIMIT 100""",
                (user["org"], json.dumps(unit_ids)),
            ).fetchall()
            for record in reservation_rows:
                reservation = json.loads(record["data"])
                description = " · ".join(filter(None, [
                    f"Unit: {reservation.get('listing')}" if reservation.get("listing") else None,
                    f"Guest: {reservation.get('guestName')}" if reservation.get("guestName") else None,
                    f"Arrival: {reservation.get('arrivalDate')}" if reservation.get("arrivalDate") else None,
                    f"Departure: {reservation.get('departureDate')}" if reservation.get("departureDate") else None,
                    f"Status: {reservation.get('lifecycleState')}" if reservation.get("lifecycleState") else None,
                ]))
                context_records.append({
                    "id": f"reservation-{record['id']}", "sourceType": "reservation",
                    "label": f"Stay · {reservation.get('listing') or record['id']}",
                    "excerpt": description, "sourceText": description,
                    "occurredAt": record["effective_at"],
                })
                if record["id"] not in reservation_ids:
                    reservation_ids.append(record["id"])
        if body.scopeType == "global" or (unit_ids or reservation_ids):
            rows = db.execute(
                """SELECT c.id, c.snapshot, c.unit, json_extract(u.data, '$.name') AS unit_name
                   FROM cases c LEFT JOIN source_records u ON u.org=c.org AND u.kind='units' AND u.id=c.unit
                   WHERE c.org=? AND json_extract(c.snapshot, '$.ownerTeam')=?
                     AND (? OR c.unit IN (SELECT value FROM json_each(?))
                            OR c.reservation IN (SELECT value FROM json_each(?)))
                   ORDER BY json_extract(c.snapshot, '$.status')='closed', c.id""",
                (user["org"], user["team"], body.scopeType == "global" and not unit_ids,
                 json.dumps(unit_ids), json.dumps(reservation_ids)),
            ).fetchall()
            for row in rows:
                snapshot = json.loads(row["snapshot"])
                title = derive_case_title(snapshot.get("workItems", []), snapshot.get("messages", []))
                ticket_cases[row["id"]] = {"label": f"{title} · {row['unit_name'] or row['unit']}", "snapshot": snapshot}
        if unit_ids:
            high_rows = db.execute(
                """SELECT id, kind, data, effective_at FROM source_records
                   WHERE org=? AND (
                     (unit IN (SELECT value FROM json_each(?)) AND kind IN ('conflict','repair','smart_lock','units','cleaning'))
                     OR (kind='email' AND EXISTS (
                           SELECT 1 FROM json_each(json_extract(data,'$.unitIds')) e
                           WHERE e.value IN (SELECT value FROM json_each(?))
                     ))
                   ) ORDER BY effective_at DESC""",
                (user["org"], json.dumps(unit_ids), json.dumps(unit_ids)),
            ).fetchall()
            equip_rows = db.execute(
                """SELECT id, kind, data, effective_at FROM source_records
                   WHERE org=? AND unit IN (SELECT value FROM json_each(?)) AND kind='equipment'
                   """,
                (user["org"], json.dumps(unit_ids)),
            ).fetchall()
            for r in list(high_rows) + list(equip_rows):
                d = json.loads(r["data"])
                if r["kind"] == "email":
                    excerpt = d.get("body") or d.get("subject") or ""
                    context_records.append({"id": f"email-{r['id']}", "occurredAt": r["effective_at"], "sourceType": "gmail", "label": f"Gmail · {d.get('subject', '')[:32]}", "excerpt": excerpt, "sourceText": source_text(d)})
                elif r["kind"] == "smart_lock":
                    excerpt = f"Lock {d.get('name')} ({d.get('provider')}): battery={d.get('batteryLevel')}%, state={d.get('lockState')}, status={d.get('status')}"
                    context_records.append({"id": f"lock-{r['id']}", "occurredAt": r["effective_at"], "sourceType": "smart_lock", "label": d.get("name") or "Smart lock", "excerpt": excerpt, "sourceText": source_text(d)})
                elif r["kind"] == "conflict":
                    context_records.append({"id": r["id"], "occurredAt": r["effective_at"], "sourceType": "conflict", "label": "Double booking conflict", "excerpt": d.get("summary", ""), "sourceText": source_text(d), "state": "critical"})
                elif r["kind"] == "cleaning":
                    excerpt = " · ".join(str(d[k]) for k in ("name", "status", "statusName", "notes", "scheduledAt") if d.get(k)) or "Cleaning record"
                    context_records.append({"id": f"cleaning-{r['id']}", "occurredAt": r["effective_at"], "sourceType": "cleaning", "label": d.get("name") or "Cleaning", "excerpt": excerpt, "sourceText": source_text(d)})
                elif r["kind"] == "units":
                    meta = ", ".join(filter(None, [
                        f"maxOccupancy={d.get('maxOccupancy')}" if d.get("maxOccupancy") is not None else None,
                        f"bedrooms={d.get('bedrooms')}" if d.get("bedrooms") is not None else None,
                        f"maxPets={d.get('maxPetsAllowed')}" if d.get("maxPetsAllowed") is not None else None,
                    ]))
                    notes_text = " · ".join(filter(None, [meta, d.get("notes") or ""]))
                    if notes_text:
                        context_records.append({"id": f"unit-{r['id']}", "sourceType": "unit_notes", "label": d.get("name") or "Unit notes", "excerpt": notes_text[:400], "sourceText": source_text(d)})
                else:
                    excerpt = " · ".join(str(d[k]) for k in ("name", "brand", "model", "status", "statusNote", "statusName", "notes", "description", "location") if d.get(k))
                    if excerpt:
                        context_records.append({"id": f"{r['kind']}-{r['id']}", "occurredAt": r["effective_at"] if r["kind"] == "repair" else None, "sourceType": r["kind"], "label": d.get("name") or r["kind"], "excerpt": excerpt, "sourceText": source_text(d)})

        from .situations import _load_situation_detail
        target_sit_ids: list[str] = []
        if body.scopeType == "situation" and body.scopeId:
            target_sit_ids.append(body.scopeId)
        elif unit_ids:
            sit_rows = db.execute(
                """SELECT id FROM source_records
                   WHERE org=? AND kind='situation'
                     AND EXISTS (
                       SELECT 1 FROM json_each(json_extract(data,'$.unitIds')) e
                       WHERE e.value IN (SELECT value FROM json_each(?))
                     )
                   ORDER BY id""",
                (user["org"], json.dumps(unit_ids)),
            ).fetchall()
            target_sit_ids.extend(r["id"] for r in sit_rows)
        seen_timeline_ids: set[str] = set()
        for sid in target_sit_ids[:4]:
            detail = _load_situation_detail(user["org"], sid, user["team"], include_unit_siblings=True)
            if not detail:
                continue
            timeline_intel = synthesize_timeline_intelligence(
                scope_key=f"unit-situation:{user['org']}:{sid}",
                title=detail[1]["title"], events=detail[2], equipment=detail[3],
                work_items=detail[5], active_call=detail[6], allow_llm=not detail[4],
            )
            for event in detail[2]:
                tid = f"timeline-{event['id']}"
                if tid in seen_timeline_ids:
                    continue
                seen_timeline_ids.add(tid)
                timeline_state = timeline_intel.get("events", {}).get(event["id"], {}).get("state") or event.get("state")
                context_records.append({
                    "id": tid,
                    "sourceType": event.get("channel") or event["kind"],
                    "label": event["title"],
                    "excerpt": event.get("detail", ""),
                    "sourceText": event.get("detail", ""),
                    "occurredAt": event["timestamp"],
                    "state": timeline_state,
                })
        if body.scopeType == "global" and not unit_ids:
            sit_rows = db.execute(
                "SELECT id, data, effective_at FROM source_records WHERE org=? AND kind='situation' ORDER BY id",
                (user["org"],),
            ).fetchall()
            for srow in sit_rows:
                sd = json.loads(srow["data"])
                u_names = ", ".join(ticket_units.get(uid, uid) for uid in sd.get("unitIds") or [])
                excerpt = f"{srow['id']} · {sd.get('title')} ({u_names})"
                context_records.append({
                    "id": f"sit-{srow['id']}",
                    "sourceType": "situation",
                    "label": f"{srow['id']} · {sd.get('title')}",
                    "excerpt": excerpt,
                    "sourceText": source_text(sd),
                    "occurredAt": srow["effective_at"],
                })
            global_alert_rows = db.execute(
                """SELECT id, kind, unit, data, effective_at FROM source_records
                   WHERE org=? AND kind IN ('conflict','repair','smart_lock')
                   ORDER BY effective_at DESC LIMIT 40""",
                (user["org"],),
            ).fetchall()
            for gr in global_alert_rows:
                gd = json.loads(gr["data"])
                u_label = ticket_units.get(gr["unit"] or "", gr["unit"] or "")
                if gr["kind"] == "conflict":
                    context_records.append({
                        "id": gr["id"],
                        "sourceType": "conflict",
                        "label": f"Double booking · {u_label}" if u_label else "Double booking conflict",
                        "excerpt": gd.get("summary", ""),
                        "sourceText": source_text(gd),
                        "occurredAt": gr["effective_at"],
                        "state": "critical",
                    })
                elif gr["kind"] == "smart_lock":
                    batt = gd.get("batteryLevel")
                    if batt is not None and batt <= 20:
                        context_records.append({
                            "id": f"lock-{gr['id']}",
                            "sourceType": "smart_lock",
                            "label": f"Smart lock · {u_label or gd.get('name')}",
                            "excerpt": f"Low battery lock {gd.get('name')}: {batt}% ({gd.get('status')})",
                            "sourceText": source_text(gd),
                            "occurredAt": gr["effective_at"],
                            "state": "critical",
                        })
                elif gr["kind"] == "repair":
                    status_str = str(gd.get("statusName") or gd.get("status") or "").lower()
                    if not any(done_tok in status_str for done_tok in ("done", "closed", "completed", "resolved", "abgeschlossen")):
                        snippet = " · ".join(str(gd[k]) for k in ("name", "statusName", "status", "statusNote", "description", "notes") if gd.get(k))
                        context_records.append({
                            "id": f"repair-{gr['id']}",
                            "sourceType": "repair",
                            "label": f"Repair · {u_label or gd.get('name')}",
                            "excerpt": snippet[:240],
                            "sourceText": source_text(gd),
                            "occurredAt": gr["effective_at"],
                            "state": "assigned",
                        })

        scope_hierarchy = list(unit_ids)
        if unit_ids:
            hrows = db.execute(
                "SELECT id, kind, data FROM source_records WHERE org=? AND kind IN ('units','properties')",
                (user["org"],),
            ).fetchall()
            hierarchy = {}
            prop_notes: dict[str, tuple[str, str]] = {}
            for r in hrows:
                d = json.loads(r["data"])
                if d.get("pmsId") is not None:
                    hierarchy[d["pmsId"]] = (r["id"], d.get("parent"))
                if r["kind"] == "properties" and d.get("notes"):
                    prop_notes[r["id"]] = (d.get("name") or d.get("layer") or "Property notes", str(d["notes"]))
            for uid in list(unit_ids):
                for start, parent in hierarchy.values():
                    if start == uid:
                        while parent in hierarchy:
                            sid, parent = hierarchy[parent]
                            if sid in scope_hierarchy:
                                break
                            scope_hierarchy.append(sid)
                            if sid in prop_notes:
                                plabel, ptext = prop_notes[sid]
                                context_records.append({"id": f"prop-{sid}", "sourceType": "property_notes", "label": plabel, "excerpt": ptext, "sourceText": ptext})
                        break

        q_lower = body.message.lower()
        q_tokens = [w for w in re.findall(r"[a-z0-9äöüß.\-]{3,}", q_lower) if w not in {"the", "and", "for", "with", "what", "when", "where", "how", "who", "this", "that", "does", "have", "from", "about", "there", "please", "tell", "check", "guest", "unit", "case"}]

        people_rows = db.execute(
            "SELECT id, data FROM source_records WHERE org=? AND kind='person' LIMIT 40",
            (user["org"],),
        ).fetchall()
        if any(w in q_lower for w in ("who", "staff", "duty", "saturday", "sunday", "weekend", "shift", "night", "italian", "german", "french", "technician", "cleaner", "owner", "contact", "team", "escalat")):
            for pr in people_rows:
                pd = json.loads(pr["data"])
                excerpt = f"{pd.get('name')} ({pd.get('type')}, {pd.get('city') or 'Remote'}) · langs={','.join(pd.get('languages') or [])} · {pd.get('availability') or pd.get('description') or ''}"
                context_records.append({"id": f"person-{pr['id'][:8]}", "sourceType": "people", "label": pd.get("name") or "Person", "excerpt": excerpt, "sourceText": source_text(pd)})

        krows = db.execute(
            "SELECT id, data FROM source_records WHERE org=? AND kind='knowledge' LIMIT 40",
            (user["org"],),
        ).fetchall()
        scored_k = []
        for kr in krows:
            kd = json.loads(kr["data"])
            blob = f"{kd.get('title') or ''} {kd.get('summary') or ''} {kd.get('body') or ''}".lower()
            hits = sum(1 for tok in q_tokens if tok in blob)
            if hits > 0 or not context_records:
                scored_k.append((hits, kr["id"], kd))
        scored_k.sort(key=lambda item: -item[0])
        for _hits, kid, kd in scored_k[:6]:
            context_records.append({
                "id": f"kn-{kid}",
                "sourceType": "knowledge",
                "label": kd.get("title") or kid,
                "excerpt": relevant_passage(source_text(kd), q_tokens),
                "sourceText": source_text(kd),
            })

        if q_tokens:
            extra_rows = db.execute(
                "SELECT id, kind, data, effective_at FROM source_records WHERE org=? AND kind IN ('email','repair','smart_lock','conflict','units') LIMIT 120",
                (user["org"],),
            ).fetchall()
            known_ids = {rec["id"] for rec in context_records}
            scored_extra = []
            for xr in extra_rows:
                raw_data = xr["data"]
                low_data = raw_data.lower()
                hits = sum(1 for tok in q_tokens if tok in low_data)
                if hits >= 2 or (hits >= 1 and len(q_tokens) == 1):
                    scored_extra.append((hits, xr["id"], xr["kind"], raw_data, xr["effective_at"]))
            scored_extra.sort(key=lambda item: -item[0])
            for _hits, xid, xkind, raw_data, effective_at in scored_extra[:5]:
                rec_id = f"org-{xkind}-{xid[:10]}"
                if rec_id in known_ids:
                    continue
                xd = json.loads(raw_data)
                label = xd.get("subject") or xd.get("name") or xkind
                snippet = xd.get("summary") or xd.get("notes") or xd.get("body") or source_text(xd)
                context_records.append({
                    "id": rec_id,
                    "occurredAt": effective_at if xkind in {"email", "repair"} else None,
                    "sourceType": "gmail" if xkind == "email" else xkind,
                    "label": f"{xkind} · {str(label)[:36]}",
                    "excerpt": str(snippet)[:240],
                    "sourceText": source_text(xd),
                })

        if reservation_ids:
            mrows = db.execute(
                "SELECT id, data, effective_at FROM source_records WHERE org=? AND kind='message' AND json_extract(data,'$.reservation') IN (SELECT value FROM json_each(?)) ORDER BY effective_at DESC LIMIT 30",
                (user["org"], json.dumps(reservation_ids)),
            ).fetchall()
            for r in mrows:
                d = json.loads(r["data"])
                if d.get("text"):
                    context_records.append({"id": f"msg-{r['id']}", "occurredAt": r["effective_at"], "sourceType": d.get("channel") or "message", "label": d.get("direction", "message"), "excerpt": d["text"], "sourceText": d["text"]})

    knowledge_hits: list[dict] = []
    if use_ch:
        try:
            if embed_task is not None:
                await embed_task
            entries = await asyncio.to_thread(ch_search, user["org"], REVISION, scope_hierarchy or None, body.message)
            for source_id, _scope_id, _at, excerpt in entries:
                knowledge_hits.append({
                    "id": f"clickhouse-{source_id}",
                    "sourceType": "clickhouse",
                    "label": f"Knowledge · {source_id}",
                    "excerpt": relevant_passage(excerpt, q_tokens), "sourceText": excerpt,
                    "occurredAt": _at.isoformat() if hasattr(_at, "isoformat") else None,
                })
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("ClickHouse knowledge retrieval failed: %s", type(exc).__name__)
    elif embed_task is not None:
        embed_task.cancel()

    options = dict(
        question=body.message,
        scope_title=scope_title,
        context_records=context_records,
        knowledge_hits=knowledge_hits,
        work_items=work_items,
        ticket_cases=ticket_cases,
        ticket_units=ticket_units,
        scoped_units=unit_ids,
        history=[h.model_dump() for h in body.history],
    )
    if attachments:
        options["attachments"] = attachments
    if not stream_reply:
        result = await asyncio.to_thread(answer_employee_rag, **options)
        return AgentChatResponse.model_validate(result)

    async def stream():
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue()
        disconnected = Event()

        def on_text(text: str):
            if not disconnected.is_set():
                loop.call_soon_threadsafe(queue.put_nowait, {"type": "text", "text": text})

        async def generate():
            try:
                result = await asyncio.to_thread(answer_employee_rag, **options, on_text=on_text)
                data = AgentChatResponse.model_validate(result).model_dump(mode="json")
                await queue.put({"type": "done", "data": data})
            except Problem as problem:
                await queue.put({"type": "error", "message": problem.message})
            except Exception:
                await queue.put({"type": "error", "message": "The copilot could not complete this response."})

        task = asyncio.create_task(generate())
        try:
            while True:
                frame = await queue.get()
                yield encode(frame) + "\n"
                if frame["type"] != "text":
                    break
        finally:
            disconnected.set()
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(stream(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/ops/metrics", response_model=OpsMetricsResponse)
def ops_metrics(user=Depends(staff)):
    with transaction() as db:
        rows = db.execute("SELECT id, playbook, snapshot FROM cases WHERE org=?", (user["org"],)).fetchall()
        handoffs = {
            r["case_id"]
            for r in db.execute(
                "SELECT DISTINCT case_id FROM events WHERE type IN ('handoff.requested','call.state') AND json_extract(data,'$.mode')='handoff_pending'"
            ).fetchall()
        }
        reopened = {
            r["case_id"]
            for r in db.execute(
                "SELECT DISTINCT case_id FROM events WHERE type='case.updated' AND json_extract(data,'$.reason')='reopened'"
            ).fetchall()
        }
        followups = db.execute("SELECT COUNT(*) FROM jobs WHERE kind='followup' AND state='queued'").fetchone()[0]
        stuck_cutoff = (now() - timedelta(minutes=30)).isoformat()
        stuck_rows = db.execute(
            """SELECT j.id, j.case_id, j.kind, j.created_at FROM jobs j
               JOIN cases c ON c.id=j.case_id
               WHERE c.org=? AND j.state IN ('claimed','needs_review') AND j.created_at<=?
               ORDER BY j.created_at LIMIT 20""",
            (user["org"], stuck_cutoff),
        ).fetchall()
        inbound_review = db.execute("SELECT COUNT(*) FROM inbound_mail_review").fetchone()[0]
        consent_count = db.execute("SELECT COUNT(*) FROM call_consents WHERE org=?", (user["org"],)).fetchone()[0]
        audit_count = db.execute("SELECT COUNT(*) FROM outreach_audit WHERE org=?", (user["org"],)).fetchone()[0]
        unlinked_rows = db.execute("SELECT payload FROM unlinked_calls WHERE org=?", (user["org"],)).fetchall()
    total = len(rows)
    eligible = 0
    autonomous_done = 0
    handoff_cases = 0
    handoff_failures: list[HandoffFailureItem] = []
    for r in rows:
        snap = json.loads(r["snapshot"])
        cid = r["id"]
        had_handoff = cid in handoffs or snap.get("replyOwner") == "staff"
        if had_handoff:
            handoff_cases += 1
        active_call = snap.get("activeCall")
        if isinstance(active_call, dict) and active_call.get("state") in {"callback", "failed"}:
            handoff_failures.append(
                HandoffFailureItem(
                    callId=str(active_call.get("callId") or ""),
                    caseId=cid,
                    reason=str(active_call.get("terminalReason") or active_call.get("state") or "callback"),
                )
            )
        is_eligible = r["playbook"] in {"S09", "other"} or not had_handoff
        if is_eligible:
            eligible += 1
            if snap.get("status") == "closed" and not had_handoff:
                autonomous_done += 1
    for ur in unlinked_rows:
        up = json.loads(ur["payload"])
        if up.get("state") in {"callback", "failed"}:
            handoff_failures.append(
                HandoffFailureItem(
                    callId=str(up.get("callId") or ""),
                    caseId=None,
                    reason=str(up.get("terminalReason") or up.get("state") or "callback"),
                )
            )
    auto_rate = round(autonomous_done / eligible, 3) if eligible else 0.0
    handoff_rate = round(handoff_cases / total, 3) if total else 0.0
    reopen_rate = round(len(reopened) / total, 3) if total else 0.0
    return OpsMetricsResponse(
        totalCases=total,
        eligibleRoutineStarted=eligible,
        autonomousCompleted=autonomous_done,
        automationRate=auto_rate,
        handoffCount=handoff_cases,
        handoffRate=handoff_rate,
        reopenedCount=len(reopened),
        reopeningRate=reopen_rate,
        pendingFollowups=followups,
        stuckJobs=[
            StuckJobItem(jobId=r["id"], caseId=r["case_id"], kind=r["kind"], createdAt=r["created_at"])
            for r in stuck_rows
        ],
        handoffFailures=handoff_failures,
        inboundReviewCount=inbound_review,
        consentRecordsCount=consent_count,
        outreachAuditCount=audit_count,
    )


@app.get("/api/ops/history", response_model=History)
def history(user=Depends(staff)):
    with transaction() as db:
        rows = db.execute(
            """SELECT substr(effective_at,1,7) AS month,unit,kind,COUNT(*) AS total
               FROM source_records WHERE org=? AND kind IN ('repair','cleaning','message')
               GROUP BY month,unit,kind ORDER BY month,unit""", (user["org"],)
        ).fetchall()
        reservations = db.execute("SELECT COUNT(*) FROM reservations WHERE org=?", (user["org"],)).fetchone()[0]
    months = {}
    groups = {}
    keys = {"repair": "repairs", "cleaning": "cleanings", "message": "messages"}
    for row in rows:
        key = keys[row["kind"]]
        for index, value, label in ((months, row["month"], "month"), (groups, row["unit"], "unitId")):
            item = index.setdefault(value, {label: value, **dict.fromkeys(keys.values(), 0)})
            item[key] += row["total"]
    timeline = []
    if months:
        start = min(months)
        end = max(months)
        year, month = map(int, start.split("-"))
        while (key := f"{year:04}-{month:02}") <= end:
            timeline.append(months.get(key, {"month": key, **dict.fromkeys(keys.values(), 0)}))
            month += 1
            if month == 13:
                year, month = year + 1, 1
    return History(months=timeline, groups=list(groups.values()), reservations=reservations)


@app.get("/api/internal/voice/cases/{case_id}", response_model=c.OpsCase, dependencies=[Depends(voice)])
def voice_case(case_id: str, orgId: str):
    with transaction() as db:
        return case_record(db, case_id, {"org": orgId, "role": "voice"})[1]


class VoiceReply(c.Payload):
    orgId: str
    requestId: c.Key
    expectedVersion: int
    text: c.Text
    channel: Literal["phone"] | None = Field(default=None, exclude_if=lambda value: value is None)


@app.post("/api/internal/voice/cases/{case_id}/reply", response_model=c.TurnReceipt, dependencies=[Depends(voice)])
def voice_reply(case_id: str, body: VoiceReply):
    with transaction(write=True) as db:
        _, item = case_record(db, case_id, {"org": body.orgId, "role": "voice"})

        def apply():
            if item["version"] != body.expectedVersion or item["replyOwner"] != "assistant" or item["status"] == "closed":
                raise Problem(409, "stale_case", "The assistant is no longer authorized to send this reply.")
            item["messages"].append(message(body.text, "outbound", channel=body.channel))
            return dict(eventId=save_case(db, item, "assistant_reply", "guest"), caseId=case_id)

        return replay(db, f"voice:{body.orgId}", f"reply:{case_id}", body, apply)


class VoiceTurn(c.GuestTurn):
    orgId: str
    reservationId: str


@app.post("/api/internal/voice/cases/{case_id}/turns", response_model=c.TurnReceipt,
          status_code=202, dependencies=[Depends(voice)])
def voice_turn(case_id: str, body: VoiceTurn):
    with transaction(write=True) as db:
        _, item = case_record(db, case_id, {
            "org": body.orgId, "reservation": body.reservationId, "role": "guest",
        })

        def apply():
            item["messages"].append(message(body.text, "inbound", channel="phone"))
            return dict(eventId=save_case(db, item, "phone_message", "guest"), caseId=case_id)

        return replay(db, f"voice:{body.orgId}", f"phone_turn:{case_id}", body, apply)


class VoiceJobResult(c.Payload):
    status: Literal["done", "failed", "needs_review"]


@app.post("/api/internal/voice/jobs/{job_id}/finish", status_code=204, dependencies=[Depends(voice)])
def finish_job(job_id: str, body: VoiceJobResult):
    with transaction(write=True) as db:
        row = db.execute("SELECT state FROM jobs WHERE id=? AND kind IN ('accept_call','pause_assist','assistant_turn','request_lookup','outbound_phone')", (job_id,)).fetchone()
        if not row:
            raise Problem(404, "job_missing", "Job not found.")
        if row["state"] not in {"claimed", body.status}:
            raise Problem(409, "job_state", "This job cannot be finished from its current state.")
        db.execute("UPDATE jobs SET state=? WHERE id=?", (body.status, job_id))
    return Response(status_code=204)


@app.post("/webhooks/resend", status_code=204)
async def resend_event(request: Request):
    from svix.webhooks import Webhook, WebhookVerificationError

    if not settings.resend_webhook_secret:
        raise Problem(503, "webhook_unavailable", "Email webhook has not been configured.")
    raw = await request.body()
    try:
        Webhook(settings.resend_webhook_secret).verify(raw, dict(request.headers))
        event = json.loads(raw.decode("utf-8"))
    except (WebhookVerificationError, ValueError, UnicodeDecodeError):
        raise Problem(401, "signature_invalid", "Invalid webhook signature.") from None
    if not isinstance(event, dict):
        return Response(status_code=204)
    kind = event.get("type")
    incoming = event.get("data") or {}
    if kind == "email.received" and incoming.get("email_id"):
        await asyncio.to_thread(outreach.receive, incoming["email_id"])
        return Response(status_code=204)
    state = {"email.delivered": "delivered", "email.bounced": "bounced", "email.failed": "failed"}.get(kind)
    if not state or not incoming.get("email_id"):
        return Response(status_code=204)
    with transaction(write=True) as db:
        job = db.execute(
            "SELECT case_id,payload FROM jobs WHERE kind='outbound_email' AND json_extract(payload,'$.providerId')=?",
            (incoming["email_id"],),
        ).fetchone()
        inserted = db.execute("INSERT OR IGNORE INTO email_delivery_events VALUES (?,?,?,?)",
                              (request.headers["svix-id"], incoming["email_id"], state, now().isoformat()))
        if job and inserted.rowcount:
            outreach.mark(db, job["case_id"], json.loads(job["payload"])["communicationId"], state, incoming["email_id"])
    return Response(status_code=204)


@app.get("/api/internal/voice/cases/{case_id}/contacts/{contact_id}", dependencies=[Depends(voice)])
def voice_contact(case_id: str, contact_id: str, orgId: str):
    with transaction() as db:
        row, _item = case_record(db, case_id, {"org": orgId, "role": "voice"})
        contact = db.execute("SELECT phone FROM cases_contacts WHERE org=? AND reservation=? AND id=?",
                             (orgId, row["reservation"], contact_id)).fetchone()
    if not contact or not contact["phone"]:
        raise Problem(404, "contact_unverified", "No verified phone for that contact.")
    return {"phone": contact["phone"]}


@app.post("/api/internal/voice/staff-chat", response_model=AgentChatResponse, dependencies=[Depends(voice)])
async def staff_voice_turn(body: StaffVoiceTurn, request: Request):
    try:
        claims = jwt.decode(body.grant, settings.voice_service_token, algorithms=["HS256"],
                            audience="arbio-staff-voice", options={"require": ["exp", "sub"]})
    except jwt.InvalidTokenError:
        raise Problem(403, "voice_session_expired", "Staff voice session expired.") from None
    with transaction() as db:
        user = db.execute("SELECT * FROM identities WHERE id=? AND role='staff'", (claims["sub"],)).fetchone()
    if user is None:
        raise Problem(403, "voice_identity", "Staff identity is unavailable.")
    chat = AgentChatRequest(
        scopeType=claims["scopeType"], scopeId=claims["scopeId"], message=body.message, history=body.history,
    )
    return await answer_staff_chat(chat, dict(user), stream_reply="application/x-ndjson" in request.headers.get("accept", ""))


class EvidenceQuery(c.Payload):
    orgId: str
    query: c.Text


class EvidenceResult(c.Payload):
    version: int
    evidence: list[c.Evidence]
    source: Literal["clickhouse", "case"]


@app.post("/api/internal/voice/cases/{case_id}/evidence", response_model=EvidenceResult, dependencies=[Depends(voice)])
def search_case_evidence(case_id: str, body: EvidenceQuery):
    import logging
    from .import_pack import REVISION
    from .knowledge import search

    caller = {"org": body.orgId, "role": "voice"}
    with transaction() as db:
        row, item = case_record(db, case_id, caller)
        records = db.execute(
            "SELECT id,data FROM source_records WHERE org=? AND kind IN ('units','properties')",
            (body.orgId,),
        ).fetchall()
        hierarchy = {data["pmsId"]: (record["id"], data.get("parent"))
                     for record in records if (data := json.loads(record["data"])).get("pmsId") is not None}
        scope = [row["unit"]]
        for start, parent in hierarchy.values():
            if start == row["unit"]:
                while parent in hierarchy:
                    scope_id, parent = hierarchy[parent]
                    if scope_id in scope:
                        break
                    scope.append(scope_id)
                break

    def fallback(view):
        return EvidenceResult(version=view["version"], evidence=view["evidence"][:5], source="case")

    if not all((settings.clickhouse_host, settings.google_api_key, settings.gemini_embedding_model)):
        return fallback(item)
    try:
        entries = search(body.orgId, REVISION, scope, body.query)
    except Exception as error:
        logging.getLogger(__name__).warning("Knowledge lookup unavailable (%s); using case evidence", type(error).__name__)
        return fallback(item)
    if not entries:
        return fallback(item)
    from datetime import UTC, datetime as dt_cls

    terms = re.findall(r"[^\W_]{3,}", body.query.lower())
    with transaction(write=True) as db:
        _, item = case_record(db, case_id, caller)
        results = []
        for source_id, scope_id, at, excerpt in entries:
            aware_at = (
                at.replace(tzinfo=UTC) if isinstance(at, dt_cls) and at.tzinfo is None
                else at.astimezone(UTC) if isinstance(at, dt_cls)
                else dt_cls.fromisoformat(str(at).replace("Z", "+00:00")).replace(tzinfo=UTC)
            )
            passage = relevant_passage(excerpt, terms)
            results.append(dict(
                evidenceId=f"knowledge-{source_id}-{digest(passage)[:12]}", sourceType="knowledge", sourceRecordId=source_id,
                scope="resource", scopeId=scope_id, effectiveAt=aware_at.isoformat(), excerpt=passage, visibility="staff",
            ))
        results = list({record["evidenceId"]: record for record in results}.values())
        present = {record["evidenceId"] for record in item["evidence"]}
        added = [record for record in results if record["evidenceId"] not in present]
        if added:
            item["evidence"].extend(added)
            save_case(db, item, "knowledge_retrieved")
        return EvidenceResult(version=item["version"], evidence=results, source="clickhouse")


class VoiceReport(c.GuestReport):
    orgId: str
    reservationId: str
    replyInCall: bool = False


@app.post("/api/internal/voice/cases", response_model=c.GuestCase, status_code=201, dependencies=[Depends(voice)])
def voice_report(body: VoiceReport):
    report = c.GuestReport(requestId=body.requestId, text=body.text, issueType=body.issueType)
    return create_report(report, {
        "id": f"voice:{body.orgId}:{body.reservationId}", "org": body.orgId, "reservation": body.reservationId,
    }, channel="phone" if body.replyInCall else None, reply_in_call=body.replyInCall)


@app.get("/api/internal/voice/staff/{staff_id}/phone", dependencies=[Depends(voice)])
def staff_phone(staff_id: str, orgId: str):
    with transaction() as db:
        entry = db.execute(
            """SELECT p.phone FROM staff_phones p JOIN identities i ON i.id=p.staff_id
               WHERE i.id=? AND i.org=? AND i.role='staff'""", (staff_id, orgId),
        ).fetchone()
    if not entry:
        raise Problem(404, "contact_unverified", "No verified phone for that staff member.")
    return {"phone": entry["phone"]}


class PhoneProgress(c.Payload):
    orgId: str
    requestId: c.Key
    status: Literal["ringing", "connected", "no_answer", "failed", "needs_review", "update_conveyed"]
    providerId: c.Key | None = None


@app.post("/api/internal/voice/jobs/{job_id}/progress", status_code=204, dependencies=[Depends(voice)])
def phone_progress(job_id: str, body: PhoneProgress):
    with transaction(write=True) as db:
        row = db.execute(
            """SELECT j.* FROM jobs j JOIN cases c ON c.id=j.case_id
               WHERE j.id=? AND j.kind='outbound_phone' AND c.org=?""", (job_id, body.orgId)
        ).fetchone()
        if not row:
            raise Problem(404, "job_missing", "Phone job not found.")

        def apply():
            if row["state"] not in {"claimed", "done"}:
                raise Problem(409, "job_state", "The phone job has not been claimed.")
            payload = json.loads(row["payload"])
            if body.providerId:
                previous = payload.get("providerId")
                if previous and previous != body.providerId:
                    raise Problem(409, "provider_conflict", "This job already has a different provider call.")
                payload["providerId"] = body.providerId
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (encode(payload), job_id))
            outreach.mark(db, row["case_id"], payload["communicationId"], body.status, body.providerId)
            return {}

        replay(db, f"voice:{body.orgId}", f"phone_progress:{job_id}", body, apply)
    return Response(status_code=204)


class CallerResolveRequest(c.Payload):
    callerPhone: str = ""


class RegisterLiveKitCallRequest(c.Payload):
    callId: c.Key
    livekitRoom: str
    orgId: str
    reservationId: str | None = None
    caseId: str | None = None
    mode: str = "autonomous"
    callerConsented: bool = True
    summary: str | None = None
    evidenceIds: list[str] | None = None


class SuggestCallRequest(c.Payload):
    orgId: str
    caseId: str
    question: c.Text
    segmentId: str | None = None


@app.post("/api/internal/voice/caller/resolve", dependencies=[Depends(voice)])
def resolve_voice_caller(body: CallerResolveRequest):
    matched = voice_service._match_verified_caller(body.callerPhone)
    if matched is None:
        with transaction() as db:
            row = db.execute("SELECT org FROM reservations LIMIT 1").fetchone()
        return {
            "matched": False,
            "orgId": row["org"] if row else "7f3c2a10-5b8e-4c61-9d2f-0a1b2c3d4e5f",
            "reservationId": None,
            "caseId": None,
            "unitId": None,
            "unitName": None,
            "facts": [],
        }
    org_id, reservation_id, case_id = matched
    with transaction() as db:
        res_row = db.execute(
            "SELECT unit, data FROM reservations WHERE id=? AND org=?",
            (reservation_id, org_id),
        ).fetchone()
        r_src = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='reservation' AND id=?",
            (org_id, reservation_id),
        ).fetchone()
        r_meta = json.loads(r_src["data"]) if r_src else (json.loads(res_row["data"]) if res_row else {})
        unit_id = res_row["unit"] if res_row else None
        unit_name = None
        facts: list[dict] = []
        if unit_id:
            urow = db.execute(
                "SELECT data FROM source_records WHERE org=? AND kind='units' AND id=?",
                (org_id, unit_id),
            ).fetchone()
            if urow:
                udata = json.loads(urow["data"])
                unit_name = udata.get("name") or udata.get("title") or unit_id
            erows = db.execute(
                "SELECT id, kind, effective_at, data FROM source_records WHERE org=? AND unit=? AND kind IN ('equipment','repair','smart_lock') ORDER BY effective_at DESC LIMIT 12",
                (org_id, unit_id),
            ).fetchall()
            for r in erows:
                d = json.loads(r["data"])
                summary = d.get("description") or d.get("name") or d.get("title") or d.get("model") or str(d)[:160]
                if r["kind"] == "repair" and d.get("status"):
                    summary = f"{summary} (status: {d['status']})"
                facts.append({
                    "evidenceId": f"{r['kind']}-{r['id']}",
                    "sourceType": r["kind"],
                    "effectiveAt": r["effective_at"],
                    "excerpt": str(summary)[:240],
                })
    return {
        "matched": True,
        "orgId": org_id,
        "reservationId": reservation_id,
        "caseId": case_id,
        "unitId": unit_id,
        "unitName": unit_name,
        "guestName": r_meta.get("guestName"),
        "listingName": r_meta.get("listing"),
        "arrivalDate": r_meta.get("arrivalDate"),
        "departureDate": r_meta.get("departureDate"),
        "facts": facts,
    }


@app.post("/api/internal/voice/calls/register", dependencies=[Depends(voice)])
def register_livekit_call(body: RegisterLiveKitCallRequest):
    with transaction(write=True) as db:
        record_call_consent(
            db,
            call_id=body.callId,
            case_id=body.caseId,
            org=body.orgId,
            actor=f"caller:{body.reservationId or 'unverified'}",
            purpose="voice_transcription",
            granted=body.callerConsented,
        )
    return voice_service.register_livekit_call(
        call_id=body.callId,
        livekit_room=body.livekitRoom,
        org_id=body.orgId,
        reservation_id=body.reservationId,
        case_id=body.caseId,
        mode=body.mode,
        caller_consented=body.callerConsented,
        summary=body.summary,
        evidence_ids=body.evidenceIds,
    )


@app.get("/api/internal/voice/calls/{call_id}/state", dependencies=[Depends(voice)])
def livekit_call_state(call_id: str):
    return voice_service.get_call_control_state(call_id)


@app.post("/api/internal/voice/calls/{call_id}/suggest", status_code=204, dependencies=[Depends(voice)])
async def livekit_call_suggest(call_id: str, body: SuggestCallRequest):
    await voice_service.trigger_live_suggestion(
        org_id=body.orgId,
        case_id=body.caseId,
        call_id=call_id,
        question=body.question,
        segment_id=body.segmentId,
    )
    return Response(status_code=204)


@app.post("/api/internal/voice/calls/{call_id}/cleanup", status_code=204, dependencies=[Depends(voice)])
async def livekit_call_cleanup(call_id: str):
    await voice_service.cleanup_livekit_call(call_id)
    return Response(status_code=204)

import asyncio
import hmac
import json
from collections import deque
from itertools import count
from threading import Lock
import secrets
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse

from . import contracts as c, outreach
from .intelligence import Channel, EventState, Urgency, classify_cluster, derive_case_title, synthesize_timeline_intelligence
from .situations import situation_router
from .store import (
    Problem, append_event, digest, encode, initialize, new_id, now, replay, settings, transaction,
)
from .voice.service import VoiceService

def phone_digest(code):
    return hmac.new(settings.voice_service_token.encode(), code.encode(), "sha256").hexdigest()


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
    try:
        yield
    finally:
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


def identity(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        raise Problem(401, "enrollment_required", "Open your enrollment link to sign in.")
    with transaction() as db:
        user = db.execute(
            """SELECT i.* FROM identities i JOIN credentials c ON i.id=c.identity
               WHERE c.digest=? AND c.kind='session' AND c.expires>?""",
            (digest(token), now().isoformat()),
        ).fetchone()
    if not user:
        raise Problem(401, "enrollment_required", "Open your enrollment link to sign in.")
    return dict(user)


def guest(user=Depends(identity)):
    if user["role"] != "guest":
        raise Problem(403, "role", "A guest session is required.")
    return user


def staff(user=Depends(identity)):
    if user["role"] != "staff":
        raise Problem(403, "role", "A staff session is required.")
    return user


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


def message(text, direction):
    return {"messageId": new_id(), "direction": direction, "text": text, "occurredAt": now().isoformat()}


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


def create_report(body, user):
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
                        version=1, nextUpdateAt=next_update, messages=[message(body.text, "inbound")],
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
            item["messages"].append(message(body.text, "inbound"))
            event_id = save_case(db, item, "guest_message", "guest")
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
    for row in rows[:limit]:
        snap = json.loads(row["snapshot"])
        title = derive_case_title(snap.get("workItems", []), snap.get("messages", []))
        texts = [m.get("text", "") for m in snap.get("messages", [])]
        work_kinds = [w.get("kind", "") for w in snap.get("workItems", [])]
        items.append(c.CaseQueueItem.model_validate({
            **{key: snap[key] for key in c.CaseSummary.model_fields},
            "playbookId": row["playbook"],
            "title": title,
            "cluster": classify_cluster(title, texts, work_kinds),
        }))
    return c.CasePage(items=items, nextCursor=str(cursor + limit) if len(rows) > limit else None)


@app.get("/api/ops/cases/{case_id}", response_model=c.OpsCase, response_model_exclude_none=False)
def get_ops_case(case_id: str, user=Depends(staff)):
    with transaction() as db:
        return case_record(db, case_id, user)[1]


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
                communication_id = new_id()
                purpose = "Guest update" if isinstance(body, c.SendUpdate) else data.purpose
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
            elif isinstance(body, c.UpdateWork):
                work = next((entry for entry in item["workItems"] if entry["workId"] == data.workId), None)
                if not work:
                    raise Problem(404, "work_missing", "Work item not found.")
                if not set(data.evidenceIds) <= {entry["evidenceId"] for entry in item["evidence"]}:
                    raise Problem(422, "evidence_invalid", "Select evidence linked to this case.")
                if data.dueAt.utcoffset() is None:
                    raise Problem(422, "due_at_invalid", "Supply a due time with a timezone.")
                work.update(status=data.status, ownerTeam=data.ownerTeam, dueAt=data.dueAt.isoformat())
                if item["status"] != "closed":
                    item["status"] = "waiting" if data.status == "waiting" else "open"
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
            """SELECT snapshot FROM cases WHERE org=? AND json_extract(snapshot,'$.ownerTeam')=?
               AND json_type(snapshot,'$.activeCall')='object'""", (user["org"], user["team"]),
        ).fetchall()
        unlinked = db.execute(
            "SELECT payload FROM unlinked_calls WHERE org=?", (user["org"],)
        ).fetchall()
    items = [c.CallState.model_validate(json.loads(row["snapshot"])["activeCall"]) for row in rows]
    items.extend(c.CallState.model_validate(json.loads(row["payload"])) for row in unlinked)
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
        if not call or call["callId"] != data.callId or call["mode"] != "staff_assist":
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
            if isinstance(event, c.TranscriptEvent) and call["mode"] != "staff_assist":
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


@app.post("/api/internal/voice/cases/{case_id}/reply", response_model=c.TurnReceipt, dependencies=[Depends(voice)])
def voice_reply(case_id: str, body: VoiceReply):
    with transaction(write=True) as db:
        _, item = case_record(db, case_id, {"org": body.orgId, "role": "voice"})

        def apply():
            if item["version"] != body.expectedVersion or item["replyOwner"] != "assistant" or item["status"] == "closed":
                raise Problem(409, "stale_case", "The assistant is no longer authorized to send this reply.")
            item["messages"].append(message(body.text, "outbound"))
            return dict(eventId=save_case(db, item, "assistant_reply", "guest"), caseId=case_id)

        return replay(db, f"voice:{body.orgId}", f"reply:{case_id}", body, apply)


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
    try:
        event = Webhook(settings.resend_webhook_secret).verify(await request.body(), dict(request.headers))
    except (WebhookVerificationError, ValueError):
        raise Problem(401, "signature_invalid", "Invalid webhook signature.") from None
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
    with transaction(write=True) as db:
        _, item = case_record(db, case_id, caller)
        results = [dict(
            evidenceId=f"knowledge-{source_id}", sourceType="knowledge", sourceRecordId=source_id,
            scope="resource", scopeId=scope_id, effectiveAt=at.isoformat(), excerpt=excerpt, visibility="staff",
        ) for source_id, scope_id, at, excerpt in entries]
        present = {record["evidenceId"] for record in item["evidence"]}
        added = [record for record in results if record["evidenceId"] not in present]
        if added:
            item["evidence"].extend(added)
            save_case(db, item, "knowledge_retrieved")
        return EvidenceResult(version=item["version"], evidence=results, source="clickhouse")


class VoiceReport(c.GuestReport):
    orgId: str
    reservationId: str


@app.post("/api/internal/voice/cases", response_model=c.GuestCase, status_code=201, dependencies=[Depends(voice)])
def voice_report(body: VoiceReport):
    report = c.GuestReport(requestId=body.requestId, text=body.text, issueType=body.issueType)
    return create_report(report, {
        "id": f"voice:{body.orgId}:{body.reservationId}", "org": body.orgId, "reservation": body.reservationId,
    })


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

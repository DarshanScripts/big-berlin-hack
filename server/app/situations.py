import asyncio
import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Request

from .contracts import Payload
from .intelligence import (
    Channel,
    Cluster,
    EventState,
    Urgency,
    classify_cluster,
    normalize_channel,
    score_priority_urgency,
    source_label,
    synthesize_timeline_intelligence,
)
from .store import Problem, append_event, encode, new_id, now, transaction


class SituationRow(Payload):
    id: str
    title: str
    cluster: Cluster
    units: list[str]
    snapshotAt: datetime
    liveCaseCount: int = 0
    urgencyScore: int = 50
    priorityScore: int = 50


class HistoryEvent(Payload):
    id: str
    kind: Literal["case", "message", "call", "transcript", "repair", "update", "suggestion", "reservation"]
    timestamp: datetime
    title: str
    detail: str
    channel: Channel | None = None
    sourceLabel: str | None = None
    state: EventState | None = None
    snap: str | None = None


class Situation(SituationRow):
    brief: str
    nextAction: str
    urgency: Urgency
    briefSource: Literal["llm", "derived"]
    liveCaseIds: list[str]
    events: list[HistoryEvent]


class FeedIngestRequest(Payload):
    kind: Literal["message", "repair", "equipment", "reservation", "cleaning"]
    unitId: str
    reservationId: str | None = None
    channel: str = "email"
    direction: Literal["inbound", "outbound"] = "inbound"
    title: str | None = None
    text: str
    effectiveAt: datetime | None = None


class FeedIngestResponse(Payload):
    recordId: str
    linkedCaseIds: list[str]


def _collect_live_case_events(db, org: str, reservations: list[str], unit_ids: list[str]):
    if not reservations and not unit_ids:
        return [], [], [], None
    rows = db.execute(
        """SELECT id, snapshot FROM cases
           WHERE org=? AND (
             reservation IN (SELECT value FROM json_each(?))
             OR unit IN (SELECT value FROM json_each(?))
           ) ORDER BY id""",
        (org, json.dumps(reservations), json.dumps(unit_ids)),
    ).fetchall()
    live_case_ids: list[str] = []
    live_events: list[dict] = []
    work_items: list[dict] = []
    active_call = None
    for row in rows:
        case_id = row["id"]
        live_case_ids.append(case_id)
        snap = json.loads(row["snapshot"])
        work_items.extend(snap.get("workItems", []))
        if snap.get("activeCall"):
            active_call = snap["activeCall"]
        for msg in snap.get("messages", []):
            is_in = msg.get("direction") in {"inbound", "guest"}
            live_events.append({
                "id": f"live-msg-{msg['messageId']}",
                "kind": "message",
                "timestamp": msg["occurredAt"],
                "title": "Guest message" if is_in else "Support reply",
                "detail": msg.get("text", ""),
                "channel": "chat",
                "sourceLabel": "Guest portal",
                "state": "assigned" if is_in else "completed",
            })
        for ev in snap.get("evidence", []):
            if ev.get("sourceType") in {"inbound_email", "technician_finding", "guest_confirmation"}:
                raw_ch = "email" if ev["sourceType"] == "inbound_email" else "update"
                live_events.append({
                    "id": f"live-ev-{ev['evidenceId']}",
                    "kind": "update",
                    "timestamp": ev["effectiveAt"],
                    "title": ev["sourceType"].replace("_", " ").title(),
                    "detail": ev.get("excerpt", ""),
                    "channel": normalize_channel(raw_ch, "update"),
                    "sourceLabel": source_label(raw_ch, "update"),
                    "state": "completed" if ev["sourceType"] == "guest_confirmation" else "critical" if ev["sourceType"] == "technician_finding" else "assigned",
                })
        for comm in snap.get("communications", []):
            ch = comm.get("channel", "web")
            status = comm.get("status", "")
            live_events.append({
                "id": f"live-comm-{comm['communicationId']}",
                "kind": "call" if ch == "phone" else "update",
                "timestamp": comm["updatedAt"],
                "title": comm.get("purpose", "Outreach"),
                "detail": f"{ch} · {status}",
                "channel": normalize_channel(ch, "call" if ch == "phone" else "update"),
                "sourceLabel": source_label(ch, "call" if ch == "phone" else "update"),
                "state": "critical" if status in {"bounced", "failed"} else "completed" if status in {"delivered", "sent", "received", "update_conveyed"} else "assigned",
            })
        call_rows = db.execute(
            "SELECT id, type, at, data FROM events WHERE case_id=? AND type IN ('transcript.segment','suggestion.updated','handoff.requested','call.state') ORDER BY seq",
            (case_id,),
        ).fetchall()
        for ev_row in call_rows:
            payload = json.loads(ev_row["data"])
            if ev_row["type"] == "transcript.segment" and payload.get("isFinal"):
                live_events.append({
                    "id": f"live-tr-{ev_row['id']}",
                    "kind": "transcript",
                    "timestamp": payload.get("occurredAt") or ev_row["at"],
                    "title": f"Call transcript · {payload.get('speaker', 'caller')}",
                    "detail": payload.get("text", ""),
                    "channel": "transcript",
                    "sourceLabel": "Call transcript",
                    "state": "assigned",
                })
            elif ev_row["type"] == "suggestion.updated":
                live_events.append({
                    "id": f"live-sug-{ev_row['id']}",
                    "kind": "suggestion",
                    "timestamp": payload.get("createdAt") or ev_row["at"],
                    "title": "AI copilot insight",
                    "detail": payload.get("summary", ""),
                    "channel": "suggestion",
                    "sourceLabel": "AI copilot",
                    "state": "assigned",
                })
    return live_case_ids, live_events, work_items, active_call


def _load_situation_bundle(org: str, situation_id: str):
    with transaction() as db:
        row = db.execute(
            "SELECT id,effective_at,data FROM source_records WHERE org=? AND kind='situation' AND id=?",
            (org, situation_id),
        ).fetchone()
        if not row:
            return None
        item = json.loads(row["data"])
        records = db.execute(
            """SELECT kind,id,effective_at,data FROM source_records
               WHERE org=? AND (
                 (kind='message' AND json_extract(data,'$.reservation') IN (SELECT value FROM json_each(?)))
                 OR (kind='repair' AND unit IN (SELECT value FROM json_each(?)))
                 OR (kind='reservation' AND id IN (SELECT value FROM json_each(?)))
                 OR (kind='conflict' AND unit IN (SELECT value FROM json_each(?)))
                 OR (kind='smart_lock' AND unit IN (SELECT value FROM json_each(?)))
                 OR (kind='email' AND EXISTS (
                       SELECT 1 FROM json_each(json_extract(data,'$.unitIds')) e
                       WHERE e.value IN (SELECT value FROM json_each(?))
                 ))
               ) ORDER BY effective_at,id""",
            (org, json.dumps(item["reservations"]), json.dumps(item["unitIds"]),
             json.dumps(item["reservations"]), json.dumps(item["unitIds"]),
             json.dumps(item["unitIds"]), json.dumps(item["unitIds"])),
        ).fetchall()
        equipment_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='equipment' AND unit IN (SELECT value FROM json_each(?))",
            (org, json.dumps(item["unitIds"])),
        ).fetchall()
        live_case_ids, live_events, work_items, active_call = _collect_live_case_events(
            db, org, item["reservations"], item["unitIds"]
        )
    equipment = [json.loads(r["data"]) for r in equipment_rows]
    raw_events: list[dict] = []
    for record in records:
        data = json.loads(record["data"])
        rkind = record["kind"]
        if rkind == "message":
            raw_channel = data.get("channel") or "chat"
            title = "Guest message" if data["direction"] == "inbound" else "Support reply"
            detail = data.get("text") or "Recorded conversation activity"
            channel = normalize_channel(raw_channel, "message")
            s_label = source_label(raw_channel, "message")
            raw_events.append({
                "id": record["id"], "kind": "message", "timestamp": record["effective_at"],
                "title": title, "detail": detail, "channel": channel, "sourceLabel": s_label,
            })
        elif rkind == "email":
            subj = data.get("subject") or "Operations email"
            sender = data.get("fromName") or "External sender"
            body = data.get("body") or ""
            is_unread = not data.get("read", False)
            raw_events.append({
                "id": f"email-{record['id']}",
                "kind": "message",
                "timestamp": record["effective_at"],
                "title": f"{'UNREAD ' if is_unread else ''}Gmail: {subj}",
                "detail": f"From: {sender}\n\n{body}",
                "channel": "gmail",
                "sourceLabel": "Gmail",
                "state": "critical" if is_unread else "assigned",
            })
        elif rkind == "reservation":
            title = "Reservation created"
            detail = " · ".join(filter(None, [data.get("listing"), data.get("channel"), data.get("guestName")]))
            raw_events.append({
                "id": record["id"], "kind": "reservation", "timestamp": record["effective_at"],
                "title": title, "detail": detail, "channel": "reservation",
                "sourceLabel": data.get("channel") or "Reservation",
            })
        elif rkind == "conflict":
            raw_events.append({
                "id": record["id"], "kind": "reservation", "timestamp": record["effective_at"],
                "title": "Double booking overlap",
                "detail": data.get("summary") or "Overlapping paid reservations detected.",
                "channel": "reservation", "sourceLabel": "Booking conflict", "state": "critical",
            })
        elif rkind == "smart_lock":
            bat = data.get("batteryLevel")
            if bat is not None and bat <= 15:
                raw_events.append({
                    "id": f"lock-{record['id']}", "kind": "repair", "timestamp": record["effective_at"],
                    "title": f"Smart lock battery low ({bat}%)",
                    "detail": f"{data.get('name', 'Smart lock')} ({data.get('provider')}) reported {bat}% battery ({data.get('lockState')}).",
                    "channel": "update", "sourceLabel": "Smart lock", "state": "critical",
                })
        else:
            title = data.get("name") or "Maintenance ticket"
            is_open = data.get("status") == "not_started"
            parts = [data.get("statusName") or ("Open maintenance job" if is_open else "Finished maintenance job")]
            if data.get("notes"):
                parts.append(data["notes"])
            raw_events.append({
                "id": record["id"], "kind": "repair", "timestamp": record["effective_at"],
                "title": title, "detail": " — ".join(parts),
                "channel": "repair", "sourceLabel": "Maintenance",
                "state": "critical" if is_open else "completed",
            })
    raw_events.extend(live_events)
    raw_events.sort(key=lambda ev: str(ev["timestamp"]))
    return row, item, raw_events, equipment, live_case_ids, work_items, active_call


async def warm_all_apartments():
    with transaction() as db:
        rows = db.execute("SELECT org, id FROM source_records WHERE kind='situation' ORDER BY id").fetchall()
    sem = asyncio.Semaphore(4)

    async def warm_one(org: str, sid: str):
        async with sem:
            bundle = _load_situation_bundle(org, sid)
            if not bundle:
                return
            _row, item, raw_events, equipment, _live_ids, work_items, active_call = bundle
            await asyncio.to_thread(
                synthesize_timeline_intelligence,
                scope_key=f"situation:{org}:{sid}",
                title=item["title"],
                events=raw_events,
                work_items=work_items,
                equipment=equipment,
                active_call=active_call,
                allow_llm=True,
            )

    if rows:
        await asyncio.gather(*(warm_one(r["org"], r["id"]) for r in rows), return_exceptions=True)


def situation_router(staff, same_origin):
    router = APIRouter(prefix="/api/ops", tags=["Staff workspace"])

    @router.get("/situations", response_model=list[SituationRow])
    def list_situations(user=Depends(staff)):
        with transaction() as db:
            rows = db.execute(
                "SELECT id,effective_at,data FROM source_records WHERE org=? AND kind='situation' ORDER BY id",
                (user["org"],),
            ).fetchall()
            case_rows = db.execute("SELECT reservation, unit FROM cases WHERE org=?", (user["org"],)).fetchall()
            signal_rows = db.execute(
                "SELECT kind, unit, data FROM source_records WHERE org=? AND kind IN ('email','smart_lock','conflict','equipment','repair')",
                (user["org"],),
            ).fetchall()
        signals_by_unit: dict[str, list[str]] = {}
        for sr in signal_rows:
            d = json.loads(sr["data"])
            if sr["kind"] == "email" and not d.get("read", False):
                for uid in d.get("unitIds") or []:
                    signals_by_unit.setdefault(uid, []).append(f"urgent unread email {d.get('subject', '')}")
            elif sr["kind"] == "smart_lock" and d.get("batteryLevel") is not None and d["batteryLevel"] <= 15 and sr["unit"]:
                signals_by_unit.setdefault(sr["unit"], []).append("urgent lock battery critical")
            elif sr["kind"] == "conflict" and sr["unit"]:
                signals_by_unit.setdefault(sr["unit"], []).append("urgent double book overlap")
            elif sr["kind"] == "equipment" and d.get("status") == "out_of_order" and sr["unit"]:
                signals_by_unit.setdefault(sr["unit"], []).append(f"broken {d.get('name', 'equipment')}")
            elif sr["kind"] == "repair" and d.get("status") == "not_started" and sr["unit"]:
                signals_by_unit.setdefault(sr["unit"], []).append(f"still needed {d.get('name', 'repair')}")
        active_res = {r["reservation"] for r in case_rows}
        active_units = {r["unit"] for r in case_rows}
        result: list[SituationRow] = []
        for row in rows:
            item = json.loads(row["data"])
            live_count = sum(
                1 for r in case_rows
                if r["reservation"] in set(item.get("reservations", [])) or r["unit"] in set(item.get("unitIds", []))
            ) if (active_res or active_units) else 0
            unit_signals = [sig for uid in item.get("unitIds", []) for sig in signals_by_unit.get(uid, [])]
            result.append(summary(row, item, live_count, unit_signals))
        return result

    @router.get("/situations/{situation_id}", response_model=Situation)
    async def get_situation(situation_id: str, user=Depends(staff)):
        bundle = _load_situation_bundle(user["org"], situation_id)
        if not bundle:
            raise Problem(404, "situation_missing", "Scenario not found.")
        row, item, raw_events, equipment, live_case_ids, work_items, active_call = bundle

        intel = await asyncio.to_thread(
            synthesize_timeline_intelligence,
            scope_key=f"situation:{user['org']}:{situation_id}",
            title=item["title"],
            events=raw_events,
            work_items=work_items,
            equipment=equipment,
            active_call=active_call,
            allow_llm=True,
        )

        intel_events = intel.get("events", {})
        events = [
            HistoryEvent(
                id=ev["id"],
                kind=ev["kind"],
                timestamp=ev["timestamp"],
                title=ev["title"],
                detail=ev["detail"],
                channel=intel_events.get(ev["id"], {}).get("channel") or ev.get("channel"),
                sourceLabel=ev.get("sourceLabel"),
                state=intel_events.get(ev["id"], {}).get("state") or ev.get("state"),
                snap=intel_events.get(ev["id"], {}).get("snap"),
            )
            for ev in raw_events
        ]

        base = summary(row, item, len(live_case_ids))
        return Situation(
            **base.model_dump(),
            brief=intel["brief"],
            nextAction=intel["nextAction"],
            urgency=intel["urgency"],
            briefSource=intel["source"],
            liveCaseIds=live_case_ids,
            events=events,
        )

    @router.post("/feeds/ingest", response_model=FeedIngestResponse, status_code=201)
    def ingest_live_feed(body: FeedIngestRequest, request: Request, user=Depends(staff)):
        same_origin(request)
        record_id = f"feed-{new_id()[:12]}"
        effective_at = (body.effectiveAt or now()).isoformat()
        linked_cases: list[str] = []
        with transaction(write=True) as db:
            if body.kind == "message":
                data = {
                    "reservation": body.reservationId or "",
                    "direction": body.direction,
                    "channel": body.channel,
                    "text": body.text,
                }
            elif body.kind == "repair":
                data = {"name": body.title or body.text[:80], "department": "maintenance", "statusName": body.text}
            elif body.kind == "equipment":
                data = {"name": body.title or "Equipment update", "description": body.text}
            elif body.kind == "reservation":
                data = {"listing": body.title or body.unitId, "channel": body.channel}
            else:
                data = {"name": body.title or "Cleaning update", "department": "housekeeping", "statusName": body.text}
            db.execute(
                "INSERT INTO source_records VALUES (?,?,?,?,?,?)",
                (user["org"], body.kind, record_id, body.unitId, effective_at, encode(data)),
            )
            matching_cases = db.execute(
                "SELECT id, snapshot FROM cases WHERE org=? AND (unit=? OR (? IS NOT NULL AND reservation=?))",
                (user["org"], body.unitId, body.reservationId, body.reservationId),
            ).fetchall()
            for crow in matching_cases:
                snap = json.loads(crow["snapshot"])
                if snap.get("status") == "closed":
                    continue
                if body.kind == "message" and body.channel.lower() in {"email", "gmail"}:
                    snap["evidence"].append({
                        "evidenceId": f"ev-{record_id}",
                        "sourceType": "inbound_email",
                        "sourceRecordId": record_id,
                        "scope": "unit",
                        "scopeId": body.unitId,
                        "effectiveAt": effective_at,
                        "excerpt": body.text,
                        "visibility": "staff",
                    })
                    snap["communications"].append({
                        "communicationId": f"comm-{record_id}",
                        "channel": "email",
                        "purpose": body.title or "Inbound Gmail",
                        "status": "received",
                        "updatedAt": effective_at,
                    })
                elif body.kind == "message":
                    snap["messages"].append({
                        "messageId": record_id,
                        "direction": body.direction,
                        "text": body.text,
                        "occurredAt": effective_at,
                    })
                else:
                    snap["evidence"].append({
                        "evidenceId": f"ev-{record_id}",
                        "sourceType": body.kind,
                        "sourceRecordId": record_id,
                        "scope": "unit",
                        "scopeId": body.unitId,
                        "effectiveAt": effective_at,
                        "excerpt": body.text,
                        "visibility": "staff",
                    })
                snap["version"] += 1
                db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(snap), crow["id"]))
                append_event(db, crow["id"], "case.updated", {"reason": "live_feed", "version": snap["version"]})
                linked_cases.append(crow["id"])
        return FeedIngestResponse(recordId=record_id, linkedCaseIds=linked_cases)

    return router


def summary(row, item, live_case_count: int = 0, extra_signals: list[str] | None = None):
    cluster = item.get("cluster") or classify_cluster(item["title"])
    urgency_score, priority_score = score_priority_urgency(
        title=item["title"],
        cluster=cluster,
        texts=(item.get("units") or []) + (extra_signals or []),
        status="open",
        overdue=live_case_count > 0,
    )
    return SituationRow(
        id=row["id"],
        title=item["title"],
        cluster=cluster,
        units=item["units"],
        snapshotAt=row["effective_at"],
        liveCaseCount=live_case_count,
        urgencyScore=urgency_score,
        priorityScore=priority_score,
    )

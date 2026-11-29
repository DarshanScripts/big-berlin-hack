import asyncio
import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Request

from .contracts import Payload
from .outreach import include_outbound_email_text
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
    urgentCount: int = 0
    ongoingCount: int = 0


class RelatedSituation(Payload):
    id: str
    title: str
    cluster: Cluster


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
    situationId: str | None = None
    situationTitle: str | None = None


class Situation(SituationRow):
    brief: str
    nextAction: str
    urgency: Urgency
    briefSource: Literal["llm", "derived"]
    liveCaseIds: list[str]
    unitIds: list[str] = []
    relatedSituations: list[RelatedSituation] = []
    events: list[HistoryEvent]


class PortfolioSituationSummary(Payload):
    id: str
    title: str
    cluster: Cluster
    urgencyScore: int
    priorityScore: int
    urgentCount: int
    ongoingCount: int
    brief: str
    nextAction: str


class PortfolioLockInfo(Payload):
    name: str
    batteryLevel: int | None = None
    lockState: str | None = None
    critical: bool = False


class PortfolioEmailAlert(Payload):
    id: str
    subject: str
    fromName: str
    shared: bool = False


class PortfolioUnit(Payload):
    unitId: str
    unitName: str
    aptCode: str
    city: str
    propertyName: str
    buildingWing: str
    address: str = ""
    floorLocation: str = ""
    maxOccupancy: int | None = None
    maxPetsAllowed: int | None = None
    propertyNotes: str = ""
    buildingNotes: str = ""
    unitNotes: str = ""
    urgencyScore: int = 50
    priorityScore: int = 50
    urgentCount: int = 0
    ongoingCount: int = 0
    liveCaseCount: int = 0
    lock: PortfolioLockInfo | None = None
    unreadEmails: list[PortfolioEmailAlert] = []
    conflicts: list[str] = []
    equipmentCount: int = 0
    situations: list[PortfolioSituationSummary] = []


class PortfolioBuilding(Payload):
    buildingId: str
    propertyName: str
    address: str
    shortAddress: str
    city: str
    district: str
    lat: float
    lng: float
    urgencyScore: int = 50
    priorityScore: int = 50
    urgentCount: int = 0
    ongoingCount: int = 0
    unitIds: list[str] = []
    unitCount: int = 0
    criticalLockCount: int = 0
    conflictCount: int = 0
    unreadEmailCount: int = 0
    ownerNotes: str = ""


class PortfolioSharedLink(Payload):
    id: str
    fromUnitId: str
    toUnitId: str
    label: str
    kind: Literal["email", "building"] = "email"


class PortfolioResponse(Payload):
    units: list[PortfolioUnit]
    sharedLinks: list[PortfolioSharedLink]
    buildings: list[PortfolioBuilding] = []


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


def _collect_live_case_events(db, org: str, reservations: list[str], unit_ids: list[str], team: str | None):
    if not reservations and not unit_ids:
        return [], [], [], None
    rows = db.execute(
        """SELECT id, snapshot FROM cases
           WHERE org=? AND (? IS NULL OR json_extract(snapshot,'$.ownerTeam')=?) AND (
             reservation IN (SELECT value FROM json_each(?))
             OR unit IN (SELECT value FROM json_each(?))
           ) ORDER BY id""",
        (org, team, team, json.dumps(reservations), json.dumps(unit_ids)),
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
            channel = msg.get("channel")
            kind = "transcript" if channel == "phone" else "message"
            title = ("Caller" if is_in else "Voice agent") if channel == "phone" else (
                ("Email received" if is_in else "Email sent") if channel == "email" else
                ("Guest message" if is_in else "Support reply")
            )
            live_events.append({
                "id": f"live-msg-{msg['messageId']}",
                "kind": kind,
                "timestamp": msg["occurredAt"],
                "title": title,
                "detail": msg.get("text", ""),
                "channel": normalize_channel("transcript" if channel == "phone" else channel, kind),
                "sourceLabel": "Guest portal" if not channel else source_label(channel, kind),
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
        include_outbound_email_text(db, snap)
        for comm in snap.get("communications", []):
            ch = comm.get("channel", "web")
            status = comm.get("status", "")
            email_body = comm.get("text")
            live_events.append({
                "id": f"live-comm-{comm['communicationId']}",
                "kind": "call" if ch == "phone" else "update",
                "timestamp": comm.get("sentAt") or comm["updatedAt"],
                "title": comm.get("purpose", "Outreach"),
                "detail": f"{ch} · {status}" + (f"\n\n{email_body}" if email_body else ""),
                "channel": normalize_channel(ch, "call" if ch == "phone" else "update"),
                "sourceLabel": source_label(ch, "call" if ch == "phone" else "update"),
                "state": "critical" if status in {"bounced", "failed"} else "completed" if status in {"delivered", "sent", "received", "update_conveyed"} else "assigned",
            })
        activity = db.execute(
            "SELECT id, type, at, data FROM events WHERE case_id=? AND type IN ('work.changed','handoff.requested','call.state','transcript.segment') ORDER BY seq",
            (case_id,),
        ).fetchall()
        for event in activity:
            payload = json.loads(event["data"])
            if event["type"] == "transcript.segment":
                if not payload.get("isFinal") or not payload.get("text"):
                    continue
                live_events.append({
                    "id": f"live-transcript-{event['id']}",
                    "kind": "transcript",
                    "timestamp": payload.get("occurredAt") or event["at"],
                    "title": {"caller": "Caller", "staff": "Staff", "assistant": "Voice agent"}.get(
                        payload.get("speaker"), "Call transcript"),
                    "detail": payload["text"],
                    "channel": "transcript",
                    "sourceLabel": "Call transcript",
                    "state": "completed",
                })
            elif event["type"] == "work.changed":
                operation = payload["operation"]
                live_events.append({
                    "id": f"live-work-{event['id']}",
                    "kind": "repair",
                    "timestamp": event["at"],
                    "title": f"Ticket {operation}: {payload['kind']}",
                    "detail": payload["reason"] if operation == "deleted" else
                        f"{payload['status']} · {payload['ownerTeam']} · ETA {payload['dueAt']}",
                    "channel": "repair",
                    "sourceLabel": "Staff workspace",
                    "state": "completed" if operation == "deleted" or payload["status"] == "done" else "assigned",
                })
            else:
                state = payload.get("state")
                mode = payload.get("mode") or "active"
                label = "Handoff requested" if event["type"] == "handoff.requested" else f"Call {(state or mode).replace('_', ' ')}"
                live_events.append({
                    "id": f"live-call-{event['id']}",
                    "kind": "call",
                    "timestamp": event["at"],
                    "title": label,
                    "detail": label,
                    "channel": "call",
                    "sourceLabel": "Voice support",
                    "state": "critical" if state in {"failed", "callback"} else "completed" if state == "ended" else "assigned",
                })
    return live_case_ids, live_events, work_items, active_call


def _load_situation_detail(org: str, situation_id: str, team: str | None = None, include_unit_siblings: bool = False):
    with transaction() as db:
        row = db.execute(
            "SELECT id,effective_at,data FROM source_records WHERE org=? AND kind='situation' AND id=?",
            (org, situation_id),
        ).fetchone()
        if not row:
            return None
        item = json.loads(row["data"])
        target_unit_ids = set(item.get("unitIds") or [])
        all_sit_rows = db.execute(
            "SELECT id,effective_at,data FROM source_records WHERE org=? AND kind='situation' ORDER BY id",
            (org,),
        ).fetchall()
        sibling_entries: list[tuple] = []
        related_situations: list[RelatedSituation] = []
        res_to_sit: dict[str, tuple[str, str]] = {}
        for srow in all_sit_rows:
            sdata = json.loads(srow["data"])
            sunits = set(sdata.get("unitIds") or [])
            if srow["id"] == situation_id or (target_unit_ids and (target_unit_ids & sunits)):
                sibling_entries.append((srow, sdata))
                related_situations.append(RelatedSituation(
                    id=srow["id"],
                    title=sdata["title"],
                    cluster=sdata.get("cluster") or classify_cluster(sdata["title"]),
                ))
                for rid in sdata.get("reservations") or []:
                    res_to_sit.setdefault(rid, (srow["id"], sdata["title"]))

        if include_unit_siblings and sibling_entries:
            reservations = list(dict.fromkeys(
                rid for _srow, sdata in sibling_entries for rid in (sdata.get("reservations") or [])
            ))
            unit_ids = list(dict.fromkeys(
                uid for _srow, sdata in sibling_entries for uid in (sdata.get("unitIds") or [])
            ))
            merged_snapshot = max(srow["effective_at"] for srow, _sdata in sibling_entries)
        else:
            reservations = list(item["reservations"])
            unit_ids = list(item["unitIds"])
            merged_snapshot = row["effective_at"]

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
            (org, json.dumps(reservations), json.dumps(unit_ids),
             json.dumps(reservations), json.dumps(unit_ids),
             json.dumps(unit_ids), json.dumps(unit_ids)),
        ).fetchall()
        equipment_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='equipment' AND unit IN (SELECT value FROM json_each(?))",
            (org, json.dumps(unit_ids)),
        ).fetchall()
        live_case_ids, live_events, work_items, active_call = _collect_live_case_events(
            db, org, reservations, unit_ids, team
        )
    equipment = [json.loads(r["data"]) for r in equipment_rows]
    raw_events: list[dict] = []
    seen_event_ids: set[str] = set()
    for record in records:
        data = json.loads(record["data"])
        rkind = record["kind"]
        if rkind == "message":
            ev_id = record["id"]
            if ev_id in seen_event_ids:
                continue
            seen_event_ids.add(ev_id)
            raw_channel = data.get("channel") or "chat"
            title = "Guest message" if data["direction"] == "inbound" else "Support reply"
            detail = data.get("text") or "Recorded conversation activity"
            channel = normalize_channel(raw_channel, "message")
            s_label = source_label(raw_channel, "message")
            sid_tag, stitle_tag = res_to_sit.get(data.get("reservation") or "", (situation_id, item["title"]))
            raw_events.append({
                "id": ev_id, "kind": "message", "timestamp": record["effective_at"],
                "title": title, "detail": detail, "channel": channel, "sourceLabel": s_label,
                "situationId": sid_tag, "situationTitle": stitle_tag,
            })
        elif rkind == "email":
            ev_id = f"email-{record['id']}"
            if ev_id in seen_event_ids:
                continue
            seen_event_ids.add(ev_id)
            subj = data.get("subject") or "Operations email"
            sender = data.get("fromName") or "External sender"
            body = data.get("body") or ""
            is_unread = not data.get("read", False)
            raw_events.append({
                "id": ev_id,
                "kind": "message",
                "timestamp": record["effective_at"],
                "title": f"{'UNREAD ' if is_unread else ''}Gmail: {subj}",
                "detail": f"From: {sender}\n\n{body}",
                "channel": "gmail",
                "sourceLabel": "Gmail",
                "state": "critical" if is_unread else "assigned",
            })
        elif rkind == "reservation":
            ev_id = record["id"]
            if ev_id in seen_event_ids:
                continue
            seen_event_ids.add(ev_id)
            title = "Reservation created"
            detail = " · ".join(filter(None, [data.get("listing"), data.get("channel"), data.get("guestName")]))
            sid_tag, stitle_tag = res_to_sit.get(ev_id, (situation_id, item["title"]))
            raw_events.append({
                "id": ev_id, "kind": "reservation", "timestamp": record["effective_at"],
                "title": title, "detail": detail, "channel": "reservation",
                "sourceLabel": data.get("channel") or "Reservation",
                "situationId": sid_tag, "situationTitle": stitle_tag,
            })
        elif rkind == "conflict":
            ev_id = record["id"]
            if ev_id in seen_event_ids:
                continue
            seen_event_ids.add(ev_id)
            raw_events.append({
                "id": ev_id, "kind": "reservation", "timestamp": record["effective_at"],
                "title": "Double booking overlap",
                "detail": data.get("summary") or "Overlapping paid reservations detected.",
                "channel": "reservation", "sourceLabel": "Booking conflict", "state": "critical",
            })
        elif rkind == "smart_lock":
            ev_id = f"lock-{record['id']}"
            if ev_id in seen_event_ids:
                continue
            bat = data.get("batteryLevel")
            if bat is not None and bat <= 15:
                seen_event_ids.add(ev_id)
                raw_events.append({
                    "id": ev_id, "kind": "repair", "timestamp": record["effective_at"],
                    "title": f"Smart lock battery low ({bat}%)",
                    "detail": f"{data.get('name', 'Smart lock')} ({data.get('provider')}) reported {bat}% battery ({data.get('lockState')}).",
                    "channel": "update", "sourceLabel": "Smart lock", "state": "critical",
                })
        else:
            ev_id = record["id"]
            if ev_id in seen_event_ids:
                continue
            seen_event_ids.add(ev_id)
            title = data.get("name") or "Maintenance ticket"
            is_open = data.get("status") == "not_started"
            parts = [data.get("statusName") or ("Open maintenance job" if is_open else "Finished maintenance job")]
            if data.get("notes"):
                parts.append(data["notes"])
            raw_events.append({
                "id": ev_id, "kind": "repair", "timestamp": record["effective_at"],
                "title": title, "detail": " — ".join(parts),
                "channel": "repair", "sourceLabel": "Maintenance",
                "state": "critical" if is_open else "completed",
            })
    for lev in live_events:
        if lev["id"] not in seen_event_ids:
            seen_event_ids.add(lev["id"])
            raw_events.append(lev)
    raw_events.sort(key=lambda ev: datetime.fromisoformat(str(ev["timestamp"])).timestamp())
    return row, item, raw_events, equipment, live_case_ids, work_items, active_call, related_situations, merged_snapshot


def _load_situation_bundle(org: str, situation_id: str, team: str | None = None):
    detail = _load_situation_detail(org, situation_id, team, include_unit_siblings=False)
    if not detail:
        return None
    return detail[:7]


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

    @router.get("/portfolio", response_model=PortfolioResponse)
    def get_portfolio(user=Depends(staff)):
        with transaction() as db:
            prop_rows = db.execute(
                "SELECT id, data FROM source_records WHERE org=? AND kind='properties'",
                (user["org"],),
            ).fetchall()
            unit_rows = db.execute(
                "SELECT id, data FROM source_records WHERE org=? AND kind='units' ORDER BY id",
                (user["org"],),
            ).fetchall()
            sit_rows = db.execute(
                "SELECT id, effective_at, data FROM source_records WHERE org=? AND kind='situation' ORDER BY id",
                (user["org"],),
            ).fetchall()
            lock_rows = db.execute(
                "SELECT id, unit, data FROM source_records WHERE org=? AND kind='smart_lock'",
                (user["org"],),
            ).fetchall()
            email_rows = db.execute(
                "SELECT id, unit, data FROM source_records WHERE org=? AND kind='email'",
                (user["org"],),
            ).fetchall()
            conflict_rows = db.execute(
                "SELECT id, unit, data FROM source_records WHERE org=? AND kind='conflict'",
                (user["org"],),
            ).fetchall()
            equip_rows = db.execute(
                "SELECT unit, COUNT(*) AS c FROM source_records WHERE org=? AND kind='equipment' GROUP BY unit",
                (user["org"],),
            ).fetchall()
            msg_rows = db.execute(
                "SELECT unit, data FROM source_records WHERE org=? AND kind='message' AND unit IS NOT NULL",
                (user["org"],),
            ).fetchall()
            case_rows = db.execute(
                "SELECT reservation, unit FROM cases WHERE org=?",
                (user["org"],),
            ).fetchall()

        address_by_unit: dict[str, tuple[str, str]] = {}
        for mr in msg_rows:
            uid = str(mr["unit"] or "")
            if not uid or uid in address_by_unit:
                continue
            txt = str(json.loads(mr["data"]).get("text") or "")
            marker = "Address:"
            idx = txt.find(marker)
            if idx != -1:
                line = txt[idx + len(marker):].splitlines()[0].strip()
                clean_line = line.replace(", [number] ", ", ").replace("[number] ", "")
                parts = [p.strip() for p in clean_line.split(".", 1)]
                street_part = parts[0].strip()
                floor_part = parts[1].strip().rstrip(".") if len(parts) > 1 else ""
                address_by_unit[uid] = (street_part, floor_part)

        props_by_pms: dict[str, dict] = {}
        for pr in prop_rows:
            d = json.loads(pr["data"])
            if d.get("pmsId"):
                props_by_pms[str(d["pmsId"])] = d

        locks_by_unit: dict[str, PortfolioLockInfo] = {}
        for lr in lock_rows:
            if not lr["unit"]:
                continue
            d = json.loads(lr["data"])
            bat = d.get("batteryLevel")
            locks_by_unit[lr["unit"]] = PortfolioLockInfo(
                name=d.get("name") or "Smart lock",
                batteryLevel=bat,
                lockState=d.get("lockState"),
                critical=bat is not None and bat <= 15,
            )

        emails_by_unit: dict[str, list[PortfolioEmailAlert]] = {}
        shared_links: list[PortfolioSharedLink] = []
        for er in email_rows:
            d = json.loads(er["data"])
            if d.get("read", False):
                continue
            uids = [str(u) for u in (d.get("unitIds") or []) if u]
            if not uids and er["unit"]:
                uids = [str(er["unit"])]
            is_shared = len(uids) > 1
            alert = PortfolioEmailAlert(
                id=er["id"],
                subject=d.get("subject") or "Unread operations email",
                fromName=d.get("fromName") or "External sender",
                shared=is_shared,
            )
            for uid in uids:
                emails_by_unit.setdefault(uid, []).append(alert)
            if is_shared:
                subj = alert.subject.replace("WG:", "").strip()
                short_label = (
                    "Vorderhaus · Heating maintenance"
                    if "heizung" in subj.lower()
                    else "Am Kanalbogen 7 · New entry code"
                    if "türcode" in subj.lower()
                    else subj[:34]
                )
                for idx in range(len(uids) - 1):
                    shared_links.append(PortfolioSharedLink(
                        id=f"email-{er['id']}-{idx}",
                        fromUnitId=uids[idx],
                        toUnitId=uids[idx + 1],
                        label=short_label,
                        kind="email",
                    ))

        conflicts_by_unit: dict[str, list[str]] = {}
        for cr in conflict_rows:
            if not cr["unit"]:
                continue
            d = json.loads(cr["data"])
            conflicts_by_unit.setdefault(cr["unit"], []).append(
                d.get("summary") or "Overlapping paid reservations detected."
            )

        equip_by_unit = {str(r["unit"]): int(r["c"]) for r in equip_rows if r["unit"]}

        sits_by_unit: dict[str, list[PortfolioSituationSummary]] = {}
        live_cases_by_unit: dict[str, int] = {}
        for cr in case_rows:
            if cr["unit"]:
                live_cases_by_unit[cr["unit"]] = live_cases_by_unit.get(cr["unit"], 0) + 1

        for sr in sit_rows:
            item = json.loads(sr["data"])
            bundle = _load_situation_bundle(user["org"], sr["id"])
            urg_c, ong_c = 0, 0
            brief = item["title"]
            next_action = "Inspect timeline and respond."
            live_c = 0
            if bundle:
                _, _, raw_events, equipment, live_case_ids, work_items, active_call = bundle
                live_c = len(live_case_ids)
                intel = synthesize_timeline_intelligence(
                    scope_key=f"situation:{user['org']}:{sr['id']}",
                    title=item["title"],
                    events=raw_events,
                    work_items=work_items,
                    equipment=equipment,
                    active_call=active_call,
                    allow_llm=False,
                )
                brief = intel.get("brief") or brief
                next_action = intel.get("nextAction") or next_action
                ie = intel.get("events", {})
                for ev in raw_events:
                    st = ie.get(ev["id"], {}).get("state") or ev.get("state") or "completed"
                    if st == "critical":
                        urg_c += 1
                    elif st == "assigned":
                        ong_c += 1
            extra_sigs = []
            for uid in item.get("unitIds") or []:
                for em in emails_by_unit.get(uid, []):
                    extra_sigs.append(f"urgent unread email {em.subject}")
                if locks_by_unit.get(uid) and locks_by_unit[uid].critical:
                    extra_sigs.append("urgent lock battery critical")
                if conflicts_by_unit.get(uid):
                    extra_sigs.append("urgent double book overlap")
            row_sum = summary(sr, item, live_c, extra_sigs, urg_c, ong_c)
            sit_card = PortfolioSituationSummary(
                id=row_sum.id,
                title=row_sum.title,
                cluster=row_sum.cluster,
                urgencyScore=row_sum.urgencyScore,
                priorityScore=row_sum.priorityScore,
                urgentCount=urg_c,
                ongoingCount=ong_c,
                brief=brief,
                nextAction=next_action,
            )
            for uid in item.get("unitIds") or []:
                sits_by_unit.setdefault(str(uid), []).append(sit_card)

        portfolio_units: list[PortfolioUnit] = []
        for ur in unit_rows:
            uid = str(ur["id"])
            ud = json.loads(ur["data"])
            unit_name = str(ud.get("name") or uid)
            bld_pms = str(ud.get("parent") or "")
            bld = props_by_pms.get(bld_pms, {})
            prp_pms = str(bld.get("parent") or "")
            prp = props_by_pms.get(prp_pms, {})
            cty_pms = str(prp.get("parent") or "")
            cty = props_by_pms.get(cty_pms, {})

            city = "Berlin" if "berlin" in str(cty.get("notes") or "").lower() or cty_pms == "7001" else "Vienna"
            prop_name = str(prp.get("name") or unit_name.split()[0])
            bld_notes = str(bld.get("notes") or "")
            if "vorderhaus" in bld_notes.lower():
                wing = "Front Bldg (Vorderhaus)"
            elif "hinterhaus" in bld_notes.lower():
                wing = "Back Bldg (Hinterhaus)"
            elif "caretaker" in bld_notes.lower():
                wing = "Main Residence"
            elif "garage" in bld_notes.lower():
                wing = "Canal Building"
            else:
                wing = "Main Building"

            lower_name = unit_name.lower()
            if "work and stay" in lower_name:
                apt_code = "1.2"
            elif "penthouse" in lower_name:
                apt_code = "T12"
            elif "kanalblick loft" in lower_name:
                apt_code = "Loft"
            elif "stadtbahn" in lower_name:
                apt_code = "14"
            else:
                num_tokens = [tok for tok in unit_name.split() if tok.isdigit()]
                apt_code = num_tokens[-1].zfill(2) if num_tokens else unit_name[:4]

            unit_sits = sorted(
                sits_by_unit.get(uid, []),
                key=lambda s: (s.urgencyScore, s.urgentCount, s.priorityScore),
                reverse=True,
            )
            max_urg = max((s.urgencyScore for s in unit_sits), default=35)
            max_pri = max((s.priorityScore for s in unit_sits), default=45)
            total_urg = sum(s.urgentCount for s in unit_sits)
            total_ong = sum(s.ongoingCount for s in unit_sits)

            street_addr, floor_loc = address_by_unit.get(uid, ("", ""))

            portfolio_units.append(PortfolioUnit(
                unitId=uid,
                unitName=unit_name,
                aptCode=apt_code,
                city=city,
                propertyName=prop_name,
                buildingWing=wing,
                address=street_addr,
                floorLocation=floor_loc,
                maxOccupancy=ud.get("maxOccupancy"),
                maxPetsAllowed=ud.get("maxPetsAllowed"),
                propertyNotes=str(prp.get("notes") or ""),
                buildingNotes=bld_notes,
                unitNotes=str(ud.get("notes") or ""),
                urgencyScore=max_urg,
                priorityScore=max_pri,
                urgentCount=total_urg,
                ongoingCount=total_ong,
                liveCaseCount=live_cases_by_unit.get(uid, 0),
                lock=locks_by_unit.get(uid),
                unreadEmails=emails_by_unit.get(uid, []),
                conflicts=conflicts_by_unit.get(uid, []),
                equipmentCount=equip_by_unit.get(uid, 0),
                situations=unit_sits,
            ))

        building_geo: dict[str, tuple[float, float, str, str]] = {
            "Lindenhof": (52.5368, 13.4184, "Prenzlauer Berg", "Lindenhofer Straße 38, Berlin"),
            "Kanalblick": (52.4956, 13.4378, "Neukölln · Landwehrkanal", "Am Kanalbogen 7, Berlin"),
            "Hofgarten Residenz": (48.2026, 16.3574, "Neubau · Mariahilf", "Hofgartengasse 12, Wien"),
            "Stadtbahnbogen": (48.2189, 16.3422, "Alsergrund · Gürtel", "Stadtbahngasse 3/14, Wien"),
        }

        units_by_prop: dict[str, list[PortfolioUnit]] = {}
        for pu in portfolio_units:
            units_by_prop.setdefault(pu.propertyName, []).append(pu)

        portfolio_buildings: list[PortfolioBuilding] = []
        for prop_name, prop_units in units_by_prop.items():
            lat, lng, district, fallback_addr = building_geo.get(
                prop_name,
                (52.52, 13.405, "Central", f"{prop_name}, {prop_units[0].city}"),
            )
            full_addr = next((u.address for u in prop_units if u.address), fallback_addr)
            short_addr = full_addr.split(",")[0].strip()
            seen_email_ids: set[str] = set()
            for u in prop_units:
                for em in u.unreadEmails:
                    seen_email_ids.add(em.id)
            portfolio_buildings.append(PortfolioBuilding(
                buildingId=f"bldg-{prop_name.lower().replace(' ', '-')}",
                propertyName=prop_name,
                address=full_addr,
                shortAddress=short_addr,
                city=prop_units[0].city,
                district=district,
                lat=lat,
                lng=lng,
                urgencyScore=max((u.urgencyScore for u in prop_units), default=40),
                priorityScore=max((u.priorityScore for u in prop_units), default=45),
                urgentCount=sum(u.urgentCount for u in prop_units),
                ongoingCount=sum(u.ongoingCount for u in prop_units),
                unitIds=[u.unitId for u in prop_units],
                unitCount=len(prop_units),
                criticalLockCount=sum(1 for u in prop_units if u.lock and u.lock.critical),
                conflictCount=sum(len(u.conflicts) for u in prop_units),
                unreadEmailCount=len(seen_email_ids),
                ownerNotes=prop_units[0].propertyNotes,
            ))

        portfolio_buildings.sort(key=lambda b: (b.urgencyScore, b.urgentCount, b.ongoingCount), reverse=True)
        return PortfolioResponse(units=portfolio_units, sharedLinks=shared_links, buildings=portfolio_buildings)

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
            urgent_count = 0
            ongoing_count = 0
            bundle = _load_situation_bundle(user["org"], row["id"])
            if bundle:
                _, _, raw_events, equipment, _, work_items, active_call = bundle
                intel = synthesize_timeline_intelligence(
                    scope_key=f"situation:{user['org']}:{row['id']}",
                    title=item["title"],
                    events=raw_events,
                    work_items=work_items,
                    equipment=equipment,
                    active_call=active_call,
                    allow_llm=False,
                )
                intel_events = intel.get("events", {})
                for ev in raw_events:
                    state = intel_events.get(ev["id"], {}).get("state") or ev.get("state") or "completed"
                    if state == "critical":
                        urgent_count += 1
                    elif state == "assigned":
                        ongoing_count += 1
            result.append(summary(row, item, live_count, unit_signals, urgent_count, ongoing_count))
        return result

    @router.get("/situations/{situation_id}", response_model=Situation)
    async def get_situation(
        situation_id: str,
        scope: Literal["situation", "unit"] = "situation",
        user=Depends(staff),
    ):
        include_siblings = scope == "unit"
        detail = _load_situation_detail(user["org"], situation_id, user["team"], include_unit_siblings=include_siblings)
        if not detail:
            raise Problem(404, "situation_missing", "Scenario not found.")
        row, item, raw_events, equipment, live_case_ids, work_items, active_call, related_situations, merged_snapshot = detail

        scope_prefix = "unit-situation" if include_siblings else "situation"
        intel = await asyncio.to_thread(
            synthesize_timeline_intelligence,
            scope_key=f"{scope_prefix}:{user['org']}:{situation_id}",
            title=item["title"],
            events=raw_events,
            work_items=work_items,
            equipment=equipment,
            active_call=active_call,
            allow_llm=not live_case_ids,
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
                situationId=ev.get("situationId"),
                situationTitle=ev.get("situationTitle"),
            )
            for ev in raw_events
        ]

        base = summary(row, item, len(live_case_ids))
        base_dump = base.model_dump()
        if include_siblings:
            base_dump["snapshotAt"] = merged_snapshot
        return Situation(
            **base_dump,
            brief=intel["brief"],
            nextAction=intel["nextAction"],
            urgency=intel["urgency"],
            briefSource=intel["source"],
            liveCaseIds=live_case_ids,
            unitIds=item.get("unitIds", []),
            relatedSituations=related_situations,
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


def summary(
    row,
    item,
    live_case_count: int = 0,
    extra_signals: list[str] | None = None,
    urgent_count: int = 0,
    ongoing_count: int = 0,
):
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
        urgentCount=urgent_count,
        ongoingCount=ongoing_count,
    )

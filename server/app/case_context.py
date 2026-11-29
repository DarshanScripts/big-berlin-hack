from __future__ import annotations

import json
import re
from typing import Any


def _clean(text: Any, limit: int = 200) -> str:
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "…"


def build_case_context(
    db: Any,
    *,
    org_id: str,
    case_id: str,
    reservation_id: str | None,
    unit_id: str | None,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    guest_name: str | None = None
    listing_name: str | None = None
    booking_channel: str | None = None
    arrival_date: str | None = None
    departure_date: str | None = None
    stay_phase: str | None = None

    if reservation_id:
        r_src = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='reservation' AND id=?",
            (org_id, reservation_id),
        ).fetchone()
        if r_src:
            rdata = json.loads(r_src["data"])
            guest_name = rdata.get("guestName") or guest_name
            listing_name = rdata.get("listing") or listing_name
            booking_channel = rdata.get("channel") or booking_channel
            arrival_date = rdata.get("arrivalDate") or arrival_date
            departure_date = rdata.get("departureDate") or departure_date
            stay_phase = rdata.get("lifecycleState") or stay_phase
        r_row = db.execute(
            "SELECT unit, data FROM reservations WHERE org=? AND id=?",
            (org_id, reservation_id),
        ).fetchone()
        if r_row:
            if not unit_id:
                unit_id = r_row["unit"]
            r_fallback = json.loads(r_row["data"])
            arrival_date = arrival_date or r_fallback.get("arrivalDate")
            departure_date = departure_date or r_fallback.get("departureDate")
            stay_phase = stay_phase or r_fallback.get("lifecycleState")

    unit_name: str | None = None
    unit_notes: str | None = None
    equipment_highlights: list[str] = []
    prior_repairs: list[str] = []
    recent_alerts: list[str] = []

    if unit_id:
        u_row = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='units' AND id=?",
            (org_id, unit_id),
        ).fetchone()
        if u_row:
            udata = json.loads(u_row["data"])
            unit_name = udata.get("name") or listing_name or unit_id
            if udata.get("notes"):
                unit_notes = _clean(udata["notes"], 280)

        lock_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='smart_lock' AND unit=? LIMIT 4",
            (org_id, unit_id),
        ).fetchall()
        for lrow in lock_rows:
            ld = json.loads(lrow["data"])
            parts = [str(ld.get("name") or "Smart lock")]
            if ld.get("batteryLevel") is not None:
                parts.append(f"battery {ld['batteryLevel']}%")
            if ld.get("lockState"):
                parts.append(str(ld["lockState"]))
            elif ld.get("status"):
                parts.append(str(ld["status"]))
            equipment_highlights.append(" · ".join(parts))

        eq_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='equipment' AND unit=? LIMIT 12",
            (org_id, unit_id),
        ).fetchall()
        priority_eq: list[str] = []
        other_eq: list[str] = []
        for erow in eq_rows:
            ed = json.loads(erow["data"])
            label = " ".join(filter(None, [str(ed.get("brand") or ""), str(ed.get("model") or ""), str(ed.get("name") or "")])).strip()
            if not label:
                continue
            status_note = ed.get("statusNote") or (ed.get("status") if ed.get("status") not in {None, "operational"} else None)
            entry = f"{label} ({status_note})" if status_note else label
            low = entry.lower()
            if any(k in low for k in ("boiler", "heater", "heating", "router", "fritz", "wifi", "lock", "thermostat", "vaillant")):
                priority_eq.append(entry)
            else:
                other_eq.append(entry)
        equipment_highlights.extend((priority_eq + other_eq)[:4])

        rep_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='repair' AND unit=? ORDER BY effective_at DESC LIMIT 3",
            (org_id, unit_id),
        ).fetchall()
        for rrow in rep_rows:
            rd = json.loads(rrow["data"])
            line = " · ".join(filter(None, [
                str(rd.get("name") or ""),
                str(rd.get("statusName") or rd.get("status") or ""),
                _clean(rd.get("notes"), 90) if rd.get("notes") else "",
            ]))
            if line:
                prior_repairs.append(line)

        conflict_rows = db.execute(
            "SELECT data FROM source_records WHERE org=? AND kind='conflict' AND unit=? ORDER BY effective_at DESC LIMIT 2",
            (org_id, unit_id),
        ).fetchall()
        for crow in conflict_rows:
            cd = json.loads(crow["data"])
            if cd.get("summary"):
                recent_alerts.append(_clean(cd["summary"], 180))

        email_rows = db.execute(
            """SELECT data FROM source_records
               WHERE org=? AND kind='email' AND EXISTS (
                 SELECT 1 FROM json_each(json_extract(data,'$.unitIds')) e WHERE e.value=?
               ) ORDER BY effective_at DESC LIMIT 3""",
            (org_id, unit_id),
        ).fetchall()
        for emrow in email_rows:
            ed = json.loads(emrow["data"])
            tag = "Unread email" if not ed.get("read") else "Email"
            recent_alerts.append(_clean(f"{tag} from {ed.get('fromName') or 'sender'}: {ed.get('subject') or ''}", 160))

    seg_rows = db.execute(
        "SELECT data FROM events WHERE case_id=? AND type='transcript.segment' ORDER BY seq",
        (case_id,),
    ).fetchall()
    transcript = [d for row in seg_rows if (d := json.loads(row["data"])).get("isFinal")]

    messages = list(snapshot.get("messages") or [])
    inbound_msgs = [m for m in messages if m.get("direction") in {"inbound", "guest"} and m.get("text")]
    outbound_msgs = [m for m in messages if m.get("direction") == "outbound" and m.get("text")]
    caller_segs = [t for t in transcript if t.get("speaker") == "caller" and t.get("text")]
    attempts = list(snapshot.get("attempts") or [])
    work_items = list(snapshot.get("workItems") or [])
    active_call = snapshot.get("activeCall")

    problem_parts: list[str] = []
    if work_items:
        problem_parts.append(str(work_items[0].get("kind") or ""))
    if inbound_msgs:
        problem_parts.append(_clean(inbound_msgs[-1]["text"], 170))
    elif caller_segs:
        problem_parts.append(_clean(caller_segs[-1]["text"], 170))
    elif active_call and active_call.get("summary"):
        problem_parts.append(_clean(active_call["summary"], 170))
    problem_summary = " — ".join(p for p in problem_parts if p) or "Guest requested live support."

    already_covered: list[str] = []
    if inbound_msgs:
        first_in = _clean(inbound_msgs[0]["text"], 150)
        already_covered.append(f"Guest already reported: \"{first_in}\"")
        if len(inbound_msgs) > 1:
            last_in = _clean(inbound_msgs[-1]["text"], 150)
            if last_in != first_in:
                already_covered.append(f"Latest guest detail: \"{last_in}\"")
    if outbound_msgs:
        already_covered.append(f"AI assistant already replied: \"{_clean(outbound_msgs[-1]['text'], 150)}\"")
    for att in attempts[:2]:
        if att.get("summary"):
            already_covered.append(f"Prior attempt on record: {_clean(att['summary'], 130)}")
    if caller_segs:
        latest_spoken = _clean(caller_segs[-1]["text"], 150)
        if not any(latest_spoken[:40] in item for item in already_covered):
            already_covered.append(f"Caller said on call: \"{latest_spoken}\"")

    open_work = [
        f"{w.get('kind', 'Work')} · {w.get('ownerTeam', 'Operations')} ({w.get('status', 'open')})"
        for w in work_items
    ]

    return {
        "guestName": guest_name,
        "reservationId": reservation_id,
        "listingName": listing_name,
        "unitId": unit_id,
        "unitName": unit_name or listing_name,
        "bookingChannel": booking_channel,
        "arrivalDate": arrival_date,
        "departureDate": departure_date,
        "stayPhase": stay_phase,
        "unitNotes": unit_notes,
        "problemSummary": problem_summary,
        "alreadyCovered": already_covered[:5],
        "equipmentHighlights": equipment_highlights[:5],
        "priorRepairs": prior_repairs[:3],
        "recentAlerts": recent_alerts[:3],
        "openWork": open_work[:4],
    }


def build_spoken_whisper_brief(ctx: dict[str, Any]) -> str:
    who = ctx.get("guestName") or "Verified guest"
    place = ctx.get("unitName") or ctx.get("listingName") or "the apartment"
    stay = ""
    if ctx.get("arrivalDate") and ctx.get("departureDate"):
        stay = f", stay {ctx['arrivalDate']} to {ctx['departureDate']}"
    problem = _clean(ctx.get("problemSummary") or "needs support", 150)
    work_note = f" Open work: {ctx['openWork'][0]}." if ctx.get("openWork") else ""
    return _clean(f"Guest {who} in {place}{stay}. Issue: {problem}.{work_note}", 260)

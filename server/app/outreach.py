import asyncio
import json
import re
from datetime import timedelta
from email.utils import parseaddr
from urllib.parse import quote

import httpx

from .store import Problem, append_event, encode, new_id, now, settings, transaction


def configured():
    return bool(settings.resend_api_key and settings.email_from)


def email_address(value):
    _, address = parseaddr(value or "")
    return address if "@" in address else None


def apply_resolution(db, item):
    if item["status"] == "closed" or any(work["blocking"] and work["status"] != "done" for work in item["workItems"]):
        return
    proof = db.execute("SELECT * FROM resolution WHERE case_id=?", (item["caseId"],)).fetchone()
    if not proof:
        return
    notice = next((entry for entry in reversed(item["communications"])
                   if entry["purpose"] == "Guest update"
                   and entry["updatedAt"] >= proof["confirmed_at"]
                   and (entry["channel"], entry["status"]) in {("web", "sent"), ("email", "delivered"), ("phone", "update_conveyed")}), None)
    if notice:
        item.update(status="closed", nextUpdateAt=None)
        db.execute("UPDATE resolution SET communication_id=? WHERE case_id=?", (notice["communicationId"], item["caseId"]))


def mark(db, case_id, communication_id, status, provider_id=None):
    row = db.execute("SELECT snapshot FROM cases WHERE id=?", (case_id,)).fetchone()
    if not row:
        return
    item = json.loads(row["snapshot"])
    record = next((entry for entry in item["communications"] if entry["communicationId"] == communication_id), None)
    if not record:
        return
    if record["status"] in {"delivered", "update_conveyed"} and status != record["status"]:
        return
    if record["channel"] == "phone" and (
        record["status"] in {"no_answer", "failed"} and status in {"ringing", "connected"}
        or record["status"] == "connected" and status == "ringing"
    ):
        return
    if record["status"] == "bounced" and status not in {"bounced", "delivered"}:
        return
    if record["status"] == status:
        return
    record.update(status=status, updatedAt=now().isoformat())
    apply_resolution(db, item)
    item["version"] += 1
    db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(item), case_id))
    append_event(db, case_id, "case.updated", dict(reason="communication", version=item["version"],
                                                    communicationId=communication_id, status=status,
                                                    providerId=provider_id))


def claim():
    with transaction(write=True) as db:
        row = db.execute(
            """UPDATE jobs SET state='claimed' WHERE id=(
                SELECT id FROM jobs WHERE kind='outbound_email' AND state='queued'
                ORDER BY created_at,id LIMIT 1) RETURNING *"""
        ).fetchone()
        if not row:
            return None
        job = dict(row)
        job["payload"] = json.loads(row["payload"])
        case = db.execute("SELECT org,reservation FROM cases WHERE id=?", (row["case_id"],)).fetchone()
        contact = db.execute("SELECT email FROM cases_contacts WHERE org=? AND reservation=? AND id=?",
                             (case["org"], case["reservation"], job["payload"]["contactId"])).fetchone()
        job["email"] = email_address(contact["email"]) if contact else None
        return job


def complete(job, state, provider_id=None):
    with transaction(write=True) as db:
        payload = job["payload"]
        if provider_id:
            payload["providerId"] = provider_id
        db.execute("UPDATE jobs SET state=?,payload=? WHERE id=?", (state, encode(payload), job["id"]))
        mark(db, job["case_id"], payload["communicationId"], state, provider_id)
        if provider_id:
            events = db.execute(
                "SELECT status FROM email_delivery_events WHERE provider_id=? ORDER BY received_at,event_id",
                (provider_id,),
            ).fetchall()
            for event in events:
                mark(db, job["case_id"], payload["communicationId"], event["status"], provider_id)


def reconcile_interrupted_calls():
    reconciled = 0
    ts = now()
    ts_iso = ts.isoformat()
    due_iso = (ts + timedelta(minutes=15)).isoformat()
    with transaction(write=True) as db:
        rows = db.execute(
            """SELECT id, snapshot FROM cases
               WHERE json_type(snapshot,'$.activeCall')='object'
                 AND json_extract(snapshot,'$.activeCall.mode')!='ended'"""
        ).fetchall()
        for row in rows:
            item = json.loads(row["snapshot"])
            call = item.get("activeCall") or {}
            if call.get("mode") == "ended":
                continue
            call["mode"] = "ended"
            call["state"] = "callback"
            call["terminalReason"] = "process_restarted"
            call["version"] = int(call.get("version", 1)) + 1
            item["activeCall"] = call
            if item.get("status") != "closed":
                item["nextUpdateAt"] = due_iso
            item["version"] += 1
            db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(item), row["id"]))
            append_event(db, row["id"], "call.state", call)
            db.execute(
                "UPDATE jobs SET state='cancelled' WHERE case_id=? AND kind='followup' AND state='queued' AND json_extract(payload,'$.purpose')='Interrupted call callback'",
                (row["id"],),
            )
            db.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
                (new_id(), "followup", row["id"], ts_iso, "queued", encode({"dueAt": due_iso, "purpose": "Interrupted call callback"})),
            )
            reconciled += 1
        unlinked = db.execute("SELECT call_id, payload FROM unlinked_calls").fetchall()
        for urow in unlinked:
            payload = json.loads(urow["payload"])
            if payload.get("mode") != "ended" and payload.get("state") != "callback":
                payload["state"] = "callback"
                payload["terminalReason"] = "process_restarted"
                payload["version"] = int(payload.get("version", 1)) + 1
                db.execute(
                    "UPDATE unlinked_calls SET payload=?, updated_at=? WHERE call_id=?",
                    (encode(payload), ts_iso, urow["call_id"]),
                )
                reconciled += 1
    return reconciled


def prune_expired_transcripts():
    days = max(1, int(settings.transcript_retention_days))
    cutoff = (now() - timedelta(days=days)).isoformat()
    with transaction(write=True) as db:
        cur = db.execute(
            "DELETE FROM events WHERE type='transcript.segment' AND at<?",
            (cutoff,),
        )
        return cur.rowcount


def recover():
    with transaction(write=True) as db:
        rows = db.execute("SELECT * FROM jobs WHERE kind='outbound_email' AND state='claimed'").fetchall()
        for row in rows:
            state = "queued" if row["created_at"] >= (now() - timedelta(hours=23)).isoformat() else "needs_review"
            db.execute("UPDATE jobs SET state=? WHERE id=?", (state, row["id"]))
            if state == "needs_review":
                mark(db, row["case_id"], json.loads(row["payload"])["communicationId"], state)
    reconcile_interrupted_calls()
    prune_expired_transcripts()


def send(job):
    payload = job["payload"]
    if not job["email"] or job["created_at"] < (now() - timedelta(hours=23)).isoformat():
        complete(job, "needs_review")
        return
    body = {"from": settings.email_from, "to": [job["email"]],
            "subject": "Arbio support update", "text": payload["message"]}
    if settings.email_reply_domain:
        body["reply_to"] = f'case-{job["case_id"]}@{settings.email_reply_domain}'
    try:
        response = httpx.post(
            "https://api.resend.com/emails", json=body, timeout=10,
            headers={"Authorization": f"Bearer {settings.resend_api_key}",
                     "Idempotency-Key": payload["communicationId"]},
        )
        response.raise_for_status()
        provider_id = response.json().get("id")
        complete(job, "accepted" if provider_id else "needs_review", provider_id)
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        complete(job, "failed" if 400 <= status < 500 and status not in {408, 409, 429} else "needs_review")
    except (httpx.RequestError, ValueError):
        complete(job, "needs_review")


def process_followups():
    cutoff = now().isoformat()
    with transaction(write=True) as db:
        rows = db.execute(
            "SELECT id, case_id, payload FROM jobs WHERE kind='followup' AND state='queued' AND json_extract(payload,'$.dueAt')<=? LIMIT 10",
            (cutoff,),
        ).fetchall()
        for row in rows:
            payload = json.loads(row["payload"])
            db.execute("UPDATE jobs SET state='done' WHERE id=?", (row["id"],))
            crow = db.execute("SELECT snapshot FROM cases WHERE id=?", (row["case_id"],)).fetchone()
            if not crow:
                continue
            item = json.loads(crow["snapshot"])
            if item.get("status") == "closed":
                continue
            item["evidence"].append(dict(
                evidenceId=f"fu-{row['id'][:10]}",
                sourceType="followup_due",
                sourceRecordId=row["id"][:10],
                scope="reservation",
                scopeId=row["case_id"],
                effectiveAt=cutoff,
                excerpt=f"Scheduled follow-up due: {payload.get('purpose', 'Guest update')}",
                visibility="staff",
            ))
            item["version"] += 1
            db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(item), row["case_id"]))
            append_event(db, row["case_id"], "case.updated", {"reason": "followup_due", "version": item["version"]})


async def worker():
    await asyncio.to_thread(recover)
    cycles = 0
    while True:
        await asyncio.to_thread(process_followups)
        cycles += 1
        if cycles % 60 == 0:
            await asyncio.to_thread(prune_expired_transcripts)
        if configured():
            job = await asyncio.to_thread(claim)
            if job:
                await asyncio.to_thread(send, job)
                continue
        await asyncio.sleep(1)


def safe_text(text):
    if not isinstance(text, str):
        return ""
    first_reply = re.split(r"(?m)^(?:On .+ wrote:|[- ]*Original Message[- ]*|>)", text, maxsplit=1)[0]
    first_reply = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[email]", first_reply)
    first_reply = re.sub(r"\b(?:code|pin|password)\s*[:=]?\s*[A-Za-z0-9-]+", "[access detail]",
                         first_reply, flags=re.IGNORECASE)
    return re.sub(r"(?<!\w)\+?\d[\d ()-]{6,}\d(?!\w)", "[number]", first_reply).strip()[:8000]


def receive(provider_id):
    key = f"resend-inbound:{provider_id}"
    with transaction() as db:
        if db.execute("SELECT 1 FROM provider_events WHERE id=?", (key,)).fetchone():
            return
    api_key = settings.resend_receiving_api_key or settings.resend_api_key
    if not api_key:
        raise Problem(503, "email_unavailable", "Email retrieval has not been configured.")
    try:
        result = httpx.get(
            f"https://api.resend.com/emails/receiving/{quote(provider_id, safe='')}",
            params={"html_format": "cid"}, headers={"Authorization": f"Bearer {api_key}"}, timeout=10,
        )
        result.raise_for_status()
        incoming = result.json()
    except httpx.HTTPStatusError as error:
        if error.response.status_code in {401, 403}:
            raise Problem(503, "email_receiving_unauthorized", "Resend rejected the email receiving credential.") from None
        raise Problem(503, "provider_unavailable", "Could not retrieve the received email.") from None
    except (httpx.HTTPError, ValueError):
        raise Problem(503, "provider_unavailable", "Could not retrieve the received email.") from None

    addresses = [email_address(value) or "" for value in incoming.get("to", [])]
    sender = email_address(incoming.get("from"))
    domain = settings.email_reply_domain.lower()
    pattern = re.compile(rf"case-([a-f0-9]{{32}})@{re.escape(domain)}")
    matches = {match.group(1) for address in addresses if domain and (match := pattern.fullmatch(address.lower()))}
    case_id = next(iter(matches)) if len(matches) == 1 else None
    text = safe_text(incoming.get("text"))
    authenticated = (incoming.get("authentication") or {}).get("dmarc") == "pass"
    with transaction(write=True) as db:
        inserted = db.execute("INSERT OR IGNORE INTO provider_events VALUES (?,?)", (key, now().isoformat()))
        if not inserted.rowcount:
            return
        row = db.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone() if case_id else None
        contact = db.execute(
            "SELECT id FROM cases_contacts WHERE org=? AND reservation=? AND lower(email)=lower(?)",
            (row["org"], row["reservation"], sender),
        ).fetchone() if row and sender else None
        if not contact or not authenticated or not text:
            db.execute("INSERT INTO inbound_mail_review VALUES (?,?,?)",
                       (provider_id, now().isoformat(), "unmatched, unauthenticated, or missing text"))
            return
        item = json.loads(row["snapshot"])
        at = now().isoformat()
        if contact["id"] == "guest":
            item["messages"].append(dict(messageId=new_id(), direction="inbound", text=text, occurredAt=at))
        else:
            item["evidence"].append(dict(evidenceId=new_id(), sourceType="inbound_email", sourceRecordId=provider_id,
                                         scope="unit", scopeId=row["unit"], effectiveAt=at, excerpt=text, visibility="staff"))
        item["communications"].append(dict(communicationId=new_id(), channel="email",
                                           purpose="Reply received", status="received", updatedAt=at))
        item["version"] += 1
        db.execute("UPDATE cases SET snapshot=? WHERE id=?", (encode(item), case_id))
        append_event(db, case_id, "case.updated", dict(reason="inbound_email", version=item["version"]))

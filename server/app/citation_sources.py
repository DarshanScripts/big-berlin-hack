import json
import re


def source_text(record):
    if not record:
        return ""
    return "\n\n".join(
        str(record[key])
        for key in (
            "title", "subject", "name", "fromName", "provider", "deviceKind",
            "summary", "body", "text", "notes", "description", "location",
            "brand", "model", "statusName", "statusNote", "status", "type",
            "batteryLevel", "lockState", "maxOccupancy", "bedrooms", "maxPetsAllowed",
            "city", "availability",
        )
        if record.get(key) is not None and record[key] != ""
    )


def citation_document(text, excerpt):
    if not text:
        return {"text": excerpt, "passages": [excerpt] if excerpt else [], "excerptOnly": True}
    candidates = [excerpt] if excerpt in text else re.split(r"\s+(?:·|—)\s+", excerpt)
    passages = list(dict.fromkeys(part for candidate in candidates if len(part := candidate.strip()) >= 3 and part in text))
    return {"text": text, "passages": passages, "excerptOnly": False}


def evidence_document(db, org, evidence, *, excerpt_limit=None):
    kind = {"gmail": "email", "unit_notes": "units", "property_notes": "properties"}.get(
        evidence["sourceType"], evidence["sourceType"]
    )
    row = db.execute(
        "SELECT data FROM source_records WHERE org=? AND kind=? AND id=?",
        (org, kind, evidence["sourceRecordId"]),
    ).fetchone()
    return citation_document(source_text(json.loads(row["data"])) if row else "", evidence["excerpt"][:excerpt_limit])


def relevant_passage(text, terms, limit=240):
    if not text or len(text) <= limit:
        return text
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        return ""
    paragraph = max(paragraphs, key=lambda part: sum(term in part.lower() for term in terms))
    if len(paragraph) <= limit:
        return paragraph
    matches = [paragraph.lower().find(term) for term in terms if term in paragraph.lower()]
    start = max(0, min(matches, default=0) - limit // 3)
    return paragraph[start:start + limit].strip()

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_path: Path = ROOT / "var/cases.sqlite3"
    arbio_pack_path: Path = ROOT / "var/arbio-pack"
    app_origin: str = "http://127.0.0.1:5173"
    public_webhook_base_url: str = "https://localhost:8000"
    voice_service_token: str = ""
    voice_case_api_url: str = ""
    enable_voice_worker: bool = False
    enable_vonage_sip: bool = False
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    livekit_sip_host: str = ""
    livekit_agent_name: str = "bbh-phone-agent"
    livekit_staff_agent_name: str = ""
    livekit_callback_sip_user: str = ""
    vonage_api_key: str = ""
    vonage_api_secret: str = ""
    vonage_application_id: str = ""
    vonage_private_key_path: str = ""
    vonage_voice_number: str = ""
    vonage_webhook_signature_secret: str = ""
    gradium_api_key: str = ""
    gradium_language: str = "en"
    gradium_staff_language: str = "any"
    gradium_voice_id: str = ""
    clickhouse_host: str = ""
    clickhouse_port: int = 8443
    clickhouse_database: str = "default"
    clickhouse_user: str = "default"
    clickhouse_password: str = ""
    google_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_fast_model: str = "gemini-3.8-flash"
    gemini_thinking_level: str = "NONE"
    gemini_embedding_model: str = ""
    resend_api_key: str = ""
    resend_receiving_api_key: str = ""
    resend_webhook_secret: str = ""
    email_from: str = ""
    email_reply_domain: str = ""
    transcript_retention_days: int = 30
    max_outbound_attempts_per_contact: int = 5
    arbio_auto_session: bool = False
    arbio_guest_reservation: str = "rsv-c3c3c18f9dec"

    def model_post_init(self, _context):
        self.database_path = ROOT / self.database_path
        self.arbio_pack_path = ROOT / self.arbio_pack_path
        if self.vonage_private_key_path and not Path(self.vonage_private_key_path).is_absolute():
            candidate = ROOT / self.vonage_private_key_path
            if candidate.exists():
                self.vonage_private_key_path = str(candidate)


settings = Settings()


class Problem(Exception):
    def __init__(self, status, code, message):
        self.status = status
        self.code = code
        self.message = message


def now():
    return datetime.now(UTC)


def new_id():
    return uuid4().hex


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS identities (
    id TEXT PRIMARY KEY, org TEXT NOT NULL, role TEXT NOT NULL,
    reservation TEXT, team TEXT
);
CREATE TABLE IF NOT EXISTS staff_phones (
    staff_id TEXT PRIMARY KEY REFERENCES identities(id), phone TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS credentials (
    digest TEXT PRIMARY KEY, identity TEXT NOT NULL REFERENCES identities(id),
    kind TEXT NOT NULL, expires TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reservations (
    id TEXT PRIMARY KEY, org TEXT NOT NULL, unit TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_records (
    org TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
    unit TEXT, effective_at TEXT NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY (org, kind, id)
);
CREATE TABLE IF NOT EXISTS cases (
    id TEXT PRIMARY KEY, org TEXT NOT NULL, reservation TEXT NOT NULL,
    unit TEXT NOT NULL, playbook TEXT NOT NULL, snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS case_scope ON cases(org, reservation);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
    case_id TEXT NOT NULL REFERENCES cases(id), type TEXT NOT NULL,
    at TEXT NOT NULL, visibility TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS event_case ON events(case_id, seq);
CREATE TABLE IF NOT EXISTS requests (
    actor TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL, response TEXT NOT NULL,
    PRIMARY KEY (actor, id)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, case_id TEXT NOT NULL REFERENCES cases(id),
    created_at TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resolution (
    case_id TEXT PRIMARY KEY REFERENCES cases(id), evidence_id TEXT NOT NULL,
    confirmed_at TEXT NOT NULL, communication_id TEXT
);
CREATE TABLE IF NOT EXISTS inbound_mail_review (
    provider_id TEXT PRIMARY KEY, received_at TEXT NOT NULL, reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS email_delivery_events (
    event_id TEXT PRIMARY KEY, provider_id TEXT NOT NULL, status TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS email_delivery_lookup ON email_delivery_events(provider_id);
CREATE TABLE IF NOT EXISTS provider_events (
    id TEXT PRIMARY KEY, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cases_contacts (
    org TEXT NOT NULL, reservation TEXT NOT NULL, id TEXT NOT NULL, email TEXT, phone TEXT,
    PRIMARY KEY (org, reservation, id)
);
CREATE TABLE IF NOT EXISTS codes (
    digest TEXT PRIMARY KEY, org TEXT NOT NULL, reservation TEXT NOT NULL,
    case_id TEXT, expires TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media_tokens (
    digest TEXT PRIMARY KEY, call_id TEXT NOT NULL, leg_role TEXT NOT NULL,
    leg_uuid TEXT NOT NULL, expires TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS unlinked_calls (
    call_id TEXT PRIMARY KEY, org TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS intel_cache (
    cache_key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_vectors (
    org TEXT NOT NULL, revision TEXT NOT NULL, source_id TEXT NOT NULL,
    scope_id TEXT NOT NULL, effective_at TEXT NOT NULL, model TEXT NOT NULL,
    dimensions INTEGER NOT NULL, excerpt TEXT NOT NULL, embedding TEXT NOT NULL,
    PRIMARY KEY (org, revision, source_id, scope_id, model)
);
CREATE TABLE IF NOT EXISTS call_consents (
    id TEXT PRIMARY KEY, call_id TEXT NOT NULL, case_id TEXT, org TEXT NOT NULL,
    actor TEXT NOT NULL, purpose TEXT NOT NULL, granted INTEGER NOT NULL, recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outreach_audit (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL, org TEXT NOT NULL, actor TEXT NOT NULL,
    contact_id TEXT NOT NULL, channel TEXT NOT NULL, purpose TEXT NOT NULL,
    policy_decision TEXT NOT NULL, provider_id TEXT, occurred_at TEXT NOT NULL
);
"""


def record_call_consent(db, *, call_id, case_id, org, actor, purpose, granted):
    db.execute(
        "INSERT INTO call_consents VALUES (?,?,?,?,?,?,?,?)",
        (new_id(), call_id, case_id, org, actor, purpose, 1 if granted else 0, now().isoformat()),
    )


def record_outreach_audit(db, *, case_id, org, actor, contact_id, channel, purpose, policy_decision, provider_id=None):
    db.execute(
        "INSERT INTO outreach_audit VALUES (?,?,?,?,?,?,?,?,?,?)",
        (new_id(), case_id, org, actor, contact_id, channel, purpose, policy_decision, provider_id, now().isoformat()),
    )


def initialize():
    settings.database_path.parent.mkdir(exist_ok=True, parents=True)
    with sqlite3.connect(settings.database_path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)


@contextmanager
def transaction(write=False):
    db = sqlite3.connect(settings.database_path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def append_event(db, case_id, kind, data, visibility="staff", occurred_at=None):
    event_id = new_id()
    db.execute(
        "INSERT INTO events(id,case_id,type,at,visibility,data) VALUES (?,?,?,?,?,?)",
        (event_id, case_id, kind, (occurred_at or now()).isoformat(), visibility, encode(data)),
    )
    return event_id


def replay(db, actor, target, body, perform):
    fingerprint = digest(encode({"target": target, "body": body.model_dump(mode="json")}))
    row = db.execute(
        "SELECT fingerprint,response FROM requests WHERE actor=? AND id=?",
        (actor, body.requestId),
    ).fetchone()
    if row:
        if row["fingerprint"] != fingerprint:
            raise Problem(409, "request_conflict", "Request ID already used for a different action.")
        return json.loads(row["response"])
    result = perform()
    db.execute("INSERT INTO requests VALUES (?,?,?,?)", (actor, body.requestId, fingerprint, encode(result)))
    return result

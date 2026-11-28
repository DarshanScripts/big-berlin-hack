from __future__ import annotations

import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import Request

from app.config import Settings
from app.contracts import SessionIdentity, to_rfc3339, utc_now
from app.db import Database, hash_secret
from app.errors import forbidden, throttled, unauthorized


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            raise throttled("Request rate limit exceeded")
        bucket.append(now)


def issue_enrollment_token(
    db: Database,
    *,
    org_id: str,
    role: str,
    reservation_id: str | None = None,
    staff_id: str | None = None,
    team: str | None = None,
    ttl_minutes: int = 120,
) -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_secret(raw_token)
    now = utc_now()
    expires_at = to_rfc3339(now + timedelta(minutes=ttl_minutes)) or ""
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO enrollment_tokens(
                token_hash, org_id, role, reservation_id, staff_id, team, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                token_hash,
                org_id,
                role,
                reservation_id,
                staff_id,
                team,
                expires_at,
                to_rfc3339(now),
            ),
        )
    return raw_token, expires_at


def consume_enrollment_token(
    db: Database, raw_token: str, session_ttl_seconds: int
) -> tuple[str, SessionIdentity]:
    token_hash = hash_secret(raw_token)
    now = utc_now()
    now_iso = to_rfc3339(now) or ""
    session_token = secrets.token_urlsafe(32)
    session_hash = hash_secret(session_token)
    session_expires = to_rfc3339(now + timedelta(seconds=session_ttl_seconds)) or ""

    with db.transaction() as conn:
        row = conn.execute(
            """
            SELECT org_id, role, reservation_id, staff_id, team, expires_at, consumed_at
            FROM enrollment_tokens
            WHERE token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None or row["consumed_at"] is not None:
            raise unauthorized("Invalid or already used enrollment link")
        expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
        if expires <= now:
            raise unauthorized("Enrollment link expired")

        updated = conn.execute(
            """
            UPDATE enrollment_tokens
            SET consumed_at = ?
            WHERE token_hash = ? AND consumed_at IS NULL
            """,
            (now_iso, token_hash),
        ).rowcount
        if updated != 1:
            raise unauthorized("Enrollment link already used")

        conn.execute(
            """
            INSERT INTO sessions(
                session_hash, org_id, role, reservation_id, staff_id, team, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_hash,
                row["org_id"],
                row["role"],
                row["reservation_id"],
                row["staff_id"],
                row["team"],
                session_expires,
                now_iso,
            ),
        )
        identity = SessionIdentity(
            role=row["role"],
            org_id=row["org_id"],
            reservation_id=row["reservation_id"],
            staff_id=row["staff_id"],
            team=row["team"],
        )
    return session_token, identity


def resolve_session(request: Request, db: Database, settings: Settings) -> SessionIdentity:
    raw_cookie = request.cookies.get(settings.session_cookie_name)
    if not raw_cookie:
        raise unauthorized("Session cookie missing")
    session_hash = hash_secret(raw_cookie)
    now = datetime.now(timezone.utc)
    with db.read() as conn:
        row = conn.execute(
            """
            SELECT org_id, role, reservation_id, staff_id, team, expires_at
            FROM sessions
            WHERE session_hash = ?
            """,
            (session_hash,),
        ).fetchone()
    if row is None:
        raise unauthorized("Session not found")
    expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
    if expires <= now:
        raise unauthorized("Session expired")
    return SessionIdentity(
        role=row["role"],
        org_id=row["org_id"],
        reservation_id=row["reservation_id"],
        staff_id=row["staff_id"],
        team=row["team"],
    )


def enforce_same_origin(request: Request, settings: Settings) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    allowed = {
        settings.app_origin.rstrip("/"),
        f"{request.url.scheme}://{request.url.netloc}".rstrip("/"),
    }
    if origin:
        if origin.rstrip("/") not in allowed:
            raise forbidden("Cross-origin mutation rejected")
        return
    if referer:
        parsed = urlparse(referer)
        ref_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if ref_origin not in allowed:
            raise forbidden("Cross-origin referer rejected")


def require_guest(request: Request, db: Database, settings: Settings) -> SessionIdentity:
    enforce_same_origin(request, settings)
    identity = resolve_session(request, db, settings)
    if identity.role != "guest" or not identity.reservation_id:
        raise forbidden("Guest session required")
    return identity


def require_staff(request: Request, db: Database, settings: Settings) -> SessionIdentity:
    enforce_same_origin(request, settings)
    identity = resolve_session(request, db, settings)
    if identity.role != "staff" or not identity.staff_id or not identity.team:
        raise forbidden("Staff session required")
    return identity

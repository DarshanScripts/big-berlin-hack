from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.auth import consume_enrollment_token, enforce_same_origin, resolve_session
from app.contracts import EnrollRequest, SessionIdentity

router = APIRouter(prefix="/api/session", tags=["session"])


@router.post("/enroll", status_code=204)
async def enroll(body: EnrollRequest, request: Request, response: Response) -> Response:
    settings = request.app.state.settings
    db = request.app.state.db
    limiter = request.app.state.limiter
    client_ip = request.client.host if request.client else "unknown"
    limiter.check(f"enroll:{client_ip}", limit=20, window_seconds=900)
    enforce_same_origin(request, settings)

    session_token, _identity = consume_enrollment_token(
        db, body.token, settings.session_ttl_seconds
    )
    response.status_code = 204
    response.set_cookie(
        key=settings.session_cookie_name,
        value=session_token,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    return response


@router.get("/me", response_model=SessionIdentity, response_model_by_alias=True)
async def current_session(request: Request) -> SessionIdentity:
    return resolve_session(request, request.app.state.db, request.app.state.settings)

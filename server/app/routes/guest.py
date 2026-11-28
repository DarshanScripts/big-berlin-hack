from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.auth import require_guest
from app.contracts import (
    CreateGuestCaseRequest,
    GuestCase,
    GuestTurnRequest,
    GuestTurnResponse,
    PhoneCodeRequest,
    PhoneCodeResponse,
)

router = APIRouter(prefix="/api/guest", tags=["guest"])


@router.post(
    "/cases",
    status_code=201,
    response_model=GuestCase,
    response_model_by_alias=True,
)
async def create_guest_case(body: CreateGuestCaseRequest, request: Request) -> JSONResponse:
    identity = require_guest(request, request.app.state.db, request.app.state.settings)
    status_code, case = request.app.state.case_service.create_guest_case(identity, body)
    return JSONResponse(status_code=status_code, content=case.model_dump(by_alias=True))


@router.get(
    "/cases/{caseId}",
    response_model=GuestCase,
    response_model_by_alias=True,
)
async def get_guest_case(caseId: str, request: Request) -> GuestCase:
    identity = require_guest(request, request.app.state.db, request.app.state.settings)
    return request.app.state.case_service.get_guest_case(identity, caseId)


@router.post(
    "/cases/{caseId}/turns",
    status_code=202,
    response_model=GuestTurnResponse,
    response_model_by_alias=True,
)
async def append_guest_turn(
    caseId: str, body: GuestTurnRequest, request: Request
) -> JSONResponse:
    identity = require_guest(request, request.app.state.db, request.app.state.settings)
    status_code, result = request.app.state.case_service.append_guest_turn(identity, caseId, body)
    return JSONResponse(status_code=status_code, content=result.model_dump(by_alias=True))


@router.post(
    "/phone-code",
    response_model=PhoneCodeResponse,
    response_model_by_alias=True,
)
async def create_phone_code(body: PhoneCodeRequest, request: Request) -> PhoneCodeResponse:
    identity = require_guest(request, request.app.state.db, request.app.state.settings)
    request.app.state.limiter.check(
        f"phone_code:{identity.reservation_id}", limit=10, window_seconds=900
    )
    return request.app.state.case_service.issue_phone_code(identity, body)

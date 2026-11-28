from __future__ import annotations

import asyncio
from typing import AsyncIterator

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.auth import require_staff
from app.contracts import (
    AcceptCallRequest,
    AcceptCallResponse,
    AutomationMetrics,
    OpsCallListResponse,
    OpsCase,
    OpsCaseListResponse,
    PauseAssistRequest,
    PauseAssistResponse,
    StaffActionRequest,
    StaffActionResponse,
)

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/cases", response_model=OpsCaseListResponse, response_model_by_alias=True)
async def list_ops_cases(
    request: Request,
    status: str | None = Query(default=None),
    ownerTeam: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
) -> OpsCaseListResponse:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    return request.app.state.case_service.list_ops_cases(
        identity, status=status, owner_team=ownerTeam, cursor=cursor, limit=limit
    )


@router.get("/calls", response_model=OpsCallListResponse, response_model_by_alias=True)
async def list_ops_calls(
    request: Request,
    mode: str | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
) -> OpsCallListResponse:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    return request.app.state.case_service.list_ops_calls(
        identity, mode=mode, cursor=cursor, limit=limit
    )


@router.post(
    "/calls/{callId}/accept",
    status_code=202,
    response_model=AcceptCallResponse,
    response_model_by_alias=True,
)
async def accept_call(callId: str, body: AcceptCallRequest, request: Request) -> JSONResponse:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    status_code, result = await request.app.state.case_service.accept_call(identity, callId, body)
    return JSONResponse(status_code=status_code, content=result.model_dump(by_alias=True))


@router.post(
    "/calls/{callId}/pause-assist",
    response_model=PauseAssistResponse,
    response_model_by_alias=True,
)
async def pause_assist(callId: str, body: PauseAssistRequest, request: Request) -> JSONResponse:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    status_code, result = request.app.state.case_service.pause_assist(identity, callId, body)
    return JSONResponse(status_code=status_code, content=result.model_dump(by_alias=True))


@router.get("/cases/{caseId}", response_model=OpsCase, response_model_by_alias=True)
async def get_ops_case(caseId: str, request: Request) -> OpsCase:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    return request.app.state.case_service.get_ops_case(identity, caseId)


@router.get("/cases/{caseId}/events")
async def stream_ops_case_events(
    caseId: str,
    request: Request,
    once: bool = Query(default=False),
) -> StreamingResponse:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    request.app.state.case_service.get_ops_case(identity, caseId)
    broker = request.app.state.broker
    last_event_id = request.headers.get("last-event-id")

    async def event_stream() -> AsyncIterator[str]:
        queue = broker.subscribe(caseId)
        try:
            expired, backlog = broker.replay_since(identity.org_id, caseId, last_event_id)
            if expired:
                yield "event: cursor.expired\ndata: {\"reload\":true}\n\n"
            seen_ids: set[str] = set()
            for stream_id, envelope in backlog:
                seen_ids.add(stream_id)
                yield broker.format_sse(stream_id, envelope)
            if once:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    stream_id, envelope = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if stream_id is not None and stream_id in seen_ids:
                        continue
                    yield broker.format_sse(stream_id, envelope)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            broker.unsubscribe(caseId, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/cases/{caseId}/actions",
    status_code=202,
    response_model=StaffActionResponse,
    response_model_by_alias=True,
)
async def staff_action(
    caseId: str, body: StaffActionRequest, request: Request
) -> JSONResponse:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    status_code, result = await request.app.state.case_service.execute_staff_action(
        identity, caseId, body
    )
    return JSONResponse(status_code=status_code, content=result.model_dump(by_alias=True))


@router.get("/metrics", response_model=AutomationMetrics, response_model_by_alias=True)
async def get_automation_metrics(request: Request) -> AutomationMetrics:
    identity = require_staff(request, request.app.state.db, request.app.state.settings)
    return request.app.state.case_service.compute_metrics(identity.org_id)

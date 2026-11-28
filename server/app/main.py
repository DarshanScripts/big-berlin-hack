from __future__ import annotations

import asyncio
import secrets
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.assistant.engine import AssistantEngine
from app.assistant.executor import CaseEventExecutor
from app.auth import SlidingWindowLimiter
from app.case_service import CaseService
from app.config import Settings
from app.contracts import to_rfc3339, utc_now
from app.db import Database
from app.email_service import ResendEmailService
from app.errors import (
    AppError,
    app_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from app.events import EventBroker
from app.retrieval import RetrievalService
from app.routes import guest, ops, session, webhooks
from app.voice.bridge import VoiceBridgeManager
from app.voice.gradium_adapter import GradiumSpeechAdapter
from app.voice.vonage import VonageVoiceClient, ncco_staff_accept_prompt
from app.worker import BackgroundWorker


def create_app(settings: Settings | None = None, *, enable_llm: bool = True) -> FastAPI:
    cfg = settings or Settings()
    db = Database(cfg.resolved_database_path)
    broker = EventBroker(db)
    limiter = SlidingWindowLimiter()
    retrieval = RetrievalService(db, cfg)
    engine = AssistantEngine(cfg, enable_llm=enable_llm)
    case_service = CaseService(db, broker, cfg)
    executor = CaseEventExecutor(db, broker, case_service, retrieval, engine)
    speech = GradiumSpeechAdapter(cfg)
    vonage_client = VonageVoiceClient(cfg)
    voice_bridge = VoiceBridgeManager(db, broker, cfg, case_service, executor, speech)
    email_service = ResendEmailService(db, broker, cfg, case_service, executor)
    worker = BackgroundWorker(
        db, broker, cfg, case_service, executor, email_service, vonage_client
    )

    async def _lookup_handler(org_id: str, case_id: str, call_id: str, question: str):
        return await executor.generate_live_suggestion(
            org_id=org_id,
            case_id=case_id,
            call_id=call_id,
            question=question,
        )

    async def _staff_dial_handler(org_id: str, call_id: str, staff_id: str) -> None:
        with db.read() as conn:
            staff_contact = conn.execute(
                """
                SELECT phone FROM contacts
                WHERE org_id = ? AND contact_id = ? AND role = 'staff' AND verified = 1 AND active = 1
                """,
                (org_id, staff_id),
            ).fetchone()
            call_row = conn.execute(
                "SELECT summary FROM calls WHERE call_id = ?",
                (call_id,),
            ).fetchone()
        if staff_contact is None or not staff_contact["phone"]:
            return
        staff_leg_token = secrets.token_urlsafe(18)
        now_iso = to_rfc3339(utc_now()) or ""
        with db.transaction() as conn:
            conn.execute(
                "UPDATE calls SET leg_token_staff = ?, updated_at = ? WHERE call_id = ?",
                (staff_leg_token, now_iso, call_id),
            )
        brief = call_row["summary"] if call_row else "Verified guest waiting for handoff."
        ncco = ncco_staff_accept_prompt(cfg.public_webhook_base_url, staff_leg_token, brief)
        result = await vonage_client.create_outbound_call(
            to_number=staff_contact["phone"],
            leg_token=staff_leg_token,
            ncco=ncco,
        )
        if result.get("providerId"):
            with db.transaction() as conn:
                conn.execute(
                    "UPDATE calls SET staff_leg_uuid = ?, updated_at = ? WHERE call_id = ?",
                    (result["providerId"], to_rfc3339(utc_now()), call_id),
                )

    case_service.lookup_handler = _lookup_handler
    case_service.staff_dial_handler = _staff_dial_handler
    case_service.pause_assist_handler = voice_bridge.pause_assist

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        broker.bind_loop(asyncio.get_running_loop())
        app.state.recovery_summary = db.recover_after_restart()
        worker.start()
        try:
            yield
        finally:
            await worker.stop()

    app = FastAPI(
        title="Arbio From Guest Problem to Fixed API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.broker = broker
    app.state.limiter = limiter
    app.state.retrieval = retrieval
    app.state.engine = engine
    app.state.executor = executor
    app.state.case_service = case_service
    app.state.speech = speech
    app.state.vonage_client = vonage_client
    app.state.voice_bridge = voice_bridge
    app.state.email_service = email_service
    app.state.worker = worker

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[cfg.app_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Last-Event-ID"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)

    app.include_router(session.router)
    app.include_router(guest.router)
    app.include_router(ops.router)
    app.include_router(webhooks.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()

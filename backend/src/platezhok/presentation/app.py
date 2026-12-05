from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.payments import PaymentCreator
from platezhok.application.ports import DatabaseProbe
from platezhok.config import AccessSettings
from platezhok.domain.errors import OrderError
from platezhok.infrastructure.checkout import CheckoutGateway, reconcile_payments
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.execution import RefundGateway, reconcile_executing
from platezhok.infrastructure.identity import bootstrap
from platezhok.infrastructure.investigations import recover_interrupted
from platezhok.presentation.cases import Investigator
from platezhok.presentation.desk import McpCheck
from platezhok.presentation.refunds import ReaderFactory as RefundReaderFactory
from platezhok.presentation.refunds import WriterFactory
from platezhok.presentation.routes import register_orders

PaymentWriterFactory = Callable[[], AbstractAsyncContextManager[PaymentCreator]]


class LiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["live"]


class ReadyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "not_ready"]


def create_app(
    probe: DatabaseProbe,
    engine: Engine | None = None,
    *,
    session_factory: sessionmaker[Session] | None = None,
    access_settings: AccessSettings | None = None,
    investigators: Investigator | None = None,
    refund_readers: RefundReaderFactory | None = None,
    refund_writers: WriterFactory | None = None,
    payment_writers: PaymentWriterFactory | None = None,
    mcp_checks: McpCheck | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if session_factory is not None and access_settings is not None:
            try:
                with unit(session_factory) as session:
                    bootstrap(session, access_settings)
            except SQLAlchemyError:
                pass
            try:
                with unit(session_factory) as session:
                    recover_interrupted(session, datetime.now(UTC))
            except SQLAlchemyError:
                pass
            gateway = RefundGateway(session_factory)
            try:
                gateway.release_reserved(datetime.now(UTC))
            except SQLAlchemyError:
                pass
            if refund_readers is not None:
                try:
                    async with refund_readers() as reader:
                        await reconcile_executing(gateway, reader, datetime.now(UTC))
                        await reconcile_payments(
                            CheckoutGateway(session_factory),
                            reader,
                            datetime.now(UTC),
                        )
                except (OrderError, SQLAlchemyError):
                    pass
        yield
        if engine is not None:
            engine.dispose()

    app = FastAPI(
        title="platezhok",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.database_probe = probe
    if session_factory is not None and access_settings is not None:
        register_orders(
            app,
            session_factory,
            access_settings,
            investigators=investigators,
            refund_readers=refund_readers,
            refund_writers=refund_writers,
            payment_writers=payment_writers,
            mcp_checks=mcp_checks,
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith("/support/"):
            policy = response.headers.get("content-security-policy", "")
            if "frame-ancestors" not in policy:
                response.headers["X-Frame-Options"] = "DENY"
                response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
            elif "frame-ancestors 'none'" in policy:
                response.headers["X-Frame-Options"] = "DENY"
            return response
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        return response

    @app.get("/health/live", response_model=LiveBody)
    def live() -> LiveBody:
        return LiveBody(status="live")

    @app.get("/health/ready", response_model=ReadyBody)
    def ready(request: Request) -> JSONResponse:
        status: Literal["ready", "not_ready"] = (
            "ready" if request.app.state.database_probe.ping() else "not_ready"
        )
        body = ReadyBody(status=status)
        code = 200 if status == "ready" else 503
        return JSONResponse(status_code=code, content=body.model_dump())

    return app

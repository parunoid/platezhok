from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.engine import Engine

from platezhok.application.ports import DatabaseProbe


class LiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["live"]


class ReadyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ready", "not_ready"]


def create_app(probe: DatabaseProbe, engine: Engine | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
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

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cache-Control"] = "no-store"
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

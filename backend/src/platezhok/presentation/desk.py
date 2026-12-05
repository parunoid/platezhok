import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy.orm import Session, sessionmaker

from platezhok.config import AccessSettings
from platezhok.domain.errors import OrderError
from platezhok.domain.orders import support_path
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.identity import add_audit, current_operator, require_profile
from platezhok.infrastructure.mcp_gateway import probe_tools, public_mcp_check
from platezhok.infrastructure.workspace import list_cases, load_dossier, read_setup, save_setup
from platezhok.presentation.refunds import ProposalCard

COOKIE = "platezhok_session"
McpCheck = Callable[[], Awaitable[dict[str, object]]]


class CheckView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str
    value: str


class CaseListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    order_id: str
    state: str
    outcome: str | None
    reason: str | None
    created_at: datetime
    updated_at: datetime
    proposal_id: uuid.UUID | None
    proposal_state: str | None
    proposal_kind: str | None
    order_amount_minor: int | None
    proposal_amount_minor: int | None


class CaseListView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cases: list[CaseListItem]
    truncated: bool


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    source: str
    recorded_at: datetime
    safe_ref: str
    tool_name: str | None
    latency_ms: int | None
    status: str | None
    amount_minor: int | None
    currency: str | None


class ToolCallItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    call_id: str
    tool_name: str
    latency_ms: int
    ok: bool
    evidence_id: uuid.UUID | None


class OrderFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    amount_minor: int
    currency: str
    status: str
    fulfillment_status: str
    payment_ids: list[str]
    revision: int
    source: str
    snapshot_state: str


class RunView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str
    steps: int
    tool_calls: int
    llm_latency_ms: int
    started_at: datetime
    finished_at: datetime | None


class CaseDossier(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    message: str
    state: str
    outcome: str | None
    reason: str | None
    public_answer: str | None
    created_at: datetime
    updated_at: datetime
    order: OrderFacts | None
    proposal: ProposalCard | None
    evidence: list[EvidenceItem]
    tool_calls: list[ToolCallItem]
    run: RunView | None
    checks: list[CheckView]


class SetupView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    slug: str
    currency: str
    refund_max_minor: int | None
    require_current_snapshot: bool
    mcp_configured: bool
    app_mode: str
    support_path: str


class SetupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    slug: str
    refund_max_minor: int | None
    require_current_snapshot: bool

    @field_validator("refund_max_minor", mode="before")
    @classmethod
    def strict_amount(cls, value: object) -> int | None:
        if value is None:
            return None
        if type(value) is not int:
            raise ValueError("invalid_amount")
        return value

    @field_validator("require_current_snapshot", mode="before")
    @classmethod
    def strict_flag(cls, value: object) -> bool:
        if type(value) is not bool:
            raise ValueError("invalid_request")
        return value


class McpCheckView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    complete: bool
    tools: list[str]
    missing: list[str]


def register_desk(
    router: APIRouter,
    session_factory: sessionmaker[Session],
    settings: AccessSettings,
    mcp_checks: McpCheck | None,
) -> None:
    probe = mcp_checks or probe_tools

    @router.get("/cases", response_model=CaseListView)
    def cases(request: Request) -> CaseListView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            profile = require_profile(session, record, None)
            return CaseListView.model_validate(list_cases(session, profile.id))

    @router.get("/cases/{case_id}/dossier", response_model=CaseDossier)
    def dossier(case_id: uuid.UUID, request: Request) -> CaseDossier:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            profile = require_profile(session, record, None)
            profile_id = profile.id
        return CaseDossier.model_validate(load_dossier(session_factory, case_id, profile_id))

    @router.get("/setup", response_model=SetupView)
    def setup_state(request: Request) -> SetupView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, _record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            fields = read_setup(session, user.shop_id)
        return _setup_view(fields, settings)

    @router.post("/setup", response_model=SetupView)
    def setup_save(body: SetupBody, request: Request) -> SetupView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, _record = _write(session, request, now)
            fields = save_setup(
                session,
                user.shop_id,
                name=body.name,
                slug=body.slug,
                refund_max_minor=body.refund_max_minor,
                require_current_snapshot=body.require_current_snapshot,
                actor=user.username,
                now=now,
            )
        return _setup_view(fields, settings)

    @router.post("/setup/mcp", response_model=McpCheckView)
    async def setup_mcp(request: Request) -> McpCheckView:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, _record = _write(session, request, now)
            shop_id = user.shop_id
            actor = user.username
        try:
            view = McpCheckView.model_validate(public_mcp_check(await probe()))
        except OrderError as exc:
            _remember(session_factory, shop_id, actor, exc.code, now)
            raise
        _remember(session_factory, shop_id, actor, "ok" if view.ok else "failed", now)
        return view


def _setup_view(fields: dict[str, object], settings: AccessSettings) -> SetupView:
    slug = fields["slug"] if isinstance(fields["slug"], str) else ""
    return SetupView.model_validate(
        {
            **fields,
            "mcp_configured": _mcp_configured(),
            "app_mode": settings.app_mode,
            "support_path": support_path(slug),
        }
    )


def _mcp_configured() -> bool:
    from pydantic import ValidationError

    from platezhok.config import DiagnosticsSettings

    try:
        configured = DiagnosticsSettings()
    except ValidationError:
        return False
    return bool(configured.mcp_token.get_secret_value().strip())


def _write(session: Session, request: Request, now: datetime):
    from platezhok.presentation.routes import operator_write

    return operator_write(session, request, now)


def _remember(
    session_factory: sessionmaker[Session],
    shop_id: uuid.UUID,
    actor: str,
    code: str,
    now: datetime,
) -> None:
    with unit(session_factory) as session:
        add_audit(session, shop_id, actor, "mcp_checked", None, code[:64], now)

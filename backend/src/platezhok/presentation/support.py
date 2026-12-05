import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from platezhok.config import AccessSettings
from platezhok.domain.errors import OrderError
from platezhok.domain.investigation import clean_message
from platezhok.domain.orders import RefundPolicy, shop_slug
from platezhok.domain.support import claimed_ref, frame_origins
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.identity import add_audit, profile_for_key
from platezhok.infrastructure.investigations import queue_support_case
from platezhok.infrastructure.models import OrderRow, Shop
from platezhok.infrastructure.orders import order_scope
from platezhok.infrastructure.portal import (
    case_result,
    create_ticket,
    exchange_grant,
    finish_ticket,
    issue_grant,
    list_tickets,
    receipt_state,
    release_ticket,
    reserve_ticket,
    result_for_access,
)
from platezhok.presentation.cases import CaseView, Investigator, run_case
from platezhok.presentation.support_page import missing_page, portal_script, render_support_page


class TicketBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str
    order_ref: str = ""


class ReceiptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: str = Field(min_length=20, max_length=200)


class TicketCreated(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: str


class ReceiptView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str


class ExchangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=200)


class ExchangeView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_token: str
    expires_at: datetime


class CapabilityView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    fragment: str
    expires_at: datetime


class SupportResultView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    state: str
    outcome: str | None
    public_answer: str | None


class SupportCaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str


class SupportCaseView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: uuid.UUID
    state: str


class OperatorTicket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    claimed_order_ref: str
    state: str
    message: str
    created_at: datetime


class TicketList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tickets: list[OperatorTicket]


class TicketInvestigateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str


class HitLimiter:
    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        recent = [item for item in self._hits.get(key, []) if now - item < 600]
        if len(recent) >= self._limit:
            self._hits[key] = recent
            return False
        recent.append(now)
        self._hits[key] = recent
        return True


def register_support(
    app: FastAPI,
    router: APIRouter,
    session_factory: sessionmaker[Session],
    settings: AccessSettings,
    investigators: Investigator | None,
) -> None:
    origins = frame_origins(settings.support_frame_origins)
    limiter = HitLimiter(120)

    def host_of(request: Request) -> str:
        if request.client is None:
            return "unknown"
        return request.client.host[:64]

    def require_slot(request: Request, kind: str) -> None:
        if not limiter.allow(f"{kind}:{host_of(request)}"):
            raise OrderError("support_limited")

    def shop_for_slug(session: Session, slug: str) -> Shop:
        try:
            checked = shop_slug(slug)
        except ValueError:
            raise OrderError("not_found") from None
        shop = session.scalar(select(Shop).where(Shop.slug == checked))
        if shop is None:
            raise OrderError("not_found")
        return shop

    @app.get("/support/portal.js")
    def support_script() -> Response:
        return Response(portal_script(), media_type="text/javascript; charset=utf-8")

    @app.get("/support/{slug}")
    def support_page(slug: str) -> HTMLResponse:
        try:
            checked = shop_slug(slug)
        except ValueError:
            return HTMLResponse(missing_page(), status_code=404)
        with unit(session_factory) as session:
            shop = session.scalar(select(Shop).where(Shop.slug == checked))
        if shop is None:
            return HTMLResponse(missing_page(), status_code=404)
        page, policy = render_support_page(checked, origins)
        return HTMLResponse(page, headers={"Content-Security-Policy": policy})

    @router.post("/support/{slug}/tickets", response_model=TicketCreated, status_code=201)
    def open_ticket(slug: str, body: TicketBody, request: Request) -> TicketCreated:
        require_slot(request, "ticket")
        try:
            message = clean_message(body.message)
            claimed = claimed_ref(body.order_ref)
        except ValueError:
            raise OrderError("invalid_request") from None
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            shop = shop_for_slug(session, slug)
            receipt = create_ticket(session, shop.id, message, claimed, now)
            add_audit(session, shop.id, "public", "ticket_opened", None, None, now)
        return TicketCreated(receipt=receipt)

    @router.post("/support/{slug}/receipts", response_model=ReceiptView)
    def read_receipt(slug: str, body: ReceiptBody, request: Request) -> ReceiptView:
        require_slot(request, "receipt")
        with unit(session_factory) as session:
            shop = shop_for_slug(session, slug)
            state = receipt_state(session, shop.id, body.receipt)
        return ReceiptView(state=state)

    @router.post("/support/capabilities/exchange", response_model=ExchangeView)
    def exchange(body: ExchangeBody, request: Request) -> ExchangeView:
        require_slot(request, "exchange")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            payload = exchange_grant(session, body.token, now)
        return ExchangeView.model_validate(payload)

    @router.get("/support/result", response_model=SupportResultView)
    def buyer_result(request: Request) -> SupportResultView:
        token = _bearer(request)
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            payload = result_for_access(session, token, now)
        return SupportResultView.model_validate(payload)

    @router.get("/support/tickets", response_model=TicketList)
    def operator_tickets(request: Request) -> TicketList:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, _record = _operator(session, request, now)
            rows = list_tickets(session, user.shop_id)
        return TicketList.model_validate({"tickets": rows})

    @router.post("/support/tickets/{ticket_id}/investigate", response_model=CaseView)
    async def investigate_ticket(
        ticket_id: uuid.UUID,
        body: TicketInvestigateBody,
        request: Request,
    ) -> CaseView:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = _operator_write(session, request, now)
            profile = _require_profile(session, record)
            message = reserve_ticket(session, user.shop_id, ticket_id)
            order, row_id, shop_id = order_scope(session, profile.id, body.order_id.strip())
            shop = session.get(Shop, shop_id)
            if shop is None:
                raise OrderError("not_found")
            policy = RefundPolicy(
                shop.currency,
                shop.refund_max_minor,
                shop.refund_requires_current_snapshot,
            )
            actor = user.username
            profile_id = profile.id
        try:
            view = await run_case(
                session_factory,
                shop_id=shop_id,
                profile_id=profile_id,
                actor=actor,
                order=order,
                order_row_id=row_id,
                policy=policy,
                message=message,
                investigator=investigators,
                now=now,
            )
        except OrderError:
            with unit(session_factory) as session:
                release_ticket(session, shop_id, ticket_id)
            raise
        with unit(session_factory) as session:
            finish_ticket(session, shop_id, ticket_id)
        return view

    @router.post("/orders/{order_id}/support-capability", response_model=CapabilityView)
    def operator_capability(order_id: str, request: Request) -> CapabilityView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = _operator_write(session, request, now)
            profile = _require_profile(session, record)
            _order, row_id, shop_id = order_scope(session, profile.id, order_id.strip())
            payload = issue_grant(
                session,
                shop_id=shop_id,
                profile_id=profile.id,
                order_row_id=row_id,
                now=now,
            )
            add_audit(
                session,
                shop_id,
                user.username,
                "capability_issued",
                profile.id,
                order_id.strip()[:64],
                now,
            )
        return CapabilityView.model_validate(payload)

    @router.post(
        "/integration/orders/{order_id}/support-capability",
        response_model=CapabilityView,
    )
    def integration_capability(order_id: str, request: Request) -> CapabilityView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            profile = profile_for_key(session, _bearer(request))
            _order, row_id, shop_id = order_scope(session, profile.id, order_id.strip())
            payload = issue_grant(
                session,
                shop_id=shop_id,
                profile_id=profile.id,
                order_row_id=row_id,
                now=now,
            )
            add_audit(
                session,
                shop_id,
                f"integration:{profile.code}",
                "capability_issued",
                profile.id,
                order_id.strip()[:64],
                now,
            )
        return CapabilityView.model_validate(payload)

    @router.post(
        "/integration/orders/{order_id}/support-cases",
        response_model=SupportCaseView,
        status_code=201,
    )
    def integration_case(order_id: str, body: SupportCaseBody, request: Request) -> SupportCaseView:
        try:
            message = clean_message(body.message)
        except ValueError:
            raise OrderError("invalid_request") from None
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            profile = profile_for_key(session, _bearer(request))
            _order, row_id, shop_id = order_scope(session, profile.id, order_id.strip())
            case_id = queue_support_case(
                session,
                shop_id=shop_id,
                profile_id=profile.id,
                order_row_id=row_id,
                message=message,
                now=now,
            )
            add_audit(
                session,
                shop_id,
                f"integration:{profile.code}",
                "support_case",
                profile.id,
                order_id.strip()[:64],
                now,
            )
        return SupportCaseView(case_id=case_id, state="waiting")

    @router.get(
        "/integration/orders/{order_id}/support-result",
        response_model=SupportResultView,
    )
    def integration_result(order_id: str, request: Request) -> SupportResultView:
        with unit(session_factory) as session:
            profile = profile_for_key(session, _bearer(request))
            _order, row_id, _shop_id = order_scope(session, profile.id, order_id.strip())
            row = session.get(OrderRow, row_id)
            if row is None:
                raise OrderError("not_found")
            payload = case_result(session, row)
        return SupportResultView.model_validate(payload)


def _bearer(request: Request) -> str:
    from platezhok.presentation.routes import bearer

    return bearer(request)


def _operator(session: Session, request: Request, now: datetime):
    from platezhok.infrastructure.identity import current_operator
    from platezhok.presentation.routes import COOKIE

    return current_operator(session, request.cookies.get(COOKIE, ""), now)


def _operator_write(session: Session, request: Request, now: datetime):
    from platezhok.presentation.routes import operator_write

    return operator_write(session, request, now)


def _require_profile(session: Session, record):
    from platezhok.infrastructure.identity import require_profile

    return require_profile(session, record, None)

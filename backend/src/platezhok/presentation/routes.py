import threading
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.payments import PaymentCreator
from platezhok.config import AccessSettings
from platezhok.domain.csv_import import CSV_MAX_BYTES, CsvDocument, csv_template
from platezhok.domain.enums import OrderSource
from platezhok.domain.errors import CsvRejected, OrderError
from platezhok.domain.investigation import clean_message
from platezhok.domain.orders import OrderContext, OrderDraft, RefundPolicy
from platezhok.infrastructure.checkout import CheckoutGateway, execute_recovery, refresh_payment
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.execution import RefundGateway
from platezhok.infrastructure.identity import (
    add_audit,
    check_csrf,
    close_session,
    current_operator,
    open_session,
    profile_for_key,
    profiles_for,
    require_profile,
    select_profile,
)
from platezhok.infrastructure.mcp_gateway import (
    default_payment_writer,
    default_reader,
    default_refund_writer,
)
from platezhok.infrastructure.models import Shop
from platezhok.infrastructure.orders import (
    apply_upsert,
    commit_csv,
    explain_csv,
    get_order,
    list_orders,
    order_scope,
)
from platezhok.presentation.cases import CaseView, Investigator, read_case, run_case, run_existing
from platezhok.presentation.demo import register_demo
from platezhok.presentation.desk import McpCheck, register_desk
from platezhok.presentation.reconciliation import (
    ReaderFactory,
    ReconciliationView,
    run_reconciliation,
)
from platezhok.presentation.refunds import (
    DecisionBody,
    ProposalCard,
    WriterFactory,
    approve_refund,
    proposal_card,
)
from platezhok.presentation.refunds import ReaderFactory as RefundReaderFactory
from platezhok.presentation.support import register_support

PaymentWriterFactory = Callable[[], AbstractAsyncContextManager[PaymentCreator]]

COOKIE = "platezhok_session"
CSRF_COOKIE = "platezhok_csrf"
_STATUS = {
    "invalid_credentials": 401,
    "csrf_rejected": 403,
    "profile_scope": 403,
    "profile_required": 409,
    "not_found": 404,
    "duplicate_payment": 409,
    "duplicate_order": 422,
    "stale_revision": 409,
    "revision_conflict": 409,
    "revision_gap": 409,
    "invalid_order_id": 422,
    "invalid_customer": 422,
    "invalid_amount": 422,
    "invalid_currency": 422,
    "currency_mismatch": 422,
    "invalid_status": 422,
    "invalid_fulfillment": 422,
    "invalid_payment": 422,
    "invalid_revision": 422,
    "invalid_csv": 422,
    "invalid_header": 422,
    "invalid_row": 422,
    "unsafe_cell": 422,
    "too_many_rows": 422,
    "csv_too_large": 413,
    "login_limited": 429,
    "invalid_request": 422,
    "invalid_configuration": 500,
    "demo_mode": 409,
    "invalid_message": 422,
    "investigation_limited": 429,
    "mcp_unavailable": 503,
    "mcp_timeout": 504,
    "mutations_closed": 409,
    "already_decided": 409,
    "operation_limited": 409,
    "proposal_expired": 409,
    "stale_proposal": 409,
    "snapshot_stale": 409,
    "context_unconfirmed": 409,
    "not_refund": 409,
    "refund_failed": 409,
    "refund_unknown": 409,
    "stale": 409,
    "policy": 409,
    "incomplete": 409,
    "missing_url": 409,
    "partial": 409,
    "price_changed": 409,
    "not_allowed": 409,
    "ambiguous": 409,
    "unknown_status": 409,
    "payment_unknown": 409,
    "payment_failed": 409,
    "not_recovery": 409,
    "fulfillment": 409,
    "slug_taken": 409,
    "invalid_capability": 401,
    "not_waiting": 409,
    "support_limited": 429,
    "ticket_limited": 429,
}


class LoginLimiter:
    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}
        self._attempts: list[float] = []
        self._inflight = 0
        self._lock = threading.Lock()

    def allow(self, username: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._attempts = [item for item in self._attempts if now - item < 600]
            recent = [item for item in self._failures.get(username, []) if now - item < 600]
            if recent:
                self._failures[username] = recent
            else:
                self._failures.pop(username, None)
            if len(recent) >= 8 or len(self._attempts) >= 20 or self._inflight >= 1:
                return False
            self._attempts.append(now)
            self._inflight += 1
            return True

    def release(self) -> None:
        with self._lock:
            self._inflight = max(0, self._inflight - 1)

    def fail(self, username: str) -> None:
        with self._lock:
            self._failures.setdefault(username, []).append(time.monotonic())

    def clear(self, username: str) -> None:
        with self._lock:
            self._failures.pop(username, None)


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=3, max_length=32)
    password: SecretStr = Field(min_length=1, max_length=128)


class ProfileChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: uuid.UUID


class ProfileView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    code: str
    name: str


class SessionView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str
    active_profile_id: uuid.UUID | None
    profiles: list[ProfileView]


class OrderFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_ref: str
    amount_minor: int
    currency: str
    status: str
    fulfillment_status: str
    payment_ids: list[str] = Field(max_length=20)

    @field_validator("amount_minor")
    @classmethod
    def strict_amount(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("invalid_amount")
        return value


class ManualBody(OrderFields):
    order_id: str


class IntegrationBody(OrderFields):
    revision: int

    @field_validator("revision")
    @classmethod
    def strict_revision(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("invalid_revision")
        return value


class OrderContract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    customer_ref: str
    amount_minor: int
    currency: str
    status: str
    fulfillment_status: str
    payment_ids: list[str]
    revision: int
    updated_at: datetime


class OperatorOrder(OrderContract):
    source: str
    snapshot_state: str


class CsvRowView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line: int
    order_id: str
    customer_ref: str
    amount_minor: int | None
    currency: str
    payment_ids: list[str]
    revision: int | None
    errors: list[str]


class CsvPreviewView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    errors: list[str]
    rows: list[CsvRowView]


class ImportView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    imported: int
    stale: int


class CaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    message: str


def register_orders(
    app: FastAPI,
    session_factory: sessionmaker[Session],
    settings: AccessSettings,
    readers: ReaderFactory | None = None,
    investigators: Investigator | None = None,
    refund_readers: RefundReaderFactory | None = None,
    refund_writers: WriterFactory | None = None,
    payment_writers: PaymentWriterFactory | None = None,
    mcp_checks: McpCheck | None = None,
) -> None:
    limiter = LoginLimiter()
    router = APIRouter(prefix="/api/v1")
    secure = settings.app_mode == "live"

    def problem(exc: OrderError) -> JSONResponse:
        status = _STATUS.get(exc.code, 400)
        if isinstance(exc, CsvRejected) and isinstance(exc.document, CsvDocument):
            payload = preview_payload(exc.document)
            payload["error"] = exc.code
            return JSONResponse(status_code=status, content=payload)
        return JSONResponse(status_code=status, content={"error": exc.code})

    @app.exception_handler(OrderError)
    async def handle_order_error(request: Request, exc: OrderError) -> JSONResponse:
        return problem(exc)

    @app.exception_handler(RequestValidationError)
    async def hide_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"error": "invalid_request"})

    @router.post("/session")
    def login(body: LoginBody) -> JSONResponse:
        if not limiter.allow(body.username):
            raise OrderError("login_limited")
        now = datetime.now(UTC)
        try:
            try:
                with unit(session_factory) as session:
                    token, csrf = open_session(
                        session, body.username, body.password.get_secret_value(), now
                    )
                    user, record = current_operator(session, token, now)
                    add_audit(session, user.shop_id, user.username, "login", None, None, now)
                    view = SessionView.model_validate(
                        session_view(
                            user.username, record.active_profile_id, profiles_for(session, user)
                        )
                    ).model_dump(mode="json")
            except OrderError:
                limiter.fail(body.username)
                raise
            limiter.clear(body.username)
            response = JSONResponse(content={**view, "csrf_token": csrf})
            set_auth_cookies(response, token, csrf, secure)
            return response
        finally:
            limiter.release()

    @router.delete("/session")
    def logout(request: Request) -> JSONResponse:
        token = request.cookies.get(COOKIE, "")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = current_operator(session, token, now)
            check_csrf(record, request.headers.get("x-csrf-token", ""))
            close_session(session, token)
            add_audit(
                session, user.shop_id, user.username, "logout", record.active_profile_id, None, now
            )
        response = JSONResponse(content={"ok": True})
        clear_auth_cookies(response, secure)
        return response

    @router.get("/session", response_model=SessionView)
    def session_state(request: Request) -> SessionView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            return SessionView.model_validate(
                session_view(user.username, record.active_profile_id, profiles_for(session, user))
            )

    @router.post("/session/profile", response_model=SessionView)
    def choose_profile(body: ProfileChoice, request: Request) -> SessionView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = select_profile(session, user, record, body.profile_id)
            add_audit(
                session,
                user.shop_id,
                user.username,
                "select_profile",
                profile.id,
                profile.code,
                now,
            )
            return SessionView.model_validate(
                session_view(user.username, profile.id, profiles_for(session, user))
            )

    @router.get("/orders", response_model=list[OperatorOrder])
    def orders(request: Request, profile_id: uuid.UUID | None = None) -> list[OperatorOrder]:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            profile = require_profile(session, record, profile_id)
            return [operator_order(item) for item in list_orders(session, profile.id)]

    @router.post("/orders", response_model=OperatorOrder)
    def manual_order(body: ManualBody, request: Request) -> JSONResponse:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            saved, kind = apply_upsert(
                session,
                profile.id,
                draft_from(body.order_id, body, None),
                OrderSource.MANUAL,
                now,
            )
            add_audit(
                session,
                profile.shop_id,
                user.username,
                "manual_order",
                profile.id,
                saved.order_id,
                now,
            )
        payload = operator_order(saved).model_dump(mode="json")
        return JSONResponse(status_code=201 if kind == "create" else 200, content=payload)

    @router.get("/orders/template.csv")
    def template(request: Request) -> Response:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            current_operator(session, request.cookies.get(COOKIE, ""), now)
        return Response(content=csv_template(), media_type="text/csv; charset=utf-8")

    @router.post("/orders/import/preview", response_model=CsvPreviewView)
    async def preview(request: Request, file: UploadFile) -> CsvPreviewView:
        text = await read_csv(file)
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            return CsvPreviewView.model_validate(
                preview_payload(explain_csv(session, profile.id, text))
            )

    @router.post("/orders/import", response_model=ImportView)
    async def import_csv(request: Request, file: UploadFile) -> ImportView:
        text = await read_csv(file)
        now = datetime.now(UTC)
        try:
            with unit(session_factory) as session:
                user, record = operator_write(session, request, now)
                profile = require_profile(session, record, None)
                imported, stale = commit_csv(session, profile.id, text, user.id, now)
                add_audit(
                    session, profile.shop_id, user.username, "csv_import", profile.id, None, now
                )
        except CsvRejected as exc:
            mark_rejected(session_factory, request, exc.code)
            raise
        return ImportView(imported=imported, stale=stale)

    @router.put("/integration/orders/{external_id}")
    async def push_order(external_id: str, request: Request) -> JSONResponse:
        key = bearer(request)
        try:
            body = IntegrationBody.model_validate(await request.json())
        except (ValidationError, ValueError):
            raise OrderError("invalid_request") from None
        now = datetime.now(UTC)
        try:
            with unit(session_factory) as session:
                profile = profile_for_key(session, key)
                saved, kind = apply_upsert(
                    session,
                    profile.id,
                    draft_from(external_id, body, body.revision),
                    OrderSource.API,
                    now,
                )
                add_audit(
                    session,
                    profile.shop_id,
                    f"integration:{profile.code}",
                    "push_order",
                    profile.id,
                    saved.order_id,
                    now,
                )
        except OrderError as exc:
            if exc.code == "stale_revision":
                mark_stale_push(session_factory, key, external_id)
            raise
        payload = contract(saved).model_dump(mode="json")
        return JSONResponse(status_code=201 if kind == "create" else 200, content=payload)

    @router.get("/integration/orders/{external_id}", response_model=OrderContract)
    def read_order(external_id: str, request: Request) -> OrderContract:
        key = bearer(request)
        with unit(session_factory) as session:
            profile = profile_for_key(session, key)
            return contract(get_order(session, profile.id, external_id))

    @router.post("/orders/{order_id}/reconciliation", response_model=ReconciliationView)
    async def reconcile_order(order_id: str, request: Request) -> ReconciliationView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            order, row_id, shop_id = order_scope(session, profile.id, order_id)
            actor = user.username
            profile_id = profile.id
        return await run_reconciliation(
            session_factory,
            readers or default_reader,
            order,
            row_id,
            shop_id,
            actor,
            profile_id,
            now,
        )

    @router.post("/cases", response_model=CaseView)
    async def open_case(body: CaseBody, request: Request) -> JSONResponse:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            try:
                message = clean_message(body.message)
            except ValueError:
                raise OrderError("invalid_message") from None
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
        return JSONResponse(status_code=201, content=view.model_dump(mode="json"))

    @router.post("/cases/{case_id}/investigate", response_model=CaseView)
    async def investigate_case(case_id: uuid.UUID, request: Request) -> CaseView:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            shop = session.get(Shop, user.shop_id)
            if shop is None:
                raise OrderError("not_found")
            policy = RefundPolicy(
                shop.currency,
                shop.refund_max_minor,
                shop.refund_requires_current_snapshot,
            )
            actor = user.username
            profile_id = profile.id
        return await run_existing(
            session_factory,
            case_id=case_id,
            profile_id=profile_id,
            actor=actor,
            policy=policy,
            investigator=investigators,
            now=now,
        )

    @router.get("/cases/{case_id}", response_model=CaseView)
    def get_case(case_id: uuid.UUID, request: Request) -> CaseView:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            profile = require_profile(session, record, None)
            return read_case(session, case_id, profile.id)

    @router.post("/proposals/{proposal_id}/approve", response_model=ProposalCard)
    async def approve_proposal(
        proposal_id: uuid.UUID,
        body: DecisionBody,
        request: Request,
    ) -> ProposalCard:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            actor = user.username
            profile_id = profile.id
        if RefundGateway(session_factory).kind(proposal_id, profile_id) == "recovery":
            async with (refund_readers or default_reader)() as reader:
                async with (payment_writers or default_payment_writer)() as writer:
                    payload = await execute_recovery(
                        CheckoutGateway(session_factory),
                        reader,
                        writer,
                        proposal_id,
                        profile_id=profile_id,
                        actor=actor,
                        version=body.version,
                        context_current=body.context_current,
                        now=now,
                    )
            return ProposalCard.model_validate(payload)
        return await approve_refund(
            session_factory,
            refund_readers or default_reader,
            refund_writers or default_refund_writer,
            proposal_id,
            profile_id=profile_id,
            actor=actor,
            version=body.version,
            context_current=body.context_current,
            now=now,
        )

    @router.post("/proposals/{proposal_id}/reject", response_model=ProposalCard)
    def reject_proposal(
        proposal_id: uuid.UUID,
        body: DecisionBody,
        request: Request,
    ) -> ProposalCard:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            actor = user.username
            profile_id = profile.id
        RefundGateway(session_factory).reject(
            proposal_id,
            profile_id=profile_id,
            actor=actor,
            version=body.version,
            now=now,
        )
        return proposal_card(session_factory, proposal_id, profile_id)

    @router.post("/proposals/{proposal_id}/clarification", response_model=ProposalCard)
    def clarify_proposal(
        proposal_id: uuid.UUID,
        body: DecisionBody,
        request: Request,
    ) -> ProposalCard:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            actor = user.username
            profile_id = profile.id
        RefundGateway(session_factory).clarify(
            proposal_id,
            profile_id=profile_id,
            actor=actor,
            version=body.version,
            now=now,
        )
        return proposal_card(session_factory, proposal_id, profile_id)

    @router.get("/proposals/{proposal_id}", response_model=ProposalCard)
    def read_proposal(proposal_id: uuid.UUID, request: Request) -> ProposalCard:
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
            profile = require_profile(session, record, None)
            profile_id = profile.id
        return proposal_card(session_factory, proposal_id, profile_id)

    @router.post("/proposals/{proposal_id}/refresh", response_model=ProposalCard)
    async def refresh_proposal(
        proposal_id: uuid.UUID,
        request: Request,
    ) -> ProposalCard:
        if settings.app_mode == "demo":
            raise OrderError("demo_mode")
        now = datetime.now(UTC)
        with unit(session_factory) as session:
            _user, record = operator_write(session, request, now)
            profile = require_profile(session, record, None)
            profile_id = profile.id
        async with (refund_readers or default_reader)() as reader:
            payload = await refresh_payment(
                CheckoutGateway(session_factory),
                reader,
                proposal_id,
                profile_id=profile_id,
                now=now,
            )
        return ProposalCard.model_validate(payload)

    register_demo(router)
    register_desk(router, session_factory, settings, mcp_checks)
    register_support(app, router, session_factory, settings, investigators)
    app.include_router(router)


def operator_write(session: Session, request: Request, now: datetime):
    user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
    check_csrf(record, request.headers.get("x-csrf-token", ""))
    return user, record


def bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme != "Bearer" or not value or value != value.strip() or len(value) > 256:
        raise OrderError("invalid_credentials")
    return value


def draft_from(order_id: str, body: OrderFields, revision: int | None) -> OrderDraft:
    return OrderDraft(
        order_id=order_id.strip(),
        customer_ref=body.customer_ref.strip(),
        amount_minor=body.amount_minor,
        currency=body.currency.strip().upper(),
        status=body.status.strip().lower(),
        fulfillment_status=body.fulfillment_status.strip().lower(),
        payment_ids=tuple(item.strip() for item in body.payment_ids),
        revision=revision,
    )


def contract(order: OrderContext) -> OrderContract:
    return OrderContract(
        order_id=order.order_id,
        customer_ref=order.customer_ref,
        amount_minor=order.amount_minor,
        currency=order.currency,
        status=order.status,
        fulfillment_status=order.fulfillment_status,
        payment_ids=list(order.payment_ids),
        revision=order.revision,
        updated_at=order.updated_at,
    )


def operator_order(order: OrderContext) -> OperatorOrder:
    base = contract(order).model_dump()
    return OperatorOrder(**base, source=order.source, snapshot_state=order.snapshot_state)


def session_view(username: str, active: uuid.UUID | None, profiles) -> dict[str, object]:
    return {
        "username": username,
        "active_profile_id": active,
        "profiles": [
            {"id": profile.id, "code": profile.code, "name": profile.name} for profile in profiles
        ],
    }


def preview_payload(document: CsvDocument) -> dict[str, object]:
    return {
        "ok": document.ok,
        "errors": list(document.errors),
        "rows": [
            {
                "line": row.line,
                "order_id": row.order_id,
                "customer_ref": row.customer_ref,
                "amount_minor": row.amount_minor,
                "currency": row.currency,
                "payment_ids": list(row.payment_ids),
                "revision": row.revision,
                "errors": list(row.errors),
            }
            for row in document.rows
        ],
    }


async def read_csv(upload: UploadFile) -> str:
    raw = await upload.read(CSV_MAX_BYTES + 1)
    if len(raw) > CSV_MAX_BYTES:
        raise OrderError("csv_too_large")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise OrderError("invalid_csv") from exc


def set_auth_cookies(response: JSONResponse, token: str, csrf: str, secure: bool) -> None:
    response.set_cookie(
        COOKIE,
        token,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=12 * 3600,
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=12 * 3600,
    )


def clear_auth_cookies(response: JSONResponse, secure: bool) -> None:
    response.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=secure, httponly=False, samesite="lax")


def mark_stale_push(session_factory: sessionmaker[Session], key: str, external_id: str) -> None:
    now = datetime.now(UTC)
    with unit(session_factory) as session:
        profile = profile_for_key(session, key)
        add_audit(
            session,
            profile.shop_id,
            f"integration:{profile.code}",
            "stale_import",
            profile.id,
            external_id,
            now,
        )


def mark_rejected(session_factory: sessionmaker[Session], request: Request, code: str) -> None:
    now = datetime.now(UTC)
    with unit(session_factory) as session:
        user, record = current_operator(session, request.cookies.get(COOKIE, ""), now)
        if record.active_profile_id is None:
            return
        add_audit(
            session,
            user.shop_id,
            user.username,
            "stale_import" if code == "stale_revision" else "csv_rejected",
            record.active_profile_id,
            None,
            now,
        )

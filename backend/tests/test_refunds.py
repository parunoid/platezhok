import os
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from platezhok.application.reads import PaymentRead, RefundList, RefundRead, ToolReply
from platezhok.application.reconciliation import ReadFailure
from platezhok.application.refunds import (
    RefundCommand,
    RefundCreated,
    RefundRejected,
    RefundUnclear,
)
from platezhok.domain.errors import OrderError
from platezhok.domain.refunds import CARD_NOTICE, marker_for, refund_arguments
from platezhok.domain.settlement import PaymentFact, RefundFact
from platezhok.infrastructure.db import SqlAlchemyProbe
from platezhok.infrastructure.execution import RefundGateway, execute_approval, reconcile_executing
from platezhok.infrastructure.mcp_gateway import McpRefundWriter
from platezhok.infrastructure.models import (
    AuditEvent,
    Base,
    CaseRow,
    Operation,
    OrderPayment,
    OrderRow,
    Profile,
    Proposal,
    Shop,
)
from platezhok.presentation.app import create_app

PAY = "11111111-1111-4111-8111-111111111111"
REFUND_ID = "22222222-2222-4222-8222-222222222222"
NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class Reader:
    def __init__(self, payment: PaymentFact | None, refunds: tuple[RefundFact, ...] = ()) -> None:
        self.payment = payment
        self.refunds = refunds
        self.complete = True
        self.fail: str | None = None

    async def get_payment(self, payment_id: str) -> PaymentRead:
        if self.fail:
            raise ReadFailure(self.fail, ())
        return PaymentRead(self.payment, None, ())

    async def list_refunds(self, payment_id: str) -> RefundList:
        if self.fail:
            raise ReadFailure(self.fail, ())
        return RefundList(self.refunds, self.complete, None, ())

    async def get_refund(self, refund_id: str) -> RefundRead:
        if self.fail:
            raise ReadFailure(self.fail, ())
        found = next(item for item in self.refunds if item.refund_id == refund_id)
        return RefundRead(found, None, ())

    async def list_payments(self, allowed: frozenset[str]) -> None:
        raise AssertionError(allowed)


class Writer:
    def __init__(self, status: str = "pending", error: Exception | None = None) -> None:
        self.status = status
        self.error = error
        self.calls: list[RefundCommand] = []

    async def create_refund(self, command: RefundCommand) -> RefundCreated:
        self.calls.append(command)
        if self.error is not None:
            raise self.error
        return RefundCreated(
            REFUND_ID,
            command.payment_id,
            self.status,
            command.amount_minor,
            "RUB",
            7,
        )


class Caller:
    def __init__(self, reply: ToolReply | None = None, error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, name: str, arguments: dict[str, object]) -> ToolReply:
        self.calls.append((name, arguments))
        if self.error is not None:
            raise self.error
        assert self.reply is not None
        return self.reply


def factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def seed(
    session_factory,
    *,
    source: str = "api",
    revision: int = 3,
    amount: int = 10000,
    snapshot: str = "current",
    payment_id: str = PAY,
    proposal_amount: int = 2500,
    expires: datetime | None = None,
    max_amount: int | None = None,
    require_current: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    shop_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    order_id = uuid.uuid4()
    case_id = uuid.uuid4()
    proposal_id = uuid.uuid4()
    with session_factory() as session:
        session.add(
            Shop(
                id=shop_id,
                name="Магазин",
                slug=f"shop-{shop_id.hex[:8]}",
                currency="RUB",
                refund_max_minor=max_amount,
                refund_requires_current_snapshot=require_current,
                created_at=NOW,
            )
        )
        session.flush()
        session.add(
            Profile(
                id=profile_id,
                shop_id=shop_id,
                code="alpha",
                name="Альфа",
                integration_key_hash="hash",
                created_at=NOW,
            )
        )
        session.flush()
        session.add(
            OrderRow(
                id=order_id,
                shop_id=shop_id,
                profile_id=profile_id,
                external_id="order-1",
                customer_ref="customer-1",
                amount_minor=amount,
                currency="RUB",
                status="paid",
                fulfillment_status="fulfilled",
                revision=revision,
                source=source,
                snapshot_state=snapshot,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            OrderPayment(
                id=uuid.uuid4(),
                shop_id=shop_id,
                order_id=order_id,
                payment_id=payment_id,
                position=0,
            )
        )
        session.flush()
        session.add(
            CaseRow(
                id=case_id,
                shop_id=shop_id,
                profile_id=profile_id,
                order_id=order_id,
                state="open",
                message="верните",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            Proposal(
                id=proposal_id,
                case_id=case_id,
                shop_id=shop_id,
                order_id=order_id,
                state="pending",
                version=1,
                payment_id=payment_id,
                amount_minor=proposal_amount,
                currency="RUB",
                order_revision=revision,
                order_amount_minor=amount,
                order_source=source,
                snapshot_state=snapshot,
                created_at=NOW,
                expires_at=expires or NOW + timedelta(hours=24),
                fingerprint="ab" * 32,
            )
        )
        session.commit()
    return proposal_id, profile_id, order_id


def paid(amount: int = 10000) -> PaymentFact:
    return PaymentFact(PAY, "succeeded", amount, "RUB")


async def approve(
    session_factory,
    reader: Reader,
    writer: Writer,
    proposal_id,
    profile_id,
    **kwargs,
):
    return await execute_approval(
        RefundGateway(session_factory),
        reader,
        writer,
        proposal_id,
        profile_id=profile_id,
        actor="owner",
        version=kwargs.get("version", 1),
        context_current=kwargs.get("context_current", False),
        now=kwargs.get("now", NOW),
    )


def test_refund_arguments_omit_receipt_and_format_kopecks() -> None:
    marker = marker_for(uuid.UUID(REFUND_ID))
    arguments = refund_arguments(PAY, 2500, marker)
    assert arguments == {
        "payment_id": PAY,
        "amount": {"currency": "RUB", "value": "25.00"},
        "description": marker,
    }
    assert "receipt" not in arguments


async def test_writer_calls_create_refund_once_and_rejects_a_foreign_description() -> None:
    marker = marker_for(uuid.UUID(REFUND_ID))
    command = RefundCommand(PAY, 2500, marker)
    body = {
        "id": REFUND_ID,
        "payment_id": PAY,
        "status": "pending",
        "created_at": "2026-12-05T12:00:00.000Z",
        "amount": {"value": "25.00", "currency": "RUB"},
    }
    caller = Caller(ToolReply(False, body, None, 4))
    created = await McpRefundWriter(caller).create_refund(command)
    assert created.status == "pending"
    assert caller.calls == [("create_refund", command.arguments())]
    assert "receipt" not in caller.calls[0][1]
    foreign = {**body, "description": "other"}
    bad = Caller(ToolReply(False, foreign, None, 4))
    with pytest.raises(RefundUnclear):
        await McpRefundWriter(bad).create_refund(command)
    assert len(bad.calls) == 1
    failed = Caller(ToolReply(True, {"message": "no"}, None, 3))
    with pytest.raises(RefundRejected) as rejected:
        await McpRefundWriter(failed).create_refund(command)
    assert rejected.value.code == "tool_error"
    assert len(failed.calls) == 1
    timed = Caller(error=TimeoutError())
    with pytest.raises(RefundUnclear) as unclear:
        await McpRefundWriter(timed).create_refund(command)
    assert unclear.value.code == "mcp_timeout"
    assert len(timed.calls) == 1


async def test_double_click_reserves_one_operation() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory)
    writer = Writer()
    card = await approve(session_factory, Reader(paid()), writer, proposal_id, profile_id)
    assert card["operation_state"] == "succeeded"
    assert card["remote_status"] == "pending"
    assert card["notice"] == CARD_NOTICE
    assert "не подтверждается" in str(card["notice"])
    assert "customer_ref" not in card
    with pytest.raises(OrderError) as second:
        await approve(session_factory, Reader(paid()), writer, proposal_id, profile_id)
    assert second.value.code == "already_decided"
    assert len(writer.calls) == 1
    with session_factory() as session:
        proposal = session.get(Proposal, proposal_id)
        assert proposal is not None
        assert proposal.state == "approved"
        assert proposal.payment_id == PAY
        assert proposal.amount_minor == 2500
        assert proposal.fingerprint == "ab" * 32
        assert proposal.version == 1
        assert session.scalar(select(func.count()).select_from(Operation)) == 1
        audit = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "proposal_approved")
        ).one()
        assert audit.subject == str(proposal_id)
        assert audit.actor == "owner"


async def test_changed_revision_and_pending_refund_become_stale_without_a_write() -> None:
    session_factory = factory()
    proposal_id, profile_id, order_id = seed(session_factory)
    writer = Writer()

    class Move(Reader):
        async def get_payment(self, payment_id: str) -> PaymentRead:
            with session_factory() as session:
                row = session.get(OrderRow, order_id)
                assert row is not None
                row.revision = 4
                session.commit()
            return await super().get_payment(payment_id)

    with pytest.raises(OrderError) as stale:
        await approve(session_factory, Move(paid()), writer, proposal_id, profile_id)
    assert stale.value.code == "stale"
    assert writer.calls == []
    held = factory()
    held_id, held_profile, _order = seed(held)
    held_writer = Writer()
    pending = RefundFact(REFUND_ID, PAY, "pending", 8000, "RUB")
    with pytest.raises(OrderError) as blocked:
        await approve(held, Reader(paid(), (pending,)), held_writer, held_id, held_profile)
    assert blocked.value.code == "stale"
    assert held_writer.calls == []
    with held() as session:
        proposal = session.get(Proposal, held_id)
        operation = session.scalars(select(Operation)).one()
        assert proposal is not None and proposal.state == "stale"
        assert operation.state == "failed"
        assert operation.reason == "stale"


async def test_timeout_is_unknown_and_a_second_approval_does_not_write() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory)
    writer = Writer(error=RefundUnclear("mcp_timeout", 0))
    with pytest.raises(OrderError) as unclear:
        await approve(session_factory, Reader(paid()), writer, proposal_id, profile_id)
    assert unclear.value.code == "refund_unknown"
    with pytest.raises(OrderError) as second:
        await approve(session_factory, Reader(paid()), writer, proposal_id, profile_id)
    assert second.value.code == "already_decided"
    assert len(writer.calls) == 1
    with session_factory() as session:
        operation = session.scalars(select(Operation)).one()
        assert operation.state == "unknown"
        assert operation.reason == "mcp_timeout"


async def test_tool_error_is_failed_without_a_second_call() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory)
    writer = Writer(error=RefundRejected("tool_error", 5))
    with pytest.raises(OrderError) as failed:
        await approve(session_factory, Reader(paid()), writer, proposal_id, profile_id)
    assert failed.value.code == "refund_failed"
    with pytest.raises(OrderError) as second:
        await approve(session_factory, Reader(paid()), writer, proposal_id, profile_id)
    assert second.value.code == "already_decided"
    assert len(writer.calls) == 1
    with session_factory() as session:
        operation = session.scalars(select(Operation)).one()
        assert operation.state == "failed"
        assert operation.reason == "tool_error"


async def test_read_timeout_does_not_write() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory)
    reader = Reader(paid())
    reader.fail = "mcp_timeout"
    writer = Writer()
    with pytest.raises(ReadFailure):
        await approve(session_factory, reader, writer, proposal_id, profile_id)
    assert writer.calls == []
    with session_factory() as session:
        proposal = session.get(Proposal, proposal_id)
        operation = session.scalars(select(Operation)).one()
        assert proposal is not None and proposal.state == "approved"
        assert operation.state == "failed"
        assert operation.reason == "mcp_timeout"


def test_reject_and_unconfirmed_manual_context_create_no_operation() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory, source="manual")
    gateway = RefundGateway(session_factory)
    with pytest.raises(OrderError) as missing:
        gateway.reserve(
            proposal_id,
            profile_id=profile_id,
            actor="owner",
            version=1,
            context_current=False,
            now=NOW,
        )
    assert missing.value.code == "context_unconfirmed"
    gateway.reject(proposal_id, profile_id=profile_id, actor="owner", version=1, now=NOW)
    with session_factory() as session:
        proposal = session.get(Proposal, proposal_id)
        assert proposal is not None and proposal.state == "rejected"
        assert session.scalars(select(Operation)).all() == []
    asked = factory()
    asked_id, asked_profile, _order = seed(asked)
    RefundGateway(asked).clarify(
        asked_id,
        profile_id=asked_profile,
        actor="owner",
        version=1,
        now=NOW,
    )
    with asked() as session:
        proposal = session.get(Proposal, asked_id)
        case = session.get(CaseRow, proposal.case_id) if proposal is not None else None
        assert proposal is not None and proposal.state == "pending"
        assert case is not None and case.state == "waiting"
        assert case.public_answer == "По заказу order-1 нужно уточнение."
        assert session.scalars(select(Operation)).all() == []


async def test_unknown_keeps_the_payment_locked_and_restart_reads_without_create() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory)
    gateway = RefundGateway(session_factory)
    reserved = gateway.reserve(
        proposal_id,
        profile_id=profile_id,
        actor="owner",
        version=1,
        context_current=False,
        now=NOW,
    )
    gateway.unknown(reserved, "mcp_timeout", 0, NOW)
    other = uuid.uuid4()
    with session_factory() as session:
        first = session.get(Proposal, proposal_id)
        assert first is not None
        session.add(
            Proposal(
                id=other,
                case_id=first.case_id,
                shop_id=first.shop_id,
                order_id=first.order_id,
                state="pending",
                version=1,
                payment_id=PAY,
                amount_minor=2500,
                currency="RUB",
                order_revision=3,
                order_amount_minor=10000,
                order_source="api",
                snapshot_state="current",
                created_at=NOW,
                expires_at=NOW + timedelta(hours=24),
                fingerprint="cd" * 32,
            )
        )
        session.commit()
    with pytest.raises(OrderError) as limited:
        gateway.reserve(
            other,
            profile_id=profile_id,
            actor="owner",
            version=1,
            context_current=False,
            now=NOW,
        )
    assert limited.value.code == "operation_limited"
    crashed = factory()
    crashed_id, crashed_profile, _order = seed(crashed)
    crashed_gateway = RefundGateway(crashed)
    stuck = crashed_gateway.reserve(
        crashed_id,
        profile_id=crashed_profile,
        actor="owner",
        version=1,
        context_current=False,
        now=NOW,
    )
    assert crashed_gateway.claim(stuck.operation_id, NOW) is True
    marker = marker_for(stuck.operation_id)
    fact = RefundFact(REFUND_ID, PAY, "succeeded", 2500, "RUB", marker)
    reader = Reader(paid(), (fact,))
    assert await reconcile_executing(crashed_gateway, reader, NOW) == 1
    with crashed() as session:
        operation = session.get(Operation, stuck.operation_id)
        assert operation is not None
        assert operation.state == "succeeded"
        assert operation.refund_id == REFUND_ID
        assert operation.remote_status == "succeeded"
    released = factory()
    released_id, released_profile, _order = seed(released)
    released_gateway = RefundGateway(released)
    hanging = released_gateway.reserve(
        released_id,
        profile_id=released_profile,
        actor="owner",
        version=1,
        context_current=False,
        now=NOW,
    )
    assert released_gateway.release_reserved(NOW) == 1
    with released() as session:
        operation = session.get(Operation, hanging.operation_id)
        assert operation is not None
        assert operation.state == "failed"
        assert operation.reason == "not_sent"


async def test_restart_leaves_executing_when_the_read_fails() -> None:
    session_factory = factory()
    proposal_id, profile_id, _order_id = seed(session_factory)
    gateway = RefundGateway(session_factory)
    reserved = gateway.reserve(
        proposal_id,
        profile_id=profile_id,
        actor="owner",
        version=1,
        context_current=False,
        now=NOW,
    )
    assert gateway.claim(reserved.operation_id, NOW) is True
    reader = Reader(paid())
    reader.fail = "mcp_unavailable"
    assert await reconcile_executing(gateway, reader, NOW) == 1
    with session_factory() as session:
        operation = session.get(Operation, reserved.operation_id)
        assert operation is not None and operation.state == "executing"


POSTGRES = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="TEST_DATABASE_URL is not set",
)


@pytest.fixture(scope="module")
def postgres():
    from alembic import command
    from alembic.config import Config

    config = Config(os.path.join(ROOT, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(ROOT, "alembic"))
    command.upgrade(config, "head")
    database = create_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
    yield database
    database.dispose()


def _postgres_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@POSTGRES
def test_concurrent_approvals_let_one_session_reserve(postgres) -> None:
    from sqlalchemy import text

    session_factory = _postgres_factory(postgres)
    with postgres.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE audit_events, operations, tool_invocations, investigation_runs, "
                "proposals, evidence, cases, order_payments, orders, import_batches, "
                "operator_sessions, profiles, users, shops RESTART IDENTITY CASCADE"
            )
        )
    proposal_id, profile_id, _order_id = seed(session_factory)
    gateway = RefundGateway(session_factory)
    barrier = threading.Barrier(2)
    codes: list[str] = []

    def attempt() -> None:
        barrier.wait()
        try:
            gateway.reserve(
                proposal_id,
                profile_id=profile_id,
                actor="owner",
                version=1,
                context_current=False,
                now=NOW,
            )
            codes.append("reserved")
        except OrderError as exc:
            codes.append(exc.code)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(codes) == ["already_decided", "reserved"]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Operation)) == 1


def _http_settings(mode: str = "local"):
    from pydantic import SecretStr
    from pydantic_settings import SettingsConfigDict

    from platezhok.config import AccessSettings

    class Isolated(AccessSettings):
        model_config = SettingsConfigDict(env_file=None, extra="ignore")

        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls,
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        ):
            return (init_settings,)

    return Isolated(
        app_mode=mode,
        operator_username="owner",
        operator_password=SecretStr("operator-test-password"),
        shop_name="Test",
        shop_slug="test-shop",
        shop_currency="RUB",
        integration_profiles="alpha|Альфа|alpha-integration-key;beta|Бета|beta-integration-keyx",
    )


@POSTGRES
def test_proposal_routes_require_session_and_csrf(postgres) -> None:
    from sqlalchemy import text

    session_factory = _postgres_factory(postgres)
    with postgres.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE audit_events, operations, tool_invocations, investigation_runs, "
                "proposals, evidence, cases, order_payments, orders, import_batches, "
                "operator_sessions, profiles, users, shops RESTART IDENTITY CASCADE"
            )
        )
    writer = Writer()
    reader = Reader(paid())

    @asynccontextmanager
    async def readers():
        yield reader

    @asynccontextmanager
    async def writers():
        yield writer

    app = create_app(
        SqlAlchemyProbe(session_factory),
        session_factory=session_factory,
        access_settings=_http_settings(),
        refund_readers=readers,
        refund_writers=writers,
    )
    with TestClient(app) as client:
        missing = client.post(
            "/api/v1/proposals/" + str(uuid.uuid4()) + "/approve",
            json={"version": 1},
        )
        assert missing.status_code == 401
        opened = client.post(
            "/api/v1/session",
            json={"username": "owner", "password": "operator-test-password"},
        )
        assert opened.status_code == 200
        csrf = opened.json()["csrf_token"]
        profile_id = opened.json()["profiles"][0]["id"]
        chosen = client.post(
            "/api/v1/session/profile",
            json={"profile_id": profile_id},
            headers={"X-CSRF-Token": csrf},
        )
        assert chosen.status_code == 200
        pushed = client.put(
            "/api/v1/integration/orders/order-1",
            json={
                "customer_ref": "customer-1",
                "amount_minor": 10000,
                "currency": "RUB",
                "status": "paid",
                "fulfillment_status": "fulfilled",
                "payment_ids": [PAY],
                "revision": 1,
            },
            headers={"Authorization": "Bearer alpha-integration-key"},
        )
        assert pushed.status_code == 201
        with session_factory() as session:
            order = session.scalars(select(OrderRow)).one()
            profile = session.get(Profile, order.profile_id)
            assert profile is not None
            case_id = uuid.uuid4()
            proposal_id = uuid.uuid4()
            session.add(
                CaseRow(
                    id=case_id,
                    shop_id=order.shop_id,
                    profile_id=profile.id,
                    order_id=order.id,
                    state="open",
                    message="верните",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
            session.add(
                Proposal(
                    id=proposal_id,
                    case_id=case_id,
                    shop_id=order.shop_id,
                    order_id=order.id,
                    state="pending",
                    version=1,
                    payment_id=PAY,
                    amount_minor=2500,
                    currency="RUB",
                    order_revision=1,
                    order_amount_minor=10000,
                    order_source="api",
                    snapshot_state="current",
                    created_at=NOW,
                    expires_at=datetime.now(UTC) + timedelta(hours=24),
                    fingerprint="ab" * 32,
                )
            )
            session.commit()
        bare = client.post(f"/api/v1/proposals/{proposal_id}/reject", json={"version": 1})
        assert bare.status_code == 403
        rejected = client.post(
            f"/api/v1/proposals/{proposal_id}/reject",
            json={"version": 1},
            headers={"X-CSRF-Token": csrf},
        )
        assert rejected.status_code == 200
        assert rejected.json()["state"] == "rejected"
        assert "customer_ref" not in rejected.json()
        with session_factory() as session:
            assert session.scalars(select(Operation)).all() == []
    demo = create_app(
        SqlAlchemyProbe(session_factory),
        session_factory=session_factory,
        access_settings=_http_settings("demo"),
        refund_readers=readers,
        refund_writers=writers,
    )
    with TestClient(demo) as client:
        opened = client.post(
            "/api/v1/session",
            json={"username": "owner", "password": "operator-test-password"},
        )
        csrf = opened.json()["csrf_token"]
        profile_id = opened.json()["profiles"][0]["id"]
        client.post(
            "/api/v1/session/profile",
            json={"profile_id": profile_id},
            headers={"X-CSRF-Token": csrf},
        )
        response = client.post(
            f"/api/v1/proposals/{proposal_id}/approve",
            json={"version": 1},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 409
        assert response.json()["error"] == "demo_mode"
        assert writer.calls == []

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from platezhok.application.payments import PaymentCommand, PaymentCreated, PaymentUnclear
from platezhok.application.reads import PaymentRead, ToolReply
from platezhok.application.reconciliation import ReadFailure
from platezhok.domain.errors import OrderError
from platezhok.domain.recovery import (
    classify_recovery,
    payment_arguments,
    payment_marker,
    safe_payment_url,
)
from platezhok.domain.settlement import PaymentFact
from platezhok.infrastructure.checkout import CheckoutGateway, execute_recovery, refresh_payment
from platezhok.infrastructure.mcp_gateway import McpPaymentWriter
from platezhok.infrastructure.models import (
    Base,
    CaseRow,
    OrderPayment,
    OrderRow,
    Profile,
    Proposal,
    Shop,
)

PAY = "11111111-1111-4111-8111-111111111111"
NEW = "44444444-4444-4444-8444-444444444444"
SAFE = (
    "https://yoomoney.ru/api-pages/v2/payment-confirm/epl"
    "?orderId=2419a771-000f-5000-9000-1edaf29243f2"
)
NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)


def factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def fact(
    status: str,
    amount: int = 10000,
    payment_id: str = PAY,
    url: str | None = None,
) -> PaymentFact:
    return PaymentFact(payment_id, status, amount, "RUB", url)


def classify(attempts: tuple[PaymentFact, ...], **overrides: object):
    values = {
        "order_amount_minor": 10000,
        "currency": "RUB",
        "order_status": "unpaid",
        "fulfillment_status": "pending",
        "source": "api",
        "snapshot_current": True,
        "require_current_snapshot": False,
        "attempts": attempts,
        "complete": True,
    }
    values.update(overrides)
    return classify_recovery(**values)


class Reader:
    def __init__(self, attempts: dict[str, PaymentFact]) -> None:
        self.attempts = attempts
        self.fail: str | None = None

    async def get_payment(self, payment_id: str) -> PaymentRead:
        if self.fail:
            raise ReadFailure(self.fail, ())
        found = self.attempts.get(payment_id)
        if found is None:
            return PaymentRead(None, "not_found", ())
        return PaymentRead(found, None, ())

    async def find_by_marker(self, marker: str):
        del marker
        from platezhok.application.payments import MarkerScan

        return MarkerScan((), True, None)


class Writer:
    def __init__(self, session_factory, status: str = "pending", url: str | None = SAFE) -> None:
        self.session_factory = session_factory
        self.status = status
        self.url = url
        self.calls: list[PaymentCommand] = []
        self.bound_during_call = False
        self.error: Exception | None = None

    async def create_payment(self, command: PaymentCommand) -> PaymentCreated:
        self.calls.append(command)
        with self.session_factory() as session:
            row = session.scalar(select(OrderPayment).where(OrderPayment.payment_id == NEW))
            self.bound_during_call = row is not None
        if self.error is not None:
            raise self.error
        return PaymentCreated(NEW, self.status, command.amount_minor, "RUB", 4, self.url)


def seed(session_factory, attempts: tuple[PaymentFact, ...], **proposal: object):
    shop_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    order_id = uuid.uuid4()
    case_id = uuid.uuid4()
    proposal_id = uuid.uuid4()
    amount = int(proposal.get("amount", 10000))
    payment_id = proposal.get("payment_id")
    with session_factory() as session:
        session.add(
            Shop(
                id=shop_id,
                name="Магазин",
                slug=f"shop-{shop_id.hex[:8]}",
                currency="RUB",
                refund_max_minor=None,
                refund_requires_current_snapshot=False,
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
                amount_minor=10000,
                currency="RUB",
                status="unpaid",
                fulfillment_status="pending",
                revision=2,
                source="api",
                snapshot_state="current",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        for index, item in enumerate(attempts):
            session.add(
                OrderPayment(
                    shop_id=shop_id,
                    order_id=order_id,
                    payment_id=item.payment_id,
                    position=index,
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
                message="оплата",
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
                payment_id=None if payment_id is None else str(payment_id),
                amount_minor=amount,
                currency="RUB",
                order_revision=2,
                order_amount_minor=10000,
                order_source="api",
                snapshot_state="current",
                kind="recovery",
                created_at=NOW,
                expires_at=NOW + timedelta(hours=24),
                fingerprint="ab" * 32,
            )
        )
        session.commit()
    return proposal_id, profile_id


async def run(session_factory, reader: Reader, writer: Writer, proposal_id, profile_id):
    return await execute_recovery(
        CheckoutGateway(session_factory),
        reader,
        writer,
        proposal_id,
        profile_id=profile_id,
        actor="owner",
        version=1,
        context_current=False,
        now=NOW,
    )


def test_safe_url_accepts_only_the_documented_payment_page() -> None:
    assert safe_payment_url(SAFE) == SAFE
    assert safe_payment_url("http://yoomoney.ru/api-pages/v2/payment-confirm/epl") is None
    assert safe_payment_url("https://evil.example/api-pages/v2/payment-confirm/epl") is None
    assert safe_payment_url("https://static.yoomoney.ru/api-pages/v2/payment-confirm/epl") is None
    userinfo = "https://user:pass@yoomoney.ru/api-pages/v2/payment-confirm/epl"
    assert safe_payment_url(userinfo) is None
    assert safe_payment_url("https://yoomoney.ru/page?id=1") is None
    arguments = payment_arguments(10000, payment_marker(uuid.UUID(NEW)))
    assert arguments["amount"] == {"currency": "RUB", "value": "100.00"}
    assert "receipt" not in arguments


def test_classify_canceled_pending_succeeded_partial_and_unknown() -> None:
    assert classify((fact("canceled"),)).kind == "create"
    pending = classify((fact("pending", url=SAFE),))
    assert pending.kind == "reuse"
    assert pending.payment_id == PAY
    assert classify((fact("pending"),)).reason == "missing_url"
    assert classify((fact("succeeded"),)).kind == "fulfill"
    assert classify((fact("succeeded", amount=4000),)).reason == "partial"
    assert classify((fact("processing"),)).reason == "unknown_status"
    duplicate = (fact("pending", url=SAFE), fact("pending", payment_id=NEW, url=SAFE))
    assert classify(duplicate).reason == "ambiguous"


async def test_canceled_attempt_creates_one_payment_and_binds_it_before_the_url() -> None:
    session_factory = factory()
    proposal_id, profile_id = seed(session_factory, (fact("canceled"),))
    writer = Writer(session_factory)
    card = await run(
        session_factory,
        Reader({PAY: fact("canceled")}),
        writer,
        proposal_id,
        profile_id,
    )
    assert writer.bound_during_call is False
    assert len(writer.calls) == 1
    assert "receipt" not in writer.calls[0].arguments()
    assert card["payment_id"] == NEW
    assert card["confirmation_url"] == SAFE
    assert card["paid"] is False
    assert card["remote_status"] == "pending"
    with pytest.raises(OrderError) as second:
        await run(
            session_factory,
            Reader({PAY: fact("canceled"), NEW: fact("pending", payment_id=NEW, url=SAFE)}),
            writer,
            proposal_id,
            profile_id,
        )
    assert second.value.code == "already_decided"
    assert len(writer.calls) == 1
    with session_factory() as session:
        bound = session.scalar(select(OrderPayment).where(OrderPayment.payment_id == NEW))
        proposal = session.get(Proposal, proposal_id)
        assert bound is not None
        assert proposal is not None and proposal.payment_id is None
        assert proposal.amount_minor == 10000


async def test_pending_link_is_reused_and_a_missing_url_creates_nothing() -> None:
    session_factory = factory()
    proposal_id, profile_id = seed(session_factory, (fact("pending", url=SAFE),), payment_id=PAY)
    writer = Writer(session_factory)
    card = await run(
        session_factory,
        Reader({PAY: fact("pending", url=SAFE)}),
        writer,
        proposal_id,
        profile_id,
    )
    assert writer.calls == []
    assert card["confirmation_url"] == SAFE
    assert card["paid"] is False
    missing_factory = factory()
    missing_id, missing_profile = seed(missing_factory, (fact("pending"),))
    missing_writer = Writer(missing_factory)
    with pytest.raises(OrderError) as missing:
        await run(
            missing_factory,
            Reader({PAY: fact("pending")}),
            missing_writer,
            missing_id,
            missing_profile,
        )
    assert missing.value.code == "missing_url"
    assert missing_writer.calls == []


async def test_succeeded_and_partial_do_not_start_a_payment() -> None:
    paid = factory()
    paid_id, paid_profile = seed(paid, (fact("succeeded"),))
    paid_writer = Writer(paid)
    with pytest.raises(OrderError) as covered:
        await run(paid, Reader({PAY: fact("succeeded")}), paid_writer, paid_id, paid_profile)
    assert covered.value.code == "fulfillment"
    assert paid_writer.calls == []
    partial = factory()
    partial_id, partial_profile = seed(partial, (fact("succeeded", amount=4000),))
    partial_writer = Writer(partial)
    with pytest.raises(OrderError) as short:
        await run(
            partial,
            Reader({PAY: fact("succeeded", amount=4000)}),
            partial_writer,
            partial_id,
            partial_profile,
        )
    assert short.value.code == "partial"
    assert partial_writer.calls == []
    unknown = factory()
    unknown_id, unknown_profile = seed(unknown, (fact("processing"),))
    unknown_writer = Writer(unknown)
    with pytest.raises(OrderError) as unclear:
        await run(
            unknown,
            Reader({PAY: fact("processing")}),
            unknown_writer,
            unknown_id,
            unknown_profile,
        )
    assert unclear.value.code == "unknown_status"
    assert unknown_writer.calls == []


async def test_timeout_is_unknown_and_blocks_a_second_recovery() -> None:
    session_factory = factory()
    proposal_id, profile_id = seed(session_factory, (fact("canceled"),))
    writer = Writer(session_factory)
    writer.error = PaymentUnclear("mcp_timeout", 0)
    with pytest.raises(OrderError) as unclear:
        await run(session_factory, Reader({PAY: fact("canceled")}), writer, proposal_id, profile_id)
    assert unclear.value.code == "payment_unknown"
    with pytest.raises(OrderError) as again:
        await run(session_factory, Reader({PAY: fact("canceled")}), writer, proposal_id, profile_id)
    assert again.value.code == "already_decided"
    assert len(writer.calls) == 1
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
                payment_id=None,
                amount_minor=10000,
                currency="RUB",
                order_revision=2,
                order_amount_minor=10000,
                order_source="api",
                snapshot_state="current",
                kind="recovery",
                created_at=NOW,
                expires_at=NOW + timedelta(hours=24),
                fingerprint="cd" * 32,
            )
        )
        session.commit()
    with pytest.raises(OrderError) as limited:
        CheckoutGateway(session_factory).reserve(
            other,
            profile_id=profile_id,
            actor="owner",
            version=1,
            context_current=False,
            now=NOW,
        )
    assert limited.value.code == "operation_limited"


async def test_refresh_does_not_call_the_payment_paid_before_succeeded() -> None:
    session_factory = factory()
    proposal_id, profile_id = seed(session_factory, (fact("canceled"),))
    writer = Writer(session_factory)
    reader = Reader({PAY: fact("canceled"), NEW: fact("pending", payment_id=NEW, url=SAFE)})
    await run(session_factory, reader, writer, proposal_id, profile_id)
    pending = await refresh_payment(
        CheckoutGateway(session_factory),
        reader,
        proposal_id,
        profile_id=profile_id,
        now=NOW,
    )
    assert pending["paid"] is False
    assert pending["confirmation_url"] == SAFE
    reader.attempts[NEW] = fact("succeeded", payment_id=NEW)
    paid = await refresh_payment(
        CheckoutGateway(session_factory),
        reader,
        proposal_id,
        profile_id=profile_id,
        now=NOW,
    )
    assert paid["paid"] is True
    assert paid["confirmation_url"] is None
    assert paid["remote_status"] == "succeeded"


async def test_writer_calls_create_payment_once_and_drops_a_foreign_url() -> None:
    marker = payment_marker(uuid.UUID(NEW))
    command = PaymentCommand(10000, marker)
    body = {
        "id": NEW,
        "status": "pending",
        "created_at": "2026-12-05T12:00:00.000Z",
        "amount": {"value": "100.00", "currency": "RUB"},
        "description": marker,
        "confirmation_url": "https://evil.example/pay",
    }

    class Caller:
        def __init__(self) -> None:
            self.calls = 0

        async def call(self, name: str, arguments: dict[str, object]) -> ToolReply:
            self.calls += 1
            assert name == "create_payment"
            assert "receipt" not in arguments
            return ToolReply(False, body, None, 3)

    caller = Caller()
    created = await McpPaymentWriter(caller).create_payment(command)
    assert created.payment_id == NEW
    assert created.confirmation_url is None
    assert caller.calls == 1
    timed = Caller()

    async def explode(name: str, arguments: dict[str, object]) -> ToolReply:
        timed.calls += 1
        raise TimeoutError

    timed.call = explode
    with pytest.raises(PaymentUnclear):
        await McpPaymentWriter(timed).create_payment(command)
    assert timed.calls == 1

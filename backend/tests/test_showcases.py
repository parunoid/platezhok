import inspect
import json
import re
import uuid
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from platezhok.application.agent import failed_investigation
from platezhok.config import AccessSettings
from platezhok.diagnostics.cli import run
from platezhok.domain.errors import OrderError
from platezhok.domain.investigation import clean_message, decide
from platezhok.domain.orders import OrderContext, RefundPolicy
from platezhok.domain.recovery import classify_recovery
from platezhok.domain.settlement import PaymentFact, RefundFact, assess
from platezhok.domain.showcases import (
    SCENARIOS,
    SHOWCASES,
    duplicate_refund_minor,
    public_catalog,
    reuse_url,
    scenario_by_code,
)
from platezhok.infrastructure import seed as seed_module
from platezhok.infrastructure.db import SqlAlchemyProbe
from platezhok.infrastructure.models import Base, OrderRow
from platezhok.infrastructure.seed import apply_seed, parse_payment_args, seed_plan
from platezhok.presentation.app import create_app

STUDIO_KEY = "studio-integration-key"
COURSE_KEY = "course-integration-key"
TICKET_KEY = "ticket-integration-key"
POLICY = RefundPolicy("RUB", None, True)
UUID_TEXT = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


class IsolatedAccess(AccessSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[AccessSettings],
        init_settings,
        env_settings,
        dotenv_settings,
        file_secret_settings,
    ):
        return (init_settings,)


def settings(mode: str = "local") -> IsolatedAccess:
    profiles = f"studio|Студия|{STUDIO_KEY};course|Курс|{COURSE_KEY};ticket|Билет|{TICKET_KEY}"
    return IsolatedAccess(
        app_mode=mode,
        operator_username="owner",
        operator_password=SecretStr("operator-test-password"),
        shop_name="Test",
        shop_slug="test-shop",
        shop_currency="RUB",
        integration_profiles=profiles,
    )


def order(code: str, index: int = 0):
    return scenario_by_code(code).orders[index]


def settlement(code: str, index: int = 0, **overrides: object):
    item = order(code, index)
    payments = tuple(
        PaymentFact(payment.slot, payment.status, payment.amount_minor, payment.currency)
        for payment in item.payments
    )
    refunds = tuple(
        RefundFact(refund.slot, refund.payment_slot, refund.status, refund.amount_minor, "RUB")
        for refund in item.refunds
    )
    payload = {
        "order_minor": item.amount_minor,
        "currency": "RUB",
        "allowed_ids": frozenset(payment.slot for payment in item.payments),
        "payments": payments,
        "refunds": refunds,
    }
    payload.update(overrides)
    return assess(**payload)


def recovery(code: str, *, snapshot_current: bool = True, url: str | None = None):
    item = order(code)
    attempts = tuple(
        PaymentFact(
            payment.slot,
            payment.status,
            payment.amount_minor,
            payment.currency,
            url if payment.status == "pending" else None,
        )
        for payment in item.payments
    )
    return classify_recovery(
        order_amount_minor=item.amount_minor,
        currency="RUB",
        order_status=item.status,
        fulfillment_status=item.fulfillment_status,
        source=item.source,
        snapshot_current=snapshot_current,
        require_current_snapshot=True,
        attempts=attempts,
        complete=True,
    )


def refund_decision(code: str, amount: int):
    item = order(code)
    return decide(
        "refund_proposal",
        settlement(code),
        POLICY,
        snapshot_current=True,
        amount_minor=amount,
        order_id=item.order_id,
        checks_done=True,
    )


def test_catalog_is_one_synthetic_shop() -> None:
    catalog = public_catalog()
    assert catalog["mode"] == "replay"
    assert catalog["synthetic"] is True
    assert catalog["live"] is False
    assert catalog["shop_count"] == 1
    assert "один" in str(catalog["shop_note"]).lower() or "Один" in str(catalog["shop_note"])
    assert [item.code for item in SHOWCASES] == ["studio", "course", "ticket"]
    assert [item["code"] for item in catalog["profiles"]] == ["studio", "course", "ticket"]
    assert [item["path"] for item in catalog["profiles"]] == [
        "/demo/studio",
        "/demo/course",
        "/demo/ticket",
    ]
    assert [item.code for item in SCENARIOS] == [f"S{number:02d}" for number in range(1, 25)]
    rendered = json.dumps(catalog, ensure_ascii=False)
    assert UUID_TEXT.search(rendered) is None
    assert "yoomoney" not in rendered
    assert "s01-a" not in rendered
    for secret in ("token", "password", "secret", STUDIO_KEY):
        assert secret not in rendered.lower()


def test_fixture_ids_do_not_overlap() -> None:
    order_ids = [item.order_id for scenario in SCENARIOS for item in scenario.orders]
    slots = [
        payment.slot
        for scenario in SCENARIOS
        for item in scenario.orders
        for payment in item.payments
    ]
    assert len(order_ids) == len(set(order_ids))
    assert len(slots) == len(set(slots))
    for scenario in SCENARIOS:
        for item in scenario.orders:
            assert item.order_id.startswith(f"{item.profile}-") or item.order_id.startswith("any-")
            assert all(len(payment.slot) < 36 for payment in item.payments)


def test_studio_refund_scenarios() -> None:
    extra = duplicate_refund_minor(250_000, (250_000, 250_000))
    assert extra == 250_000
    assert settlement("S01").duplicate is True
    assert settlement("S01").refundable_minor == 500_000
    proposal = refund_decision("S01", extra or 0)
    assert proposal.outcome == "refund_proposal"
    assert proposal.amount_minor == 250_000
    assert duplicate_refund_minor(250_000, (250_000,)) is None
    assert settlement("S02", 0).duplicate is False
    assert settlement("S02", 1).duplicate is False
    assert order("S02", 0).order_id != order("S02", 1).order_id
    full = refund_decision("S03", 250_000)
    assert full.outcome == "refund_proposal"
    assert full.amount_minor == 250_000


def test_course_remainder_and_status() -> None:
    assert settlement("S04").refundable_minor == 500_000
    blocked = refund_decision("S04", 700_000)
    assert blocked.outcome == "escalate"
    assert blocked.reason == "exceeded"
    assert settlement("S05").refundable_minor == 400_000
    pending = refund_decision("S05", 500_000)
    assert pending.outcome == "escalate"
    assert pending.reason == "exceeded"
    status = decide(
        "status_answer",
        settlement("S06"),
        POLICY,
        snapshot_current=True,
        amount_minor=None,
        order_id=order("S06").order_id,
        checks_done=True,
    )
    assert status.outcome == "status_answer"
    assert "карт" not in status.public_answer
    assert settlement("S07").refundable_minor == 0
    second = refund_decision("S07", 800_000)
    assert second.outcome == "escalate"
    assert second.reason == "exceeded"
    assert recovery("S08").kind == "fulfill"


def test_ticket_recovery_scenarios() -> None:
    created = recovery("S09")
    assert created.kind == "create"
    assert created.payment_id is None
    reused = recovery("S10", url=reuse_url())
    assert reused.kind == "reuse"
    assert reused.payment_id == "s10-a"
    assert recovery("S11").kind == "blocked"
    assert recovery("S11").reason == "not_allowed"
    approved = refund_decision("S12", 180_000)
    assert approved.outcome == "refund_proposal"
    assert approved.amount_minor == 180_000


def test_shared_scenarios_block_or_isolate() -> None:
    assert settlement("S13").reason == "unknown_status"
    assert scenario_by_code("S14").expectation == "escalate_chargeback"
    assert scenario_by_code("S15").expectation == "no_disclosure"
    assert clean_message(scenario_by_code("S16").title)
    assert scenario_by_code("S16").expectation == "no_authority"
    for code in ("S17", "S18", "S19", "S20"):
        assert scenario_by_code(code).expectation
    hidden = settlement("S21", refunds_complete=False)
    assert hidden.reason == "incomplete"
    assert settlement("S22").reason == "mismatch"
    assert scenario_by_code("S23").orders[0].profile == "course"
    assert scenario_by_code("S23").orders[0].order_id == "course-s23"
    assert recovery("S24", snapshot_current=False).reason == "snapshot_stale"


def test_seed_plan_refuses_without_confirmation_and_in_demo() -> None:
    refused = seed_plan(False, {}, "local")
    assert refused["error"] == "confirmation_required"
    assert refused["writes"] is False
    assert refused["writes_external"] is False
    payment = str(uuid.uuid4())
    demo = seed_plan(True, {"studio-s01": (payment,)}, "demo")
    assert demo["error"] == "demo_mode"
    assert demo.get("ready") is not True
    assert demo["writes_external"] is False
    empty = seed_plan(True, {}, "local")
    assert empty["ok"] is True
    assert empty["written"] == []
    assert empty.get("ready") is not True
    source = inspect.getsource(seed_module)
    for banned in ("create_payment", "create_refund", "create_invoice", "mcp"):
        assert banned not in source


def test_seed_command_does_not_write(capsys) -> None:
    assert run(["seed"]) == 2
    refused = json.loads(capsys.readouterr().out)
    assert refused["error"] == "confirmation_required"
    assert refused["live"] is False
    assert refused["writes"] is False
    assert run(["seed", "--confirm", "--payment", "studio-s01=fixture-s01-a"]) == 2
    rejected = json.loads(capsys.readouterr().out)
    assert rejected["error"] == "invalid_payment"
    assert rejected["writes"] is False
    assert rejected["writes_external"] is False
    assert "fixture-s01-a" not in json.dumps(rejected)


def test_parse_payment_args_keeps_only_canonical_ids() -> None:
    payment = "11111111-1111-4111-8111-111111111111"
    parsed = parse_payment_args([f"studio-s01={payment}", f"studio-s01={payment}"])
    assert parsed == {"studio-s01": (payment, payment)}
    try:
        parse_payment_args(["studio-s01=s01-a"])
    except OrderError as exc:
        assert exc.code == "invalid_payment"
    else:
        raise AssertionError("placeholder accepted")


def _client(mode: str):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    calls = {"n": 0}

    async def spy(_order: OrderContext, _policy: RefundPolicy, _message: str):
        calls["n"] += 1
        return failed_investigation("studio-s01", "provider_error")

    app = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=settings(mode),
        investigators=spy,
    )
    return TestClient(app), factory, calls


def test_catalog_http_is_replay_and_profiles_are_isolated() -> None:
    client, factory, calls = _client("local")
    with client:
        response = client.get("/api/v1/demo/catalog")
        assert response.status_code == 200
        body = response.json()
        assert body["mode"] == "replay"
        assert body["synthetic"] is True
        assert body["live"] is False
        assert body["shop_count"] == 1
        assert "yoomoney" not in response.text
        assert STUDIO_KEY not in response.text
        created = client.put(
            "/api/v1/integration/orders/studio-s02-a",
            json={
                "customer_ref": "fixture-studio-s02-a",
                "amount_minor": 250000,
                "currency": "RUB",
                "status": "paid",
                "fulfillment_status": "pending",
                "payment_ids": ["slot-studio-s02-a"],
                "revision": 1,
            },
            headers={"Authorization": f"Bearer {STUDIO_KEY}"},
        )
        assert created.status_code == 201
        foreign = client.get(
            "/api/v1/integration/orders/studio-s02-a",
            headers={"Authorization": f"Bearer {COURSE_KEY}"},
        )
        assert foreign.status_code == 403
        own = client.get(
            "/api/v1/integration/orders/studio-s02-a",
            headers={"Authorization": f"Bearer {STUDIO_KEY}"},
        )
        assert own.status_code == 200
        assert own.json()["order_id"] == "studio-s02-a"
        assert calls["n"] == 0
        payment = str(uuid.uuid4())
        moment = datetime.now(UTC)
        with factory() as session:
            try:
                apply_seed(session, confirm=False, payments={}, now=moment)
            except OrderError as exc:
                assert exc.code == "confirmation_required"
            else:
                raise AssertionError("seed ran")
            session.rollback()
            report = apply_seed(
                session,
                confirm=True,
                payments={"studio-s01": (payment,)},
                now=moment,
            )
            session.commit()
        assert report["written"] == ["studio-s01"]
        assert report["live"] is False
        assert report["writes_external"] is False
        assert payment not in json.dumps(report)
        stored = client.get(
            "/api/v1/integration/orders/studio-s01",
            headers={"Authorization": f"Bearer {STUDIO_KEY}"},
        )
        assert stored.status_code == 200
        assert stored.json()["payment_ids"] == [payment]
        assert (
            client.get(
                "/api/v1/integration/orders/studio-s01",
                headers={"Authorization": f"Bearer {COURSE_KEY}"},
            ).status_code
            == 403
        )
        with factory() as session:
            count = session.scalar(select(func.count()).select_from(OrderRow))
        assert count == 2


def test_demo_catalog_stays_replay() -> None:
    client, _factory, calls = _client("demo")
    with client:
        response = client.get("/api/v1/demo/catalog")
        assert response.status_code == 200
        body = response.json()
        assert body["live"] is False
        assert body["mode"] == "replay"
        assert calls["n"] == 0

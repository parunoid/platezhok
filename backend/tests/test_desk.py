import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from platezhok.config import AccessSettings
from platezhok.domain.errors import OrderError
from platezhok.infrastructure.db import SqlAlchemyProbe
from platezhok.infrastructure.mcp_gateway import public_mcp_check
from platezhok.infrastructure.models import (
    Base,
    CaseRow,
    Evidence,
    InvestigationRun,
    OrderPayment,
    OrderRow,
    Profile,
    Proposal,
    Shop,
    ToolInvocation,
)
from platezhok.infrastructure.workspace import list_cases, load_dossier, save_setup
from platezhok.presentation.app import create_app

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
SECRET = "secret-mcp-token"
PAY = "11111111-1111-1111-1111-111111111111"


def test_public_mcp_check_drops_token_and_unknown_names() -> None:
    view = public_mcp_check(
        {
            "ok": True,
            "complete": True,
            "tools": ["get_payment", SECRET, "GetPayment"],
            "missing": [],
            "token": SECRET,
            "endpoint": "https://user:secret@mcp.yookassa.ru/hackathon",
        }
    )
    assert view == {
        "ok": True,
        "complete": True,
        "tools": ["get_payment"],
        "missing": [],
    }
    assert SECRET not in json.dumps(view)


def test_dossier_hides_snapshot_secrets_and_keeps_call_order() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    shop_id, profile_id, other_id, case_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    order_id, run_id = uuid.uuid4(), uuid.uuid4()
    evidence_id, proposal_id = uuid.uuid4(), uuid.uuid4()
    with factory() as session:
        session.add(
            Shop(
                id=shop_id,
                name="Магазин",
                slug="desk-shop",
                currency="RUB",
                refund_max_minor=None,
                refund_requires_current_snapshot=True,
                created_at=NOW,
            )
        )
        session.flush()
        session.add_all(
            [
                Profile(
                    id=profile_id,
                    shop_id=shop_id,
                    code="alpha",
                    name="Альфа",
                    integration_key_hash="a",
                    created_at=NOW,
                ),
                Profile(
                    id=other_id,
                    shop_id=shop_id,
                    code="beta",
                    name="Бета",
                    integration_key_hash="b",
                    created_at=NOW,
                ),
            ]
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
                status="paid",
                fulfillment_status="fulfilled",
                revision=1,
                source="manual",
                snapshot_state="current",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            OrderPayment(
                shop_id=shop_id,
                order_id=order_id,
                payment_id=PAY,
                position=0,
            )
        )
        session.add(
            CaseRow(
                id=case_id,
                shop_id=shop_id,
                profile_id=profile_id,
                order_id=order_id,
                state="resolved",
                message="какой статус оплаты?",
                outcome="refund_proposal",
                public_answer="Возврат ещё не выполнен.",
                reason="policy",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.flush()
        session.add(
            Evidence(
                id=evidence_id,
                case_id=case_id,
                order_id=order_id,
                shop_id=shop_id,
                source="mcp",
                safe_ref=PAY,
                tool_name="get_payment",
                latency_ms=12,
                snapshot={
                    "ok": True,
                    "status": "succeeded",
                    "amount_minor": 10000,
                    "currency": "RUB",
                    "confirmation_url": "https://evil.example/pay",
                    "description": "secret-note",
                },
                recorded_at=NOW,
            )
        )
        session.add(
            InvestigationRun(
                id=run_id,
                case_id=case_id,
                shop_id=shop_id,
                state="resolved",
                steps=2,
                tool_calls=2,
                llm_latency_ms=30,
                started_at=NOW,
                finished_at=NOW,
            )
        )
        session.flush()
        session.add_all(
            [
                ToolInvocation(
                    run_id=run_id,
                    call_id="second",
                    tool_name="inspect_refunds",
                    latency_ms=4,
                    ok=False,
                    position=1,
                    evidence_id=None,
                ),
                ToolInvocation(
                    run_id=run_id,
                    call_id="first",
                    tool_name="inspect_payment",
                    latency_ms=9,
                    ok=True,
                    position=0,
                    evidence_id=evidence_id,
                ),
            ]
        )
        session.add(
            Proposal(
                id=proposal_id,
                case_id=case_id,
                shop_id=shop_id,
                order_id=order_id,
                state="pending",
                version=1,
                payment_id=PAY,
                amount_minor=2500,
                currency="RUB",
                order_revision=1,
                order_amount_minor=10000,
                order_source="manual",
                snapshot_state="current",
                kind="refund",
                created_at=NOW,
                expires_at=NOW + timedelta(hours=24),
                fingerprint="ab" * 32,
            )
        )
        session.commit()
    dossier = load_dossier(factory, case_id, profile_id)
    encoded = json.dumps(dossier, default=str)
    assert "customer-1" not in encoded
    assert "evil.example" not in encoded
    assert "secret-note" not in encoded
    assert dossier["message"] == "какой статус оплаты?"
    assert dossier["tool_calls"][0]["call_id"] == "first"
    assert dossier["tool_calls"][1]["ok"] is False
    assert dossier["evidence"][0]["status"] == "succeeded"
    assert dossier["evidence"][0]["safe_ref"] == PAY
    assert dossier["proposal"]["paid"] is False
    assert dossier["proposal"]["confirmation_url"] is None
    assert dossier["proposal"]["state"] == "pending"
    assert "https://" not in encoded
    with factory() as session:
        listed = list_cases(session, profile_id)
    assert listed["cases"][0]["order_id"] == "order-1"
    with pytest.raises(OrderError) as other:
        load_dossier(factory, case_id, other_id)
    assert other.value.code == "profile_scope"


def test_setup_rejects_bad_slug_and_keeps_currency() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    first, second = uuid.uuid4(), uuid.uuid4()
    with factory() as session:
        session.add_all(
            [
                Shop(
                    id=first,
                    name="Один",
                    slug="one",
                    currency="RUB",
                    refund_max_minor=None,
                    refund_requires_current_snapshot=True,
                    created_at=NOW,
                ),
                Shop(
                    id=second,
                    name="Два",
                    slug="two",
                    currency="RUB",
                    refund_max_minor=None,
                    refund_requires_current_snapshot=True,
                    created_at=NOW,
                ),
            ]
        )
        session.commit()
        saved = save_setup(
            session,
            first,
            name=" Студия ",
            slug="studio",
            refund_max_minor=150000,
            require_current_snapshot=False,
            actor="owner",
            now=NOW,
        )
        session.commit()
    assert saved["name"] == "Студия"
    assert saved["slug"] == "studio"
    assert saved["currency"] == "RUB"
    assert saved["refund_max_minor"] == 150000
    assert saved["require_current_snapshot"] is False
    with factory() as session:
        with pytest.raises(OrderError) as bad:
            save_setup(
                session,
                first,
                name="Студия",
                slug="Bad Slug",
                refund_max_minor=None,
                require_current_snapshot=True,
                actor="owner",
                now=NOW,
            )
        assert bad.value.code == "invalid_request"
        with pytest.raises(OrderError) as taken:
            save_setup(
                session,
                first,
                name="Студия",
                slug="two",
                refund_max_minor=None,
                require_current_snapshot=True,
                actor="owner",
                now=NOW,
            )
        assert taken.value.code == "slug_taken"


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


def _settings(mode: str = "local") -> IsolatedAccess:
    return IsolatedAccess(
        app_mode=mode,
        operator_username="owner",
        operator_password=SecretStr("operator-test-password"),
        shop_name="Test",
        shop_slug="test-shop",
        shop_currency="RUB",
        integration_profiles="alpha|Альфа|alpha-integration-key;beta|Бета|beta-integration-keyx",
    )


@pytest.fixture(scope="module")
def engine():
    if not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"):
        pytest.skip("TEST_DATABASE_URL is not set")
    from alembic import command
    from alembic.config import Config

    root = os.path.join(os.path.dirname(__file__), "..")
    config = Config(os.path.join(root, "alembic.ini"))
    config.set_main_option("script_location", os.path.join(root, "alembic"))
    command.upgrade(config, "head")
    database = create_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
    yield database
    database.dispose()


@pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="TEST_DATABASE_URL is not set",
)
def test_operator_desk_requires_session_and_csrf(engine) -> None:
    tables = (
        "audit_events, operations, tool_invocations, investigation_runs, proposals, evidence, "
        "cases, order_payments, orders, "
        "import_batches, operator_sessions, profiles, users, shops"
    )
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    calls: list[str] = []

    async def probe() -> dict[str, object]:
        calls.append("probe")
        return {
            "ok": True,
            "complete": True,
            "tools": ["get_payment", SECRET],
            "missing": [],
            "token": SECRET,
        }

    app = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=_settings(),
        mcp_checks=probe,
    )
    with TestClient(app) as client:
        denied = client.get("/api/v1/cases")
        assert denied.status_code == 401
        opened = client.post(
            "/api/v1/session",
            json={"username": "owner", "password": "operator-test-password"},
        )
        assert opened.status_code == 200
        csrf = opened.json()["csrf_token"]
        assert SECRET not in opened.text
        profile = next(item["id"] for item in opened.json()["profiles"] if item["code"] == "alpha")
        bare = client.post(
            "/api/v1/session/profile",
            json={"profile_id": profile},
        )
        assert bare.status_code == 403
        chosen = client.post(
            "/api/v1/session/profile",
            json={"profile_id": profile},
            headers={"X-CSRF-Token": csrf},
        )
        assert chosen.status_code == 200
        empty = client.get("/api/v1/cases")
        assert empty.status_code == 200
        assert empty.json() == {"cases": [], "truncated": False}
        blocked = client.post(
            "/api/v1/setup",
            json={
                "name": "Студия",
                "slug": "studio",
                "refund_max_minor": None,
                "require_current_snapshot": True,
            },
        )
        assert blocked.status_code == 403
        assert calls == []
        saved = client.post(
            "/api/v1/setup",
            json={
                "name": "Студия",
                "slug": "studio",
                "refund_max_minor": True,
                "require_current_snapshot": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert saved.status_code == 422
        updated = client.post(
            "/api/v1/setup",
            json={
                "name": "Студия",
                "slug": "studio",
                "refund_max_minor": 150000,
                "require_current_snapshot": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["support_path"] == "/support/studio"
        assert body["mcp_configured"] in {True, False}
        assert "token" not in body
        assert SECRET not in updated.text
        checked = client.post("/api/v1/setup/mcp", headers={"X-CSRF-Token": csrf})
        assert checked.status_code == 200
        assert checked.json()["tools"] == ["get_payment"]
        assert checked.json()["ok"] is True
        assert SECRET not in checked.text
        assert calls == ["probe"]

    demo_calls: list[str] = []

    async def demo_probe() -> dict[str, object]:
        demo_calls.append("probe")
        return {"ok": True, "complete": True, "tools": ["get_payment"], "missing": []}

    demo = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=_settings("demo"),
        mcp_checks=demo_probe,
    )
    with TestClient(demo) as client:
        opened = client.post(
            "/api/v1/session",
            json={"username": "owner", "password": "operator-test-password"},
        )
        csrf = opened.json()["csrf_token"]
        refused = client.post("/api/v1/setup/mcp", headers={"X-CSRF-Token": csrf})
        assert refused.status_code == 409
        assert refused.json()["error"] == "demo_mode"
        assert demo_calls == []

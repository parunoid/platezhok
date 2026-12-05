import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from platezhok.application.agent import failed_investigation
from platezhok.config import AccessSettings
from platezhok.domain.orders import OrderContext, RefundPolicy
from platezhok.infrastructure.db import SqlAlchemyProbe
from platezhok.infrastructure.investigations import open_investigation
from platezhok.infrastructure.models import CaseRow
from platezhok.presentation.app import create_app

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "operator-test-password"
ALPHA_KEY = "alpha-integration-key"
BETA_KEY = "beta-integration-keyx"
CONTRACT = {
    "order_id",
    "customer_ref",
    "amount_minor",
    "currency",
    "status",
    "fulfillment_status",
    "payment_ids",
    "revision",
    "updated_at",
}

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL", "").startswith("postgresql"),
    reason="TEST_DATABASE_URL is not set",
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
    return IsolatedAccess(
        app_mode=mode,
        operator_username="owner",
        operator_password=SecretStr(PASSWORD),
        shop_name="Test",
        shop_slug="test-shop",
        shop_currency="RUB",
        integration_profiles=f"alpha|Альфа|{ALPHA_KEY};beta|Бета|{BETA_KEY}",
    )


@pytest.fixture(scope="module")
def engine():
    from alembic import command
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")
    database = create_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
    yield database
    database.dispose()


@pytest.fixture
def client(engine):
    tables = (
        "audit_events, operations, tool_invocations, investigation_runs, proposals, evidence, "
        "cases, order_payments, orders, "
        "import_batches, operator_sessions, profiles, users, shops"
    )
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=settings(),
    )
    with TestClient(app) as test_client:
        yield test_client


def test_migration_creates_business_tables(engine) -> None:
    from sqlalchemy import inspect

    names = set(inspect(engine).get_table_names())
    assert {
        "shops",
        "users",
        "profiles",
        "orders",
        "order_payments",
        "cases",
        "evidence",
        "proposals",
        "operations",
        "audit_events",
        "investigation_runs",
        "tool_invocations",
    } <= names


def login(client: TestClient) -> dict:
    response = client.post("/api/v1/session", json={"username": "owner", "password": PASSWORD})
    assert response.status_code == 200
    assert PASSWORD not in response.text
    assert ALPHA_KEY not in response.text
    assert "password_hash" not in response.text
    cookies = " ".join(response.headers.get_list("set-cookie")).lower()
    assert "httponly" in cookies
    return response.json()


def choose(client: TestClient, csrf: str, profile_id: str) -> None:
    response = client.post(
        "/api/v1/session/profile",
        json={"profile_id": profile_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200


def push(client: TestClient, key: str, order_id: str, revision: int, **overrides: object):
    body = {
        "customer_ref": "customer-1",
        "amount_minor": 150000,
        "currency": "RUB",
        "status": "unpaid",
        "fulfillment_status": "pending",
        "payment_ids": ["pay-1"],
        "revision": revision,
    }
    body.update(overrides)
    return client.put(
        f"/api/v1/integration/orders/{order_id}",
        json=body,
        headers={"Authorization": f"Bearer {key}"},
    )


def test_invalid_auth_and_scope(client: TestClient, engine) -> None:
    assert client.put("/api/v1/integration/orders/order-1", json={}).status_code == 401
    assert push(client, "not-a-valid-key", "order-1", 1).status_code == 401
    assert (
        client.post(
            "/api/v1/session", json={"username": "owner", "password": "wrong-password"}
        ).status_code
        == 401
    )
    created = push(client, ALPHA_KEY, "order-1", 1)
    assert created.status_code == 201
    assert set(created.json()) == CONTRACT
    assert push(client, BETA_KEY, "order-1", 1).status_code == 403
    assert (
        client.get(
            "/api/v1/integration/orders/order-1",
            headers={"Authorization": f"Bearer {BETA_KEY}"},
        ).status_code
        == 403
    )
    session = login(client)
    alpha = next(item["id"] for item in session["profiles"] if item["code"] == "alpha")
    beta = next(item["id"] for item in session["profiles"] if item["code"] == "beta")
    choose(client, session["csrf_token"], alpha)
    scoped = client.get("/api/v1/orders", params={"profile_id": beta})
    assert scoped.status_code == 403
    other_shop = uuid.uuid4()
    foreign_profile = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO shops ("
                "id, name, slug, currency, refund_requires_current_snapshot, created_at"
                ") VALUES (:id, 'Other', 'other-shop', 'RUB', true, :now)"
            ),
            {"id": other_shop, "now": datetime.now(UTC)},
        )
        connection.execute(
            text(
                "INSERT INTO profiles (id, shop_id, code, name, integration_key_hash, created_at) "
                "VALUES (:id, :shop, 'foreign', 'Foreign', :key, :now)"
            ),
            {"id": foreign_profile, "shop": other_shop, "key": "f" * 64, "now": datetime.now(UTC)},
        )
    foreign = client.post(
        "/api/v1/session/profile",
        json={"profile_id": str(foreign_profile)},
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert foreign.status_code == 403
    missing = client.post(
        "/api/v1/orders",
        json={
            "order_id": "order-9",
            "customer_ref": "customer-9",
            "amount_minor": 100,
            "currency": "RUB",
            "status": "unpaid",
            "fulfillment_status": "pending",
            "payment_ids": [],
        },
    )
    assert missing.status_code == 403


def test_repeat_import_duplicate_payment_and_invalid_csv(client: TestClient) -> None:
    session = login(client)
    alpha = next(item["id"] for item in session["profiles"] if item["code"] == "alpha")
    choose(client, session["csrf_token"], alpha)
    header = (
        "order_id,customer_ref,amount_minor,currency,status,fulfillment_status,payment_ids,revision"
    )
    first = (
        f"{header}\n"
        "order-a,customer-a,1000,RUB,unpaid,pending,pay-a,1\n"
        "order-b,customer-b,2000,RUB,unpaid,pending,pay-b,1\n"
    )
    preview = client.post(
        "/api/v1/orders/import/preview",
        files={"file": ("orders.csv", first, "text/csv")},
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert preview.status_code == 200
    assert preview.json()["ok"] is True
    imported = client.post(
        "/api/v1/orders/import",
        files={"file": ("orders.csv", first, "text/csv")},
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert imported.status_code == 200
    again = client.post(
        "/api/v1/orders/import",
        files={"file": ("orders.csv", first, "text/csv")},
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert again.status_code == 200
    listed = client.get("/api/v1/orders")
    assert listed.status_code == 200
    assert [item["order_id"] for item in listed.json()] == ["order-a", "order-b"]
    assert all(item["snapshot_state"] == "current" for item in listed.json())
    narrowed = f"{header}\norder-a,customer-a,1000,RUB,unpaid,pending,pay-a,2\n"
    replaced = client.post(
        "/api/v1/orders/import",
        files={"file": ("orders.csv", narrowed, "text/csv")},
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert replaced.status_code == 200
    assert replaced.json()["stale"] == 1
    states = {
        item["order_id"]: item["snapshot_state"] for item in client.get("/api/v1/orders").json()
    }
    assert states["order-a"] == "current"
    assert states["order-b"] == "stale"
    invalid = client.post(
        "/api/v1/orders/import/preview",
        files={
            "file": (
                "orders.csv",
                f"{header}\norder-c,customer-c,10.50,RUB,unpaid,pending,pay-c,1\n",
                "text/csv",
            )
        },
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert invalid.status_code == 200
    assert invalid.json()["ok"] is False
    assert "invalid_amount" in invalid.json()["rows"][0]["errors"]
    conflict = push(client, ALPHA_KEY, "order-c", 1, payment_ids=["pay-a"])
    assert conflict.status_code == 409
    assert conflict.json()["error"] == "duplicate_payment"
    stale = push(client, ALPHA_KEY, "order-1", 1)
    assert stale.status_code == 201
    replay = push(client, ALPHA_KEY, "order-1", 1)
    assert replay.status_code == 200
    assert replay.json()["updated_at"] == stale.json()["updated_at"]
    clash = push(client, ALPHA_KEY, "order-1", 1, customer_ref="customer-2")
    assert clash.status_code == 409
    assert clash.json()["error"] == "revision_conflict"
    assert push(client, ALPHA_KEY, "order-1", 3).json()["error"] == "revision_gap"
    updated = push(client, ALPHA_KEY, "order-1", 2, customer_ref="customer-2")
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    old = push(client, ALPHA_KEY, "order-1", 1)
    assert old.status_code == 409
    assert old.json()["error"] == "stale_revision"
    usd = push(client, ALPHA_KEY, "order-usd", 1, currency="USD")
    assert usd.status_code == 422
    manual = client.post(
        "/api/v1/orders",
        json={
            "order_id": "order-m",
            "customer_ref": "customer-m",
            "amount_minor": 2500,
            "currency": "RUB",
            "status": "unpaid",
            "fulfillment_status": "pending",
            "payment_ids": ["pay-m"],
        },
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert manual.status_code == 201
    assert manual.json()["order_id"] == "order-m"
    repeated = client.post(
        "/api/v1/orders",
        json={
            "order_id": "order-m",
            "customer_ref": "customer-m",
            "amount_minor": 2500,
            "currency": "RUB",
            "status": "unpaid",
            "fulfillment_status": "pending",
            "payment_ids": ["pay-m"],
        },
        headers={"X-CSRF-Token": session["csrf_token"]},
    )
    assert repeated.status_code == 200
    assert [item["order_id"] for item in client.get("/api/v1/orders").json()].count("order-m") == 1


def test_case_api_states_csrf_limit_and_demo(engine) -> None:
    tables = (
        "audit_events, operations, tool_invocations, investigation_runs, proposals, evidence, "
        "cases, order_payments, orders, "
        "import_batches, operator_sessions, profiles, users, shops"
    )
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    seen: list[str] = []

    async def investigator(order: OrderContext, policy: RefundPolicy, message: str):
        seen.append(message)
        return failed_investigation(order.order_id, "incomplete")

    app = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=settings(),
        investigators=investigator,
    )
    with TestClient(app) as client:
        session = login(client)
        alpha = next(item["id"] for item in session["profiles"] if item["code"] == "alpha")
        beta = next(item["id"] for item in session["profiles"] if item["code"] == "beta")
        choose(client, session["csrf_token"], alpha)
        created = client.post(
            "/api/v1/orders",
            json={
                "order_id": "order-1",
                "customer_ref": "customer-1",
                "amount_minor": 10000,
                "currency": "RUB",
                "status": "paid",
                "fulfillment_status": "fulfilled",
                "payment_ids": ["pay-1"],
            },
            headers={"X-CSRF-Token": session["csrf_token"]},
        )
        assert created.status_code == 201
        denied = client.post(
            "/api/v1/cases",
            json={"order_id": "order-1", "message": "статус"},
        )
        assert denied.status_code == 403
        opened = client.post(
            "/api/v1/cases",
            json={"order_id": "order-1", "message": "  какой статус оплаты?  "},
            headers={"X-CSRF-Token": session["csrf_token"]},
        )
        assert opened.status_code == 201
        body = opened.json()
        assert body["state"] == "escalated"
        assert body["outcome"] == "escalate"
        assert body["public_answer"] == "Обращение по заказу order-1 передано оператору."
        assert "customer-1" not in opened.text
        assert "reasoning" not in body
        assert seen == ["какой статус оплаты?"]
        fetched = client.get(f"/api/v1/cases/{body['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["state"] == "escalated"
        invalid = client.post(
            "/api/v1/cases",
            json={"order_id": "order-1", "message": "\u0000"},
            headers={"X-CSRF-Token": session["csrf_token"]},
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"] == "invalid_message"
        choose(client, session["csrf_token"], beta)
        hidden = client.get(f"/api/v1/cases/{body['id']}")
        assert hidden.status_code == 403
        choose(client, session["csrf_token"], alpha)
        with factory() as db:
            row = db.get(CaseRow, uuid.UUID(body["id"]))
            assert row is not None and row.order_id is not None
            now = datetime.now(UTC)
            for _ in range(2):
                open_investigation(
                    db,
                    shop_id=row.shop_id,
                    profile_id=row.profile_id,
                    order_row_id=row.order_id,
                    message="занято",
                    now=now,
                )
            db.commit()
        limited = client.post(
            "/api/v1/cases",
            json={"order_id": "order-1", "message": "третье"},
            headers={"X-CSRF-Token": session["csrf_token"]},
        )
        assert limited.status_code == 429
        assert limited.json()["error"] == "investigation_limited"
        assert db_count(factory) == 2

    called = False

    async def blocked(order: OrderContext, policy: RefundPolicy, message: str):
        nonlocal called
        called = True
        return failed_investigation(order.order_id, "provider_error")

    demo = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=settings("demo"),
        investigators=blocked,
    )
    with TestClient(demo) as client:
        session = login(client)
        alpha = next(item["id"] for item in session["profiles"] if item["code"] == "alpha")
        choose(client, session["csrf_token"], alpha)
        response = client.post(
            "/api/v1/cases",
            json={"order_id": "order-1", "message": "статус"},
            headers={"X-CSRF-Token": session["csrf_token"]},
        )
    assert response.status_code == 409
    assert response.json()["error"] == "demo_mode"
    assert called is False


def db_count(factory) -> int:
    from sqlalchemy import func, select

    with factory() as session:
        count = session.scalar(
            select(func.count()).select_from(CaseRow).where(CaseRow.state == "investigating")
        )
    return int(count or 0)

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_settings import SettingsConfigDict
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from platezhok.application.agent import failed_investigation
from platezhok.config import AccessSettings
from platezhok.domain.orders import OrderContext, RefundPolicy
from platezhok.domain.support import WAITING_ANSWER, buyer_text, frame_origins
from platezhok.infrastructure.db import SqlAlchemyProbe
from platezhok.infrastructure.models import Base, CaseRow, SupportCapability, SupportTicket
from platezhok.infrastructure.passwords import hash_token
from platezhok.presentation.app import create_app

ALPHA_KEY = "alpha-integration-key"
BETA_KEY = "beta-integration-keyx"
SECRET_ORDER = "order-secret"
OTHER_ORDER = "order-other"
CUSTOMER = "customer-secret"
PAYMENT = "pay-secret-1"
AMOUNT = 150000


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


def settings(origins: str = "https://shop.example") -> IsolatedAccess:
    return IsolatedAccess(
        app_mode="local",
        operator_username="owner",
        operator_password=SecretStr("operator-test-password"),
        shop_name="Test",
        shop_slug="test-shop",
        shop_currency="RUB",
        integration_profiles=f"alpha|Альфа|{ALPHA_KEY};beta|Бета|{BETA_KEY}",
        support_frame_origins=origins,
    )


def test_frame_origins_are_exact() -> None:
    assert frame_origins("") == ()
    assert frame_origins("https://shop.example") == ("https://shop.example",)
    assert frame_origins("http://127.0.0.1:8080") == ("http://127.0.0.1:8080",)
    with pytest.raises(ValueError):
        frame_origins("https://*.shop.example")
    with pytest.raises(ValueError):
        frame_origins("http://shop.example")
    with pytest.raises(ValueError):
        frame_origins("https://user:secret@shop.example")


def test_buyer_text_drops_links() -> None:
    assert buyer_text(None) is None
    assert buyer_text("Остаток 10.00 RUB") == "Остаток 10.00 RUB"
    assert buyer_text("https://yoomoney.ru/api-pages/v2/payment-confirm/epl") == WAITING_ANSWER


@pytest.fixture
def world():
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
        return failed_investigation(SECRET_ORDER, "provider_error")

    app = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=settings(),
        investigators=spy,
    )
    with TestClient(app) as client:
        yield client, factory, calls


def push(client: TestClient, key: str, order_id: str, payment_id: str) -> None:
    response = client.put(
        f"/api/v1/integration/orders/{order_id}",
        json={
            "customer_ref": CUSTOMER,
            "amount_minor": AMOUNT,
            "currency": "RUB",
            "status": "unpaid",
            "fulfillment_status": "pending",
            "payment_ids": [payment_id],
            "revision": 1,
        },
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 201, response.text


def assert_no_secrets(text: str) -> None:
    for secret in (ALPHA_KEY, BETA_KEY, CUSTOMER, PAYMENT, str(AMOUNT), "yoomoney"):
        assert secret not in text


def test_public_ticket_hides_orders_and_skips_investigation(world) -> None:
    client, factory, calls = world
    push(client, ALPHA_KEY, SECRET_ORDER, PAYMENT)
    push(client, ALPHA_KEY, OTHER_ORDER, "pay-other-1")
    real = client.post(
        "/api/v1/support/test-shop/tickets",
        json={"message": "Где оплата?", "order_ref": SECRET_ORDER},
    )
    missing = client.post(
        "/api/v1/support/test-shop/tickets",
        json={"message": "Где оплата?", "order_ref": "order-missing"},
    )
    assert real.status_code == 201
    assert missing.status_code == 201
    assert set(real.json()) == {"receipt"}
    assert set(missing.json()) == {"receipt"}
    assert real.json()["receipt"] != missing.json()["receipt"]
    assert_no_secrets(real.text)
    assert_no_secrets(missing.text)
    assert calls["n"] == 0
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(CaseRow)) == 0
        stored = session.scalars(select(SupportTicket)).all()
        assert len(stored) == 2
        hashes = {row.receipt_hash for row in stored}
        assert hash_token(real.json()["receipt"]) in hashes
        assert hash_token(missing.json()["receipt"]) in hashes
        for row in stored:
            assert real.json()["receipt"] not in row.receipt_hash
    unknown = client.post(
        "/api/v1/support/test-shop/receipts",
        json={"receipt": "unknown-receipt-value-not-issued"},
    )
    assert unknown.status_code == 404
    assert unknown.json() == {"error": "not_found"}
    assert_no_secrets(unknown.text)
    found = client.post(
        "/api/v1/support/test-shop/receipts",
        json={"receipt": real.json()["receipt"]},
    )
    assert found.status_code == 200
    assert found.json() == {"state": "received"}
    stranger = client.get("/api/v1/support/result")
    assert stranger.status_code == 401
    assert_no_secrets(stranger.text)
    closed = client.get(
        f"/api/v1/integration/orders/{SECRET_ORDER}/support-result",
    )
    assert closed.status_code == 401


def test_capability_is_one_time_and_scoped(world) -> None:
    client, factory, calls = world
    push(client, ALPHA_KEY, SECRET_ORDER, PAYMENT)
    push(client, ALPHA_KEY, OTHER_ORDER, "pay-other-1")
    denied = client.post(
        f"/api/v1/integration/orders/{SECRET_ORDER}/support-capability",
        headers={"Authorization": f"Bearer {BETA_KEY}"},
    )
    assert denied.status_code == 403
    opened = client.post(
        f"/api/v1/integration/orders/{SECRET_ORDER}/support-cases",
        json={"message": "Проверьте оплату"},
        headers={"Authorization": f"Bearer {ALPHA_KEY}"},
    )
    assert opened.status_code == 201
    assert opened.json()["state"] == "waiting"
    assert "case_id" in opened.json()
    assert calls["n"] == 0
    issued = client.post(
        f"/api/v1/integration/orders/{SECRET_ORDER}/support-capability",
        headers={"Authorization": f"Bearer {ALPHA_KEY}"},
    )
    assert issued.status_code == 200
    body = issued.json()
    assert set(body) == {"path", "fragment", "expires_at"}
    assert body["path"] == "/support/test-shop"
    token = body["fragment"].removeprefix("c=")
    assert token not in issued.text.replace(body["fragment"], "")
    assert_no_secrets(issued.text)
    with factory() as session:
        stored = session.scalars(select(SupportCapability)).one()
        assert stored.token_hash == hash_token(token)
        assert token not in stored.token_hash
        assert stored.kind == "grant"
    page = client.get("/support/test-shop")
    assert page.status_code == 200
    assert "section:not([hidden])" in page.text
    assert "no-referrer" in page.text
    assert "frame-ancestors 'self' https://shop.example" in page.headers["content-security-policy"]
    assert page.headers.get("x-frame-options") is None
    assert_no_secrets(page.text)
    script = client.get("/support/portal.js")
    assert "localStorage" not in script.text
    assert "sessionStorage" not in script.text
    assert "credentials: 'omit'" in script.text
    assert "replaceState" in script.text
    assert ALPHA_KEY not in script.text
    health = client.get("/health/live")
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["content-security-policy"] == "frame-ancestors 'none'"
    missing = client.get("/support/missing")
    assert missing.status_code == 404
    assert SECRET_ORDER not in missing.text
    first = client.post("/api/v1/support/capabilities/exchange", json={"token": token})
    assert first.status_code == 200
    assert set(first.json()) == {"access_token", "expires_at"}
    access = first.json()["access_token"]
    second = client.post("/api/v1/support/capabilities/exchange", json={"token": token})
    assert second.status_code == 401
    assert second.json() == {"error": "invalid_capability"}
    result = client.get(
        "/api/v1/support/result",
        headers={"Authorization": f"Bearer {access}"},
        params={"order_id": OTHER_ORDER},
    )
    assert result.status_code == 200
    assert result.json()["order_id"] == SECRET_ORDER
    assert result.json()["state"] == "waiting"
    assert result.json()["public_answer"] == WAITING_ANSWER
    assert OTHER_ORDER not in result.text
    assert_no_secrets(result.text)
    grant_as_access = client.get(
        "/api/v1/support/result",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert grant_as_access.status_code == 401
    backend = client.get(
        f"/api/v1/integration/orders/{SECRET_ORDER}/support-result",
        headers={"Authorization": f"Bearer {ALPHA_KEY}"},
    )
    assert backend.status_code == 200
    assert backend.json()["order_id"] == SECRET_ORDER
    assert_no_secrets(backend.text)
    other_backend = client.get(
        f"/api/v1/integration/orders/{OTHER_ORDER}/support-result",
        headers={"Authorization": f"Bearer {ALPHA_KEY}"},
    )
    assert other_backend.json()["state"] == "none"
    assert other_backend.json()["order_id"] == OTHER_ORDER
    with factory() as session:
        case = session.scalar(select(CaseRow))
        assert case is not None
        case.public_answer = "https://yoomoney.ru/api-pages/v2/payment-confirm/epl"
        session.commit()
    hidden = client.get(
        "/api/v1/support/result",
        headers={"Authorization": f"Bearer {access}"},
    )
    assert hidden.json()["public_answer"] == WAITING_ANSWER
    assert "yoomoney" not in hidden.text
    assert "payment-confirm" not in hidden.text


def test_closed_frame_ancestors_when_unset() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app = create_app(
        SqlAlchemyProbe(factory),
        session_factory=factory,
        access_settings=settings(""),
    )
    with TestClient(app) as client:
        page = client.get("/support/test-shop")
    assert page.status_code == 200
    assert page.headers["x-frame-options"] == "DENY"
    policy = page.headers["content-security-policy"]
    assert policy.startswith("default-src 'none'")
    assert "script-src 'self'" in policy
    assert "base-uri 'none'" in policy
    assert "frame-ancestors 'none'" in policy

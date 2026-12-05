from fastapi.testclient import TestClient

from platezhok.config import DatabaseSettings, DiagnosticsSettings
from platezhok.infrastructure.db import SqlAlchemyProbe
from platezhok.presentation.app import create_app


class ReadyProbe:
    def __init__(self, ready: bool) -> None:
        self.ready = ready

    def ping(self) -> bool:
        return self.ready


def test_live_and_ready_return_only_status() -> None:
    with TestClient(create_app(ReadyProbe(True))) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")
        hidden = client.get("/docs")
    assert live.status_code == 200
    assert live.json() == {"status": "live"}
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}
    assert live.headers["x-frame-options"] == "DENY"
    assert live.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert live.headers["cache-control"] == "no-store"
    assert hidden.status_code == 404


def test_ready_failure_has_no_configuration() -> None:
    with TestClient(create_app(ReadyProbe(False))) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert "postgres" not in response.text.lower()
    assert "token" not in response.text.lower()


def test_probe_hides_database_errors() -> None:
    class Session:
        def execute(self, _statement: object) -> None:
            return None

        def __enter__(self) -> "Session":
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    class Factory:
        def __call__(self) -> Session:
            return Session()

    class Broken:
        def __call__(self) -> Session:
            raise RuntimeError("postgresql://platezhok:secret-password@db/platezhok")

    assert SqlAlchemyProbe(Factory()).ping() is True
    assert SqlAlchemyProbe(Broken()).ping() is False


def test_settings_hide_password_and_quote_it() -> None:
    settings = DatabaseSettings(
        _env_file=None,
        postgres_user="platezhok",
        postgres_password="secret-password",
        postgres_db="platezhok",
        postgres_host="db",
    )
    assert "secret-password" not in repr(settings)
    quoted = DatabaseSettings(
        _env_file=None,
        postgres_user="platezhok",
        postgres_password="a/b@c",
        postgres_db="platezhok",
        postgres_host="db",
    )
    assert "a%2Fb%40c" in quoted.sqlalchemy_url()
    assert "@db:5432/" in quoted.sqlalchemy_url()


def test_endpoints_are_fixed() -> None:
    allowed = DiagnosticsSettings(
        _env_file=None,
        mcp_url="https://mcp.yookassa.ru/hackathon",
        llm_base_url="https://ai.api.cloud.yandex.net/v1",
    )
    assert allowed.mcp_endpoint() == "https://mcp.yookassa.ru/hackathon"
    assert allowed.llm_endpoint() == "https://ai.api.cloud.yandex.net/v1"
    rejected = DiagnosticsSettings(
        _env_file=None,
        mcp_url="https://user:secret@mcp.yookassa.ru/hackathon",
        llm_base_url="http://ai.api.cloud.yandex.net/v1",
    )
    try:
        rejected.mcp_endpoint()
    except ValueError:
        pass
    else:
        raise AssertionError("userinfo was accepted")
    try:
        rejected.llm_endpoint()
    except ValueError:
        pass
    else:
        raise AssertionError("plain http was accepted")

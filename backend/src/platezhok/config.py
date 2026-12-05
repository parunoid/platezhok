import re
from urllib.parse import quote, urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from platezhok.domain.support import frame_origins


class BaseEnvSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )


class DatabaseSettings(BaseEnvSettings):
    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "db"
    postgres_port: int = Field(default=5432, ge=1, le=65535)

    @field_validator("postgres_user", "postgres_db", "postgres_host")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("blank")
        return text

    @field_validator("postgres_password")
    @classmethod
    def reject_blank_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("blank")
        return value

    def sqlalchemy_url(self) -> str:
        host = self.postgres_host
        if any(character in host for character in ("/", "@", " ", "\\")):
            raise ValueError("PostgreSQL host is not allowed")
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password.get_secret_value(), safe="")
        database = quote(self.postgres_db, safe="")
        return f"postgresql+psycopg://{user}:{password}@{host}:{self.postgres_port}/{database}"


class DiagnosticsSettings(BaseEnvSettings):
    app_mode: str = "local"
    mcp_url: str = "https://mcp.yookassa.ru/hackathon"
    mcp_token: SecretStr = SecretStr("")
    mcp_timeout_seconds: float = Field(default=20, gt=0, le=30)
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_project: str = ""
    llm_model: str = ""
    llm_timeout_seconds: float = Field(default=60, gt=0, le=60)
    llm_max_output_tokens: int = Field(default=200, gt=0, le=512)

    @field_validator("app_mode")
    @classmethod
    def known_mode(cls, value: str) -> str:
        mode = value.strip().lower()
        if mode not in {"local", "demo", "live"}:
            raise ValueError("unsupported mode")
        return mode

    def mcp_endpoint(self) -> str:
        return require_exact_https(
            self.mcp_url,
            host="mcp.yookassa.ru",
            path="/hackathon",
        )

    def llm_endpoint(self) -> str:
        return require_exact_https(
            self.llm_base_url,
            host="ai.api.cloud.yandex.net",
            path="/v1",
        )


def require_exact_https(value: str, *, host: str, path: str) -> str:
    parsed = urlsplit(value.strip())
    if parsed.scheme != "https" or parsed.hostname != host:
        raise ValueError("URL is not allowed")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("URL is not allowed")
    if parsed.path.rstrip("/") != path:
        raise ValueError("URL is not allowed")
    return f"https://{host}{path}"


class AccessSettings(BaseEnvSettings):
    app_mode: str = "local"
    operator_username: str = ""
    operator_password: SecretStr = SecretStr("")
    shop_name: str = "ПлатёжОК"
    shop_slug: str = "platezhok"
    shop_currency: str = "RUB"
    integration_profiles: str = ""
    support_frame_origins: str = ""

    @field_validator("app_mode")
    @classmethod
    def known_mode(cls, value: str) -> str:
        mode = value.strip().lower()
        if mode not in {"local", "demo", "live"}:
            raise ValueError("unsupported mode")
        return mode

    @field_validator("shop_name")
    @classmethod
    def shop_name_ok(cls, value: str) -> str:
        text = value.strip()
        if not text or len(text) > 120 or any(ord(char) < 32 for char in text):
            raise ValueError("invalid shop name")
        return text

    @field_validator("shop_slug")
    @classmethod
    def shop_slug_ok(cls, value: str) -> str:
        text = value.strip()
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", text) is None:
            raise ValueError("invalid shop slug")
        return text

    @field_validator("shop_currency")
    @classmethod
    def rub_only(cls, value: str) -> str:
        text = value.strip().upper()
        if text != "RUB":
            raise ValueError("unsupported currency")
        return text

    @field_validator("support_frame_origins")
    @classmethod
    def frame_origins_ok(cls, value: str) -> str:
        frame_origins(value)
        return value.strip()

    @field_validator("operator_username")
    @classmethod
    def username_ok(cls, value: str) -> str:
        text = value.strip()
        if not text:
            return ""
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,31}", text) is None:
            raise ValueError("invalid username")
        return text

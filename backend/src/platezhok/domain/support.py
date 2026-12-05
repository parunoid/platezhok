import re
from urllib.parse import urlsplit

_CLAIMED = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_LOCAL_HTTP = frozenset({"localhost", "127.0.0.1"})
WAITING_ANSWER = "Обращение принято и ждёт оператора."


def claimed_ref(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("invalid_request")
    text = value.strip()
    if not text:
        return ""
    if _CLAIMED.fullmatch(text) is None:
        raise ValueError("invalid_request")
    return text


def frame_origins(raw: str) -> tuple[str, ...]:
    text = raw.strip()
    if not text:
        return ()
    origins: list[str] = []
    for item in text.split(","):
        origin = _origin(item.strip())
        if origin not in origins:
            origins.append(origin)
    if len(origins) > 8:
        raise ValueError("invalid_configuration")
    return tuple(origins)


def frame_policy(origins: tuple[str, ...]) -> str:
    if not origins:
        return "frame-ancestors 'none'"
    return "frame-ancestors 'self' " + " ".join(origins)


def buyer_text(value: str | None) -> str | None:
    if value is None:
        return None
    if not value or any(ord(char) < 32 for char in value):
        return WAITING_ANSWER
    lowered = value.lower()
    if (
        "http://" in lowered
        or "https://" in lowered
        or "yoomoney" in lowered
        or "confirmation" in lowered
    ):
        return WAITING_ANSWER
    return value[:500]


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"https", "http"} or parsed.hostname is None:
        raise ValueError("invalid_configuration")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("invalid_configuration")
    if parsed.path not in {"", "/"}:
        raise ValueError("invalid_configuration")
    host = parsed.hostname
    if "*" in host or host.startswith(".") or ".." in host:
        raise ValueError("invalid_configuration")
    if parsed.scheme == "http" and host not in _LOCAL_HTTP:
        raise ValueError("invalid_configuration")
    port = f":{parsed.port}" if parsed.port is not None else ""
    return f"{parsed.scheme}://{host}{port}"

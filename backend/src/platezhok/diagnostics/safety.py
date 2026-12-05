import re
from collections.abc import Sequence


def redact_text(text: str, secrets: Sequence[str]) -> str:
    redacted = text
    for secret in secrets:
        if len(secret) >= 8:
            redacted = redacted.replace(secret, "[redacted]")
    redacted = re.sub(r"(?i)bearer\s+\S+", "Bearer [redacted]", redacted)
    redacted = re.sub(
        r"(?i)\b(api[_-]?key|token|password|secret)=([^&\s]+)",
        r"\1=[redacted]",
        redacted,
    )
    return redacted


def exception_text(exc: BaseException, secrets: Sequence[str]) -> str:
    chunks = [f"{exc.__class__.__name__}: {exc}"]
    if isinstance(exc, BaseExceptionGroup):
        for child in exc.exceptions[:4]:
            chunks.append(exception_text(child, secrets))
    return redact_text(" | ".join(chunks), secrets)[:500]


def dump_public(payload: object, secrets: Sequence[str]) -> str:
    import json

    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    return redact_text(rendered, secrets)

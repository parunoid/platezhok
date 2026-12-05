import json

from platezhok.application.reads import ToolReply
from platezhok.domain.money import minor_from_remote
from platezhok.domain.recovery import safe_payment_url
from platezhok.domain.refunds import is_marker
from platezhok.domain.settlement import PaymentFact, RefundFact


def object_payload(reply: ToolReply) -> dict[str, object] | str:
    if reply.is_error:
        return "tool_error"
    if isinstance(reply.structured, dict):
        return reply.structured
    if reply.structured is not None:
        return "missing_field"
    if not isinstance(reply.text, str) or not reply.text.strip():
        return "missing_field"
    try:
        loaded = json.loads(reply.text)
    except json.JSONDecodeError:
        return "missing_field"
    if not isinstance(loaded, dict):
        return "missing_field"
    return loaded


def page_payload(reply: ToolReply) -> tuple[list[object] | None, str | None, str | None]:
    body = object_payload(reply)
    if isinstance(body, str):
        return None, None, body
    items = body.get("items")
    if not isinstance(items, list):
        return None, None, "missing_field"
    cursor = body.get("next_cursor", None)
    if cursor is None or cursor == "":
        return items, None, None
    if not isinstance(cursor, str) or cursor != cursor.strip() or len(cursor) > 512:
        return None, None, "missing_field"
    return items, cursor, None


def payment_fact(
    body: dict[str, object],
    expected_id: str | None,
) -> tuple[PaymentFact | None, str | None]:
    payment_id = _text(body, "id", 64)
    status = _text(body, "status", 32)
    created_at = _text(body, "created_at", 128)
    money = _money(body.get("amount"))
    if payment_id is None or status is None or created_at is None or money is None:
        return None, "missing_field"
    if expected_id is not None and payment_id != expected_id:
        return None, "wrong_order"
    amount_minor, currency = money
    return (
        PaymentFact(
            payment_id,
            status,
            amount_minor,
            currency,
            safe_payment_url(body.get("confirmation_url")),
        ),
        None,
    )


def refund_fact(
    body: dict[str, object],
    expected_id: str | None,
) -> tuple[RefundFact | None, str | None]:
    refund_id = _text(body, "id", 64)
    payment_id = _text(body, "payment_id", 64)
    status = _text(body, "status", 32)
    created_at = _text(body, "created_at", 128)
    money = _money(body.get("amount"))
    if (
        refund_id is None
        or payment_id is None
        or status is None
        or created_at is None
        or money is None
    ):
        return None, "missing_field"
    if expected_id is not None and refund_id != expected_id:
        return None, "wrong_order"
    amount_minor, currency = money
    description = body.get("description")
    marker = description if is_marker(description) else None
    return RefundFact(refund_id, payment_id, status, amount_minor, currency, marker), None


def _text(body: dict[str, object], key: str, limit: int) -> str | None:
    value = body.get(key)
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > limit:
        return None
    return value


def _money(amount: object) -> tuple[int, str] | None:
    if not isinstance(amount, dict):
        return None
    value = amount.get("value")
    currency = amount.get("currency")
    if not isinstance(value, str) or not isinstance(currency, str):
        return None
    if len(currency) != 3 or not currency.isalpha() or currency != currency.upper():
        return None
    try:
        minor = minor_from_remote(value)
    except ValueError:
        return None
    return minor, currency

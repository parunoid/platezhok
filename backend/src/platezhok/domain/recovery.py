import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

from platezhok.domain.refunds import remote_amount
from platezhok.domain.settlement import ACTIVE_STATUSES, PAYMENT_STATUSES, PaymentFact

PAYMENT_NOTICE = "Оплата не подтверждена, пока статус платежа не стал succeeded."
_HOST = "yoomoney.ru"
_PREFIX = "/api-pages/v2/payment-confirm/"
_MARKER = "platezhok-pay:"


@dataclass(frozen=True)
class RecoveryDecision:
    kind: str
    reason: str | None
    amount_minor: int | None
    payment_id: str | None


def payment_marker(operation_id: uuid.UUID) -> str:
    return f"{_MARKER}{operation_id}"


def is_payment_marker(value: object) -> bool:
    if not isinstance(value, str) or not value.startswith(_MARKER):
        return False
    token = value.removeprefix(_MARKER)
    if len(token) != 36:
        return False
    try:
        uuid.UUID(token)
    except ValueError:
        return False
    return True


def safe_payment_url(value: object) -> str | None:
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > 2000:
        return None
    if any(ord(char) < 33 or ord(char) == 127 for char in value):
        return None
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment:
        return None
    if parsed.port not in {None, 443} or parsed.hostname != _HOST:
        return None
    if not parsed.path.startswith(_PREFIX):
        return None
    return value


def payment_arguments(amount_minor: int, description: str) -> dict[str, object]:
    if not isinstance(description, str) or not description or len(description) > 128:
        raise ValueError("invalid_description")
    if any(ord(char) < 32 for char in description):
        raise ValueError("invalid_description")
    return {
        "amount": {"currency": "RUB", "value": remote_amount(amount_minor)},
        "description": description,
    }


def classify_recovery(
    *,
    order_amount_minor: int,
    currency: str,
    order_status: str,
    fulfillment_status: str,
    source: str,
    snapshot_current: bool,
    require_current_snapshot: bool,
    attempts: tuple[PaymentFact, ...],
    complete: bool,
) -> RecoveryDecision:
    if not complete:
        return RecoveryDecision("blocked", "incomplete", None, None)
    if currency != "RUB" or type(order_amount_minor) is not int or order_amount_minor <= 0:
        return RecoveryDecision("blocked", "invalid_amount", None, None)
    if order_status == "canceled" or fulfillment_status == "canceled":
        return RecoveryDecision("blocked", "not_allowed", None, None)
    if (source in {"manual", "csv"} or require_current_snapshot) and not snapshot_current:
        return RecoveryDecision("blocked", "snapshot_stale", None, None)
    if len({item.payment_id for item in attempts}) != len(attempts):
        return RecoveryDecision("blocked", "ambiguous", None, None)
    for item in attempts:
        if item.status not in PAYMENT_STATUSES:
            return RecoveryDecision("blocked", "unknown_status", None, None)
        if item.currency != "RUB" or item.amount_minor <= 0:
            return RecoveryDecision("blocked", "mismatch", None, None)
    succeeded = [item for item in attempts if item.status == "succeeded"]
    active = [item for item in attempts if item.status in ACTIVE_STATUSES]
    if succeeded and active:
        return RecoveryDecision("blocked", "ambiguous", None, None)
    paid = sum(item.amount_minor for item in succeeded)
    if succeeded and paid >= order_amount_minor:
        return RecoveryDecision("fulfill", "fulfillment", None, None)
    if succeeded:
        return RecoveryDecision("blocked", "partial", None, None)
    if len(active) > 1:
        return RecoveryDecision("blocked", "ambiguous", None, None)
    if len(active) == 1:
        attempt = active[0]
        if attempt.amount_minor != order_amount_minor:
            return RecoveryDecision("blocked", "price_changed", None, None)
        if safe_payment_url(attempt.confirmation_url) is None:
            return RecoveryDecision("blocked", "missing_url", None, None)
        return RecoveryDecision("reuse", None, order_amount_minor, attempt.payment_id)
    return RecoveryDecision("create", None, order_amount_minor, None)

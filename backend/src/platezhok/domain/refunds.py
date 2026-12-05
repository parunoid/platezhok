import re
import uuid

from platezhok.domain.money import require_minor
from platezhok.domain.orders import OrderContext, RefundPolicy, policy_allows
from platezhok.domain.settlement import PaymentFact, RefundFact

CARD_NOTICE = (
    "Статус succeeded означает, что возврат создан в ЮKassa. "
    "Поступление денег на карту этим статусом не подтверждается."
)
_HELD = frozenset({"pending", "succeeded"})
_MARKER = re.compile(
    r"^platezhok:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def marker_for(operation_id: uuid.UUID) -> str:
    return f"platezhok:{operation_id}"


def is_marker(value: object) -> bool:
    return isinstance(value, str) and _MARKER.fullmatch(value) is not None


def remote_amount(amount_minor: int) -> str:
    minor = require_minor(amount_minor)
    return f"{minor // 100}.{minor % 100:02d}"


def acceptable_payment_id(value: str) -> bool:
    return len(value) == 36 and value == value.strip() and " " not in value


def refund_arguments(payment_id: str, amount_minor: int, description: str) -> dict[str, object]:
    if not acceptable_payment_id(payment_id):
        raise ValueError("invalid_payment")
    if not isinstance(description, str) or not description or len(description) > 250:
        raise ValueError("invalid_description")
    if any(ord(char) < 32 for char in description):
        raise ValueError("invalid_description")
    return {
        "payment_id": payment_id,
        "amount": {"currency": "RUB", "value": remote_amount(amount_minor)},
        "description": description,
    }


def refund_room(payment: PaymentFact, refunds: tuple[RefundFact, ...]) -> int | None:
    if payment.status != "succeeded" or payment.currency != "RUB" or payment.amount_minor <= 0:
        return None
    held = 0
    for refund in refunds:
        if refund.payment_id != payment.payment_id or refund.status == "canceled":
            continue
        if refund.status not in _HELD or refund.currency != "RUB":
            return None
        held += refund.amount_minor
    if held > payment.amount_minor:
        return None
    return payment.amount_minor - held


def bind_refund_payment(
    payments: tuple[PaymentFact, ...],
    refunds: tuple[RefundFact, ...],
    amount_minor: int,
    allowed: frozenset[str],
    requested: str | None,
) -> tuple[str | None, str | None]:
    if requested is not None and requested not in allowed:
        return None, "outside_scope"
    candidates: list[str] = []
    for payment in payments:
        if payment.payment_id not in allowed:
            continue
        room = refund_room(payment, refunds)
        if room is not None and room >= amount_minor:
            candidates.append(payment.payment_id)
    if requested is not None:
        if requested in candidates:
            return requested, None
        return None, "ambiguous"
    if len(candidates) == 1:
        return candidates[0], None
    return None, "ambiguous"


def recheck_refund(
    *,
    order: OrderContext,
    policy: RefundPolicy,
    payment: PaymentFact | None,
    refunds: tuple[RefundFact, ...],
    refunds_complete: bool,
    payment_id: str,
    amount_minor: int,
    order_revision: int,
    order_amount_minor: int,
) -> str | None:
    if order.revision != order_revision or order.amount_minor != order_amount_minor:
        return "stale"
    if order.currency != "RUB" or payment_id not in order.payment_ids:
        return "stale"
    if order.snapshot_state != "current" and (
        order.source in {"manual", "csv"} or policy.require_current_snapshot
    ):
        return "snapshot_stale"
    if not policy_allows(
        policy,
        amount_minor,
        "RUB",
        snapshot_current=order.snapshot_state == "current",
    ):
        return "policy"
    if not refunds_complete or payment is None or payment.payment_id != payment_id:
        return "incomplete"
    room = refund_room(payment, refunds)
    if room is None or amount_minor > room:
        return "stale"
    return None

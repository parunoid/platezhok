from dataclasses import dataclass
from decimal import Decimal

PAYMENT_STATUSES = frozenset({"pending", "waiting_for_capture", "succeeded", "canceled"})
REFUND_STATUSES = frozenset({"pending", "succeeded", "canceled"})
ACTIVE_STATUSES = frozenset({"pending", "waiting_for_capture"})
HELD_STATUSES = frozenset({"pending", "succeeded"})


@dataclass(frozen=True)
class PaymentFact:
    payment_id: str
    status: str
    amount_minor: int
    currency: str
    confirmation_url: str | None = None


@dataclass(frozen=True)
class RefundFact:
    refund_id: str
    payment_id: str
    status: str
    amount_minor: int
    currency: str
    description: str | None = None


@dataclass(frozen=True)
class Settlement:
    reason: str | None
    paid_minor: int | None
    held_refund_minor: int | None
    net_minor: int | None
    refundable_minor: int | None
    duplicate: bool
    recoverable: bool
    active_attempt: bool


def blocked(reason: str) -> Settlement:
    return Settlement(reason, None, None, None, None, False, False, False)


def assess(
    *,
    order_minor: int,
    currency: str,
    allowed_ids: frozenset[str],
    payments: tuple[PaymentFact, ...],
    refunds: tuple[RefundFact, ...],
    payments_known: bool = True,
    refunds_complete: bool = True,
) -> Settlement:
    if not payments_known or not refunds_complete:
        return blocked("incomplete")
    if len({item.payment_id for item in payments}) != len(payments):
        return blocked("ambiguous")
    if len({item.refund_id for item in refunds}) != len(refunds):
        return blocked("ambiguous")
    owned = tuple(item for item in payments if item.payment_id in allowed_ids)
    if {item.payment_id for item in owned} != set(allowed_ids):
        return blocked("missing")
    for payment in owned:
        if payment.status not in PAYMENT_STATUSES:
            return blocked("unknown_status")
        if payment.currency != currency:
            return blocked("mismatch")
    by_id = {item.payment_id: item for item in owned}
    paid = sum(
        (Decimal(item.amount_minor) for item in owned if item.status == "succeeded"),
        start=Decimal(0),
    )
    held = Decimal(0)
    for refund in refunds:
        if refund.payment_id not in allowed_ids:
            continue
        if refund.status not in REFUND_STATUSES:
            return blocked("unknown_status")
        if refund.status == "canceled":
            continue
        payment = by_id.get(refund.payment_id)
        if payment is None or payment.status != "succeeded":
            return blocked("mismatch")
        if refund.currency != currency:
            return blocked("mismatch")
        held += Decimal(refund.amount_minor)
    if held > paid:
        return blocked("exceeded")
    net = int(paid - held)
    paid_minor = int(paid)
    held_minor = int(held)
    active = any(item.status in ACTIVE_STATUSES for item in owned)
    return Settlement(
        None,
        paid_minor,
        held_minor,
        net,
        net,
        net > order_minor,
        net < order_minor and not active,
        active,
    )

from dataclasses import dataclass

from platezhok.application.ports import PaymentReader
from platezhok.application.reads import ToolEvidence
from platezhok.domain.errors import OrderError
from platezhok.domain.settlement import PaymentFact, Settlement, assess, blocked


@dataclass(frozen=True)
class Reconciliation:
    settlement: Settlement
    evidence: tuple[ToolEvidence, ...]
    payments_list_complete: bool


class ReadFailure(OrderError):
    def __init__(self, code: str, evidence: tuple[ToolEvidence, ...]) -> None:
        super().__init__(code)
        self.evidence = evidence


async def reconcile(
    reader: PaymentReader,
    *,
    order_minor: int,
    currency: str,
    payment_ids: tuple[str, ...],
) -> Reconciliation:
    if type(order_minor) is not int or order_minor <= 0:
        raise OrderError("invalid_amount")
    if currency != "RUB":
        raise OrderError("invalid_currency")
    allowed = _ids(payment_ids)
    evidence: list[ToolEvidence] = []
    facts: list[PaymentFact] = []
    refunds = []
    failure: str | None = None
    for payment_id in allowed:
        read = await reader.get_payment(payment_id)
        evidence.extend(read.evidence)
        if read.reason is not None or read.fact is None:
            failure = failure or read.reason or "missing"
        else:
            facts.append(read.fact)
        listed = await reader.list_refunds(payment_id)
        evidence.extend(listed.evidence)
        if listed.complete and listed.reason is None:
            refunds.extend(listed.facts)
        else:
            failure = failure or listed.reason or "incomplete"
    payments = await reader.list_payments(frozenset(allowed))
    evidence.extend(payments.evidence)
    if payments.reason not in {None, "incomplete"}:
        failure = failure or payments.reason
    if failure is not None:
        settlement = blocked(failure)
    else:
        settlement = assess(
            order_minor=order_minor,
            currency=currency,
            allowed_ids=frozenset(allowed),
            payments=tuple(facts),
            refunds=tuple(refunds),
        )
        problem = _contradiction(payments.complete, tuple(facts), payments.facts)
        if problem is not None:
            settlement = blocked(problem)
    list_complete = payments.complete and payments.reason is None
    return Reconciliation(settlement, tuple(evidence), list_complete)


def require_remote_id(value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > 64:
        raise OrderError("invalid_payment")
    return value


def _ids(payment_ids: tuple[str, ...]) -> tuple[str, ...]:
    cleaned = tuple(require_remote_id(item) for item in payment_ids)
    if len(set(cleaned)) != len(cleaned):
        raise OrderError("invalid_payment")
    return tuple(sorted(cleaned))


def _contradiction(
    complete: bool,
    facts: tuple[PaymentFact, ...],
    listed: tuple[PaymentFact, ...],
) -> str | None:
    by_id = {item.payment_id: item for item in listed}
    if len(by_id) != len(listed):
        return "mismatch"
    for fact in facts:
        other = by_id.get(fact.payment_id)
        if other is None:
            if complete:
                return "mismatch"
            continue
        if other != fact:
            return "mismatch"
    return None

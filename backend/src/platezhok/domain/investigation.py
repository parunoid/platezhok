import hashlib
import re
from dataclasses import dataclass

from platezhok.domain.enums import CaseState
from platezhok.domain.orders import RefundPolicy, policy_allows
from platezhok.domain.recovery import RecoveryDecision, classify_recovery
from platezhok.domain.settlement import PaymentFact, Settlement

MAX_STEPS = 8
MAX_CALLS = 16
MAX_SECONDS = 60
MAX_PARALLEL = 2
MAX_MESSAGE = 2000

_OUTCOMES = frozenset({"status_answer", "refund_proposal", "recover_payment", "ask", "escalate"})
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass(frozen=True)
class Resolution:
    outcome: str
    case_state: str
    public_answer: str
    reason: str | None
    amount_minor: int | None
    payment_id: str | None = None


def clean_message(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid_message")
    text = value.strip()
    if not text or len(text) > MAX_MESSAGE or _CONTROL.search(text):
        raise ValueError("invalid_message")
    return text


def can_start(active: int, limit: int = MAX_PARALLEL) -> bool:
    return type(active) is int and active >= 0 and active < limit


def fingerprint(
    order_id: str,
    outcome: str,
    amount_minor: int | None,
    evidence_ids: tuple[str, ...],
    *,
    payment_id: str = "",
    revision: int = 0,
) -> str:
    parts = [
        order_id,
        payment_id,
        outcome,
        str(amount_minor or 0),
        str(revision),
        *sorted(evidence_ids),
    ]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def decide(
    requested: str,
    settlement: Settlement | None,
    policy: RefundPolicy | None,
    *,
    snapshot_current: bool,
    amount_minor: int | None,
    order_id: str,
    checks_done: bool,
    attempts: tuple[PaymentFact, ...] = (),
    attempts_complete: bool = False,
    order_amount_minor: int | None = None,
    order_status: str = "unpaid",
    fulfillment_status: str = "pending",
    source: str = "api",
) -> Resolution:
    if requested not in _OUTCOMES or not checks_done or settlement is None:
        return _escalate(order_id, "incomplete")
    if requested == "escalate":
        return _escalate(order_id, "model")
    if requested == "ask":
        if settlement.reason is not None:
            return _escalate(order_id, settlement.reason)
        return Resolution(
            "ask",
            CaseState.WAITING.value,
            f"По заказу {order_id} нужно уточнение.",
            None,
            None,
        )
    if settlement.reason is not None or settlement.refundable_minor is None:
        return _escalate(order_id, settlement.reason or "incomplete")
    if requested == "status_answer":
        return Resolution(
            "status_answer",
            CaseState.RESOLVED.value,
            _status_text(order_id, settlement),
            None,
            None,
        )
    if requested == "recover_payment":
        if attempts_complete and order_amount_minor is not None:
            return _recovery_resolution(
                order_id,
                classify_recovery(
                    order_amount_minor=order_amount_minor,
                    currency="RUB",
                    order_status=order_status,
                    fulfillment_status=fulfillment_status,
                    source=source,
                    snapshot_current=snapshot_current,
                    require_current_snapshot=(
                        policy.require_current_snapshot if policy is not None else False
                    ),
                    attempts=attempts,
                    complete=True,
                ),
            )
        if not settlement.recoverable:
            return _escalate(order_id, "not_recoverable")
        return Resolution(
            "recover_payment",
            CaseState.RESOLVED.value,
            (
                f"По заказу {order_id} есть задолженность и нет другой действующей оплаты. "
                "Новая оплата ещё не создана."
            ),
            None,
            None,
        )
    if requested != "refund_proposal":
        return _escalate(order_id, "incomplete")
    if type(amount_minor) is not int or amount_minor <= 0:
        return _escalate(order_id, "invalid_amount")
    if amount_minor > settlement.refundable_minor:
        return _escalate(order_id, "exceeded")
    if policy is None or not policy_allows(
        policy,
        amount_minor,
        "RUB",
        snapshot_current=snapshot_current,
    ):
        return _escalate(order_id, "policy")
    return Resolution(
        "refund_proposal",
        CaseState.RESOLVED.value,
        (
            f"По заказу {order_id} можно согласовать возврат {_rubles(amount_minor)} RUB. "
            "Возврат ещё не выполнен."
        ),
        None,
        amount_minor,
    )


def _recovery_resolution(order_id: str, decision: RecoveryDecision) -> Resolution:
    if decision.kind == "create":
        return Resolution(
            "recover_payment",
            CaseState.RESOLVED.value,
            (
                f"По заказу {order_id} есть задолженность и нет другой действующей оплаты. "
                "Новая оплата ещё не создана."
            ),
            None,
            decision.amount_minor,
        )
    if decision.kind == "reuse":
        return Resolution(
            "recover_payment",
            CaseState.RESOLVED.value,
            (
                f"По заказу {order_id} есть действующая ссылка на оплату. "
                "Новый платёж не создаётся."
            ),
            None,
            decision.amount_minor,
            decision.payment_id,
        )
    if decision.kind == "fulfill":
        return Resolution(
            "escalate",
            CaseState.ESCALATED.value,
            f"Заказ {order_id} уже оплачен. Повторная оплата не предлагается.",
            "fulfillment",
            None,
        )
    return _escalate(order_id, decision.reason or "not_recoverable")


def _escalate(order_id: str, reason: str) -> Resolution:
    return Resolution(
        "escalate",
        CaseState.ESCALATED.value,
        f"Обращение по заказу {order_id} передано оператору.",
        reason,
        None,
    )


def _status_text(order_id: str, settlement: Settlement) -> str:
    paid = _rubles(settlement.paid_minor or 0)
    held = _rubles(settlement.held_refund_minor or 0)
    left = _rubles(settlement.refundable_minor or 0)
    text = f"Заказ {order_id}: оплачено {paid} RUB, в возвратах {held} RUB, остаток {left} RUB."
    if settlement.duplicate:
        text += " Сумма оплат больше суммы заказа."
    if settlement.recoverable:
        text += " Есть задолженность и нет другой действующей оплаты."
    return text


def _rubles(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"

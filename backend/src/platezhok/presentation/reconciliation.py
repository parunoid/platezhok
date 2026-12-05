import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.ports import PaymentReader
from platezhok.application.reads import ToolEvidence
from platezhok.application.reconciliation import ReadFailure, Reconciliation, reconcile
from platezhok.domain.orders import OrderContext
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.evidence import record_reads
from platezhok.infrastructure.identity import add_audit


class EvidenceView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    latency_ms: int
    subject: str
    ok: bool
    status: str | None = None
    amount_minor: int | None = None
    currency: str | None = None


class ReconciliationView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    currency: str
    reason: str | None
    paid_minor: int | None
    held_refund_minor: int | None
    net_minor: int | None
    refundable_minor: int | None
    duplicate: bool
    recoverable: bool
    active_attempt: bool
    payments_list_complete: bool
    evidence: list[EvidenceView]


ReaderFactory = Callable[[], AbstractAsyncContextManager[PaymentReader]]


async def run_reconciliation(
    session_factory: sessionmaker[Session],
    readers: ReaderFactory,
    order: OrderContext,
    order_row_id: uuid.UUID,
    shop_id: uuid.UUID,
    actor: str,
    profile_id: uuid.UUID,
    now: datetime,
) -> ReconciliationView:
    try:
        async with readers() as reader:
            result = await reconcile(
                reader,
                order_minor=order.amount_minor,
                currency=order.currency,
                payment_ids=order.payment_ids,
            )
    except ReadFailure as exc:
        _persist(
            session_factory,
            shop_id,
            order_row_id,
            exc.evidence,
            actor,
            profile_id,
            order.order_id,
            now,
        )
        raise
    _persist(
        session_factory,
        shop_id,
        order_row_id,
        result.evidence,
        actor,
        profile_id,
        order.order_id,
        now,
    )
    return _view(order, result)


def _persist(
    session_factory: sessionmaker[Session],
    shop_id: uuid.UUID,
    order_id: uuid.UUID,
    evidence: tuple[ToolEvidence, ...],
    actor: str,
    profile_id: uuid.UUID,
    subject: str,
    now: datetime,
) -> None:
    with unit(session_factory) as session:
        if evidence:
            record_reads(
                session,
                shop_id=shop_id,
                order_id=order_id,
                evidence=evidence,
                now=now,
            )
        add_audit(session, shop_id, actor, "reconcile", profile_id, subject[:64], now)


def _view(order: OrderContext, result: Reconciliation) -> ReconciliationView:
    settlement = result.settlement
    return ReconciliationView(
        order_id=order.order_id,
        currency=order.currency,
        reason=settlement.reason,
        paid_minor=settlement.paid_minor,
        held_refund_minor=settlement.held_refund_minor,
        net_minor=settlement.net_minor,
        refundable_minor=settlement.refundable_minor,
        duplicate=settlement.duplicate,
        recoverable=settlement.recoverable,
        active_attempt=settlement.active_attempt,
        payments_list_complete=result.payments_list_complete,
        evidence=[_evidence(item) for item in result.evidence],
    )


def _evidence(item: ToolEvidence) -> EvidenceView:
    return EvidenceView(
        tool=item.tool,
        latency_ms=item.latency_ms,
        subject=item.subject,
        ok=item.ok,
        status=item.status,
        amount_minor=item.amount_minor,
        currency=item.currency,
    )

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.payments import (
    MarkerReader,
    MarkerScan,
    PaymentCommand,
    PaymentCreated,
    PaymentCreator,
    PaymentRejected,
    PaymentUnclear,
)
from platezhok.application.reads import ToolEvidence
from platezhok.application.reconciliation import ReadFailure
from platezhok.domain.enums import OperationState, ProposalState
from platezhok.domain.errors import OrderError
from platezhok.domain.recovery import (
    classify_recovery,
    payment_marker,
    safe_payment_url,
)
from platezhok.domain.refunds import acceptable_payment_id
from platezhok.domain.settlement import ACTIVE_STATUSES, PaymentFact
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.evidence import record_reads
from platezhok.infrastructure.execution import RefundGateway
from platezhok.infrastructure.identity import add_audit
from platezhok.infrastructure.models import (
    CaseRow,
    Operation,
    OrderPayment,
    OrderRow,
    Profile,
    Proposal,
    Shop,
)
from platezhok.infrastructure.orders import context_of

_ACTIVE = frozenset(
    {
        OperationState.RESERVED.value,
        OperationState.EXECUTING.value,
        OperationState.UNKNOWN.value,
    }
)
_CREATED = frozenset({"pending", "waiting_for_capture", "succeeded"})


@dataclass(frozen=True)
class ReservedCheckout:
    proposal_id: uuid.UUID
    operation_id: uuid.UUID
    case_id: uuid.UUID
    shop_id: uuid.UUID
    profile_id: uuid.UUID
    order_row_id: uuid.UUID
    payment_id: str | None
    amount_minor: int
    order_revision: int
    order_amount_minor: int
    marker: str


@dataclass(frozen=True)
class OpenCheckout:
    operation_id: uuid.UUID
    shop_id: uuid.UUID
    order_row_id: uuid.UUID
    payment_id: str
    amount_minor: int
    marker: str
    state: str


class CheckoutGateway:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._factory = session_factory

    def reserve(
        self,
        proposal_id: uuid.UUID,
        *,
        profile_id: uuid.UUID,
        actor: str,
        version: int,
        context_current: bool,
        now: datetime,
    ) -> ReservedCheckout:
        reserved: ReservedCheckout | None = None
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            _lock(session, proposal.shop_id, proposal.order_id)
            session.refresh(proposal)
            if _expire(proposal, now):
                reserved = None
            else:
                reserved = _insert(
                    session,
                    proposal,
                    profile_id,
                    actor,
                    version,
                    context_current,
                    now,
                )
        if reserved is None:
            raise OrderError("proposal_expired")
        return reserved

    def load_order(self, order_row_id: uuid.UUID):
        with unit(self._factory) as session:
            row = session.get(OrderRow, order_row_id)
            shop = session.get(Shop, row.shop_id) if row is not None else None
            if row is None or shop is None:
                raise OrderError("not_found")
            return context_of(session, row), shop.refund_requires_current_snapshot

    def remember(
        self,
        reserved: ReservedCheckout,
        evidence: tuple[ToolEvidence, ...],
        now: datetime,
    ) -> None:
        if not evidence:
            return
        with unit(self._factory) as session:
            record_reads(
                session,
                shop_id=reserved.shop_id,
                order_id=reserved.order_row_id,
                evidence=evidence,
                now=now,
                case_id=reserved.case_id,
            )

    def claim(self, operation_id: uuid.UUID, now: datetime) -> bool:
        with unit(self._factory) as session:
            operation = session.get(Operation, operation_id)
            if operation is None or operation.state != OperationState.RESERVED.value:
                return False
            operation.state = OperationState.EXECUTING.value
            operation.updated_at = now
            add_audit(
                session,
                operation.shop_id,
                "system",
                "payment_executing",
                None,
                str(operation.id),
                now,
            )
            return True

    def mark_stale(self, reserved: ReservedCheckout, reason: str, now: datetime) -> None:
        with unit(self._factory) as session:
            _close(session, reserved.operation_id, OperationState.FAILED.value, reason, None, now)
            proposal = session.get(Proposal, reserved.proposal_id)
            if proposal is not None:
                proposal.state = ProposalState.STALE.value
            add_audit(
                session,
                reserved.shop_id,
                "system",
                "proposal_stale",
                None,
                str(reserved.proposal_id),
                now,
            )

    def fail(
        self,
        reserved: ReservedCheckout,
        reason: str,
        latency_ms: int | None,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            _close(
                session,
                reserved.operation_id,
                OperationState.FAILED.value,
                reason,
                latency_ms,
                now,
            )
            add_audit(
                session,
                reserved.shop_id,
                "system",
                "payment_failed",
                None,
                str(reserved.operation_id),
                now,
            )

    def unknown(
        self,
        reserved: ReservedCheckout,
        reason: str,
        latency_ms: int | None,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            _close(
                session,
                reserved.operation_id,
                OperationState.UNKNOWN.value,
                reason,
                latency_ms,
                now,
            )
            add_audit(
                session,
                reserved.shop_id,
                "system",
                "payment_unknown",
                None,
                str(reserved.operation_id),
                now,
            )

    def bind_created(
        self,
        reserved: ReservedCheckout,
        created: PaymentCreated,
        now: datetime,
    ) -> None:
        state = (
            OperationState.SUCCEEDED.value
            if created.status in _CREATED
            else OperationState.FAILED.value
        )
        with unit(self._factory) as session:
            _bind(session, reserved.shop_id, reserved.order_row_id, created.payment_id)
            operation = session.get(Operation, reserved.operation_id)
            if operation is None:
                return
            operation.state = state
            operation.payment_id = created.payment_id
            operation.remote_status = created.status
            operation.latency_ms = created.latency_ms
            operation.reason = None if state == OperationState.SUCCEEDED.value else created.status
            operation.updated_at = now
            add_audit(
                session,
                reserved.shop_id,
                "system",
                "payment_bound",
                None,
                str(operation.id),
                now,
            )

    def store_url(self, operation_id: uuid.UUID, url: str | None, now: datetime) -> None:
        safe = safe_payment_url(url)
        if safe is None:
            return
        with unit(self._factory) as session:
            operation = session.get(Operation, operation_id)
            if operation is None or operation.remote_status not in ACTIVE_STATUSES:
                return
            operation.confirmation_url = safe
            operation.updated_at = now

    def finish_reused(self, reserved: ReservedCheckout, fact: PaymentFact, now: datetime) -> None:
        with unit(self._factory) as session:
            operation = session.get(Operation, reserved.operation_id)
            if operation is None:
                return
            operation.state = OperationState.SUCCEEDED.value
            operation.remote_status = fact.status
            operation.payment_id = fact.payment_id
            operation.reason = None
            operation.confirmation_url = (
                safe_payment_url(fact.confirmation_url)
                if fact.status in ACTIVE_STATUSES
                else None
            )
            operation.updated_at = now
            add_audit(
                session,
                reserved.shop_id,
                "system",
                "payment_reused",
                None,
                str(operation.id),
                now,
            )

    def card(self, proposal_id: uuid.UUID, profile_id: uuid.UUID) -> dict[str, object]:
        return RefundGateway(self._factory).card(proposal_id, profile_id)

    def executing(self) -> tuple[OpenCheckout, ...]:
        with unit(self._factory) as session:
            rows = session.scalars(
                select(Operation).where(
                    Operation.state == OperationState.EXECUTING.value,
                    Operation.kind == "recovery",
                )
            ).all()
            return tuple(
                OpenCheckout(
                    row.id,
                    row.shop_id,
                    row.order_id,
                    row.payment_id or "",
                    row.amount_minor or 0,
                    row.marker or "",
                    row.state,
                )
                for row in rows
                if row.order_id is not None and row.marker
            )

    def adopt(self, open_row: OpenCheckout, fact: PaymentFact, now: datetime) -> None:
        if fact.payment_id != open_row.payment_id and open_row.payment_id:
            return
        if fact.amount_minor != open_row.amount_minor or fact.currency != "RUB":
            self.leave_unknown(open_row, "mismatch", now)
            return
        if fact.status not in _CREATED and fact.status != "canceled":
            self.leave_unknown(open_row, "unknown_status", now)
            return
        state = (
            OperationState.SUCCEEDED.value
            if fact.status in _CREATED
            else OperationState.FAILED.value
        )
        with unit(self._factory) as session:
            operation = session.get(Operation, open_row.operation_id)
            if operation is None or operation.state != OperationState.EXECUTING.value:
                return
            if not open_row.payment_id:
                _bind(session, open_row.shop_id, open_row.order_row_id, fact.payment_id)
            operation.payment_id = fact.payment_id
            operation.state = state
            operation.remote_status = fact.status
            operation.reason = None
            operation.confirmation_url = (
                safe_payment_url(fact.confirmation_url)
                if fact.status in ACTIVE_STATUSES
                else None
            )
            operation.updated_at = now
            add_audit(
                session,
                open_row.shop_id,
                "system",
                "payment_reconciled",
                None,
                str(operation.id),
                now,
            )

    def leave_unknown(self, open_row: OpenCheckout, reason: str, now: datetime) -> None:
        with unit(self._factory) as session:
            operation = session.get(Operation, open_row.operation_id)
            if operation is None or operation.state != OperationState.EXECUTING.value:
                return
            operation.state = OperationState.UNKNOWN.value
            operation.reason = reason[:64]
            operation.updated_at = now

    def apply_refresh(
        self,
        proposal_id: uuid.UUID,
        profile_id: uuid.UUID,
        fact: PaymentFact,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            if (proposal.kind or "refund") != "recovery":
                raise OrderError("not_recovery")
            operation = session.scalar(
                select(Operation).where(Operation.proposal_id == proposal.id)
            )
            if operation is None or operation.payment_id != fact.payment_id:
                raise OrderError("not_found")
            if fact.amount_minor != operation.amount_minor or fact.currency != "RUB":
                operation.confirmation_url = None
                operation.updated_at = now
                return
            operation.remote_status = fact.status
            operation.confirmation_url = (
                safe_payment_url(fact.confirmation_url)
                if fact.status in ACTIVE_STATUSES
                else None
            )
            operation.updated_at = now


async def execute_recovery(
    gateway: CheckoutGateway,
    reader: MarkerReader,
    writer: PaymentCreator,
    proposal_id: uuid.UUID,
    *,
    profile_id: uuid.UUID,
    actor: str,
    version: int,
    context_current: bool,
    now: datetime,
) -> dict[str, object]:
    reserved = gateway.reserve(
        proposal_id,
        profile_id=profile_id,
        actor=actor,
        version=version,
        context_current=context_current,
        now=now,
    )
    order, require_current = gateway.load_order(reserved.order_row_id)
    try:
        attempts, evidence, complete = await _attempts(reader, order.payment_ids)
    except ReadFailure as exc:
        gateway.fail(reserved, exc.code, None, now)
        raise
    gateway.remember(reserved, evidence, now)
    changed = (
        order.revision != reserved.order_revision
        or order.amount_minor != reserved.order_amount_minor
    )
    if changed:
        gateway.mark_stale(reserved, "stale", now)
        raise OrderError("stale")
    decision = classify_recovery(
        order_amount_minor=order.amount_minor,
        currency=order.currency,
        order_status=order.status,
        fulfillment_status=order.fulfillment_status,
        source=order.source,
        snapshot_current=order.snapshot_state == "current",
        require_current_snapshot=require_current,
        attempts=attempts,
        complete=complete,
    )
    expected = "reuse" if reserved.payment_id else "create"
    mismatch = decision.kind != expected or (
        expected == "reuse" and decision.payment_id != reserved.payment_id
    )
    if mismatch or decision.amount_minor != reserved.amount_minor:
        gateway.mark_stale(reserved, decision.reason or "stale", now)
        raise OrderError(decision.reason or "stale")
    if not gateway.claim(reserved.operation_id, now):
        raise OrderError("already_decided")
    if expected == "reuse":
        fact = next(item for item in attempts if item.payment_id == reserved.payment_id)
        gateway.finish_reused(reserved, fact, now)
        return gateway.card(proposal_id, profile_id)
    try:
        created = await writer.create_payment(
            PaymentCommand(reserved.amount_minor, reserved.marker)
        )
    except PaymentUnclear as exc:
        gateway.unknown(reserved, exc.code, exc.latency_ms, now)
        raise OrderError("payment_unknown") from None
    except PaymentRejected as exc:
        gateway.fail(reserved, exc.code, exc.latency_ms, now)
        raise OrderError("payment_failed") from None
    try:
        gateway.bind_created(reserved, created, now)
    except OrderError as exc:
        gateway.unknown(reserved, exc.code, created.latency_ms, now)
        raise OrderError("payment_unknown") from None
    gateway.store_url(reserved.operation_id, created.confirmation_url, now)
    return gateway.card(proposal_id, profile_id)


async def refresh_payment(
    gateway: CheckoutGateway,
    reader: MarkerReader,
    proposal_id: uuid.UUID,
    *,
    profile_id: uuid.UUID,
    now: datetime,
) -> dict[str, object]:
    card = gateway.card(proposal_id, profile_id)
    if card["kind"] != "recovery":
        raise OrderError("not_recovery")
    payment_id = card["payment_id"]
    if not isinstance(payment_id, str) or not payment_id:
        raise OrderError("not_found")
    try:
        read = await reader.get_payment(payment_id)
    except ReadFailure as exc:
        raise OrderError(exc.code) from None
    if read.fact is None or read.fact.payment_id != payment_id:
        raise OrderError("incomplete")
    gateway.apply_refresh(proposal_id, profile_id, read.fact, now)
    return gateway.card(proposal_id, profile_id)


async def reconcile_payments(gateway: CheckoutGateway, reader: MarkerReader, now: datetime) -> int:
    checked = 0
    for open_row in gateway.executing():
        checked += 1
        try:
            fact = await _resolve(reader, open_row)
        except ReadFailure:
            continue
        if fact is None:
            gateway.leave_unknown(open_row, "unmatched", now)
            continue
        gateway.adopt(open_row, fact, now)
    return checked


async def _resolve(reader: MarkerReader, open_row: OpenCheckout) -> PaymentFact | None:
    if open_row.payment_id:
        read = await reader.get_payment(open_row.payment_id)
        if read.fact is None or read.fact.payment_id != open_row.payment_id:
            return None
        return read.fact
    scan = await reader.find_by_marker(open_row.marker)
    if not isinstance(scan, MarkerScan) or not scan.complete or scan.reason is not None:
        return None
    if len(scan.facts) != 1:
        return None
    fact = scan.facts[0]
    read = await reader.get_payment(fact.payment_id)
    if (
        read.fact is None
        or read.fact.payment_id != fact.payment_id
        or read.fact.amount_minor != fact.amount_minor
        or read.fact.status != fact.status
    ):
        return None
    return read.fact


async def _attempts(
    reader: MarkerReader,
    payment_ids: tuple[str, ...],
) -> tuple[tuple[PaymentFact, ...], tuple[ToolEvidence, ...], bool]:
    facts: list[PaymentFact] = []
    evidence: list[ToolEvidence] = []
    complete = True
    for payment_id in payment_ids:
        read = await reader.get_payment(payment_id)
        evidence.extend(read.evidence)
        if read.reason is not None or read.fact is None or read.fact.payment_id != payment_id:
            complete = False
            continue
        facts.append(read.fact)
    return tuple(facts), tuple(evidence), complete


def _insert(
    session: Session,
    proposal: Proposal,
    profile_id: uuid.UUID,
    actor: str,
    version: int,
    context_current: bool,
    now: datetime,
) -> ReservedCheckout:
    if (proposal.kind or "") != "recovery":
        raise OrderError("not_recovery")
    if proposal.version != version:
        raise OrderError("stale_proposal")
    if proposal.state != ProposalState.PENDING.value:
        raise OrderError("already_decided")
    if proposal.amount_minor is None or proposal.amount_minor <= 0:
        raise OrderError("invalid_amount")
    if proposal.order_id is None:
        raise OrderError("not_found")
    if proposal.payment_id is not None and not acceptable_payment_id(proposal.payment_id):
        raise OrderError("invalid_payment")
    if proposal.order_source in {"manual", "csv"} and not context_current:
        raise OrderError("context_unconfirmed")
    if proposal.order_source in {"manual", "csv"} and proposal.snapshot_state != "current":
        raise OrderError("snapshot_stale")
    if session.scalar(select(Operation.id).where(Operation.proposal_id == proposal.id)):
        raise OrderError("already_decided")
    active = session.scalar(
        select(Operation.id).where(
            Operation.shop_id == proposal.shop_id,
            Operation.order_id == proposal.order_id,
            Operation.state.in_(_ACTIVE),
        )
    )
    if active is not None:
        raise OrderError("operation_limited")
    operation_id = uuid.uuid4()
    proposal.state = ProposalState.APPROVED.value
    proposal.decided_by = actor[:64]
    session.add(
        Operation(
            id=operation_id,
            proposal_id=proposal.id,
            shop_id=proposal.shop_id,
            order_id=proposal.order_id,
            payment_id=proposal.payment_id,
            state=OperationState.RESERVED.value,
            amount_minor=proposal.amount_minor,
            marker=payment_marker(operation_id),
            kind="recovery",
            created_at=now,
            updated_at=now,
        )
    )
    add_audit(
        session,
        proposal.shop_id,
        actor,
        "proposal_approved",
        profile_id,
        str(proposal.id),
        now,
    )
    try:
        session.flush()
    except IntegrityError:
        raise OrderError("operation_limited") from None
    return ReservedCheckout(
        proposal.id,
        operation_id,
        proposal.case_id,
        proposal.shop_id,
        profile_id,
        proposal.order_id,
        proposal.payment_id,
        proposal.amount_minor,
        proposal.order_revision or 0,
        proposal.order_amount_minor or 0,
        payment_marker(operation_id),
    )


def _proposal(session: Session, proposal_id: uuid.UUID, profile_id: uuid.UUID) -> Proposal:
    proposal = session.get(Proposal, proposal_id)
    profile = session.get(Profile, profile_id)
    if proposal is None or profile is None or proposal.shop_id != profile.shop_id:
        raise OrderError("not_found")
    case = session.get(CaseRow, proposal.case_id)
    if case is None or case.profile_id != profile.id or case.shop_id != proposal.shop_id:
        raise OrderError("profile_scope")
    return proposal


def _expire(proposal: Proposal, now: datetime) -> bool:
    if proposal.state != ProposalState.PENDING.value:
        return False
    expires = proposal.expires_at
    if expires is None:
        return False
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if expires > now:
        return False
    proposal.state = ProposalState.EXPIRED.value
    return True


def _lock(session: Session, shop_id: uuid.UUID, order_id: uuid.UUID | None) -> None:
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(select(Shop.id).where(Shop.id == shop_id).with_for_update())
    if order_id is not None:
        session.execute(select(OrderRow.id).where(OrderRow.id == order_id).with_for_update())


def _close(
    session: Session,
    operation_id: uuid.UUID,
    state: str,
    reason: str,
    latency_ms: int | None,
    now: datetime,
) -> None:
    operation = session.get(Operation, operation_id)
    if operation is None:
        return
    operation.state = state
    operation.reason = reason[:64]
    operation.latency_ms = latency_ms
    operation.updated_at = now


def _bind(session: Session, shop_id: uuid.UUID, order_id: uuid.UUID, payment_id: str) -> None:
    existing = session.scalar(
        select(OrderPayment).where(
            OrderPayment.shop_id == shop_id,
            OrderPayment.payment_id == payment_id,
        )
    )
    if existing is not None:
        if existing.order_id != order_id:
            raise OrderError("duplicate_payment")
        return
    last = session.scalar(
        select(func.max(OrderPayment.position)).where(OrderPayment.order_id == order_id)
    )
    session.add(
        OrderPayment(
            shop_id=shop_id,
            order_id=order_id,
            payment_id=payment_id,
            position=0 if last is None else int(last) + 1,
        )
    )

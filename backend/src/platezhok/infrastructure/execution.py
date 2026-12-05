import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.ports import PaymentReader
from platezhok.application.reads import ToolEvidence
from platezhok.application.reconciliation import ReadFailure
from platezhok.application.refunds import (
    RefundCommand,
    RefundCreated,
    RefundRejected,
    RefundUnclear,
    RefundWriter,
)
from platezhok.domain.enums import CaseState, OperationState, ProposalState
from platezhok.domain.errors import OrderError
from platezhok.domain.orders import OrderContext, RefundPolicy
from platezhok.domain.recovery import PAYMENT_NOTICE, safe_payment_url
from platezhok.domain.refunds import (
    CARD_NOTICE,
    acceptable_payment_id,
    marker_for,
    recheck_refund,
)
from platezhok.domain.settlement import ACTIVE_STATUSES, RefundFact
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.evidence import record_reads
from platezhok.infrastructure.identity import add_audit
from platezhok.infrastructure.models import CaseRow, Operation, OrderRow, Profile, Proposal, Shop
from platezhok.infrastructure.orders import context_of

_ACTIVE = frozenset(
    {
        OperationState.RESERVED.value,
        OperationState.EXECUTING.value,
        OperationState.UNKNOWN.value,
    }
)
_CREATED = frozenset({"pending", "succeeded"})


@dataclass(frozen=True)
class ReservedRefund:
    proposal_id: uuid.UUID
    operation_id: uuid.UUID
    case_id: uuid.UUID
    shop_id: uuid.UUID
    profile_id: uuid.UUID
    order_row_id: uuid.UUID
    payment_id: str
    amount_minor: int
    order_revision: int
    order_amount_minor: int
    marker: str


@dataclass(frozen=True)
class StuckOperation:
    operation_id: uuid.UUID
    shop_id: uuid.UUID
    payment_id: str
    amount_minor: int
    marker: str


class RefundGateway:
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
    ) -> ReservedRefund:
        reserved: ReservedRefund | None = None
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            _lock(session, proposal.shop_id, proposal.order_id)
            session.refresh(proposal)
            if not _expire(proposal, now):
                reserved = _insert_reservation(
                    session,
                    proposal,
                    profile_id=profile_id,
                    actor=actor,
                    version=version,
                    context_current=context_current,
                    now=now,
                )
        if reserved is None:
            raise OrderError("proposal_expired")
        return reserved

    def current_order(self, order_row_id: uuid.UUID) -> tuple[OrderContext, RefundPolicy]:
        with unit(self._factory) as session:
            row = session.get(OrderRow, order_row_id)
            shop = session.get(Shop, row.shop_id) if row is not None else None
            if row is None or shop is None:
                raise OrderError("not_found")
            return context_of(session, row), RefundPolicy(
                shop.currency,
                shop.refund_max_minor,
                shop.refund_requires_current_snapshot,
            )

    def remember(
        self,
        reserved: ReservedRefund,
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
                "refund_executing",
                None,
                str(operation.id),
                now,
            )
            return True

    def mark_stale(self, reserved: ReservedRefund, reason: str, now: datetime) -> None:
        with unit(self._factory) as session:
            _close(
                session,
                reserved,
                OperationState.FAILED.value,
                reason,
                None,
                now,
                "proposal_stale",
            )
            proposal = session.get(Proposal, reserved.proposal_id)
            if proposal is not None:
                proposal.state = ProposalState.STALE.value

    def fail(
        self,
        reserved: ReservedRefund,
        reason: str,
        latency_ms: int | None,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            _close(
                session,
                reserved,
                OperationState.FAILED.value,
                reason,
                latency_ms,
                now,
                "refund_failed",
            )

    def unknown(
        self,
        reserved: ReservedRefund,
        reason: str,
        latency_ms: int | None,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            _close(
                session,
                reserved,
                OperationState.UNKNOWN.value,
                reason,
                latency_ms,
                now,
                "refund_unknown",
            )

    def created(self, reserved: ReservedRefund, result: RefundCreated, now: datetime) -> None:
        state = (
            OperationState.SUCCEEDED.value
            if result.status in _CREATED
            else OperationState.FAILED.value
        )
        action = "refund_succeeded" if state == OperationState.SUCCEEDED.value else "refund_failed"
        with unit(self._factory) as session:
            operation = session.get(Operation, reserved.operation_id)
            if operation is None:
                return
            operation.state = state
            operation.refund_id = result.refund_id
            operation.remote_status = result.status
            operation.latency_ms = result.latency_ms
            operation.reason = None
            operation.updated_at = now
            add_audit(session, operation.shop_id, "system", action, None, str(operation.id), now)

    def reject(
        self,
        proposal_id: uuid.UUID,
        *,
        profile_id: uuid.UUID,
        actor: str,
        version: int,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            if proposal.version != version:
                raise OrderError("stale_proposal")
            if proposal.state != ProposalState.PENDING.value:
                raise OrderError("already_decided")
            proposal.state = ProposalState.REJECTED.value
            proposal.decided_by = actor[:64]
            add_audit(
                session,
                proposal.shop_id,
                actor,
                "proposal_rejected",
                profile_id,
                str(proposal.id),
                now,
            )

    def clarify(
        self,
        proposal_id: uuid.UUID,
        *,
        profile_id: uuid.UUID,
        actor: str,
        version: int,
        now: datetime,
    ) -> None:
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            if proposal.version != version:
                raise OrderError("stale_proposal")
            if proposal.state != ProposalState.PENDING.value:
                raise OrderError("already_decided")
            case = session.get(CaseRow, proposal.case_id)
            order = session.get(OrderRow, proposal.order_id) if proposal.order_id else None
            external = order.external_id if order is not None else ""
            if case is not None:
                case.state = CaseState.WAITING.value
                case.outcome = "ask"
                case.reason = "clarification"
                case.public_answer = f"По заказу {external} нужно уточнение."[:500]
                case.updated_at = now
            add_audit(
                session,
                proposal.shop_id,
                actor,
                "proposal_clarified",
                profile_id,
                str(proposal.id),
                now,
            )

    def kind(self, proposal_id: uuid.UUID, profile_id: uuid.UUID) -> str:
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            return proposal.kind or "refund"

    def card(self, proposal_id: uuid.UUID, profile_id: uuid.UUID) -> dict[str, object]:
        with unit(self._factory) as session:
            proposal = _proposal(session, proposal_id, profile_id)
            order = session.get(OrderRow, proposal.order_id) if proposal.order_id else None
            operation = session.scalar(
                select(Operation).where(Operation.proposal_id == proposal.id)
            )
            return _card(proposal, order.external_id if order is not None else "", operation)

    def release_reserved(self, now: datetime) -> int:
        with unit(self._factory) as session:
            rows = session.scalars(
                select(Operation).where(Operation.state == OperationState.RESERVED.value)
            ).all()
            for operation in rows:
                operation.state = OperationState.FAILED.value
                operation.reason = "not_sent"
                operation.updated_at = now
                add_audit(
                    session,
                    operation.shop_id,
                    "system",
                    "refund_not_sent",
                    None,
                    str(operation.id),
                    now,
                )
            return len(rows)

    def executing(self) -> tuple[StuckOperation, ...]:
        with unit(self._factory) as session:
            rows = session.scalars(
                select(Operation).where(
                    Operation.state == OperationState.EXECUTING.value,
                    or_(Operation.kind.is_(None), Operation.kind != "recovery"),
                )
            ).all()
            return tuple(
                StuckOperation(
                    row.id,
                    row.shop_id,
                    row.payment_id or "",
                    row.amount_minor or 0,
                    row.marker or "",
                )
                for row in rows
                if row.payment_id and row.marker
            )

    def adopt(self, stuck: StuckOperation, fact: RefundFact, now: datetime) -> None:
        if fact.status in _CREATED:
            state = OperationState.SUCCEEDED.value
            action = "refund_reconciled"
        elif fact.status == "canceled":
            state = OperationState.FAILED.value
            action = "refund_reconciled"
        else:
            self.mark_unknown(stuck, "unknown_status", now)
            return
        with unit(self._factory) as session:
            operation = session.get(Operation, stuck.operation_id)
            if operation is None or operation.state != OperationState.EXECUTING.value:
                return
            operation.state = state
            operation.refund_id = fact.refund_id
            operation.remote_status = fact.status
            operation.reason = None
            operation.updated_at = now
            add_audit(session, operation.shop_id, "system", action, None, str(operation.id), now)

    def mark_unknown(self, stuck: StuckOperation, reason: str, now: datetime) -> None:
        with unit(self._factory) as session:
            operation = session.get(Operation, stuck.operation_id)
            if operation is None or operation.state != OperationState.EXECUTING.value:
                return
            operation.state = OperationState.UNKNOWN.value
            operation.reason = reason[:64]
            operation.updated_at = now
            add_audit(
                session,
                operation.shop_id,
                "system",
                "refund_unknown",
                None,
                str(operation.id),
                now,
            )


async def execute_approval(
    gateway: RefundGateway,
    reader: PaymentReader,
    writer: RefundWriter,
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
    try:
        payment = await reader.get_payment(reserved.payment_id)
        listed = await reader.list_refunds(reserved.payment_id)
    except ReadFailure as exc:
        gateway.fail(reserved, exc.code, None, now)
        raise
    gateway.remember(reserved, payment.evidence + listed.evidence, now)
    order, policy = gateway.current_order(reserved.order_row_id)
    reason = recheck_refund(
        order=order,
        policy=policy,
        payment=payment.fact,
        refunds=listed.facts,
        refunds_complete=listed.complete and listed.reason is None,
        payment_id=reserved.payment_id,
        amount_minor=reserved.amount_minor,
        order_revision=reserved.order_revision,
        order_amount_minor=reserved.order_amount_minor,
    )
    if reason is not None:
        gateway.mark_stale(reserved, reason, now)
        raise OrderError(reason)
    if not gateway.claim(reserved.operation_id, now):
        raise OrderError("already_decided")
    command = RefundCommand(reserved.payment_id, reserved.amount_minor, reserved.marker)
    try:
        created = await writer.create_refund(command)
    except RefundUnclear as exc:
        gateway.unknown(reserved, exc.code, exc.latency_ms, now)
        raise OrderError("refund_unknown") from None
    except RefundRejected as exc:
        gateway.fail(reserved, exc.code, exc.latency_ms, now)
        raise OrderError("refund_failed") from None
    gateway.created(reserved, created, now)
    return gateway.card(proposal_id, profile_id)


async def reconcile_executing(gateway: RefundGateway, reader: PaymentReader, now: datetime) -> int:
    checked = 0
    for stuck in gateway.executing():
        checked += 1
        try:
            listed = await reader.list_refunds(stuck.payment_id)
            if not listed.complete or listed.reason is not None:
                gateway.mark_unknown(stuck, "incomplete", now)
                continue
            matches = [item for item in listed.facts if item.description == stuck.marker]
            if len(matches) != 1:
                gateway.mark_unknown(stuck, "unmatched", now)
                continue
            read = await reader.get_refund(matches[0].refund_id)
        except ReadFailure:
            continue
        fact = read.fact
        if (
            fact is None
            or fact.refund_id != matches[0].refund_id
            or fact.payment_id != stuck.payment_id
            or fact.amount_minor != stuck.amount_minor
            or fact.description != stuck.marker
        ):
            gateway.mark_unknown(stuck, "mismatch", now)
            continue
        gateway.adopt(stuck, fact, now)
    return checked


def _insert_reservation(
    session: Session,
    proposal: Proposal,
    *,
    profile_id: uuid.UUID,
    actor: str,
    version: int,
    context_current: bool,
    now: datetime,
) -> ReservedRefund:
    if proposal.kind == "recovery":
        raise OrderError("not_refund")
    _ready(proposal, version, context_current, now)
    if session.scalar(select(Operation.id).where(Operation.proposal_id == proposal.id)):
        raise OrderError("already_decided")
    active = session.scalar(
        select(Operation.id).where(
            Operation.shop_id == proposal.shop_id,
            Operation.payment_id == proposal.payment_id,
            Operation.state.in_(_ACTIVE),
        )
    )
    if active is not None:
        raise OrderError("operation_limited")
    operation_id = uuid.uuid4()
    payment_id = proposal.payment_id or ""
    amount = proposal.amount_minor or 0
    order_row_id = proposal.order_id
    if order_row_id is None:
        raise OrderError("not_found")
    proposal.state = ProposalState.APPROVED.value
    proposal.decided_by = actor[:64]
    session.add(
        Operation(
            id=operation_id,
            proposal_id=proposal.id,
            shop_id=proposal.shop_id,
            order_id=order_row_id,
            payment_id=payment_id,
                    state=OperationState.RESERVED.value,
                    amount_minor=amount,
                    marker=marker_for(operation_id),
                    kind="refund",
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
    return ReservedRefund(
        proposal.id,
        operation_id,
        proposal.case_id,
        proposal.shop_id,
        profile_id,
        order_row_id,
        payment_id,
        amount,
        proposal.order_revision or 0,
        proposal.order_amount_minor or 0,
        marker_for(operation_id),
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
    expires = _aware(proposal.expires_at) if proposal.expires_at is not None else None
    if expires is None or expires > now:
        return False
    proposal.state = ProposalState.EXPIRED.value
    return True


def _ready(proposal: Proposal, version: int, context_current: bool, now: datetime) -> None:
    del now
    if proposal.version != version:
        raise OrderError("stale_proposal")
    if proposal.state != ProposalState.PENDING.value:
        raise OrderError("already_decided")
    if not proposal.payment_id or proposal.amount_minor is None:
        raise OrderError("not_refund")
    if not acceptable_payment_id(proposal.payment_id):
        raise OrderError("invalid_payment")
    if proposal.order_source in {"manual", "csv"} and not context_current:
        raise OrderError("context_unconfirmed")
    if proposal.order_source in {"manual", "csv"} and proposal.snapshot_state != "current":
        raise OrderError("snapshot_stale")


def _lock(session: Session, shop_id: uuid.UUID, order_id: uuid.UUID | None) -> None:
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(select(Shop.id).where(Shop.id == shop_id).with_for_update())
    if order_id is not None:
        session.execute(select(OrderRow.id).where(OrderRow.id == order_id).with_for_update())


def _close(
    session: Session,
    reserved: ReservedRefund,
    state: str,
    reason: str,
    latency_ms: int | None,
    now: datetime,
    action: str,
) -> None:
    operation = session.get(Operation, reserved.operation_id)
    if operation is None:
        return
    operation.state = state
    operation.reason = reason[:64]
    operation.latency_ms = latency_ms
    operation.updated_at = now
    add_audit(session, operation.shop_id, "system", action, None, str(operation.id), now)


def _card(proposal: Proposal, external_id: str, operation: Operation | None) -> dict[str, object]:
    kind = proposal.kind or "refund"
    payment_id = proposal.payment_id
    url = None
    paid = False
    notice = CARD_NOTICE
    if operation is not None and operation.payment_id:
        payment_id = operation.payment_id
    if kind == "recovery":
        notice = PAYMENT_NOTICE
        paid = operation is not None and operation.remote_status == "succeeded"
        if operation is not None and operation.remote_status in ACTIVE_STATUSES:
            url = safe_payment_url(operation.confirmation_url)
    return {
        "id": proposal.id,
        "case_id": proposal.case_id,
        "order_id": external_id,
        "state": proposal.state,
        "version": proposal.version,
        "payment_id": payment_id,
        "amount_minor": proposal.amount_minor,
        "currency": proposal.currency,
        "fingerprint": proposal.fingerprint,
        "expires_at": _aware(proposal.expires_at) if proposal.expires_at is not None else None,
        "operation_id": None if operation is None else operation.id,
        "operation_state": None if operation is None else operation.state,
        "refund_id": None if operation is None else operation.refund_id,
        "remote_status": None if operation is None else operation.remote_status,
        "kind": kind,
        "confirmation_url": url,
        "paid": paid,
        "notice": notice,
    }


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value

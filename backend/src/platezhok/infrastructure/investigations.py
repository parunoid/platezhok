import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platezhok.application.agent import InvestigationResult
from platezhok.domain.enums import ProposalState
from platezhok.domain.errors import OrderError
from platezhok.domain.investigation import can_start, fingerprint
from platezhok.domain.orders import OrderContext
from platezhok.domain.support import WAITING_ANSWER
from platezhok.infrastructure.evidence import record_reads
from platezhok.infrastructure.models import (
    CaseRow,
    Evidence,
    InvestigationRun,
    OrderRow,
    Profile,
    Proposal,
    Shop,
    ToolInvocation,
)
from platezhok.infrastructure.orders import get_order


def active_investigations(session: Session, shop_id: uuid.UUID) -> int:
    count = session.scalar(
        select(func.count())
        .select_from(CaseRow)
        .where(CaseRow.shop_id == shop_id, CaseRow.state == "investigating")
    )
    return int(count or 0)


def begin_case(
    session: Session,
    *,
    shop_id: uuid.UUID,
    profile_id: uuid.UUID,
    order_row_id: uuid.UUID,
    message: str,
    now: datetime,
) -> tuple[uuid.UUID, uuid.UUID]:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(select(Shop.id).where(Shop.id == shop_id).with_for_update())
    if not can_start(active_investigations(session, shop_id)):
        raise OrderError("investigation_limited")
    return open_investigation(
        session,
        shop_id=shop_id,
        profile_id=profile_id,
        order_row_id=order_row_id,
        message=message,
        now=now,
    )


def open_investigation(
    session: Session,
    *,
    shop_id: uuid.UUID,
    profile_id: uuid.UUID,
    order_row_id: uuid.UUID,
    message: str,
    now: datetime,
) -> tuple[uuid.UUID, uuid.UUID]:
    case_id = uuid.uuid4()
    run_id = uuid.uuid4()
    session.add(
        CaseRow(
            id=case_id,
            shop_id=shop_id,
            profile_id=profile_id,
            order_id=order_row_id,
            state="investigating",
            message=message,
            outcome=None,
            public_answer=None,
            reason=None,
            created_at=now,
            updated_at=now,
        )
    )
    session.add(
        InvestigationRun(
            id=run_id,
            case_id=case_id,
            shop_id=shop_id,
            state="investigating",
            steps=0,
            tool_calls=0,
            llm_latency_ms=0,
            started_at=now,
            finished_at=None,
        )
    )
    return case_id, run_id


def queue_support_case(
    session: Session,
    *,
    shop_id: uuid.UUID,
    profile_id: uuid.UUID,
    order_row_id: uuid.UUID,
    message: str,
    now: datetime,
) -> uuid.UUID:
    case_id = uuid.uuid4()
    session.add(
        CaseRow(
            id=case_id,
            shop_id=shop_id,
            profile_id=profile_id,
            order_id=order_row_id,
            state="waiting",
            message=message,
            outcome=None,
            public_answer=WAITING_ANSWER,
            reason="operator_review",
            created_at=now,
            updated_at=now,
        )
    )
    session.flush()
    return case_id


def claim_waiting_case(
    session: Session,
    case_id: uuid.UUID,
    profile_id: uuid.UUID,
    now: datetime,
) -> tuple[uuid.UUID, uuid.UUID, OrderContext, uuid.UUID, uuid.UUID, str]:
    if session.get_bind().dialect.name == "postgresql":
        shop_id = session.scalar(select(CaseRow.shop_id).where(CaseRow.id == case_id))
        if shop_id is not None:
            session.execute(select(Shop.id).where(Shop.id == shop_id).with_for_update())
    case = session.get(CaseRow, case_id)
    if case is None:
        raise OrderError("not_found")
    if case.profile_id != profile_id:
        raise OrderError("profile_scope")
    if case.state != "waiting" or case.reason != "operator_review" or case.order_id is None:
        raise OrderError("not_waiting")
    if not can_start(active_investigations(session, case.shop_id)):
        raise OrderError("investigation_limited")
    order_row = session.get(OrderRow, case.order_id)
    if order_row is None:
        raise OrderError("not_found")
    run_id = uuid.uuid4()
    case.state = "investigating"
    case.updated_at = now
    session.add(
        InvestigationRun(
            id=run_id,
            case_id=case.id,
            shop_id=case.shop_id,
            state="investigating",
            steps=0,
            tool_calls=0,
            llm_latency_ms=0,
            started_at=now,
            finished_at=None,
        )
    )
    session.flush()
    order = get_order(session, profile_id, order_row.external_id)
    return case.id, run_id, order, order_row.id, case.shop_id, case.message


def save_investigation(
    session: Session,
    *,
    case_id: uuid.UUID,
    run_id: uuid.UUID,
    shop_id: uuid.UUID,
    order_row_id: uuid.UUID,
    order_external_id: str,
    result: InvestigationResult,
    now: datetime,
    order: OrderContext | None = None,
) -> tuple[uuid.UUID, ...]:
    case = session.get(CaseRow, case_id)
    run = session.get(InvestigationRun, run_id)
    if case is None or run is None:
        return ()
    evidence_ids = record_reads(
        session,
        shop_id=shop_id,
        order_id=order_row_id,
        evidence=result.evidence,
        now=now,
        case_id=case_id,
    )
    session.flush()
    case.state = result.resolution.case_state
    case.outcome = result.resolution.outcome
    case.public_answer = result.resolution.public_answer[:500]
    case.reason = result.resolution.reason
    case.updated_at = now
    run.state = result.resolution.case_state
    run.steps = result.steps
    run.tool_calls = result.calls
    run.llm_latency_ms = result.llm_latency_ms
    run.finished_at = now
    cursor = 0
    for index, trace in enumerate(result.traces):
        evidence_id = None
        if trace.evidence and cursor < len(evidence_ids):
            evidence_id = evidence_ids[cursor]
            cursor += len(trace.evidence)
        session.add(
            ToolInvocation(
                run_id=run_id,
                call_id=trace.call_id[:128],
                tool_name=trace.tool[:64],
                latency_ms=max(0, trace.latency_ms),
                ok=trace.ok,
                position=index,
                evidence_id=evidence_id,
            )
        )
    if result.resolution.outcome in {"refund_proposal", "recover_payment"}:
        payment_id = result.resolution.payment_id
        revision = order.revision if order is not None else 0
        session.add(
            Proposal(
                case_id=case_id,
                shop_id=shop_id,
                order_id=order_row_id,
                state=ProposalState.PENDING.value,
                version=1,
                payment_id=payment_id,
                amount_minor=result.resolution.amount_minor,
                currency="RUB",
                order_revision=revision,
                order_amount_minor=order.amount_minor if order is not None else None,
                order_source=order.source if order is not None else None,
                snapshot_state=order.snapshot_state if order is not None else None,
                decided_by=None,
                kind="recovery" if result.resolution.outcome == "recover_payment" else "refund",
                created_at=now,
                expires_at=now + timedelta(hours=24),
                fingerprint=fingerprint(
                    order_external_id,
                    result.resolution.outcome,
                    result.resolution.amount_minor,
                    tuple(str(item) for item in evidence_ids),
                    payment_id=payment_id or "",
                    revision=revision,
                ),
            )
        )
    return evidence_ids


def recover_interrupted(session: Session, now: datetime) -> int:
    runs = session.scalars(
        select(InvestigationRun).where(InvestigationRun.state == "investigating")
    ).all()
    recovered = 0
    for run in runs:
        run.state = "escalated"
        run.finished_at = now
        case = session.get(CaseRow, run.case_id)
        if case is not None and case.state == "investigating":
            case.state = "escalated"
            case.outcome = "escalate"
            case.reason = "interrupted"
            case.public_answer = "Обращение передано оператору."
            case.updated_at = now
        recovered += 1
    return recovered


def visible_case(
    session: Session,
    case_id: uuid.UUID,
    profile_id: uuid.UUID,
) -> dict[str, object]:
    profile = session.get(Profile, profile_id)
    case = session.get(CaseRow, case_id)
    if profile is None or case is None or case.shop_id != profile.shop_id:
        raise OrderError("not_found")
    if case.profile_id != profile.id:
        raise OrderError("profile_scope")
    snapshot = case_snapshot(session, case_id)
    if snapshot is None:
        raise OrderError("not_found")
    return snapshot


def case_snapshot(session: Session, case_id: uuid.UUID) -> dict[str, object] | None:
    case = session.get(CaseRow, case_id)
    if case is None:
        return None
    order = session.get(OrderRow, case.order_id) if case.order_id is not None else None
    evidence_ids = session.scalars(
        select(Evidence.id).where(Evidence.case_id == case.id).order_by(Evidence.recorded_at)
    ).all()
    proposal_id = session.scalar(
        select(Proposal.id).where(Proposal.case_id == case.id).order_by(Proposal.created_at)
    )
    return {
        "id": case.id,
        "order_id": order.external_id if order is not None else "",
        "state": case.state,
        "outcome": case.outcome,
        "reason": case.reason,
        "public_answer": case.public_answer,
        "evidence_ids": list(evidence_ids),
        "proposal_id": proposal_id,
    }

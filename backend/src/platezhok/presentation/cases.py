import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.agent import InvestigationResult, failed_investigation
from platezhok.domain.orders import OrderContext, RefundPolicy
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.identity import add_audit
from platezhok.infrastructure.investigations import (
    begin_case,
    claim_waiting_case,
    save_investigation,
    visible_case,
)
from platezhok.infrastructure.llm import investigate_with_studio

Investigator = Callable[[OrderContext, RefundPolicy, str], Awaitable[InvestigationResult]]


class CaseView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    order_id: str
    state: str
    outcome: str | None
    reason: str | None
    public_answer: str | None
    evidence_ids: list[uuid.UUID]
    proposal_id: uuid.UUID | None = None


async def run_case(
    session_factory: sessionmaker[Session],
    *,
    shop_id: uuid.UUID,
    profile_id: uuid.UUID,
    actor: str,
    order: OrderContext,
    order_row_id: uuid.UUID,
    policy: RefundPolicy,
    message: str,
    investigator: Investigator | None,
    now: datetime,
) -> CaseView:
    with unit(session_factory) as session:
        case_id, run_id = begin_case(
            session,
            shop_id=shop_id,
            profile_id=profile_id,
            order_row_id=order_row_id,
            message=message,
            now=now,
        )
        add_audit(session, shop_id, actor, "case_opened", profile_id, order.order_id, now)
    runner = investigator or investigate_with_studio
    try:
        result = await runner(order, policy, message)
    except Exception:
        result = failed_investigation(order.order_id, "provider_error")
    finished = datetime.now(UTC)
    with unit(session_factory) as session:
        save_investigation(
            session,
            case_id=case_id,
            run_id=run_id,
            shop_id=shop_id,
            order_row_id=order_row_id,
            order_external_id=order.order_id,
            result=result,
            now=finished,
            order=order,
        )
        add_audit(
            session,
            shop_id,
            actor,
            "case_finished",
            profile_id,
            order.order_id,
            finished,
        )
        payload = visible_case(session, case_id, profile_id)
    return CaseView.model_validate(payload)


async def run_existing(
    session_factory: sessionmaker[Session],
    *,
    case_id: uuid.UUID,
    profile_id: uuid.UUID,
    actor: str,
    policy: RefundPolicy,
    investigator: Investigator | None,
    now: datetime,
) -> CaseView:
    with unit(session_factory) as session:
        case_id, run_id, order, order_row_id, shop_id, message = claim_waiting_case(
            session,
            case_id,
            profile_id,
            now,
        )
        add_audit(session, shop_id, actor, "case_opened", profile_id, order.order_id, now)
    runner = investigator or investigate_with_studio
    try:
        result = await runner(order, policy, message)
    except Exception:
        result = failed_investigation(order.order_id, "provider_error")
    finished = datetime.now(UTC)
    with unit(session_factory) as session:
        save_investigation(
            session,
            case_id=case_id,
            run_id=run_id,
            shop_id=shop_id,
            order_row_id=order_row_id,
            order_external_id=order.order_id,
            result=result,
            now=finished,
            order=order,
        )
        add_audit(
            session,
            shop_id,
            actor,
            "case_finished",
            profile_id,
            order.order_id,
            finished,
        )
        payload = visible_case(session, case_id, profile_id)
    return CaseView.model_validate(payload)


def read_case(session: Session, case_id: uuid.UUID, profile_id: uuid.UUID) -> CaseView:
    return CaseView.model_validate(visible_case(session, case_id, profile_id))

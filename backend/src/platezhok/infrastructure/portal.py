import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from platezhok.domain.errors import OrderError
from platezhok.domain.orders import support_path
from platezhok.domain.support import WAITING_ANSWER, buyer_text
from platezhok.infrastructure.models import (
    CaseRow,
    OrderRow,
    Shop,
    SupportCapability,
    SupportTicket,
)
from platezhok.infrastructure.passwords import hash_token, new_token

_GRANT_TTL = timedelta(minutes=10)
_ACCESS_TTL = timedelta(minutes=20)
_OPEN_LIMIT = 1000
_STATES = frozenset({"open", "investigating", "waiting", "resolved", "escalated"})
_OUTCOMES = frozenset({"status_answer", "refund_proposal", "recover_payment", "ask", "escalate"})


def create_ticket(
    session: Session,
    shop_id: uuid.UUID,
    message: str,
    claimed_order_ref: str,
    now: datetime,
) -> str:
    open_count = session.scalar(
        select(func.count())
        .select_from(SupportTicket)
        .where(SupportTicket.shop_id == shop_id, SupportTicket.state == "received")
    )
    if int(open_count or 0) >= _OPEN_LIMIT:
        raise OrderError("ticket_limited")
    receipt = new_token()
    session.add(
        SupportTicket(
            shop_id=shop_id,
            receipt_hash=hash_token(receipt),
            message=message,
            claimed_order_ref=claimed_order_ref,
            state="received",
            created_at=now,
        )
    )
    session.flush()
    return receipt


def receipt_state(session: Session, shop_id: uuid.UUID, receipt: str) -> str:
    row = session.scalar(
        select(SupportTicket).where(
            SupportTicket.shop_id == shop_id,
            SupportTicket.receipt_hash == hash_token(receipt),
        )
    )
    if row is None:
        raise OrderError("not_found")
    if row.state == "accepted":
        return "accepted"
    return "received"


def list_tickets(session: Session, shop_id: uuid.UUID) -> list[dict[str, object]]:
    rows = session.scalars(
        select(SupportTicket)
        .where(
            SupportTicket.shop_id == shop_id,
            SupportTicket.state.in_(("received", "reviewing")),
        )
        .order_by(SupportTicket.created_at.desc(), SupportTicket.id.desc())
        .limit(100)
    ).all()
    return [
        {
            "id": row.id,
            "claimed_order_ref": row.claimed_order_ref,
            "state": row.state,
            "message": row.message,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def reserve_ticket(session: Session, shop_id: uuid.UUID, ticket_id: uuid.UUID) -> str:
    row = session.get(SupportTicket, ticket_id)
    if row is None or row.shop_id != shop_id:
        raise OrderError("not_found")
    if row.state != "received":
        raise OrderError("already_decided")
    row.state = "reviewing"
    session.flush()
    return row.message


def finish_ticket(session: Session, shop_id: uuid.UUID, ticket_id: uuid.UUID) -> None:
    row = session.get(SupportTicket, ticket_id)
    if row is None or row.shop_id != shop_id or row.state != "reviewing":
        return
    row.state = "accepted"


def release_ticket(session: Session, shop_id: uuid.UUID, ticket_id: uuid.UUID) -> None:
    row = session.get(SupportTicket, ticket_id)
    if row is None or row.shop_id != shop_id or row.state != "reviewing":
        return
    row.state = "received"


def issue_grant(
    session: Session,
    *,
    shop_id: uuid.UUID,
    profile_id: uuid.UUID,
    order_row_id: uuid.UUID,
    now: datetime,
) -> dict[str, object]:
    shop = session.get(Shop, shop_id)
    if shop is None:
        raise OrderError("not_found")
    path = support_path(shop.slug)
    if not path:
        raise OrderError("not_found")
    token = new_token()
    expires_at = now + _GRANT_TTL
    session.add(
        SupportCapability(
            shop_id=shop_id,
            profile_id=profile_id,
            order_id=order_row_id,
            token_hash=hash_token(token),
            kind="grant",
            expires_at=expires_at,
            used_at=None,
            created_at=now,
        )
    )
    session.flush()
    return {"path": path, "fragment": f"c={token}", "expires_at": expires_at}


def exchange_grant(session: Session, token: str, now: datetime) -> dict[str, object]:
    row = _lock_token(session, token)
    if row is None or row.kind != "grant" or row.used_at is not None or _utc(row.expires_at) <= now:
        raise OrderError("invalid_capability")
    row.used_at = now
    access = new_token()
    expires_at = now + _ACCESS_TTL
    session.add(
        SupportCapability(
            shop_id=row.shop_id,
            profile_id=row.profile_id,
            order_id=row.order_id,
            token_hash=hash_token(access),
            kind="access",
            expires_at=expires_at,
            used_at=None,
            created_at=now,
        )
    )
    session.flush()
    return {"access_token": access, "expires_at": expires_at}


def result_for_access(session: Session, token: str, now: datetime) -> dict[str, object]:
    row = _lock_token(session, token)
    if row is None or row.kind != "access" or _utc(row.expires_at) <= now:
        raise OrderError("invalid_capability")
    order = session.get(OrderRow, row.order_id)
    if order is None or order.shop_id != row.shop_id or order.profile_id != row.profile_id:
        raise OrderError("invalid_capability")
    return case_result(session, order)


def case_result(session: Session, order: OrderRow) -> dict[str, object]:
    case = session.scalar(
        select(CaseRow)
        .where(
            CaseRow.shop_id == order.shop_id,
            CaseRow.profile_id == order.profile_id,
            CaseRow.order_id == order.id,
        )
        .order_by(CaseRow.updated_at.desc(), CaseRow.id.desc())
        .limit(1)
    )
    if case is None:
        return {
            "order_id": order.external_id,
            "state": "none",
            "outcome": None,
            "public_answer": None,
        }
    state = case.state if case.state in _STATES else "waiting"
    outcome = case.outcome if case.outcome in _OUTCOMES else None
    answer = buyer_text(case.public_answer)
    if answer is None and state == "waiting":
        answer = WAITING_ANSWER
    return {
        "order_id": order.external_id,
        "state": state,
        "outcome": outcome,
        "public_answer": answer,
    }


def _lock_token(session: Session, token: str) -> SupportCapability | None:
    statement = select(SupportCapability).where(SupportCapability.token_hash == hash_token(token))
    if session.get_bind().dialect.name == "postgresql":
        statement = statement.with_for_update()
    return session.scalar(statement)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)

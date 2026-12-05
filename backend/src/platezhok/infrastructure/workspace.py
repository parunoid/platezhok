import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from platezhok.domain.errors import OrderError
from platezhok.domain.money import require_minor
from platezhok.domain.orders import shop_name, shop_slug
from platezhok.infrastructure.db import unit
from platezhok.infrastructure.execution import RefundGateway
from platezhok.infrastructure.identity import add_audit
from platezhok.infrastructure.models import (
    CaseRow,
    Evidence,
    InvestigationRun,
    OrderPayment,
    OrderRow,
    Profile,
    Proposal,
    Shop,
    ToolInvocation,
)


def list_cases(session: Session, profile_id: uuid.UUID) -> dict[str, object]:
    profile = _profile(session, profile_id)
    rows = session.scalars(
        select(CaseRow)
        .where(CaseRow.profile_id == profile.id, CaseRow.shop_id == profile.shop_id)
        .order_by(CaseRow.updated_at.desc(), CaseRow.id.desc())
        .limit(101)
    ).all()
    return {
        "truncated": len(rows) == 101,
        "cases": [_case_item(session, case) for case in rows[:100]],
    }


def load_dossier(
    session_factory: sessionmaker[Session],
    case_id: uuid.UUID,
    profile_id: uuid.UUID,
) -> dict[str, object]:
    with unit(session_factory) as session:
        payload = _dossier(session, case_id, profile_id)
        proposal_id = payload.pop("proposal_id")
    if isinstance(proposal_id, uuid.UUID):
        payload["proposal"] = RefundGateway(session_factory).card(proposal_id, profile_id)
    else:
        payload["proposal"] = None
    payload["checks"] = _checks(payload)
    return payload


def read_setup(session: Session, shop_id: uuid.UUID) -> dict[str, object]:
    shop = session.get(Shop, shop_id)
    if shop is None:
        raise OrderError("not_found")
    return _setup(shop)


def save_setup(
    session: Session,
    shop_id: uuid.UUID,
    *,
    name: str,
    slug: str,
    refund_max_minor: int | None,
    require_current_snapshot: bool,
    actor: str,
    now: datetime,
) -> dict[str, object]:
    shop = session.get(Shop, shop_id)
    if shop is None:
        raise OrderError("not_found")
    try:
        shop.name = shop_name(name)
        shop.slug = shop_slug(slug)
    except ValueError as exc:
        raise OrderError("invalid_request") from exc
    if refund_max_minor is not None:
        try:
            shop.refund_max_minor = require_minor(refund_max_minor)
        except ValueError as exc:
            raise OrderError("invalid_amount") from exc
    else:
        shop.refund_max_minor = None
    shop.refund_requires_current_snapshot = require_current_snapshot
    add_audit(session, shop.id, actor, "shop_updated", None, shop.slug, now)
    try:
        session.flush()
    except IntegrityError as exc:
        raise OrderError("slug_taken") from exc
    return _setup(shop)


def _profile(session: Session, profile_id: uuid.UUID) -> Profile:
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise OrderError("not_found")
    return profile


def _case_item(session: Session, case: CaseRow) -> dict[str, object]:
    order = session.get(OrderRow, case.order_id) if case.order_id is not None else None
    proposal = session.scalar(
        select(Proposal).where(Proposal.case_id == case.id).order_by(Proposal.created_at).limit(1)
    )
    return {
        "id": case.id,
        "order_id": order.external_id if order is not None else "",
        "state": case.state,
        "outcome": case.outcome,
        "reason": case.reason,
        "created_at": case.created_at,
        "updated_at": case.updated_at,
        "proposal_id": None if proposal is None else proposal.id,
        "proposal_state": None if proposal is None else proposal.state,
        "proposal_kind": None if proposal is None else (proposal.kind or "refund"),
        "order_amount_minor": None if order is None else order.amount_minor,
        "proposal_amount_minor": None if proposal is None else proposal.amount_minor,
    }


def _dossier(session: Session, case_id: uuid.UUID, profile_id: uuid.UUID) -> dict[str, object]:
    profile = _profile(session, profile_id)
    case = session.get(CaseRow, case_id)
    if case is None or case.shop_id != profile.shop_id:
        raise OrderError("not_found")
    if case.profile_id != profile.id:
        raise OrderError("profile_scope")
    order = session.get(OrderRow, case.order_id) if case.order_id is not None else None
    proposal_id = session.scalar(
        select(Proposal.id)
        .where(Proposal.case_id == case.id)
        .order_by(Proposal.created_at)
        .limit(1)
    )
    run = session.scalar(
        select(InvestigationRun)
        .where(InvestigationRun.case_id == case.id)
        .order_by(InvestigationRun.started_at.desc())
        .limit(1)
    )
    return {
        "id": case.id,
        "message": case.message,
        "state": case.state,
        "outcome": case.outcome,
        "reason": case.reason,
        "public_answer": case.public_answer,
        "created_at": case.created_at,
        "updated_at": case.updated_at,
        "order": None if order is None else _order(session, order),
        "proposal_id": proposal_id,
        "evidence": _evidence(session, case.id),
        "tool_calls": _calls(session, case.id),
        "run": None if run is None else _run(run),
    }


def _order(session: Session, order: OrderRow) -> dict[str, object]:
    payments = session.scalars(
        select(OrderPayment.payment_id)
        .where(OrderPayment.order_id == order.id)
        .order_by(OrderPayment.position)
    ).all()
    return {
        "order_id": order.external_id,
        "amount_minor": order.amount_minor,
        "currency": order.currency,
        "status": order.status,
        "fulfillment_status": order.fulfillment_status,
        "payment_ids": list(payments),
        "revision": order.revision,
        "source": order.source,
        "snapshot_state": order.snapshot_state,
    }


def _evidence(session: Session, case_id: uuid.UUID) -> list[dict[str, object]]:
    rows = session.scalars(
        select(Evidence).where(Evidence.case_id == case_id).order_by(Evidence.recorded_at)
    ).all()
    return [_evidence_item(row) for row in rows]


def _evidence_item(row: Evidence) -> dict[str, object]:
    status, amount, currency = _snapshot(row.snapshot)
    return {
        "id": row.id,
        "source": row.source,
        "recorded_at": row.recorded_at,
        "safe_ref": row.safe_ref,
        "tool_name": row.tool_name,
        "latency_ms": row.latency_ms,
        "status": status,
        "amount_minor": amount,
        "currency": currency,
    }


def _snapshot(value: object) -> tuple[str | None, int | None, str | None]:
    if not isinstance(value, dict):
        return None, None, None
    status = value.get("status")
    amount = value.get("amount_minor")
    currency = value.get("currency")
    return (
        status if isinstance(status, str) else None,
        amount if type(amount) is int else None,
        currency if isinstance(currency, str) else None,
    )


def _calls(session: Session, case_id: uuid.UUID) -> list[dict[str, object]]:
    rows = session.execute(
        select(ToolInvocation, InvestigationRun.started_at)
        .join(InvestigationRun, InvestigationRun.id == ToolInvocation.run_id)
        .where(InvestigationRun.case_id == case_id)
        .order_by(InvestigationRun.started_at, ToolInvocation.position, ToolInvocation.call_id)
    ).all()
    return [
        {
            "call_id": call.call_id,
            "tool_name": call.tool_name,
            "latency_ms": call.latency_ms,
            "ok": call.ok,
            "evidence_id": call.evidence_id,
        }
        for call, _started in rows
    ]


def _run(run: InvestigationRun) -> dict[str, object]:
    return {
        "state": run.state,
        "steps": run.steps,
        "tool_calls": run.tool_calls,
        "llm_latency_ms": run.llm_latency_ms,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
    }


def _setup(shop: Shop) -> dict[str, object]:
    return {
        "name": shop.name,
        "slug": shop.slug,
        "currency": shop.currency,
        "refund_max_minor": shop.refund_max_minor,
        "require_current_snapshot": shop.refund_requires_current_snapshot,
    }


def _checks(payload: dict[str, object]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []

    def put(code: str, value: object) -> None:
        if value is None or value == "":
            return
        if value is True:
            text = "true"
        elif value is False:
            text = "false"
        else:
            text = str(value)
        items.append({"code": code, "value": text})

    put("case_state", payload.get("state"))
    put("outcome", payload.get("outcome"))
    put("reason", payload.get("reason"))
    order = payload.get("order")
    if isinstance(order, dict):
        put("order_status", order.get("status"))
        put("fulfillment_status", order.get("fulfillment_status"))
        put("snapshot_state", order.get("snapshot_state"))
        put("source", order.get("source"))
        put("revision", order.get("revision"))
        put("order_amount_minor", order.get("amount_minor"))
        put("currency", order.get("currency"))
    proposal = payload.get("proposal")
    if isinstance(proposal, dict):
        put("proposal_state", proposal.get("state"))
        put("proposal_kind", proposal.get("kind"))
        put("proposal_amount_minor", proposal.get("amount_minor"))
        put("operation_state", proposal.get("operation_state"))
        put("remote_status", proposal.get("remote_status"))
        paid = proposal.get("paid")
        if isinstance(paid, bool):
            put("paid", paid)
    run = payload.get("run")
    if isinstance(run, dict):
        put("run_state", run.get("state"))
        put("steps", run.get("steps"))
        put("tool_calls", run.get("tool_calls"))
        put("llm_latency_ms", run.get("llm_latency_ms"))
    return items

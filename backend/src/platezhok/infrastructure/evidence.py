import uuid
from datetime import datetime

from sqlalchemy.orm import Session

from platezhok.application.reads import ToolEvidence
from platezhok.infrastructure.models import Evidence


def record_reads(
    session: Session,
    *,
    shop_id: uuid.UUID,
    order_id: uuid.UUID,
    evidence: tuple[ToolEvidence, ...] | list[ToolEvidence],
    now: datetime,
    case_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, ...]:
    saved: list[uuid.UUID] = []
    for item in evidence:
        if not item.ok:
            continue
        row_id = uuid.uuid4()
        session.add(
            Evidence(
                id=row_id,
                case_id=case_id,
                order_id=order_id,
                shop_id=shop_id,
                source="mcp",
                safe_ref=(item.subject or item.tool)[:128],
                tool_name=item.tool[:64],
                latency_ms=max(0, min(item.latency_ms, 2_000_000_000)),
                snapshot=snapshot_document(item),
                recorded_at=now,
            )
        )
        saved.append(row_id)
    return tuple(saved)


def snapshot_document(item: ToolEvidence) -> dict[str, object]:
    document: dict[str, object] = {"ok": item.ok}
    if item.status is not None:
        document["status"] = item.status
    if item.amount_minor is not None:
        document["amount_minor"] = item.amount_minor
    if item.currency is not None:
        document["currency"] = item.currency
    return document

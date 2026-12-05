import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from platezhok.application.reads import ToolEvidence
from platezhok.infrastructure.evidence import record_reads, snapshot_document
from platezhok.infrastructure.models import Base, Evidence


def test_snapshot_keeps_only_safe_fields() -> None:
    item = ToolEvidence("get_payment", 17, "pay-1", True, "succeeded", 10000, "RUB")
    assert snapshot_document(item) == {
        "ok": True,
        "status": "succeeded",
        "amount_minor": 10000,
        "currency": "RUB",
    }
    assert "confirmation_url" not in snapshot_document(item)


def test_read_evidence_is_stored_without_a_case() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    shop_id = uuid.uuid4()
    order_id = uuid.uuid4()
    now = datetime(2026, 12, 5, tzinfo=UTC)
    item = ToolEvidence("get_refunds", 24, "pay-1", True, None, None, None)
    with factory() as session:
        record_reads(
            session,
            shop_id=shop_id,
            order_id=order_id,
            evidence=(item,),
            now=now,
        )
        session.commit()
        stored = session.scalars(select(Evidence)).one()
    assert stored.case_id is None
    assert stored.order_id == order_id
    assert stored.shop_id == shop_id
    assert stored.source == "mcp"
    assert stored.safe_ref == "pay-1"
    assert stored.tool_name == "get_refunds"
    assert stored.latency_ms == 24
    assert stored.snapshot == {"ok": True}
    recorded = stored.recorded_at
    if recorded.tzinfo is None:
        recorded = recorded.replace(tzinfo=UTC)
    assert recorded == now

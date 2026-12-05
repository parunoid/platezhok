import uuid
from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from platezhok.domain.csv_import import CsvDocument, CsvRow, parse_csv
from platezhok.domain.enums import OrderSource, SnapshotState
from platezhok.domain.errors import CsvRejected, OrderError
from platezhok.domain.orders import OrderContext, OrderDraft, decide_upsert, field_errors
from platezhok.infrastructure.models import ImportBatch, OrderPayment, OrderRow, Profile, Shop


def apply_upsert(
    session: Session,
    profile_id: uuid.UUID,
    draft: OrderDraft,
    source: OrderSource,
    now: datetime,
    batch_id: uuid.UUID | None = None,
) -> tuple[OrderContext, str]:
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise OrderError("profile_scope")
    shop = session.get(Shop, profile.shop_id, with_for_update=True)
    if shop is None:
        raise OrderError("profile_scope")
    errors = field_errors(draft, shop.currency)
    if errors:
        raise OrderError(errors[0])
    row = session.scalar(
        select(OrderRow)
        .where(OrderRow.shop_id == shop.id, OrderRow.external_id == draft.order_id)
        .with_for_update()
    )
    existing = context_of(session, row) if row is not None else None
    decision = decide_upsert(existing, draft, str(profile.id))
    if decision.kind not in {"create", "update", "replay"}:
        raise OrderError(decision.kind)
    if foreign_payment(session, shop.id, draft.order_id, draft.payment_ids):
        raise OrderError("duplicate_payment")
    if row is None:
        row = OrderRow(
            shop_id=shop.id,
            profile_id=profile.id,
            external_id=draft.order_id,
            customer_ref=draft.customer_ref,
            amount_minor=draft.amount_minor,
            currency=draft.currency,
            status=draft.status,
            fulfillment_status=draft.fulfillment_status,
            revision=decision.revision or 1,
            source=source.value,
            snapshot_state=SnapshotState.CURRENT.value,
            import_batch_id=batch_id,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
    elif decision.kind == "replay":
        row.snapshot_state = SnapshotState.CURRENT.value
        row.source = source.value
        if batch_id is not None:
            row.import_batch_id = batch_id
    else:
        row.profile_id = profile.id
        row.customer_ref = draft.customer_ref
        row.amount_minor = draft.amount_minor
        row.currency = draft.currency
        row.status = draft.status
        row.fulfillment_status = draft.fulfillment_status
        row.revision = decision.revision or row.revision
        row.source = source.value
        row.snapshot_state = SnapshotState.CURRENT.value
        row.import_batch_id = batch_id
        row.updated_at = now
    replace_payments(session, row, draft.payment_ids)
    try:
        session.flush()
    except IntegrityError:
        raise OrderError("duplicate_payment") from None
    return context_of(session, row), decision.kind


def list_orders(session: Session, profile_id: uuid.UUID) -> list[OrderContext]:
    rows = session.scalars(
        select(OrderRow).where(OrderRow.profile_id == profile_id).order_by(OrderRow.external_id)
    ).all()
    return [context_of(session, row) for row in rows]


def order_scope(
    session: Session,
    profile_id: uuid.UUID,
    external_id: str,
) -> tuple[OrderContext, uuid.UUID, uuid.UUID]:
    order = get_order(session, profile_id, external_id)
    row = session.scalar(
        select(OrderRow).where(
            OrderRow.profile_id == profile_id,
            OrderRow.external_id == external_id,
        )
    )
    if row is None:
        raise OrderError("not_found")
    return order, row.id, row.shop_id


def get_order(session: Session, profile_id: uuid.UUID, external_id: str) -> OrderContext:
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise OrderError("profile_scope")
    row = session.scalar(
        select(OrderRow).where(
            OrderRow.shop_id == profile.shop_id,
            OrderRow.external_id == external_id,
        )
    )
    if row is None:
        raise OrderError("not_found")
    if row.profile_id != profile.id:
        raise OrderError("profile_scope")
    return context_of(session, row)


def explain_csv(session: Session, profile_id: uuid.UUID, text: str) -> CsvDocument:
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise OrderError("profile_scope")
    shop = session.get(Shop, profile.shop_id)
    if shop is None:
        raise OrderError("profile_scope")
    document = parse_csv(text, shop.currency)
    if document.errors:
        return document
    checked: list[CsvRow] = []
    for row in document.rows:
        extra = list(row.errors)
        if row.draft is not None:
            extra.extend(row_conflicts(session, profile, row.draft))
        checked.append(
            CsvRow(
                row.line,
                None if extra else row.draft,
                tuple(dict.fromkeys(extra)),
                row.order_id,
                row.customer_ref,
                row.amount_minor,
                row.currency,
                row.payment_ids,
                row.revision,
            )
        )
    return CsvDocument(tuple(checked), ())


def commit_csv(
    session: Session,
    profile_id: uuid.UUID,
    text: str,
    actor_id: uuid.UUID | None,
    now: datetime,
) -> tuple[int, int]:
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise OrderError("profile_scope")
    session.get(Shop, profile.shop_id, with_for_update=True)
    document = explain_csv(session, profile_id, text)
    if not document.ok:
        code = document.errors[0] if document.errors else _first_row_error(document)
        raise CsvRejected(code, document)
    batch = ImportBatch(
        shop_id=profile.shop_id,
        profile_id=profile.id,
        state=SnapshotState.CURRENT.value,
        row_count=len(document.rows),
        created_by=actor_id,
        created_at=now,
    )
    session.add(batch)
    session.flush()
    seen: list[str] = []
    for row in document.rows:
        if row.draft is None:
            raise CsvRejected("invalid_csv", document)
        apply_upsert(session, profile.id, row.draft, OrderSource.CSV, now, batch.id)
        seen.append(row.draft.order_id)
    stale = mark_omitted(session, profile.id, seen, now)
    session.execute(
        update(ImportBatch)
        .where(
            ImportBatch.profile_id == profile.id,
            ImportBatch.id != batch.id,
            ImportBatch.state == SnapshotState.CURRENT.value,
        )
        .values(state=SnapshotState.STALE.value)
    )
    return len(seen), stale


def context_of(session: Session, row: OrderRow) -> OrderContext:
    payments = session.scalars(
        select(OrderPayment.payment_id)
        .where(OrderPayment.order_id == row.id)
        .order_by(OrderPayment.position)
    ).all()
    return OrderContext(
        order_id=row.external_id,
        customer_ref=row.customer_ref,
        amount_minor=row.amount_minor,
        currency=row.currency,
        status=row.status,
        fulfillment_status=row.fulfillment_status,
        payment_ids=tuple(payments),
        revision=row.revision,
        updated_at=row.updated_at,
        source=row.source,
        snapshot_state=row.snapshot_state,
        profile_id=str(row.profile_id),
    )


def foreign_payment(
    session: Session,
    shop_id: uuid.UUID,
    order_id: str,
    payment_ids: tuple[str, ...],
) -> bool:
    if not payment_ids:
        return False
    rows = session.execute(
        select(OrderPayment.payment_id, OrderRow.external_id)
        .join(OrderRow, OrderRow.id == OrderPayment.order_id)
        .where(OrderPayment.shop_id == shop_id, OrderPayment.payment_id.in_(payment_ids))
    ).all()
    return any(external_id != order_id for _, external_id in rows)


def replace_payments(session: Session, row: OrderRow, payment_ids: tuple[str, ...]) -> None:
    session.execute(delete(OrderPayment).where(OrderPayment.order_id == row.id))
    session.flush()
    for position, payment_id in enumerate(payment_ids):
        session.add(
            OrderPayment(
                shop_id=row.shop_id,
                order_id=row.id,
                payment_id=payment_id,
                position=position,
            )
        )


def row_conflicts(session: Session, profile: Profile, draft: OrderDraft) -> list[str]:
    row = session.scalar(
        select(OrderRow).where(
            OrderRow.shop_id == profile.shop_id, OrderRow.external_id == draft.order_id
        )
    )
    existing = context_of(session, row) if row is not None else None
    decision = decide_upsert(existing, draft, str(profile.id))
    errors: list[str] = []
    if decision.kind not in {"create", "update", "replay"}:
        errors.append(decision.kind)
    if foreign_payment(session, profile.shop_id, draft.order_id, draft.payment_ids):
        errors.append("duplicate_payment")
    return errors


def mark_omitted(session: Session, profile_id: uuid.UUID, seen: list[str], now: datetime) -> int:
    filters = [
        OrderRow.profile_id == profile_id,
        OrderRow.source == OrderSource.CSV.value,
        OrderRow.snapshot_state == SnapshotState.CURRENT.value,
    ]
    if seen:
        filters.append(OrderRow.external_id.not_in(seen))
    result = session.execute(
        update(OrderRow)
        .where(*filters)
        .values(snapshot_state=SnapshotState.STALE.value, updated_at=now)
    )
    return int(result.rowcount or 0)


def _first_row_error(document: CsvDocument) -> str:
    for row in document.rows:
        if row.errors:
            return row.errors[0]
    return "invalid_csv"

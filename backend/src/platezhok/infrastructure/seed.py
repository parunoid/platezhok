import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from platezhok.domain.enums import OrderSource
from platezhok.domain.errors import OrderError
from platezhok.domain.orders import OrderDraft
from platezhok.domain.showcases import SCENARIOS, FixtureOrder
from platezhok.infrastructure.models import Profile
from platezhok.infrastructure.orders import apply_upsert

_SOURCES = {"api": OrderSource.API, "csv": OrderSource.CSV, "manual": OrderSource.MANUAL}


def parse_payment_args(raw: list[str]) -> dict[str, tuple[str, ...]]:
    parsed: dict[str, list[str]] = {}
    for item in raw:
        order_id, separator, payment_id = item.partition("=")
        if not separator or not order_id or not _sandbox_payment_id(payment_id):
            raise OrderError("invalid_payment")
        parsed.setdefault(order_id, []).append(payment_id)
    return {key: tuple(value) for key, value in parsed.items()}


def seed_plan(
    confirm: bool,
    payments: dict[str, tuple[str, ...]],
    mode: str,
) -> dict[str, object]:
    if not confirm:
        return {
            "ok": False,
            "error": "confirmation_required",
            "live": False,
            "writes": False,
            "writes_external": False,
        }
    if mode == "demo":
        return {
            "ok": False,
            "error": "demo_mode",
            "live": False,
            "writes": False,
            "writes_external": False,
        }
    if not payments:
        return {
            "ok": True,
            "live": False,
            "written": [],
            "registered": 0,
            "writes": False,
            "writes_external": False,
        }
    return {"ok": True, "ready": True, "live": False, "writes_external": False}


def apply_seed(
    session: Session,
    *,
    confirm: bool,
    payments: dict[str, tuple[str, ...]],
    now: datetime,
) -> dict[str, object]:
    if not confirm:
        raise OrderError("confirmation_required")
    known = {order.order_id for scenario in SCENARIOS for order in scenario.orders}
    if any(order_id not in known for order_id in payments):
        raise OrderError("not_found")
    planned: list[tuple[FixtureOrder, tuple[str, ...]]] = []
    skipped: list[str] = []
    for scenario in SCENARIOS:
        for order in scenario.orders:
            supplied = payments.get(order.order_id, ())
            if not supplied:
                skipped.append(order.order_id)
                continue
            if any(not _sandbox_payment_id(payment_id) for payment_id in supplied):
                raise OrderError("invalid_payment")
            planned.append((order, supplied))
    profiles: dict[str, uuid.UUID] = {}
    for order, _supplied in planned:
        if order.profile in profiles:
            continue
        profile = session.scalar(select(Profile).where(Profile.code == order.profile))
        if profile is None:
            raise OrderError("profile_required")
        profiles[order.profile] = profile.id
    written: list[str] = []
    for order, supplied in planned:
        apply_upsert(
            session,
            profiles[order.profile],
            _draft(order, supplied),
            _SOURCES[order.source],
            now,
        )
        written.append(order.order_id)
    return {
        "ok": True,
        "live": False,
        "written": written,
        "skipped": skipped,
        "registered": len(written),
        "writes_external": False,
    }


def _draft(order: FixtureOrder, payment_ids: tuple[str, ...]) -> OrderDraft:
    return OrderDraft(
        order_id=order.order_id,
        customer_ref=f"fixture-{order.order_id}",
        amount_minor=order.amount_minor,
        currency="RUB",
        status=order.status,
        fulfillment_status=order.fulfillment_status,
        payment_ids=payment_ids,
        revision=1,
    )


def _sandbox_payment_id(value: str) -> bool:
    if len(value) != 36:
        return False
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return False
    return str(parsed) == value

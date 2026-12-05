import re
from dataclasses import dataclass
from datetime import datetime

from platezhok.domain.enums import FulfillmentStatus, OrderStatus

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_PROFILE_CODE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_ORDER_STATUSES = frozenset(item.value for item in OrderStatus)
_FULFILLMENT = frozenset(item.value for item in FulfillmentStatus)


@dataclass(frozen=True)
class PaymentBinding:
    shop_id: str
    order_id: str
    payment_id: str


@dataclass(frozen=True)
class RefundPolicy:
    currency: str
    max_amount_minor: int | None
    require_current_snapshot: bool


@dataclass(frozen=True)
class OrderDraft:
    order_id: str
    customer_ref: str
    amount_minor: int
    currency: str
    status: str
    fulfillment_status: str
    payment_ids: tuple[str, ...]
    revision: int | None


@dataclass(frozen=True)
class OrderContext:
    order_id: str
    customer_ref: str
    amount_minor: int
    currency: str
    status: str
    fulfillment_status: str
    payment_ids: tuple[str, ...]
    revision: int
    updated_at: datetime
    source: str
    snapshot_state: str
    profile_id: str


@dataclass(frozen=True)
class UpsertDecision:
    kind: str
    revision: int | None = None


@dataclass(frozen=True)
class ProfileSpec:
    code: str
    name: str
    key: str


def bind_payment(shop_id: str, order_id: str, payment_id: str) -> PaymentBinding:
    if not _IDENTIFIER.fullmatch(shop_id):
        raise ValueError("invalid_shop")
    if not _IDENTIFIER.fullmatch(order_id) or not _IDENTIFIER.fullmatch(payment_id):
        raise ValueError("invalid_payment")
    return PaymentBinding(shop_id=shop_id, order_id=order_id, payment_id=payment_id)


def policy_allows(
    policy: RefundPolicy,
    amount_minor: int,
    currency: str,
    *,
    snapshot_current: bool,
) -> bool:
    if currency != "RUB" or policy.currency != currency:
        return False
    if type(amount_minor) is not int or amount_minor <= 0:
        return False
    if policy.max_amount_minor is not None and amount_minor > policy.max_amount_minor:
        return False
    return not policy.require_current_snapshot or snapshot_current


def field_errors(draft: OrderDraft, shop_currency: str) -> tuple[str, ...]:
    errors: list[str] = []
    if not _IDENTIFIER.fullmatch(draft.order_id):
        errors.append("invalid_order_id")
    if not _IDENTIFIER.fullmatch(draft.customer_ref):
        errors.append("invalid_customer")
    if type(draft.amount_minor) is not int or not 0 < draft.amount_minor <= 999_999_999_999:
        errors.append("invalid_amount")
    if draft.currency != "RUB":
        errors.append("invalid_currency")
    elif draft.currency != shop_currency:
        errors.append("currency_mismatch")
    if draft.status not in _ORDER_STATUSES:
        errors.append("invalid_status")
    if draft.fulfillment_status not in _FULFILLMENT:
        errors.append("invalid_fulfillment")
    if draft.revision is not None and (
        type(draft.revision) is not int or not 0 < draft.revision <= 1_000_000_000
    ):
        errors.append("invalid_revision")
    if len(draft.payment_ids) > 20:
        errors.append("invalid_payment")
    seen: set[str] = set()
    for payment_id in draft.payment_ids:
        if not _IDENTIFIER.fullmatch(payment_id):
            errors.append("invalid_payment")
        elif payment_id in seen:
            errors.append("duplicate_payment")
        seen.add(payment_id)
    return tuple(dict.fromkeys(errors))


def same_content(existing: OrderContext, draft: OrderDraft) -> bool:
    return (
        existing.customer_ref == draft.customer_ref
        and existing.amount_minor == draft.amount_minor
        and existing.currency == draft.currency
        and existing.status == draft.status
        and existing.fulfillment_status == draft.fulfillment_status
        and existing.payment_ids == draft.payment_ids
    )


def decide_upsert(
    existing: OrderContext | None, draft: OrderDraft, profile_id: str
) -> UpsertDecision:
    if existing is not None and existing.profile_id != profile_id:
        return UpsertDecision("profile_scope")
    if draft.revision is None:
        if existing is None:
            return UpsertDecision("create", 1)
        if same_content(existing, draft):
            return UpsertDecision("replay", existing.revision)
        return UpsertDecision("update", existing.revision + 1)
    if existing is None:
        if draft.revision != 1:
            return UpsertDecision("revision_gap")
        return UpsertDecision("create", 1)
    if draft.revision < existing.revision:
        return UpsertDecision("stale_revision")
    if draft.revision == existing.revision:
        if same_content(existing, draft):
            return UpsertDecision("replay", existing.revision)
        return UpsertDecision("revision_conflict")
    if draft.revision == existing.revision + 1:
        return UpsertDecision("update", draft.revision)
    return UpsertDecision("revision_gap")


_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def shop_name(value: str) -> str:
    text = value.strip()
    if not text or len(text) > 120 or any(ord(char) < 32 for char in text):
        raise ValueError("invalid_request")
    return text


def shop_slug(value: str) -> str:
    text = value.strip()
    if _SLUG.fullmatch(text) is None:
        raise ValueError("invalid_request")
    return text


def support_path(slug: str) -> str:
    try:
        return f"/support/{shop_slug(slug)}"
    except ValueError:
        return ""


def parse_profile_config(raw: str) -> tuple[ProfileSpec, ...]:
    text = raw.strip()
    if not text:
        return ()
    specs: list[ProfileSpec] = []
    codes: set[str] = set()
    keys: set[str] = set()
    for part in text.split(";"):
        piece = part.strip()
        if not piece:
            continue
        bits = piece.split("|")
        if len(bits) != 3:
            raise ValueError("invalid_configuration")
        code, name, key = (item.strip() for item in bits)
        if not _PROFILE_CODE.fullmatch(code) or code in codes:
            raise ValueError("invalid_configuration")
        if not name or len(name) > 120 or any(ord(char) < 32 for char in name):
            raise ValueError("invalid_configuration")
        if (
            len(key) < 16
            or len(key) > 256
            or any(char.isspace() for char in key)
            or key in keys
            or key.startswith("change-me")
        ):
            raise ValueError("invalid_configuration")
        codes.add(code)
        keys.add(key)
        specs.append(ProfileSpec(code=code, name=name, key=key))
    return tuple(specs)

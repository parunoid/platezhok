from datetime import UTC, datetime

import pytest

from platezhok.domain.csv_import import parse_csv
from platezhok.domain.enums import CaseState, OperationState, ProposalState
from platezhok.domain.money import minor_from_decimal, minor_from_remote, require_minor
from platezhok.domain.orders import (
    OrderContext,
    OrderDraft,
    PaymentBinding,
    RefundPolicy,
    bind_payment,
    decide_upsert,
    field_errors,
    parse_profile_config,
    policy_allows,
)


def _draft(
    *,
    order_id: str = "order-1",
    customer_ref: str = "customer-1",
    amount_minor: int = 150000,
    currency: str = "RUB",
    status: str = "unpaid",
    fulfillment_status: str = "pending",
    payment_ids: tuple[str, ...] = ("pay-1",),
    revision: int | None = 1,
) -> OrderDraft:
    return OrderDraft(
        order_id=order_id,
        customer_ref=customer_ref,
        amount_minor=amount_minor,
        currency=currency,
        status=status,
        fulfillment_status=fulfillment_status,
        payment_ids=payment_ids,
        revision=revision,
    )


def _existing(profile_id: str = "profile-a") -> OrderContext:
    draft = _draft()
    return OrderContext(
        order_id=draft.order_id,
        customer_ref=draft.customer_ref,
        amount_minor=draft.amount_minor,
        currency=draft.currency,
        status=draft.status,
        fulfillment_status=draft.fulfillment_status,
        payment_ids=draft.payment_ids,
        revision=draft.revision or 1,
        updated_at=datetime.now(UTC),
        source="api",
        snapshot_state="current",
        profile_id=profile_id,
    )


def test_minor_units_reject_extra_precision() -> None:
    assert minor_from_decimal("10") == 1000
    assert minor_from_decimal("10.5") == 1050
    assert minor_from_decimal("10.50") == 1050
    assert minor_from_decimal("0.50") == 50
    assert require_minor(150000) == 150000
    for value in ("10.555", "0", "0.00", "-1", "+10", "1e2", "00.50", ""):
        with pytest.raises(ValueError, match="invalid_amount"):
            minor_from_decimal(value)
    with pytest.raises(ValueError, match="invalid_amount"):
        require_minor(True)
    with pytest.raises(ValueError, match="invalid_amount"):
        require_minor(0)


def test_remote_amount_converts_with_decimal() -> None:
    assert minor_from_remote("10.5") == 1050
    assert minor_from_remote("10.50") == 1050
    assert minor_from_remote("0.01") == 1
    for value in ("0", "0.00", "10.501", "1e2", "-1.00", "10.000"):
        with pytest.raises(ValueError, match="invalid_amount"):
            minor_from_remote(value)


def test_refund_policy_uses_current_snapshot_and_limit() -> None:
    policy = RefundPolicy(currency="RUB", max_amount_minor=5000, require_current_snapshot=True)
    assert policy_allows(policy, 5000, "RUB", snapshot_current=True)
    assert not policy_allows(policy, 5001, "RUB", snapshot_current=True)
    assert not policy_allows(policy, 1000, "RUB", snapshot_current=False)
    assert not policy_allows(policy, 1000, "USD", snapshot_current=True)


def test_payment_binding_and_profile_keys() -> None:
    binding = bind_payment("shop-1", "order-1", "pay-1")
    assert binding == PaymentBinding(shop_id="shop-1", order_id="order-1", payment_id="pay-1")
    specs = parse_profile_config(
        "alpha|Альфа|alpha-integration-key;beta|Бета|beta-integration-keyx"
    )
    assert [item.code for item in specs] == ["alpha", "beta"]
    with pytest.raises(ValueError, match="invalid_configuration"):
        parse_profile_config("alpha|Альфа|short")
    with pytest.raises(ValueError, match="invalid_configuration"):
        parse_profile_config("alpha|Альфа|change-me-not-allowed")


def test_revision_rules() -> None:
    existing = _existing()
    assert decide_upsert(None, _draft(), "profile-a").kind == "create"
    assert decide_upsert(existing, _draft(), "profile-a").kind == "replay"
    assert (
        decide_upsert(existing, _draft(customer_ref="customer-2"), "profile-a").kind
        == "revision_conflict"
    )
    assert decide_upsert(existing, _draft(revision=2), "profile-a").kind == "update"
    assert decide_upsert(existing, _draft(revision=3), "profile-a").kind == "revision_gap"
    assert decide_upsert(existing, _draft(), "profile-b").kind == "profile_scope"
    assert decide_upsert(existing, _draft(revision=None), "profile-a").kind == "replay"
    changed = decide_upsert(existing, _draft(revision=None, customer_ref="customer-9"), "profile-a")
    assert changed.kind == "update"
    assert changed.revision == 2
    assert "invalid_currency" in field_errors(_draft(currency="USD"), "RUB")


def test_states_cover_case_proposal_and_operation() -> None:
    assert CaseState.ESCALATED == "escalated"
    assert ProposalState.STALE == "stale"
    assert OperationState.UNKNOWN == "unknown"


def test_csv_rejects_invalid_rows_without_writing() -> None:
    header = (
        "order_id,customer_ref,amount_minor,currency,status,fulfillment_status,payment_ids,revision"
    )
    invalid = parse_csv(
        header + "\n=order,customer-1,1000,RUB,unpaid,pending,pay-1,1\n",
    )
    assert invalid.rows[0].errors == ("unsafe_cell",)
    duplicate = parse_csv(
        header + "\norder-1,customer-1,10.50,RUB,unpaid,pending,pay-1|pay-1,1\n",
    )
    assert "invalid_amount" in duplicate.rows[0].errors
    assert "duplicate_payment" in duplicate.rows[0].errors
    assert parse_csv("order_id,amount\n").errors == ("invalid_header",)
    assert duplicate.rows[0].draft is None

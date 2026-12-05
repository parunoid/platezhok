from platezhok.domain.settlement import PaymentFact, RefundFact, assess


def pay(
    status: str = "succeeded",
    minor: int = 10000,
    payment_id: str = "pay-1",
    currency: str = "RUB",
) -> PaymentFact:
    return PaymentFact(payment_id, status, minor, currency)


def refund(
    status: str = "succeeded",
    minor: int = 2500,
    refund_id: str = "rf-1",
    payment_id: str = "pay-1",
    currency: str = "RUB",
) -> RefundFact:
    return RefundFact(refund_id, payment_id, status, minor, currency)


def settle(**overrides: object):
    values = {
        "order_minor": 10000,
        "currency": "RUB",
        "allowed_ids": frozenset({"pay-1"}),
        "payments": (pay(),),
        "refunds": (),
        "payments_known": True,
        "refunds_complete": True,
    }
    values.update(overrides)
    return assess(**values)


def test_partial_refund_leaves_remainder() -> None:
    result = settle(refunds=(refund(minor=2500),))
    assert result.reason is None
    assert result.paid_minor == 10000
    assert result.held_refund_minor == 2500
    assert result.refundable_minor == 7500
    assert result.duplicate is False
    assert result.recoverable is True


def test_pending_refund_reduces_remainder() -> None:
    result = settle(refunds=(refund(status="pending", minor=4000),))
    assert result.refundable_minor == 6000
    assert result.held_refund_minor == 4000
    assert result.recoverable is True


def test_canceled_refund_does_not_reduce_remainder() -> None:
    result = settle(refunds=(refund(status="canceled", minor=4000),))
    assert result.refundable_minor == 10000
    assert result.held_refund_minor == 0
    assert result.recoverable is False
    assert result.duplicate is False


def test_canceled_payment_is_recoverable_debt() -> None:
    result = settle(payments=(pay(status="canceled"),))
    assert result.paid_minor == 0
    assert result.refundable_minor == 0
    assert result.recoverable is True
    assert result.active_attempt is False


def test_pending_payment_blocks_recovery() -> None:
    result = settle(payments=(pay(status="pending"),))
    assert result.paid_minor == 0
    assert result.recoverable is False
    assert result.active_attempt is True
    assert result.duplicate is False


def test_waiting_for_capture_blocks_recovery() -> None:
    result = settle(payments=(pay(status="waiting_for_capture"),))
    assert result.recoverable is False
    assert result.active_attempt is True


def test_currency_mismatch_has_no_remainder() -> None:
    result = settle(payments=(pay(currency="USD"),))
    assert result.reason == "mismatch"
    assert result.refundable_minor is None
    assert result.duplicate is False
    assert result.recoverable is False


def test_refund_currency_mismatch_has_no_remainder() -> None:
    result = settle(refunds=(refund(currency="USD"),))
    assert result.reason == "mismatch"
    assert result.refundable_minor is None


def test_missing_allowlisted_payment() -> None:
    result = settle(allowed_ids=frozenset({"pay-1", "pay-2"}))
    assert result.reason == "missing"
    assert result.refundable_minor is None


def test_unknown_status_is_ambiguous() -> None:
    result = settle(payments=(pay(status="processing"),))
    assert result.reason == "unknown_status"
    assert result.refundable_minor is None


def test_incomplete_refund_list_blocks_remainder() -> None:
    result = settle(refunds=(refund(minor=10000),), refunds_complete=False)
    assert result.reason == "incomplete"
    assert result.refundable_minor is None
    assert result.duplicate is False


def test_refund_above_paid_amount_is_exceeded() -> None:
    result = settle(refunds=(refund(minor=10001),))
    assert result.reason == "exceeded"
    assert result.refundable_minor is None


def test_equal_amount_is_not_duplicate() -> None:
    result = settle()
    assert result.duplicate is False
    assert result.refundable_minor == 10000
    assert result.recoverable is False


def test_net_overpayment_is_duplicate_for_one_order() -> None:
    result = settle(
        allowed_ids=frozenset({"pay-1", "pay-2"}),
        payments=(pay(minor=6000), pay(minor=6000, payment_id="pay-2")),
    )
    assert result.duplicate is True
    assert result.refundable_minor == 12000
    assert result.recoverable is False


def test_split_payments_matching_the_order_are_not_duplicate() -> None:
    result = settle(
        allowed_ids=frozenset({"pay-1", "pay-2"}),
        payments=(pay(minor=4000), pay(minor=6000, payment_id="pay-2")),
    )
    assert result.duplicate is False
    assert result.refundable_minor == 10000


def test_foreign_payment_amount_is_not_proof() -> None:
    result = settle(payments=(pay(), pay(payment_id="pay-foreign", minor=10000)))
    assert result.duplicate is False
    assert result.paid_minor == 10000


def test_active_attempt_blocks_recovery_of_a_covered_order() -> None:
    result = settle(
        allowed_ids=frozenset({"pay-1", "pay-2"}),
        payments=(pay(), pay(payment_id="pay-2", status="pending")),
    )
    assert result.duplicate is False
    assert result.recoverable is False
    assert result.active_attempt is True
    assert result.refundable_minor == 10000


def test_refund_of_canceled_payment_is_mismatch() -> None:
    result = settle(payments=(pay(status="canceled"),), refunds=(refund(),))
    assert result.reason == "mismatch"
    assert result.refundable_minor is None


def test_full_pending_refund_leaves_debt_without_an_active_payment() -> None:
    result = settle(refunds=(refund(status="pending", minor=10000),))
    assert result.refundable_minor == 0
    assert result.recoverable is True
    assert result.duplicate is False

import asyncio
import json

import pytest

from platezhok.application.reads import ToolReply
from platezhok.application.reconciliation import ReadFailure, reconcile
from platezhok.diagnostics.mcp_read import probe_read
from platezhok.domain.errors import OrderError
from platezhok.infrastructure.mcp_gateway import ClosedPaymentWriter, McpPaymentReader
from platezhok.mcp_contract import (
    DOCUMENTED_LIST_PAYMENTS,
    DOCUMENTED_LIST_REFUNDS,
    LIST_PAYMENTS,
    LIST_REFUNDS,
)


def money(minor: int, currency: str = "RUB") -> dict[str, str]:
    return {"value": f"{minor // 100}.{minor % 100:02d}", "currency": currency}


def payment(
    payment_id: str,
    status: str = "succeeded",
    minor: int = 10000,
    currency: str = "RUB",
    **extra: object,
) -> dict[str, object]:
    body: dict[str, object] = {
        "id": payment_id,
        "status": status,
        "created_at": "2026-12-05T00:00:00.000Z",
        "amount": money(minor, currency),
    }
    body.update(extra)
    return body


def refund(
    refund_id: str,
    payment_id: str,
    status: str = "succeeded",
    minor: int = 2500,
) -> dict[str, object]:
    return {
        "id": refund_id,
        "payment_id": payment_id,
        "status": status,
        "created_at": "2026-12-05T00:00:00.000Z",
        "amount": money(minor),
    }


def reply(
    body: object,
    latency: int = 15,
    *,
    error: bool = False,
    text: str | None = None,
) -> ToolReply:
    return ToolReply(error, body, text, latency)


class Script:
    def __init__(self, steps: list[object]) -> None:
        self.steps = list(steps)
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, name: str, arguments: dict[str, object]) -> ToolReply:
        self.calls.append((name, dict(arguments)))
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        if not isinstance(step, ToolReply):
            raise AssertionError(type(step).__name__)
        return step


class Catalog:
    def __init__(
        self,
        payments: dict[str, dict[str, object]],
        refunds: dict[str, list[dict[str, object]]],
        catalog: list[dict[str, object]] | None = None,
    ) -> None:
        self.payments = payments
        self.refunds = refunds
        self.catalog = catalog if catalog is not None else list(payments.values())
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call(self, name: str, arguments: dict[str, object]) -> ToolReply:
        self.calls.append((name, dict(arguments)))
        if name == "get_payment":
            return reply(self.payments[str(arguments["id"])], 11)
        if name == "get_refunds":
            items = self.refunds.get(str(arguments["payment_id"]), [])
            return reply({"items": items}, 12)
        if name == "get_payments":
            return reply({"items": self.catalog}, 13)
        raise AssertionError(name)


def dumped(value: object) -> str:
    return json.dumps(value, default=lambda item: getattr(item, "__dict__", str(item)))


def test_partial_refund_is_reconciled_from_succeeded_payment() -> None:
    caller = Catalog(
        {"pay-1": payment("pay-1", minor=10000)},
        {"pay-1": [refund("rf-1", "pay-1", minor=2500)]},
    )
    result = asyncio.run(
        reconcile(
            McpPaymentReader(caller),
            order_minor=10000,
            currency="RUB",
            payment_ids=("pay-1",),
        )
    )
    assert result.settlement.refundable_minor == 7500
    assert result.settlement.duplicate is False
    assert {name for name, _ in caller.calls} <= {"get_payment", "get_refunds", "get_payments"}
    assert DOCUMENTED_LIST_PAYMENTS not in {name for name, _ in caller.calls}
    assert DOCUMENTED_LIST_REFUNDS not in {name for name, _ in caller.calls}


def test_equal_amount_and_foreign_row_are_not_a_duplicate() -> None:
    foreign = payment("pay-foreign", minor=10000, confirmation_url="https://pay.example/secret")
    caller = Catalog(
        {"pay-1": payment("pay-1", minor=10000)},
        {"pay-1": []},
        [payment("pay-1", minor=10000), foreign],
    )
    result = asyncio.run(
        reconcile(
            McpPaymentReader(caller),
            order_minor=10000,
            currency="RUB",
            payment_ids=("pay-1",),
        )
    )
    assert result.settlement.duplicate is False
    assert result.settlement.paid_minor == 10000
    rendered = dumped(result.evidence)
    assert "pay-foreign" not in rendered
    assert "confirmation_url" not in rendered
    assert "secret" not in rendered


def test_two_succeeded_payments_are_net_overpayment() -> None:
    caller = Catalog(
        {
            "pay-1": payment("pay-1", minor=10000),
            "pay-2": payment("pay-2", minor=10000),
        },
        {"pay-1": [], "pay-2": []},
    )
    result = asyncio.run(
        reconcile(
            McpPaymentReader(caller),
            order_minor=10000,
            currency="RUB",
            payment_ids=("pay-1", "pay-2"),
        )
    )
    assert result.settlement.duplicate is True
    assert result.settlement.refundable_minor == 20000


def test_list_disagreement_is_not_accepted() -> None:
    caller = Catalog(
        {"pay-1": payment("pay-1", minor=10000)},
        {"pay-1": []},
        [payment("pay-1", minor=9000)],
    )
    result = asyncio.run(
        reconcile(
            McpPaymentReader(caller),
            order_minor=10000,
            currency="RUB",
            payment_ids=("pay-1",),
        )
    )
    assert result.settlement.reason == "mismatch"
    assert result.settlement.refundable_minor is None


def test_refund_pages_keep_the_cursor_out_of_evidence() -> None:
    first = reply({"items": [refund("rf-1", "pay-1", minor=1000)], "next_cursor": "page-2"})
    second = reply({"items": [refund("rf-2", "pay-1", status="pending", minor=500)]})
    caller = Script([first, second])
    result = asyncio.run(McpPaymentReader(caller).list_refunds("pay-1"))
    assert result.complete is True
    assert result.reason is None
    assert [item.refund_id for item in result.facts] == ["rf-1", "rf-2"]
    assert caller.calls[1] == (
        LIST_REFUNDS,
        {"payment_id": "pay-1", "limit": 100, "cursor": "page-2"},
    )
    assert set(caller.calls[0][1]) == {"payment_id", "limit"}
    assert "page-2" not in dumped(result.evidence)


def test_refund_page_cap_is_incomplete() -> None:
    caller = Script([reply({"items": [refund("rf-1", "pay-1")], "next_cursor": "page-2"})])
    result = asyncio.run(McpPaymentReader(caller, page_limit=1).list_refunds("pay-1"))
    assert result.complete is False
    assert result.reason == "incomplete"
    blocked = asyncio.run(
        reconcile(
            McpPaymentReader(
                Script(
                    [
                        reply(payment("pay-1")),
                        reply(
                            {
                                "items": [refund("rf-1", "pay-1", minor=1000)],
                                "next_cursor": "more",
                            }
                        ),
                        reply({"items": [payment("pay-1")]}),
                    ]
                ),
                page_limit=1,
            ),
            order_minor=10000,
            currency="RUB",
            payment_ids=("pay-1",),
        )
    )
    assert blocked.settlement.reason == "incomplete"
    assert blocked.settlement.refundable_minor is None


def test_payment_list_stops_when_the_allowlist_is_found() -> None:
    page = reply(
        {
            "items": [payment("pay-1"), payment("pay-foreign")],
            "next_cursor": "page-2",
        }
    )
    caller = Script([page])
    result = asyncio.run(McpPaymentReader(caller).list_payments(frozenset({"pay-1"})))
    assert result.complete is True
    assert [item.payment_id for item in result.facts] == ["pay-1"]
    assert len(caller.calls) == 1
    assert caller.calls[0][0] == LIST_PAYMENTS
    assert set(caller.calls[0][1]) == {"limit"}
    assert "pay-foreign" not in dumped(result.evidence)
    assert "page-2" not in dumped(result.evidence)


def test_truncated_shop_list_keeps_a_direct_payment_read() -> None:
    caller = Script(
        [
            reply(payment("pay-1")),
            reply({"items": []}),
            reply({"items": [payment("pay-foreign")], "next_cursor": "more"}),
        ]
    )
    result = asyncio.run(
        reconcile(
            McpPaymentReader(caller, page_limit=1),
            order_minor=10000,
            currency="RUB",
            payment_ids=("pay-1",),
        )
    )
    assert result.settlement.reason is None
    assert result.settlement.refundable_minor == 10000
    assert result.payments_list_complete is False
    assert "pay-foreign" not in dumped(result)


def test_empty_allowlist_does_not_scan_the_shop() -> None:
    caller = Script([])
    result = asyncio.run(McpPaymentReader(caller).list_payments(frozenset()))
    assert result.complete is True
    assert result.facts == ()
    assert caller.calls == []


def test_error_flag_discards_a_payment_body() -> None:
    body = payment("pay-1", confirmation_url="https://pay.example/secret")
    caller = Script([reply(body, error=True, text=json.dumps(body))])
    result = asyncio.run(McpPaymentReader(caller).get_payment("pay-1"))
    assert result.reason == "tool_error"
    assert result.fact is None
    assert result.evidence[-1].ok is False
    assert result.evidence[-1].amount_minor is None
    assert len(caller.calls) == 1
    assert "secret" not in dumped(result)


def test_text_payload_is_used_when_structured_content_is_absent() -> None:
    body = payment("pay-1", minor=1500)
    caller = Script([reply(None, text=json.dumps(body), latency=8)])
    result = asyncio.run(McpPaymentReader(caller).get_payment("pay-1"))
    assert result.fact is not None
    assert result.fact.amount_minor == 1500
    assert result.evidence[-1].latency_ms == 8


def test_structured_content_wins_over_text() -> None:
    caller = Script(
        [
            reply(
                payment("pay-1", minor=10000),
                text=json.dumps(payment("pay-1", minor=1)),
            )
        ]
    )
    result = asyncio.run(McpPaymentReader(caller).get_payment("pay-1"))
    assert result.fact is not None
    assert result.fact.amount_minor == 10000


def test_missing_fields_do_not_invent_a_payment() -> None:
    incomplete = payment("pay-1")
    del incomplete["created_at"]
    missing_amount = payment("pay-1")
    missing_amount["amount"] = {"currency": "RUB"}
    extra_precision = payment("pay-1")
    extra_precision["amount"] = {"value": "10.501", "currency": "RUB"}
    for body in (incomplete, missing_amount, extra_precision, payment("pay-1", minor=0)):
        result = asyncio.run(McpPaymentReader(Script([reply(body)])).get_payment("pay-1"))
        assert result.reason == "missing_field"
        assert result.fact is None
        assert result.evidence[-1].amount_minor is None


def test_wrong_payment_id_is_rejected() -> None:
    caller = Script([reply(payment("pay-other", minor=10000))])
    result = asyncio.run(McpPaymentReader(caller).get_payment("pay-1"))
    assert result.reason == "wrong_order"
    assert result.fact is None
    assert "pay-other" not in dumped(result.evidence)
    assert result.evidence[-1].amount_minor is None


def test_timeout_is_retried_once() -> None:
    caller = Script([TimeoutError(), reply(payment("pay-1", minor=10000), 21)])
    result = asyncio.run(McpPaymentReader(caller).get_payment("pay-1"))
    assert result.fact is not None
    assert result.fact.amount_minor == 10000
    assert caller.calls[0] == caller.calls[1]
    assert [item.ok for item in result.evidence] == [False, True]
    assert result.evidence[-1].latency_ms == 21


def test_second_timeout_is_mcp_timeout() -> None:
    caller = Script([TimeoutError(), TimeoutError()])
    with pytest.raises(ReadFailure) as caught:
        asyncio.run(McpPaymentReader(caller).get_payment("pay-1"))
    assert caught.value.code == "mcp_timeout"
    assert len(caller.calls) == 2
    assert len(caught.value.evidence) == 2


def test_connection_failure_is_not_retried_forever() -> None:
    caller = Script([ConnectionError(), ConnectionError()])
    with pytest.raises(ReadFailure) as caught:
        asyncio.run(McpPaymentReader(caller).get_refund("rf-1"))
    assert caught.value.code == "mcp_unavailable"
    assert [name for name, _ in caller.calls] == ["get_refund", "get_refund"]


def test_mutations_stay_closed() -> None:
    writer = ClosedPaymentWriter()
    for method in (writer.create_payment, writer.create_refund, writer.create_invoice):
        with pytest.raises(OrderError) as caught:
            asyncio.run(method({"amount": {"value": "1.00", "currency": "RUB"}}))
        assert caught.value.code == "mutations_closed"


def test_probe_reads_without_writing_or_keeping_the_cursor() -> None:
    body = payment("pay-1", confirmation_url="https://pay.example/secret")
    refund_body = refund("rf-1", "pay-1", minor=100)

    class Probe:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def call(self, name: str, arguments: dict[str, object]) -> ToolReply:
            self.calls.append(name)
            if name == "get_payments":
                return reply({"items": [body], "next_cursor": "secret-cursor"}, 5)
            if name == "get_payment":
                assert arguments == {"id": "pay-1"}
                return reply(payment("pay-1", minor=10000), 6)
            if name == "get_refunds":
                assert arguments == {"payment_id": "pay-1", "limit": 1}
                return reply({"items": [refund_body]}, 7)
            if name == "get_refund":
                assert arguments == {"id": "rf-1"}
                return reply(refund_body, 8)
            raise AssertionError(name)

    caller = Probe()
    result = asyncio.run(probe_read(caller))
    rendered = dumped(result)
    assert result["ok"] is True
    assert result["remainder"] == "not_calculated"
    assert caller.calls == ["get_payments", "get_payment", "get_refunds", "get_refund"]
    assert "secret-cursor" not in rendered
    assert "confirmation_url" not in rendered
    assert "secret" not in rendered
    assert result["calls"][1]["amount_minor"] == 10000
    assert result["calls"][1]["latency_ms"] == 6


def test_probe_empty_page_does_not_invent_a_payment() -> None:
    caller = Script([reply({"items": []}, 4)])
    result = asyncio.run(probe_read(caller))
    assert result["ok"] is True
    assert result["remainder"] == "not_calculated"
    assert result["calls"] == [
        {"tool": "get_payments", "latency_ms": 4, "ok": True, "count": 0, "complete": True}
    ]
    assert caller.calls[0][0] == "get_payments"

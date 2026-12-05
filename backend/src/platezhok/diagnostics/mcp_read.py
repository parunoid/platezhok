from typing import Any

from platezhok.application.ports import ToolCaller
from platezhok.application.reads import ToolReply
from platezhok.application.reconciliation import ReadFailure
from platezhok.domain.settlement import PaymentFact, RefundFact
from platezhok.infrastructure.mcp_gateway import attempt_read
from platezhok.infrastructure.mcp_parse import (
    object_payload,
    page_payload,
    payment_fact,
    refund_fact,
)
from platezhok.mcp_contract import GET_PAYMENT, GET_REFUND, LIST_PAYMENTS, LIST_REFUNDS


async def probe_read(caller: ToolCaller) -> dict[str, Any]:
    calls: list[dict[str, object]] = []
    reply, error = await _call(caller, LIST_PAYMENTS, {"limit": 1}, "probe")
    if error is not None or reply is None:
        calls.append(_failed(LIST_PAYMENTS, error))
        return _stop(error[1] if error is not None else "mcp_unavailable", calls)
    items, cursor, reason = page_payload(reply)
    calls.append(_page(LIST_PAYMENTS, reply, items, cursor, reason))
    if reason is not None or items is None:
        return _stop(reason or "missing_field", calls)
    if not items:
        return {"ok": True, "remainder": "not_calculated", "calls": calls}
    first = items[0]
    if not isinstance(first, dict):
        return _stop("missing_field", calls)
    preview, preview_reason = payment_fact(first, None)
    if preview_reason is not None or preview is None:
        return _stop(preview_reason or "missing_field", calls)
    payment, payment_reason = await _payment(caller, preview.payment_id, calls)
    if payment_reason is not None or payment is None:
        return _stop(payment_reason or "missing_field", calls)
    refund_reply, refund_error = await _call(
        caller,
        LIST_REFUNDS,
        {"payment_id": payment.payment_id, "limit": 1},
        payment.payment_id,
    )
    if refund_error is not None or refund_reply is None:
        calls.append(_failed(LIST_REFUNDS, refund_error))
        return _stop(refund_error[1] if refund_error is not None else "mcp_unavailable", calls)
    refund_items, refund_cursor, refund_reason = page_payload(refund_reply)
    if refund_reason is not None or refund_items is None:
        calls.append(_page(LIST_REFUNDS, refund_reply, None, None, refund_reason))
        return _stop(refund_reason or "missing_field", calls)
    matched, match_reason = _matched_refunds(refund_items, payment.payment_id)
    if match_reason is not None:
        calls.append(_page(LIST_REFUNDS, refund_reply, None, refund_cursor, match_reason))
        return _stop(match_reason, calls)
    calls.append(
        {
            "tool": LIST_REFUNDS,
            "latency_ms": refund_reply.latency_ms,
            "ok": True,
            "count": len(matched),
            "complete": refund_cursor is None,
        }
    )
    if matched:
        refund_reason = await _one_refund(caller, matched[0], calls)
        if refund_reason is not None:
            return _stop(refund_reason, calls)
    return {"ok": True, "remainder": "not_calculated", "calls": calls}


async def _payment(
    caller: ToolCaller,
    payment_id: str,
    calls: list[dict[str, object]],
) -> tuple[PaymentFact | None, str | None]:
    reply, error = await _call(caller, GET_PAYMENT, {"id": payment_id}, payment_id)
    if error is not None or reply is None:
        calls.append(_failed(GET_PAYMENT, error))
        return None, error[1] if error is not None else "mcp_unavailable"
    body = object_payload(reply)
    if isinstance(body, str):
        calls.append({"tool": GET_PAYMENT, "latency_ms": reply.latency_ms, "ok": False})
        return None, body
    fact, reason = payment_fact(body, payment_id)
    if reason is not None or fact is None:
        calls.append({"tool": GET_PAYMENT, "latency_ms": reply.latency_ms, "ok": False})
        return None, reason or "missing_field"
    calls.append(
        {
            "tool": GET_PAYMENT,
            "latency_ms": reply.latency_ms,
            "ok": True,
            "id": fact.payment_id,
            "status": fact.status,
            "currency": fact.currency,
            "amount_minor": fact.amount_minor,
        }
    )
    return fact, None


async def _one_refund(
    caller: ToolCaller,
    refund: RefundFact,
    calls: list[dict[str, object]],
) -> str | None:
    reply, error = await _call(caller, GET_REFUND, {"id": refund.refund_id}, refund.refund_id)
    if error is not None or reply is None:
        calls.append(_failed(GET_REFUND, error))
        return error[1] if error is not None else "mcp_unavailable"
    body = object_payload(reply)
    if isinstance(body, str):
        calls.append({"tool": GET_REFUND, "latency_ms": reply.latency_ms, "ok": False})
        return body
    fact, reason = refund_fact(body, refund.refund_id)
    if reason is not None or fact is None or fact.payment_id != refund.payment_id:
        calls.append({"tool": GET_REFUND, "latency_ms": reply.latency_ms, "ok": False})
        return reason or "wrong_order"
    calls.append(
        {
            "tool": GET_REFUND,
            "latency_ms": reply.latency_ms,
            "ok": True,
            "id": fact.refund_id,
            "status": fact.status,
            "currency": fact.currency,
            "amount_minor": fact.amount_minor,
        }
    )
    return None


def _matched_refunds(
    items: list[object],
    payment_id: str,
) -> tuple[list[RefundFact], str | None]:
    matched: list[RefundFact] = []
    for item in items:
        if not isinstance(item, dict):
            return [], "missing_field"
        owner = item.get("payment_id")
        if owner != payment_id:
            continue
        parsed, reason = refund_fact(item, None)
        if reason is not None or parsed is None:
            return [], reason or "missing_field"
        matched.append(parsed)
    return matched, None


async def _call(
    caller: ToolCaller,
    tool: str,
    arguments: dict[str, Any],
    subject: str,
) -> tuple[ToolReply | None, tuple[int, str] | None]:
    try:
        reply, _ignored = await attempt_read(caller, tool, arguments, subject)
    except ReadFailure as exc:
        latency = exc.evidence[-1].latency_ms if exc.evidence else 0
        return None, (latency, exc.code)
    return reply, None


def _page(
    tool: str,
    reply: ToolReply,
    items: list[object] | None,
    cursor: str | None,
    reason: str | None,
) -> dict[str, object]:
    call: dict[str, object] = {
        "tool": tool,
        "latency_ms": reply.latency_ms,
        "ok": reason is None and items is not None,
    }
    if items is not None and reason is None:
        call["count"] = len(items)
        call["complete"] = cursor is None
    return call


def _failed(tool: str, error: tuple[int, str] | None) -> dict[str, object]:
    latency = error[0] if error is not None else 0
    return {"tool": tool, "latency_ms": latency, "ok": False}


def _stop(reason: str, calls: list[dict[str, object]]) -> dict[str, Any]:
    return {"ok": False, "error": reason, "remainder": "not_calculated", "calls": calls}

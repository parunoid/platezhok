import time
from datetime import UTC, datetime

from platezhok.domain.orders import OrderContext, RefundPolicy
from platezhok.infrastructure.llm import investigate_with_studio

PROBE_PAYMENT = "00000000-0000-0000-0000-000000000000"
PROBE_MESSAGE = "Какой статус оплаты по этому заказу?"


async def probe_agent() -> dict[str, object]:
    order = OrderContext(
        order_id="agent-probe",
        customer_ref="probe",
        amount_minor=100,
        currency="RUB",
        status="unpaid",
        fulfillment_status="pending",
        payment_ids=(PROBE_PAYMENT,),
        revision=1,
        updated_at=datetime.now(UTC),
        source="manual",
        snapshot_state="current",
        profile_id="probe",
    )
    policy = RefundPolicy("RUB", None, True)
    started = time.perf_counter()
    result = await investigate_with_studio(order, policy, PROBE_MESSAGE)
    wall_ms = max(0, int((time.perf_counter() - started) * 1000))
    payload: dict[str, object] = {
        "ok": True,
        "outcome": result.resolution.outcome,
        "reason": result.resolution.reason,
        "state": result.resolution.case_state,
        "steps": result.steps,
        "calls": result.calls,
        "llm_latency_ms": result.llm_latency_ms,
        "wall_ms": wall_ms,
        "tools": [
            {"tool": trace.tool, "latency_ms": trace.latency_ms, "ok": trace.ok}
            for trace in result.traces
        ],
    }
    if result.provider_code:
        payload["provider_code"] = result.provider_code
    return payload

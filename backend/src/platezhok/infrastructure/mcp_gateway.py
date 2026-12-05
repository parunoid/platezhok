import logging
import re
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from platezhok.application.payments import (
    MarkerScan,
    PaymentCommand,
    PaymentCreated,
    PaymentRejected,
    PaymentUnclear,
)
from platezhok.application.ports import ToolCaller
from platezhok.application.reads import (
    PaymentList,
    PaymentRead,
    RefundList,
    RefundRead,
    ToolEvidence,
    ToolReply,
)
from platezhok.application.reconciliation import ReadFailure, require_remote_id
from platezhok.application.refunds import (
    RefundCommand,
    RefundCreated,
    RefundRejected,
    RefundUnclear,
)
from platezhok.domain.errors import OrderError
from platezhok.domain.recovery import is_payment_marker, safe_payment_url
from platezhok.domain.settlement import PaymentFact, RefundFact
from platezhok.infrastructure.mcp_parse import (
    object_payload,
    page_payload,
    payment_fact,
    refund_fact,
)
from platezhok.mcp_contract import (
    CREATE_PAYMENT,
    CREATE_REFUND,
    GET_PAYMENT,
    GET_REFUND,
    LIST_PAYMENTS,
    LIST_REFUNDS,
    MAX_PAGES,
    PAGE_LIMIT,
)


def elapsed_ms(started: float) -> int:
    return max(0, min(2_000_000_000, int((time.perf_counter() - started) * 1000)))


class McpPaymentReader:
    def __init__(self, caller: ToolCaller, *, page_limit: int = MAX_PAGES) -> None:
        if page_limit < 1:
            raise ValueError("page_limit")
        self._caller = caller
        self._page_limit = page_limit

    async def get_payment(self, payment_id: str) -> PaymentRead:
        payment_id = require_remote_id(payment_id)
        reply, failed = await attempt_read(
            self._caller,
            GET_PAYMENT,
            {"id": payment_id},
            payment_id,
        )
        fact, reason = _payment_from_reply(reply, payment_id)
        evidence = failed + (_snapshot(GET_PAYMENT, reply, payment_id, fact, reason),)
        return PaymentRead(fact, reason, evidence)

    async def get_refund(self, refund_id: str) -> RefundRead:
        refund_id = require_remote_id(refund_id)
        reply, failed = await attempt_read(self._caller, GET_REFUND, {"id": refund_id}, refund_id)
        fact, reason = _refund_from_reply(reply, refund_id)
        evidence = failed + (_snapshot(GET_REFUND, reply, refund_id, fact, reason),)
        return RefundRead(fact, reason, evidence)

    async def list_refunds(self, payment_id: str) -> RefundList:
        payment_id = require_remote_id(payment_id)
        found: dict[str, RefundFact] = {}
        evidence: list[ToolEvidence] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(self._page_limit):
            arguments = {"payment_id": payment_id, "limit": PAGE_LIMIT}
            if cursor is not None:
                arguments["cursor"] = cursor
            reply, failed = await attempt_read(self._caller, LIST_REFUNDS, arguments, payment_id)
            evidence.extend(failed)
            items, nxt, reason = page_payload(reply)
            if reason is not None or items is None:
                evidence.append(_mark(LIST_REFUNDS, reply, payment_id, False))
                return _refunds(found, False, reason or "missing_field", evidence)
            for item in items:
                if not isinstance(item, dict):
                    evidence.append(_mark(LIST_REFUNDS, reply, payment_id, False))
                    return _refunds(found, False, "missing_field", evidence)
                problem = _keep_refund(item, payment_id, found)
                if problem is not None:
                    evidence.append(_mark(LIST_REFUNDS, reply, payment_id, False))
                    return _refunds(found, False, problem, evidence)
            evidence.append(_mark(LIST_REFUNDS, reply, payment_id, True))
            if nxt is None:
                return _refunds(found, True, None, evidence)
            if nxt in seen:
                return _refunds(found, False, "incomplete", evidence)
            seen.add(nxt)
            cursor = nxt
        return _refunds(found, False, "incomplete", evidence)

    async def list_payments(self, allowed_ids: frozenset[str]) -> PaymentList:
        allowed = frozenset(require_remote_id(item) for item in allowed_ids)
        if not allowed:
            return PaymentList((), True, None, ())
        found: dict[str, PaymentFact] = {}
        evidence: list[ToolEvidence] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(self._page_limit):
            arguments: dict[str, Any] = {"limit": PAGE_LIMIT}
            if cursor is not None:
                arguments["cursor"] = cursor
            reply, failed = await attempt_read(self._caller, LIST_PAYMENTS, arguments, "allowlist")
            evidence.extend(failed)
            items, nxt, reason = page_payload(reply)
            if reason is not None or items is None:
                evidence.append(_mark(LIST_PAYMENTS, reply, "allowlist", False))
                return _payments(found, False, reason or "missing_field", evidence)
            for item in items:
                if not isinstance(item, dict):
                    evidence.append(_mark(LIST_PAYMENTS, reply, "allowlist", False))
                    return _payments(found, False, "missing_field", evidence)
                problem = _keep_payment(item, allowed, found)
                if problem is not None:
                    evidence.append(_mark(LIST_PAYMENTS, reply, "allowlist", False))
                    return _payments(found, False, problem, evidence)
            evidence.append(_mark(LIST_PAYMENTS, reply, "allowlist", True))
            if allowed <= set(found):
                return _payments(found, True, None, evidence)
            if nxt is None:
                return _payments(found, True, None, evidence)
            if nxt in seen:
                return _payments(found, False, "incomplete", evidence)
            seen.add(nxt)
            cursor = nxt
        return _payments(found, False, "incomplete", evidence)

    async def find_by_marker(self, marker: str) -> MarkerScan:
        if not is_payment_marker(marker):
            return MarkerScan((), False, "invalid_description")
        found: dict[str, PaymentFact] = {}
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(self._page_limit):
            arguments: dict[str, Any] = {"limit": PAGE_LIMIT}
            if cursor is not None:
                arguments["cursor"] = cursor
            reply, _failed = await attempt_read(self._caller, LIST_PAYMENTS, arguments, "marker")
            items, nxt, reason = page_payload(reply)
            if reason is not None or items is None:
                return MarkerScan((), False, reason or "missing_field")
            for item in items:
                if not isinstance(item, dict):
                    return MarkerScan((), False, "missing_field")
                if item.get("description") != marker:
                    continue
                fact, problem = payment_fact(item, None)
                if problem is not None or fact is None:
                    return MarkerScan((), False, problem or "missing_field")
                if fact.payment_id in found:
                    return MarkerScan((), False, "ambiguous")
                found[fact.payment_id] = fact
            if nxt is None:
                return MarkerScan(tuple(found.values()), True, None)
            if nxt in seen:
                return MarkerScan((), False, "incomplete")
            seen.add(nxt)
            cursor = nxt
        return MarkerScan((), False, "incomplete")


class McpRefundWriter:
    def __init__(self, caller: ToolCaller) -> None:
        self._caller = caller

    async def create_refund(self, command: RefundCommand) -> RefundCreated:
        try:
            arguments = command.arguments()
        except ValueError as exc:
            raise RefundRejected(str(exc), 0) from None
        try:
            reply = await self._caller.call(CREATE_REFUND, arguments)
        except TimeoutError as exc:
            raise RefundUnclear("mcp_timeout", 0) from exc
        except ConnectionError as exc:
            raise RefundUnclear("mcp_unavailable", 0) from exc
        except OrderError as exc:
            raise RefundUnclear("mcp_unavailable", 0) from exc
        latency = _latency(reply)
        if reply.is_error:
            raise RefundRejected("tool_error", latency)
        body = object_payload(reply)
        if not isinstance(body, dict):
            raise RefundUnclear("unclear", latency)
        fact, reason = refund_fact(body, None)
        if reason is not None or fact is None:
            raise RefundUnclear("unclear", latency)
        if fact.payment_id != command.payment_id or fact.amount_minor != command.amount_minor:
            raise RefundUnclear("unclear", latency)
        if fact.currency != "RUB" or fact.status not in {"pending", "succeeded", "canceled"}:
            raise RefundUnclear("unclear", latency)
        raw_description = body.get("description")
        if raw_description is not None and raw_description != command.description:
            raise RefundUnclear("unclear", latency)
        return RefundCreated(
            fact.refund_id,
            fact.payment_id,
            fact.status,
            fact.amount_minor,
            fact.currency,
            latency,
        )


class McpPaymentWriter:
    def __init__(self, caller: ToolCaller) -> None:
        self._caller = caller

    async def create_payment(self, command: PaymentCommand) -> PaymentCreated:
        try:
            arguments = command.arguments()
        except ValueError as exc:
            raise PaymentRejected(str(exc), 0) from None
        try:
            reply = await self._caller.call(CREATE_PAYMENT, arguments)
        except TimeoutError as exc:
            raise PaymentUnclear("mcp_timeout", 0) from exc
        except ConnectionError as exc:
            raise PaymentUnclear("mcp_unavailable", 0) from exc
        except OrderError as exc:
            raise PaymentUnclear("mcp_unavailable", 0) from exc
        latency = _latency(reply)
        if reply.is_error:
            raise PaymentRejected("tool_error", latency)
        body = object_payload(reply)
        if not isinstance(body, dict):
            raise PaymentUnclear("unclear", latency)
        fact, reason = payment_fact(body, None)
        if reason is not None or fact is None:
            raise PaymentUnclear("unclear", latency)
        if fact.amount_minor != command.amount_minor or fact.currency != "RUB":
            raise PaymentUnclear("unclear", latency)
        if fact.status not in {"pending", "waiting_for_capture", "succeeded", "canceled"}:
            raise PaymentUnclear("unclear", latency)
        if len(fact.payment_id) != 36:
            raise PaymentUnclear("unclear", latency)
        raw_description = body.get("description")
        if raw_description is not None and raw_description != command.description:
            raise PaymentUnclear("unclear", latency)
        url = safe_payment_url(body.get("confirmation_url"))
        return PaymentCreated(
            fact.payment_id,
            fact.status,
            fact.amount_minor,
            fact.currency,
            latency,
            url,
        )


class ClosedPaymentWriter:
    async def create_payment(self, arguments: Mapping[str, object]) -> None:
        del arguments
        raise OrderError("mutations_closed")

    async def create_refund(self, arguments: Mapping[str, object]) -> None:
        del arguments
        raise OrderError("mutations_closed")

    async def create_invoice(self, arguments: Mapping[str, object]) -> None:
        del arguments
        raise OrderError("mutations_closed")


class SdkToolCaller:
    def __init__(self, endpoint: str, token: str, timeout_seconds: float) -> None:
        self._endpoint = endpoint
        self._token = token
        self._timeout = timeout_seconds

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolReply:
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        from mcp.types import CallToolResult, Implementation

        timeout = httpx2.Timeout(connect=10.0, read=self._timeout, write=10.0, pool=10.0)
        started = time.perf_counter()
        try:
            with _quiet_network():
                async with httpx2.AsyncClient(
                    headers={"Authorization": f"Bearer {self._token}"},
                    timeout=timeout,
                ) as http_client:
                    async with streamable_http_client(
                        self._endpoint,
                        http_client=http_client,
                    ) as (read_stream, write_stream):
                        async with ClientSession(
                            read_stream,
                            write_stream,
                            read_timeout_seconds=self._timeout,
                            client_info=Implementation(name="platezhok", version="0.1.0"),
                        ) as session:
                            await session.initialize()
                            result = await session.call_tool(
                                name,
                                arguments,
                                read_timeout_seconds=self._timeout,
                            )
        except BaseExceptionGroup as exc:
            _raise_group(exc)
        except httpx2.TimeoutException as exc:
            raise TimeoutError from exc
        except httpx2.ConnectError as exc:
            raise ConnectionError from exc
        except (TimeoutError, ConnectionError, OrderError):
            raise
        except Exception:
            raise OrderError("mcp_unavailable") from None
        latency = elapsed_ms(started)
        if not isinstance(result, CallToolResult):
            return ToolReply(True, None, None, latency)
        text = None if result.is_error else _content_text(result.content)
        return ToolReply(bool(result.is_error), result.structured_content, text, latency)


async def attempt_read(
    caller: ToolCaller,
    tool: str,
    arguments: dict[str, Any],
    subject: str,
) -> tuple[ToolReply, tuple[ToolEvidence, ...]]:
    evidence: list[ToolEvidence] = []
    last = "mcp_unavailable"
    for _ in (1, 2):
        started = time.perf_counter()
        try:
            reply = await caller.call(tool, arguments)
        except TimeoutError:
            evidence.append(_failed(tool, elapsed_ms(started), subject))
            last = "mcp_timeout"
            continue
        except ConnectionError:
            evidence.append(_failed(tool, elapsed_ms(started), subject))
            last = "mcp_unavailable"
            continue
        except OrderError as exc:
            evidence.append(_failed(tool, elapsed_ms(started), subject))
            raise ReadFailure(exc.code, tuple(evidence)) from None
        else:
            return reply, tuple(evidence)
    raise ReadFailure(last, tuple(evidence))


def _payment_from_reply(
    reply: ToolReply,
    expected_id: str,
) -> tuple[PaymentFact | None, str | None]:
    body = object_payload(reply)
    if isinstance(body, str):
        return None, body
    return payment_fact(body, expected_id)


def _refund_from_reply(reply: ToolReply, expected_id: str) -> tuple[RefundFact | None, str | None]:
    body = object_payload(reply)
    if isinstance(body, str):
        return None, body
    return refund_fact(body, expected_id)


def _keep_refund(
    item: dict[str, object],
    payment_id: str,
    found: dict[str, RefundFact],
) -> str | None:
    owner = item.get("payment_id")
    if not isinstance(owner, str) or not owner:
        return "missing_field"
    if owner != payment_id:
        return None
    fact, reason = refund_fact(item, None)
    if reason is not None or fact is None:
        return reason or "missing_field"
    previous = found.get(fact.refund_id)
    if previous is not None and previous != fact:
        return "mismatch"
    found[fact.refund_id] = fact
    return None


def _keep_payment(
    item: dict[str, object],
    allowed: frozenset[str],
    found: dict[str, PaymentFact],
) -> str | None:
    payment_id = item.get("id")
    if not isinstance(payment_id, str) or not payment_id:
        return "missing_field"
    if payment_id not in allowed:
        return None
    fact, reason = payment_fact(item, payment_id)
    if reason is not None or fact is None:
        return reason or "missing_field"
    previous = found.get(fact.payment_id)
    if previous is not None and previous != fact:
        return "mismatch"
    found[fact.payment_id] = fact
    return None


def _refunds(
    found: dict[str, RefundFact],
    complete: bool,
    reason: str | None,
    evidence: list[ToolEvidence],
) -> RefundList:
    facts = tuple(found[key] for key in sorted(found))
    return RefundList(facts, complete, reason, tuple(evidence))


def _payments(
    found: dict[str, PaymentFact],
    complete: bool,
    reason: str | None,
    evidence: list[ToolEvidence],
) -> PaymentList:
    facts = tuple(found[key] for key in sorted(found))
    return PaymentList(facts, complete, reason, tuple(evidence))


def _snapshot(
    tool: str,
    reply: ToolReply,
    subject: str,
    fact: PaymentFact | RefundFact | None,
    reason: str | None,
) -> ToolEvidence:
    if reason is not None or fact is None:
        return _mark(tool, reply, subject, False)
    return ToolEvidence(
        tool,
        _latency(reply),
        subject,
        True,
        fact.status,
        fact.amount_minor,
        fact.currency,
    )


def _mark(tool: str, reply: ToolReply, subject: str, ok: bool) -> ToolEvidence:
    return ToolEvidence(tool, _latency(reply), subject, ok, None, None, None)


def _failed(tool: str, latency: int, subject: str) -> ToolEvidence:
    return ToolEvidence(tool, latency, subject, False, None, None, None)


def _latency(reply: ToolReply) -> int:
    if reply.latency_ms < 0:
        return 0
    return min(reply.latency_ms, 2_000_000_000)


def _content_text(content: object) -> str | None:
    if not isinstance(content, list):
        return None
    parts: list[str] = []
    for block in content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    if not parts:
        return None
    return "\n".join(parts)


def _raise_group(exc: BaseExceptionGroup) -> None:
    if exc.exceptions and all(_is_timeout(item) for item in exc.exceptions):
        raise TimeoutError from exc
    if exc.exceptions and all(_is_connect(item) for item in exc.exceptions):
        raise ConnectionError from exc
    raise OrderError("mcp_unavailable") from None


def _is_timeout(exc: BaseException) -> bool:
    import httpx2

    if isinstance(exc, BaseExceptionGroup):
        return bool(exc.exceptions) and all(_is_timeout(item) for item in exc.exceptions)
    return isinstance(exc, httpx2.TimeoutException | TimeoutError)


def _is_connect(exc: BaseException) -> bool:
    import httpx2

    if isinstance(exc, BaseExceptionGroup):
        return bool(exc.exceptions) and all(_is_connect(item) for item in exc.exceptions)
    return isinstance(exc, httpx2.ConnectError | ConnectionError)


def _live_caller() -> SdkToolCaller:
    from pydantic import ValidationError

    from platezhok.config import DiagnosticsSettings

    try:
        settings = DiagnosticsSettings()
    except ValidationError:
        raise OrderError("mcp_unavailable") from None
    if settings.app_mode == "demo":
        raise OrderError("demo_mode")
    token = settings.mcp_token.get_secret_value().strip()
    if not token:
        raise OrderError("mcp_unavailable")
    try:
        endpoint = settings.mcp_endpoint()
    except ValueError:
        raise OrderError("mcp_unavailable") from None
    return SdkToolCaller(endpoint, token, settings.mcp_timeout_seconds)


_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


def public_mcp_check(payload: Mapping[str, object]) -> dict[str, object]:
    tools = _tool_names(payload.get("tools"))
    missing = _tool_names(payload.get("missing"))
    complete = payload.get("complete") is True
    ok = payload.get("ok") is True and complete and not missing and bool(tools)
    return {"ok": ok, "complete": complete, "tools": tools, "missing": missing}


def _tool_names(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        if isinstance(item, str) and _TOOL_NAME.fullmatch(item) and item not in names:
            names.append(item)
    return names


async def probe_tools() -> dict[str, object]:
    from pydantic import ValidationError

    from platezhok.config import DiagnosticsSettings
    from platezhok.diagnostics.mcp_list import REQUIRED_MCP_TOOLS, list_remote_tools

    try:
        configured = DiagnosticsSettings()
    except ValidationError:
        raise OrderError("mcp_unavailable") from None
    if configured.app_mode == "demo":
        raise OrderError("demo_mode")
    token = configured.mcp_token.get_secret_value().strip()
    if not token:
        raise OrderError("mcp_unavailable")
    try:
        endpoint = configured.mcp_endpoint()
    except ValueError:
        raise OrderError("mcp_unavailable") from None
    try:
        tools, complete, _warnings = await list_remote_tools(
            endpoint,
            token,
            configured.mcp_timeout_seconds,
        )
    except Exception as exc:
        if _is_timeout(exc):
            raise OrderError("mcp_timeout") from None
        raise OrderError("mcp_unavailable") from None
    names = sorted({tool.name for tool in tools if _TOOL_NAME.fullmatch(tool.name)})
    missing = sorted(REQUIRED_MCP_TOOLS - set(names))
    return public_mcp_check(
        {"ok": complete and not missing, "complete": complete, "tools": names, "missing": missing}
    )


@asynccontextmanager
async def default_reader() -> AsyncIterator[McpPaymentReader]:
    yield McpPaymentReader(_live_caller())


@asynccontextmanager
async def default_refund_writer() -> AsyncIterator[McpRefundWriter]:
    yield McpRefundWriter(_live_caller())


@asynccontextmanager
async def default_payment_writer() -> AsyncIterator[McpPaymentWriter]:
    yield McpPaymentWriter(_live_caller())


@contextmanager
def _quiet_network() -> Iterator[None]:
    previous: list[tuple[logging.Logger, int]] = []
    for name in ("httpx", "httpx2", "httpcore", "mcp"):
        logger = logging.getLogger(name)
        previous.append((logger, logger.level))
        logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        for logger, level in previous:
            logger.setLevel(level)

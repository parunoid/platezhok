import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

REQUIRED_MCP_TOOLS = frozenset(
    {
        "create_invoice",
        "create_payment",
        "create_refund",
        "get_invoice",
        "get_payment",
        "get_payments_list",
        "get_receipts",
        "get_refund",
        "get_refunds_list",
    }
)
_SCHEMA_DROP = {"$schema", "default", "example", "examples"}
_MAX_PAGES = 8


@dataclass(frozen=True)
class ListedTool:
    name: str
    description: str | None
    input_schema: dict[str, Any] | None
    output_schema: dict[str, Any] | None


def safe_schema(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if key in _SCHEMA_DROP or key.lower() in {
                "authorization",
                "token",
                "api_key",
                "secret",
            }:
                continue
            cleaned[str(key)] = safe_schema(item)
        return cleaned
    if isinstance(value, list):
        return [safe_schema(item) for item in value]
    if isinstance(value, str):
        if "bearer " in value.lower():
            return "[redacted]"
        return value[:2000]
    if isinstance(value, int | float | bool) or value is None:
        return value
    return value.__class__.__name__


def public_tool(tool: ListedTool) -> dict[str, Any]:
    description = tool.description.strip() if isinstance(tool.description, str) else ""
    payload: dict[str, Any] = {
        "name": tool.name,
        "input_schema": safe_schema(tool.input_schema) if tool.input_schema is not None else None,
    }
    if description:
        payload["description"] = safe_schema(description)[:500]
    if tool.output_schema is not None:
        payload["output_schema"] = safe_schema(tool.output_schema)
    return payload


def assemble_mcp_payload(
    tools: Sequence[ListedTool],
    *,
    complete: bool,
    warnings: Sequence[str],
) -> dict[str, Any]:
    public = [public_tool(tool) for tool in sorted(tools, key=lambda item: item.name)]
    payload: dict[str, Any] = {
        "ok": False,
        "complete": complete,
        "tools": public,
    }
    if warnings:
        payload["sdk_warnings"] = [warning[:300] for warning in warnings]
    if not complete:
        payload["error"] = "tools_list_incomplete"
        return payload
    found = {tool.name for tool in tools}
    missing = sorted(REQUIRED_MCP_TOOLS - found)
    if missing:
        payload["error"] = "required_tools_missing"
        payload["missing"] = missing
        return payload
    payload["ok"] = True
    return payload


def _as_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    if dump is None:
        return None
    dumped = dump(mode="json")
    if isinstance(dumped, dict):
        return dumped
    return None


def listed_from_sdk(tool: Any) -> ListedTool:
    description = getattr(tool, "description", None)
    return ListedTool(
        name=str(tool.name),
        description=description if isinstance(description, str) else None,
        input_schema=_as_dict(getattr(tool, "input_schema", None)),
        output_schema=_as_dict(getattr(tool, "output_schema", None)),
    )


def _retryable(exc: BaseException, kinds: tuple[type[BaseException], ...]) -> bool:
    if isinstance(exc, BaseExceptionGroup):
        return bool(exc.exceptions) and all(_retryable(item, kinds) for item in exc.exceptions)
    return isinstance(exc, kinds)


async def list_remote_tools(
    endpoint: str,
    token: str,
    timeout_seconds: float,
) -> tuple[list[ListedTool], bool, list[str]]:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import Implementation, PaginatedRequestParams

    retryable_kinds = (httpx2.TimeoutException, httpx2.ConnectError, TimeoutError)
    last_error: BaseException | None = None
    for attempt in range(2):
        try:
            return await _list_once(
                endpoint,
                token,
                timeout_seconds,
                httpx2,
                ClientSession,
                streamable_http_client,
                Implementation,
                PaginatedRequestParams,
            )
        except Exception as exc:
            if attempt == 0 and _retryable(exc, retryable_kinds):
                last_error = exc
                continue
            raise
    raise RuntimeError("tools/list was not attempted") if last_error is None else last_error


async def _list_once(
    endpoint: str,
    token: str,
    timeout_seconds: float,
    httpx2: Any,
    client_session: Any,
    streamable_http_client: Any,
    implementation: Any,
    paginated_request_params: Any,
) -> tuple[list[ListedTool], bool, list[str]]:
    timeout = httpx2.Timeout(connect=10.0, read=timeout_seconds, write=10.0, pool=10.0)
    capture = _WarningCapture()
    mcp_logger = logging.getLogger("mcp")
    previous_level = mcp_logger.level
    previous_propagate = mcp_logger.propagate
    mcp_logger.setLevel(logging.WARNING)
    mcp_logger.propagate = False
    mcp_logger.addHandler(capture)
    for name in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.ERROR)
    try:
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        ) as http_client:
            async with streamable_http_client(endpoint, http_client=http_client) as (
                read_stream,
                write_stream,
            ):
                async with client_session(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=timeout_seconds,
                    client_info=implementation(name="platezhok", version="0.1.0"),
                ) as session:
                    await session.initialize()
                    tools, complete = await _collect_pages(session, paginated_request_params)
                    return tools, complete, list(capture.messages)
    finally:
        mcp_logger.removeHandler(capture)
        mcp_logger.setLevel(previous_level)
        mcp_logger.propagate = previous_propagate


async def _collect_pages(
    session: Any,
    paginated_request_params: Any,
) -> tuple[list[ListedTool], bool]:
    collected: list[ListedTool] = []
    cursor: str | None = None
    for _ in range(_MAX_PAGES):
        params = paginated_request_params(cursor=cursor) if cursor else None
        result = await session.list_tools(params=params)
        collected.extend(listed_from_sdk(tool) for tool in result.tools)
        next_cursor = getattr(result, "next_cursor", None)
        cursor = next_cursor if isinstance(next_cursor, str) and next_cursor else None
        if cursor is None:
            return collected, True
    return collected, False


class _WarningCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if "dropping tool" in message:
            self.messages.append(message[:300])

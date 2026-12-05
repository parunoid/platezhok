import json
import time
from collections.abc import Callable
from typing import Any

PROBE_FUNCTION = "probe_marker"
PROBE_NONCE = "stage01"
PROBE_MARKER = "platezhok-ready"
_MAX_ARGUMENTS = 1000


def probe_marker(nonce: str) -> dict[str, object]:
    if nonce != PROBE_NONCE:
        return {"ok": False}
    return {"ok": True, "marker": PROBE_MARKER}


def tool_spec() -> dict[str, object]:
    return {
        "type": "function",
        "name": PROBE_FUNCTION,
        "description": (
            "Return a fixed diagnostic marker for a known nonce. "
            "This function does not read or change payments."
        ),
        "parameters": {
            "type": "object",
            "properties": {"nonce": {"type": "string"}},
            "required": ["nonce"],
            "additionalProperties": False,
        },
    }


def _argument_text(arguments: Any) -> str | None:
    if isinstance(arguments, str):
        return arguments
    if isinstance(arguments, dict):
        return json.dumps(arguments)
    return None


def execute_probe(arguments: str) -> tuple[dict[str, object] | None, str | None]:
    if len(arguments) > _MAX_ARGUMENTS:
        return None, "llm_invalid_arguments"
    try:
        payload = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return None, "llm_invalid_arguments"
    if not isinstance(payload, dict):
        return None, "llm_invalid_arguments"
    nonce = payload.get("nonce")
    if not isinstance(nonce, str):
        return None, "llm_invalid_arguments"
    return probe_marker(nonce), None


def _calls(response: Any) -> list[Any]:
    output = getattr(response, "output", None) or []
    return [item for item in output if getattr(item, "type", None) == "function_call"]


def _tool_choice_rejected(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return False
    return "tool_choice" in str(exc).lower()


def run_probe_dialogue(
    create_response: Callable[..., Any],
    *,
    max_output_tokens: int,
) -> dict[str, Any]:
    tools = [tool_spec()]
    first_kwargs: dict[str, Any] = {
        "tools": tools,
        "tool_choice": {"type": "function", "name": PROBE_FUNCTION},
        "max_output_tokens": max_output_tokens,
        "input": ("Вызови функцию probe_marker с nonce stage01. Другие функции не вызывай."),
    }
    try:
        first = create_response(**first_kwargs)
    except Exception as exc:
        if not _tool_choice_rejected(exc):
            raise
        first_kwargs.pop("tool_choice")
        first = create_response(**first_kwargs)
    calls = _calls(first)
    if not calls:
        return {"ok": False, "error": "llm_function_not_called"}
    if len(calls) != 1 or getattr(calls[0], "name", None) != PROBE_FUNCTION:
        return {"ok": False, "error": "llm_unexpected_function"}
    call = calls[0]
    call_id = getattr(call, "call_id", None)
    argument_text = _argument_text(getattr(call, "arguments", None))
    response_id = getattr(first, "id", None)
    if (
        not isinstance(call_id, str)
        or not call_id
        or argument_text is None
        or not isinstance(response_id, str)
        or not response_id
    ):
        return {"ok": False, "error": "llm_invalid_arguments"}
    result, error = execute_probe(argument_text)
    if error is not None or result is None:
        return {"ok": False, "error": error or "llm_invalid_arguments"}
    if result.get("ok") is not True:
        return {"ok": False, "error": "llm_probe_rejected"}
    second = create_response(
        tools=tools,
        max_output_tokens=max_output_tokens,
        previous_response_id=response_id,
        instructions="Повтори marker из результата функции дословно.",
        input=[
            {
                "type": "function_call_output",
                "call_id": call_id,
                "output": json.dumps(result, ensure_ascii=False),
            }
        ],
    )
    if _calls(second):
        return {"ok": False, "error": "llm_unexpected_function"}
    interpretation = str(getattr(second, "output_text", "") or "").strip()
    marker_seen = PROBE_MARKER in interpretation
    payload: dict[str, Any] = {
        "ok": marker_seen,
        "function": PROBE_FUNCTION,
        "marker_seen": marker_seen,
        "interpretation": interpretation[:300],
    }
    if not marker_seen:
        payload["error"] = "llm_marker_missing"
    return payload


def openai_create(
    model: str,
    api_key: str,
    base_url: str,
    project: str,
    timeout_seconds: float,
) -> Callable[..., Any]:
    from openai import OpenAI

    client_kwargs: dict[str, Any] = {
        "api_key": api_key,
        "base_url": base_url,
        "timeout": timeout_seconds,
        "max_retries": 0,
    }
    if project:
        client_kwargs["project"] = project
    client = OpenAI(**client_kwargs)
    deadline = time.monotonic() + timeout_seconds

    def create(**kwargs: Any) -> Any:
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            raise TimeoutError("llm deadline exceeded")
        kwargs["model"] = model
        kwargs["timeout"] = remaining
        return client.responses.create(**kwargs)

    return create

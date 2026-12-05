import json
import time
from typing import Any

from platezhok.application.llm import LLMProvider, ModelCall, ModelTurn, ProviderError, ToolOutput


class StudioProvider:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        project: str,
        model: str,
        timeout_seconds: float,
    ) -> None:
        from openai import AsyncOpenAI

        kwargs: dict[str, Any] = {
            "api_key": api_key,
            "base_url": base_url,
            "timeout": timeout_seconds,
            "max_retries": 0,
        }
        if project:
            kwargs["project"] = project
        self._client = AsyncOpenAI(**kwargs)
        self._model = model

    async def respond(
        self,
        *,
        instructions: str,
        tools: list[dict[str, object]],
        user_message: str | None,
        prior_response_id: str | None,
        tool_outputs: tuple[ToolOutput, ...],
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> ModelTurn:
        payload: dict[str, Any] = {
            "model": self._model,
            "instructions": instructions,
            "tools": tools,
            "max_output_tokens": max_output_tokens,
            "timeout": timeout_seconds,
        }
        if prior_response_id and tool_outputs:
            payload["previous_response_id"] = prior_response_id
            payload["input"] = [
                {
                    "type": "function_call_output",
                    "call_id": item.call_id,
                    "output": item.output,
                }
                for item in tool_outputs
            ]
        else:
            payload["input"] = user_message or ""
        started = time.perf_counter()
        try:
            response = await self._client.responses.create(**payload)
        except TimeoutError:
            raise
        except Exception as exc:
            if "timeout" in type(exc).__name__.lower():
                raise TimeoutError from None
            raise ProviderError(_provider_code(exc)) from None
        latency = max(0, min(2_000_000_000, int((time.perf_counter() - started) * 1000)))
        response_id = getattr(response, "id", "")
        return ModelTurn(
            response_id if isinstance(response_id, str) else "",
            _calls(getattr(response, "output", None)),
            latency,
        )


def _provider_code(exc: Exception) -> str:
    code = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        code = f"{code}:{status}"
    if len(code) > 64 or not code.replace("_", "").replace(":", "").isalnum():
        return "provider_error"
    return code


def _calls(output: object) -> tuple[ModelCall, ...]:
    if not isinstance(output, list):
        return ()
    calls: list[ModelCall] = []
    for item in output:
        if getattr(item, "type", None) != "function_call":
            continue
        call_id = getattr(item, "call_id", None)
        name = getattr(item, "name", None)
        arguments = getattr(item, "arguments", None)
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        valid = isinstance(call_id, str) and isinstance(name, str) and isinstance(arguments, str)
        if not valid:
            continue
        if not call_id or not name:
            continue
        calls.append(ModelCall(call_id, name, arguments))
    return tuple(calls)


async def investigate_with_studio(
    order: Any,
    policy: Any,
    message: str,
) -> Any:
    from platezhok.application.agent import investigate
    from platezhok.config import DiagnosticsSettings
    from platezhok.infrastructure.mcp_gateway import McpPaymentReader, SdkToolCaller

    settings = DiagnosticsSettings()
    token = settings.mcp_token.get_secret_value().strip()
    key = settings.llm_api_key.get_secret_value().strip()
    if (
        settings.app_mode == "demo"
        or not token
        or not key
        or not settings.llm_model.strip()
        or not settings.llm_base_url.strip()
    ):
        raise ProviderError()
    try:
        endpoint = settings.mcp_endpoint()
        base_url = settings.llm_endpoint()
    except ValueError:
        raise ProviderError() from None
    provider: LLMProvider = StudioProvider(
        api_key=key,
        base_url=base_url,
        project=settings.llm_project.strip(),
        model=settings.llm_model.strip(),
        timeout_seconds=settings.llm_timeout_seconds,
    )
    reader = McpPaymentReader(
        SdkToolCaller(endpoint, token, settings.mcp_timeout_seconds),
    )
    return await investigate(
        provider,
        reader,
        order=order,
        policy=policy,
        message=message,
        max_output_tokens=settings.llm_max_output_tokens,
    )

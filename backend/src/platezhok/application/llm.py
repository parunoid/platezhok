from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ModelCall:
    call_id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ToolOutput:
    call_id: str
    output: str


@dataclass(frozen=True)
class ModelTurn:
    response_id: str
    calls: tuple[ModelCall, ...]
    latency_ms: int


class ProviderError(Exception):
    def __init__(self, code: str = "provider_error") -> None:
        super().__init__(code)
        self.code = code


class LLMProvider(Protocol):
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
    ) -> ModelTurn: ...

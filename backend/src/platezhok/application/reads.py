from dataclasses import dataclass

from platezhok.domain.settlement import PaymentFact, RefundFact


@dataclass(frozen=True)
class ToolReply:
    is_error: bool
    structured: object
    text: str | None
    latency_ms: int


@dataclass(frozen=True)
class ToolEvidence:
    tool: str
    latency_ms: int
    subject: str
    ok: bool
    status: str | None
    amount_minor: int | None
    currency: str | None


@dataclass(frozen=True)
class PaymentRead:
    fact: PaymentFact | None
    reason: str | None
    evidence: tuple[ToolEvidence, ...]


@dataclass(frozen=True)
class RefundRead:
    fact: RefundFact | None
    reason: str | None
    evidence: tuple[ToolEvidence, ...]


@dataclass(frozen=True)
class PaymentList:
    facts: tuple[PaymentFact, ...]
    complete: bool
    reason: str | None
    evidence: tuple[ToolEvidence, ...]


@dataclass(frozen=True)
class RefundList:
    facts: tuple[RefundFact, ...]
    complete: bool
    reason: str | None
    evidence: tuple[ToolEvidence, ...]

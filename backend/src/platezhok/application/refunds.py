from dataclasses import dataclass
from typing import Protocol

from platezhok.domain.refunds import refund_arguments


@dataclass(frozen=True)
class RefundCommand:
    payment_id: str
    amount_minor: int
    description: str

    def arguments(self) -> dict[str, object]:
        return refund_arguments(self.payment_id, self.amount_minor, self.description)


@dataclass(frozen=True)
class RefundCreated:
    refund_id: str
    payment_id: str
    status: str
    amount_minor: int
    currency: str
    latency_ms: int


class RefundRejected(Exception):
    def __init__(self, code: str, latency_ms: int) -> None:
        super().__init__(code)
        self.code = code
        self.latency_ms = max(0, latency_ms)


class RefundUnclear(Exception):
    def __init__(self, code: str, latency_ms: int) -> None:
        super().__init__(code)
        self.code = code
        self.latency_ms = max(0, latency_ms)


class RefundWriter(Protocol):
    async def create_refund(self, command: RefundCommand) -> RefundCreated: ...

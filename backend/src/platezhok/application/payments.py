from dataclasses import dataclass
from typing import Protocol

from platezhok.application.reads import PaymentRead
from platezhok.domain.recovery import payment_arguments
from platezhok.domain.settlement import PaymentFact


@dataclass(frozen=True)
class PaymentCommand:
    amount_minor: int
    description: str

    def arguments(self) -> dict[str, object]:
        return payment_arguments(self.amount_minor, self.description)


@dataclass(frozen=True)
class PaymentCreated:
    payment_id: str
    status: str
    amount_minor: int
    currency: str
    latency_ms: int
    confirmation_url: str | None


@dataclass(frozen=True)
class MarkerScan:
    facts: tuple[PaymentFact, ...]
    complete: bool
    reason: str | None


class PaymentRejected(Exception):
    def __init__(self, code: str, latency_ms: int) -> None:
        super().__init__(code)
        self.code = code
        self.latency_ms = max(0, latency_ms)


class PaymentUnclear(Exception):
    def __init__(self, code: str, latency_ms: int) -> None:
        super().__init__(code)
        self.code = code
        self.latency_ms = max(0, latency_ms)


class PaymentCreator(Protocol):
    async def create_payment(self, command: PaymentCommand) -> PaymentCreated: ...


class MarkerReader(Protocol):
    async def get_payment(self, payment_id: str) -> PaymentRead: ...

    async def find_by_marker(self, marker: str) -> MarkerScan: ...

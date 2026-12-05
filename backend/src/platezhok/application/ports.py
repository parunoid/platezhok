from collections.abc import Mapping
from typing import Any, Protocol

from platezhok.application.reads import PaymentList, PaymentRead, RefundList, RefundRead, ToolReply


class DatabaseProbe(Protocol):
    def ping(self) -> bool: ...


class ToolCaller(Protocol):
    async def call(self, name: str, arguments: dict[str, Any]) -> ToolReply: ...


class PaymentReader(Protocol):
    async def get_payment(self, payment_id: str) -> PaymentRead: ...

    async def get_refund(self, refund_id: str) -> RefundRead: ...

    async def list_refunds(self, payment_id: str) -> RefundList: ...

    async def list_payments(self, allowed_ids: frozenset[str]) -> PaymentList: ...


class PaymentWriter(Protocol):
    async def create_payment(self, arguments: Mapping[str, object]) -> None: ...

    async def create_refund(self, arguments: Mapping[str, object]) -> None: ...

    async def create_invoice(self, arguments: Mapping[str, object]) -> None: ...

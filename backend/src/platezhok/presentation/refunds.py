import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy.orm import Session, sessionmaker

from platezhok.application.ports import PaymentReader
from platezhok.application.refunds import RefundWriter
from platezhok.domain.refunds import CARD_NOTICE
from platezhok.infrastructure.execution import RefundGateway, execute_approval

ReaderFactory = Callable[[], AbstractAsyncContextManager[PaymentReader]]
WriterFactory = Callable[[], AbstractAsyncContextManager[RefundWriter]]


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    context_current: bool = False

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("invalid_revision")
        return value


class ProposalCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    case_id: uuid.UUID
    order_id: str
    state: str
    version: int
    payment_id: str | None
    amount_minor: int | None
    currency: str | None
    fingerprint: str | None
    expires_at: datetime | None
    operation_id: uuid.UUID | None
    operation_state: str | None
    refund_id: str | None
    remote_status: str | None
    kind: str = "refund"
    confirmation_url: str | None = None
    paid: bool = False
    notice: str = CARD_NOTICE


async def approve_refund(
    session_factory: sessionmaker[Session],
    readers: ReaderFactory,
    writers: WriterFactory,
    proposal_id: uuid.UUID,
    *,
    profile_id: uuid.UUID,
    actor: str,
    version: int,
    context_current: bool,
    now: datetime,
) -> ProposalCard:
    gateway = RefundGateway(session_factory)
    async with readers() as reader:
        async with writers() as writer:
            payload = await execute_approval(
                gateway,
                reader,
                writer,
                proposal_id,
                profile_id=profile_id,
                actor=actor,
                version=version,
                context_current=context_current,
                now=now,
            )
    return ProposalCard.model_validate(payload)


def proposal_card(
    session_factory: sessionmaker[Session],
    proposal_id: uuid.UUID,
    profile_id: uuid.UUID,
) -> ProposalCard:
    return ProposalCard.model_validate(
        RefundGateway(session_factory).card(proposal_id, profile_id)
    )

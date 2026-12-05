from enum import StrEnum


class OrderStatus(StrEnum):
    UNPAID = "unpaid"
    PAID = "paid"
    CANCELED = "canceled"


class FulfillmentStatus(StrEnum):
    PENDING = "pending"
    FULFILLED = "fulfilled"
    CANCELED = "canceled"


class OrderSource(StrEnum):
    MANUAL = "manual"
    CSV = "csv"
    API = "api"


class SnapshotState(StrEnum):
    CURRENT = "current"
    STALE = "stale"


class CaseState(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    WAITING = "waiting"
    RESOLVED = "resolved"
    ESCALATED = "escalated"


class ProposalState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    STALE = "stale"


class OperationState(StrEnum):
    RESERVED = "reserved"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"

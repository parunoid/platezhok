import re
from decimal import Decimal

_DECIMAL = re.compile(r"^(?:0|[1-9]\d{0,12})(?:\.\d{1,2})?$")
_MINOR_LIMIT = 999_999_999_999


def minor_from_decimal(value: str) -> int:
    text = value.strip()
    if _DECIMAL.fullmatch(text) is None:
        raise ValueError("invalid_amount")
    whole, _, fraction = text.partition(".")
    minor = int(whole) * 100 + int(fraction.ljust(2, "0") or "0")
    if minor <= 0 or minor > _MINOR_LIMIT:
        raise ValueError("invalid_amount")
    return minor


def minor_from_remote(value: str) -> int:
    text = value.strip()
    if _DECIMAL.fullmatch(text) is None:
        raise ValueError("invalid_amount")
    minor = int((Decimal(text) * 100).to_integral_value())
    if minor <= 0 or minor > _MINOR_LIMIT:
        raise ValueError("invalid_amount")
    return minor


def require_minor(value: object) -> int:
    if type(value) is not int:
        raise ValueError("invalid_amount")
    if value <= 0 or value > _MINOR_LIMIT:
        raise ValueError("invalid_amount")
    return value

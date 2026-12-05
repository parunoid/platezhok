import hashlib
import secrets

from argon2 import PasswordHasher
from argon2 import Type as ArgonType
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=ArgonType.ID,
)
_DUMMY = _HASHER.hash("not-a-real-operator-password")


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify_password(stored: str, presented: str) -> bool:
    try:
        return bool(_HASHER.verify(stored, presented))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def burn_password_check(presented: str) -> None:
    verify_password(_DUMMY, presented)


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)

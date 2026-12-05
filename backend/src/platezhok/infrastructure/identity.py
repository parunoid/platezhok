import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from platezhok.config import AccessSettings
from platezhok.domain.errors import OrderError
from platezhok.domain.orders import parse_profile_config
from platezhok.infrastructure.models import AuditEvent, OperatorSession, Profile, Shop, User
from platezhok.infrastructure.passwords import (
    burn_password_check,
    hash_password,
    hash_token,
    new_token,
    verify_password,
)

_SESSION_TTL = timedelta(hours=12)


def bootstrap(session: Session, settings: AccessSettings, now: datetime | None = None) -> None:
    username = settings.operator_username.strip()
    password = settings.operator_password.get_secret_value()
    if not username or not password:
        return
    moment = now or datetime.now(UTC)
    try:
        specs = parse_profile_config(settings.integration_profiles)
    except ValueError as exc:
        raise OrderError("invalid_configuration") from exc
    shop = session.scalar(select(Shop).order_by(Shop.created_at).limit(1))
    if shop is None:
        shop = Shop(
            name=settings.shop_name,
            slug=settings.shop_slug,
            currency=settings.shop_currency,
            refund_max_minor=None,
            refund_requires_current_snapshot=True,
            created_at=moment,
        )
        session.add(shop)
        session.flush()
    user = session.scalar(select(User).where(User.shop_id == shop.id))
    if user is None:
        user = User(
            shop_id=shop.id,
            username=username,
            password_hash=hash_password(password),
            role="owner",
            created_at=moment,
        )
        session.add(user)
        session.flush()
    elif user.username != username or not verify_password(user.password_hash, password):
        user.username = username
        user.password_hash = hash_password(password)
        session.execute(delete(OperatorSession).where(OperatorSession.user_id == user.id))
    for spec in specs:
        digest = hash_token(spec.key)
        profile = session.scalar(
            select(Profile).where(Profile.shop_id == shop.id, Profile.code == spec.code)
        )
        if profile is None:
            session.add(
                Profile(
                    shop_id=shop.id,
                    code=spec.code,
                    name=spec.name,
                    integration_key_hash=digest,
                    created_at=moment,
                )
            )
        else:
            profile.name = spec.name
            profile.integration_key_hash = digest
    session.flush()


def open_session(session: Session, username: str, password: str, now: datetime) -> tuple[str, str]:
    user = session.scalar(select(User).where(User.username == username))
    if user is None:
        burn_password_check(password)
        raise OrderError("invalid_credentials")
    if not verify_password(user.password_hash, password):
        raise OrderError("invalid_credentials")
    token = new_token()
    csrf = new_token()
    session.add(
        OperatorSession(
            user_id=user.id,
            token_hash=hash_token(token),
            csrf_hash=hash_token(csrf),
            active_profile_id=None,
            expires_at=now + _SESSION_TTL,
            created_at=now,
        )
    )
    session.flush()
    return token, csrf


def close_session(session: Session, token: str) -> None:
    if token:
        session.execute(
            delete(OperatorSession).where(OperatorSession.token_hash == hash_token(token))
        )


def current_operator(session: Session, token: str, now: datetime) -> tuple[User, OperatorSession]:
    if not token:
        raise OrderError("invalid_credentials")
    record = session.scalar(
        select(OperatorSession).where(OperatorSession.token_hash == hash_token(token))
    )
    if record is None or record.expires_at <= now:
        raise OrderError("invalid_credentials")
    user = session.get(User, record.user_id)
    if user is None:
        raise OrderError("invalid_credentials")
    return user, record


def check_csrf(record: OperatorSession, presented: str) -> None:
    if not presented or len(presented) > 256:
        raise OrderError("csrf_rejected")
    if not secrets_compare(hash_token(presented), record.csrf_hash):
        raise OrderError("csrf_rejected")


def secrets_compare(left: str, right: str) -> bool:
    if len(left) != len(right):
        return False
    return secrets.compare_digest(left, right)


def profiles_for(session: Session, user: User) -> list[Profile]:
    return list(
        session.scalars(
            select(Profile).where(Profile.shop_id == user.shop_id).order_by(Profile.code)
        ).all()
    )


def select_profile(
    session: Session, user: User, record: OperatorSession, profile_id: uuid.UUID
) -> Profile:
    profile = session.get(Profile, profile_id)
    if profile is None or profile.shop_id != user.shop_id:
        raise OrderError("profile_scope")
    record.active_profile_id = profile.id
    session.flush()
    return profile


def require_profile(
    session: Session, record: OperatorSession, requested: uuid.UUID | None
) -> Profile:
    if record.active_profile_id is None:
        raise OrderError("profile_required")
    if requested is not None and requested != record.active_profile_id:
        raise OrderError("profile_scope")
    profile = session.get(Profile, record.active_profile_id)
    if profile is None:
        raise OrderError("profile_required")
    return profile


def profile_for_key(session: Session, key: str) -> Profile:
    if not key or len(key) > 256:
        raise OrderError("invalid_credentials")
    profile = session.scalar(select(Profile).where(Profile.integration_key_hash == hash_token(key)))
    if profile is None:
        raise OrderError("invalid_credentials")
    return profile


def add_audit(
    session: Session,
    shop_id: uuid.UUID,
    actor: str,
    action: str,
    profile_id: uuid.UUID | None,
    subject: str | None,
    now: datetime,
) -> None:
    session.add(
        AuditEvent(
            shop_id=shop_id,
            actor=actor[:64],
            action=action[:64],
            profile_id=profile_id,
            subject=None if subject is None else subject[:64],
            created_at=now,
        )
    )

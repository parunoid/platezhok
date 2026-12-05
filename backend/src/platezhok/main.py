from platezhok.config import AccessSettings, DatabaseSettings
from platezhok.infrastructure.db import SqlAlchemyProbe, create_session_factory
from platezhok.infrastructure.mcp_gateway import default_payment_writer, default_reader
from platezhok.presentation.app import create_app

_engine, _session_factory = create_session_factory(DatabaseSettings().sqlalchemy_url())
app = create_app(
    SqlAlchemyProbe(_session_factory),
    _engine,
    session_factory=_session_factory,
    access_settings=AccessSettings(),
    refund_readers=default_reader,
    payment_writers=default_payment_writer,
)

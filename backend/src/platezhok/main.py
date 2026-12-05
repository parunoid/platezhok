from platezhok.config import DatabaseSettings
from platezhok.infrastructure.db import SqlAlchemyProbe, create_session_factory
from platezhok.presentation.app import create_app

_engine, _session_factory = create_session_factory(DatabaseSettings().sqlalchemy_url())
app = create_app(SqlAlchemyProbe(_session_factory), _engine)

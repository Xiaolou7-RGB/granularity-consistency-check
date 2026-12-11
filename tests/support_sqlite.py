"""SQLite test engine used where the suite must run without a MySQL server.

The production engine is MySQL-only (``app.storage.db.engine_for``); this helper
only re-creates the same SQLAlchemy models in a throw-away SQLite database and
registers the handful of MySQL functions the task runner calls. It is test
infrastructure, never imported by application code.
"""
from pathlib import Path

from sqlalchemy import create_engine, event

from app.storage.models import Base


def sqlite_engine(path):
    """Create a file-backed SQLite engine with the app schema and MySQL shims."""
    path = Path(path)
    engine = create_engine(f'sqlite:///{path.as_posix()}')

    @event.listens_for(engine, 'connect')
    def _register_functions(dbapi_connection, _record):
        # Lock functions and VERSION() are MySQL built-ins used by jobs.run /
        # jobs.recover / app.main.health.
        dbapi_connection.create_function('GET_LOCK', 2, lambda name, timeout: 1)
        dbapi_connection.create_function('RELEASE_LOCK', 1, lambda name: 1)
        dbapi_connection.create_function('IS_USED_LOCK', 1, lambda name: None)
        dbapi_connection.create_function('VERSION', 0, lambda: '8.4.0-sqlite')

    Base.metadata.create_all(engine)
    return engine

"""Synthetic crash injector for the recovery acceptance.

By default it uses the configured MySQL test database (the historical acceptance
path). When ``DSH_TEST_SQLITE`` is set the same run loop is exercised against a
throw-away SQLite file, so the recovery test also runs on machines without a
MySQL server.
"""
import sys, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import event
from app.storage.db import engine_for
from app.config import settings
from app.services.jobs import run

sqlite_path = os.environ.get('DSH_TEST_SQLITE')
if sqlite_path:
    from tests.support_sqlite import sqlite_engine
    data_dir = os.environ.get('DSH_TEST_DATA_DIR')
    if data_dir:
        settings.data_dir = Path(data_dir)
    engine = sqlite_engine(sqlite_path)
else:
    engine = engine_for(settings.test_database_url)
batches = 0
@event.listens_for(engine, 'after_cursor_execute')
def crash_after_second_batch(conn, cursor, statement, parameters, context, executemany):
    global batches
    if statement.startswith('INSERT INTO intervals'):
        batches += 1
        if batches == 2:
            os._exit(87)
run(engine, sys.argv[1])
raise SystemExit('Expected crash point was not reached')

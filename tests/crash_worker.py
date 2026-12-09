"""Synthetic crash injector for the independent MySQL recovery acceptance."""
import sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import event
from app.storage.db import engine_for
from app.config import settings
from app.services.jobs import run
engine=engine_for(settings.test_database_url)
batches=0
@event.listens_for(engine,'after_cursor_execute')
def crash_after_second_batch(conn,cursor,statement,parameters,context,executemany):
    global batches
    if statement.startswith('INSERT INTO intervals'):
        batches+=1
        if batches==2:os._exit(87)
run(engine,sys.argv[1])
raise SystemExit('Expected crash point was not reached')

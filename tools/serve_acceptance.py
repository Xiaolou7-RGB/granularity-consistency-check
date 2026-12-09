"""Serve the isolated acceptance database for local browser verification."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.storage.db import engine_for
from sqlalchemy.engine import make_url
import app.main as main
import uvicorn
assert make_url(settings.database_url).database!=make_url(settings.test_database_url).database
main.engine_for=lambda:engine_for(settings.test_database_url)
if __name__=='__main__':uvicorn.run(main.app,host='127.0.0.1',port=8001)

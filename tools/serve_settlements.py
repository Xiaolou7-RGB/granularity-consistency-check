"""Local five-step acceptance UI using only the independent test database."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy.engine import make_url
from app.config import settings
from app.storage.db import engine_for
import app.main as main
import uvicorn

assert settings.test_database_url and make_url(settings.database_url).database != make_url(settings.test_database_url).database
settings.data_dir=Path('.artifacts/five-step-acceptance').resolve()
settings.data_dir.mkdir(parents=True,exist_ok=True)
main.engine_for=lambda:engine_for(settings.test_database_url)
if __name__=='__main__':uvicorn.run(main.app,host='127.0.0.1',port=8002)

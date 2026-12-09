from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from app.config import settings

def engine_for(url=None):
    url = url or settings.database_url
    if not url: raise RuntimeError('DATABASE_URL 未配置，请参照 .env.example')
    if make_url(url).get_backend_name() != 'mysql': raise ValueError('Only MySQL is supported; no storage fallback')
    return create_engine(url, pool_pre_ping=True, connect_args={'connect_timeout': 5})

def ping():
    engine = engine_for()
    try:
        with engine.connect() as conn:
            return conn.scalar(text('SELECT VERSION()'))
    finally: engine.dispose()

from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from app.rules.catalog import load
from app.storage.db import engine_for
from app.services.jobs import recover

@asynccontextmanager
async def lifespan(app):
    app.state.engine = engine_for()
    with app.state.engine.connect() as conn:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        head = ScriptDirectory.from_config(Config(str(Path(__file__).resolve().parents[1] / 'alembic.ini'))).get_current_head()
        if conn.scalar(text('SELECT version_num FROM alembic_version')) != head:
            raise RuntimeError('数据库未迁移至 head')
    recover(app.state.engine)
    from app.services.settlements import recover as recover_settlements
    recover_settlements(app.state.engine)
    yield
    app.state.engine.dispose()

app = FastAPI(title='结算结果核对', lifespan=lifespan)
STATIC_DIR=Path(__file__).with_name('static')
app.mount('/static',StaticFiles(directory=STATIC_DIR),name='static')
from app.api import RULE_DOWNLOAD, RULE_DOWNLOAD_SHEET, router
app.include_router(router)
from app.settlement_api import router as settlement_router
from app.services.settlements import Conflict
from fastapi.responses import JSONResponse
app.include_router(settlement_router)

@app.exception_handler(Conflict)
async def settlement_conflict(request, exc):
    return JSONResponse(status_code=409, content={'detail':str(exc)})

@app.get('/health')
def health():
    with app.state.engine.connect() as conn:
        version = conn.scalar(text('SELECT VERSION()'))
    return {'status': 'ok', 'database': 'mysql', 'version': version, 'rule_count': len(load()['rules'])}

@app.get('/api/rules')
def rules(): return load()

templates=Jinja2Templates(directory=Path(__file__).with_name('templates'))
@app.get('/', response_class=HTMLResponse)
def home(request:Request):
    return render_page(request, 'settlement.html')

@app.get('/legacy', response_class=HTMLResponse)
def legacy(request:Request):
    return render_page(request, 'index.html')

def render_page(request, name):
    versions={p.name:sha256(p.read_bytes()).hexdigest()[:12] for p in STATIC_DIR.iterdir() if p.suffix in ('.css','.js')}
    rule_version = sha256(RULE_DOWNLOAD.read_bytes()).hexdigest()[:16]
    return templates.TemplateResponse(request=request,name=name,context={'asset_versions':versions,'rule_file':RULE_DOWNLOAD.name,'rule_sheet':RULE_DOWNLOAD_SHEET,'rule_download_version':rule_version},headers={'Cache-Control':'no-cache'})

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
        if conn.scalar(text('SELECT version_num FROM alembic_version')) != '0002':
            raise RuntimeError('数据库未迁移至 head')
    recover(app.state.engine)
    yield
    app.state.engine.dispose()

app = FastAPI(title='结算结果核对', lifespan=lifespan)
STATIC_DIR=Path(__file__).with_name('static')
app.mount('/static',StaticFiles(directory=STATIC_DIR),name='static')
from app.api import RULE_DOWNLOAD, RULE_DOWNLOAD_SHEET, router
app.include_router(router)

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
    versions={name:sha256((STATIC_DIR/name).read_bytes()).hexdigest()[:12] for name in ('workbench.css','app.js','approvals.js')}
    return templates.TemplateResponse(request=request,name='index.html',context={'asset_versions':versions,'rule_file':RULE_DOWNLOAD.name,'rule_sheet':RULE_DOWNLOAD_SHEET},headers={'Cache-Control':'no-cache'})

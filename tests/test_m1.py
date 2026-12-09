from contextlib import ExitStack
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from app.api import router
from app.ingest.probe import calendar_slots,quality
from app.ingest.excel import settlement_date
from app.config import settings
from app.storage.db import engine_for

def test_equal_counts_still_find_missing_and_duplicate():
    expected=set(calendar_slots('2026-10'))
    keys={k:[i] for i,k in enumerate(sorted(expected))}
    absent=next(iter(keys)); del keys[absent]
    other=next(iter(keys)); keys[other].append(99999)
    assert sum(map(len,keys.values()))==len(expected)
    actual=quality(keys,expected)
    assert actual['missing']==[absent]
    assert actual['duplicates']==[{'key':list(other),'rows':keys[other]}]

def test_midnight_settlement_day():
    slots=set(calendar_slots('2026-10'))
    assert ('2026-10-31','2026-11-01 00:00:00') in slots
    assert settlement_date('2026-10-31').strftime('%Y-%m')=='2026-10'

def test_replacement_creates_independent_task_and_fingerprints():
    assert make_url(settings.test_database_url).database!=make_url(settings.database_url).database
    paths={'report':Path('..')/'10月最小颗粒度报表（日清电量调整后）.xlsx',
           'load':Path('..')/'负荷侧基础数据导出2026-10-01_2026-10-31.xlsx'}
    engine=engine_for(settings.test_database_url)
    app = FastAPI()
    app.include_router(router)
    app.state.engine = engine

    def create(client, **extra):
        with ExitStack() as stack:
            files = {role:(p.name, stack.enter_context(p.open('rb'))) for role,p in paths.items()}
            response = client.post('/api/tasks', data={'month':'2026-10', **extra}, files=files)
        assert response.status_code == 201, response.text
        return response.json()['task_id']

    with TestClient(app) as client:
        with paths['report'].open('rb') as report:
            mismatch = client.post('/api/tasks', data={'month':'2026-12'}, files={
                'report': (paths['report'].name, report),
                'load': ('负荷.xlsx', b''),
                'settlement': ('月结.xlsx', b''),
            })
        assert mismatch.status_code == 422
        assert 'F 列识别到 2026-10' in mismatch.json()['detail']
        one = create(client)
        two = create(client, adjustment_version='测试版本')
        assert client.get(f'/api/tasks/{one}').json()['adjustment_version'] == ''
        assert client.get(f'/api/tasks/{two}').json()['adjustment_version'] == '测试版本'
    assert one!=two
    assert (settings.data_dir/one/'report.xlsx').read_bytes()==(settings.data_dir/two/'report.xlsx').read_bytes()
    engine.dispose()

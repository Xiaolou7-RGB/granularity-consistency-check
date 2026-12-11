from contextlib import ExitStack

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook
from openpyxl.utils import column_index_from_string

from app.api import router
from app.config import settings
from app.ingest.excel import settlement_date
from app.ingest.probe import calendar_slots, quality
from app.rules.catalog import load
from tests.support_sqlite import sqlite_engine


def synthetic_report(path, month='2026-10', code='00001', name='测试主体'):
    book = Workbook()
    sheet = book.active
    sheet.title = 'sheet1'
    rules = load()['rules']
    sheet.append([rule['name'] for rule in rules])
    data = [0] * len(rules)
    for column, value in {'A': 1, 'B': code, 'C': name, 'D': '售电公司',
                          'E': '普通', 'F': month}.items():
        data[column_index_from_string(column) - 1] = value
    sheet.append(data)
    book.save(path)
    book.close()
    return path


def synthetic_load(path):
    book = Workbook()
    sheet = book.active
    sheet.title = '汇总'
    headers = {'A': '主体名称', 'B': '主体编码', 'C': '类型', 'D': '日期', 'E': '时间',
               'Y': '日前电量', 'Z': '日前电价', 'AA': '实时电量', 'AB': '实时电价',
               'AR': '日前市场', 'AS': '实时市场'}
    width = column_index_from_string('AT')
    row = [''] * width
    for column, value in headers.items():
        row[column_index_from_string(column) - 1] = value
    sheet.append(row)
    book.save(path)
    book.close()
    return path


def test_equal_counts_still_find_missing_and_duplicate():
    expected = set(calendar_slots('2026-10'))
    keys = {k: [i] for i, k in enumerate(sorted(expected))}
    absent = next(iter(keys))
    del keys[absent]
    other = next(iter(keys))
    keys[other].append(99999)
    assert sum(map(len, keys.values())) == len(expected)
    actual = quality(keys, expected)
    assert actual['missing'] == [absent]
    assert actual['duplicates'] == [{'key': list(other), 'rows': keys[other]}]


def test_midnight_settlement_day():
    slots = set(calendar_slots('2026-10'))
    assert ('2026-10-31', '2026-11-01 00:00:00') in slots
    assert settlement_date('2026-10-31').strftime('%Y-%m') == '2026-10'


def test_replacement_creates_independent_task_and_fingerprints(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    paths = {
        'report': synthetic_report(tmp_path / '待核报表.xlsx'),
        'load': synthetic_load(tmp_path / '负荷明细.xlsx'),
    }
    engine = sqlite_engine(tmp_path / 'tasks.sqlite')
    app = FastAPI()
    app.include_router(router)
    app.state.engine = engine

    def create(client, **extra):
        with ExitStack() as stack:
            files = {role: (p.name, stack.enter_context(p.open('rb'))) for role, p in paths.items()}
            response = client.post('/api/tasks', data={'month': '2026-10', **extra}, files=files)
        assert response.status_code == 201, response.text
        return response.json()['task_id']

    with TestClient(app) as client:
        with paths['report'].open('rb') as report:
            mismatch = client.post('/api/tasks', data={'month': '2026-12'}, files={
                'report': (paths['report'].name, report),
                'load': ('负荷.xlsx', b''),
            })
        assert mismatch.status_code == 422
        assert 'F 列识别到 2026-10' in mismatch.json()['detail']
        one = create(client)
        two = create(client, adjustment_version='测试版本')
        assert client.get(f'/api/tasks/{one}').json()['adjustment_version'] == ''
        assert client.get(f'/api/tasks/{two}').json()['adjustment_version'] == '测试版本'
        files = client.get(f'/api/tasks/{one}').json()['files']
        assert {item['name'] for item in files} == {p.name for p in paths.values()}
    assert one != two
    assert (settings.data_dir / one / 'report.xlsx').read_bytes() == (
        settings.data_dir / two / 'report.xlsx').read_bytes()
    # 每个任务目录独立，规则快照随任务保存。
    assert (settings.data_dir / one / 'rules.json').is_file()
    assert (settings.data_dir / one / 'rules.json').read_bytes() == (
        settings.data_dir / two / 'rules.json').read_bytes()
    engine.dispose()

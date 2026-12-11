import os
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook
from openpyxl.utils import column_index_from_string
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.ingest.probe import probe
from app.rules.catalog import load
from app.services.jobs import create_task, recover, run
from app.storage.models import Interval, Result, Task
from tests.support_sqlite import sqlite_engine

MONTH = '2026-02'
SUBJECT = '00001'


def write_report(path):
    book = Workbook()
    sheet = book.active
    sheet.title = 'sheet1'
    rules = load()['rules']
    sheet.append([rule['name'] for rule in rules])
    data = [0] * len(rules)
    for column, value in {'A': 1, 'B': SUBJECT, 'C': '测试主体', 'D': '售电公司',
                          'F': f'{MONTH}-01', 'H': 1344, 'I': 1344, 'N': 1344, 'O': 1344}.items():
        data[column_index_from_string(column) - 1] = value
    sheet.append(data)
    book.save(path)
    book.close()
    return path


def write_load(path):
    book = Workbook()
    sheet = book.active
    sheet.title = '汇总'
    headers = {'A': '主体名称', 'B': '主体编码', 'C': '类型', 'D': '日期', 'E': '时间',
               'Y': '日前电量', 'Z': '日前电价', 'AA': '实时电量', 'AB': '实时电价',
               'AR': '日前市场', 'AS': '实时市场'}
    width = column_index_from_string('AT')

    def append(values):
        row = [''] * width
        for column, value in values.items():
            row[column_index_from_string(column) - 1] = value
        sheet.append(row)

    append(headers)
    start = datetime.strptime(MONTH, '%Y-%m')
    for day in range(28):
        for slot in range(1, 49):
            append({'A': '测试主体', 'B': SUBJECT, 'C': '售电公司',
                    'D': (start + timedelta(days=day)).date().isoformat(),
                    'E': (start + timedelta(days=day, minutes=slot * 30)).isoformat(sep=' '),
                    'Y': 1, 'Z': 1, 'AA': 1, 'AB': 1, 'AR': 1, 'AS': 0})
    book.save(path)
    book.close()
    return path


def write_settlement(path):
    book = Workbook()
    book.remove(book.active)
    for title in ('基础数据', '逻辑表', '规则月结'):
        sheet = book.create_sheet(title)
        sheet['A1'] = '参数与数据'
        if title == '基础数据':
            sheet.append([1, '测试主体', SUBJECT, '售电公司', f'{MONTH}-01 00:30:00'])
        else:
            for row, value in {2: 1, 3: 344.845, 4: 397.575, 5: 469.816,
                               7: 1.1, 8: 0.9, 9: 1.05}.items():
                sheet[f'C{row}'] = '参数'
                sheet[f'D{row}'] = value
    book.save(path)
    book.close()
    return path


def test_interrupted_task_retries_from_snapshot_without_duplicate_rows(tmp_path, monkeypatch):
    report = write_report(tmp_path / '报表.xlsx')
    loadfile = write_load(tmp_path / '负荷.xlsx')
    settlement = write_settlement(tmp_path / '月结.xlsx')

    # Legacy 3-table probe still reports a wrong month instead of silently mixing months.
    with pytest.raises(ValueError, match='负荷「汇总」D 列没有 2026-03'):
        probe(report, loadfile, settlement, '2026-03', require_load_month=True)

    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    engine = sqlite_engine(tmp_path / 'recovery.sqlite')
    with ExitStack() as stack:
        tid = create_task(engine, MONTH, '合成恢复用例', {
            role: (path.name, stack.enter_context(path.open('rb')))
            for role, path in [('report', report), ('load', loadfile)]})

    env = {**os.environ, 'DSH_TEST_SQLITE': str(tmp_path / 'recovery.sqlite'),
           'DSH_TEST_DATA_DIR': str(tmp_path)}
    crashed = subprocess.run([sys.executable, 'tests/crash_worker.py', tid],
                             capture_output=True, timeout=120, env=env)
    assert crashed.returncode == 87, (crashed.stdout, crashed.stderr)
    with Session(engine) as session:
        assert session.get(Task, tid).phase == 'importing'
        assert session.scalar(select(func.count()).select_from(Interval).where(
            Interval.task_id == tid)) == 500
        assert session.scalar(select(func.count()).select_from(Result).where(
            Result.task_id == tid)) == 0

    recover(engine, tid)
    with Session(engine) as session:
        assert session.get(Task, tid).phase == 'interrupted'
    run(engine, tid)
    with Session(engine) as session:
        task = session.get(Task, tid)
        assert task.phase == 'completed', task.error
        assert session.scalar(select(func.count()).select_from(Interval).where(
            Interval.task_id == tid)) == 1344
        assert task.coverage['enabled_rules'] == 72
        assert task.coverage['cell_statuses'].get('未执行', 0) == 0
        check = session.scalar(select(Result).where(
            Result.task_id == tid, Result.rule_id == 'R14'))
        assert check.status == '一致'
        assert check.calculated_numeric == Decimal('1344')
        count = session.scalar(select(func.count()).select_from(Result).where(
            Result.task_id == tid))
    run(engine, tid)
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Result).where(
            Result.task_id == tid)) == count

    with ExitStack() as stack:
        repeated = create_task(engine, MONTH, '合成恢复用例', {
            role: (path.name, stack.enter_context(path.open('rb')))
            for role, path in [('report', report), ('load', loadfile)]})
    run(engine, repeated)
    with Session(engine) as session:
        def amounts(task_id):
            return [(result.rule_id, result.check_type, result.reported, result.calculated,
                     result.difference, result.status)
                    for result in session.scalars(select(Result).where(
                        Result.task_id == task_id).order_by(Result.rule_id, Result.check_type))]
        assert amounts(tid) == amounts(repeated)
    engine.dispose()

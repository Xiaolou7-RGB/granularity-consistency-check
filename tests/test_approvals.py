"""Approval/export acceptance against an independent MySQL database."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.api import ApprovedReportResponse, ReviewInput, router, save_review
from app.config import settings
from app.ingest.excel import fingerprint
from app.services.exporter import approved_report
from app.storage.db import engine_for
from app.storage.models import Task, Result, Review, SourceFile, Subject


@pytest.fixture(scope='module')
def mysql():
    assert settings.test_database_url, 'TEST_DATABASE_URL required; no fallback'
    assert make_url(settings.test_database_url).database != make_url(settings.database_url).database
    config = Config('alembic.ini')
    config.attributes['database_url'] = settings.test_database_url
    command.upgrade(config, 'head')
    engine = engine_for(settings.test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def approval_app(mysql, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'data_dir', tmp_path)
    app = FastAPI()
    app.state.engine = mysql
    app.include_router(router)
    client = TestClient(app)
    task_ids = []

    def seed(specs=((2, '存在差异'), (2, '依据不足')), phase='completed', types=None):
        tid = str(uuid4())
        task_ids.append(tid)
        directory = tmp_path / tid
        directory.mkdir()
        import json
        from app.rules.catalog import load
        (directory/'rules.json').write_text(json.dumps(load(),ensure_ascii=False),encoding='utf-8')
        path = directory / 'report.xlsx'
        book = Workbook()
        sheet = book.active
        sheet.title = 'sheet1'
        sheet['A1'] = '合成审批测试，不是业务数据'
        rows = sorted({row for row, _ in specs})
        for row in rows:
            sheet[f'O{row}'] = 100
            sheet[f'O{row}'].number_format = '0.00000000'
            sheet[f'F{row}'] = '2026-10'
            sheet[f'P{row}'] = f'=O{row}-2'
        book.create_sheet('原始附表')['A1'] = '保留原样'
        book.save(path)
        book.close()
        coverage = {'subject_count': len(rows), 'cell_count': len(rows),
                    'subcheck_count': len(specs), 'enabled_rules': 1}
        ids = []
        with Session(mysql) as session, session.begin():
            session.add(Task(id=tid, month='2026-10', adjustment_version='合成审批验收',
                             rule_version='test', implementation_version='test', phase=phase, coverage=coverage))
            session.flush()
            session.add(SourceFile(task_id=tid, role='report', name='原始颗粒度表.xlsx',
                                   sha256=fingerprint(path), path=str(path)))
            for row in rows:
                cells = {'O': {'value': '100'}, 'F': {'value': '2026-10'}}
                if types:
                    cells['D'] = {'kind': 's', 'value': types.get(row, '售电公司')}
                session.add(Subject(task_id=tid, sheet='sheet1', row=row, code=str(row), name=f'合成主体{row}',
                                    cells=cells))
            for index, (row, status) in enumerate(specs):
                result = Result(task_id=tid, sheet='sheet1', row=row, column='O', rule_id='R15',
                                code=str(row), check_type=f'test_{index}', reported='100', calculated='98',
                                difference=-2, unit='元', status=status, reason='合成测试差额', evidence={})
                session.add(result)
                session.flush()
                ids.append(result.id)
        return tid, ids, path

    yield client, seed, mysql
    client.close()
    with Session(mysql) as session, session.begin():
        for model in (Review, Result, Subject, SourceFile):
            session.execute(delete(model).where(model.task_id.in_(task_ids)))
        session.execute(delete(Task).where(Task.id.in_(task_ids)))


def decide(client, tid, rid, decision='通过', **extra):
    return client.post(f'/api/tasks/{tid}/reviews', json={
        'request_id': str(uuid4()), 'result_id': rid, 'decision': decision, **extra})


def overview(client, tid):
    response = client.get(f'/api/tasks/{tid}/overview')
    assert response.status_code == 200, response.text
    return response.json()


def test_legacy_notes_multi_checks_original_bytes_and_rejection(approval_app):
    client, seed, mysql = approval_app
    tid, ids, source = seed()
    with Session(mysql) as session, session.begin():
        session.add(Review(task_id=tid, result_id=ids[0], request_id=str(uuid4()),
                           decision='已记录意见', comment='历史意见不是审批', voucher={}))
    data = overview(client, tid)
    assert data['counts']['pending'] == 1
    assert data['approval']['pending'] == 2
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    assert decide(client, tid, ids[0], '已记录意见').status_code == 422
    assert decide(client, tid, ids[0]).status_code == 200  # No comment required.
    data = overview(client, tid)
    assert data['approval']['pending'] == 1 and not data['approval']['can_export']
    grid = client.get(f'/api/tasks/{tid}/grid').json()
    assert grid['items'][0]['cells']['R15']['approval'] == '待审批'
    assert decide(client, tid, ids[1]).status_code == 200
    data = overview(client, tid)
    assert data['counts']['approved'] == 1 and data['approval']['approved'] == 2
    assert data['approval']['can_export']
    final_url = f'/api/tasks/{tid}/export/final'
    response = client.get(final_url)
    assert response.status_code == 200
    assert sha256(response.content).hexdigest() == fingerprint(source)
    assert response.headers['cache-control'].startswith('no-store')
    book = load_workbook(BytesIO(response.content))
    assert book['sheet1']['O2'].value == 100 and book['sheet1']['P2'].value == '=O2-2'
    assert book.sheetnames == ['sheet1', '原始附表']
    book.close()
    assert decide(client, tid, ids[1], '不通过').status_code == 200
    data = overview(client, tid)
    assert data['approval']['status'] == '审批不通过' and data['counts']['rejected'] == 1
    assert client.get(final_url).status_code == 409  # An old URL is rechecked.
    detail = client.get(f'/api/tasks/{tid}/results/{ids[1]}').json()
    assert detail['approval'] == '不通过' and len(detail['reviews']) == 2
    assert detail['result']['status'] == '存在差异' and detail['result']['reported'] == '100'
    detail_file = client.get(f'/api/tasks/{tid}/export')
    assert detail_file.status_code == 200
    book = load_workbook(BytesIO(detail_file.content), read_only=True)
    assert book.sheetnames == ['核对差异明细']
    rows = list(book['核对差异明细'].values)
    assert rows[0][:10] == ('主体编码', '市场主体', '结算月份', '颗粒度字段', '颗粒度位置',
                           '当前结论', '审批结论', '颗粒度原值', '本次核算/对照值', '差额（颗粒度原值−本次核算值）')
    # 通过→一致、不通过→不一致：对外结论按最终结论，机器结论仍在详情保留。
    by_conclusion = [(row[5], row[6]) for row in rows[1:]]
    assert by_conclusion == [('一致', '通过'), ('不一致', '不通过')]
    assert rows[1][12] is not None  # 通过才写审批时间
    assert rows[2][12] is None  # 不通过不写时间
    book.close()


def test_whole_task_filter_pagination_and_new_task_isolation(approval_app):
    client, seed, _ = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (3, '存在差异')))
    assert decide(client, tid, ids[0]).status_code == 200
    page = client.get(f'/api/tasks/{tid}/grid', params={'scope': 'approved', 'limit': 1}).json()
    assert page['total'] == 1 and page['items'][0]['row'] == 2
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    assert decide(client, tid, ids[1], '不通过').status_code == 200
    rejected = client.get(f'/api/tasks/{tid}/grid', params={'scope': 'rejected'}).json()
    assert rejected['total'] == 1 and rejected['items'][0]['row'] == 3
    assert client.get(f'/api/tasks/{tid}/export/final', params={'scope': 'approved', 'row': 2}).status_code == 409
    new_tid, new_ids, _ = seed(((2, '存在差异'),))
    assert overview(client, new_tid)['approval']['pending'] == 1
    assert decide(client, new_tid, ids[0]).status_code == 404
    assert client.get(f'/api/tasks/{new_tid}/results/{new_ids[0]}').json()['reviews'] == []


def test_duplicate_requests_conflict_and_independent_machine_state(approval_app):
    client, seed, _ = approval_app
    tid, ids, _ = seed(((2, '存在差异'),))
    payload = {'request_id': str(uuid4()), 'result_id': ids[0], 'decision': '通过'}
    first = client.post(f'/api/tasks/{tid}/reviews', json=payload)
    second = client.post(f'/api/tasks/{tid}/reviews', json=payload)
    assert first.status_code == second.status_code == 200
    assert first.json()['id'] == second.json()['id'] and first.json()['comment'] == ''
    conflict = client.post(f'/api/tasks/{tid}/reviews', json={**payload, 'decision': '不通过'})
    assert conflict.status_code == 409
    detail = client.get(f'/api/tasks/{tid}/results/{ids[0]}').json()
    assert len(detail['reviews']) == 1 and Decimal(detail['result']['difference']) == Decimal('-2')
    assert detail['result']['status'] == '存在差异'


@pytest.mark.parametrize('status', ['一致', '不适用'])
def test_no_manual_decision_needed(approval_app, status):
    client, seed, _ = approval_app
    tid, ids, source = seed(((2, status),))
    data = overview(client, tid)['approval']
    assert data['status'] == '无需人工审批' and data['can_export']
    assert client.get(f'/api/tasks/{tid}/export/final').content == source.read_bytes()
    assert decide(client, tid, ids[0]).status_code == 422


def test_integrity_incomplete_month_and_changed_original_are_blocked(approval_app):
    client, seed, mysql = approval_app
    tid, _, _ = seed(((2, '未执行'),))
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    tid, ids, _ = seed(((2, '存在差异'),), phase='importing')
    assert decide(client, tid, ids[0]).status_code == 409
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    tid, _, source = seed(((2, '一致'),))
    original = source.read_bytes()
    source.write_bytes(original + b'changed')
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    source.write_bytes(original)
    with Session(mysql) as session, session.begin():
        subject = session.scalar(select(Subject).where(Subject.task_id == tid))
        subject.cells = {**subject.cells, 'F': {'value': '2026-09'}}
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    with Session(mysql) as session, session.begin():
        session.get(Task, tid).coverage = {}
    assert not overview(client, tid)['approval']['can_export']


def test_export_lock_serializes_concurrent_rejection(approval_app):
    client, seed, mysql = approval_app
    tid, ids, _ = seed(((2, '存在差异'),))
    assert decide(client, tid, ids[0]).status_code == 200
    started, finished = Event(), Event()

    def reject():
        started.set()
        body = ReviewInput(request_id=uuid4(), result_id=ids[0], decision='不通过')
        from types import SimpleNamespace
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=mysql)))
        save_review(tid, body, request)
        finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with approved_report(mysql, tid):
            future = pool.submit(reject)
            assert started.wait(3)
            assert not finished.wait(0.2), 'Rejection committed during approved download'
        future.result(timeout=5)
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409


def test_failed_download_releases_transaction(approval_app):
    _, seed, mysql = approval_app
    tid, _, _ = seed(((2, '一致'),))
    response = ApprovedReportResponse(mysql, tid)

    async def broken_send(message):
        raise RuntimeError('simulated disconnect')

    async def receive():
        return {'type': 'http.disconnect'}

    with pytest.raises(RuntimeError, match='simulated disconnect'):
        asyncio.run(response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, broken_send))
    # Another transaction can take the task lock immediately after failure.
    with Session(mysql) as session, session.begin():
        assert session.scalar(select(Task).where(Task.id == tid).with_for_update(nowait=True))


def test_two_conclusions_include_legacy_failures_in_filters_details_and_exports(approval_app):
    client, seed, _ = approval_app
    original = ('存在差异', '依据不足', '一致', '不适用', '未执行')
    visible = ('不一致', '不一致', '一致', '不一致', '不一致')
    tid, ids, _ = seed(tuple((row, status) for row, status in enumerate(original, start=2)))
    grid = client.get(f'/api/tasks/{tid}/grid').json()
    assert [row['cells']['R15']['state'] for row in grid['items']] == list(visible)
    for label, rows in [('不一致', [2, 3, 5, 6]), ('一致', [4])]:
        filtered = client.get(f'/api/tasks/{tid}/grid', params={'status': label})
        assert filtered.status_code == 200, (label, filtered.text)
        filtered = filtered.json()
        assert [row['row'] for row in filtered['items']] == rows
        results = client.get(f'/api/tasks/{tid}/results', params={'status': label}).json()
        assert [row['row'] for row in results['items']] == rows
    for rid, raw, shown in zip(ids, original, visible):
        result = client.get(f'/api/tasks/{tid}/results/{rid}').json()['result']
        assert result['status'] == ('一致' if raw == '一致' else '存在差异')
        assert result['display_status'] == shown
    assert client.get(f'/api/tasks/{tid}/grid', params={'status':'依据不足'}).status_code == 422
    assert client.get(f'/api/tasks/{tid}/grid', params={'scope':'subject_missing'}).status_code == 422
    assert overview(client, tid)['counts']['consistent'] == 1
    detail_file = client.get(f'/api/tasks/{tid}/export')
    assert detail_file.status_code == 200
    book = load_workbook(BytesIO(detail_file.content), read_only=True)
    assert [row[5] for row in list(book['核对差异明细'].values)[1:]] == list(visible)
    # 审批结论按契约给出四态：需要审批的机器结论未决时为“待审批”，其余为“无需人工审批”。
    assert [row[6] for row in list(book['核对差异明细'].values)[1:]] == [
        '待审批' if raw in ('存在差异', '依据不足') else '无需人工审批' for raw in original]
    book.close()
    for rid in ids[:2]:
        assert decide(client, tid, rid).status_code == 200
    # Display simplification must not conceal incomplete checks or release export.
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409


@pytest.mark.parametrize('same_cell', [True, False])
def test_subject_summary_merges_legacy_failures_and_tracks_final_decisions(approval_app, same_cell):
    client, seed, mysql = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (2, '依据不足'), (3, '依据不足'),
                        (4, '一致'), (5, '不适用'), (6, '未执行'), (7, '存在差异'), (8, '一致')))
    with Session(mysql) as session, session.begin():
        subject = session.scalar(select(Subject).where(Subject.task_id == tid, Subject.row == 2))
        subject.cells = {**subject.cells, 'N':{'value':'100'}}
        if not same_cell:
            missing = session.get(Result, ids[1])
            missing.column = 'K'
            missing.rule_id = 'R11'
            subject.cells = {**subject.cells, 'K':{'value':'100'}}
        session.add(Result(task_id=tid, sheet='sheet1', row=2, column='N', rule_id='R14', code='2',
                           check_type='subject_summary_test', reported='100', calculated='100', difference=0,
                           unit='MWh', status='一致', reason='合成：不一致主体中的另一正常字段', evidence={}))
    expected = {'total':7, 'consistent':2, 'diff':5}
    assert overview(client, tid)['subject_counts'] == expected
    for scope, rows in [('subject_consistent',[4,8]), ('subject_diff',[2,3,5,6,7])]:
        response = client.get(f'/api/tasks/{tid}/grid', params={'scope':scope, 'limit':1})
        assert response.status_code == 200, response.text
        assert response.json()['total'] == len(rows)
        response = client.get(f'/api/tasks/{tid}/grid', params={'scope':scope})
        assert [subject['row'] for subject in response.json()['items']] == rows
    # Category is for the entire subject, even when the displayed field is consistent.
    filtered = client.get(f'/api/tasks/{tid}/grid', params={'scope':'subject_diff','fields':'R14'}).json()
    assert filtered['total'] == 1 and filtered['items'][0]['row'] == 2
    assert filtered['items'][0]['cells']['R14']['state'] == '一致'
    assert filtered['items'][0]['exception_counts'] == {'diff':1 if same_cell else 2}
    assert decide(client, tid, ids[0]).status_code == 200
    assert decide(client, tid, ids[1]).status_code == 200
    # 两项均审批通过后，主体 2 的对外结论转为一致：统计按最终结论变化。
    assert overview(client, tid)['subject_counts'] == {'total':7, 'consistent':3, 'diff':4}
    approved = client.get(f'/api/tasks/{tid}/grid', params={'scope':'subject_diff'}).json()
    assert [subject['row'] for subject in approved['items']] == [3,5,6,7]
    # 机器结论不变，最终结论按人工决定换算；导出同一口径。
    detail = client.get(f"/api/tasks/{tid}/results/{ids[0]}").json()['result']
    assert detail['status'] == '存在差异' and detail['final_status'] == '一致'
    exported = load_workbook(BytesIO(client.get(f'/api/tasks/{tid}/export').content), read_only=True)
    rows = list(exported['核对差异明细'].values)
    exported.close()
    final_by_conclusion = {(row[5], row[6]) for row in rows[1:]}
    assert ('一致', '通过') in final_by_conclusion
    searched = client.get(f'/api/tasks/{tid}/grid', params={'scope':'subject_diff','search':'合成主体7'}).json()
    assert searched['total'] == 1 and searched['items'][0]['row'] == 7


def test_detail_cites_the_v2_spec_row_instead_of_the_legacy_sheet_row(approval_app):
    client, seed, _ = approval_app
    tid, ids, _ = seed()
    detail = client.get(f'/api/tasks/{tid}/results/{ids[0]}', params={'include_algorithm':True}).json()
    assert detail['source_ref'] == '规则快照「3_字段计算规格」第 11 行。'


def test_detail_algorithm_reference_preserves_task_formula_values_and_original(approval_app):
    client, seed, mysql = approval_app
    tid, ids, original = seed()
    import json
    snapshot = settings.data_dir / tid / 'rules.json'
    catalog = json.loads(snapshot.read_text(encoding='utf-8'))
    field = next(rule for rule in catalog['rules'] if rule['id'] == 'R15')
    field['formula'] = '历史任务专属公式 O=已保存公式'
    # 模拟历史任务快照：没有说明书 v2 的三步算法，只能回退到旧的参考文件。
    field.pop('steps', None)
    snapshot.write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    with Session(mysql) as session, session.begin():
        session.get(Result, ids[0]).evidence = {'executed_formula':'本次实际执行的历史公式'}
    original_hash = sha256(original.read_bytes()).hexdigest()
    for rid in ids:
        before = client.get(f'/api/tasks/{tid}/results/{rid}').json()
        response = client.get(f'/api/tasks/{tid}/results/{rid}', params={'include_review':True})
        assert response.status_code == 200, response.text
        detail = response.json()
        assert detail['result'] == before['result'] and detail['reviews'] == before['reviews']
        assert detail['rule']['formula'] == '历史任务专属公式 O=已保存公式'
        reference = detail['algorithm_reference']
        assert reference['cell'] == 'D16' and reference['column'] == 'O'
        assert reference['display_only'] and len(reference['steps']) == 3
        assert reference['steps'][1]['title'] == '第二步：怎么算'
        assert detail['paragraphs']
        algorithm_only = client.get(f'/api/tasks/{tid}/results/{rid}', params={'include_algorithm':True}).json()
        assert algorithm_only['algorithm_reference'] == reference
        assert algorithm_only['source_ref'] is None
        assert algorithm_only['result'] == before['result']
        assert 'paragraphs' not in algorithm_only
    assert sha256(original.read_bytes()).hexdigest() == original_hash


def batch_preview(client, tid, group_ids=None):
    groups = client.get(f'/api/tasks/{tid}/approval-groups')
    assert groups.status_code == 200
    ids = group_ids if group_ids is not None else [group['id'] for group in groups.json()['items']]
    preview = client.post(f'/api/tasks/{tid}/approval-batches/preview', json={'group_ids': ids})
    assert preview.status_code == 200, preview.text
    return preview.json()


def batch_body(preview, decision='通过'):
    return {'request_id': str(uuid4()), 'result_ids': preview['result_ids'],
            'snapshot': preview['snapshot'], 'decision': decision, 'comment': '合成批量审批验收'}


def test_subject_approval_lists_full_row_and_preserves_each_comparison(approval_app):
    client, seed, mysql = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (2, '依据不足'), (3, '存在差异'), (4, '一致')))
    with Session(mysql) as session, session.begin():
        result = session.get(Result, ids[0])
        result.calculated = '98.1234567890123456789012345'
        result.evidence = {'schema':'sheet1-v2', 'level':'已有数据核验',
                           'difference_text':'1.8765432109876543210987655',
                           'difference_direction':'reported - expected'}
        session.get(Result, ids[1]).calculated = None
    page = client.get(f'/api/tasks/{tid}/grid', params={'status':'不一致', 'fields':'R15', 'limit':1}).json()
    subject = page['items'][0]
    assert subject['approval_counts'] == {'pending':2, 'approved':0, 'rejected':0}
    assert subject['exception_counts'] == {'diff':1}
    comparison = subject['cells']['R15']['comparisons'][0]
    assert {item['id'] for item in subject['cells']['R15']['comparisons']} == set(ids[:2])
    assert comparison['calculated'] == '98.1234567890123456789012345'
    assert comparison['difference'] == '1.8765432109876543210987655'
    response = client.get(f'/api/tasks/{tid}/subject-approvals', params={'sheet':'sheet1', 'row':2})
    assert response.status_code == 200, response.text
    items = response.json()['items']
    assert {item['id'] for item in items} == set(ids[:2])
    assert {item['status'] for item in items} == {'不一致'}
    assert all(item['field'] and item['row'] == 2 for item in items)
    selected = [item['id'] for item in items if item['id'] == ids[0]]
    preview = client.post(f'/api/tasks/{tid}/approval-batches/preview', json={'result_ids':selected}).json()
    assert preview['result_ids'] == ids[:1] and preview['subchecks'] == preview['cells'] == preview['subjects'] == 1
    body = batch_body(preview)
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json=body).status_code == 200
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json=body).json()['replayed']
    remaining = client.get(f'/api/tasks/{tid}/subject-approvals', params={'sheet':'sheet1', 'row':2}).json()
    assert [item['id'] for item in remaining['items']] == ids[1:2]
    page = client.get(f'/api/tasks/{tid}/grid', params={'limit':1}).json()
    assert page['items'][0]['approval_counts'] == {'pending':1, 'approved':1, 'rejected':0}
    assert page['items'][0]['cells']['R15']['state'] == '不一致'
    assert overview(client, tid)['approval']['pending'] == 2


def test_explicit_preview_rejects_foreign_duplicate_reviewed_and_stale_items(approval_app):
    client, seed, _ = approval_app
    tid, ids, _ = seed()
    other_tid, other_ids, _ = seed()
    path = f'/api/tasks/{tid}/approval-batches/preview'
    for payload in ({}, {'result_ids':[ids[0],ids[0]]}, {'result_ids':other_ids},
                    {'result_ids':ids, 'group_ids':['invalid']}):
        assert client.post(path, json=payload).status_code == 409
    preview = client.post(path, json={'result_ids':ids}).json()
    assert preview['subchecks'] == 2 and preview['cells'] == preview['subjects'] == 1
    decide(client, tid, ids[0])
    assert client.post(path, json={'result_ids':ids}).status_code == 409
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json=batch_body(preview)).status_code == 409
    assert client.get(f'/api/tasks/{tid}/results/{ids[1]}').json()['reviews'] == []
    fresh = client.post(path, json={'result_ids':ids[1:]}).json()
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json=batch_body(fresh, '不通过')).status_code == 200
    assert overview(client, tid)['approval']['rejected'] == 1
    assert overview(client, other_tid)['approval']['pending'] == 2


def test_subject_approval_scope_uses_sheet_and_physical_row(approval_app):
    client, seed, mysql = approval_app
    tid, ids, _ = seed()
    with Session(mysql) as session, session.begin():
        session.add(Subject(task_id=tid, sheet='另一页', row=2, code='2', name='同编码另一行', cells={}))
        session.add(Result(task_id=tid, sheet='另一页', row=2, column='O', rule_id='R15', code='2',
                           check_type='other_sheet', reported='100', calculated='90', difference=-10,
                           unit='元', status='存在差异', reason='另一个物理行', evidence={}))
    path = f'/api/tasks/{tid}/subject-approvals'
    one = client.get(path, params={'sheet':'sheet1', 'row':2}).json()
    assert {item['id'] for item in one['items']} == set(ids)
    two = client.get(path, params={'sheet':'另一页', 'row':2}).json()
    assert len(two['items']) == 1 and two['items'][0]['reason'] == '另一个物理行'
    assert client.get(path, params={'sheet':'missing', 'row':2}).status_code == 404
    assert client.get(path, params={'sheet':'sheet1', 'row':999}).status_code == 404
    pending_tid, _, _ = seed(phase='queued')
    assert client.get(f'/api/tasks/{pending_tid}/subject-approvals', params={'sheet':'sheet1', 'row':2}).status_code == 409


def test_batch_groups_preview_atomic_save_and_idempotency(approval_app):
    client, seed, mysql = approval_app
    tid, ids, source = seed(((2, '存在差异'), (3, '存在差异'), (4, '存在差异'), (2, '依据不足')))
    with Session(mysql) as session, session.begin():
        for rid in ids[:3]:
            session.get(Result, rid).check_type = 'source_sum'
        session.get(Result, ids[3]).check_type = 'quantity_price'
    groups = client.get(f'/api/tasks/{tid}/approval-groups').json()
    assert groups['groups'] == 2 and groups['cells'] == 3 and groups['subchecks'] == 4
    assert max(group['subchecks'] for group in groups['items']) == 3
    preview = batch_preview(client, tid)
    assert preview['groups'] == 2 and preview['subjects'] == preview['cells'] == 3
    assert preview['subchecks'] == 4 and len(preview['samples']) == 4
    body = batch_body(preview)
    one = client.post(f'/api/tasks/{tid}/reviews/batch', json=body)
    assert one.status_code == 200 and one.json()['subchecks'] == 4
    two = client.post(f'/api/tasks/{tid}/reviews/batch', json=body)
    assert two.status_code == 200 and two.json()['replayed']
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json={**body, 'comment': '不同内容'}).status_code == 409
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json={**body, 'result_ids': ids[:1]}).status_code == 409
    assert client.get(f'/api/tasks/{tid}/approval-groups').json()['groups'] == 0
    assert overview(client, tid)['approval']['can_export']
    assert client.get(f'/api/tasks/{tid}/export/final').content == source.read_bytes()
    with Session(mysql) as session:
        rows = session.scalars(select(Review).where(Review.task_id == tid)).all()
        assert len(rows) == 4 and {row.voucher['batch_id'] for row in rows} == {body['request_id']}
        assert all(row.voucher['batch_scope']['cells'] == 3 for row in rows)
    assert client.get(f'/api/tasks/{tid}/results/{ids[0]}').json()['result']['status'] == '存在差异'


def test_batch_rechecks_preview_and_never_partially_applies(approval_app):
    client, seed, _ = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (3, '存在差异')))
    preview = batch_preview(client, tid)
    assert decide(client, tid, ids[0]).status_code == 200
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json=batch_body(preview)).status_code == 409
    assert client.get(f'/api/tasks/{tid}/results/{ids[1]}').json()['reviews'] == []
    fresh = batch_preview(client, tid)
    assert fresh['subchecks'] == 1 and fresh['result_ids'] == [ids[1]]
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json=batch_body(fresh, '不通过')).status_code == 200
    assert client.get(f'/api/tasks/{tid}/export/final').status_code == 409
    assert overview(client, tid)['approval']['rejected'] == 1


def test_batch_validates_membership_and_excludes_non_approval_states(approval_app):
    client, seed, _ = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (3, '一致'), (4, '不适用'), (5, '未执行')))
    preview = batch_preview(client, tid)
    assert preview['result_ids'] == ids[:1]
    other_tid, other_ids, _ = seed(((2, '存在差异'),))
    body = batch_body(preview)
    for result_ids in ([*ids[:1], other_ids[0]], [ids[0], ids[0]], ids):
        assert client.post(f'/api/tasks/{tid}/reviews/batch', json={**body, 'result_ids': result_ids}).status_code == 409
    assert overview(client, tid)['approval']['pending'] == 1
    assert overview(client, other_tid)['approval']['pending'] == 1
    assert client.post(f'/api/tasks/{tid}/approval-batches/preview', json={'group_ids': ['wrong']}).status_code == 409
    assert client.post(f'/api/tasks/{tid}/reviews/batch', json={**body, 'decision': '一致'}).status_code == 422


def test_concurrent_batch_retry_only_records_once(approval_app):
    client, seed, mysql = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (3, '存在差异')))
    body = batch_body(batch_preview(client, tid))
    from types import SimpleNamespace
    from app.api import BatchReviewInput, save_review_batch
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=mysql)))
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(save_review_batch, tid, BatchReviewInput(**body), request) for _ in range(3)]
        outputs = [future.result(timeout=5) for future in futures]
    assert sum(not output['replayed'] for output in outputs) == 1
    with Session(mysql) as session:
        assert len(session.scalars(select(Review).where(Review.task_id == tid)).all()) == len(ids)


def test_type_approvals_split_pending_by_subject_type(approval_app):
    """按主体类型拆分审批：售电公司、批发用户各自汇总并整批处理，底层仍走单级审批链路。"""
    client, seed, mysql = approval_app
    tid, ids, _ = seed(((2, '存在差异'), (2, '依据不足'), (3, '存在差异'), (4, '依据不足')),
                       types={2: '售电公司', 3: '批发用户', 4: '售电公司'})
    data = overview(client, tid)
    types = {item['type']: item for item in data['type_approvals']}
    assert set(types) == {'售电公司', '批发用户'}
    assert types['售电公司'] == {'type': '售电公司', 'pending': 3, 'diff': 3,
                                 'subjects': 2, 'cells': 2}
    assert types['批发用户']['pending'] == 1 and types['批发用户']['subjects'] == 1

    retail = client.get(f'/api/tasks/{tid}/type-approvals', params={'subject_type': '售电公司'}).json()
    assert retail['subchecks'] == 3 and retail['subjects'] == 2
    assert sorted({item['row'] for item in retail['items']}) == [2, 4]
    # 分组结构：同一规则+原因聚合为组，组内 result_ids 完整覆盖本类型明细且不越界。
    assert [group['rule_id'] for group in retail['groups']] == sorted(g['rule_id'] for g in retail['groups'])
    assert sorted(rid for group in retail['groups'] for rid in group['result_ids']) == sorted(item['id'] for item in retail['items'])
    assert all(group['subjects'] >= 1 and group['subchecks'] >= 1 for group in retail['groups'])

    wholesale = client.get(f'/api/tasks/{tid}/type-approvals', params={'subject_type': '批发用户'}).json()
    assert wholesale['subchecks'] == 1 and {item['row'] for item in wholesale['items']} == {3}
    # 批发用户的组不能含售电公司的 result_id（防止按组预览时越类型审批）。
    retail_ids = {item['id'] for item in retail['items']}
    assert not any(rid in retail_ids for group in wholesale['groups'] for rid in group['result_ids'])

    empty = client.get(f'/api/tasks/{tid}/type-approvals', params={'subject_type': '发电企业'}).json()
    assert empty == {'items': [], 'subchecks': 0, 'subjects': 0, 'groups': []}

    preview = client.post(f'/api/tasks/{tid}/approval-batches/preview',
                          json={'result_ids': [item['id'] for item in wholesale['items']]})
    assert preview.status_code == 200
    body = preview.json()
    saved = client.post(f'/api/tasks/{tid}/reviews/batch',
                        json={'request_id': str(uuid4()), 'result_ids': body['result_ids'],
                              'snapshot': body['snapshot'], 'decision': '通过'})
    assert saved.status_code == 200
    after = {item['type']: item for item in overview(client, tid)['type_approvals']}
    assert '批发用户' not in after and after['售电公司']['pending'] == 3

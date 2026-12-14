"""Five-step integration against an independent MySQL database, plus formula boundaries."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal as D
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import importlib.util
import json
import sys

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select, delete
from sqlalchemy.orm import Session
from app.main import app
from app.config import settings
from app.rules.catalog import load
from app.rules import spec_v2 as S
from app.ingest.probe import calendar_slots
from app.services import jobs, settlements as service
from app.services.generation import generate
from app.storage.models import Settlement, GeneratedSubject, SettlementRun, TypeApproval, Task, Result, SourceFile, Subject, Interval, Review
from tests.test_approvals import mysql
from tests.test_sheet1_v2 import aggregate, source, diagnostics, PARAM_TEXT, PARAMS, make_subject


class ImmediatePool:
    def submit(self, fn, *args): return fn(*args)


def workbooks(kinds=('批发用户','售电公司'), month='2026-10'):
    """Complete half-hour calendars. H/I intentionally differ from load realtime."""
    book=Workbook(); ws=book.active; ws.title='汇总'
    names={'A':'主体名称','B':'主体编码','C':'类型','D':'日期','E':'时间','Y':'日前电量','Z':'日前电价','AA':'实时电量','AB':'实时电价'}
    ws.append([names.get(__import__('openpyxl').utils.get_column_letter(i),'源'+str(i)) for i in range(1,46)])
    for index,kind in enumerate(kinds,1):
        for day,slot in calendar_slots(month):
            row=[None]*45
            for c,v in dict(A='合成'+str(index),B='00'+str(index),C=kind,D=day,E=slot,Y=2,Z=400,AA=3,AB=500,AR=800,AS=500).items():
                row[__import__('openpyxl').utils.column_index_from_string(c)-1]=v
            ws.append(row)
    load_stream=BytesIO(); book.save(load_stream);book.close();load_stream.seek(0)
    book=Workbook();ws=book.active;ws.title='sheet1';ws.append([r['name'] for r in load()['rules']])
    for index,kind in enumerate(kinds,1):
        row=[0]*72;row[:9]=[index,'00'+str(index),'合成'+str(index),kind,'普通',month,7,7,5];ws.append(row)
        for cell in ws[index+1][6:]:cell.number_format='0.00'
    report_stream=BytesIO();book.save(report_stream);book.close();report_stream.seek(0)
    return load_stream,report_stream


@pytest.fixture
def flow(mysql,monkeypatch,tmp_path):
    monkeypatch.setattr(settings,'data_dir',tmp_path)
    monkeypatch.setattr(jobs,'pool',ImmediatePool())
    app.state.engine=mysql
    client=TestClient(app)
    ids=[]
    def create(kinds=('批发用户','售电公司')):
        load_file,report=workbooks(kinds)
        response=client.post('/api/settlements',data={'month':'2026-10','conditions':json.dumps(PARAM_TEXT)},files={'load':('负荷.xlsx',load_file)})
        assert response.status_code==201,response.text
        sid=response.json()['settlement_id'];ids.append(sid)
        return sid,report
    yield client,create,mysql,tmp_path
    with Session(mysql) as session,session.begin():
        tids=session.scalars(select(SettlementRun.task_id).where(SettlementRun.settlement_id.in_(ids))).all()
        session.execute(delete(TypeApproval).where(TypeApproval.task_id.in_(tids)))
        for model in (Review,Result,Interval,Subject,SourceFile):session.execute(delete(model).where(model.task_id.in_(tids)))
        for sid in ids:
            item=session.get(Settlement,sid)
            if item:item.current_task_id=None
        session.flush()
        session.execute(delete(SettlementRun).where(SettlementRun.settlement_id.in_(ids)))
        session.execute(delete(Task).where(Task.id.in_(tids)))
        session.execute(delete(GeneratedSubject).where(GeneratedSubject.settlement_id.in_(ids)))
        session.execute(delete(Settlement).where(Settlement.id.in_(ids)))


def upload_check(client,sid,report):
    response=client.post(f'/api/settlements/{sid}/reports',files={'report':('真实报表.xlsx',report)})
    assert response.status_code==202,response.text
    state=client.get(f'/api/settlements/{sid}').json()
    assert state['phase']=='checked',state
    return response.json()['task_id']


def check_report_rows(book, decisions, machine):
    details = book['逐项明细'].values
    headers = next(details)
    assert not {'证据', '机器结论'}.intersection(headers)
    assert headers[9] == '核验结论' and headers[-2:] == ('取数方式', '类型审批')
    assert headers[10:-2] in ((), ('原因',))
    assert headers[4:7] == ('列', '字段名', '原值')
    field_names = {r[0]: r[1] for r in book['逐字段'].iter_rows(min_row=2, values_only=True)}
    assert len(field_names) == 72 and book['逐项明细']['F2'].alignment.wrap_text
    rows = [dict(zip(headers, row, strict=True)) for row in details]
    assert len(rows) == len(machine) and '不一致' in machine.values()
    for r in rows:
        assert r['字段名'] and r['字段名'] == field_names[r['列']]
        choice = decisions.get(r['类型'], '待审批')
        assert r['类型审批'] == choice
        assert r['核验结论'] == ('一致' if choice == '通过' else machine[r['位置']])
    for code, _, _, _, same, different in book['逐主体'].iter_rows(min_row=2, values_only=True):
        results = [r['核验结论'] for r in rows if r['编码'] == code]
        assert (same, different) == (results.count('一致'), results.count('不一致'))
    for title in ('合计数', '逐字段'):
        for row in book[title].iter_rows(min_row=2, values_only=True):
            assert row[10] == len({r['编码'] for r in rows if r['列'] == row[0] and r['核验结论'] == '不一致'})
    return [(r['位置'], r['原值'], r['核算值'], r['差额（原值−核算值）']) for r in rows]


def machine_results(client, prefix, tid):
    subjects = client.get(prefix+'/checks/subjects?run='+tid).json()['items']
    return {f"{r['sheet']}!{r['column']}{r['row']}": r['display_status']
            for subject in subjects for r in subject['results']}


def test_check_report_omits_only_empty_reason_column(flow):
    client, create, engine, _ = flow
    sid, report = create()
    tid = upload_check(client, sid, report)
    for reason in ('   ', '缺少必要输入'):
        with Session(engine) as session, session.begin():
            records = session.scalars(select(Result).where(Result.task_id == tid)).all()
            for record in records:
                record.reason = ''
            records[-1].reason = reason
        book = load_workbook(BytesIO(client.get(f'/api/settlements/{sid}/exports/checks').content))
        headers, *rows = book['逐项明细'].values
        assert headers[-2:] == ('取数方式', '类型审批')
        assert all(row[-1] == '待审批' for row in rows)
        if reason.strip():
            assert headers[10:-2] == ('原因',)
            assert [row[10] for row in rows if row[10]] == [reason]
        else:
            assert headers[10:-2] == ()
        book.close()


@pytest.mark.parametrize('decision',['通过','不通过'])
def test_full_workflow_and_exports_keep_machine_facts(flow,decision):
    client,create,engine,tmp=flow;sid,report=create();prefix=f'/api/settlements/{sid}'
    state=client.get(prefix).json();assert state['phase']=='generated',state
    generated=client.get(prefix+'/generated').json();assert len(generated['columns'])==72
    # S/U have real zero denominators, so two potential values per subject stay empty.
    assert generated['stats']['subjects']==2 and generated['stats']['available']==50
    snapshot=generated['items']
    cells=snapshot[0]['cells']
    for col in ('H','I','J','K','L','P','G','AI','BO','BP','BQ','BR','AP'):
        assert cells[col]['value_text'] is None and cells[col]['dependencies']
    for col in ('N','O','Q','W','AM'): assert cells[col]['value_text'] is not None
    assert cells['AO']['value_text']=='0'
    assert cells['S']['availability']=='source_error'
    tid=upload_check(client,sid,report)
    assert client.get(prefix+'/generated').json()['items']==snapshot
    with Session(engine) as session:
        before=[(r.id,r.status,r.calculated,r.difference,r.evidence) for r in session.scalars(select(Result).where(Result.task_id==tid))]
    totals=client.get(prefix+'/checks/totals').json();assert len(totals['items'])==18
    market=next(r for r in totals['items'] if r['column']=='AD');assert market['aggregation'].startswith('全市场')
    subjects=client.get(prefix+'/checks/subjects?limit=1').json();assert subjects['total']==2 and len(subjects['items'][0]['results'])==72
    assert next(r for r in subjects['items'][0]['results'] if r['column']=='I')['calculated']=='5.00'
    fields=client.get(prefix+'/checks/fields').json()['items']
    assert len(fields)==72 and all(r['guidance']['formula'] and r['guidance']['description'] for r in fields)
    assert next(r for r in fields if r['column']=='BP')['guidance']['role']=='relation'
    assert next(r for r in fields if r['column']=='H')['guidance']['role']=='inherited'
    pending = load_workbook(BytesIO(client.get(prefix+'/exports/checks').content))
    machine = machine_results(client, prefix, tid)
    original_values = check_report_rows(pending, {}, machine)
    pending.close()
    scope=client.get(prefix+'/type-approvals').json();assert not scope['issues'],scope
    payload=dict(task_id=tid,snapshot=scope['snapshot'],request_id=str(uuid4()),decisions={'批发用户':'通过','售电公司':decision})
    partial={**payload,'decisions':{'批发用户':'通过'}}
    assert client.post(prefix+'/type-approvals',json=partial).status_code==409
    assert client.post(prefix+'/type-approvals/preview',json=payload).status_code==200
    saved=client.post(prefix+'/type-approvals',json=payload);assert saved.status_code==200,saved.text
    assert client.post(prefix+'/type-approvals',json=payload).json()==saved.json()
    assert client.get(prefix).json()['phase']==('approved' if decision=='通过' else 'rejected')
    with Session(engine) as session:
        assert before==[(r.id,r.status,r.calculated,r.difference,r.evidence) for r in session.scalars(select(Result).where(Result.task_id==tid))]
        assert session.query(TypeApproval).filter_by(task_id=tid).count()==1
    original=client.get(prefix+'/exports/approved-original')
    assert original.status_code==(200 if decision=='通过' else 409),original.text[:100] if original.status_code!=200 else ''
    if decision=='通过': assert original.content==(tmp/tid/'report.xlsx').read_bytes()
    assert client.get(f'/api/tasks/{tid}/export/final').status_code==original.status_code
    for kind in ('generated','checks','approvals'):
        exported=client.get(prefix+'/exports/'+kind);assert exported.status_code==200,exported.text[:100]
        wb=load_workbook(BytesIO(exported.content))
        if kind=='generated': assert wb['单负荷生成报表']['H2'].value is None and wb['单负荷生成报表']['B2'].value=='001'
        if kind=='checks': assert check_report_rows(wb, payload['decisions'], machine) == original_values
        wb.close()
    assert tid not in [t['id'] for t in client.get('/api/tasks').json()]


def test_single_type_new_round_and_stale_approvals(flow):
    client,create,engine,tmp=flow;sid,report=create(('批发用户',));prefix=f'/api/settlements/{sid}'
    tid=upload_check(client,sid,report);scope=client.get(prefix+'/type-approvals').json()
    assert scope['cards'][1]['subjects']==0
    payload=dict(task_id=tid,snapshot=scope['snapshot'],request_id=str(uuid4()),decisions={'批发用户':'通过'})
    assert client.post(prefix+'/type-approvals',json=payload).status_code==200
    with (tmp/tid/'report.xlsx').open('rb') as stream:tid2=upload_check(client,sid,stream)
    assert tid2!=tid
    assert client.post(prefix+'/type-approvals',json=payload).status_code==409
    assert client.get(prefix+'/type-approvals').json()['approval'] is None
    assert client.get(prefix+'/type-approvals?run='+tid).json()['approval']['decisions']=={'批发用户':'通过'}
    for task_id, decisions in [(tid, payload['decisions']), (tid2, {})]:
        book = load_workbook(BytesIO(client.get(prefix+'/exports/checks?run='+task_id).content))
        check_report_rows(book, decisions, machine_results(client, prefix, task_id))
        book.close()
    assert client.get(f'/api/tasks/{tid}/export/final').status_code==409


def test_generation_independence_switches_and_real_zero():
    agg={'0001':aggregate(source(Y='2',AA='0',AR='800',AS='0',Z='400',AB='500'))}
    rows=generate(agg,diagnostics(),{**load(),'conditions':PARAM_TEXT})
    c=rows[0]['cells']
    assert c['M']['value_text'] is None
    assert c['N']['value_text']=='2' and c['O']['value_text']=='800.00'
    assert c['Q']['value_text']=='-1000.00' and c['W']['value_text']=='0.00'
    assert c['S']['value_text'] is None and c['AO']['value_text']=='0'
    original=S.FEATURES['annual_recovery_enabled']
    try:
        S.FEATURES['annual_recovery_enabled']=True
        assert generate(agg,diagnostics(),{**load(),'conditions':PARAM_TEXT})[0]['cells']['AO']['value_text'] is None
    finally:S.FEATURES['annual_recovery_enabled']=original


def test_zero_anomalies_still_require_type_decision_and_stale_snapshot_is_atomic(flow):
    client,create,engine,tmp=flow;sid,report=create();prefix=f'/api/settlements/{sid}'
    tid=upload_check(client,sid,report)
    scope=client.get(prefix+'/type-approvals').json()
    payload=dict(task_id=tid,snapshot=scope['snapshot'],request_id=str(uuid4()),decisions={'批发用户':'通过','售电公司':'通过'})
    with Session(engine) as session,session.begin():
        r=session.scalar(select(Result).where(Result.task_id==tid,Result.column=='O').limit(1));r.reason='并发结果变更'
    assert client.post(prefix+'/type-approvals',json=payload).status_code==409
    with Session(engine) as session,session.begin():
        assert session.get(TypeApproval,tid) is None
        for r in session.scalars(select(Result).where(Result.task_id==tid)):r.status='一致'
    scope=client.get(prefix+'/type-approvals').json()
    assert all(c['inconsistent_cells']==0 for c in scope['cards']) and scope['approval'] is None
    payload['snapshot']=scope['snapshot']
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures=[executor.submit(service.save_approvals,engine,sid,tid,payload['snapshot'],payload['request_id'],payload['decisions']) for _ in range(2)]
        assert futures[0].result()==futures[1].result()
    assert client.get(prefix).json()['phase']=='approved'
    # Actual source mutations after approval block both download entry points.
    with Session(engine) as session:
        original=Path(session.scalar(select(SourceFile.path).where(SourceFile.task_id==tid,SourceFile.role=='load')))
    original.write_bytes(b'changed snapshot')
    assert client.get(prefix+'/exports/approved-original').status_code==409
    original.unlink()
    assert client.get(prefix+'/exports/approved-original').status_code==409


@pytest.mark.parametrize('kind',['未知类型',''])
def test_unknown_type_is_not_silently_approved(flow,kind):
    client,create,engine,tmp=flow;sid,report=create((kind,));prefix=f'/api/settlements/{sid}'
    tid=upload_check(client,sid,report)
    scope=client.get(prefix+'/type-approvals').json();assert scope['issues']
    payload=dict(task_id=tid,snapshot=scope['snapshot'],request_id=str(uuid4()),decisions={})
    assert client.post(prefix+'/type-approvals',json=payload).status_code==409


def test_empty_month_failure_and_restart_recovery(flow,monkeypatch):
    client,create,engine,tmp=flow
    load_file,_=workbooks(month='2026-09')
    response=client.post('/api/settlements',data={'month':'2026-10'},files={'load':('负荷.xlsx',load_file)})
    sid=response.json()['settlement_id']
    # Register for fixture cleanup via a standalone cleanup at the end.
    state=client.get('/api/settlements/'+sid).json();assert state['phase']=='failed' and '2026-10' in state['error']
    with Session(engine) as session,session.begin():session.delete(session.get(Settlement,sid))
    sid,report=create(('批发用户',))
    with Session(engine) as session,session.begin():session.get(Settlement,sid).phase='generating'
    service.recover(engine)
    assert client.get('/api/settlements/'+sid).json()['phase']=='interrupted'
    # Completed generation remains immutable despite interrupted worker recovery.
    assert client.get('/api/settlements/'+sid+'/generated').json()['stats']['subjects']==1
    class NoPool:
        def submit(self,fn,*args):pass
    monkeypatch.setattr(jobs,'pool',NoPool())
    tid=client.post('/api/settlements/'+sid+'/reports',files={'report':('报表.xlsx',report)}).json()['task_id']
    assert client.get('/api/settlements/'+sid).json()['phase']=='checking'
    monkeypatch.setattr(jobs,'pool',ImmediatePool())
    service.recover(engine)
    assert client.get('/api/settlements/'+sid).json()['phase']=='checked'


def test_new_display_preserves_per_cell_precision(flow):
    client,create,engine,tmp=flow;sid,report=create(('批发用户',))
    upload_check(client,sid,report)
    data=client.get(f'/api/settlements/{sid}/checks/subjects').json()
    h=next(r for r in data['items'][0]['results'] if r['column']=='H')
    assert h['display']=={'reported':'7.00','calculated':'7.00','difference':'0.00'}


def test_only_fields_apply_reasonable_limits_per_record(flow):
    client, create, engine, tmp = flow
    sid, report = create()
    tid = upload_check(client, sid, report)
    prefix = f'/api/settlements/{sid}/checks/'
    with Session(engine) as session, session.begin():
        for column, deltas in {'S': ('-0.005', '0.01'), 'U': ('0.033', '-0.05001'),
                               'N': ('0.0001', '-0.00010001'), 'AL': ('20', '-20'),
                               'W': ('10', '-9'), 'AD': ('0.01', '0.01'),
                               'BR': ('0.15', None), 'BO': ('0.01', '-0.01')}.items():
            records = session.scalars(select(Result).where(
                Result.task_id == tid, Result.column == column).order_by(Result.row)).all()
            for r, delta in zip(records, deltas, strict=True):
                r.status = '存在差异'
                r.reported = delta or '1'
                r.calculated = '0' if delta else None
                r.difference = D(delta) if delta else None
                r.evidence = {'difference_text': delta or '0.01', 'comparison_unavailable': delta is None}

    fields = {r['column']: r for r in client.get(prefix+'fields').json()['items']}
    for col, count in {'S': 0, 'U': 1, 'N': 1, 'AL': 0, 'W': 0, 'AD': 0, 'BR': 1, 'BO': 2}.items():
        row = fields[col]
        assert (row['consistent'], row['inconsistent'], row['different_subjects']) == (2-count, count, count)
    assert fields['S']['max_absolute_difference'] == '0.01'
    assert '含边界' in fields['S']['guidance']['comparison']
    filtered = client.get(prefix+'fields', params={'subject_type':'批发用户', 'field_search':'U'})
    assert filtered.json()['items'][0]['consistent'] == 1
    filtered = client.get(prefix+'fields', params={'subject_type':'批发用户', 'field_search':'AL'})
    assert filtered.json()['items'][0]['inconsistent'] == 1  # nonzero total
    with Session(engine) as session:
        exported = service.views(session, service.get(session, sid))['fields']
    assert next(r for r in exported if r['column'] == 'S')['inconsistent'] == 2
    totals = client.get(prefix+'totals').json()['items']
    assert next(r for r in totals if r['column'] == 'W')['different_subjects'] == 2
    subject_columns = client.get(prefix+'subjects').json()['columns']
    assert next(r for r in subject_columns if r['column'] == 'S')['inconsistent'] == 2


def test_field_search_narrows_totals_fields_and_subject_columns(flow):
    client,create,engine,tmp=flow;sid,report=create(('批发用户',))
    upload_check(client,sid,report);prefix=f'/api/settlements/{sid}/checks'
    # An exact column letter matches that single field in every view.
    assert [r['column'] for r in client.get(prefix+'/totals?field_search=bo').json()['items']]==['BO']
    assert [r['column'] for r in client.get(prefix+'/fields?field_search=bp').json()['items']]==['BP']
    # A field name narrows to every field whose name contains it.
    by_name=client.get(prefix+'/fields?field_search=购电费').json()['items']
    assert by_name and all('购电费' in r['name'] for r in by_name) and len(by_name)>1
    # Subject rows stay paginated and keep only the matched field columns.
    subjects=client.get(prefix+'/subjects?field_search=bp&limit=10').json()
    assert subjects['total']==1 and {r['column'] for r in subjects['items'][0]['results']}=={'BP'}
    # An unmatched query returns empty results instead of silently ignoring the box.
    assert client.get(prefix+'/fields?field_search=zzz').json()['items']==[]
    assert client.get(prefix+'/totals?field_search=zzz').json()['items']==[]
    assert client.get(prefix+'/subjects?field_search=zzz').json()['total']==0


def test_subject_type_filter_applies_to_every_view(flow):
    client,create,engine,tmp=flow;sid,report=create(('批发用户','售电公司'))
    upload_check(client,sid,report);prefix=f'/api/settlements/{sid}/checks'
    # The type selector narrows totals, field counts and subject rows alike.
    totals=client.get(prefix+'/totals?subject_type=批发用户').json()
    assert len(totals['items'])==18 and all(r['subjects']==1 for r in totals['items'])
    assert totals['scope']['subject_type']=='批发用户' and totals['scope']['subjects']==1
    fields=client.get(prefix+'/fields?subject_type=售电公司').json()['items']
    assert all(r['subjects']==1 for r in fields)
    subjects=client.get(prefix+'/subjects?subject_type=售电公司').json()
    assert subjects['total']==1 and subjects['items'][0]['subject_type']=='售电公司'
    # Type filtering and the field search combine in one request.
    combined=client.get(prefix+'/fields?subject_type=售电公司&field_search=bo').json()['items']
    assert [r['column'] for r in combined]==['BO'] and combined[0]['subjects']==1


def test_check_views_only_serialize_visible_subject_page(flow, monkeypatch):
    client,create,engine,tmp=flow;sid,report=create()
    upload_check(client,sid,report);prefix=f'/api/settlements/{sid}/checks'
    serialize=service.result_data
    seen=[]
    def track(result, **kwargs):
        seen.append(result.id)
        return serialize(result, **kwargs)
    monkeypatch.setattr(service,'result_data',track)
    for view in ('totals','fields'):
        response=client.get(prefix+'/'+view)
        assert response.status_code==200
        assert not seen, 'Summary views must not serialize discarded subject details'
    first=client.get(prefix+'/subjects?limit=1').json()
    assert len(seen)==72
    seen.clear()
    second=client.get(prefix+'/subjects?limit=1&offset=1&compact=true').json()
    assert len(seen)==72 and second['total']==2
    assert first['items'][0]['code']!=second['items'][0]['code']
    assert first['columns']==second['columns'], 'Matrix columns must cover the full scope across pages'
    full=client.get(prefix+'/subjects?limit=1&offset=1').json()
    for brief,detail in zip(second['items'][0]['results'],full['items'][0]['results']):
        assert 'evidence' not in brief
        assert brief=={key:detail[key] for key in brief}
    rid=second['items'][0]['results'][0]['id']
    detail=client.get(f"/api/tasks/{second['task_id']}/results/{rid}?include_algorithm=true").json()
    assert detail['result']['evidence'], 'Evidence remains available on demand'
    seen.clear()
    assert client.get(prefix+'/subjects?offset=10').json()['items']==[]
    assert not seen


def test_check_view_projection_matches_full_export_and_drill_scope(flow):
    client,create,engine,tmp=flow;sid,report=create()
    upload_check(client,sid,report);prefix=f'/api/settlements/{sid}/checks'
    with Session(engine) as session:
        full=service.views(session,service.get(session,sid))
    for view in ('totals','fields','subjects'):
        response=client.get(prefix+'/'+view).json()
        if view == 'fields':
            # This fixture has no differences inside a limit. Only the page's rule text changes.
            for row, original in zip(response['items'], full[view], strict=True):
                if row['guidance']['comparison'] != original['guidance']['comparison']:
                    assert '合理差异上限' in row['guidance']['comparison']
                    row['guidance']['comparison'] = original['guidance']['comparison']
        assert response['items']==full[view]
        assert response['field_total']==72
    # Drilling a column filters subjects before pagination; columns still describe
    # all matching rows, rather than the current page alone.
    response=client.get(prefix+'/subjects?differences_only=true&column=BO&limit=1').json()
    expected=[{**s,'results':[r for r in s['results'] if r['column']=='BO']} for s in full['subjects']]
    expected=[s for s in expected if any(r['display_status']!='一致' for r in s['results'])]
    assert response['total']==len(expected)
    assert response['items']==expected[:1]


def test_aggregation_cancellation_missing_and_market_conflicts():
    from types import SimpleNamespace as NS
    def result(row,reported,calculated,status='存在差异'):
        return NS(id=row,sheet='sheet1',row=row,reported=reported,calculated=calculated,status=status,
            difference=None,evidence={'comparison_reported':reported,'difference_text':str(D(reported)-D(calculated)) if calculated is not None else None},check_type='independent')
    rules={r['column']:r for r in load()['rules']}
    data=service.aggregate(rules['BO'],[result(2,'10','9'),result(3,'10','11')],2)
    assert data['difference']=='0' and data['different_subjects']==2 and data['max_absolute_difference']=='1'
    missing=service.aggregate(rules['BO'],[result(2,'10','9'),result(3,'10',None)],2)
    assert not missing['complete'] and missing['reported'] is None
    conflict=service.aggregate(rules['AD'],[result(2,'10','9'),result(3,'11','9')],2)
    assert not conflict['complete'] and '冲突' in conflict['reason']


def test_summary_counts_report_blanks_as_zero_but_keeps_missing_sources():
    from types import SimpleNamespace as NS
    from copy import deepcopy
    def record(row, reported, calculated, evidence):
        return NS(id=row, sheet='sheet1', row=row, reported=reported, calculated=calculated,
                  status='一致', difference=None, evidence=evidence, check_type='independent')
    rules={r['column']:r for r in load()['rules']}
    records=[record(2,'10','10',{}),record(3,None,None,{'blank_report':True}),
             record(4,'  ',None,{'blank':True})]
    before=deepcopy([vars(r) for r in records])
    total=service.aggregate(rules['R'],records,3)
    assert total['complete'] and total['comparable_subjects']==3
    assert total['reported']==total['calculated']=='10' and total['difference']=='0'
    assert total['blank_as_zero_subjects']==2 and total['reason']==''
    assert [vars(r) for r in records]==before
    # Retain an actual calculated value rather than replacing a nonzero value with zero.
    computed=service.aggregate(rules['R'],[record(2,None,None,{'blank_report':True,'computed_but_blank':'3.25'})],1)
    assert computed['reported']=='0' and computed['calculated']=='3.25' and computed['difference']=='-3.25'
    # Zero-denominator price cells skipped due to an empty report no longer count as missing rows.
    price=service.aggregate(rules['S'],[record(2,None,None,{'blank_report':True})],1)
    assert price['complete'] and price['reason']=='' and price['aggregation']=='不加总'
    for evidence in ({},{'blank_report':True,'comparison_unavailable':True},
                     {'blank_report':True,'required_input':True}):
        missing=service.aggregate(rules['R'],[record(2,None,None,evidence)],1)
        assert not missing['complete'] and missing['blank_as_zero_subjects']==0
    invalid=service.aggregate(rules['R'],[record(2,'#VALUE!',None,{'blank_report':True})],1)
    assert not invalid['complete']
    required=service.aggregate(rules['I'],[record(2,None,None,{'blank_report':True})],1)
    assert not required['complete']

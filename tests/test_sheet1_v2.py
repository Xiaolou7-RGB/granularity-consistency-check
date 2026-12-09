"""T01 and T04–T11 boundaries. All data in this file is synthetic."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D, localcontext
from pathlib import Path
from hashlib import sha256
from io import BytesIO
import json
import pytest
from openpyxl import load_workbook
from app.rules.catalog import from_excel, load, effective_version
from app.rules.v2 import Computation, calculate
from app.services.importer_v2 import Aggregate, recovery
from app.ingest.excel import Cell
from app.services.importer import encode_cells

def source(**changes):
    values={c:'0' for c in ('G','I','J','L','AC','AE','AF','AH','AI','AK','AL','AN','AO','AQ','Y','Z','AA','AB')}
    values.update(A='测试主体',B='0001',C='售电公司',**changes)
    return {c:Cell(c+'2',D(v) if c not in ('A','B','C') and v is not None else v,str(v) if v is not None else None,'n' if c not in ('A','B','C') else 's') for c,v in values.items()}

def dataset(rows=None,options=None,**target):
    a=Aggregate(options)
    for i,row in enumerate(rows or [source(Y='2',AA='3')],2):a.add(i,row)
    diag=dict(schema='sheet1-v2',month='2026-10',conditions=options or {},catalog=load(),load={'quality_failures':{}},report={})
    values={r['column']:Cell(r['column']+'2',D(0),'0','n') for r in load()['rules']}
    values.update({c:Cell(c+'2',v,v,'s') for c,v in dict(B='0001',C='测试主体',D='售电公司',E='普通',F='2026-10').items()})
    values['A']=Cell('A2',D(1),'1','n')
    for c,v in target.items():values[c]=Cell(c+'2',D(v) if v is not None else None,v,'n')
    subjects=[dict(row=2,code='0001',name='测试主体',cells=encode_cells(values))]
    return subjects,{'0001':a},diag

def run(data):
    s,a,d=data
    results,_=calculate('synthetic',s,a,{},[],None,d)
    return {(r['rule_id'],r['check_type']):r for r in results}

def test_t01_sheet1_only_and_content_version(tmp_path):
    path=Path('docs/颗粒度表字段规则梳理_补充颗粒度表核验版.xlsx')
    assert sha256(path.read_bytes()).hexdigest()=='8a4fc242614856ca1c34da4048f87d68e1e789addb435681eb2892587dbccbe6'
    wb=load_workbook(path)
    for ws in list(wb):
        if ws.title!='Sheet1':wb.remove(ws)
    only=tmp_path/'only.xlsx';wb.save(only)
    original=from_excel(path)
    assert [asdict(r) for r in original]==[asdict(r) for r in from_excel(only)]==load()['rules']
    assert effective_version([asdict(r) for r in original])==effective_version([asdict(r) for r in from_excel(only)])==load()['version']
    assert sorted(Counter(r.capability for r in original).values())==[1,1,1,7,8,21,33]
    before=json.dumps([asdict(r) for r in original],sort_keys=True)
    for cell in ('M8','N8'):
        wb['Sheet1'][cell]=wb['Sheet1'][cell].value+' 修改'
        wb.save(only)
        after=json.dumps([asdict(r) for r in from_excel(only)],sort_keys=True)
        assert sha256(before.encode()).digest()!=sha256(after.encode()).digest()
        assert effective_version([asdict(r) for r in from_excel(only)])!=load()['version']
    wb.close()

def test_t04_t05_t06_independent_and_auxiliary_no_target_pollution():
    a=run(dataset(I='3',N='2',P='1',H='4',J='1'))
    b=run(dataset(I='4',N='2',P='1',H='4',J='1'))
    assert a['R09','independent']['calculated']==b['R09','independent']['calculated']=='3'
    assert D(b['R09','independent']['difference'])==1
    assert D(b['R10','auxiliary_relation']['difference'])==1
    assert a['R16','independent']['calculated']==b['R16','independent']['calculated']=='1'
    assert D(b['R16','auxiliary_relation']['difference'])==-1
    assert a['R10','auxiliary_relation']['evidence']['comparison_label']=='仅表内勾稽一致'
    assert not any(k in a for k in [('R08','auxiliary_relation'),('R09','auxiliary_relation'),('R14','auxiliary_relation')])

def test_t07_pairs_candidate_single_missing_zero_and_missing_slot():
    data=dataset([source(AC='7.5',AE='4125'),source(AC=None,AE=None)],S='550')
    r=run(data)['R19','available_value_comparison']
    assert D(r['calculated'])==550 and r['status']=='一致'
    assert r['difference']==0 and 'candidate' not in r['evidence']
    assert r['evidence']['source_gap'] and r['evidence']['level']=='已有数据核验'
    assert r['evidence']['pairs']['AC']['double_blank']==1
    one=run(dataset([source(AC='2',AE='100'),source(AC=None,AE='180')]))['R19','available_value_comparison']
    assert D(one['calculated'])==50 and one['evidence']['pairs']['AC']['single_missing']==1
    assert one['status']=='存在差异' and one['difference']==-50
    zero=run(dataset([source(AC='0',AE='0')]))['R19','independent']
    assert zero['calculated'] is None and '零分母' in zero['reason']
    data[2]['load']['quality_failures']={'0001':{'missing':['一个完整时点']}}
    assert run(data)['R19','independent']['calculated'] is None

@pytest.mark.parametrize('reported,status,difference',[
    ('1001946.695','一致',D(0)),
    ('1001947.695','存在差异',D(1)),
    (None,'依据不足',None),
])
def test_r25_available_value_compares_despite_contract_gaps(reported,status,difference):
    s,a,d=dataset([source(G='1001946.695',AC=None,AE=None)],Y=reported)
    results,coverage=calculate('synthetic',s,a,{},[],None,d)
    r=next(r for r in results if r['rule_id']=='R25')
    assert r['check_type']=='available_value_comparison' and r['status']==status
    assert D(r['calculated'])==D('1001946.695') and r['difference']==difference
    assert r['evidence']['source_gap'] and 'candidate' not in r['evidence']
    assert not Computation(a,d).compute('0001','Y').formal
    assert next(r for r in results if r['rule_id']=='R26' and r['check_type']=='auxiliary_relation')['evidence']['independent_gap']
    assert coverage['available_value_comparisons']>0


def test_no_usable_records_or_incomparable_clues_do_not_compare_with_zero():
    rows=[source(**{c:None for c in ('G','I','J','L','AC','AE','AF','AH','AI','AK','AL','AN','AO','AQ','Y','Z')})]
    rs=run(dataset(rows,Y='0',O='0',AS='10',AR='2'))
    for rule in ('R25','R15'):
        r=rs[rule,'independent']
        assert r['status']=='依据不足' and r['calculated'] is None and r['difference'] is None
        assert 'candidate' not in r['evidence']
    clue=rs['R45','price_clue']
    assert clue['status']=='依据不足' and clue['calculated'] is None and D(clue['evidence']['candidate'])==5


def test_t08_contract_amounts_and_signed_sales():
    rows=[source(AC='2',AE='100',AF='-2',AH='-100'),source(AC='3',AE='180',AF='-3',AH='-180')]
    result=run(dataset(rows,S='56',T='-5',U='56'))
    assert result['R19','independent']['calculated']=='56'
    assert result['R20','independent']['calculated']=='-5'
    assert result['R21','independent']['calculated']=='56'
    for row in rows:
        for col in ('AD','AG'):row[col]=Cell(col+'2',D('9999'),'9999','n')
    changed=run(dataset(rows,S='56',T='-5',U='56'))
    assert changed['R19','independent']['calculated']==result['R19','independent']['calculated']
    assert changed['R21','independent']['calculated']==result['R21','independent']['calculated']

def test_t10_full_side_is_computed_once_not_sum_of_display_values():
    options={'market_scope_confirmed':True,'price_state':'processed'}
    s,a,d=dataset([source(AA='2')],options,L='5',I='2')
    b=Aggregate(options);row=source(AA='3');b.add(4,row)
    from copy import deepcopy
    second=deepcopy(s[0]);second.update(row=3,code='0002');second['cells']['I']['value']='3'
    a['0002']=b;s.append(second)
    results,_=calculate('synthetic',s,a,{},[],None,d)
    ls=[r for r in results if r['rule_id']=='R12']
    assert all(D(r['calculated'])==5 for r in ls)
    assert Computation(a,d).compute('0001','L').amount==5

def test_new_r37_parameter_boundaries_and_explicit_units():
    parameters={k:dict(value=v,month='2026-10',source='合成正式参数') for k,v in [('monthly_price','397.575'),('spot_price','469.816'),('contract_upper','1.1'),('contract_multiple','1.05')]}
    for q,expected in [('110','0.00'),('110.001','0.08')]:
        rs=run(dataset([source(G=q,AA='100')],{'parameters':parameters},AK=expected))
        assert D(rs['R37','independent']['calculated'])==D(expected)
        assert rs['R09','independent']['unit']=='MWh'

def test_t09_price_state_rounding_and_clearing_columns_isolated():
    rows=[source(Y='.5000',Z='1.01',AA='0',AB='1.01')]*2
    unknown=run(dataset(rows,O='1.02'))['R15','available_value_comparison']
    assert unknown['status']=='一致' and unknown['calculated']=='1.02' and unknown['difference']==0
    confirmed=run(dataset(rows,{'price_state':'processed'},O='1.02',Q='-1.02'))
    assert confirmed['R15','independent']['status']=='一致'
    assert confirmed['R17','independent']['calculated']=='-1.02'
    for row in rows:
        for c in ('AR','AS','AT'):row[c]=Cell(c+'2',D('999999'),'999999','n')
    assert run(dataset(rows,{'price_state':'processed'},O='1.02'))['R15','independent']['calculated']=='1.02'
    assert recovery(D('1.10'),D('1'),D('1'),D('2'))==0
    assert recovery(D('.90'),D('1'),D('2'),D('1'))==0
    assert recovery(D('2'),D('1'),D('1'),D('2'))==D('.95')
    assert recovery(D('0'),D('1'),D('2'),D('1'))==D('.95')
    assert recovery(D('1.10001'),D('1'),D('1'),D('2'))==0

def test_t10_parameters_scope_and_r41_branches():
    s,a,d=dataset([source(G='1',I='100')])
    c=Computation(a,d)
    assert 'monthly_price' in c.compute('0001','AO').reason
    assert c.compute('0001','X').reason and c.compute('0001','X').amount==100
    def opts(annual,monthly):return {'parameters':{k:dict(value=v,month='2026-10',source='合成正式参数') for k,v in [('annual_price',annual),('monthly_price',monthly)]}}
    for annual,monthly,expected in [('200','300',D(0)),('400','300',D('210'))]:
        s,a,d=dataset([source(G='1',AA='5')],opts(annual,monthly))
        assert Computation(a,d).compute('0001','AO').amount==expected
    with pytest.raises(ValueError,match='contract_upper'):c.param('contract_upper')

def test_t11_relationship_bounds_zero_and_precision():
    r=run(dataset(V='8',Y='4',AT='1',I='0',AA='1',H=None,BO='8'))
    assert D(r['R22','auxiliary_relation']['difference'])==3
    assert r['R26','auxiliary_relation']['evidence']['business_anomaly']
    assert r['R28','auxiliary_relation']['evidence']['business_anomaly']
    assert r['R70','auxiliary_relation']['calculated'] is None
    assert '绿电' in r['R44','auxiliary_relation']['reason']
    z=run(dataset(H='0',I='4',BO='8'))['R70','auxiliary_relation']
    assert z['calculated'] is None and '不能回退I' in z['reason']
    valid=run(dataset(options={'green_scope_confirmed':True},AQ='10',AR='9'))['R44','green_bound']
    assert valid['status']=='一致' and valid['evidence']['level']=='表内勾稽'

def test_missing_report_keys_and_duplicate_grain_do_not_drop_cells():
    s,a,d=dataset()
    s[0]['code']='';s[0]['cells']['B']['value']=None
    results,coverage=calculate('synthetic',s,a,{},[],None,d)
    assert coverage['cell_count']==72 and all(r['status']=='依据不足' for r in results)
    s[0]['code']='0001';s.append({**s[0],'row':3})
    results,coverage=calculate('synthetic',s,a,{},[],None,d)
    assert coverage['cell_count']==144 and not any(r['calculated'] for r in results)

def test_t13_supplement_runs_without_independent_evidence():
    rs=run(dataset(H='100',AY='2',BB='3',G='105',I='90',J='10'))
    for rule in ('R07','R10'):
        result=rs[rule,'auxiliary_relation']
        assert result['status']=='一致'
        assert result['evidence']['comparison_label']=='仅表内勾稽一致'
        assert result['evidence']['independent_gap']
        assert (rule,'independent') not in rs

def test_t14_supplement_difference_is_approvable():
    rs=run(dataset(H='100',AY='2',BB='3',G='106',I='90',J='11'))
    for rule,expected in [('R07','105'),('R10','10')]:
        result=rs[rule,'auxiliary_relation']
        assert result['status']=='存在差异' and D(result['calculated'])==D(expected) and result['difference']==1
        assert (rule,'independent') not in rs

def test_t15_both_paths_missing_show_separate_causes():
    rs=run(dataset(H='100',AY=None,BB='3',G='105',I='90',J='10'))
    r7=rs['R07','auxiliary_relation']
    assert r7['status']=='依据不足' and r7['calculated'] is None and 'AY' in r7['evidence']['auxiliary_gap']
    assert '退补' in r7['evidence']['independent_gap']
    r11=rs['R11','mixed_adjustment']
    assert r11['status']=='一致' and r11['difference']==0
    assert '价格处理未确认' in r11['evidence']['source_gap'] and '月度计量' in r11['evidence']['independent_gap']


def test_t13_t15_mysql_grid_approvals_and_export_share_effective_results(tmp_path,monkeypatch):
    from uuid import uuid4
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sqlalchemy import insert
    from sqlalchemy.orm import Session
    from openpyxl import Workbook
    from app.api import router
    from app.config import settings
    from app.storage.db import engine_for
    from app.storage.models import Task,Result,Subject,SourceFile
    from app.ingest.excel import fingerprint
    from sqlalchemy.engine import make_url
    assert make_url(settings.test_database_url).database!=make_url(settings.database_url).database
    engine=engine_for(settings.test_database_url)
    monkeypatch.setattr(settings,'data_dir',tmp_path)
    app=FastAPI();app.include_router(router);app.state.engine=engine
    with TestClient(app) as client:
        for g,j,ay,status in [('105','10','2','一致'),('106','11','2','不一致'),('105','10',None,'依据不足')]:
            y='1001946.695' if status=='一致' else '1001947.695' if status=='不一致' else None
            tid=str(uuid4());s,a,d=dataset([source(G='1001946.695',AC=None,AE=None)],H='100',AY=ay,BB='3',G=g,I='90',J=j,Y=y)
            results,coverage=calculate(tid,s,a,{},[],None,d)
            directory=tmp_path/tid;directory.mkdir()
            (directory/'rules.json').write_text(json.dumps(load(),ensure_ascii=False),encoding='utf-8')
            wb=Workbook();ws=wb.active;ws.title='sheet1'
            ws.append([r['name'] for r in load()['rules']]);ws.append([s[0]['cells'][r['column']]['value'] for r in load()['rules']]);wb.save(directory/'report.xlsx');wb.close()
            with Session(engine) as session,session.begin():
                session.add(Task(id=tid,month='2026-10',adjustment_version='T13-T15合成验收',phase='completed',rule_version=load()['version'],implementation_version='synthetic',coverage=coverage));session.flush()
                session.execute(insert(Subject),[{**s[0], 'task_id':tid,'sheet':'sheet1'}])
                session.execute(insert(Result),results)
                session.add(SourceFile(task_id=tid,role='report',name='合成.xlsx',path=str(directory/'report.xlsx'),sha256=fingerprint(directory/'report.xlsx')))
            grid=client.get(f'/api/tasks/{tid}/grid',params={'fields':'R07'}).json()
            assert grid['items'][0]['cells']['R07']['state']==status
            assert grid['items'][0]['cells']['R07']['verification_methods']==['颗粒表核验']
            r7=client.get(f'/api/tasks/{tid}/results',params={'rule':'R07'}).json()['items']
            assert len(r7)==1 and r7[0]['display_status']==status
            detail=client.get(f"/api/tasks/{tid}/results/{r7[0]['id']}",params={'include_review':True}).json()
            assert detail['result']['evidence']['independent_gap']
            assert detail['result']['verification_method']=='颗粒表核验'
            decision=client.post(f'/api/tasks/{tid}/reviews',json={'request_id':str(uuid4()),'result_id':r7[0]['id'],'decision':'通过'})
            assert decision.status_code==(422 if status=='一致' else 200)
            groups=client.get(f'/api/tasks/{tid}/approval-groups').json()['items']
            assert not any(x['rule_id']=='R07' for x in groups)
            cell=client.get(f'/api/tasks/{tid}/grid',params={'fields':'R25'}).json()['items'][0]['cells']['R25']
            assert cell['state']==status
            assert cell['verification_methods']==['负荷侧基础数据核验']
            r25=client.get(f'/api/tasks/{tid}/results',params={'rule':'R25'}).json()['items']
            assert len(r25)==1 and r25[0]['display_status']==status and r25[0]['candidate'] is None
            assert D(r25[0]['calculated'])==D('1001946.695')
            assert any(x['rule_id']=='R25' for x in groups)==(status!='一致')
            detail=client.get(f"/api/tasks/{tid}/results/{r25[0]['id']}",params={'include_review':True}).json()
            assert detail['approval']==('无需人工审批' if status=='一致' else '待审批')
            assert detail['result']['verification_method']=='负荷侧基础数据核验'
            assert any('只把量和电费都齐全的记录' in p for p in detail['paragraphs'])
            combined=client.get(f'/api/tasks/{tid}/grid',params={'fields':'R16'}).json()['items'][0]['cells']['R16']
            assert combined['verification_methods']==['负荷侧基础数据核验','颗粒表核验']
            decision=client.post(f'/api/tasks/{tid}/reviews',json={'request_id':str(uuid4()),'result_id':r25[0]['id'],'decision':'通过'})
            assert decision.status_code==(422 if status=='一致' else 200)
            exported=client.get(f'/api/tasks/{tid}/export');assert exported.status_code==200
            wb=load_workbook(BytesIO(exported.content),read_only=True,data_only=True)
            field={rule['id']:rule['name'] for rule in load()['rules']}
            rows=list(wb['核对差异明细'].iter_rows(values_only=True))
            assert rows[0][:10]==('主体编码','市场主体','结算月份','颗粒度字段','颗粒度位置','当前结论','审批结论','颗粒度原值','本次核算/对照值','差额（颗粒度原值−本次核算值）')
            # 审批通过后对外结论按最终结论展示：异常项经人工认可即视为一致。
            expected_final = '一致'
            expected_decision = '无需人工审批' if status=='一致' else '通过'
            r=next(row for row in rows if row[3]==field['R07'])
            assert r[5]==expected_final and r[6]==expected_decision
            assert ('缺口' in r[10] if status=='依据不足' else '表内勾稽' in r[10])
            r25=next(row for row in rows if row[3]==field['R25'])
            assert r25[5]==expected_final and r25[6]==expected_decision
            assert '现有可用数据' in r25[10] and D(str(r25[8]))==D('1001946.695')
            assert (r25[9] is None)==(status=='依据不足')
            wb.close()
    engine.dispose()

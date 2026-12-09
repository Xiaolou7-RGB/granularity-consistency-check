"""Measured October acceptance through HTTP and the independent MySQL database."""
import argparse,json,sys,time
from contextlib import ExitStack
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED
import xml.etree.ElementTree as ET
import httpx
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.storage.db import engine_for
from app.storage.models import Task,Result,SourceFile
from app.ingest.excel import fingerprint

def checked(r):
    assert r.is_success,(r.status_code,r.text[:1500])
    return r.json()

def modify_copy(source,target):
    ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with ZipFile(source) as zin,ZipFile(target,'w',ZIP_DEFLATED) as zout:
        for part in zin.infolist():
            body=zin.read(part.filename)
            if part.filename=='xl/worksheets/sheet1.xml':
                root=ET.fromstring(body);cell=next(c for c in root.iter(ns+'c') if c.get('r')=='I9');v=cell.find(ns+'v');v.text=str(D(v.text)+1)
                body=ET.tostring(root,encoding='utf-8',xml_declaration=True)
            zout.writestr(part,body)

def execute(client,paths,tid=None):
    start=time.perf_counter()
    if tid is None:
        with ExitStack() as stack:
            files={r:(p.name,stack.enter_context(p.open('rb'))) for r,p in paths.items()}
            tid=checked(client.post('/api/tasks',data={'month':'2026-10'},files=files))['task_id']
        checked(client.post(f'/api/tasks/{tid}/start'))
        print('Started '+tid,flush=True)
    while True:
        task=checked(client.get(f'/api/tasks/{tid}',params={'include_diagnostics':'false'}))
        if task['phase']=='completed':break
        assert task['phase'] not in ('failed','interrupted'),task
        time.sleep(1)
    task=checked(client.get(f'/api/tasks/{tid}'))
    assert {f['role'] for f in task['files']}=={'report','load'}
    assert task['coverage']['cell_count']==8424
    diag=task['diagnostics'];assert diag['report']['subjects']==117 and diag['report']['total_rows']==[119,120,121]
    assert diag['load']['subjects']==116 and diag['load']['records']==diag['load']['unique_keys']==172608
    assert any(s['row']==116 for s in diag['missing_load_subjects'])
    row9=checked(client.get(f'/api/tasks/{tid}/results',params={'row':9,'limit':500}))['items']
    by={(r['rule_id'],r['check_type']):r for r in row9}
    changed=paths['report'].name=='modified-v2.xlsx'
    assert D(by['R09','independent']['calculated'])==D('55926.0580')
    assert D(by['R09','independent']['difference'])==D('97.714' if changed else '96.714')
    assert D(by['R10','auxiliary_relation']['calculated'])==D('5.044' if changed else '6.044')
    assert D(by['R10','auxiliary_relation']['difference'])==int(changed)
    assert D(by['R14','independent']['calculated'])==D('56605.670')
    assert D(by['R16','independent']['calculated'])==D('-679.612')
    assert D(by['R16','independent']['difference'])==D('96.714')
    assert D(by['R16','auxiliary_relation']['calculated'])==D('-581.898' if changed else '-582.898')
    assert D(by['R16','auxiliary_relation']['difference'])==(-1 if changed else 0)
    r19=by['R19','available_value_comparison'];pair=r19['evidence']['pairs']['AC']
    assert (pair['valid'],pair['double_blank'],pair['single_missing'])==(2,1486,0)
    assert D(r19['calculated'])==550 and D(r19['difference'])==D(r19['reported'])-550
    assert r19['status']==('一致' if D(r19['reported'])==550 else '存在差异') and r19['candidate'] is None
    assert pair['valid_examples']==[['AC114914','AE114914'],['AC114915','AE114915']]
    rid=by['R09','independent']['id']
    evidence=checked(client.get(f'/api/tasks/{tid}/results/{rid}/evidence'));assert evidence['total']==1488
    ai=checked(client.post(f'/api/tasks/{tid}/results/{rid}/explain'))
    assert '原表比计算结果多' in ai['text'] and '逻辑表' not in ai['text']
    assert client.get(f'/api/tasks/{tid}/export/final').status_code==409
    exported=client.get(f'/api/tasks/{tid}/export');assert exported.status_code==200,exported.text[:500] if exported.status_code!=200 else ''
    book=load_workbook(settings.data_dir/tid/'核验结果.xlsx',read_only=True,data_only=True)
    rows=list(book['逐项结果与依据'].iter_rows(values_only=True));assert len(rows)-1==task['coverage']['subcheck_count']
    item=next(r for r in rows[1:] if r[3]=='sheet1!I9' and r[5]=='independent')
    assert D(item[8])==D(by['R09','independent']['difference']) and item[22]=='reported - expected'
    book.close()
    return dict(task_id=tid,rule_version=task['rule_version'],implementation_version=task['implementation_version'],coverage=task['coverage'],source_files=task['files'],report=diag['report'],load={k:diag['load'][k] for k in ('subjects','records','unique_keys')},parameter_clues=diag['parameter_clues'],row9=row9,elapsed_seconds=round(time.perf_counter()-start,3),detail_export_rows=len(rows)-1)

def approval_acceptance(client,original):
    tid=original['task_id'];rows=original['row9'];rid=next(r['id'] for r in rows if r['rule_id']=='R09' and r['check_type']=='independent')
    groups=checked(client.get(f'/api/tasks/{tid}/approval-groups'))
    preview=checked(client.post(f'/api/tasks/{tid}/approval-batches/preview',json={'group_ids':[g['id'] for g in groups['items']]}))
    body=dict(request_id=str(uuid4()),result_id=rid,decision='不通过',comment='独立测试库验收操作，非业务审批')
    one=checked(client.post(f'/api/tasks/{tid}/reviews',json=body));assert checked(client.post(f'/api/tasks/{tid}/reviews',json=body))['id']==one['id']
    stale=dict(request_id=str(uuid4()),result_ids=preview['result_ids'],snapshot=preview['snapshot'],decision='通过',comment='验收')
    assert client.post(f'/api/tasks/{tid}/reviews/batch',json=stale).status_code==409
    assert client.get(f'/api/tasks/{tid}/export/final').status_code==409
    body.update(request_id=str(uuid4()),decision='通过');checked(client.post(f'/api/tasks/{tid}/reviews',json=body))
    groups=checked(client.get(f'/api/tasks/{tid}/approval-groups'))
    preview=checked(client.post(f'/api/tasks/{tid}/approval-batches/preview',json={'group_ids':[g['id'] for g in groups['items']]}))
    body=dict(request_id=str(uuid4()),result_ids=preview['result_ids'],snapshot=preview['snapshot'],decision='通过',comment='独立测试库全量放行验收，非生产业务认可')
    saved=checked(client.post(f'/api/tasks/{tid}/reviews/batch',json=body));assert checked(client.post(f'/api/tasks/{tid}/reviews/batch',json=body))['replayed']
    final=client.get(f'/api/tasks/{tid}/export/final');assert final.status_code==200,final.text[:500]
    actual=sha256(final.content).hexdigest();expected=next(f['sha256'] for f in original['source_files'] if f['role']=='report');assert actual==expected
    assert 'no-store' in final.headers['cache-control']
    return dict(single_idempotent=True,stale_batch_http=409,rejected_final_http=409,batch=saved,final_sha256=actual,final_http=200)

def legacy_acceptance(client):
    engine=engine_for(settings.test_database_url)
    with Session(engine) as s:
        ids=s.scalars(select(SourceFile.task_id).where(SourceFile.role=='settlement')).all()
        for tid in ids:
            task=s.get(Task,tid)
            if not task or task.phase!='completed' or not (settings.data_dir/tid/'rules.json').is_file():continue
            r=s.scalar(select(Result).where(Result.task_id==tid,Result.row==9,Result.rule_id=='R09',Result.check_type=='source_sum'))
            if r and r.difference==D('-96.714'):
                actual=checked(client.get(f'/api/tasks/{tid}/results/{r.id}'))['result']
                assert D(actual['difference'])==D('-96.714')
                return dict(task_id=tid,result_id=r.id,difference=actual['difference'],direction='expected - reported',source_roles=3)
    raise AssertionError('没有可验证的旧三表任务')

def main():
    p=argparse.ArgumentParser();p.add_argument('--base',default='http://127.0.0.1:8001');p.add_argument('--resume-original');p.add_argument('--output',default='reports/acceptance-v2.json');args=p.parse_args()
    root=Path('..');paths={'report':root/'10月最小颗粒度报表（日清电量调整后）.xlsx','load':root/'负荷侧基础数据导出2026-10-01_2026-10-31.xlsx'}
    original_hashes={k:fingerprint(v) for k,v in paths.items()};output=Path(args.output);record={}
    def save():output.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    with httpx.Client(base_url=args.base,timeout=240,trust_env=False) as client:
        record['legacy']=legacy_acceptance(client);save()
        record['original']=execute(client,paths,args.resume_original);save()
        changed=Path('reports/modified-v2.xlsx');modify_copy(paths['report'],changed)
        record['modified']=execute(client,{**paths,'report':changed});save()
        record['approvals']=approval_acceptance(client,record['original']);save()
    assert original_hashes=={k:fingerprint(v) for k,v in paths.items()}
    record['source_unchanged']=True;record['passed']=['T02','T03','T04','T05','T06','T07(real)','T12'];save()
    print('REAL ACCEPTANCE PASSED '+str(output.resolve()),flush=True)
if __name__=='__main__':main()

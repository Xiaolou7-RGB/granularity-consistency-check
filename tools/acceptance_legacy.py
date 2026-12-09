"""Real-input acceptance via the public upload/start/result/review/export API.

Uses an independent MySQL database. No production task or original is edited.
"""
import sys
sys.path.insert(0,str(__import__('pathlib').Path(__file__).resolve().parents[1]))
from pathlib import Path
from contextlib import ExitStack
from decimal import Decimal
from uuid import uuid4
import argparse,json,time,re
from zipfile import ZipFile,ZIP_DEFLATED
import psutil
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.engine import make_url
from app.config import settings
from app.storage.db import engine_for
from app.ingest.excel import fingerprint
import app.main as main

def checked(response):
    if response.status_code>=400: raise AssertionError(f'{response.status_code}: {response.text[:1000]}')
    return response.json()

def modify_copy(source,target):
    with ZipFile(source) as zin,ZipFile(target,'w',ZIP_DEFLATED) as zout:
        for part in zin.infolist():
            b=zin.read(part.filename)
            if part.filename=='xl/worksheets/sheet1.xml':
                pattern=rb'(<c\b[^>]*\br="I9"[^>]*>.*?<v>)([^<]+)(</v>)'
                b,count=re.subn(pattern,lambda m:m[1]+str(Decimal(m[2].decode())+Decimal('1.000')).encode()+m[3],b,flags=re.S)
                assert count==1
            zout.writestr(part,b)

def execute(client,paths,label,resume=None):
    process=psutil.Process(); peak=process.memory_info().rss; start=time.perf_counter()
    if resume: tid=resume
    else:
        with ExitStack() as stack:
            files={r:(p.name,stack.enter_context(p.open('rb')),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') for r,p in paths.items()}
            tid=checked(client.post('/api/tasks',data={'month':'2026-10','adjustment_version':'十月日清调整同版 · '+label},files=files))['task_id']
    print(f'{label}: {tid} uploaded',flush=True)
    if not resume: checked(client.post(f'/api/tasks/{tid}/start'))
    last=''; poll_count=0; query_times=[]
    while time.perf_counter()-start<1200:
        t0=time.perf_counter(); task=checked(client.get('/api/tasks/'+tid));query_times.append(time.perf_counter()-t0)
        peak=max(peak,process.memory_info().rss)
        msg=task['progress'].get('message','')
        if msg!=last: print(f'{label}: {msg}',flush=True);last=msg
        if task['phase']=='failed': raise AssertionError(task['error'])
        if task['phase']=='completed': break
        time.sleep(1)
    else: raise AssertionError('task timed out')
    elapsed=time.perf_counter()-start
    row9=checked(client.get(f'/api/tasks/{tid}/results',params={'row':9,'limit':500}))['items']
    a={r['rule_id']+':'+r['check_type']:r for r in row9}
    r09=a['R09:source_sum'];r10=a['R10:in_report']
    expected=Decimal('-97.714') if label=='modified' else Decimal('-96.714')
    assert Decimal(r09['calculated'])==Decimal('55926.0580')
    assert Decimal(r09['difference'])==expected
    assert Decimal(r10['calculated'])==(Decimal('5.044') if label=='modified' else Decimal('6.044'))
    assert Decimal(r10['difference'])==(Decimal('-1.000') if label=='modified' else 0)
    assert set(r['check_type'] for r in row9 if r['rule_id']=='R15')=={'source_sum','quantity_price'}
    assert set(r['check_type'] for r in row9 if r['rule_id']=='R17')=={'source_sum','quantity_price'}
    assert checked(client.get(f'/api/tasks/{tid}/subjects',params={'limit':100}))['total']==117
    evidence=checked(client.get(f"/api/tasks/{tid}/results/{r09['id']}/evidence"))
    assert evidence['total']==1488 and evidence['items'][0]['sheet']=='汇总'
    review={'request_id':str(uuid4()),'result_id':r09['id'],'decision':'通过','comment':'真实十月样本验收意见；保留原机器差异','voucher':{}}
    first=checked(client.post(f'/api/tasks/{tid}/reviews',json=review));second=checked(client.post(f'/api/tasks/{tid}/reviews',json=review));assert first['id']==second['id']
    detail=checked(client.get(f"/api/tasks/{tid}/results/{r09['id']}"));assert sum(v['request_id']==review['request_id'] for v in detail['reviews'])==1 and detail['result']['status']=='存在差异'
    te=time.perf_counter(); response=client.get(f'/api/tasks/{tid}/export'); assert response.status_code==200,response.text[:1000];export_time=time.perf_counter()-te
    target=settings.data_dir/tid/'核验结果.xlsx'
    wb=load_workbook(target,read_only=True,data_only=True)
    export_rows=0;found=False
    for n,row in enumerate(wb['逐项结果与依据'].iter_rows(values_only=True)):
        if n==0:continue
        export_rows+=1
        if row[3]=='sheet1!I9' and row[5]=='source_sum': assert Decimal(row[8])==expected;found=True
    assert found and export_rows==task['coverage']['subcheck_count']
    assert len(list(wb['审批记录'].rows))>=len(detail['reviews'])+1
    wb.close()
    original_hash=task['files'][next(i for i,f in enumerate(task['files']) if f['role']=='report')]['sha256']
    assert fingerprint(settings.data_dir/tid/'report.xlsx')==original_hash
    return {'task_id':tid,'coverage':task['coverage'],'row9':[{k:r[k] for k in ('rule_id','check_type','reported','calculated','difference','status')} for r in row9 if r['rule_id'] in ('R09','R10','R15','R17')],
            'reused_completed_task':bool(resume),'upload_import_compute_seconds':None if resume else round(elapsed,3),'max_progress_query_seconds':round(max(query_times),3),'peak_rss_mib_sampled':round(peak/1048576,2),'export_seconds':round(export_time,3),'export_rows':export_rows,'export_path':str(target.resolve()),'source_files':task['files']}

def run():
    parser=argparse.ArgumentParser();parser.add_argument('--output',default='reports/m2-acceptance.json');parser.add_argument('--resume-original');args=parser.parse_args()
    assert make_url(settings.test_database_url).database!=make_url(settings.database_url).database
    main.engine_for=lambda:engine_for(settings.test_database_url)
    root=Path('..')
    paths={'report':root/'10月最小颗粒度报表（日清电量调整后）.xlsx','load':root/'负荷侧基础数据导出2026-10-01_2026-10-31.xlsx','settlement':root/'10月结算 规则月结.xlsx'}
    output=Path(args.output);output.parent.mkdir(exist_ok=True)
    baseline={r:fingerprint(p) for r,p in paths.items()}
    with TestClient(main.app) as client:
        original=execute(client,paths,'original',args.resume_original);output.write_text(json.dumps({'original':original},ensure_ascii=False,indent=2),encoding='utf-8')
        changed=output.parent/'modified-report.xlsx';modify_copy(paths['report'],changed)
        modified=execute(client,dict(paths,report=changed),'modified')
        assert original['task_id']!=modified['task_id']
        old=checked(client.get(f"/api/tasks/{original['task_id']}/results",params={'row':9,'rule':'R09'}))['items'][0]
        assert Decimal(old['difference'])==Decimal('-96.714')
        assert baseline=={r:fingerprint(p) for r,p in paths.items()}
    output.write_text(json.dumps({'original':original,'modified':modified,'passed':['A02','A03','A04','A05','A06(missing source)','A11','A13(baseline)']},ensure_ascii=False,indent=2),encoding='utf-8')
    print('ACCEPTANCE PASSED '+str(output.resolve()),flush=True)

if __name__=='__main__':run()

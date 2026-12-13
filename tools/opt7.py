"""Local-only two-run benchmark. Run from project, use a dedicated opt7-mysql instance."""
import sys, os, json, time, uuid, gzip, statistics, zipfile, re
from pathlib import Path
from decimal import Decimal
import psutil
from sqlalchemy import text, select, event
from sqlalchemy.orm import Session
from alembic import command
from alembic.config import Config

root = Path.cwd()
base = root/'.artifacts/optimization7'
version, action = sys.argv[1:3]
assert version in ('before','after','test','restore','plain','z','release')
out = base/version
src = base/'before/src' if version=='before' and action not in ('probe','newserve') else root
if action=='damage':src=out
sys.path.insert(0,str(src))
from app.config import settings
from app.storage.db import engine_for
from app.services import jobs, settlements as svc
from app.storage.models import Result,Task,Settlement,TypeApproval
from app.ingest.excel import fingerprint,Excel
from app.ingest.probe import workbook_report_rows

out.mkdir(exist_ok=True)
def save(name,value):
    (out/name).write_text(json.dumps(value,ensure_ascii=False,default=str,indent=2),encoding='utf8')

if action=='inventory':
    from app.config import Settings
    settings=Settings(_env_file=root/'.env')
    refs={}
    for label,url in [('business',settings.database_url),('test',settings.test_database_url)]:
        with engine_for(url).connect() as c:
            c.execute(text('START TRANSACTION READ ONLY'))
            for kind,q in [('task','select id,phase from tasks'),('flow','select id,phase from settlements'),('file','select path,role from source_files'),('load','select load_path,phase from settlements')]:
                for k,v in c.execute(text(q)):
                    p=Path(k).parent if kind in ('file','load') else root/'data'/k
                    refs.setdefault(str(p.resolve()),[]).append([label,kind,v])
    dirs={}
    for folder in [root/'data',root/'.artifacts/five-step-acceptance']:
        for p in folder.iterdir():
            if p.is_dir():
                files=[(str(f.relative_to(p)),f.stat().st_size,f.stat().st_mtime) for f in p.rglob('*') if f.is_file()]
                dirs[str(p)]=dict(refs=refs.get(str(p),[]),size=sum(f[1] for f in files),files=files)
    save('inventory.json',dict(dirs=dirs,other_refs={k:v for k,v in refs.items() if k not in dirs}))
    print(len(dirs),sum(not d['refs'] for d in dirs.values()),sum(d['size'] for d in dirs.values()))
    sys.exit()

url='mysql+pymysql://root:'+ (base/'key').read_text().strip()+'@127.0.0.1:13379/opt7_'+version+'?charset=utf8mb4'
if os.getenv('OPT7_UI') and action in ('serve','newserve'):url=url.replace('opt7_'+version,'opt7_ui')
settings.data_dir=out/'files'
settings.database_url=url
engine=engine_for(url)
conf=Config(str(src/'alembic.ini'))
conf.set_main_option('script_location',str(src/'migrations'))
conf.attributes['database_url']=url
if action=='migrate' or action=='build':
    command.upgrade(conf,'head')
    if action=='migrate':sys.exit()
class Immediate:
    def submit(self,fn,*args):return fn(*args)
jobs.pool=Immediate()
sql=0
scans=0
@event.listens_for(engine,'before_cursor_execute')
def count(*a):
    global sql
    sql+=1
rows=Excel.rows
def traced(self,sheet,*args,**kwargs):
    global scans
    if sheet=='汇总':scans+=1
    return rows(self,sheet,*args,**kwargs)
Excel.rows=traced
def measure(fn):
    global sql,scans
    sql=scans=0
    t=time.perf_counter()
    cpu=time.process_time()
    v=fn()
    stats=dict(seconds=time.perf_counter()-t,cpu=time.process_time()-cpu,sql=sql,scans=scans,peak=psutil.Process().memory_info().peak_wset)
    print(stats,flush=True)
    return v,stats

def storage():
    with engine.connect() as c:
        c.execute(text('set session information_schema_stats_expiry=0'))
        tables=c.execute(text("select table_name,data_length,index_length from information_schema.tables where table_schema=database()")).all()
        files=list(settings.data_dir.rglob('load.xlsx'))
        return dict(tables=[tuple(r) for r in tables],loads=len(files),load_bytes=sum(p.stat().st_size for p in files),
                    intervals=c.scalar(text("select count(*) from intervals")),results=c.scalar(text("select count(*) from results")),
                    evidence=c.scalar(text("select sum(json_storage_size(evidence)) from results")),
                    files=sum(p.stat().st_size for p in settings.data_dir.rglob('*') if p.is_file()))
def freeze(name,data):
    with gzip.open(out/(name+'.json.gz'),'wt',encoding='utf8',compresslevel=1) as f:
        json.dump(data,f,default=str,sort_keys=True,ensure_ascii=False)

loadfile=next(root.parent.glob('负荷侧*10-31.xlsx'))
report=next(root.parent.glob('10月最小*.xlsx'))
variant=base/'B.xlsx'
if action=='build':
    assert not (out/'run.json').exists()
    if not variant.exists():
        with Excel(report) as wb:
            n=next(n for k,n,r in workbook_report_rows(wb) if k=='subject' and isinstance(r['I'].value,Decimal))
        with zipfile.ZipFile(report) as z,zipfile.ZipFile(variant,'w',zipfile.ZIP_DEFLATED) as dest:
            for p in z.namelist():
                b=z.read(p)
                if p=='xl/worksheets/sheet1.xml':
                    b,counted=re.subn(rb'(<c [^>]*r="I%d"[^>]*>[^<]*<v>)([^<]+)'%n,lambda m:m[1]+str(Decimal(m[2].decode())+1).encode(),b)
                    assert counted==1
                dest.writestr(p,b)
    log=dict(source=[fingerprint(p) for p in (loadfile,report,variant)],implementation=jobs.implementation_version(),runs=[])
    with loadfile.open('rb') as f:
        sid,gen=measure(lambda:svc.create(engine,'2026-10',loadfile.name,f,{}))
    with Session(engine) as s:
        item=svc.get(s,sid)
        assert item.phase=='generated',item.error
        log.update(sid=sid,gen=gen,storage=storage(),catalog=svc.digest(item.catalog),conditions=item.catalog['conditions'])
        save('run.json',log)
        first=svc.generated(s,item)
        freeze('generated',[first]+[svc.generated(s,item,offset=i) for i in range(10,first['total'],10)])
if action in ('build','continue'):
    log=json.loads((out/'run.json').read_text(encoding='utf8'))
    sid=log['sid']
    for i in range(len(log['runs'])+1,3 if version in ('plain','z') else 11 if version=='release' else 6):
        with (variant if i==2 else report).open('rb') as f:
            tid,stats=measure(lambda:svc.add_report(engine,sid,report.name,f))
        with Session(engine) as s:
            item=svc.get(s,sid)
            assert item.phase=='checked',item.error
            task=s.get(Task,tid)
            stats.update(tid=tid,timings=task.coverage.get('timings'),storage=storage())
            recs=[{c.name:getattr(r,c.name) for c in Result.__table__.columns if c.name not in ('id','task_id')} for r in s.scalars(select(Result).where(Result.task_id==tid).order_by(Result.row,Result.rule_id,Result.check_type))]
            assert len(recs)==8352
            freeze('result'+str(i),recs)
            freeze('coverage'+str(i),{k:v for k,v in task.coverage.items() if k!='timings'})
            if i==1:
                scope=svc.approval_scope(s,item)
                save('scope.json',scope)
                if not scope['issues']:
                    _,stats['approval']=measure(lambda:svc.save_approvals(engine,sid,tid,scope['snapshot'],str(uuid.uuid4()),{c['subject_type']:'通过' for c in scope['cards'] if c['subjects']}))
        log['runs'].append(stats)
        save('run.json',log)
    sys.exit()

from app.main import app
from fastapi.testclient import TestClient
app.state.engine=engine
client=TestClient(app)
record=json.loads((out/'run.json').read_text(encoding='utf8'))
sid=record['sid']
prefix='/api/settlements/'+sid
tid=record['runs'][0]['tid']
if action in ('bench','freeze','probe','compact'):
    endpoints={'generated':'generated','totals':'checks/totals?compact=true','fields':'checks/fields?compact=true','subjects':'checks/subjects?compact=true&differences_only=true&offset=10','approval':'type-approvals','status':''}
    if action=='compact':
        endpoints={'generated-compact':'generated?compact=true','progress':'progress'}
    if action=='freeze':
        for kind in ['generated','checks','approvals']:
            for i in range(5):
                res=client.get(prefix+'/exports/'+kind+'?run='+tid)
                assert res.status_code==200,res.text[:100]
                (out/(kind+'.xlsx')).write_bytes(res.content)
        for kind in ['批发用户','售电公司','']:
            for v in ('subjects','fields','totals'):
                name=v+kind
                endpoints[name+'-type']='checks/'+v+'?subject_type='+kind+'&differences_only='+str(v=='subjects')
        for i,q in enumerate(['search=%25','search=_','search=00','search=没有匹配','field_search=bp','field_search=68','column=I&differences_only=true']):
            endpoints['query'+str(i)]='checks/subjects?compact=true&'+q
    metrics={}
    for name,path in endpoints.items():
        if action=='probe' and name not in sys.argv[3:]:continue
        if path and name not in ('generated','generated-compact','progress'):path+=('&' if '?' in path else '?')+'run='+tid
        samples=[]
        for i in range(21 if action in ('bench','compact') else 1):
            sql=0
            t=time.perf_counter()
            res=client.get(prefix+('/'+path if path else ''))
            samples.append([round((time.perf_counter()-t)*1000,3),sql,len(res.content)])
            assert res.status_code==200,res.text[:120]
        if action not in ('bench','compact'):
            if action=='probe':
                with gzip.open(base/'before'/('api-'+name+'.json.gz'),'rt',encoding='utf8') as f:assert res.json()==json.load(f),name
            else:freeze('api-'+name,res.json())
        metrics[name]=samples
        print(name,samples[0],statistics.median(r[0] for r in samples[1:] or samples),flush=True)
        save(action+'.json',metrics)
if action in ('serve','newserve'):
    import uvicorn
    uvicorn.run(app,port=int(sys.argv[3]),lifespan='off',access_log=False)



if action=='damage':
    assert version=='z'
    from app.services.load_store import resolve
    with Session(engine) as s,s.begin():
        snap=resolve(s,tid)
        snap.payload=b'damaged'
    with report.open('rb') as f:
        new,stats=measure(lambda:svc.add_report(engine,sid,report.name,f))
    with Session(engine) as s:
        assert resolve(s,new) is None and s.get(Task,new).phase=='completed'
        data=[{c.name:getattr(r,c.name) for c in Result.__table__.columns if c.name not in ('id','task_id')}
              for r in s.scalars(select(Result).where(Result.task_id==new).order_by(Result.row,Result.rule_id,Result.check_type))]
        freeze('fallback',data)
        freeze('fallback-coverage',{k:v for k,v in s.get(Task,new).coverage.items() if k!='timings'})
        for name,ref in [('fallback','result1'),('fallback-coverage','coverage1')]:
            assert gzip.open(out/(name+'.json.gz')).read()==gzip.open(base/'before'/(ref+'.json.gz')).read()
        save('fallback.json',stats)
if action=='intervals':
    from app.api import dump
    from app.storage.models import Interval
    from hashlib import sha256
    def stream(s):
        if version=='before':
            for r in s.scalars(select(Interval).where(Interval.task_id==tid).order_by(Interval.row).execution_options(yield_per=500)):
                yield dump(r)
        else:
            from app.services.load_store import iter_rows
            yield from iter_rows(s,tid)
    with Session(engine) as s, gzip.open(out/'intervals.gz','wt',encoding='utf8') as f:
        for i,row in enumerate(stream(s),1):
            assert row.pop('task_id')==tid
            row.pop('id')
            f.write(sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).hexdigest()+'\n')
        print(i)
        assert i==172608
if action=='scale':
    from app.rules.v2 import Computation,Value
    from types import SimpleNamespace
    import copy
    import app.settlement_api as api
    from app.storage.models import SettlementRun
    metrics={}
    with Session(engine) as s:
        item=s.get(Settlement,sid)
        ids=[]
        try:
            for n in (1,10,50):
                while len(ids)<n-1:
                    new=str(uuid.uuid4())
                    ids.append(new)
                    s.add(Settlement(id=new,month=item.month,load_name=item.load_name,load_path=item.load_path,
                        load_sha256=item.load_sha256,catalog=item.catalog,implementation_version=item.implementation_version,phase='generated'))
                s.commit()
                sql=0
                t=time.perf_counter()
                response=client.get('/api/settlements')
                assert len(response.json())==n
                metrics['history'+str(n)]=[sql,time.perf_counter()-t,len(response.content)]
        finally:
            from sqlalchemy import delete
            if ids:s.execute(delete(Settlement).where(Settlement.id.in_(ids)));s.commit()
    for n in (116,232,464):
        comp=Computation({},[],{'month':'2026-10'}, {})
        comp.aggregates=dict.fromkeys(range(n))
        calls=0
        def value(code,col):
            global calls
            calls+=1
            return Value(Decimal('1.000'))
        comp.compute=value
        t=time.perf_counter()
        for i in range(n):
            for col in ('AK','AM','AO'):assert comp.pool(col)==n
        metrics['pool'+str(n)]=[calls,time.perf_counter()-t]
    save('scale.json',metrics)
    print(metrics)
if action=='parallel':
    import concurrent.futures
    from app.services.importer_v2 import import_task
    import shutil
    def worker(i):
        t=time.perf_counter()
        d=out/('parallel'+str(i))
        d.mkdir(exist_ok=True)
        shutil.copyfile(settings.data_dir/sid/'rules.json',d/'rules.json')
        data=import_task(None,'trial',{'load':loadfile},d,lambda msg:None,month='2026-10',persist=False)
        return time.perf_counter()-t,data[-1]['load']['records']
    trials=[]
    for workers in [1,2]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            values,timing=measure(lambda:list(pool.map(worker,range(2))))
            trials.append([workers,values,timing])
            save('parallel.json',trials)
if action=='blocks':
    from app.services.load_store import resolve, page
    from app.storage.models import LoadBlock
    from sqlalchemy import func
    with Session(engine) as s:
        task=s.get(Task,tid)
        snap=resolve(s,tid)
        result=next(r for r in s.scalars(select(Result).where(Result.task_id==tid))
                    if r.evidence.get('role')=='load' and r.evidence.get('selection',{}).get('scope')!='all')
        details=s.execute(select(func.count(),func.sum(LoadBlock.count),func.sum(func.length(LoadBlock.payload)))
                          .where(LoadBlock.snapshot==snap.key)).one()
        samples=[]
        for i in range(21):
            t=time.perf_counter()
            p=page(s,task,result,47,20)
            samples.append((time.perf_counter()-t)*1000)
            assert len(p['items'])==20
        data=dict(details=tuple(details),aggregate=len(snap.payload),samples=samples,
                  peak=psutil.Process().memory_info().peak_wset)
        save('blocks.json',data)
        print(data)
if action=='rollback':
    # Exercise the retained compatibility reader. No business DB connection is used.
    assert version in ('restore','release')
    from app.storage.models import SourceFile, SettlementRun, LoadReference
    settings.shared_load=False
    metrics={}
    with Session(engine) as s:
        item=svc.get(s,sid)
        scope=svc.approval_scope(s,item,tid)
        old=s.get(TypeApproval,tid)
        assert old.snapshot==scope['snapshot'] and not scope['issues']
        if version=='restore':
            assert scope['snapshot']==json.load(gzip.open(base/'before/api-approval.json.gz'))['snapshot']
        metrics.update(approval=old.snapshot,version=item.implementation_version)
        metrics['tasks']=s.scalar(text('select count(*) from tasks'))
        metrics['approvals']=s.scalar(text('select count(*) from type_approvals'))
        metrics['sources']=0
        for f in s.scalars(select(SourceFile)):
            restored=settings.data_dir/f.task_id/(f.role+'.xlsx')
            if version=='release' and f.role=='load':restored=settings.data_dir/sid/'load.xlsx'
            assert fingerprint(restored)==f.sha256
            metrics['sources']+=1
        for r in s.scalars(select(SettlementRun)):
            assert r.settlement_id==sid
            assert s.get(Task,r.task_id).phase=='completed'
            assert (s.get(LoadReference,r.task_id) is not None)==(version=='release')
        assert client.get(prefix+'/exports/approvals?run='+tid).status_code==200
        assert client.get(prefix+'/exports/approved-original?run='+tid).status_code==409
        if version=='restore':
            assert item.implementation_version!=jobs.implementation_version()
            with report.open('rb') as f:
                try:svc.add_report(engine,sid,report.name,f)
                except svc.Conflict as e:metrics['append']=str(e)
                else:raise AssertionError('version lock')
    save('rollback.json',metrics)
    print(metrics)
if action=='generations':
    # Isolated repeated first-generation runs; never touch either measured dataset.
    import shutil
    engine=engine_for(url.replace('opt7_'+version,'opt7_test'))
    settings.data_dir=out/'generations'
    trials=[]
    for i in range(3):
        path=loadfile
        opts={}
        if i==2:
            path=base/'different-load.xlsx'
            if not path.exists():
                shutil.copyfile(loadfile,path)
                with zipfile.ZipFile(path,'a') as z:z.comment=b'opt7: same data, different SHA256'
            opts={'monthly_reference_price':'399.575'}
        with path.open('rb') as f:
            new,timing=measure(lambda:svc.create(engine,'2026-10',loadfile.name,f,opts))
        with Session(engine) as s:
            item=svc.get(s,new)
            assert item.phase=='generated',item.error
            gen=svc.generated(s,item)
            pages=[gen]+[svc.generated(s,item,offset=n) for n in range(10,gen['total'],10)]
            expected='generated' if i<2 else 'variant'
            if i==2 and version=='before':freeze('variant',pages)
            else:assert pages==json.load(gzip.open(base/'before'/(expected+'.json.gz')))
            assert fingerprint(item.load_path)==fingerprint(path)
            timing.update(sha=item.load_sha256,conditions=item.catalog['conditions'])
        trials.append(timing)
        save('generations.json',trials)
if action=='mixed':
    assert version=='restore' and not (out/'mixed.json').exists()
    from io import BytesIO
    from tests.test_settlements import workbooks
    from app.services.load_store import resolve
    from app.services.exporter import approved_report
    from app.storage.models import Interval
    load_stream,sheet=workbooks()
    raw=sheet.getvalue()
    flow=svc.create(engine,'2026-10','load.xlsx',load_stream,{})
    first=svc.add_report(engine,flow,'report.xlsx',BytesIO(raw))
    with Session(engine) as s:
        scope=svc.approval_scope(s,svc.get(s,flow))
    svc.save_approvals(engine,flow,first,scope['snapshot'],str(uuid.uuid4()),{c['subject_type']:'通过' for c in scope['cards'] if c['subjects']})
    settings.shared_load=False
    with approved_report(engine,first) as approved:
        assert approved[1].read()==raw
    second=svc.add_report(engine,flow,'report.xlsx',BytesIO(raw))
    with Session(engine) as s:
        assert resolve(s,first).records==2976 and resolve(s,second) is None
        assert s.query(Interval).filter_by(task_id=second).count()==2976
        for task in (first,second):
            assert len(svc.checked(s,svc.get(s,flow),task)[3])==144
        assert svc.approval_scope(s,svc.get(s,sid),tid)['snapshot']==s.get(TypeApproval,tid).snapshot
        assert len(svc.checked(s,svc.get(s,sid),tid)[3])==8352
        save('mixed.json',dict(legacy=tid,shared=first,rollback=second,tasks=s.query(Task).count(),approvals=s.query(TypeApproval).count()))
        print('legacy + shared + write rollback OK')

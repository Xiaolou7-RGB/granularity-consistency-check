"""Regression checks on isolated MySQL, including failure and read-only fallback."""
from io import BytesIO

import pytest
from sqlalchemy import select, func, delete
from sqlalchemy.orm import Session

from tests.test_settlements import flow, upload_check, mysql
from app.config import settings
from app.services import importer_v2, load_store, jobs
from app.storage.models import Result, LoadSnapshot, LoadBlock, LoadReference, Interval, Task


def test_shared_snapshot_and_corrupt_cache(flow, monkeypatch):
    client,create,engine,tmp=flow
    sid,report=create()
    raw=report.getvalue()
    first=upload_check(client,sid,BytesIO(raw))
    calls=[]
    parse=importer_v2.parse_load
    def capture(*args):
        calls.append(1)
        return parse(*args)
    monkeypatch.setattr(importer_v2,'parse_load',capture)
    second=upload_check(client,sid,BytesIO(raw))
    assert first!=second and not calls
    assert len(list(tmp.rglob('load.xlsx')))==1
    with Session(engine) as s,s.begin():
        snap=load_store.resolve(s,first)
        assert load_store.resolve(s,second) is snap
        assert snap.records==2976
        task=s.get(Task,second)
        result=next(r for r in s.scalars(select(Result).where(Result.task_id==second))
                    if r.evidence.get('role')=='load' and r.evidence.get('selection',{}).get('scope')!='all')
        page=load_store.page(s,task,result,47,2)
        assert page['total']==1488 and len(page['items'])==2
        row=page['items'][0]
        assert row['task_id']==second
        assert load_store.page(s,task,result,0,1,day=row['settlement_day'],original_row=row['row'])['items']==[row]
        assert s.scalar(select(func.count()).select_from(Interval).where(Interval.task_id.in_([first,second])))==0
        snap.payload=b'bad'
    third=upload_check(client,sid,BytesIO(raw))
    assert calls==[1]
    with Session(engine) as s:
        assert load_store.resolve(s,third) is None
        assert s.scalar(select(func.count()).select_from(Interval).where(Interval.task_id==third))==2976
        assert list(load_store.iter_rows(s,first))[0]['task_id']==first


def test_rollback_on_writer_failure(flow,monkeypatch):
    client,create,engine,tmp=flow
    sid,report=create()
    original=load_store.Writer.add
    def fail(self,rows):
        original(self,rows)
        raise ValueError('injected')
    monkeypatch.setattr(load_store.Writer,'add',fail)
    prefix='/api/settlements/'+sid
    tid=client.post(prefix+'/reports',files={'report':('test.xlsx',report)}).json()['task_id']
    with Session(engine) as s:
        assert 'injected' in s.get(Task,tid).error
        assert not s.get(LoadReference,tid)
        assert not s.scalar(select(LoadSnapshot).where(LoadSnapshot.settlement_id==sid))
    monkeypatch.setattr(load_store.Writer,'add',original)
    jobs.run(engine,tid)
    with Session(engine) as s:
        assert s.get(Task,tid).phase=='completed'
        assert load_store.resolve(s,tid).records==2976


def test_literal_search_compact_and_cache_invalidation(flow):
    client,create,engine,tmp=flow
    sid,report=create()
    prefix='/api/settlements/'+sid
    for token,total in [('%',0),('_',0),('00',2),('合成1',1)]:
        data=client.get(prefix+'/generated',params={'search':token,'compact':True}).json()
        assert data['total']==total and data['stats']['subjects']==2
    tid=upload_check(client,sid,report)
    url=prefix+'/checks/fields'
    before=client.get(url).json()
    assert client.get(url).json()==before
    approval=client.get(prefix+'/type-approvals').json()
    with Session(engine) as s,s.begin():
        r=s.scalar(select(Result).where(Result.task_id==tid,Result.column=='G'))
        r.calculated='33.111'
    assert client.get(url).json()!=before
    assert client.get(prefix+'/type-approvals').json()['snapshot']!=approval['snapshot']


def test_disable_writes_preserves_reads(flow,monkeypatch):
    client,create,engine,tmp=flow
    sid,report=create()
    raw=report.getvalue()
    first=upload_check(client,sid,BytesIO(raw))
    monkeypatch.setattr(settings,'shared_load',False)
    second=upload_check(client,sid,BytesIO(raw))
    with Session(engine) as s:
        assert load_store.resolve(s,second) is None
        assert len(list(load_store.iter_rows(s,first)))==2976
        assert s.scalar(select(func.count()).select_from(Interval).where(Interval.task_id==second))==2976


def test_history_and_light_progress(flow):
    client,create,engine,tmp=flow
    sid,report=create()
    tid=upload_check(client,sid,report)
    prefix='/api/settlements/'+sid
    detail=client.get(prefix).json()
    assert detail==next(x for x in client.get('/api/settlements').json() if x['id']==sid)
    assert client.get(prefix+'/progress').json()=={k:detail[k] for k in ('id','phase','current_task_id','progress','error')}
    from app.storage.models import Settlement
    with Session(engine) as s,s.begin():
        s.get(Settlement,sid).phase='checking'
        s.get(Task,tid).phase='importing'
    data=client.get(prefix+'/progress').json()
    assert data['phase']=='checking'
    with Session(engine) as s,s.begin():
        s.get(Task,tid).phase='completed'
    assert client.get(prefix+'/progress').json()['phase']=='checked'
    assert next(x for x in client.get('/api/settlements').json() if x['id']==sid)['phase']=='checked'


def test_staging_never_removes_existing_files(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,'data_dir',tmp_path)
    old=tmp_path/'historical'
    old.write_text('unchanged')
    for _ in range(2):
        with pytest.raises(ValueError):
            jobs.create_task(None,'2026-10','',{'report':('bad.txt',BytesIO()),'load':('x.xlsx',BytesIO())})
        assert list(tmp_path.iterdir())==[old]
    with pytest.raises(RuntimeError):
        with jobs.staging('interrupted') as directory:
            (directory/'load.xlsx').write_bytes(b'incomplete')
            raise RuntimeError('fail')
    assert list(tmp_path.iterdir())==[old]


def test_worker_queue_logging(caplog,monkeypatch):
    from tests.test_settlements import ImmediatePool
    monkeypatch.setattr(jobs,'pool',ImmediatePool())
    with caplog.at_level('INFO'):
        assert jobs.submit(str,'single')=='single'
    assert 'queue=' in caplog.text and 'elapsed=' in caplog.text


def test_missing_result_invalidates_preview(flow):
    from uuid import uuid4
    client,create,engine,tmp=flow
    sid,report=create()
    tid=upload_check(client,sid,report)
    prefix='/api/settlements/'+sid+'/type-approvals'
    scope=client.get(prefix).json()
    data=dict(task_id=tid,snapshot=scope['snapshot'],decisions={'批发用户':'通过','售电公司':'通过'})
    assert client.post(prefix+'/preview',json=data).status_code==200
    with Session(engine) as s,s.begin():
        s.delete(s.scalar(select(Result).where(Result.task_id==tid).limit(1)))
    assert client.post(prefix,json={**data,'request_id':str(uuid4())}).status_code==409
    assert client.get(prefix).json()['issues']


def test_concurrent_reports_and_disconnect(flow,tmp_path):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from app.services.downloads import download
    client,create,engine,tmp=flow
    sid,report=create()
    upload_check(client,sid,report)
    prefix='/api/settlements/'+sid+'/exports/'
    with ThreadPoolExecutor(2) as pool:
        responses=list(pool.map(client.get,[prefix+'checks']*2))
    assert all(r.status_code==200 and r.content.startswith(b'PK') for r in responses)
    assert not list((tmp/sid).glob('*核对报告*.xlsx'))
    def build(root):
        path=root/'file.xlsx'
        path.write_bytes(b'copy')
        return path
    response=download(build)
    async def disconnect(message):
        raise ConnectionResetError
    async def receive():
        await asyncio.Event().wait()
    with pytest.raises(ConnectionResetError):
        asyncio.run(response({'type':'http','method':'GET','headers':[]},receive,disconnect))
    assert not response.path.exists()


def test_same_flow_parallel_second_import(flow):
    from concurrent.futures import ThreadPoolExecutor
    from app.services import settlements
    client,create,engine,tmp=flow
    sid,report=create()
    class Queue:
        def submit(self,*args): pass
    raw=report.getvalue()
    original=jobs.pool
    try:
        jobs.pool=Queue()
        tid=settlements.add_report(engine,sid,'A.xlsx',BytesIO(raw))
        with ThreadPoolExecutor(2) as pool:
            futures=[pool.submit(jobs.run,engine,tid) for _ in range(2)]
            for future in futures:future.result()
        with Session(engine) as s,s.begin():
            settlements.sync(s,settlements.get(s,sid))
            assert s.get(Task,tid).phase=='completed'
            assert s.scalar(select(func.count()).select_from(LoadSnapshot).where(LoadSnapshot.settlement_id==sid))==1
    finally:
        jobs.pool=original

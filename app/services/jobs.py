from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
import re
import shutil
import json
import time
from hashlib import sha256
from sqlalchemy import select, delete, insert, text
from sqlalchemy.orm import Session
from app.config import settings
from app.ingest.excel import fingerprint
from app.rules.catalog import load
from app.rules.catalog import check_report_headers
from app.ingest.excel import Excel, value
from app.ingest.probe import read_report_month, workbook_report_rows
from app.rules.engine import calculate
from app.services.importer import import_task
from app.storage.models import Task, SourceFile, Subject, Interval, Result

pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='settlement')
def source_version():
    digest=sha256()
    root=Path(__file__).resolve().parents[1]
    for path in sorted(root.rglob('*.py')):
        digest.update(str(path.relative_to(root)).encode());digest.update(path.read_bytes())
    return digest.hexdigest()[:32]

IMPLEMENTATION=source_version()
def implementation_version(): return IMPLEMENTATION

def create_task(engine,month,adjustment,streams,conditions=None):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month): raise ValueError('月份格式为 YYYY-MM')
    if set(streams)!={'report','load'}: raise ValueError('新任务必须且仅上传 report 待核表与 load 复核依据表')
    conditions=validate_conditions(conditions or {},month)
    tid=str(uuid4()); directory=settings.data_dir/tid; directory.mkdir(parents=True)
    sources, preview = [], {}
    for role in ('report', 'load'):
        name, stream = streams[role]
        if not name.lower().endswith('.xlsx'): raise ValueError('仅支持 .xlsx 工作簿')
        target=directory/(role+'.xlsx')
        with target.open('wb') as output: shutil.copyfileobj(stream,output,length=1024*1024)
        sources.append(dict(task_id=tid,role=role,name=Path(name).name,sha256=fingerprint(target),path=str(target.resolve())))
        with Excel(target) as book:
            needed = {'report':{'sheet1'},'load':{'汇总'},'settlement':{'基础数据','逻辑表','规则月结'}}[role]
            if not needed.issubset(book.sheets): raise ValueError(f"{role} 缺少页签 {needed-set(book.sheets)}")
            preview[role] = {'sheets':list(book.sheets)}
            if role == 'report':
                rows = list(workbook_report_rows(book))
                header = next((row for kind, _, row in rows if kind == 'header'), {})
                conflicts = check_report_headers(load()['rules'], header)
                if conflicts: raise ValueError('报表字段映射冲突：'+json.dumps(conflicts,ensure_ascii=False))
                subjects = [row for kind, _, row in rows if kind in ('subject','unclassified')]
                if not subjects: raise ValueError('报表没有可识别的主体行')
                detected = {read_report_month(value(row, 'F'), epoch=book.epoch) for row in subjects} - {None}
                if detected and month not in detected:
                    months = '、'.join(sorted(detected))
                    raise ValueError(f'所选结算月份为 {month}，颗粒度表「sheet1」F 列识别到 {months}。请选择对应月份后再上传。')
                preview[role].update(subjects=len(subjects), columns=len(load()['rules']), months=sorted(detected))
    snapshot={**load(),'conditions':conditions}
    (directory/'rules.json').write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
    with Session(engine) as s,s.begin():
        s.add(Task(id=tid,month=month,adjustment_version=adjustment,rule_version=load()['version'],implementation_version=implementation_version(),progress={'recognized':preview}))
        s.flush(); s.execute(insert(SourceFile),sources)
    return tid

def _run(engine,tid):
    def update(message):
        with Session(engine) as s,s.begin():
            t=s.get(Task,tid); t.progress={'message':message}
    try:
        with Session(engine) as s,s.begin():
            t=s.get(Task,tid)
            if not t or t.phase not in ('queued','failed','interrupted'): return
            if t.rule_version!=load()['version'] or t.implementation_version!=implementation_version():
                raise ValueError('实现或规则版本已改变；请用同一输入创建新任务以保留旧版本记录')
            if s.scalar(select(Result.id).where(Result.task_id==tid).limit(1)):
                raise ValueError('已有完成结果的任务不能覆盖')
            t.phase='importing'; t.error=None
            for model in (Interval,Subject): s.execute(delete(model).where(model.task_id==tid))
            files=s.scalars(select(SourceFile).where(SourceFile.task_id==tid)).all()
            paths={f.role:Path(f.path) for f in files}
            if any(fingerprint(f.path)!=f.sha256 for f in files): raise ValueError('输入快照指纹变化')
        directory=settings.data_dir/tid
        import_started=time.perf_counter()
        dataset=import_task(engine,tid,paths,directory,update)
        import_elapsed=time.perf_counter()-import_started
        update('computing')
        compute_started=time.perf_counter()
        results,coverage=calculate(tid,*dataset)
        compute_elapsed=time.perf_counter()-compute_started
        coverage['timings']={**dataset[-1]['timings'],'import_total_seconds':round(import_elapsed,3),'compute_seconds':round(compute_elapsed,3)}
        persist_started=time.perf_counter()
        with Session(engine) as s,s.begin():
            s.execute(insert(Result),results)
            coverage['timings']['result_insert_seconds']=round(time.perf_counter()-persist_started,3)
            t=s.get(Task,tid); t.coverage=coverage; t.phase='completed'; t.error=None; t.progress={'message':'完成'}
    except Exception as e:
        with Session(engine) as s,s.begin():
            t=s.get(Task,tid); t.phase='failed'; t.error=f'{type(e).__name__}: {str(e)}'

def recover(engine,task_id=None):
    with Session(engine) as s,s.begin():
        query=select(Task).where(Task.phase.in_(['importing','computing']))
        if task_id:query=query.where(Task.id==task_id)
        tasks=s.scalars(query).all()
        for t in tasks:
            if s.scalar(text('SELECT IS_USED_LOCK(:name)'),{'name':'granularity:'+t.id}) is None:
                t.phase='interrupted'; t.error='进程退出时任务尚未完成，可从快照重试'

def run(engine,tid):
    # CLI and browser can coexist; startup recovery must not interrupt live workers.
    with engine.connect() as lock:
        name='granularity:'+tid
        if lock.scalar(text('SELECT GET_LOCK(:name,0)'),{'name':name})!=1:return
        try:_run(engine,tid)
        finally:lock.execute(text('SELECT RELEASE_LOCK(:name)'),{'name':name})

def enqueue(engine,tid): return pool.submit(run,engine,tid)

def validate_conditions(options,month):
    from decimal import Decimal
    if not isinstance(options,dict):raise ValueError('核验条件须为对象')
    allowed={'price_state','coefficient','confirmation_source','market_scope_confirmed','province_scope_confirmed','green_scope_confirmed','contract_amount_confirmed','parameters','output_precision'}
    if set(options)-allowed:raise ValueError('未知的核验条件')
    if options.get('price_state','unknown') not in ('unknown','processed','unprocessed'):raise ValueError('价格处理状态无效')
    confirmations=['market_scope_confirmed','province_scope_confirmed','green_scope_confirmed','contract_amount_confirmed']
    if any(type(options.get(k,False)) is not bool for k in confirmations):raise ValueError('确认条件须为布尔值')
    if (options.get('price_state','unknown')!='unknown' or options.get('output_precision') or any(options.get(k) for k in confirmations)) and not options.get('confirmation_source'):
        raise ValueError('确认价格、范围或成交额时须填写正式依据来源')
    if options.get('price_state')=='unprocessed':
        if 'coefficient' not in options or not Decimal(str(options['coefficient'])).is_finite():raise ValueError('未处理价格须有有效限价系数')
    keys={'annual_price','monthly_price','spot_price','contract_upper','contract_multiple'}
    for key,p in options.get('parameters',{}).items():
        if key not in keys or not isinstance(p,dict) or p.get('month')!=month or not p.get('source') or not Decimal(str(p.get('value'))).is_finite():raise ValueError('月度参数须含有效值、月份及正式来源：'+key)
    for col,scale in options.get('output_precision',{}).items():
        if col not in {r['column'] for r in load()['rules']} or type(scale) is not int or not 0<=scale<=25:raise ValueError('无效的已确认输出精度')
    return options

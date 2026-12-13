from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from uuid import uuid4
import re
import shutil
import json
import time
import logging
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
def submit(fn, *args):
    queued = time.perf_counter()
    def timed(*arguments):
        started = time.perf_counter()
        try:
            return fn(*arguments)
        finally:
            logging.getLogger(__name__).info('%s %s queue=%.3fs elapsed=%.3fs',
                fn.__name__, arguments[-1], started-queued, time.perf_counter()-started)
    return pool.submit(timed, *args)


def source_version():
    digest=sha256()
    root=Path(__file__).resolve().parents[1]
    for path in sorted(root.rglob('*.py')):
        digest.update(str(path.relative_to(root)).encode());digest.update(path.read_bytes())
    return digest.hexdigest()[:32]

IMPLEMENTATION=source_version()
def implementation_version(): return IMPLEMENTATION

@contextmanager
def staging(identifier):
    # Only the private staging directory is eligible for automatic cleanup.
    root = settings.data_dir.resolve()
    root.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=root,prefix='.upload-') as temp:
        yield Path(temp)
        Path(temp).rename(root/identifier)


def create_task(engine,month,adjustment,streams,conditions=None,*,shared_path=None,session=None):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month): raise ValueError('月份格式为 YYYY-MM')
    if set(streams)!={'report','load'}: raise ValueError('新任务必须且仅上传 report 待核表与 load 复核依据表')
    conditions=validate_conditions(conditions or {},month)
    tid=str(uuid4())
    with staging(tid) as directory:
        sources, preview = [], {}
        for role in ('report', 'load'):
            name, stream = streams[role]
            if not name.lower().endswith('.xlsx'): raise ValueError('仅支持 .xlsx 工作簿')
            target=directory/(role+'.xlsx')
            if role == 'load' and shared_path is not None:
                target = Path(shared_path)
            else:
                with target.open('wb') as output: shutil.copyfileobj(stream,output,length=1024*1024)
            sources.append(dict(task_id=tid,role=role,name=Path(name).name,sha256=fingerprint(target),path=str(target.resolve() if role=="load" and shared_path is not None else (settings.data_dir/tid/target.name).resolve())))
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
    def register(s):
        s.add(Task(id=tid,month=month,adjustment_version=adjustment,rule_version=load()['version'],implementation_version=implementation_version(),progress={'recognized':preview}))
        s.flush(); s.execute(insert(SourceFile),sources)
    if session is None:
        with Session(engine) as s,s.begin(): register(s)
    else:
        register(session)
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
            # Explicit SQL NULL on nullable facts keeps identical insert shapes in one batch.
            s.execute(insert(Result).execution_options(render_nulls=True),results)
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

def enqueue(engine,tid): return submit(run,engine,tid)

def validate_conditions(options, month):
    """说明书 v2 只用两个配置项：年度参考价与月度参考价，其余参数全部自算。"""
    from decimal import Decimal, InvalidOperation
    from app.rules import spec_v2 as S
    if not isinstance(options, dict): raise ValueError('核验条件须为对象')
    allowed = set(S.PARAMETERS)
    if set(options) - allowed:
        raise ValueError('未知的核验条件：本版计算口径只配置年度参考价与月度参考价，其余参数由系统自算')
    validated = {}
    for key in S.PARAMETERS:
        raw = options.get(key, S.PARAMETER_DEFAULTS[key])
        try:
            value = Decimal(str(raw).strip())
        except (InvalidOperation, ValueError):
            raise ValueError('参考价须为数值：' + S.PARAMETER_LABELS[key])
        if not value.is_finite() or value <= 0:
            raise ValueError('参考价须为大于 0 的数值：' + S.PARAMETER_LABELS[key])
        # 快照写入 rules.json，必须可 JSON 序列化，因此统一存字符串。
        validated[key] = format(value, 'f')
    return validated

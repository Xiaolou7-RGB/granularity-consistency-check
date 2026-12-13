"""Real two-file parity and load-only acceptance, exclusively in TEST_DATABASE_URL.

Optional --reference-dir points to copies of pre-change v2.py/importer_v2.py.
All tasks created here are new isolated acceptance records; existing tasks are untouched.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import time
from decimal import Decimal
from sqlalchemy import select, insert
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url
from alembic import command
from alembic.config import Config

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.storage.db import engine_for
from app.storage.models import Task, Result
from app.services import jobs, settlements as service
from app.rules.engine import calculate
from app.services.importer_v2 import import_task
from app.ingest.excel import fingerprint


class Immediate:
    def submit(self, fn, *args): return fn(*args)


def reference(path, name):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module;spec.loader.exec_module(module)
    return module


def normalized(result):
    result=dict(result)
    for key in ('id','task_id'):result.pop(key,None)
    for key in ('difference','reported_numeric','calculated_numeric'):
        if result.get(key) is not None:result[key]=Decimal(str(result[key]))
    return result


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--reference-dir',type=Path);parser.add_argument('--output-dir',type=Path,default=Path('.artifacts/five-step-acceptance'));args=parser.parse_args()
    assert settings.test_database_url and make_url(settings.test_database_url).database!=make_url(settings.database_url).database
    settings.data_dir=args.output_dir.resolve();settings.data_dir.mkdir(parents=True,exist_ok=True)
    conf=Config('alembic.ini');conf.attributes['database_url']=settings.test_database_url;command.upgrade(conf,'head')
    engine=engine_for(settings.test_database_url);jobs.pool=Immediate()
    root=Path('..');load_path=root/'负荷侧基础数据导出2026-10-01_2026-10-31.xlsx';report_path=root/'10月最小颗粒度报表（日清电量调整后）.xlsx'
    started=time.perf_counter()
    with report_path.open('rb') as report,load_path.open('rb') as load_stream:
        baseline_id=jobs.create_task(engine,'2026-10','五步改造前算法对照',{'report':(report_path.name,report),'load':(load_path.name,load_stream)})
    baseline_import=reference(args.reference_dir/'importer_v2.py','baseline_importer').import_task if args.reference_dir else import_task
    baseline_calculate=reference(args.reference_dir/'v2.py','baseline_rules').calculate if args.reference_dir else calculate
    print('baseline importing',flush=True)
    with Session(engine) as session:
        from app.storage.models import SourceFile
        paths={f.role:Path(f.path) for f in session.scalars(select(SourceFile).where(SourceFile.task_id==baseline_id))}
    data=baseline_import(engine,baseline_id,paths,settings.data_dir/baseline_id,lambda m:print(m,flush=True))
    baseline,coverage=baseline_calculate(baseline_id,*data)
    with Session(engine) as session,session.begin():
        session.execute(insert(Result),baseline);task=session.get(Task,baseline_id);task.phase='completed';task.coverage=coverage
    del data
    print('baseline completed; load-only generating',flush=True)
    with load_path.open('rb') as load_stream:sid=service.create(engine,'2026-10',load_path.name,load_stream,{})
    with Session(engine) as session:
        item=service.get(session,sid);assert item.phase=='generated',item.error
        gen=service.generated(session,item,limit=100)
        assert len(gen['columns'])==72 and gen['stats']['subjects']>0
        all_rows = list(gen['items'])
        for offset in range(100,gen['total'],100):
            all_rows.extend(service.generated(session,item,offset=offset,limit=100)['items'])
        assert len(all_rows)==gen['total']==len({r['ordinal'] for r in all_rows})
        for row in all_rows:
            for c in ('G','H','I','J','K','L','P','AI','BO','BP','BQ','BR'):
                assert row['cells'][c]['value_text'] is None,(row['code'],c)
    print('load-only completed; real two-file checking',flush=True)
    with report_path.open('rb') as stream:tid=service.add_report(engine,sid,report_path.name,stream)
    with Session(engine) as session:
        item=service.get(session,sid);assert item.phase=='checked',item.error
        actual=session.scalars(select(Result).where(Result.task_id==tid).order_by(Result.row,Result.rule_id,Result.check_type)).all()
        expected=sorted(baseline,key=lambda r:(r['row'],r['rule_id'],r['check_type']))
        differences=[]
        for before,after in zip(expected,actual,strict=True):
            after={c.name:getattr(after,c.name) for c in Result.__table__.columns}
            if normalized(before)!=normalized(after):differences.append([before['row'],before['column'],before['check_type']])
        assert not differences,differences[:20]
        scope=service.approval_scope(session,item)
        report=dict(settlement_id=sid,baseline_task_id=baseline_id,check_task_id=tid,results_compared=len(actual),differences=differences,
            generated_stats=gen['stats'],approval_issues=scope['issues'],types=[dict(type=c['subject_type'],subjects=c['subjects']) for c in scope['cards']],
            sources={'load':fingerprint(load_path),'report':fingerprint(report_path)},rule=item.catalog['version'],implementation=item.implementation_version,
            reference={p.name:fingerprint(p) for p in args.reference_dir.glob('*.py')} if args.reference_dir else 'current legacy path',elapsed_seconds=round(time.perf_counter()-started,2))
    output=settings.data_dir/'acceptance.json';output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    engine.dispose()


if __name__=='__main__':main()

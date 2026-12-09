from contextlib import ExitStack
from datetime import datetime,timedelta
from pathlib import Path
from decimal import Decimal
import subprocess,sys
import pytest
from openpyxl import Workbook
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.rules.catalog import load
from app.services.jobs import create_task,run,recover
from app.storage.models import Task,Interval,Result
from app.storage.db import engine_for
from app.config import settings
from app.ingest.probe import probe

def test_interrupted_task_retries_from_snapshot_without_duplicate_rows(tmp_path):
    report=tmp_path/'报表.xlsx';loadfile=tmp_path/'负荷.xlsx';settlement=tmp_path/'月结.xlsx'
    wb=Workbook();ws=wb.active;ws.title='sheet1'
    ws.append([r['name'] for r in load()['rules']])
    data=[0]*72
    for col,v in {1:1,2:'00001',3:'测试主体',4:'售电公司',6:'2026-02-01',8:1344,9:1344,14:1344,15:1344}.items():data[col-1]=v
    ws.append(data);wb.save(report);wb.close()
    wb=Workbook();ws=wb.active;ws.title='汇总'
    cols=['A','B','C','D','E','F','G','H','I','J','K','L','M','N','O','P','Q','R','S','T','U','V','W','X','Y','Z','AA','AB','AC','AD','AE','AF','AG','AH','AI','AJ','AK','AL','AM','AN','AO','AP','AQ','AR','AS','AT']
    required={'A':'主体名称','B':'主体编码','C':'类型','D':'日期','E':'时间','Y':'日前电量','Z':'日前电价','AA':'实时电量','AB':'实时电价','AR':'日前市场','AS':'实时市场'}
    ws.append([required.get(c,c) for c in cols])
    start=datetime(2026,2,1)
    for day in range(28):
        for slot in range(1,49):
            values=[0]*46
            for c,v in {'A':'测试主体','B':'00001','C':'售电公司','D':(start+timedelta(days=day)).date().isoformat(),'E':(start+timedelta(days=day,minutes=slot*30)).isoformat(sep=' '),'Y':1,'Z':1,'AA':1,'AB':1,'AR':1,'AS':0}.items():values[cols.index(c)]=v
            ws.append(values)
    wb.save(loadfile);wb.close()
    wb=Workbook();wb.remove(wb.active)
    for sheet in ('基础数据','逻辑表','规则月结'):
        ws=wb.create_sheet(sheet);ws['A1']='参数与数据'
        if sheet!='基础数据':
            for row,v in {2:1,3:344.845,4:397.575,5:469.816,7:1.1,8:.9,9:1.05,11:1.1,13:1.05,18:.6,19:1.05,20:.6,21:.3,22:.1,23:.3,24:.1}.items():ws[f'C{row}']='参数';ws[f'D{row}']=v
        else:ws.append([1,'测试主体','00001','售电公司','2026-02-01 00:30:00'])
    wb.save(settlement);wb.close()
    with pytest.raises(ValueError, match='负荷「汇总」D 列没有 2026-03'):
        probe(report, loadfile, settlement, '2026-03', require_load_month=True)
    engine=engine_for(settings.test_database_url)
    with ExitStack() as stack:
        tid=create_task(engine,'2026-02','合成恢复用例',{r:(p.name,stack.enter_context(p.open('rb'))) for r,p in [('report',report),('load',loadfile)]})
    crashed=subprocess.run([sys.executable,'tests/crash_worker.py',tid],capture_output=True,timeout=40)
    assert crashed.returncode==87,(crashed.stdout,crashed.stderr)
    with Session(engine) as s:
        assert s.get(Task,tid).phase=='importing'
        assert s.scalar(select(func.count()).select_from(Interval).where(Interval.task_id==tid))==500
        assert s.scalar(select(func.count()).select_from(Result).where(Result.task_id==tid))==0
    recover(engine,tid)
    with Session(engine) as s:assert s.get(Task,tid).phase=='interrupted'
    run(engine,tid)
    with Session(engine) as s:
        task=s.get(Task,tid)
        assert task.phase=='completed',task.error
        assert s.scalar(select(func.count()).select_from(Interval).where(Interval.task_id==tid))==1344
        assert task.coverage['enabled_rules']==72 and task.coverage['cell_statuses'].get('未执行',0)==0
        check=s.scalar(select(Result).where(Result.task_id==tid,Result.rule_id=='R09'))
        assert check.calculated_numeric==Decimal('1344')
        count=s.scalar(select(func.count()).select_from(Result).where(Result.task_id==tid))
    run(engine,tid)
    with Session(engine) as s:assert s.scalar(select(func.count()).select_from(Result).where(Result.task_id==tid))==count
    with ExitStack() as stack:
        repeated=create_task(engine,'2026-02','合成恢复用例',{r:(p.name,stack.enter_context(p.open('rb'))) for r,p in [('report',report),('load',loadfile)]})
    run(engine,repeated)
    with Session(engine) as s:
        def amounts(task_id):
            return [(r.rule_id,r.check_type,r.reported,r.calculated,r.difference,r.status) for r in s.scalars(select(Result).where(Result.task_id==task_id).order_by(Result.rule_id,Result.check_type))]
        assert amounts(tid)==amounts(repeated)
    engine.dispose()

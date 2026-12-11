"""Create and calculate a two-file task via the same service as the API."""
import argparse,json,sys
from contextlib import ExitStack
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from app.config import settings
from app.services.jobs import create_task,run
from app.storage.db import engine_for
from app.storage.models import Task

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--report',type=Path,required=True);p.add_argument('--load',type=Path,required=True)
    p.add_argument('--month',required=True);p.add_argument('--test-db',action='store_true')
    p.add_argument('--conditions',type=Path)
    # 说明书 v2 只配置两个参考价；不传则用内置本月值。
    p.add_argument('--annual-price',default='344.845');p.add_argument('--monthly-price',default='397.575')
    p.add_argument('--output',type=Path,default=Path('reports/cli-task.json'))
    args=p.parse_args()
    if args.test_db:assert make_url(settings.database_url).database!=make_url(settings.test_database_url).database
    engine=engine_for(settings.test_database_url if args.test_db else settings.database_url)
    conditions=json.loads(args.conditions.read_text(encoding='utf-8')) if args.conditions else {}
    conditions.setdefault('annual_reference_price',args.annual_price)
    conditions.setdefault('monthly_reference_price',args.monthly_price)
    with ExitStack() as stack:
        tid=create_task(engine,args.month,'', {role:(path.name,stack.enter_context(path.open('rb'))) for role,path in [('report',args.report),('load',args.load)]},conditions)
    print('Task '+tid,flush=True);run(engine,tid)
    with Session(engine) as s:
        t=s.get(Task,tid);result=dict(task_id=tid,phase=t.phase,error=t.error,coverage=t.coverage)
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False),flush=True)
    engine.dispose()
    if result['phase']!='completed':raise SystemExit(1)
if __name__=='__main__':main()

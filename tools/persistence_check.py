import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from app.storage.db import engine_for
from app.storage.models import Task,Interval,Result,Review
from app.config import settings

def snapshot():
    engine=engine_for(settings.test_database_url)
    try:
        with Session(engine) as s:
            return {'counts':{m.__tablename__:s.scalar(select(func.count()).select_from(m)) for m in (Task,Interval,Result,Review)},'latest_decimals':[[r.task_id,str(r.difference)] for r in s.scalars(select(Result).where(Result.rule_id=='R09',Result.row==9).order_by(Result.id.desc()).limit(6))]}
    finally:engine.dispose()

if __name__=='__main__':
    target=Path('reports/persistence-before.json')
    for retry in range(30):
        try:data=snapshot();break
        except Exception:
            if retry==29:raise
            time.sleep(1)
    if '--after' in sys.argv:
        before=json.loads(target.read_text(encoding='utf-8'));assert before==data,(before,data)
        Path('reports/persistence-after.json').write_text(json.dumps({'passed':True,**data},ensure_ascii=False,indent=2),encoding='utf-8')
        print('PERSISTENCE PASSED '+json.dumps(data,ensure_ascii=False))
    else:
        target.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');print('PERSISTENCE SNAPSHOT SAVED')

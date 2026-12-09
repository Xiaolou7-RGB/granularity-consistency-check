"""Verify the running page/API with an existing synthetic test task only."""
import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.config import settings
from app.storage.db import engine_for
from app.storage.models import Task,Result

def main():
    engine=engine_for(settings.test_database_url)
    try:
        with Session(engine) as session:
            task=session.scalar(select(Task).where(Task.adjustment_version=='合成恢复用例',Task.phase=='completed').order_by(Task.created_at.desc()))
            if task is None:raise RuntimeError('缺少已完成的合成测试任务')
            result=session.scalar(select(Result).where(Result.task_id==task.id,Result.rule_id=='R10',Result.check_type=='in_report'))
            if result is None:raise RuntimeError('合成测试缺少 R10 结果')
            task_id,result_id=task.id,result.id
    finally:engine.dispose()
    with httpx.Client(base_url='http://127.0.0.1:8001',trust_env=False,timeout=60) as client:
        status=client.get('/api/ai/status');status.raise_for_status()
        info=status.json()
        assert info['provider']=='deepseek' and info['configured'] is True
        assert 'key' not in json.dumps(info).lower()
        started=time.perf_counter()
        response=client.post(f'/api/tasks/{task_id}/results/{result_id}/explain?use_model=true');response.raise_for_status()
        body=response.json()
        assert body['model_used'] is True,body.get('fallback_reason')
        assert body['provider']=='deepseek' and 'sheet1!J2' in body['text']
        record={'provider':info['provider'],'model':body['model'],'model_used':body['model_used'],
                'elapsed_seconds':round(time.perf_counter()-started,3),'endpoint_status':response.status_code,
                'data_used':'synthetic recovery fixture only; no business workbook sent',
                'model_status_exposes_key':False,'source_location_preserved':True}
    path=Path('reports/deepseek-service-check.json')
    path.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(record,ensure_ascii=False))

if __name__=='__main__':main()

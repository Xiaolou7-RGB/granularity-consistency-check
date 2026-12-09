from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.api import save_review,ReviewInput
from app.config import settings
from app.storage.db import engine_for
from app.storage.models import Task,Result

def test_voucher_is_scoped_and_cannot_override_machine_conclusion():
    engine=engine_for(settings.test_database_url);tid=str(uuid4())
    with Session(engine) as s,s.begin():
        s.add(Task(id=tid,month='2026-10',adjustment_version='合成测试',rule_version='test',implementation_version='test',phase='completed'))
        s.flush();r=Result(task_id=tid,sheet='sheet1',row=2,column='I',code='0001',rule_id='R09',check_type='source_sum',unit='MWh',status='依据不足',reason='合成缺源',evidence={})
        s.add(r);s.flush();rid=r.id
    request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=engine)))
    base={'request_id':uuid4(),'result_id':rid,'decision':'通过','comment':'合成凭证，仅验证接口范围，不构成业务豁免'}
    with pytest.raises(HTTPException) as error:
        save_review(tid,ReviewInput(**base,voucher={'number':'SYNTHETIC','month':'2026-09','rules':['R09']}),request)
    assert error.value.status_code==422
    body=ReviewInput(**base,voucher={'number':'SYNTHETIC','month':'2026-10','rules':['R09']})
    one=save_review(tid,body,request);two=save_review(tid,body,request);assert one['id']==two['id']
    with Session(engine) as s:assert s.get(Result,rid).status=='依据不足'
    engine.dispose()

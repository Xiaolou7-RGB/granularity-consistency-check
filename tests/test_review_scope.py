from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.api import ReviewInput, save_review
from app.storage.models import Result, Task
from tests.support_sqlite import sqlite_engine


def test_voucher_is_scoped_and_cannot_override_machine_conclusion(tmp_path):
    engine = sqlite_engine(tmp_path / 'review.sqlite')
    tid = str(uuid4())
    with Session(engine) as session, session.begin():
        session.add(Task(id=tid, month='2026-10', adjustment_version='合成测试',
                         rule_version='test', implementation_version='test', phase='completed'))
        session.flush()
        result = Result(task_id=tid, sheet='sheet1', row=2, column='I', code='0001',
                        rule_id='R09', check_type='inherited', unit='MWh',
                        status='依据不足', reason='合成缺源', evidence={})
        session.add(result)
        session.flush()
        rid = result.id
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=engine)))
    base = {'request_id': uuid4(), 'result_id': rid, 'decision': '通过',
            'comment': '合成凭证，仅验证接口范围，不构成业务豁免'}
    with pytest.raises(HTTPException) as error:
        save_review(tid, ReviewInput(**base, voucher={
            'number': 'SYNTHETIC', 'month': '2026-09', 'rules': ['R09']}), request)
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        save_review(tid, ReviewInput(**base, voucher={
            'number': 'SYNTHETIC', 'month': '2026-10', 'rules': ['R15']}), request)
    assert error.value.status_code == 422
    body = ReviewInput(**base, voucher={'number': 'SYNTHETIC', 'month': '2026-10', 'rules': ['R09']})
    one = save_review(tid, body, request)
    two = save_review(tid, body, request)
    assert one['id'] == two['id']
    with Session(engine) as session:
        assert session.get(Result, rid).status == '依据不足'
    engine.dispose()

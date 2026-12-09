from decimal import Decimal
from uuid import uuid4
import pytest
from alembic.config import Config
from alembic import command
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from app.config import settings
from app.storage.db import engine_for
from app.storage.models import Task, SourceFile, Subject, Interval, Result, Review

def test_a14_mysql_migration_and_decimal_persistence():
    url = settings.test_database_url
    if not url: pytest.fail('TEST_DATABASE_URL required; no fallback')
    if make_url(url).database == make_url(settings.database_url).database:
        pytest.fail('Integration tests require an independent database')
    config = Config('alembic.ini'); config.attributes['database_url'] = url
    command.upgrade(config, 'head'); command.upgrade(config, 'head')
    engine = engine_for(url)
    tid = str(uuid4()); amount = Decimal('-123.45000000000000000000001')
    with Session(engine) as s, s.begin():
        s.add(Task(id=tid, month='2026-10', adjustment_version='test', rule_version='test', implementation_version='test'))
        s.flush()
        s.add(Interval(task_id=tid,role='load',sheet='汇总',row=2,code='0001',settlement_day='2026-10-01',slot='00:30',q_da=amount,cells={}))
        r=Result(task_id=tid,sheet='sheet1',row=2,column='I',code='0001',rule_id='R09',check_type='test',reported='1',calculated='0',difference=amount,unit='MWh',status='存在差异',reason='test',evidence={'row':2})
        s.add(r); s.flush()
        s.add(Review(task_id=tid,result_id=r.id,request_id=str(uuid4()),decision='已记录意见',comment='test',voucher={}))
    engine.dispose(); engine = engine_for(url)
    with Session(engine) as s:
        assert s.query(Interval).filter_by(task_id=tid).one().q_da == amount
        assert s.query(Result).filter_by(task_id=tid).one().difference == amount
        assert s.query(Review).filter_by(task_id=tid).one().comment == 'test'
        assert s.scalar(text('SELECT version_num FROM alembic_version')) == '0002'
    engine.dispose()

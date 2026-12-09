from collections import defaultdict
from dataclasses import asdict
from decimal import Decimal, localcontext
from pathlib import Path
import json
from sqlalchemy import insert, delete
from sqlalchemy.orm import Session
from app.ingest.excel import value, settlement_date, timestamp
from app.ingest.probe import probe
from app.rules.numeric import exact_db, rounded
from app.rules.monthly_comparison import LogicStatistics
from app.storage.models import Subject, Interval, Result, Task

def encode_cells(row, *, include_number_format=False):
    return {col: {'value': str(c.value) if isinstance(c.value, Decimal) else c.value,
                  'kind': c.kind, 'raw': c.raw, 'formula': c.formula, 'coordinate': c.coordinate,
                  **({'number_format': c.number_format} if include_number_format else {})}
            for col, c in row.items()}

def source_number(row,col):
    return col in row and isinstance(value(row,col),Decimal) and row[col].formula is None

class Aggregate:
    def __init__(self):
        self.sums = defaultdict(Decimal)
        self.cached_rows=defaultdict(list)
        self.missing = defaultdict(list)
        self.identities = set()
        self.rows = []
        self.da = Decimal(0); self.rt = Decimal(0)
        self.da_missing = []; self.rt_missing = []
        self.contract_fee=Decimal(0);self.contract_missing=[]
        self.rt_weighted=Decimal(0);self.rt_weighted_missing=[]
        self.recovery=Decimal(0);self.recovery_missing=[]

    def add(self, n, row, coefficient, limits=None):
        self.rows.append(n)
        self.identities.add((str(value(row, 'A')), str(value(row, 'C'))))
        for col in ('G','I','J','L','Y','Z','AA','AB','AC','AE','AF','AH','AI','AK','AL','AN','AO','AQ','AR','AS'):
            v = value(row, col)
            if source_number(row,col): self.sums[col] += v
            elif col in ('AR','AS') and isinstance(v,Decimal):
                # This is the explicitly required fee-cache comparison, separate
                # from the independent quantity/price recalculation below.
                self.sums[col]+=v;self.cached_rows[col].append(n)
            else: self.missing[col].append(n)
        for name, required in [('da',('Y','Z')), ('rt',('Y','AA','AB'))]:
            if coefficient is None or any(not source_number(row,c) for c in required):
                getattr(self, name+'_missing').append(n); continue
            if name == 'da': amount = rounded(rounded(value(row,'Y'),4)*rounded(value(row,'Z'),2)*coefficient,2)
            else: amount = rounded(rounded(rounded(value(row,'AA'),4)-rounded(value(row,'Y'),4),4)*rounded(value(row,'AB'),2)*coefficient,2)
            setattr(self, name, getattr(self, name)+amount)
        if all(source_number(row,c) for c in ('AA','AB')):
            self.rt_weighted+=value(row,'AA')*value(row,'AB')
        else:self.rt_weighted_missing.append(n)
        qcols=('G','J','AC','AF','AI','AL','AO');fcols=('I','L','AE','AH','AK','AN','AQ')
        if coefficient is not None and all(source_number(row,c) for c in qcols+fcols+('Z',)):
            self.contract_fee+=rounded(sum((value(row,c) for c in fcols),Decimal(0))-sum((value(row,c) for c in qcols),Decimal(0))*rounded(value(row,'Z'),2)*coefficient,2)
        else:self.contract_missing.append(n)
        if limits and coefficient is not None and all(source_number(row,c) for c in ('Y','AA','Z','AB')):
            qd,qr=value(row,'Y'),value(row,'AA');pd=rounded(value(row,'Z'),2)*coefficient;pr=rounded(value(row,'AB'),2)*coefficient
            up,low,multiple=limits
            if qd>up*qr and pd<pr:self.recovery+=rounded((qd-up*qr)*multiple*(pr-pd),2)
            elif qd<low*qr and pd>pr:self.recovery+=rounded((low*qr-qd)*multiple*(pd-pr),2)
        else:self.recovery_missing.append(n)

def parameter_data(path):
    from app.ingest.excel import Excel
    result = {}
    with Excel(path) as wb:
        for sheet in ('逻辑表','规则月结'):
            for n, row in wb.rows(sheet, limit=50):
                if value(row,'C') is not None:
                    result[f'{sheet}!D{n}'] = row.get('D')
    return result

def import_task(engine, task_id, paths, directory, update):
    if 'settlement' not in paths:
        from app.services.importer_v2 import import_task as import_v2
        return import_v2(engine,task_id,paths,directory,update)
    aggregates = defaultdict(Aggregate)
    parameters = parameter_data(paths['settlement'])
    coefficient_cell = parameters.get('逻辑表!D2')
    coefficient = coefficient_cell.value if coefficient_cell and isinstance(coefficient_cell.value,Decimal) and coefficient_cell.formula is None else None
    limits=tuple(parameters.get(f'逻辑表!D{r}').value if parameters.get(f'逻辑表!D{r}') else None for r in (7,8,9))
    if any(not isinstance(x,Decimal) for x in limits):limits=None
    batch = []
    subjects, monthly, logic = [], [], LogicStatistics()
    def flush():
        if batch:
            with engine.begin() as conn: conn.execute(insert(Interval),batch)
            batch.clear()
    def consume(role,sheet,n,row):
        if role == 'report' and n > 1 and value(row,'B') is not None and not any('合计' in str(value(row,c) or '') for c in ('A','B','C','D','E','F')):
            subjects.append({'task_id':task_id,'sheet':sheet,'row':n,'code':str(value(row,'B')),'name':str(value(row,'C')),'cells':encode_cells(row)})
        if role == 'load' and value(row,'B') is not None:
            code = str(value(row,'B'))
            # All aggregation is performed in the selected settlement month only.
            day = settlement_date(value(row,'D'))
            if day.strftime('%Y-%m') == month: aggregates[code].add(n,row,coefficient,limits)
            entry = {'task_id':task_id,'role':role,'sheet':sheet,'row':n,'code':code,
                     'settlement_day':day.isoformat(),'slot':timestamp(value(row,'E')).isoformat(sep=' '),'cells':encode_cells(row)}
            for field,col in [('q_da','Y'),('q_rt','AA'),('p_da','Z'),('p_rt','AB')]:
                v=value(row,col); entry[field]=exact_db(v) if isinstance(v,Decimal) else None
            batch.append(entry)
            if len(batch)>=500: flush()
        if role == 'settlement' and sheet == '规则月结':
            name = value(row,'G')
            if name is not None and '合计' not in str(name) and isinstance(value(row,'F'),Decimal):
                monthly.append({'row':n,'name':str(name),'cells':encode_cells(row)})
        if role == 'settlement' and sheet == '逻辑表':
            logic.add(n, row)
    with Session(engine) as session:
        month = session.get(Task,task_id).month
    with localcontext() as ctx:
        ctx.prec=65
        diagnostics = probe(paths['report'],paths['load'],paths['settlement'],month,update,consume,require_load_month=True)
    flush()
    if diagnostics['header_mismatches']: raise ValueError('报表表头映射冲突：'+json.dumps(diagnostics['header_mismatches'],ensure_ascii=False))
    expected_headers={'A':'主体名称','B':'主体编码','C':'类型','D':'日期','E':'时间','Y':'日前电量','Z':'日前电价','AA':'实时电量','AB':'实时电价','AR':'日前市场','AS':'实时市场'}
    if any(diagnostics['load']['headers'].get(c)!=v for c,v in expected_headers.items()):
        raise ValueError('负荷汇总表字段不匹配，停止计算并核对受影响规则 R02–R46')
    with engine.begin() as conn: conn.execute(insert(Subject),subjects)
    (directory/'diagnostics.json').write_text(json.dumps(diagnostics,ensure_ascii=False,indent=2),encoding='utf-8')
    return subjects, aggregates, parameters, monthly, logic, diagnostics

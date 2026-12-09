"""Two-workbook ingestion. Only 汇总 and explicitly named load/Sheet1 clues are read."""
from collections import defaultdict, Counter
from decimal import Decimal, localcontext
import json
import time
from sqlalchemy import insert
from sqlalchemy.orm import Session
from app.config import settings
from app.ingest.excel import Excel, value, fingerprint, settlement_date, timestamp
from app.ingest.probe import workbook_report_rows, read_report_month, calendar_slots, quality
from app.rules.catalog import check_report_headers
from app.rules.numeric import rounded, exact_db
from app.services.importer import encode_cells, source_number
from app.storage.models import Task, Subject, Interval

D = Decimal
PAIRS = (('G','I'),('J','L'),('AC','AE'),('AF','AH'),('AI','AK'),('AL','AN'),('AO','AQ'))
QCOLS = tuple(q for q, _ in PAIRS)
FCOLS = tuple(f for _, f in PAIRS)

def recovery(qd, qr, pd, pr):
    qd, qr = rounded(qd,4), rounded(qr,4)
    if qd > D('1.10')*qr and pd < pr:
        return rounded((qd-D('1.10')*qr)*D('1.05')*(pr-pd),2)
    if qd < D('0.90')*qr and pd > pr:
        return rounded((D('0.90')*qr-qd)*D('1.05')*(pd-pr),2)
    return D(0)

class Aggregate:
    def __init__(self, options=None):
        self.options = options or {}
        self.sums = defaultdict(Decimal)
        self.missing = defaultdict(list)
        self.rows = []
        self.identities = set()
        self.metrics = defaultdict(Decimal)
        self.metric_missing = defaultdict(list)
        # 首条完整记录的输入与该时段费用，供详情说明做代入展示；不参与计算。
        self.samples = {}
        self.pairs = {q:dict(valid=0, double_blank=0, single_missing=0, q=D(0), amount=D(0), examples=[],valid_examples=[]) for q,_ in PAIRS}

    def add(self, n, row):
        self.rows.append(n)
        self.identities.add((str(value(row,'A') or ''), str(value(row,'C') or '')))
        for col in QCOLS+FCOLS+('Y','Z','AA','AB'):
            if source_number(row,col): self.sums[col] += value(row,col)
            else: self.missing[col].append(n)
        for q,f in PAIRS:
            p=self.pairs[q]
            if source_number(row,q) and source_number(row,f):
                p['valid']+=1; p['q']+=value(row,q); p['amount']+=value(row,f)
                if len(p['valid_examples'])<10:p['valid_examples'].append([f'{q}{n}',f'{f}{n}'])
            else:
                blank = all(value(row,c) is None for c in (q,f))
                p['double_blank' if blank else 'single_missing']+=1
                if len(p['examples'])<10:p['examples'].append([f'{q}{n}',f'{f}{n}'])
        state=self.options.get('price_state','unknown')
        k=D(self.options['coefficient']) if state=='unprocessed' and self.options.get('coefficient') is not None else D(1)
        specs={'O':('Y','Z'), 'Q':('Y','AA','AB'), 'AM':('Y','AA','Z','AB'),
               'W':QCOLS+FCOLS+('Z',), 'weighted_rt':('AA','AB'), 'rounded_da':('Y',)}
        for metric,cols in specs.items():
            if any(not source_number(row,c) for c in cols):
                self.metric_missing[metric].append(n); continue
            y=lambda c:value(row,c)
            if metric=='O':v=rounded(rounded(y('Y'),4)*rounded(y('Z'),2)*k,2)
            elif metric=='Q':v=rounded(rounded(rounded(y('AA'),4)-rounded(y('Y'),4),4)*rounded(y('AB'),2)*k,2)
            elif metric=='AM':v=recovery(y('Y'),y('AA'),rounded(y('Z'),2)*k,rounded(y('AB'),2)*k)
            elif metric=='W':v=rounded(sum((y(c) for c in FCOLS),D(0))-sum((y(c) for c in QCOLS),D(0))*rounded(y('Z'),2)*k,2)
            elif metric=='weighted_rt':v=y('AA')*rounded(y('AB'),2)*k
            else:v=rounded(y('Y'),4)
            if metric in ('O','Q','W','AM') and metric not in self.samples:
                self.samples[metric]={'row':n,'inputs':{c:str(y(c)) for c in cols},'fee':str(v),'k':str(k)}
            self.metrics[metric]+=v

def json_safe(v):
    if isinstance(v,Decimal):return str(v)
    if isinstance(v,dict):return {k:json_safe(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)):return [json_safe(x) for x in v]
    return v

def import_task(engine, tid, paths, directory, update):
    started=time.perf_counter()
    catalog=json.loads((directory/'rules.json').read_text(encoding='utf-8'))
    options=catalog.get('conditions',{})
    with Session(engine) as s:month=s.get(Task,tid).month
    subjects=[]; totals=[]; header={}
    with Excel(paths['report']) as wb:
        for kind,n,row in workbook_report_rows(wb):
            if kind=='header':header=row
            elif kind=='total':totals.append(n)
            elif kind in ('subject','unclassified'):
                subjects.append(dict(task_id=tid,sheet='sheet1',row=n,code=str(value(row,'B') or ''),name=str(value(row,'C') or ''),cells=encode_cells(row,include_number_format=True)))
    conflicts=check_report_headers(catalog['rules'],header)
    if conflicts:raise ValueError('report/sheet1 字段冲突：'+str(conflicts))
    aggregates=defaultdict(lambda:Aggregate(options)); keys=defaultdict(lambda:defaultdict(list))
    months=Counter();cross=[];invalid=[];names=defaultdict(set); fingerprints={}; duplicate_conflicts=[]
    batch=[];records=0;load_header={};clues={}
    def flush():
        if batch:
            with engine.begin() as conn:conn.execute(insert(Interval),batch)
            batch.clear()
    with localcontext() as ctx, Excel(paths['load']) as wb:
        ctx.prec=65
        if 'Sheet1' in wb.sheets:
            for n,row in wb.rows('Sheet1',limit=72):
                for c in (('U',) if 40<=n<=70 else ('J',) if n==72 else ()):
                    cell=row.get(c)
                    if cell:clues[f'load/Sheet1!{c}{n}']=dict(value=str(cell.value),formula=cell.formula,confirmed=False)
        for n,row in wb.rows('汇总'):
            if n==1:load_header={c:str(v.value) for c,v in row.items()};continue
            if not any(c.value is not None for c in row.values()):continue
            code=str(value(row,'B') or '')
            try:
                if not code:raise ValueError('缺主体编码B')
                day=settlement_date(value(row,'D'),wb.epoch);slot=timestamp(value(row,'E'),wb.epoch)
            except ValueError as e:
                invalid.append(dict(row=n,code=code,reason=str(e)));continue
            m=day.strftime('%Y-%m');months[m]+=1
            if m!=month:cross.append(n);continue
            key=(day.isoformat(),slot.isoformat(sep=' '));keys[code][key].append(n)
            sig=tuple((c,v.raw,str(v.value),v.formula) for c,v in row.items())
            # Store only repeated-key signatures, not a second copy of the workbook.
            from hashlib import sha256
            digest=sha256(repr(sig).encode()).digest()
            if (code,key) in fingerprints and fingerprints[code,key]!=digest:duplicate_conflicts.append(dict(code=code,rows=keys[code][key].copy()))
            fingerprints[code,key]=digest
            aggregates[code].add(n,row);records+=1
            batch.append(dict(task_id=tid,role='load',sheet='汇总',row=n,code=code,settlement_day=key[0],slot=key[1],cells=encode_cells(row),
                              **{f:exact_db(value(row,c)) if source_number(row,c) else None for f,c in [('q_da','Y'),('q_rt','AA'),('p_da','Z'),('p_rt','AB')]}))
            if len(batch)>=500:flush()
            if records%10000==0:update(f'load {records}')
    flush()
    if months and month not in months:raise ValueError(f'负荷「汇总」D 列没有 {month} 的记录，读到 {sorted(months)}')
    required={'A':'主体名称','B':'主体编码','C':'类型','D':'日期','E':'时间','Y':'日前电量','Z':'日前电价','AA':'实时电量','AB':'实时电价'}
    if any(load_header.get(c)!=v for c,v in required.items()):raise ValueError('load/汇总 字段映射不匹配：'+str(required))
    expected=set(calendar_slots(month)); bad={c:q for c,k in keys.items() if any((q:=quality(k,expected)).values())}
    for item in invalid:bad.setdefault(item['code'],{}).setdefault('invalid',[]).append(item)
    counts=Counter(s['code'] for s in subjects)
    diag=dict(schema='sheet1-v2',month=month,conditions=options,catalog=catalog,market_scope_confirmed=options.get('market_scope_confirmed',False),
              source_files={r:dict(sha256=fingerprint(p),name=p.name) for r,p in paths.items()},rule_version=catalog['version'],rule_count=72,
              header_mismatches=conflicts,report=dict(subjects=len(subjects),unique_codes=len(counts),columns=72,cells=len(subjects)*72,total_rows=totals,
              duplicate_codes={c:[s['row'] for s in subjects if s['code']==c] for c,n in counts.items() if n>1}),
              load=dict(subjects=len(aggregates),records=records,unique_keys=sum(len(k) for k in keys.values()),quality_failures=bad,headers=load_header,
                        records_by_month=dict(months),cross_month_rows=cross,duplicate_conflicts=duplicate_conflicts,invalid=invalid),
              missing_load_subjects=[{k:s[k] for k in ('row','code','name')} for s in subjects if s['code'] not in aggregates],
              parameter_clues=clues,timings={'load_report_seconds':round(time.perf_counter()-started,3)})
    with engine.begin() as conn:conn.execute(insert(Subject),subjects)
    (directory/'diagnostics.json').write_text(json.dumps(diag,ensure_ascii=False,indent=2),encoding='utf-8')
    return subjects,aggregates,{},[],None,diag

"""Two-workbook ingestion. Only 汇总 and explicitly named load/Sheet1 clues are read."""
from collections import defaultdict, Counter
from contextlib import nullcontext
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
from app.rules import spec_v2 as S
from app.services.importer import encode_cells, source_number
from app.storage.models import Task, Subject, Interval

D = Decimal
PAIRS = (('G','I'),('J','L'),('AC','AE'),('AF','AH'),('AI','AK'),('AL','AN'),('AO','AQ'))
QCOLS = tuple(q for q, _ in PAIRS)
FCOLS = tuple(f for _, f in PAIRS)
# 说明书第 3 页「字段计算规格」：逐点舍入顺序为 量4位、价2位、单点费用2位。
CONST = S.CONSTANTS


def recovery(q_da, q_rt, p_da, p_rt):
    """日前实时偏差收益回收的单点值（说明书 S5、逻辑表 AB 列口径）。"""
    q_da, q_rt = rounded(q_da, 4), rounded(q_rt, 4)
    p_da, p_rt = rounded(p_da, 2) * CONST['limit_coefficient'], rounded(p_rt, 2) * CONST['limit_coefficient']
    if q_da > CONST['da_upper'] * q_rt and p_da < p_rt:
        return rounded((q_da - CONST['da_upper'] * q_rt) * CONST['da_multiple'] * (p_rt - p_da), 2)
    if q_da < CONST['da_lower'] * q_rt and p_da > p_rt:
        return rounded((CONST['da_lower'] * q_rt - q_da) * CONST['da_multiple'] * (p_da - p_rt), 2)
    return D(0)


class Aggregate:
    """按主体聚合负荷侧逐点明细，同时保留 S0–S6 需要的逐点指标。

    合约按「电量／电费」成对取值：两侧都空白表示本月没有这笔交易，按 Excel
    求和口径计 0；只有一侧空白属于单边缺失，该时点不参与逐点指标并留证。
    """

    def __init__(self, options=None):
        self.options = options or {}
        self.sums = defaultdict(Decimal)
        self.missing = defaultdict(list)
        self.rows = []
        self.identities = set()
        self.metrics = defaultdict(Decimal)
        self.metric_missing = defaultdict(list)
        self.pair_blank = defaultdict(int)
        self.pair_single = defaultdict(list)
        # 首条完整记录的输入与单点结果，供详情说明做代入展示；不参与计算。
        self.samples = {}

    def add(self, n, row):
        self.rows.append(n)
        self.identities.add((str(value(row,'A') or ''), str(value(row,'C') or '')))
        point = {}
        for q, f in PAIRS:
            q_value = value(row, q) if source_number(row, q) else None
            f_value = value(row, f) if source_number(row, f) else None
            if q_value is None and f_value is None:
                self.pair_blank[q] += 1
            elif q_value is None or f_value is None:
                # 单边缺失：仍按 Excel 求和口径把空白侧计 0，但保留缺口证据。
                self.pair_single[q].append(n)
            point[q] = q_value if q_value is not None else D(0)
            point[f] = f_value if f_value is not None else D(0)
        for column in QCOLS + FCOLS:
            if point[column] is not None:
                self.sums[column] += point[column]
        # 日前/实时电费：源列已是逐点「量×价」乘积，直接按 Excel SUM 口径加总。
        # 源表这两列可能是公式（有缓存值），因此不套 source_number 的“非公式”要求，只认 Decimal 值。
        for column in ('AR', 'AS'):
            current = value(row, column)
            if isinstance(current, D):
                self.sums[column] += current
        for column in ('Y', 'Z', 'AA', 'AB'):
            current = value(row, column) if source_number(row, column) else None
            point[column] = current
            if current is None:
                self.missing[column].append(n)
            else:
                self.sums[column] += current
        k = CONST['limit_coefficient']
        if point['Y'] is not None and point['Z'] is not None:
            q_da, p_da = rounded(point['Y'], 4), rounded(point['Z'], 2) * k
            fee = rounded(q_da * p_da, 2)
            self.metrics['O'] += fee
            if 'O' not in self.samples:
                self.samples['O'] = {'row': n, 'inputs': {'Y': str(point['Y']), 'Z': str(point['Z'])},
                                     'fee': str(fee), 'k': str(k)}
        else:
            self.metric_missing['O'].append(n)
        if point['Y'] is not None and point['AA'] is not None and point['AB'] is not None:
            deviation = rounded(point['AA'] - point['Y'], 4)
            fee = rounded(deviation * rounded(point['AB'], 2) * k, 2)
            self.metrics['Q'] += fee
            if 'Q' not in self.samples:
                self.samples['Q'] = {'row': n,
                                     'inputs': {'Y': str(point['Y']), 'AA': str(point['AA']), 'AB': str(point['AB'])},
                                     'fee': str(fee), 'k': str(k)}
        else:
            self.metric_missing['Q'].append(n)
        if point['Z'] is not None:
            # 空白侧按 0 计入（Excel SUM 口径）；逐点用未舍入的日前价，月合计时再整体保留 2 位。
            quantity = sum((point[c] for c in QCOLS if point[c] is not None), D(0))
            amount = sum((point[c] for c in FCOLS if point[c] is not None), D(0))
            fee = amount - quantity * point['Z'] * k
            self.metrics['W'] += fee
            if 'W' not in self.samples:
                self.samples['W'] = {'row': n, 'inputs': {**{c: str(point[c]) for c in FCOLS + QCOLS},
                                                         'Z': str(point['Z'])},
                                     'fee': str(fee), 'k': str(k), 'price': str(point['Z'])}
        else:
            self.metric_missing['W'].append(n)
        if all(point[c] is not None for c in ('Y','AA','Z','AB')):
            fee = recovery(point['Y'], point['AA'], point['Z'], point['AB'])
            self.metrics['AM'] += fee
            if 'AM' not in self.samples:
                self.samples['AM'] = {'row': n, 'inputs': {c: str(point[c]) for c in ('Y','AA','Z','AB')},
                                      'fee': str(fee), 'k': str(k)}
        else:
            self.metric_missing['AM'].append(n)
        if point['AA'] is not None and point['AB'] is not None:
            # 实时全电量均价按最终口径用源值加权（不再逐点取整电量/电价）。
            quantity = point['AA']
            self.metrics['wtq'] += quantity
            self.metrics['wt'] += quantity * point['AB'] * k
        else:
            self.metric_missing['wt'].append(n)

def json_safe(v):
    if isinstance(v,Decimal):return str(v)
    if isinstance(v,dict):return {k:json_safe(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)):return [json_safe(x) for x in v]
    return v

def import_task(engine, tid, paths, directory, update, *, month=None, persist=True):
    from app.services.load_store import publication, UnorderedRows
    if month is None:
        with Session(engine) as session: month=session.get(Task,tid).month
    catalog=json.loads((directory/'rules.json').read_text(encoding='utf-8'))
    if persist and settings.shared_load and 'report' in paths:
        try:
            with publication(engine,tid,paths,catalog,month) as store:
                return _import(engine,tid,paths,directory,update,month,persist,catalog,store)
        except UnorderedRows:
            pass  # Preserve legacy sorting and duplicate-row errors.
    return _import(engine,tid,paths,directory,update,month,persist,catalog,None)


def _import(engine,tid,paths,directory,update,month,persist,catalog,store):
    from app.services.load_store import Writer
    started=time.perf_counter()
    options=catalog.get('conditions',{})
    subjects=[]; totals=[]; header={}
    with Excel(paths['report']) if 'report' in paths else nullcontext() as wb:
        if wb is None:
            report_rows = []
        else:
            report_rows = workbook_report_rows(wb)
        for kind,n,row in report_rows:
            if kind=='header':header=row
            elif kind=='total':totals.append(n)
            elif kind in ('subject','unclassified'):
                subjects.append(dict(task_id=tid,sheet='sheet1',row=n,code=str(value(row,'B') or ''),name=str(value(row,'C') or ''),cells=encode_cells(row,include_number_format=True)))
    conflicts=check_report_headers(catalog['rules'],header) if 'report' in paths else []
    if conflicts:raise ValueError('report/sheet1 字段冲突：'+str(conflicts))
    from app.storage.models import LoadSnapshot
    from app.services.load_store import encode,unpack
    if isinstance(store,LoadSnapshot):
        cached = unpack(store.payload,store.version)
        load_diag,clues = cached['load'],cached['clues']
        aggregates = restore(cached['subjects'],options)
    else:
        aggregates,load_diag,clues = parse_load(engine,tid,paths,update,month,persist,options,store)
        if isinstance(store,Writer):
            # Capture before computation, which can populate defaultdict entries.
            subjects_data = {c:{**vars(agg),'identities':sorted(agg.identities)} for c,agg in aggregates.items()}
            store.finish(encode(dict(subjects=subjects_data,load=load_diag,clues=clues)),load_diag['records'])
    counts=Counter(s['code'] for s in subjects)
    diag=dict(schema='sheet1-v2',month=month,conditions=options,catalog=catalog,market_scope_confirmed=options.get('market_scope_confirmed',False),
              source_files={r:dict(sha256=fingerprint(p),name=p.name) for r,p in paths.items()},rule_version=catalog['version'],rule_count=72,
              header_mismatches=conflicts,report=dict(subjects=len(subjects),unique_codes=len(counts),columns=72,cells=len(subjects)*72,total_rows=totals,
              duplicate_codes={c:[s['row'] for s in subjects if s['code']==c] for c,n in counts.items() if n>1}),
              load=load_diag,
              missing_load_subjects=[{k:s[k] for k in ('row','code','name')} for s in subjects if s['code'] not in aggregates],
              parameter_clues=clues,timings={'load_report_seconds':round(time.perf_counter()-started,3)})
    if subjects and persist:
        with engine.begin() as conn:conn.execute(insert(Subject),subjects)
    (directory/'diagnostics.json').write_text(json.dumps(diag,ensure_ascii=False,indent=2),encoding='utf-8')
    return subjects,aggregates,options,[],None,diag


def restore(subjects,options):
    # JSON preserves input order. Only sums and metrics contain Decimal values.
    aggregates=defaultdict(lambda:Aggregate(options))
    for code, data in subjects.items():
        agg=aggregates[code]
        for field in ('sums','metrics'):
            getattr(agg,field).update((k,D(v)) for k,v in data[field].items())
        for field in ('missing','metric_missing','pair_blank','pair_single','samples'):
            getattr(agg,field).update(data[field])
        agg.rows=data['rows']
        agg.identities={tuple(v) for v in data['identities']}
    return aggregates


def parse_load(engine,tid,paths,update,month,persist,options,store):
    from app.services.load_store import Writer
    aggregates=defaultdict(lambda:Aggregate(options)); keys=defaultdict(lambda:defaultdict(list))
    months=Counter();cross=[];invalid=[];names=defaultdict(set); fingerprints={}; duplicate_conflicts=[]
    batch=[];records=0;load_header={};clues={}
    def flush():
        if batch:
            if isinstance(store,Writer):
                store.add(batch)
            elif persist and store is None:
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
            if persist:
                batch.append(dict(task_id=tid,role='load',sheet='汇总',row=n,code=code,settlement_day=key[0],slot=key[1],cells=encode_cells(row),
                                  **{f:exact_db(value(row,c)) if source_number(row,c) else None for f,c in [('q_da','Y'),('q_rt','AA'),('p_da','Z'),('p_rt','AB')]}))
                if len(batch)>=500:flush()
            if records%10000==0:update(f'load {records}')
    flush()
    if 'report' not in paths and not records:
        raise ValueError(f'负荷「汇总」没有 {month} 的有效记录，不能生成空白报表')
    if months and month not in months:raise ValueError(f'负荷「汇总」D 列没有 {month} 的记录，读到 {sorted(months)}')
    required={'A':'主体名称','B':'主体编码','C':'类型','D':'日期','E':'时间','Y':'日前电量','Z':'日前电价','AA':'实时电量','AB':'实时电价'}
    if any(load_header.get(c)!=v for c,v in required.items()):raise ValueError('load/汇总 字段映射不匹配：'+str(required))
    expected=set(calendar_slots(month)); bad={c:q for c,k in keys.items() if any((q:=quality(k,expected)).values())}
    for item in invalid:bad.setdefault(item['code'],{}).setdefault('invalid',[]).append(item)
    return aggregates,dict(subjects=len(aggregates),records=records,unique_keys=sum(len(k) for k in keys.values()),quality_failures=bad,headers=load_header,
                        records_by_month=dict(months),cross_month_rows=cross,duplicate_conflicts=duplicate_conflicts,invalid=invalid),clues

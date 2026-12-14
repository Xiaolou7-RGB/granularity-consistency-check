"""Five-step workflow around immutable generated rows and original two-file Tasks."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
from pathlib import Path
from weakref import WeakKeyDictionary
from uuid import uuid4
import getpass
import json
import re
import shutil

from sqlalchemy import select, insert, text
from sqlalchemy.orm import Session
from app.config import settings
from app.ingest.excel import Excel, fingerprint
from app.rules.catalog import load
from app.services import jobs, read_cache
from app.services.generation import generate
from app.services.importer_v2 import import_task
from app.services.result_status import display_status, verification_method
from app.services.field_guidance import guidance
from app.storage.models import Settlement, GeneratedSubject, SettlementRun, TypeApproval, Task, Subject, Result, SourceFile

TYPES = ('批发用户', '售电公司')
TOTAL_COLUMNS = 'G I J K O Q W AJ AK AL AM AN AH BO AD AE AF AG'.split()
MARKET = set('L M AD AE AF AG'.split())
FIELD_LIMITS = Path(__file__).resolve().parents[1] / 'static' / 'field-limits.json'


class Conflict(ValueError): pass


def verify_snapshot(path, expected):
    try:
        actual = fingerprint(path)
    except OSError as exc:
        raise Conflict('输入快照无法读取，请重新上传') from exc
    if actual != expected: raise Conflict('输入快照指纹变化')


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(',', ':')).encode()).hexdigest()


def get(session, sid, lock=False):
    stmt = select(Settlement).where(Settlement.id == sid)
    item = session.scalar(stmt.with_for_update() if lock else stmt)
    if not item: raise Conflict('流程任务不存在')
    return item


def create(engine, month, name, stream, conditions):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month): raise ValueError('月份格式为 YYYY-MM')
    options = jobs.validate_conditions(conditions, month)
    if not name.lower().endswith('.xlsx'): raise ValueError('仅支持 .xlsx 工作簿')
    sid = str(uuid4())
    with jobs.staging(sid) as directory:
        path = directory / 'load.xlsx'
        with path.open('wb') as output: shutil.copyfileobj(stream, output, 1024 * 1024)
        with Excel(path) as wb:
            if '汇总' not in wb.sheets: raise ValueError('负荷表缺少「汇总」页签')
        catalog = {**load(), 'conditions': options}
        (directory / 'rules.json').write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
    path = settings.data_dir / sid / 'load.xlsx'
    with Session(engine) as session, session.begin():
        session.add(Settlement(id=sid, month=month, load_name=Path(name).name, load_path=str(path.resolve()),
            load_sha256=fingerprint(path), catalog=catalog, implementation_version=jobs.implementation_version()))
    start_generation(engine, sid)
    return sid


def start_generation(engine, sid):
    with Session(engine) as session, session.begin():
        item = get(session, sid, True)
        if session.scalar(select(GeneratedSubject.id).where(GeneratedSubject.settlement_id == sid).limit(1)):
            return
        if item.phase == 'generating': return
        if item.current_task_id: raise Conflict('已有核对轮次，不能覆盖生成快照')
        item.phase = 'generating'; item.error = None
    jobs.submit(run_generation, engine, sid)


def run_generation(engine, sid):
    with engine.connect() as connection:
        key = 'generation:' + sid
        if connection.scalar(text('SELECT GET_LOCK(:key,0)'), {'key': key}) != 1: return
        try:
            def update(message):
                with Session(engine) as session, session.begin():
                    get(session, sid).progress = {'message': message}
            with Session(engine) as session:
                item = get(session, sid)
                if item.phase != 'generating': return
                if fingerprint(item.load_path) != item.load_sha256: raise ValueError('负荷输入快照指纹变化')
                if item.implementation_version != jobs.implementation_version() or item.catalog['version'] != load()['version']:
                    raise ValueError('实现或规则版本已改变，请新建任务保留旧版本')
                dataset = import_task(engine, sid, {'load': Path(item.load_path)}, settings.data_dir / sid, update,
                                      month=item.month, persist=False)
                diag = dataset[-1]
                rows = generate(dataset[1], diag, item.catalog)
            with Session(engine) as session, session.begin():
                item = get(session, sid, True)
                session.execute(insert(GeneratedSubject), [dict(settlement_id=sid, **row) for row in rows])
                diag['generation_stats'] = generation_stats(((r['code'],r['subject_type'],r['cells']) for r in rows), diag)
                item.diagnostics = diag; item.phase = 'generated'; item.progress = {'message': '生成完成'}
        except Exception as exc:
            with Session(engine) as session, session.begin():
                item = get(session, sid); item.phase = 'failed'; item.error = f'{type(exc).__name__}: {exc}'
        finally:
            connection.execute(text('SELECT RELEASE_LOCK(:key)'), {'key': key})


def add_report(engine, sid, name, stream):
    with Session(engine) as session, session.begin():
        item = get(session, sid, True)
        if item.phase in ('generating', 'checking'): raise Conflict('本轮正在计算，请等待完成')
        if not session.scalar(select(GeneratedSubject.id).where(GeneratedSubject.settlement_id == sid).limit(1)):
            raise Conflict('请先完成单负荷生成')
        if item.catalog['version'] != load()['version'] or item.implementation_version != jobs.implementation_version():
            raise Conflict('实现或规则版本已改变，请新建任务保留原生成快照')
        verify_snapshot(item.load_path, item.load_sha256)
        with Path(item.load_path).open('rb') as load_stream:
            tid = jobs.create_task(engine, item.month, '', {'load': (item.load_name, load_stream), 'report': (name, stream)}, item.catalog['conditions'],
                                   shared_path=item.load_path if settings.shared_load else None,session=session)
        number = len(session.scalars(select(SettlementRun).where(SettlementRun.settlement_id == sid)).all()) + 1
        session.add(SettlementRun(task_id=tid, settlement_id=sid, number=number))
        item.current_task_id = tid; item.phase = 'checking'; item.error = None
    jobs.submit(run_check, engine, sid, tid)
    return tid


def sync(session, item, task=None):
    if item.phase == 'checking' and item.current_task_id:
        task = task or session.get(Task, item.current_task_id)
        item.progress = task.progress
        if task.phase == 'completed': item.phase = 'checked'; item.error = None
        elif task.phase in ('failed', 'interrupted'):
            item.phase = task.phase; item.error = task.error


def run_check(engine, sid, tid):
    jobs.run(engine, tid)
    with Session(engine) as session, session.begin(): sync(session, get(session, sid, True))


def recover(engine):
    queued = []
    with Session(engine) as session, session.begin():
        for item in session.scalars(select(Settlement)):
            sync(session, item)
            if item.phase == 'checking' and session.get(Task,item.current_task_id).phase == 'queued':
                queued.append((item.id,item.current_task_id))
            if item.phase == 'generating' and session.scalar(text('SELECT IS_USED_LOCK(:key)'), {'key': 'generation:' + item.id}) is None:
                item.phase = 'interrupted'; item.error = '服务退出时生成尚未完成，可从输入快照重试'
    for sid,tid in queued: jobs.submit(run_check,engine,sid,tid)


def status(session, item):
    sync(session, item)
    runs = session.scalars(select(SettlementRun).where(SettlementRun.settlement_id == item.id).order_by(SettlementRun.number)).all()
    approvals = session.scalars(select(TypeApproval).where(TypeApproval.task_id.in_([r.task_id for r in runs]))).all() if runs else []
    price = session.scalar(select(GeneratedSubject.cells['M']['display_value'].as_string())
                           .where(GeneratedSubject.settlement_id==item.id).order_by(GeneratedSubject.ordinal).limit(1))
    return status_data(item,runs,approvals,price)


def history(session):
    from sqlalchemy import func
    items = session.scalars(select(Settlement).order_by(Settlement.created_at.desc()).limit(50)).all()
    ids = [item.id for item in items]
    if not ids: return []
    checking = [item.id for item in items if item.phase=='checking']
    if checking:
        active = session.scalars(select(Settlement).where(Settlement.id.in_(checking))
                                 .execution_options(populate_existing=True).with_for_update()).all()
        tasks = {t.id:t for t in session.scalars(select(Task).where(
            Task.id.in_([item.current_task_id for item in active])).with_for_update())}
        for item in active:
            if item.current_task_id in tasks:
                sync(session,item,tasks[item.current_task_id])
    by_sid = defaultdict(list)
    decisions = defaultdict(list)
    owners = {}
    for run in session.scalars(select(SettlementRun).where(SettlementRun.settlement_id.in_(ids))
                               .order_by(SettlementRun.number)):
        owners[run.task_id] = run.settlement_id
        by_sid[run.settlement_id].append(run)
    if owners:
        for decision in session.scalars(select(TypeApproval).where(TypeApproval.task_id.in_(owners.keys()))):
            decisions[owners[decision.task_id]].append(decision)
    g = GeneratedSubject
    first = select(g.settlement_id,func.min(g.ordinal).label('n')).where(
        g.settlement_id.in_(ids)).group_by(g.settlement_id).subquery()
    prices = dict(session.execute(select(g.settlement_id,g.cells['M']['display_value'].as_string())
                   .join(first,(first.c.settlement_id==g.settlement_id)&(first.c.n==g.ordinal))).all())
    return [status_data(item,by_sid[item.id],decisions[item.id],prices.get(item.id)) for item in items]


def status_data(item,runs,approvals,price):
    phase = item.phase
    step = 5 if phase in ('approved','rejected') else 3 if item.current_task_id else 2 if phase == 'generated' else 1
    return dict(id=item.id, month=item.month, phase=phase, step=step, error=item.error, progress=item.progress,
                current_task_id=item.current_task_id, load_name=item.load_name, conditions=item.catalog['conditions'],
                spot_reference_price=price,
                rule_version=item.catalog['version'], implementation_version=item.implementation_version,
                created_at=item.created_at, runs=[dict(task_id=r.task_id, number=r.number, created_at=r.created_at) for r in runs],
                approvals=[approval_data(a) for a in approvals])


def approval_data(a):
    return dict(task_id=a.task_id, request_id=a.request_id, snapshot=a.snapshot, decisions=a.decisions,
                scope=a.scope, operator=a.operator, created_at=a.created_at)


def generation_stats(rows, diag):
    available = anomalous = count = 0
    price = None
    for code, kind, cells in rows:
        count += 1
        available += sum(c['value_text'] is not None for c in cells.values())
        anomalous += (any(c['availability'] == 'source_error' for c in cells.values())
                      or bool(diag['load']['quality_failures'].get(code)) or kind not in TYPES)
        if price is None:
            price = cells['M']['value_text']
    return dict(stats=dict(subjects=count, fields=72, available=available, unavailable=count*72-available,
                           anomalous_subjects=anomalous), spot_reference_price=price)


def generated(session, item, search='', subject_type='', offset=0, limit=10, compact=False):
    from sqlalchemy import func
    row = GeneratedSubject
    scope = row.settlement_id == item.id
    summary = item.diagnostics.get('generation_stats')
    if summary is None:
        # Pre-upgrade flows have no stored counters. Read their immutable rows once.
        cache = legacy_stats.setdefault(session.get_bind(), {})
        if item.id not in cache:
            rows = session.execute(select(row.code,row.subject_type,row.cells).where(scope)
                                   .order_by(row.ordinal).execution_options(yield_per=16))
            summary = generation_stats(rows, item.diagnostics)
            if not summary['stats']['subjects']: raise Conflict('生成结果尚未完成')
            if len(cache) >= 128: cache.pop(next(iter(cache)))
            cache[item.id] = summary
        summary = cache[item.id]
    filters = [scope]
    if search:
        filters.append((func.locate(search,row.code.collate('utf8mb4_bin')) > 0) |
                       (func.locate(search,row.name.collate('utf8mb4_bin')) > 0))
    if subject_type:
        filters.append(row.subject_type.collate('utf8mb4_0900_bin') == subject_type)
    total = (session.scalar(select(func.count()).select_from(row).where(*filters))
             if len(filters)>1 else summary['stats']['subjects'])
    rows = session.scalars(select(row).where(*filters).order_by(row.ordinal,row.id).offset(offset).limit(limit))
    columns = item.catalog['rules']
    def project(cell):
        return {k:cell[k] for k in ('display_value','value_text')}
    if compact:
        columns = [{k:r[k] for k in ('column','name','unit')} for r in columns]
    return dict(columns=columns, **summary, total=total,
                items=[dict(code=r.code,name=r.name,subject_type=r.subject_type,ordinal=r.ordinal,
                            cells={k:project(c) for k,c in r.cells.items()} if compact else r.cells) for r in rows])


legacy_stats = WeakKeyDictionary()


def checked(session, item, run=None, *, result_columns=None, light=False, header_only=False):
    tid = run or item.current_task_id
    relation = session.get(SettlementRun, tid) if tid else None
    if not relation or relation.settlement_id != item.id: raise Conflict('核对轮次不属于当前流程')
    task = session.get(Task, tid)
    if task.phase != 'completed': raise Conflict('本轮核对尚未完整完成')
    if not run and item.phase in ('checking','failed','interrupted'): raise Conflict('当前轮次尚未成功，请重新上传报表')
    if header_only:
        return task, relation
    if light:
        from types import SimpleNamespace
        meta = select(Subject.row,Subject.sheet,Subject.code,Subject.name,Subject.cells['D']).where(Subject.task_id == tid)
        subjects = [SimpleNamespace(row=n,sheet=sh,code=c,name=name,cells={'D':kind or {}})
                    for n,sh,c,name,kind in session.execute(meta.order_by(Subject.row))]
        results = session.execute(select(Result.id,Result.row,Result.column,Result.status)
                                  .where(Result.task_id == tid)).all()
        return task, relation, subjects, results
    subjects = session.scalars(select(Subject).where(Subject.task_id == tid).order_by(Subject.row)).all()
    query = select(Result).where(Result.task_id == tid)
    if result_columns is not None: query = query.where(Result.column.in_(result_columns))
    results = session.scalars(query.order_by(Result.row, Result.rule_id, Result.check_type)).all()
    return task, relation, subjects, results


def number(value):
    try:
        n = Decimal(str(value))
        return n if n.is_finite() else None
    except (InvalidOperation, ValueError): return None


def result_data(result, *, compact=False):
    from app.api import dump_result
    from app.rules.numeric import rounded
    data = dump_result(result)
    precision = result.evidence.get('output_precision', {})
    places = precision.get('display_places')
    def formatted(raw):
        amount = number(raw)
        if amount is None or places is None: return str(raw) if raw is not None else None
        with localcontext() as ctx:
            ctx.prec = 100
            return format(rounded(amount * (100 if precision.get('percent') else 1), places), 'f') + ('%' if precision.get('percent') else '')
    data['display'] = {key:formatted(data[key]) for key in ('reported','calculated','difference')}
    if compact:
        # The grid opens the existing detail endpoint for full evidence on demand.
        return {key:data[key] for key in ('id','column','display_status','verification_method','reason','display')}
    return data


def report_blank_as_zero(result, column):
    ev = result.evidence
    return (number(ev.get('comparison_reported', result.reported)) is None
            and (result.reported is None or not str(result.reported).strip())
            and bool(ev.get('blank_report') or ev.get('blank'))
            and not ev.get('comparison_unavailable') and not ev.get('required_input')
            and column not in ('H', 'I'))


def aggregate(rule, results, subject_count):
    """Aggregate saved comparison values using one identical set of subject rows."""
    column = rule['column']; repeated = column in MARKET
    additive = rule['unit'] in ('元', 'MWh') and not repeated or column == 'AH'
    values = []; originals = []; calculated = []; missing = set(); methods = set()
    different = set(); differences = []; refs = []; blank_as_zero = set()
    for result in results:
        methods.add(verification_method(result.check_type, result.evidence))
        if display_status(result.status) != '一致': different.add((result.sheet, result.row))
        delta = number(result.evidence.get('difference_text', result.difference))
        if delta is not None: differences.append(abs(delta))
        original = number(result.evidence.get('comparison_reported', result.reported))
        expected = number(result.calculated)
        # A saved blank report cell was skipped by the original reviewer. The
        # summary now counts it as zero, retaining any computed value in evidence.
        # Do not reinterpret required inputs, source errors or unavailable results.
        ev = result.evidence
        if report_blank_as_zero(result, column):
            original = Decimal(0)
            if expected is None:
                expected = number(ev.get('computed_but_blank'))
                if expected is None:
                    expected = Decimal(0)
            blank_as_zero.add((result.sheet, result.row))
            if delta is None:
                with localcontext() as ctx:
                    ctx.prec = 100
                    differences.append(abs(original - expected))
        refs.append(result.id)
        if original is not None: originals.append(original)
        if expected is not None: calculated.append(expected)
        if original is None or expected is None:
            missing.add((result.sheet, result.row))
        else: values.append((original, expected))
    conflict = repeated and (len(set(originals)) > 1 or len(set(calculated)) > 1)
    complete = subject_count > 0 and len(values) == subject_count and not missing and not conflict
    with localcontext() as ctx:
        ctx.prec = 100
        left = right = delta = None
        if complete and (additive or repeated):
            left = values[0][0] if repeated else sum((a for a,b in values), Decimal(0))
            right = values[0][1] if repeated else sum((b for a,b in values), Decimal(0))
            delta = left-right
        reason = '全市场原值或核算值冲突' if conflict else f'缺少 {subject_count-len(values)} 户必要可比值' if not complete else ''
        return dict(column=column, name=rule['name'], unit=rule['unit'], aggregation='全市场值（仅展示一次）' if repeated else '主体行求和' if additive else '不加总',
            reported=str(left) if left is not None else None, calculated=str(right) if right is not None else None,
            difference=str(delta) if delta is not None else None, conclusion='相等' if delta == 0 else '不等' if delta is not None else '无法比较',
            subjects=subject_count, comparable_subjects=len(values), complete=complete, reason=reason,
            different_subjects=len(different), max_absolute_difference=str(max(differences)) if differences else None,
            blank_as_zero_subjects=len(blank_as_zero),
            methods=sorted(methods), result_ids=refs)


def apply_field_limit(data, records, label):
    """Only the fields tab relaxes saved numeric differences, one record at a time."""
    # Match the whole label so a market total or an example is never used per household.
    match = re.fullmatch(r'(?:单值\s*)?±?(\d+(?:\.\d+)?)(?:\s*元(?:/户|/MWh)?)?', label)
    combined = re.fullmatch(r'单户\s*≤(\d+(?:\.\d+)?)\s*元，合计=0', label)
    if combined:
        if number(data['difference']) != 0:
            return
        match = combined
    if not match:
        return
    limit = Decimal(match[1])
    different = set()
    inconsistent = 0
    for result in records:
        if display_status(result.status) == '一致':
            continue
        ev = result.evidence
        delta = number(ev.get('difference_text', result.difference))
        if (result.status == '存在差异' and not ev.get('comparison_unavailable')
                and not ev.get('not_checked') and delta is not None and delta.copy_abs() <= limit):
            continue
        inconsistent += 1
        different.add((result.sheet, result.row))
    data.update(consistent=len(records) - inconsistent, inconsistent=inconsistent,
                different_subjects=len(different))
    data['guidance']['comparison'] = (
        '逐字段按本轮保存的差额判定，绝对差不超过合理差异上限（含边界）计为一致。'
        + ('同时要求合计差额为 0。' if combined else '')
        + '无法比较的记录保留原判定。')


def field_match(rule, query):
    """Match a field by its full name, exact column letter or ordinal number."""
    text = (query or '').strip().lower()
    if not text: return True
    return text in str(rule.get('name', '')).lower() or text == str(rule.get('column', '')).lower() or text == str(rule.get('ordinal', ''))


def source_list(session,task):
    return [dict(role=f.role,name=f.name,sha256=f.sha256)
            for f in session.scalars(select(SourceFile).where(SourceFile.task_id==task.id))]


def subject_sets(session,item,task):
    report = set(session.scalars(select(Subject.code).where(Subject.task_id==task.id)))
    generated = set(session.scalars(select(GeneratedSubject.code).where(GeneratedSubject.settlement_id==item.id)))
    return dict(report_only=sorted(report-generated),load_only=sorted(generated-report))


def views(session, item, run=None, subject_type='', search='', differences_only=False, field_search='',
          *, view=None, offset=0, limit=10, column='', compact=False):
    cache_key = None
    limits = FIELD_LIMITS.read_bytes() if view == 'fields' else None
    if view in ('totals','fields') and not search and not differences_only and not field_search and not column:
        task, relation = checked(session,item,run,header_only=True)
        directory = settings.data_dir / task.id
        rules = (directory/'rules.json').read_bytes()
        diag = directory/'diagnostics.json'
        cache_key = (session.get_bind(), item.id, task.id, task.month, relation.number, view, subject_type,
                     sha256(rules).digest(), sha256(diag.read_bytes()).digest() if diag.exists() else None,
                     sha256(limits).digest() if limits else None,
                     read_cache.signature(session,task.id,TOTAL_COLUMNS if view=='totals' else None))
        saved = read_cache.lookup(cache_key)
        if saved is not None:
            saved['files'] = source_list(session,task)
            saved['subject_sets'] = subject_sets(session,item,task)
            return saved
    task, relation, subjects, results = checked(session, item, run,
        light=view=='subjects', result_columns=TOTAL_COLUMNS if view == 'totals' and not differences_only else None)
    if subject_type: subjects = [s for s in subjects if s.cells.get('D', {}).get('value') == subject_type]
    if search: subjects = [s for s in subjects if search in s.code or search in s.name]
    by_row = defaultdict(list)
    for result in results: by_row[result.row].append(result)
    if differences_only: subjects = [s for s in subjects if any(display_status(r.status) != '一致' for r in by_row[s.row])]
    selected = {s.row for s in subjects}; results = [r for r in results if r.row in selected]
    by_column = defaultdict(list)
    for result in results: by_column[result.column].append(result)
    snapshot = json.loads((settings.data_dir / task.id / 'rules.json').read_text(encoding='utf-8'))
    rules = snapshot['rules']
    field_total = len(rules)
    field_limits = json.loads(limits)['fields'] if limits else {}
    if view == 'totals': rules = [r for r in rules if r['column'] in TOTAL_COLUMNS]
    fields = []
    for rule in rules:
        if field_search and not field_match({**rule, 'ordinal':int(rule['id'][1:])}, field_search): continue
        records = by_column[rule['column']]
        if view == 'subjects':
            fields.append(dict(column=rule['column'], name=rule['name'], unit=rule['unit'],
                ordinal=int(rule['id'][1:]), inconsistent=sum(display_status(r.status) != '一致' for r in records)))
            continue
        data = aggregate(rule, records, len(subjects))
        data.update(consistent=sum(display_status(r.status) == '一致' for r in records),
                    inconsistent=sum(display_status(r.status) != '一致' for r in records),
                    unavailable=sum(bool(r.evidence.get('comparison_unavailable') or r.evidence.get('not_checked')
                                         or (r.evidence.get('blank_report') and not report_blank_as_zero(r,rule['column']))) for r in records))
        zero_ids={r.id for r in records if report_blank_as_zero(r,rule['column'])}
        data.update(ordinal=int(rule['id'][1:]), guidance=guidance(rule,snapshot,records,blank_as_zero_ids=zero_ids))
        if rule['column'] in field_limits:
            apply_field_limit(data, records, field_limits[rule['column']]['limit'])
        fields.append(data)
    # The field search narrows every view: totals and field rows are filtered
    # directly, while subject columns keep only the matched fields.
    visible = {f['column'] for f in fields}
    if field_search:
        rows = []
        for s in subjects:
            records = [r for r in by_row[s.row] if r.column in visible]
            if not records: continue
            if differences_only and not any(display_status(r.status) != '一致' for r in records): continue
            rows.append((s, records))
    else:
        rows = [(s, by_row[s.row]) for s in subjects]
    counts = {s.row:Counter(display_status(r.status) for r in records) for s, records in rows} if view in (None, 'subjects') else {}
    if column:
        if view == 'subjects':
            rows = [(s, [r for r in records if r.column == column]) for s, records in rows]
            if differences_only:
                rows = [(s, records) for s, records in rows if any(display_status(r.status) != '一致' for r in records)]
        else: fields = [f for f in fields if f['column'] == column]
    total = len(rows)
    if view == 'subjects':
        rows = rows[offset:offset+limit]
        page = defaultdict(list)
        if rows:
            query = select(Result).where(Result.task_id==task.id, Result.row.in_([s.row for s,_ in rows]))
            if field_search: query = query.where(Result.column.in_(visible))
            if column: query = query.where(Result.column==column)
            for r in session.scalars(query.order_by(Result.row,Result.rule_id,Result.check_type)):
                if (not column or r.column==column) and (not field_search or r.column in visible):
                    page[r.row].append(r)
        rows = [(s,page[s.row]) for s,_ in rows]
    elif view is not None: rows = []
    diag_file = settings.data_dir / task.id / 'diagnostics.json'
    diag = json.loads(diag_file.read_text(encoding='utf-8')) if diag_file.exists() else {}
    # Original load scope remains in the immutable generation, never inferred from report names.
    data = dict(task_id=task.id, run=relation.number, month=task.month, field_total=field_total,
        scope=dict(subject_type=subject_type or '全部类型', search=search, field_search=field_search, differences_only=differences_only, subjects=len(subjects)),
        files=source_list(session,task),
        totals=[f for f in fields if f['column'] in TOTAL_COLUMNS], fields=fields,
        subjects=[dict(code=s.code, name=s.name, row=s.row, sheet=s.sheet, subject_type=s.cells.get('D',{}).get('value'),
            consistent=counts[s.row]['一致'], inconsistent=counts[s.row]['不一致'],
            results=[result_data(r, compact=compact) for r in records]) for s, records in rows],
        subject_sets=subject_sets(session,item,task),
        duplicate_codes=diag.get('report',{}).get('duplicate_codes', {}))
    if view is not None:
        records = data.pop(view)
        for name in ('totals', 'fields', 'subjects'): data.pop(name, None)
        data.update(total=total if view == 'subjects' else len(records), items=records)
        if view == 'subjects': data['columns'] = fields
    if cache_key is not None: read_cache.remember(cache_key,data)
    return data


def approval_cards(session,item,run=None):
    # Only GET may reuse a presentation. Preview, commit and original download
    # always enter approval_scope and regenerate the authoritative fingerprint.
    task, relation = checked(session,item,run,header_only=True)
    files = source_list(session,task)
    key = (session.get_bind(),'cards',item.id,task.id,relation.number,task.month,task.rule_version,
           task.implementation_version,digest(task.coverage),digest(item.catalog),digest(files),
           fingerprint(settings.data_dir/task.id/'rules.json'),read_cache.signature(session,task.id))
    data = read_cache.lookup(key)
    if data is None:
        data = approval_scope(session,item,run)
        read_cache.remember(key,{**data,'approval':None})
    else:
        saved = session.get(TypeApproval,task.id)
        data['approval'] = approval_data(saved) if saved else None
    return data


def approval_scope(session, item, run=None):
    task, relation, subjects, results = checked(session, item, run)
    by_row = defaultdict(list)
    for result in results: by_row[result.row].append(result)
    issues = []; cards = []
    kinds = {s.row: s.cells.get('D',{}).get('value') for s in subjects}
    if any(k not in TYPES for k in kinds.values()): issues.append('存在未分类或未知类型主体，请修正输入后重新核对')
    if len({s.code for s in subjects}) != len(subjects): issues.append('报表存在重复主体编码，类型范围不明确')
    for r in results:
        if r.column == 'D' and display_status(r.status) != '一致' and '无该主体' not in r.reason:
            issues.append('主体类型冲突或不可确定，请修正输入后重新核对'); break
    for kind in TYPES:
        members = [s for s in subjects if kinds[s.row] == kind]
        records = [r for s in members for r in by_row[s.row]]
        rules = {r['column']: r for r in item.catalog['rules']}
        cards.append(dict(subject_type=kind, subjects=len(members), fields=72, results=len(records),
            inconsistent_subjects=sum(any(display_status(r.status) != '一致' for r in by_row[s.row]) for s in members),
            inconsistent_cells=len({(r.row,r.column) for r in records if display_status(r.status) != '一致'}),
            unavailable=sum(bool(r.evidence.get('comparison_unavailable')) for r in records),
            totals=[aggregate(rules[c], [r for r in records if r.column == c], len(members)) for c in ('BO','G')]))
    from app.services.approvals import integrity_issues
    from app.ingest.probe import read_report_month
    months = {read_report_month(s.cells['F'].get('value')) for s in subjects if s.cells.get('F')} - {None}
    issues += integrity_issues(task,Counter(r.status for r in results),len(subjects),
                              len({(r.sheet,r.row,r.column) for r in results}),bool(months and months != {task.month}))
    files = session.scalars(select(SourceFile).where(SourceFile.task_id == task.id).order_by(SourceFile.role)).all()
    facts = dict(task=task.id, rule=task.rule_version, implementation=task.implementation_version,
        files=[(f.role,f.name,f.sha256) for f in files],
        subjects=[(s.sheet,s.row,s.code,s.name,s.cells) for s in subjects],
        results=[{c.name:getattr(r,c.name) for c in Result.__table__.columns} for r in results],
        conditions=item.catalog['conditions'],
        rule_snapshot=json.loads((settings.data_dir / task.id / 'rules.json').read_text(encoding='utf-8')))
    saved = session.get(TypeApproval, task.id)
    return dict(task_id=task.id, run=relation.number, cards=cards, issues=sorted(set(issues)), snapshot=digest(facts),
                approval=approval_data(saved) if saved else None)


def save_approvals(engine, sid, task_id, snapshot, request_id, decisions):
    with Session(engine) as session, session.begin():
        item = get(session, sid, True)
        if item.current_task_id != task_id: raise Conflict('核对轮次已改变，请刷新后重新审批')
        existing = session.get(TypeApproval, task_id)
        if existing:
            if existing.request_id == request_id and existing.snapshot == snapshot and existing.decisions == decisions:
                return approval_data(existing)
            raise Conflict('本轮审批已经保存；需要变更时请创建新核对轮次')
        if session.scalar(select(TypeApproval.task_id).where(TypeApproval.request_id == request_id)):
            raise Conflict('请求幂等号已用于另一核对轮次，请重新预览')
        scope = approval_scope(session, item)
        if scope['issues']: raise Conflict('；'.join(scope['issues']))
        expected = {c['subject_type'] for c in scope['cards'] if c['subjects']}
        if set(decisions) != expected or any(d not in ('通过','不通过') for d in decisions.values()):
            raise Conflict('请为全部实际存在类型选择通过或不通过')
        if snapshot != scope['snapshot']: raise Conflict('核对结果已改变，请刷新后重新审批')
        for source in session.scalars(select(SourceFile).where(SourceFile.task_id == task_id)):
            verify_snapshot(source.path, source.sha256)
        approval = TypeApproval(task_id=task_id, request_id=request_id, snapshot=snapshot, decisions=decisions,
                                scope={k:v for k,v in scope.items() if k != 'approval'}, operator=getpass.getuser())
        session.add(approval); session.flush(); session.refresh(approval)
        item.phase = 'rejected' if '不通过' in decisions.values() else 'approved'
        return approval_data(approval)

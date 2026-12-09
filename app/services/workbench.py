"""Cell-level projections for the paginated settlement review grid."""
import json
from collections import Counter
from typing import Literal

from sqlalchemy import and_, case, func, or_, select, tuple_

from app.config import settings
from app.rules.catalog import load
from app.storage.models import Result, Review, Subject, Task
from app.services.approvals import result_approvals, approval_summary, month_mismatch, latest_decisions
from app.services.result_status import display_status, final_status, status_sources, verification_method

STATES = ('一致', '不适用', '未执行', '依据不足', '存在差异')
Scope = Literal['all', 'pending', 'consistent', 'approved', 'rejected', 'reviewed',
                'subject_consistent', 'subject_diff', 'subject_missing']


def task_catalog(tid):
    snapshot = settings.data_dir / tid / 'rules.json'
    if not snapshot.is_file():raise ValueError('历史任务规则快照缺失，不能使用新目录解释历史结果')
    return json.loads(snapshot.read_text(encoding='utf-8'))


def cell_projection(tid):
    results = result_approvals(tid).c
    rank = case({value: index for index, value in enumerate(STATES)}, value=results.status)
    unresolved = results.approval == '待审批'
    flags = [func.max(case((rank == index, 1), else_=0)).label(f'has_{index}')
             for index in range(len(STATES))]
    pending_flags = [func.max(case((and_(unresolved, rank == index), 1), else_=0)).label(f'pending_{index}')
                     for index in (3, 4)]
    rejected = func.max(case((results.approval == '不通过', 1), else_=0))
    pending = func.max(case((unresolved, rank), else_=0))
    required = func.max(case((results.approval != '无需人工审批', 1), else_=0))
    approval = case((rejected == 1, '不通过'), (pending > 0, '待审批'),
                    (required == 1, '通过'), else_='无需人工审批')
    # 先按格聚合出机器结论 state 与审批状态 approval。
    agg = (select(results.sheet, results.row, results.rule_id,
                  func.max(rank).label('state'),
                  pending.label('pending'), approval.label('approval'),
                  func.max(case((results.status != '未执行', 1), else_=0)).label('executed'),
                  *flags, *pending_flags)
           .group_by(results.sheet, results.row, results.rule_id).subquery())
    a = agg.c
    # 对外结论：整格存在“不通过”→不一致；全部必需项“通过”→一致；其余沿用机器结论。
    # 机器结论仍由 state / has_* 原样保留，详情与证据可继续追溯，不改写历史结果。
    final = case((a.approval == '不通过', 4), (a.approval == '通过', 0), else_=a.state)
    final_flags = [case((final == index, 1), else_=0).label(f'final_{index}')
                   for index in range(len(STATES))]
    return (select(a.sheet, a.row, a.rule_id, a.state, final.label('final_state'),
                   a.pending, a.approval, a.executed,
                   *[a[f'has_{k}'] for k in range(len(STATES))],
                   *[a[f'pending_{k}'] for k in (3, 4)],
                   *final_flags).subquery())


def subject_projection(tid, final=False):
    """主体级异常标志：final=True 按最终结论（含人工决定），否则按机器结论。

    一个主体可同时存在不一致与缺少依据；两者分别计数、可重叠。
    """
    if final:
        # 主体级统计须逐子检查判定最终结论后再聚合：同一格内多个子检查
        # 可分别是不一致与依据不足，按格取最大值会丢失其中一个类别。
        projection = result_approvals(tid)
        results = projection.c
        rank = case({value: index for index, value in enumerate(STATES)}, value=results.status)
        final_rank = case((results.approval == '不通过', 4),
                          (results.approval == '通过', 0), else_=rank)
        missing_states = tuple(k for k in range(len(STATES)) if k not in (0, 4))
        diff = final_rank == 4
        missing = or_(results.status.is_(None), final_rank.in_(missing_states))
        return (select(Subject.sheet, Subject.row,
                       func.max(case((diff, 1), else_=0)).label('has_diff'),
                       func.max(case((missing, 1), else_=0)).label('has_missing'))
                .outerjoin(projection, and_(results.sheet == Subject.sheet,
                                            results.row == Subject.row))
                .where(Subject.task_id == tid).group_by(Subject.sheet, Subject.row).subquery())
    missing = or_(Result.status.is_(None), Result.status.not_in(('一致', '存在差异')))
    return (select(Subject.sheet, Subject.row,
                   func.max(case((Result.status == '存在差异', 1), else_=0)).label('has_diff'),
                   func.max(case((missing, 1), else_=0)).label('has_missing'))
            .outerjoin(Result, and_(Result.task_id == Subject.task_id,
                                   Result.sheet == Subject.sheet, Result.row == Subject.row))
            .where(Subject.task_id == tid).group_by(Subject.sheet, Subject.row).subquery())


def overview(session, tid, month):
    cells = cell_projection(tid).c
    groups = session.execute(select(cells.rule_id, cells.state, cells.final_state, cells.pending,
                                    cells.executed, cells.approval, func.count())
                             .group_by(cells.rule_id, cells.state, cells.final_state, cells.pending,
                                       cells.executed, cells.approval))
    counts = Counter()
    active = set()
    for rule, state, final_state, pending, executed, approval, amount in groups:
        if executed:
            active.add(rule)
            counts['checked'] += amount
        if approval == '待审批':
            counts['pending'] += amount
            counts['pending_diff' if pending == 4 else 'pending_missing'] += amount
        elif approval in ('通过', '不通过'):
            counts['approved' if approval == '通过' else 'rejected'] += amount
            counts['reviewed'] += amount  # Compatibility for older callers.
        if final_state == 0:
            counts['consistent'] += amount
        if state == 0:
            counts['machine_consistent'] += amount
    subjects = subject_projection(tid, final=True).c
    subject_counts = dict(total=0, consistent=0, diff=0, missing=0, both=0)
    for diff, missing, amount in session.execute(select(subjects.has_diff, subjects.has_missing, func.count())
                                                .group_by(subjects.has_diff, subjects.has_missing)):
        subject_counts['total'] += amount
        if diff:subject_counts['diff'] += amount
        if missing:subject_counts['missing'] += amount
        if diff and missing:subject_counts['both'] += amount
        if not diff and not missing:subject_counts['consistent'] += amount
    return {'counts': counts, 'subject_counts':subject_counts, 'levels':session.get(Task,tid).coverage, 'active_rules': sorted(active), 'rules': task_catalog(tid)['rules'],
            'month_mismatch': month_mismatch(session, tid, month),
            'approval': approval_summary(session, session.get(Task, tid))}


def grid_page(session, tid, scope, status, fields, search, offset, limit, pending=False):
    rules = task_catalog(tid)['rules']
    cells = cell_projection(tid).c
    joins = and_(Subject.task_id == tid, Subject.sheet == cells.sheet, Subject.row == cells.row)
    if fields == 'active':
        active_ids = set(session.scalars(select(Result.rule_id).where(
            Result.task_id == tid, Result.status != '未执行').distinct()))
        selected = [rule for rule in rules if rule['id'] in active_ids]
    else:
        selected = [rule for rule in rules if fields == 'all' or rule['id'] == fields]
    selected_ids = [rule['id'] for rule in selected]
    match = (select(cells)
             .join(Subject, joins).where(cells.rule_id.in_(selected_ids)))
    # 「只看待审批」是筛选条件，可与主体类别、结论筛选叠加；scope=pending 保留给旧调用。
    if pending:
        match = match.where(cells.approval == '待审批')
    if scope == 'pending':
        match = match.where(cells.approval == '待审批')
    elif scope == 'reviewed':
        match = match.where(cells.approval.in_(('通过', '不通过')))
    elif scope in ('approved', 'rejected'):
        match = match.where(cells.approval == ('通过' if scope == 'approved' else '不通过'))
    elif scope == 'consistent':
        match = match.where(cells.final_state == 0)
    elif scope.startswith('subject_'):
        subjects = subject_projection(tid, final=True).c
        condition = and_(subjects.has_diff == 0, subjects.has_missing == 0) if scope == 'subject_consistent' else (
            subjects.has_diff == 1 if scope == 'subject_diff' else subjects.has_missing == 1)
        match = match.where(tuple_(cells.sheet, cells.row).in_(
            select(subjects.sheet, subjects.row).where(condition)))
    if status:
        indices = [STATES.index(value) for value in status_sources(status)]
        if pending or scope == 'pending':
            match = match.where(or_(*(cells[f'pending_{index}'] == 1 for index in indices if index in (3, 4)), False))
        else:
            match = match.where(or_(*(cells[f'final_{index}'] == 1 for index in indices)))
    if search:
        field_ids = [r['id'] for r in selected if search.casefold() in r['name'].casefold()
                     or search.upper() in (r['id'], r['column'])]
        match = match.where(or_(Subject.name.contains(search, autoescape=True),
                                Subject.code.contains(search, autoescape=True), cells.rule_id.in_(field_ids)))
    matches = match.subquery()
    keys = select(matches.c.sheet, matches.c.row).distinct()
    total = session.scalar(select(func.count()).select_from(keys.subquery()))
    page_keys = keys.order_by(matches.c.sheet, matches.c.row).offset(offset).limit(limit).subquery()
    records = session.scalars(select(Subject).join(
        page_keys, and_(Subject.sheet == page_keys.c.sheet, Subject.row == page_keys.c.row)
    ).where(Subject.task_id == tid).order_by(Subject.sheet, Subject.row)).all()
    if not records:
        return {'items': [], 'total': total, 'columns': selected_ids}
    row_keys = [(r.sheet, r.row) for r in records]
    visible = session.execute(select(matches).where(
        tuple_(matches.c.sheet, matches.c.row).in_(row_keys))).mappings()
    items = {(r.sheet, r.row): {'row': r.row, 'sheet': r.sheet, 'code': r.code, 'name': r.name, 'cells': {}}
             for r in records}
    raw_cells = {(r.sheet, r.row): r.cells for r in records}
    columns = {r['id']: r['column'] for r in selected}
    for cell in visible:
        key = (cell['sheet'], cell['row'])
        rule = cell['rule_id']
        items[key]['cells'][rule] = {
            'state': display_status(STATES[cell['final_state']]),
            'machine_state': display_status(STATES[cell['state']]),
            'statuses': list(dict.fromkeys(display_status(STATES[i]) for i in reversed(range(len(STATES))) if cell[f'has_{i}'])),
            'pending': bool(cell['pending']),
            'approval': cell['approval'],
            'value': raw_cells[key].get(columns[rule], {}).get('value'),
        }
    result_rows=session.scalars(select(Result).where(Result.task_id==tid,tuple_(Result.sheet,Result.row).in_(row_keys)))
    details={}
    for r in result_rows:details.setdefault((r.sheet,r.row,r.rule_id),[]).append(r)
    approvals = result_approvals(tid).c
    for sheet, row, approval, amount in session.execute(select(
            approvals.sheet, approvals.row, approvals.approval, func.count()).where(
                tuple_(approvals.sheet, approvals.row).in_(row_keys))
            .group_by(approvals.sheet, approvals.row, approvals.approval)):
        summary = items[sheet,row].setdefault('approval_counts', {'pending':0, 'approved':0, 'rejected':0})
        key = {'待审批':'pending', '通过':'approved', '不通过':'rejected'}.get(approval)
        if key:summary[key] = amount
    for record in records:
        items[record.sheet,record.row]['type'] = record.cells.get('D',{}).get('value')
        items[record.sheet,record.row]['month'] = record.cells.get('F',{}).get('value')
        items[record.sheet,record.row]['exception_counts'] = {'diff':0, 'missing':0}
    decisions = {}
    latest = latest_decisions(tid)
    for rid, decision in session.execute(select(latest.c.result_id, Review.decision).outerjoin(
            Review, Review.id == latest.c.id)):
        decisions[rid] = decision
    for (sheet,row,rule),rs in details.items():
        statuses = {final_status(r.status, decisions.get(r.id)) for r in rs}
        for status, category in (('不一致','diff'), ('依据不足','missing')):
            if status in statuses:items[sheet,row]['exception_counts'][category] += 1
        projected=items[sheet,row]['cells'].get(rule)
        if projected is None:continue
        formal=[r for r in rs if r.status in ('一致','存在差异')]
        projected['comparisons'] = [{'id':r.id, 'check_type':r.check_type,
            'level':r.evidence.get('level'), 'calculated':r.calculated,
            'difference':r.evidence.get('difference_text', str(r.difference) if r.difference is not None else None),
            'unit':r.unit, 'status':final_status(r.status, decisions.get(r.id)), 'machine_status':display_status(r.status),
            'output_precision':r.evidence.get('output_precision'),
            'comparison_reported':r.evidence.get('comparison_reported'),
            'difference_direction':r.evidence.get('difference_direction','expected - reported')}
            for r in sorted(formal or rs, key=lambda r: (r.check_type != 'independent', r.check_type, r.id))]
        if not any(r.evidence.get('schema')=='sheet1-v2' for r in rs):continue
        methods = {verification_method(r.check_type, r.evidence) for r in formal or rs}
        projected['verification_methods'] = sorted(method for method in methods if method)
        independent=any(r.check_type=='independent' for r in formal)
        levels=list(dict.fromkeys(r.evidence.get('level','') for r in formal))
        projected['level']='独立复算' if independent else '、'.join(levels) or '依据不足'
        projected['independent_gap']=any(r.evidence.get('independent_gap') for r in rs)
        if not independent and projected['state']=='一致' and '表内勾稽' in levels:projected['conclusion_label']='仅表内勾稽一致'
    return {'items': list(items.values()), 'total': total, 'columns': selected_ids}


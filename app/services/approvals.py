"""Human decisions remain independent of the immutable machine conclusions."""
from collections import Counter

from sqlalchemy import case, func, select

from app.ingest.probe import read_report_month
from app.storage.models import Result, Review, Subject

REQUIRED_STATUSES = ('存在差异', '依据不足')
DECISIONS = ('通过', '不通过')


def latest_decisions(tid):
    # Legacy progress notes never approve a result, nor supersede a real decision.
    return (select(Review.result_id, func.max(Review.id).label('id'))
            .where(Review.task_id == tid, Review.decision.in_(DECISIONS))
            .group_by(Review.result_id).subquery())


def result_approvals(tid):
    latest = latest_decisions(tid)
    state = case((Result.status.in_(REQUIRED_STATUSES),
                  func.coalesce(Review.decision, '待审批')), else_='无需人工审批')
    return (select(Result.id.label('result_id'), Result.sheet, Result.row,
                   Result.column, Result.rule_id, Result.status,
                   state.label('approval'))
            .outerjoin(latest, latest.c.result_id == Result.id)
            .outerjoin(Review, Review.id == latest.c.id)
            .where(Result.task_id == tid).subquery())


def approval_state(status, reviews):
    if status not in REQUIRED_STATUSES:
        return '无需人工审批'
    return next((v.decision for v in reversed(reviews) if v.decision in DECISIONS), '待审批')


def month_mismatch(session, tid, month):
    values = session.scalars(select(Subject.cells['F']).where(Subject.task_id == tid))
    months = {read_report_month(cell.get('value')) for cell in values if cell} - {None}
    return sorted(months) if months and months != {month} else []


def approval_summary(session, task):
    """Evaluate the entire task, never a filtered/paginated view of its results."""
    rows = result_approvals(task.id).c
    groups = session.execute(select(rows.status, rows.approval, func.count())
                             .group_by(rows.status, rows.approval))
    states, machine = Counter(), Counter()
    for status, approval, amount in groups:
        machine[status] += amount
        states[approval] += amount
    pending, approved, rejected = (states[v] for v in ('待审批', '通过', '不通过'))
    required = pending + approved + rejected
    issues = []
    if task.phase != 'completed':
        issues.append('任务尚未完成')
    total = sum(machine.values())
    coverage = task.coverage or {}
    subjects = session.scalar(select(func.count()).select_from(Subject).where(Subject.task_id == task.id))
    cell_keys = select(rows.sheet, rows.row, rows.column).distinct().subquery()
    cells = session.scalar(select(func.count()).select_from(cell_keys))
    if not total or not subjects or any(coverage.get(key) != actual for key, actual in (
            ('subcheck_count', total), ('subject_count', subjects), ('cell_count', cells))):
        issues.append('校验覆盖统计缺失或与已保存结果不一致，请重新核验')
    if coverage.get('schema')=='sheet1-v2':
        from app.config import settings
        if cells!=subjects*72:issues.append('新版72列目标格覆盖丢失')
        if not (settings.data_dir/task.id/'rules.json').is_file():issues.append('规则版本快照缺失')
    if machine['未执行']:
        issues.append(f"仍有 {machine['未执行']} 项未执行，请完成核验")
    if set(machine) - {'一致', '不适用', '未执行', *REQUIRED_STATUSES}:
        issues.append('存在未知的机器核验结论')
    if month_mismatch(session, task.id, task.month):
        issues.append('报表月份与任务月份不一致，请按正确月份重新核验')
    if rejected:
        status = '审批不通过'
        message = f'有 {rejected} 项审批不通过、{pending} 项待审批，最终颗粒度表暂不可导出。请修改数据后重新核验。'
    elif pending:
        status = '待审批'
        message = f'还有 {pending} 项待审批，请处理后再下载最终颗粒度表。'
    else:
        status = '审批通过' if required else '无需人工审批'
        message = '审批通过，可导出原颗粒度表。' if required else '无需人工审批，可导出原颗粒度表。'
    if issues:
        message = '；'.join(issues) + '。' + (message if pending or rejected else '')
        if not pending and not rejected:
            status = '核验未完成'
    return {'status': status, 'required': required, 'pending': pending, 'approved': approved,
            'rejected': rejected, 'can_export': not issues and not pending and not rejected,
            'message': message, 'integrity_issues': issues}

"""Preview and atomically approve explicit groups of pending checks."""
from collections import defaultdict
from hashlib import sha256
import json
from uuid import uuid5

from sqlalchemy import insert, select, tuple_

from app.services.approvals import REVIEWABLE_STATUSES, latest_decisions
from app.services.result_status import display_status
from app.storage.models import Result, Review, Subject


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def review_rows(tid, pending=False):
    latest = latest_decisions(tid)
    query = (select(Result.id, Result.sheet, Result.row, Result.column, Result.rule_id,
                   Result.check_type, Result.status, Result.reason, Result.reported,
                   Result.calculated, Result.difference, Result.unit,
                   Result.evidence,
                   latest.c.id.label('latest_review'))
            .outerjoin(latest, latest.c.result_id == Result.id)
            .where(Result.task_id == tid).order_by(Result.id))
    if pending:
        query = query.where(Result.status.in_(REVIEWABLE_STATUSES), latest.c.id.is_(None))
    return query


def pending_rows(session, tid):
    return [dict(row) for row in session.execute(review_rows(tid, pending=True)).mappings()]


def group_key(row):
    return digest([row[key] for key in ('rule_id', 'check_type', 'status', 'reason')])


def scope_counts(rows):
    return {'groups': len({group_key(row) for row in rows}),
            'subjects': len({(row['sheet'], row['row']) for row in rows}),
            'cells': len({(row['sheet'], row['row'], row['column']) for row in rows}),
            'subchecks': len(rows)}


def group_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[group_key(row)].append(row)
    return groups


def approval_groups(session, tid, catalog):
    rules = {rule['id']: rule for rule in catalog['rules']}
    rows = pending_rows(session, tid)
    items = []
    for key, members in group_rows(rows).items():
        first = members[0]
        rule = rules[first['rule_id']]
        items.append({'id': key, 'rule_id': first['rule_id'], 'field': rule['name'],
                      'column': rule['column'], 'check_type': first['check_type'],
                      'status': display_status(first['status']), 'reason': first['reason'],
                      **scope_counts(members)})
    items.sort(key=lambda item: (item['rule_id'], item['check_type'], item['status'], item['reason']))
    return {'items': items, **scope_counts(rows)}


def snapshot(rows):
    return digest([[row[key] for key in ('id', 'status', 'reason', 'latest_review')]
                   for row in sorted(rows, key=lambda row: row['id'])])


def subject_items(session, tid, sheet, row, catalog):
    rules = {rule['id']: rule for rule in catalog['rules']}
    rows = session.execute(review_rows(tid, pending=True).where(
        Result.sheet == sheet, Result.row == row)).mappings()
    items = [{**dict(member), 'field': rules[member['rule_id']]['name'],
              'status': display_status(member['status']),
              'difference': member['evidence'].get('difference_text',
                  str(member['difference']) if member['difference'] is not None else None)} for member in rows]
    items.sort(key=lambda item: (item['rule_id'], item['check_type'], item['id']))
    return {'items': items, 'subchecks': len(items)}


def type_items(session, tid, subject_type, catalog):
    """某类主体（按报表 D 列类型）名下全部待审批项，供分类型批量审批。

    同时返回按「规则+检查类型+状态+原因」聚合的 groups：同一类问题（如全省汇总
    字段在 115 个主体上重复出现的同一口径差）合成一组，勾选整组即批量审批，
    避免把上千条明细平铺给人工逐条判断。groups 内的 result_ids 仍落在本次
    类型范围内，不用全局 group_id 预览，防止把其它类型的同类问题一并带入。
    """
    rules = {rule['id']: rule for rule in catalog['rules']}
    subjects = session.scalars(select(Subject).where(Subject.task_id == tid)).all()
    keys = [(subject.sheet, subject.row) for subject in subjects
            if ((subject.cells.get('D') or {}).get('value') or '未分类') == subject_type]
    if not keys:
        return {'items': [], 'subchecks': 0, 'subjects': 0, 'groups': []}
    rows = list(session.execute(review_rows(tid, pending=True).where(
        tuple_(Result.sheet, Result.row).in_(keys))).mappings())
    items = [{**dict(member), 'field': rules[member['rule_id']]['name'],
              'status': display_status(member['status']),
              'difference': member['evidence'].get('difference_text',
                  str(member['difference']) if member['difference'] is not None else None)} for member in rows]
    items.sort(key=lambda item: (item['rule_id'], item['check_type'], item['id']))
    # 按与 approval_groups 相同的口径分组，但只在当前类型范围内聚合。
    grouped = defaultdict(list)
    for member in rows:
        grouped[group_key(member)].append(member)
    groups = []
    for key, members in grouped.items():
        first = members[0]
        rule = rules[first['rule_id']]
        members.sort(key=lambda row: (row['sheet'], row['row'], row['id']))
        groups.append({
            'id': key, 'rule_id': first['rule_id'], 'field': rule['name'],
            'column': rule['column'], 'check_type': first['check_type'],
            'status': display_status(first['status']), 'reason': first['reason'],
            'subjects': len({(row['sheet'], row['row']) for row in members}),
            'cells': len({(row['sheet'], row['row'], row['column']) for row in members}),
            'subchecks': len(members),
            'result_ids': [row['id'] for row in members],
        })
    groups.sort(key=lambda group: (-group['subchecks'], group['rule_id'],
                                   group['check_type'], group['status'], str(group['reason'])))
    return {'items': items, 'subchecks': len(items), 'groups': groups,
            'subjects': len({(item['sheet'], item['row']) for item in items})}


def preview_batch(session, tid, group_ids=None, result_ids=None):
    if bool(group_ids) == bool(result_ids):
        raise ValueError('请选择分组或明确的待审批项目')
    if result_ids:
        rows = [dict(row) for row in session.execute(review_rows(tid, pending=True).where(
            Result.id.in_(result_ids))).mappings()]
        if len(rows) != len(result_ids) or len(set(result_ids)) != len(result_ids):
            raise ValueError('审批范围或状态已发生变化，请刷新后重新选择')
    else:
        groups = group_rows(pending_rows(session, tid))
        if len(group_ids) != len(set(group_ids)) or any(key not in groups for key in group_ids):
            raise ValueError('所选分组已发生变化，请刷新后重新选择')
        rows = [row for key in group_ids for row in groups[key]]
    rows.sort(key=lambda row: row['id'])
    samples = [{'target': f"{row['sheet']}!{row['column']}{row['row']}",
                'rule_id': row['rule_id'], 'reported': row['reported'],
                'comparison_reported':row['evidence'].get('comparison_reported'), 'output_precision':row['evidence'].get('output_precision'),
                'calculated': row['calculated'], 'difference': row['evidence'].get('difference_text',str(row['difference']) if row['difference'] is not None else None),
                'unit': row['unit'], 'level':row['evidence'].get('level'), 'candidate':row['evidence'].get('candidate'),
                'difference_direction':row['evidence'].get('difference_direction','expected - reported')} for row in rows[:5]]
    return {**scope_counts(rows), 'result_ids': [row['id'] for row in rows],
            'snapshot': snapshot(rows), 'samples': samples}


def save_batch(session, task, body):
    ids = sorted(body.result_ids)
    if len(ids) != len(set(ids)):
        raise ValueError('审批项目不可重复，请重新预览')
    manifest = digest({'ids': ids, 'decision': body.decision, 'comment': body.comment,
                       'snapshot': body.snapshot})
    batch_id = str(body.request_id)
    existing = session.scalars(select(Review).where(
        Review.task_id == task.id, Review.voucher['batch_id'].as_string() == batch_id)).all()
    if existing:
        if ({row.result_id for row in existing} != set(ids)
                or any(row.voucher.get('batch_manifest') != manifest for row in existing)):
            raise ValueError('相同批次号的内容不同，请重新预览')
        return {'batch_id': batch_id, 'subchecks': len(existing), 'replayed': True}
    rows = [dict(row) for row in session.execute(
        review_rows(task.id).where(Result.id.in_(ids))).mappings()]
    if (len(rows) != len(ids) or any(row['status'] not in REVIEWABLE_STATUSES or row['latest_review'] is not None for row in rows)
            or snapshot(rows) != body.snapshot):
        raise ValueError('审批范围或状态已发生变化，本次未保存。请重新预览后提交')
    counts = scope_counts(rows)
    metadata = {'batch_id': batch_id, 'batch_manifest': manifest, 'batch_scope': counts}
    records = [{'task_id': task.id, 'result_id': row['id'],
                'request_id': str(uuid5(body.request_id, str(row['id']))), 'decision': body.decision,
                'comment': body.comment, 'voucher': metadata} for row in rows]
    session.execute(insert(Review), records)
    return {'batch_id': batch_id, **counts, 'replayed': False}

"""Exports have distinct names and preserve stored numeric strings and blanks."""
from collections import Counter
from uuid import uuid4
import json
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from sqlalchemy import select
from app.config import settings
from app.storage.models import GeneratedSubject, TypeApproval
from app.services import settlements as service
from app.services.exporter import append_text, excel_number
from app.services.result_status import final_status


def sheet(wb, name, headers, rows):
    ws = wb.create_sheet(name); append_text(ws, headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='2458A6')
    for row in rows: append_text(ws, row)
    ws.freeze_panes = 'C2'; ws.auto_filter.ref = ws.dimensions
    for column in ws.columns:
        ws.column_dimensions[column[0].column_letter].width = min(60, max(18, len(str(column[0].value))*2))
    return ws


def check_report_data(session, item, run):
    """Apply only the selected round's approvals to this export's private view."""
    data = service.views(session, item, run)
    approval = session.get(TypeApproval, data['task_id'])
    decisions = {}
    pending = '待审批'
    if approval:
        scope = service.approval_scope(session, item, data['task_id'])
        if scope['snapshot'] == approval.snapshot and not scope['issues']:
            decisions = approval.decisions
        else:
            pending = '审批快照已失效'

    different = Counter()
    for subject in data['subjects']:
        decision = decisions.get(subject['subject_type'])
        subject['approval'] = decision or pending
        # A rejected category does not turn its matching cells into differences.
        accepted = decision if decision == '通过' else None
        for result in subject['results']:
            result['conclusion'] = final_status(result['status'], accepted)
        mismatches = [r for r in subject['results'] if r['conclusion'] == '不一致']
        subject['inconsistent'] = len(mismatches)
        subject['consistent'] = len(subject['results']) - len(mismatches)
        different.update({r['column'] for r in mismatches})
    for field in data['fields'] + data['totals']:
        field['different_subjects'] = different[field['column']]
    return data


def export(session, item, kind, run=None, *, output=None):
    wb = Workbook(); wb.remove(wb.active)
    month = item.month
    if kind == 'generated':
        rows = session.scalars(select(GeneratedSubject).where(GeneratedSubject.settlement_id == item.id).order_by(GeneratedSubject.ordinal)).all()
        if not rows: raise service.Conflict('生成结果尚未完成')
        columns = item.catalog['rules']
        ws = sheet(wb, '单负荷生成报表', [r['name'] + ('（'+r['unit']+'）' if r['unit'] else '') for r in columns], [])
        for row in rows:
            # Typed numeric values where Excel supports them exactly; identifier codes always text.
            ws.append([row.cells[r['column']]['value_text'] if r['column'] in ('B','C','D','E','F') else excel_number(row.cells[r['column']]['value_text']) for r in columns])
        for row in ws.iter_rows(min_row=2):
            for i, cell in enumerate(row):
                cell.number_format = rows[0].cells[columns[i]['column']]['display_format']['excel'] if i >= 6 else '@' if i in (1,2,3,4,5) else '0'
                if isinstance(cell.value, str): cell.data_type = 's'
        sheet(wb, '字段可用性', ['主体编码','主体','列','单位','可用性','原因','缺少输入','来源证据','公式','规则版本'],
              ([r.code,r.name,c['column'],c['unit'],c['availability'],c['reason'],'、'.join(c['dependencies']),
                json.dumps(c['evidence'],ensure_ascii=False),c['formula'],c['rule_version']] for r in rows for c in r.cells.values()))
        ws.freeze_panes = 'D2'; ws.auto_filter.ref = ws.dimensions
        label = '单负荷生成报表'
    elif kind == 'checks':
        data = check_report_data(session, item, run)
        for title, records in [('合计数', data['totals']), ('逐字段', data['fields'])]:
            sheet(wb, title, ['列','指标','单位','聚合方式','原值','核算值','差额（原值−核算值）','汇总结论','主体数','可比主体','不一致主体','最大绝对差','完整性说明','取数方式'],
                  ([r['column'],r['name'],r['unit'],r['aggregation'],r['reported'],r['calculated'],r['difference'],r['conclusion'],r['subjects'],r['comparable_subjects'],r['different_subjects'],r['max_absolute_difference'],r['reason'],'、'.join(r['methods'])] for r in records))
        sheet(wb, '逐主体', ['编码','名称','类型','原表行','一致项','不一致项'],
              ([s['code'],s['name'],s['subject_type'],s['row'],s['consistent'],s['inconsistent']] for s in data['subjects']))
        field_names = {field['column']: field['name'] for field in data['fields']}
        show_reason = any((r['reason'] or '').strip() for s in data['subjects'] for r in s['results'])
        headers = ['编码','主体','类型','位置','列','字段名','原值','核算值','差额（原值−核算值）','核验结论']
        if show_reason:
            headers.append('原因')
        headers.extend(['取数方式','类型审批'])

        def detail_rows():
            for s in data['subjects']:
                for r in s['results']:
                    row = [s['code'],s['name'],s['subject_type'],f"{r['sheet']}!{r['column']}{r['row']}",
                           r['column'],field_names[r['column']],r['reported'],r['calculated'],r['difference'],r['conclusion']]
                    if show_reason:
                        row.append(r['reason'])
                    row.extend([r['verification_method'],s['approval']])
                    yield row

        details = sheet(wb, '逐项明细', headers, detail_rows())
        details.column_dimensions['F'].width = 36
        field_style = Alignment(wrap_text=True, vertical='center')
        for cell in details['F'][1:]:
            cell.alignment = field_style
        sheet(wb, '版本与范围', ['月份','轮次','核对任务','范围','仅报表主体','仅负荷主体'],
              [[month,data['run'],data['task_id'],'全任务','、'.join(data['subject_sets']['report_only']),'、'.join(data['subject_sets']['load_only'])]])
        label = f"核对报告_第{data['run']}轮"
    elif kind == 'approvals':
        task, relation = service.checked(session, item, run, header_only=True)
        a = session.get(TypeApproval, task.id)
        if not a: raise service.Conflict('本轮尚未保存审批记录')
        from datetime import timedelta
        sheet(wb, '类型审批记录', ['月份','轮次','类型','决定','主体数','结果数','操作人','北京时间','请求幂等号','结果指纹'],
              ([month,relation.number,c['subject_type'],a.decisions[c['subject_type']],c['subjects'],c['results'],a.operator,str(a.created_at+timedelta(hours=8)),a.request_id,a.snapshot] for c in a.scope['cards'] if c['subjects']))
        label = f'审批记录_第{relation.number}轮'
    else: raise ValueError('未知的导出类型')
    path = (output or settings.data_dir / item.id) / f'{label}_{month}_{uuid4().hex[:8]}.xlsx'
    wb.save(path); wb.close()
    return path

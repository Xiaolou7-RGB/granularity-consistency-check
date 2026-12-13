"""Export all checks as a single business-facing 核对差异明细 sheet.

Layout follows 结算核对差异明细_2026-10.xlsx: one row per sub-check, with the
target cell value, the recalculated value, the difference, a plain-language
account of what was actually done, and the vendor-facing step reference.
Rounding and stored values are unchanged; only presentation is new.
"""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import file_digest
import json
from pathlib import Path
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.services.algorithm_reference import algorithm_reference
from app.services.approvals import DECISIONS, REVIEWABLE_STATUSES, approval_summary
from app.services.result_status import display_status, final_status
from app.services.review_narrative import INDEPENDENT_METHODS, LOAD_FIELDS, PARAMETERS, REPORT_METHODS
from app.storage.models import Result, Review, SourceFile, Subject, Task, Settlement, SettlementRun, TypeApproval

SHEET_TITLE = '核对差异明细'
HEADERS = ['主体编码', '市场主体', '结算月份', '颗粒度字段', '颗粒度位置', '当前结论',
           '审批结论', '颗粒度原值', '本次核算/对照值', '差额', '本次实际核对算法',
           '厂商实现算法（通俗步骤）', '审批时间', '规则版本']
WIDTHS = [23, 30, 13, 26, 16, 15, 14, 19, 19, 26, 58, 62, 15, 34]
DIFFERENCE_HEADERS = {
    'reported - expected': '差额（颗粒度原值−本次核算值）',
    'expected - reported': '差额（本次核算值−颗粒度原值）',
}
NUMBER_FORMAT = '#,##0.####;-#,##0.####;0'
HEAD_FILL = PatternFill('solid', fgColor='FF1F4E79')
HEAD_FONT = Font(name='微软雅黑', size=10, bold=True, color='FFFFFFFF')
BODY_FONT = Font(name='微软雅黑', size=10)
BORDER = Border(*[Side(style='thin')] * 4)
TEXT_START = ('=', '+', '@')


@contextmanager
def approved_report(engine, tid):
    # save_review takes the same row lock. Hold it until the response finishes so
    # a concurrent rejection cannot commit while this approved file is sent.
    with Session(engine) as session, session.begin():
        relation = session.get(SettlementRun, tid)
        if relation:
            parent = session.scalar(select(Settlement).where(Settlement.id == relation.settlement_id).with_for_update())
            approval = session.get(TypeApproval, tid)
            if parent.current_task_id != tid or parent.phase != 'approved' or not approval or '不通过' in approval.decisions.values():
                raise ValueError('本轮所有实际存在类型尚未审批通过')
            from app.services.settlements import approval_scope
            scope = approval_scope(session, parent)
            if scope['issues'] or scope['snapshot'] != approval.snapshot:
                raise ValueError('审批快照过期或结果不完整，停止导出')
            from app.services.settlements import verify_snapshot
            for source_file in session.scalars(select(SourceFile).where(SourceFile.task_id == tid)):
                verify_snapshot(source_file.path, source_file.sha256)
        task = session.scalar(select(Task).where(Task.id == tid).with_for_update())
        if not task:
            raise ValueError('任务不存在')
        summary = approval_summary(session, task)
        if not summary['can_export']:
            raise ValueError(summary['message'])
        source = session.scalar(select(SourceFile).where(SourceFile.task_id == tid, SourceFile.role == 'report'))
        if not source:
            raise ValueError('原报表快照不存在，请重新上传核验')
        try:
            stream = Path(source.path).open('rb')
        except OSError as exc:
            raise ValueError('无法读取原报表快照，请重新上传核验') from exc
        with stream:
            if file_digest(stream, 'sha256').hexdigest() != source.sha256:
                raise ValueError('原件指纹已变化，停止导出')
            stream.seek(0)
            yield source.name, stream


def append_text(ws, values):
    """Append values, keeping strings that look like formulas as literal text."""
    from openpyxl.cell import WriteOnlyCell
    cells = []
    for value in values:
        cell = WriteOnlyCell(ws, value=value)
        if isinstance(value, str):
            cell.data_type = 's'
        cells.append(cell)
    ws.append(cells)


def preserve_raw_numbers(source, target):
    """Retain OOXML numeric lexemes in the marked copy, beyond Excel's 15 digits."""
    from zipfile import ZipFile, ZIP_DEFLATED
    import xml.etree.ElementTree as ET
    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    member = 'xl/worksheets/sheet1.xml'
    with ZipFile(source) as zin:
        original = ET.fromstring(zin.read(member))
    raw = {c.attrib['r']: c.find(ns + 'v').text for c in original.iter(ns + 'c')
           if c.get('t', 'n') == 'n' and c.find(ns + 'v') is not None}
    tmp = target.with_suffix('.tmp.xlsx')
    with ZipFile(target) as zin, ZipFile(tmp, 'w', ZIP_DEFLATED) as zout:
        for part in zin.infolist():
            data = zin.read(part.filename)
            if part.filename == member:
                tree = ET.fromstring(data)
                for c in tree.iter(ns + 'c'):
                    if c.attrib['r'] in raw:
                        v = c.find(ns + 'v')
                        if v is None:
                            v = ET.SubElement(c, ns + 'v')
                        v.text = raw[c.attrib['r']]
                data = ET.tostring(tree, encoding='utf-8', xml_declaration=True)
            zout.writestr(part, data)
    tmp.replace(target)


def excel_number(text):
    """Return a float only when Excel can hold the stored decimal exactly.

    Values with more than 15 significant digits stay as text so no digit is lost;
    trailing zeros are dropped because they carry no value.
    """
    if text is None:
        return None
    raw = str(text).strip()
    if not raw or raw in ('None', '—', '-'):
        return None
    try:
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        return raw
    if not amount.is_finite():
        return raw
    number = float(amount)
    if Decimal(repr(number)) == amount and len(amount.normalize().as_tuple().digits) <= 15:
        return number
    return format(amount.normalize(), 'f')


def difference_header(direction):
    return DIFFERENCE_HEADERS.get(direction, '差额（颗粒度原值−本次核算值）')


def task_direction(task, results):
    direction = (task.coverage or {}).get('difference_direction')
    if direction:
        return direction
    for result in results:
        saved = (result.evidence or {}).get('difference_direction')
        if saved:
            return saved
    return 'reported - expected'


def decimals_of(number_format):
    if not number_format or number_format == 'General':
        return None
    match = re.search(r'[0#],?[0#]*\.(0+|#+)', number_format)
    return len(match[1]) if match else None


def method_sentence(result, rule):
    """Reuse the wording already shown on the page for this kind of check."""
    column = rule['column']
    check = result.check_type
    level = (result.evidence or {}).get('level')
    if check == 'inherited':
        return '该列直接取自颗粒度表同名列，系统不重算，仅保留原值供追溯'
    if (result.evidence or {}).get('schema') == 'sheet1-v2' and rule.get('calculation'):
        return rule['calculation']
    if check == 'structure_identity' or (column == 'E' and level != '独立复算'):
        return '按主体编码找到同一主体的记录，逐一对照名称、类型、属性和结算月份是否一致'
    if check == 'structure_sequence':
        return '检查序号是否重复、缺号，以及是否从1开始连续排列'
    if check == 'display_consistency':
        return '对照同一结算月各行显示的月度交易均价是否相同'
    if check == 'adjustment_format':
        return '检查本格能否读取为数字，包括零和负数'
    if check == 'price_clue':
        return '用本项电费除以对应电量，得到一个供排查的单价'
    if check == 'allocation_diagnostic':
        return '把相关主体的分配结果相加，再与待分配的总额比较，查看是否留有差额'
    independent = check in ('independent', 'available_value_comparison')
    return (INDEPENDENT_METHODS if independent else REPORT_METHODS).get(column, '')


def source_sentence(result, evidence, files, task):
    selection = evidence.get('selection') or {}
    if evidence.get('role') == 'load' or evidence.get('columns'):
        load_name = files.get('load') or '负荷侧基础数据导出'
        month = selection.get('month') or evidence.get('month') or task.month
        code = selection.get('code') or result.code
        where = ('按全侧主体范围' if selection.get('scope') == 'all'
                 else f'按主体编码 {code}、结算日期属于 {month} 的记录')
        text = f'在复核依据表《{load_name}》「汇总」中，{where}筛选'
        columns = [c for c in (evidence.get('columns') or []) if c]
        if columns:
            local = dict(LOAD_FIELDS)
            local.update({'Y': '日前电量', 'Z': '日前电价', 'AA': '实时电量', 'AB': '实时电价'})
            shown = columns[:4]
            text += '，读取' + '、'.join(f'{local.get(c, c + "列")}（{c}列）' for c in shown)
            if len(columns) > len(shown):
                text += f'等 {len(columns)} 列'
        count = evidence.get('record_count')
        if isinstance(count, int):
            text += f'，共 {count:,} 条记录'
        return text
    inputs = [ref.split('!', 1)[1] for ref in (evidence.get('report_inputs') or []) if '!' in ref]
    if inputs:
        shown = inputs[:4]
        text = '读取颗粒度表本行 ' + '、'.join(shown) + ' 单元格'
        if len(inputs) > len(shown):
            text += f'（另加 {len(inputs) - len(shown)} 个本行单元格）'
        return text
    return '读取颗粒度表本行内容'


def precision_sentence(evidence, number_format):
    rounding = evidence.get('rounding')
    if rounding:
        return f'舍入按{rounding}'
    digits = decimals_of(number_format)
    if digits is not None:
        return f'结果按本格格式保留 {digits} 位小数'
    return ''


def missing_sentence(result):
    reason = (result.reason or '').strip()
    if not reason:
        return ''
    text = reason
    for key, label in PARAMETERS.items():
        text = text.replace(key, label)
    text = re.sub(r'\s*\n\s*', ' ', text)
    notes = []
    for part in re.split(r'[；;。]', text):
        part = re.sub(r'^(?:独立路径|补充路径)[：:]', '', part.strip(' 。；;，,、'))
        part = re.sub(r'^(?:全侧)?依赖核算[A-Z]{1,3}[：:]', '', part)
        part = part.strip(' 。；;，,、')
        if part and part not in notes:
            notes.append(part)
    if not notes:
        return ''
    joined = notes[0]
    if len(joined) > 56:
        joined = joined[:56].rstrip('；，、 ') + '…'
    return f'缺口：{joined}。'


def algorithm_sentence(result, rule, files, task, number_format):
    evidence = result.evidence or {}
    method = method_sentence(result, rule)
    if display_status(result.status) == '无需复算':
        return ('该列在说明书 v2 中为继承字段：直接取颗粒度表同名列，系统不重算，'
                '也不生成核算值与差额；结论标记为「无需复算」，不进入一致/不一致统计和人工审批。')
    if evidence.get('not_checked'):
        return ('该字段按约定不核算：' + str(evidence.get('note') or '无取数来源')
                + '；原表显示值仅作展示，不参与一致/不一致判定，结论按一致记录。')
    if evidence.get('blank_report'):
        text = '颗粒度表该格为空白，按本月无该项处理，本项未参与核验（结论按一致记录）'
        if evidence.get('computed_but_blank'):
            text += '；本次核算的参考值为' + str(evidence['computed_but_blank']) + '，未与原表比对'
        return text + '。'
    if result.calculated is None:
        if evidence.get('comparison_unavailable') or display_status(result.status) == '不一致' and result.reason:
            candidate = evidence.get('candidate')
            head = ('已算出排查参考数，按规则不与本格原值直接比较，不生成核算值和差额。'
                    if candidate is not None else
                    '辅助核验条件未齐，尚未执行；不生成核算值或差额。')
            return head + missing_sentence(result)
        parts = [p for p in (source_sentence(result, evidence, files, task), method,
                             '内容核对，不做数值计算') if p]
        return '，'.join(parts) + '。'
    level = evidence.get('level')
    tail = method or '按「厂商实现算法」的三步核算'
    parts = [p.rstrip('。') for p in (source_sentence(result, evidence, files, task), tail) if p]
    if '位小数' not in tail:
        precision = precision_sentence(evidence, number_format)
        if precision:
            parts.append(precision)
    note = {'表内勾稽': '表内勾稽，不构成独立复算',
            '已有数据核验': '按现有可用数据核验，来源不完整'}.get(level)
    text = '，'.join(parts)
    return f'{text}（{note}）。' if note else f'{text}。'


def vendor_steps(rule):
    reference = algorithm_reference(rule)
    if not reference:
        return ''
    lines = []
    for step in reference['steps']:
        head = re.split(r'[：:]', step['title'], 1)[0]
        lines.append(f'{head}：{step["body"]}')
    return '\n'.join(lines)


def rule_version(rule, task):
    reference = None
    try:
        reference = algorithm_reference(rule)
    except (KeyError, ValueError):
        reference = None
    if reference:
        return reference['file']
    return task.rule_version


def approval_details(session, tid):
    """取每个子检查的最新人工决定，返回 (审批结论, 审批时间)。

    审批时间仅“通过”显示（北京时间），不通过与待审批留空。
    """
    latest = {}
    for review in session.scalars(select(Review).where(Review.task_id == tid).order_by(Review.id)):
        if review.decision in DECISIONS:
            latest[review.result_id] = review
    result = {}
    batch = session.get(TypeApproval, tid)
    if batch:
        subjects = {s.row: s.cells.get('D',{}).get('value') for s in session.scalars(select(Subject).where(Subject.task_id == tid))}
        for r in session.scalars(select(Result).where(Result.task_id == tid)):
            decision = batch.decisions.get(subjects.get(r.row))
            if decision:
                result[r.id] = (decision, batch.created_at + timedelta(hours=8) if decision == '通过' else None)
    for rid, review in latest.items():
        when = (review.created_at + timedelta(hours=8)) if review.decision == '通过' and review.created_at else None
        result[rid] = (review.decision, when)
    return result


def local_stamp(when):
    return f'{when.year}/{when.month}/{when.day} {when.hour:02d}:{when.minute:02d}:{when.second:02d}'


def cell_format(subjects, result):
    subject = subjects.get((result.sheet, result.row))
    if not subject or not subject.cells:
        return 'General'
    cell = subject.cells.get(result.column) or {}
    return cell.get('number_format') or 'General'


def display_precision(result, subjects):
    """Screen and export both follow the target cell's own Excel format."""
    precision = (result.evidence or {}).get('output_precision') or {}
    number_format = precision.get('number_format') or cell_format(subjects, result)
    places = precision.get('display_places')
    if precision.get('basis') != 'report_cell_format' or not isinstance(places, int):
        places = decimals_of(number_format)
    if isinstance(places, int) and places < 0:
        places = None
    if not any(char in number_format for char in '0#'):
        number_format = NUMBER_FORMAT
    return places, number_format


def shown_value(text, places):
    """Round for display exactly as the page does, without touching stored values."""
    if text is None:
        return None
    raw = str(text).strip()
    if not raw or raw in ('None', '—', '-'):
        return None
    if places is None:
        return excel_number(raw)
    try:
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        return raw
    if not amount.is_finite():
        return raw
    rounded = amount.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return excel_number(format(rounded, 'f'))


def write_row(ws, index, values, number_format=NUMBER_FORMAT):
    for column, value in enumerate(values, start=1):
        cell = ws.cell(row=index, column=column)
        cell.value = value
        if isinstance(value, str) and value.startswith(TEXT_START):
            cell.data_type = 's'
        cell.font = BODY_FONT
        cell.border = BORDER
        horizontal, vertical = ('right', 'center') if column in (8, 9, 10) else (
            ('center', 'center') if column in (3, 6, 7, 13, 14) else ('left', 'center'))
        cell.alignment = Alignment(horizontal=horizontal, vertical=vertical, wrap_text=column in (2, 4, 5, 11, 12))
        if column in (8, 9, 10) and isinstance(value, (int, float)):
            cell.number_format = number_format


def write_header(ws, header):
    for column, title in enumerate(header, start=1):
        cell = ws.cell(row=1, column=column, value=title)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
        cell.border = BORDER
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    ws.row_dimensions[1].height = 40


def estimate_height(values):
    widest = 1
    for value, width in zip(values, WIDTHS):
        if not isinstance(value, str):
            continue
        per_line = max(8, int(width / 2.05))
        lines = sum(max(1, -(-len(chunk) // per_line)) for chunk in value.split('\n'))
        widest = max(widest, lines)
    return min(240, max(22, widest * 15.6 + 6))


def build_rows(results, rules, subjects, files, task, approvals):
    rows = []
    formats = []
    for result in results:
        rule = rules.get(result.rule_id)
        if not rule:
            raise ValueError(f'规则快照缺少 {result.rule_id}，无法解释历史结果')
        subject = subjects.get((result.sheet, result.row))
        evidence = result.evidence or {}
        difference = evidence.get('difference_text')
        if difference is None:
            difference = result.difference
        places, number_format = display_precision(result, subjects)
        decision, when = approvals.get(result.id, (None, None))
        # 待审批的异常项不能写成“无需人工审批”，否则导出与页面审批进度不一致。
        approval_label = decision or ('待审批' if result.status in REVIEWABLE_STATUSES else '无需人工审批')
        rows.append([
            result.code or (subject.code if subject else ''),
            subject.name if subject else '',
            task.month,
            rule['name'],
            f'{result.sheet}!{result.column}{result.row}',
            final_status(result.status, decision),
            approval_label,
            shown_value(result.reported, places),
            shown_value(result.calculated, places),
            shown_value(difference, places),
            algorithm_sentence(result, rule, files, task, number_format),
            vendor_steps(rule),
            local_stamp(when) if when else None,
            rule_version(rule, task),
        ])
        formats.append(number_format)
    return rows, formats


def export(engine, tid, *, output=None):
    directory = settings.data_dir / tid
    with Session(engine) as session:
        task = session.get(Task, tid)
        if not task or task.phase != 'completed':
            raise ValueError('任务尚未完成')
        snapshot = directory / 'rules.json'
        if not snapshot.exists():
            raise ValueError('历史任务规则快照缺失，不能用新目录重释历史金额')
        rules = {rule['id']: rule for rule in json.loads(snapshot.read_text(encoding='utf-8'))['rules']}
        files = {row.role: row.name for row in session.scalars(select(SourceFile).where(SourceFile.task_id == tid))}
        subjects = {(row.sheet, row.row): row for row in session.scalars(select(Subject).where(Subject.task_id == tid))}
        results = session.scalars(select(Result).where(Result.task_id == tid)
                                  .order_by(Result.row, Result.rule_id, Result.check_type)).all()
        approvals = approval_details(session, tid)
        direction = task_direction(task, results)
        month = task.month
        rows, formats = build_rows(results, rules, subjects, files, task, approvals)

    header = list(HEADERS)
    header[9] = difference_header(direction)
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_TITLE
    write_header(ws, header)
    for index, (values, number_format) in enumerate(zip(rows, formats), start=2):
        write_row(ws, index, values, number_format)
        ws.row_dimensions[index].height = estimate_height(values)
    for column, width in enumerate(WIDTHS, start=1):
        ws.column_dimensions[ws.cell(row=1, column=column).column_letter].width = width
    ws.freeze_panes = 'B2'
    ws.auto_filter.ref = f'A1:{ws.cell(row=1, column=len(header)).column_letter}{max(1, len(rows) + 1)}'
    ws.sheet_view.showGridLines = False
    ws.print_title_rows = '1:1'
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    target = (output or directory) / f'结算核对差异明细_{month}.xlsx'
    wb.save(target)
    wb.close()
    return target, len(rows)

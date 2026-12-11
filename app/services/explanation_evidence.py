"""Build the reviewer-facing explanation from local, traceable evidence."""
from contextlib import ExitStack, closing
from decimal import Decimal, InvalidOperation
import re
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from app.ingest.excel import Excel, value
from app.services.result_status import machine_status, result_evidence, display_status

WORKBOOKS = {'report': '待校对颗粒度表', 'load': '复核依据表', 'settlement': '规则结算表',
             'rules': '颗粒度表字段规则梳理1.xlsx'}
SHEET_ROLES = {'sheet1': 'report', 'Sheet1': 'report', '汇总': 'load', '逻辑表': 'settlement',
               '规则月结': 'settlement', '基础数据': 'settlement'}
ADDRESS = re.compile(r'[A-Z]{1,3}(?:[1-9]\d*)?(?::[A-Z]{1,3}(?:[1-9]\d*)?)?')
FIELD_LABELS = {
    '汇总': {'A':'主体名称','B':'主体编码','C':'类型','D':'结算日期','E':'时点','Y':'日前电量',
           'Z':'日前电价','AA':'实时电量','AB':'实时电价','AR':'日前市场电费','AS':'实时市场电费'},
    '规则月结': {'D24':'现货比例','D26':'整体现货电费','M':'日前电费','N':'实时电费','O':'合约电费'},
    '逻辑表': {'D2':'限价系数','D22':'现货比例原始参数','V':'结算日前电费','W':'结算实时电费'},
}


def numeric_text(raw):
    if raw is None: return None
    try:
        number = Decimal(str(raw))
    except (ValueError, InvalidOperation):
        return None
    if not number.is_finite() or abs(number.adjusted()) > 120: return None
    if not number: return '0'
    text = format(number, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


class WorkbookLocations:
    def __init__(self, files, stack):
        self.files = files
        self.stack = stack
        self.books = {}
        self.rows = {}
        self.items = {}

    def filename(self, role):
        return self.files.get(role, {}).get('name') or WORKBOOKS[role]

    def describe(self, role, sheet, address, field=None):
        if field is None:
            field = self.items.get((role, sheet, address), {}).get('field')
        location = f'《{self.filename(role)}》的「{sheet}」页签 {address}'
        return f'{location}（{field}）' if field else location

    def target(self, address):
        if not address or '!' not in address:
            return f'《{self.filename("report")}》的待核字段'
        sheet, cell = address.split('!', 1)
        return self.describe('report', sheet, cell)

    def get_rows(self, role, sheet, limit=1):
        key = (role, sheet, limit)
        if key in self.rows: return self.rows[key]
        if role not in self.books:
            path = self.files.get(role, {}).get('path')
            try:
                self.books[role] = self.stack.enter_context(Excel(path)) if path else None
            except (OSError, BadZipFile, KeyError, ValueError, ParseError):
                self.books[role] = None
        book = self.books[role]
        rows = {}
        if book and sheet in book.sheets:
            try:
                with closing(book.rows(sheet, limit=limit)) as records:
                    rows = dict(records)
            except (OSError, KeyError, ValueError, ParseError):
                pass
        self.rows[key] = rows
        return rows

    def add(self, role, sheet, address, purpose, field=None, amount=None):
        if role not in WORKBOOKS or sheet not in SHEET_ROLES or not ADDRESS.fullmatch(address):
            return
        if field is None:
            column = re.match(r'[A-Z]+', address)[0]
            header = value(self.get_rows(role, sheet).get(1, {}), column)
            field = FIELD_LABELS.get(sheet, {}).get(address)
            if not field and isinstance(header, str):
                field = header.strip() or None
            field = field or FIELD_LABELS.get(sheet, {}).get(column)
        key = (role, sheet, address)
        self.items.setdefault(key, {
            'role': role, 'file': self.filename(role),
            'sheet': sheet, 'address': address, 'field': field or '见该列页签表头',
            'purpose': purpose, 'value': amount,
        })

    def reference(self, reference, purpose, role=None, *, field=None, amount=None):
        if not isinstance(reference, str) or '!' not in reference: return
        sheet, address = reference.split('!', 1)
        self.add(role or SHEET_ROLES.get(sheet), sheet, address, purpose, field, amount)


def recorded_references(locations, evidence):
    for ref in evidence.get('report_inputs', []):
        locations.reference(ref, '报表内勾稽使用的字段', 'report')
    role, sheet = evidence.get('role'), evidence.get('sheet')
    columns = [c for c in evidence.get('columns', []) if isinstance(c, str) and re.fullmatch('[A-Z]{1,3}', c)]
    row = evidence.get('source_row')
    bounds = evidence.get('row_range', ())
    missing = evidence.get('missing_columns', {})
    for column in columns:
        notes = missing.get(column, {})
        records = [n for n in notes.get('first_rows', []) if type(n) is int and n > 0]
        purpose = '参与本项核验'
        if records:
            purpose = f"有 {notes.get('count', len(records))} 条记录空白或不可用；例如 " + '、'.join(
                f'{column}{n}' for n in records[:4])
        if type(row) is int and row > 1:
            address = f'{column}{row}'
        elif len(bounds) == 2 and all(type(n) is int and n > 0 for n in bounds):
            address = f'{column}{bounds[0]}:{column}{bounds[1]}'
        else:
            address = f'{column}:{column}'
        locations.add(role, sheet, address, purpose)
    for field in ('location', 'source', 'comparison_location', 'monthly_reference'):
        ref = evidence.get(field)
        if isinstance(ref, str) and ref.isalpha() and ref.isascii():
            ref = f'{sheet}!{ref}'
        locations.reference(ref, '原工作簿公式或对照位置')
    parameter = evidence.get('parameter', {})
    if isinstance(parameter, dict):
        locations.reference(parameter.get('location'), '复算使用的参数', amount=numeric_text(parameter.get('value')))
    parameters = evidence.get('parameters', {})
    if isinstance(parameters, dict):
        for ref, amount in parameters.items():
            locations.reference(ref, '复算使用的参数', amount=numeric_text(amount))
    elif isinstance(parameters, list):
        for ref in parameters:
            locations.reference(ref, '规则使用的参数')
    for key, purpose in [('logic','主体统计的来源列'),('market_statistics','全市场统计的来源列'),
                         ('market_pool','全市场返还资金池的来源列')]:
        nested = evidence.get(key)
        if not isinstance(nested, dict):
            continue
        sheet = nested.get('sheet')
        for col in nested.get('columns', []):
            if isinstance(col, str) and re.fullmatch('[A-Z]{1,3}', col):
                locations.add(SHEET_ROLES.get(sheet), sheet, f'{col}:{col}', purpose)
        locations.reference(nested.get('reference'), purpose)


def r30_references(locations, result):
    evidence = result['evidence']
    monthly = locations.get_rows('settlement', '规则月结', 26)
    logic = locations.get_rows('settlement', '逻辑表', 22)
    saved = numeric_text(value(monthly.get(26, {}), 'D'))
    for address, purpose, amount in [
        ('D26', '月结工作簿保存的整体现货电费', saved),
        ('D24', '整体现货电费乘用的现货比例', numeric_text(value(monthly.get(24, {}), 'D')) or numeric_text(evidence.get('ratio'))),
        ('M:M', '月结公式汇总的日前电费', None),
        ('N:N', '月结公式汇总的实时电费', None),
    ]:
        locations.add('settlement', '规则月结', address, purpose, amount=amount)
    locations.add('settlement', '逻辑表', 'D2', '负荷分时量价复算使用的限价系数',
                  amount=numeric_text(value(logic.get(2, {}), 'D')))
    locations.add('settlement', '逻辑表', 'D22', '月结 D24 引用的现货比例参数',
                  amount=numeric_text(value(logic.get(22, {}), 'D')))
    target = locations.target(evidence.get('target'))
    d26 = locations.describe('settlement', '规则月结', 'D26')
    d24 = locations.describe('settlement', '规则月结', 'D24')
    d2 = locations.describe('settlement', '逻辑表', 'D2')
    monthly = locations.describe('settlement', '规则月结', 'M/N 列', '日前电费与实时电费')
    load = locations.describe('load', '汇总', 'Y/Z/AA/AB 列', '日前电量与电价、实时电量与电价')
    report, calculated = numeric_text(result.get('reported')), numeric_text(result.get('calculated'))
    if saved is not None and saved == calculated and saved != report:
        cause = f'{d26}的保存值，与按{load}复算的金额一致。{target}与这两个值均有差异。'
    elif saved is not None and saved == report and saved != calculated:
        cause = f'{target}与{d26}的保存值一致，按{load}复算得到另一金额。'
    else:
        cause = f'本项比较{target}与按{load}得到的全市场复算值。可用{d26}对照两条路径。'
    return cause, [
        ('target_mapping', f'打开{target}，查看原始引用、导出映射及数据版本，再和{d26}对照。'),
        ('parameters_and_inputs', f'如月结和复算仍有差异，核对{d24}与{d2}，再逐主体比较{monthly}和按{load}计算出的电费小计。'),
    ]


def fee_sum_review(locations, result, target):
    evidence = result['evidence']
    column = 'AR' if result['rule_id'] == 'R15' else 'AS'
    source = next((row for row in locations.items.values()
                   if row['role'] == 'load' and row['sheet'] == '汇总'
                   and re.match(r'[A-Z]+', row['address'])[0] == column), None)
    if source is None or result.get('calculated') is None:
        return None
    level = 'Excel 保存的分时电费值' if evidence.get('evidence_level') == 'formula_cache_comparison' else '分时电费值'
    source_address = locations.describe('load', '汇总', source['address'], source['field'])
    report_address = locations.target(target)
    count = evidence.get('record_count')
    count_label = f'筛出了 {count:,} 条记录。' if type(count) is int else ''
    total = numeric_text(result['calculated'])
    month = evidence.get('selection', {}).get('month') or evidence.get('month')
    code = result.get('code')
    subject_filter = f'B 列主体编码等于 {code}' if code else 'B 列与本主体编码相同'
    month_filter = f'D 列日期属于 {month}' if month else 'D 列日期属于任务结算月'
    comparison = '金额一致' if result['status'] == '一致' else (
        '金额存在差异' if result['status'] == '存在差异' else '报表原值暂时无法比对')
    cause = (f'在{source_address}按主体编码和结算月筛选。{count_label}'
             f'把筛出记录的{level}加起来，合计 {total} 元。'
             f'再和{report_address}的月度金额比较，{comparison}。')
    steps = [
        ('select_subject_month', f'打开{locations.describe("load", "汇总", "B/D 列", "主体编码、日期")}，'
                                 f'筛选 {subject_filter}、{month_filter}的记录。'),
        ('compare_monthly_total', f'只将{source_address}中符合筛选条件的分时电费相加，再用合计与{report_address}比较。'),
    ]
    return cause, steps


SHEET_REFERENCE = re.compile(
    r'(?:负荷[「“]?汇总[」”]?|月结(?=\s+[A-Z])|规则月结|逻辑表|基础数据|汇总(?=\s*!)|sheet1)'
    r'(?:\s*!\s*[A-Z]{1,3}(?:[1-9]\d*)?(?::[A-Z]{1,3}(?:[1-9]\d*)?)?)?'
)


def qualify_references(text, locations):
    """Expand common shorthand in saved rule reasons; keep original Excel formula syntax intact."""
    def expand(match):
        ref = match[0]
        sheet, _, address = ref.partition('!')
        sheet = sheet.strip()
        if sheet.startswith('负荷'):
            sheet = '汇总'
        if sheet == '月结':
            sheet = '规则月结'
        role = SHEET_ROLES[sheet]
        if address:
            return locations.describe(role, sheet, address.strip())
        return f'《{locations.filename(role)}》的「{sheet}」页签'
    return SHEET_REFERENCE.sub(expand, text)


def primary_source(locations, evidence):
    relevant = [r for r in locations.items.values()
                if r['role'] != 'rules' and r['purpose'] != '本次核验的报表原值']
    if not relevant:
        return None
    first = next((r for r in relevant if r['role'] == evidence.get('role') and r['sheet'] == evidence.get('sheet')), relevant[0])
    selected = [r for r in relevant if (r['role'],r['sheet']) == (first['role'],first['sheet'])][:4]
    fields = []
    for r in selected:
        address = r['address']
        column = address.split(':')[0]
        position = f'{column} 列' if address == f'{column}:{column}' else address
        fields.append(f'「{r["field"]}」（{position}）')
    return locations.describe(first['role'], first['sheet'], '、'.join(fields))


def market_energy_note(locations, result):
    evidence = result['evidence']
    if result.get('calculated') is None or (evidence.get('role'), evidence.get('sheet')) != ('load','汇总'):
        return None
    month = evidence.get('selection', {}).get('month')
    period = f'{month} 的记录' if month else '本结算月的记录'
    locations.add('settlement', '规则月结', 'D36', '供核对全市场用电量的月结汇总',
                  field='全用电侧日清电量')
    load = f'《{locations.filename("load")}》的「汇总」页签'
    monthly = locations.describe('settlement', '规则月结', 'D36')
    return [
        f'打开{load}，先按 D 列「日期」选出 {period}。再看 C 列「类型」，保留批发用户和售电公司的记录，把这些记录的 AA 列「实时电量」加起来。',
        f'这个合计就是本次核对用的全市场电量。需要和月结核对时，可以查看{monthly}。',
    ]


def quantity_price_note(locations, result, rule):
    evidence = result['evidence']
    source = primary_source(locations, evidence)
    if not source or result.get('calculated') is None:
        return None
    parameter = evidence.get('parameter', {})
    factor = numeric_text(parameter.get('value'))
    reference = locations.describe('settlement','逻辑表','D2','限价系数')
    coefficient = f'，并乘{reference}的 {factor}' if factor is not None else ''
    electricity = '先用实时电量减去日前电量，得到偏差电量，再乘实时电价' if rule == 'R17' else '逐时段把日前电量乘以日前电价'
    return f'在{source}找到电量和电价。{electricity}{coefficient}，把每个时段的电费四舍五入到分，再把它们加起来。'


def build_review(result, rule, files):
    result = {**result, 'status': machine_status(result['status']),
              'evidence': result_evidence(result['status'], result.get('evidence'))}
    if result.get('evidence',{}).get('schema')=='sheet1-v2':return build_review_v2(result,rule,files)
    evidence = result['evidence']
    with ExitStack() as stack:
        locations = WorkbookLocations(files, stack)
        target = evidence.get('target')
        locations.reference(target, '本次核验的报表原值', 'report', field=rule.get('name'),
                            amount=result.get('reported'))
        status = result['status']
        cause = qualify_references(result.get('reason') or '', locations) or {
            '存在差异': '本项对照值或复算值与报表不同。现有证据可以定位到下列来源字段，尚未定位到导致差异的单条记录。',
            '一致': '本项对照值或复算值与报表一致。',
            '不适用': '本项落在规则规定的不适用情形。',
            '未执行': '本任务尚未执行该项检查。',
        }.get(status, status)
        steps = []
        specific = False
        recorded_references(locations, evidence)
        if rule['id'] == 'R30' and result['check_type'] == 'market_recalculation' and status == '存在差异':
            cause, steps = r30_references(locations, result)
            specific = True
        if rule['id'] in ('R15','R17') and result['check_type'] == 'source_sum':
            compare = fee_sum_review(locations, {**result, 'rule_id':rule['id']}, target)
            if compare:
                cause, steps = compare
                specific = True
        if rule['id'] in ('R15','R17') and result['check_type'] == 'quantity_price':
            note = quantity_price_note(locations, result, rule['id'])
            if note:
                cause = note
                specific = True
        market_notes = market_energy_note(locations, result) if rule['id'] == 'R12' else None
        if market_notes:
            cause = market_notes[0]
            specific = True
        paragraphs = market_notes or [cause]
        source = primary_source(locations, evidence)
        if source and not specific:
            refs = [item for item in locations.items.values() if item['role'] in ('load','settlement')]
            total = evidence.get('record_count')
            if type(total) is int:
                paragraphs.append(f'这项检查用到{source}，一共核对了 {total:,} 条记录。')
            else:
                paragraphs.append(f'这项检查用到{source}。')
            unavailable = [item for item in refs if '条记录空白或不可用' in item['purpose']]
            for item in unavailable:
                ref = locations.describe(item['role'], item['sheet'], item['address'])
                paragraphs.append(f'{ref}{item["purpose"]}。')
        locations.reference(evidence.get('rule_source'), '规则取数、计算说明、公式及特殊情况', 'rules', field=rule.get('name'))
        if not steps and evidence.get('comparison_unavailable'):
            steps.append(('supply_evidence', f'为{locations.target(target)}补齐上述依据后，再重新核验。'))
        if not steps and status == '存在差异':
            source = primary_source(locations, evidence)
            comparison = f'，再核对{source}的取数范围和参数' if source else '的原值和取数引用'
            steps.append(('compare_source', f'先检查{locations.target(target)}{comparison}。'))
        if not steps and status == '一致' and target:
            steps.append(('verify_target', f'如需复核，请打开{locations.target(target)}，核对原值和来源位置。'))
        if result.get('check_type') in ('month_end_comparison',) or evidence.get('evidence_level') in ('formula_cache','formula_cache_comparison'):
            level = '工作簿对照，含已保存的公式结果'
        else:
            level = None
        return {
            'status':display_status(status), 'target':target, 'rule':rule['id'], 'field':rule.get('name'),
            'values':{'reported':result.get('reported'), 'comparison':numeric_text(result.get('calculated')) or result.get('calculated'),
                      'difference':numeric_text(result.get('difference')), 'unit':result.get('unit')},
            'cause':cause, 'paragraphs':paragraphs,
            'steps':[step for _, step in steps], 'step_kinds':[kind for kind, _ in steps],
            'sources':list(locations.items.values()), 'level':level,
            'record_count':evidence.get('record_count'), 'subject_count':evidence.get('subject_count'),
            'scope':'全市场' if evidence.get('selection', {}).get('scope') == 'all' else None,
            'formula':rule.get('formula'),
            'required_source':rule.get('source') if evidence.get('comparison_unavailable') else None,
        }


def review_text(review):
    lines = [' '.join(filter(None, (review['rule'], review['field'], review['status']))), review['cause']]
    values = review['values']
    for label, key in (('报表原值','reported'),('本项核验值','comparison'),('差额','difference')):
        if values[key] is not None:
            lines.append(f"{label} {values[key]} {values['unit'] or ''}".strip())
    for row in review['sources']:
        lines.append(f"{row['file']} / {row['sheet']}!{row['address']} / {row['field']} — {row['purpose']}")
    lines.extend(review['steps'])
    if review.get('level'):
        lines.extend(review.get('paragraphs',[]))
    return '\n'.join(lines)

def build_review_v2(result,rule,files):
    from app.services.review_narrative import plain_paragraphs
    ev=result['evidence'];level=ev.get('level','独立复算')
    source=[]
    for ref in [ev.get('target'),ev.get('rule_source'),*ev.get('report_inputs',[])]:
        if ref and '/' in ref and '!' in ref:
            role,rest=ref.split('/',1);sheet,address=rest.split('!',1)
            source.append(dict(role=role,file=files.get(role,{}).get('name') or role,sheet=sheet,address=address,field=rule['name'],purpose='本项实际参与位置',value=None))
    for col in ev.get('columns',[]):
        rows=ev.get('source_rows',[])
        address=','.join(f'{col}{n}' for n in rows[:4]) or col+':'+col
        source.append(dict(role='load',file=files.get('load',{}).get('name') or '复核依据表',sheet='汇总',address=address,field=col,purpose='按主体编码、结算月筛选的记录；完整键范围见证据分页',value=None))
    with ExitStack() as stack:
        paragraphs=plain_paragraphs(result,rule,WorkbookLocations(files,stack),numeric_text)
    cause=paragraphs[-1]
    steps=[f'先打开原表的{ev.get("target", "对应单元格").removeprefix("report/")}，核对填写内容，再按上面的取数和计算过程检查来源记录。']
    return dict(status=display_status(result['status']),target=ev.get('target'),rule=rule['id'],field=rule['name'],
                values=dict(reported=result.get('reported'),comparison=result.get('calculated'),difference=result.get('difference'),unit=result.get('unit')),
                cause=cause,paragraphs=paragraphs,steps=steps,step_kinds=['compare_source'],sources=source,level=level,
                record_count=ev.get('record_count'),subject_count=ev.get('subject_count'),scope=ev.get('selection',{}).get('scope'),
                formula=ev.get('executed_formula'),required_source=rule['source'] if ev.get('comparison_unavailable') else None)

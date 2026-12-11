"""Build the Word report: algorithms of every field whose machine result is 不一致."""
import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

DATA = json.loads(Path('_inconsistent.json').read_text(encoding='utf-8'))
OUT = Path('不一致字段计算算法说明_2026-10.docx')
NAVY = RGBColor(0x1F, 0x38, 0x64)
GREY = RGBColor(0x59, 0x59, 0x59)
RED = RGBColor(0xB4, 0x1E, 0x1E)
HEADER_FILL = '1F4E79'
ZEBRA = 'F2F5FA'
BORDER = 'BFC8D6'

# 规则快照的文字有时只写了名义公式；这里补上引擎实际执行的细节（来自 v2.py 与开发记录）。
EXTRA = {
    'AD': '全市场参数，117 行同值；由 S0 用负荷侧逐点明细自算后，与报表 AD 列逐行比对。',
    'AE': '全市场参数，117 行同值；用两个界面配置价（年度、月度参考价）自算，不取报表值。',
    'AF': '全市场参数，117 行同值；等于本次逐点口径的 ΣO + ΣQ + ΣW。',
    'AG': '全市场参数，117 行同值；AG = AD + AE − AF，并作为 AJ 的分配基数。',
    'AJ': '逐户 ROUND(AG × AH, 2)；逐户取整的尾差回填给 AH 最大的主体，保证 ΣAJ = AG（±0.01）。',
    'AL': '逐户 −ROUND(Σ全省AK × AH, 2)；尾差回填给 AH 最大的主体，保证 ΣAL = −ΣAK。',
    'AN': '逐户 −ROUND(Σ全省AM × AH, 2)；尾差回填给 AH 最大的主体，保证 ΣAN = −ΣAM。',
    'BR': '购电费 BO 用本次核算的 11 项合计，除数取报表总电量 G（说明书口径）；报表侧实际按抄表电量 H 作除数，'
          '且 BO 自身也有口径差，因此差异较多。',
    'BS': '实现按表内勾稽：BS = 报表 BP ÷ 报表 G，不直接取 BS 原值；报表侧实际按抄表电量 H 作除数，'
          '除数为 G 时与报表值产生差异。',
    'BT': '实现按表内勾稽：BT = 报表 BQ ÷ 报表 G，不直接取 BT 原值；报表侧实际按抄表电量 H 作除数，'
          '除数为 G 时与报表值产生差异。',
}

# BS/BT 的规则快照仍写着“继承原值、无需复算”，但本次引擎已改为表内勾稽；文档按实际执行写步骤。
IMPL_STEPS = {
    'BS': [('第一步', '取本行报表 BP（购电费·基础+环境）与总结算电量 G。'),
           ('第二步', '按表内勾稽 BS = BP ÷ G 计算，保留与报表同精度的小数位。'),
           ('第三步', '与本行报表 BS 原值比较，差额 = 原值 − 核算值；G 为 0 时判依据不足。')],
    'BT': [('第一步', '取本行报表 BQ（购电费·基础+环境+返）与总结算电量 G。'),
           ('第二步', '按表内勾稽 BT = BQ ÷ G 计算，保留与报表同精度的小数位。'),
           ('第三步', '与本行报表 BT 原值比较，差额 = 原值 − 核算值；G 为 0 时判依据不足。')],
}


def fmt(value, unit):
    if value is None or str(value).strip() == '':
        return '—'
    places = 2 if unit == '元' else 4
    number = Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return f'{number:,.{places}f}'


def suffix(unit):
    return unit or ''


def set_run(run, size=10.5, bold=False, color=None, font='宋体'):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = font
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), font)
    if color is not None:
        run.font.color.rgb = color


def shade(cell, color):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), color)
    tc_pr.append(shd)


def cell_margins(table, top=40, bottom=40, left=70, right=70):
    tbl_pr = table._tbl.tblPr
    mar = OxmlElement('w:tblCellMar')
    for tag, value in (('top', top), ('left', left), ('bottom', bottom), ('right', right)):
        node = OxmlElement(f'w:{tag}')
        node.set(qn('w:w'), str(value))
        node.set(qn('w:type'), 'dxa')
        mar.append(node)
    tbl_pr.append(mar)


def borders(table, color=BORDER, size=4):
    tbl_pr = table._tbl.tblPr
    node = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        item = OxmlElement(f'w:{edge}')
        item.set(qn('w:val'), 'single')
        item.set(qn('w:sz'), str(size))
        item.set(qn('w:space'), '0')
        item.set(qn('w:color'), color)
        node.append(item)
    tbl_pr.append(node)


def repeat_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    node = OxmlElement('w:tblHeader')
    node.set(qn('w:val'), 'true')
    tr_pr.append(node)


def no_split(table):
    for row in table.rows:
        tr_pr = row._tr.get_or_add_trPr()
        node = OxmlElement('w:cantSplit')
        tr_pr.append(node)


def cell_text(cell, text, size=9, bold=False, color=None, align=None, font='宋体'):
    cell.text = ''
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = 1.15
    if align is not None:
        paragraph.alignment = align
    run = paragraph.add_run(str(text))
    set_run(run, size=size, bold=bold, color=color, font=font)


def widths(table, values):
    table.autofit = False
    for row in table.rows:
        for cell, width in zip(row.cells, values):
            cell.width = Cm(width)


def para(document, text='', size=10.5, bold=False, color=None, align=None,
         before=0, after=4, indent=0, font='宋体', line=1.4):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(before)
    paragraph.paragraph_format.space_after = Pt(after)
    paragraph.paragraph_format.line_spacing = line
    if indent:
        paragraph.paragraph_format.left_indent = Cm(indent)
    if align is not None:
        paragraph.alignment = align
    if text:
        run = paragraph.add_run(text)
        set_run(run, size=size, bold=bold, color=color, font=font)
    return paragraph


def mixed(document, parts, size=10.5, before=0, after=4, indent=0):
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(before)
    paragraph.paragraph_format.space_after = Pt(after)
    paragraph.paragraph_format.line_spacing = 1.45
    if indent:
        paragraph.paragraph_format.left_indent = Cm(indent)
    for text, bold, color in parts:
        run = paragraph.add_run(text)
        set_run(run, size=size, bold=bold, color=color)
    return paragraph


def rule_border(paragraph, color=BORDER, size=8):
    p_pr = paragraph._p.get_or_add_pPr()
    node = OxmlElement('w:pBdr')
    bottom = OxmlElement('w:bottom')
    bottom.set(qn('w:val'), 'single')
    bottom.set(qn('w:sz'), str(size))
    bottom.set(qn('w:space'), '4')
    bottom.set(qn('w:color'), color)
    node.append(bottom)
    p_pr.append(node)


def page_field(paragraph):
    run = paragraph.add_run()
    begin = OxmlElement('w:fldChar')
    begin.set(qn('w:fldCharType'), 'begin')
    text = OxmlElement('w:instrText')
    text.set(qn('xml:space'), 'preserve')
    text.text = ' PAGE '
    end = OxmlElement('w:fldChar')
    end.set(qn('w:fldCharType'), 'end')
    run._r.append(begin)
    run._r.append(text)
    run._r.append(end)
    set_run(run, size=9, color=GREY)


def heading(document, text, level):
    paragraph = document.add_heading(level=level)
    paragraph.paragraph_format.space_before = Pt(16 if level == 1 else 14)
    paragraph.paragraph_format.space_after = Pt(8 if level == 1 else 6)
    paragraph.paragraph_format.keep_with_next = True
    run = paragraph.add_run(text)
    set_run(run, size=16 if level == 1 else 13, bold=True, color=NAVY, font='微软雅黑')
    return paragraph


def info_table(document, rows):
    table = document.add_table(rows=0, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    borders(table)
    cell_margins(table)
    for label, value in rows:
        row = table.add_row()
        cell_text(row.cells[0], label, size=9, bold=True, color=NAVY)
        cell_text(row.cells[1], value, size=9)
        shade(row.cells[0], ZEBRA)
    widths(table, [2.6, 14.0])
    for row in table.rows[:-1]:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.keep_with_next = True
    no_split(table)
    return table


document = Document()
section = document.sections[0]
section.page_width, section.page_height = Cm(21.0), Cm(29.7)
section.top_margin, section.bottom_margin = Cm(2.2), Cm(2.0)
section.left_margin, section.right_margin = Cm(2.2), Cm(2.0)

style = document.styles['Normal']
style.font.name = '宋体'
style.font.size = Pt(10.5)
style.element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), '宋体')

header = section.header.paragraphs[0]
header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
set_run(header.add_run('2026-10 结算核对 · 不一致字段计算算法说明'), size=8.5, color=GREY)
footer = section.footer.paragraphs[0]
footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
set_run(footer.add_run('第 '), size=9, color=GREY)
page_field(footer)
set_run(footer.add_run(' 页'), size=9, color=GREY)

# ---- 标题 ----
para(document, '2026-10 结算核对', size=13, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, after=2)
para(document, '不一致字段计算算法说明', size=24, bold=True, color=NAVY,
     align=WD_ALIGN_PARAGRAPH.CENTER, after=6, font='微软雅黑')
sub = para(document, '117 个主体 × 72 个字段 · 依据《颗粒度表计算规则_开发说明书_v2》S0–S6 口径',
           size=10.5, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, after=4)
rule_border(sub)
para(document, '任务 d752c5b5 · 规则版本 rules-c7c792c3… · 生成时间 ' +
     datetime.now().strftime('%Y-%m-%d %H:%M'), size=9, color=GREY,
     align=WD_ALIGN_PARAGRAPH.CENTER, after=14)

# ---- 一、说明 ----
heading(document, '一、文档说明', 1)
mixed(document, [('核算范围：', True, NAVY),
                 ('2026-10 最小颗粒度报表（117 个主体、72 个字段，共 8,424 个单元格）与负荷侧基础数据；只上传这两张表，'
                  '年度参考价 344.845 元/MWh、月度参考价 397.575 元/MWh 在界面上配置并随任务固化。', False, None)])
mixed(document, [('不一致：', True, NAVY),
                 ('报表原值与本次核算值按该单元格 Excel 数值格式的精度比较后不相等；差额 = 原值 − 核算值，'
                  '正数表示原值高于核算值，负数为原值低于核算值。', False, None)])
mixed(document, [('统计：', True, NAVY),
                 (f"8,424 个单元格中机器结论为「不一致」的共 {DATA['total']:,} 个，分布在 {len(DATA['fields'])} 个字段；"
                  '本文档逐个字段列出计算算法、取数位置、三步步骤、边界处理，以及本任务实际差异的笔数、范围和示例。'
                  '结论为「一致」「依据不足」的字段不在本文档范围内。', False, None)])
mixed(document, [('差异不等于算错：', True, NAVY),
                 ('本系统对电费类字段按说明书要求“先逐点舍入、再月合计”，报表则多为源表乘积直接汇总；'
                  '两者在尾差、分母口径、全表同值列上会产生真实差异。文档中的数字是机器核算结果，不含人工审批。', False, None)])

# ---- 二、总览 ----
heading(document, '二、不一致字段总览', 1)
para(document, '按报表列顺序排列。差额范围为该字段所有不一致单元格的最小值至最大值；涉及主体数按主体编码去重。',
     size=9, color=GREY, after=6)
overview = document.add_table(rows=1, cols=7)
overview.alignment = WD_TABLE_ALIGNMENT.CENTER
borders(overview)
cell_margins(overview)
headers = ['序号', '字段', '名称', '阶段/类型', '不一致笔数', '涉及主体', '差额范围']
for cell, text in zip(overview.rows[0].cells, headers):
    cell_text(cell, text, size=9, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF), align=WD_ALIGN_PARAGRAPH.CENTER)
    shade(cell, HEADER_FILL)
repeat_header(overview.rows[0])
for index, field in enumerate(DATA['fields'], start=1):
    rule = field['rule']
    unit = rule.get('unit') or '元'
    low, high = fmt(field['min'], unit), fmt(field['max'], unit)
    span = low if low == high else f'{low} ~ {high}'
    row = overview.add_row()
    values = [str(index), rule['column'], rule['name'], rule.get('stage') or '—',
              f"{field['count']:,}", str(field['subjects']), span]
    for position, (cell, text) in enumerate(zip(row.cells, values)):
        cell_text(cell, text, size=9,
                  align=WD_ALIGN_PARAGRAPH.CENTER if position in (0, 1, 3, 4, 5) else None)
        if index % 2 == 0:
            shade(cell, ZEBRA)
    row.cells[6].paragraphs[0].runs[0].font.size = Pt(8.5)
widths(overview, [1.1, 1.3, 5.0, 1.4, 2.1, 2.0, 3.7])

total_row = overview.add_row()
merged = total_row.cells[0].merge(total_row.cells[6])
cell_text(merged, f"合计 {DATA['total']:,} 笔，涉及 {len(DATA['fields'])} 个字段", size=9, bold=True,
          align=WD_ALIGN_PARAGRAPH.CENTER)
shade(merged, 'DCE6F1')
no_split(overview)

# ---- 三、逐字段 ----
document.add_page_break()
heading(document, '三、逐字段计算算法', 1)
para(document, '每个字段依次给出：口径信息（阶段、状态、公式、取数、边界）、三步算法、本任务差异概况与差额最大的 3 个示例。'
     '公式与步骤取自该任务的规则快照，与该任务的核算引擎一致。', size=9, color=GREY, after=8)

for field in DATA['fields']:
    rule = field['rule']
    unit = rule.get('unit') or '元'
    heading(document, f"{rule['column']} · {rule['name']}（{rule['id']}）", 2)
    direction = ('全部为原值偏低' if field['positive'] == 0 else
                 '全部为原值偏高' if field['negative'] == 0 else
                 f"正负均有（原值偏高 {field['positive']} 笔、偏低 {field['negative']} 笔）")
    low, high = fmt(field['min'], unit), fmt(field['max'], unit)
    span = low if low == high else f'{low} ~ {high}'
    mixed(document, [('本任务：', True, NAVY),
                     (f"不一致 {field['count']:,} 笔、涉及 {field['subjects']} 个主体；"
                      f"差额范围 {span} {unit}，{direction}。", False, None)],
          size=9.5, after=6).paragraph_format.keep_with_next = True
    stage, status = rule.get('stage') or '—', rule.get('field_status') or '—'
    state = stage if stage == status else f'{stage} · {status}'
    rows = [
        ('阶段 / 状态', f"{state} · 单位 {unit} · 规则 {rule['id']}"),
        ('公式', rule.get('formula') or '—'),
        ('取数', rule.get('source') or '—'),
        ('计算说明', rule.get('calculation') or '—'),
        ('边界 / 空值', rule.get('special') or '—'),
    ]
    if rule['column'] in EXTRA:
        rows.append(('实现补充', EXTRA[rule['column']]))
    info_table(document, rows)
    para(document, '三步算法', size=9.5, bold=True, color=NAVY, before=6, after=2).paragraph_format.keep_with_next = True
    implemented = IMPL_STEPS.get(rule['column'])
    if implemented:
        for title, body in implemented:
            mixed(document, [('· ' + title + '：', True, None), (body, False, None)],
                  size=9, indent=0.4, after=1)
        mixed(document, [('注：', True, RED),
                         ('规则快照中该列仍写作“继承原值、无需复算”，本次引擎已改为表内勾稽，步骤以上述实现为准。', False, GREY)],
              size=8.5, indent=0.4, after=2)
    else:
        for step in rule.get('steps') or []:
            mixed(document, [('· ' + step['title'] + '：', True, None), (step['body'], False, None)],
                  size=9, indent=0.4, after=1)
    para(document, '差额最大的 3 个示例', size=9.5, bold=True, color=NAVY, before=8, after=3).paragraph_format.keep_with_next = True
    examples = document.add_table(rows=1, cols=5)
    examples.alignment = WD_TABLE_ALIGNMENT.CENTER
    borders(examples)
    cell_margins(examples)
    for cell, text in zip(examples.rows[0].cells, ['主体', '位置', '原值', '本次核算值', '差额']):
        cell_text(cell, text, size=9, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF), align=WD_ALIGN_PARAGRAPH.CENTER)
        shade(cell, HEADER_FILL)
    for cell in examples.rows[0].cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_with_next = True
    for example in field['examples']:
        row = examples.add_row()
        name = example['name'] or example['code'] or ''
        cell_text(row.cells[0], f'{name}\n{example["code"]}', size=8.5)
        cell_text(row.cells[1], f"sheet1!{rule['column']}{example['row']}", size=8.5, align=WD_ALIGN_PARAGRAPH.CENTER)
        cell_text(row.cells[2], fmt(example['reported'], unit), size=9, align=WD_ALIGN_PARAGRAPH.RIGHT)
        cell_text(row.cells[3], fmt(example['calculated'], unit), size=9, align=WD_ALIGN_PARAGRAPH.RIGHT)
        cell_text(row.cells[4], fmt(example['difference'], unit), size=9, align=WD_ALIGN_PARAGRAPH.RIGHT, color=RED)
    widths(examples, [6.4, 2.5, 2.6, 2.6, 2.5])
    for row in examples.rows[:-1]:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.keep_with_next = True
    no_split(examples)

# ---- 四、附注 ----
heading(document, '四、附注', 1)
notes = [
    ('结论口径', '本文档使用机器结论（存在差异 = 页面显示“不一致”），不含人工审批；审批通过只在展示层换算为“一致”，'
                 '机器结论、原值与差额均不改写。'),
    ('规则版本', '任务在创建时固化规则快照（rules-c7c792c3…）。历史任务按各自快照解释，不会因后续修改规则而改变。'),
    ('取数边界', '只上传「负荷侧基础数据导出」与「最小颗粒度报表」两张表；其余参数（现货参考价、整体现货/合约电费、调节资金等）'
                 '由 S0 阶段自算，不读规则月结表。'),
    ('已知口径差异', '开发与实测记录中的主要差异来源：① 电费类字段按“量 4 位、价 2 位、单点费用 2 位”逐点舍入后合计，'
                     '报表多为源列乘积直接汇总，产生尾差（O、W、AM、BO 等）；② BS/BT 的除数按用户选定口径取总结算电量 G，'
                     '报表实际用抄表电量 H，因此稳定出现差异；③ AD、AE、AF、AG 为全表同值列，差异来自报表侧自己的口径与本次 S0 自算值不同。'
                     '这些是口径差异，不是计算错误。'),
    ('数据提取', '从任务 results 表取 status = 存在差异 的记录；示例按差额绝对值取前 3；金额保留 2 位、价格保留 4 位小数显示。'),
]
for title, text in notes:
    mixed(document, [('· ' + title + '：', True, NAVY), (text, False, None)], size=9.5, after=4)

para(document, '（文档结束）', size=9, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, before=18)

document.save(OUT)
print('saved', OUT, 'paragraphs', len(document.paragraphs), 'tables', len(document.tables))

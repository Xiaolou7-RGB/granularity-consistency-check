# -*- coding: utf-8 -*-
"""生成《颗粒度表 72 字段计算说明》Word 文档与速查 Excel。"""
import json
import math
import sys
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import field_guide_data as D  # noqa: E402

OUT_DOCX = ROOT / '颗粒度表72字段计算说明_2026-12.docx'
OUT_XLSX = ROOT / '颗粒度表72字段计算速查表_2026-12.xlsx'

BODY_FONT = '微软雅黑'
MONO_FONT = 'Consolas'
INK = '262626'
MUTED = '595959'
NAVY = '1F3864'
ACCENT = '2E5C9A'
LIGHT = 'EAF1F8'
BORDER = 'C9D5E4'
ZEBRA = 'F7F9FC'
WHITE = 'FFFFFF'

METHOD_COLORS = {
    '独立复算': '1F4E79',
    '表内勾稽': '1F6F6B',
    '直接继承': '5A6B7B',
    '配置常量': '5B4B8A',
    '结构核验': '44546A',
    '身份核验': '44546A',
    '不核算': '767676',
    '待确认': '9C6500',
}
METHOD_LIGHT = {
    '独立复算': 'DCE7F2',
    '表内勾稽': 'DCEEEC',
    '直接继承': 'E6EBF0',
    '配置常量': 'E8E4F1',
    '结构核验': 'E2E7EE',
    '身份核验': 'E2E7EE',
    '不核算': 'ECECEC',
    '待确认': 'F5EBD8',
}
METHOD_TEXT = {
    '独立复算': '系统用负荷侧明细重算一遍，再和报表原值比较。',
    '表内勾稽': '用报表内部几列的关系反推本列，再和本列原值比较。',
    '直接继承': '没有独立来源，直接把报表原值当作核算值，结论记为一致。',
    '配置常量': '按本次任务配置的参考价直接填，不另做计算。',
    '结构核验': '检查序号是否连续唯一，不涉及金额。',
    '身份核验': '检查编码、名称、类型、月份能否对上。',
    '不核算': '按约定不核对，只展示原值，结论记一致。',
    '待确认': '规则已实现，但开关关闭或口径待定，按约定值出具并标注。',
}

COUNTS = {m: sum(1 for f in D.FIELDS if f['method'] == m) for m in D.METHODS}


# ---------------------------------------------------------------- docx helpers
def set_run(run, size=10, bold=False, color=INK, font=BODY_FONT, italic=False):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = RGBColor.from_string(color)
    run.font.name = font
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        rpr.insert(0, rfonts)
    rfonts.set(qn('w:ascii'), font)
    rfonts.set(qn('w:hAnsi'), font)
    rfonts.set(qn('w:eastAsia'), BODY_FONT)


def add_para(container, text='', size=10, bold=False, color=INK, align='justify',
             before=0, after=5, line=1.45, font=BODY_FONT, indent=None, keep_next=False):
    p = container.add_paragraph()
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    if align == 'justify':
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    elif align == 'center':
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == 'right':
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    elif align == 'left':
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if indent is not None:
        pf.left_indent = Cm(indent)
        pf.first_line_indent = Cm(-indent)
    pf.keep_with_next = keep_next
    if text:
        run = p.add_run(text)
        set_run(run, size=size, bold=bold, color=color, font=font)
    return p


def shade(cell, color):
    tcpr = cell._tc.get_or_add_tcPr()
    old = tcpr.find(qn('w:shd'))
    if old is not None:
        tcpr.remove(old)
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), color)
    tcpr.insert_element_before(shd, 'w:noWrap', 'w:tcMar', 'w:textDirection',
                               'w:tcFitText', 'w:vAlign', 'w:hideMark')


def cell_width(cell, width_cm):
    cell.width = Cm(width_cm)
    tcpr = cell._tc.get_or_add_tcPr()
    tcw = tcpr.find(qn('w:tcW'))
    if tcw is None:
        tcw = OxmlElement('w:tcW')
        tcpr.insert(0, tcw)
    tcw.set(qn('w:w'), str(int(width_cm * 567)))
    tcw.set(qn('w:type'), 'dxa')


def no_borders(table):
    tblpr = table._tbl.tblPr
    old = tblpr.find(qn('w:tblBorders'))
    if old is not None:
        tblpr.remove(old)
    borders = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'nil')
        borders.append(el)
    tblpr.insert_element_before(borders, 'w:shd', 'w:tblLayout', 'w:tblCellMar',
                                'w:tblLook', 'w:tblCaption', 'w:tblDescription')


def table_borders(table, color=BORDER, size='4', inside=True):
    tblpr = table._tbl.tblPr
    old = tblpr.find(qn('w:tblBorders'))
    if old is not None:
        tblpr.remove(old)
    borders = OxmlElement('w:tblBorders')
    edges = ['top', 'left', 'bottom', 'right']
    if inside:
        edges += ['insideH', 'insideV']
    for edge in edges:
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'single')
        el.set(qn('w:sz'), size)
        el.set(qn('w:space'), '0')
        el.set(qn('w:color'), color)
        borders.append(el)
    tblpr.insert_element_before(borders, 'w:shd', 'w:tblLayout', 'w:tblCellMar',
                                'w:tblLook', 'w:tblCaption', 'w:tblDescription')


def table_cell_margins(table, top=45, bottom=45, left=90, right=90):
    tblpr = table._tbl.tblPr
    old = tblpr.find(qn('w:tblCellMar'))
    if old is not None:
        tblpr.remove(old)
    mar = OxmlElement('w:tblCellMar')
    for name, value in (('top', top), ('left', left), ('bottom', bottom), ('right', right)):
        el = OxmlElement(f'w:{name}')
        el.set(qn('w:w'), str(value))
        el.set(qn('w:type'), 'dxa')
        mar.append(el)
    tblpr.insert_element_before(mar, 'w:tblLook', 'w:tblCaption', 'w:tblDescription')


def row_cant_split(row):
    trpr = row._tr.get_or_add_trPr()
    el = OxmlElement('w:cantSplit')
    trpr.append(el)


def row_header(row):
    trpr = row._tr.get_or_add_trPr()
    el = OxmlElement('w:tblHeader')
    trpr.append(el)


def bottom_border(paragraph, color=NAVY, size='8', space='4'):
    ppr = paragraph._p.get_or_add_pPr()
    old = ppr.find(qn('w:pBdr'))
    if old is not None:
        ppr.remove(old)
    pbdr = OxmlElement('w:pBdr')
    bottom = OxmlElement('w:bottom')
    bottom.set(qn('w:val'), 'single')
    bottom.set(qn('w:sz'), size)
    bottom.set(qn('w:space'), space)
    bottom.set(qn('w:color'), color)
    pbdr.append(bottom)
    ppr.insert_element_before(pbdr, 'w:shd', 'w:tabs', 'w:spacing', 'w:ind',
                              'w:contextualSpacing', 'w:jc', 'w:outlineLvl', 'w:rPr')


def add_field(paragraph, instr, size=8.5, color=MUTED):
    run = paragraph.add_run()
    set_run(run, size=size, color=color)
    begin = OxmlElement('w:fldChar')
    begin.set(qn('w:fldCharType'), 'begin')
    text = OxmlElement('w:instrText')
    text.set(qn('xml:space'), 'preserve')
    text.text = f' {instr} '
    separate = OxmlElement('w:fldChar')
    separate.set(qn('w:fldCharType'), 'separate')
    placeholder = OxmlElement('w:t')
    placeholder.text = '1'
    end = OxmlElement('w:fldChar')
    end.set(qn('w:fldCharType'), 'end')
    run._r.append(begin)
    run._r.append(text)
    run._r.append(separate)
    run._r.append(placeholder)
    run._r.append(end)


def h1(doc, text):
    p = doc.add_heading(text, level=1)
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(10)
    p.paragraph_format.keep_with_next = True
    bottom_border(p, color=NAVY, size='10', space='4')
    return p


def h2(doc, text):
    p = doc.add_heading(text, level=2)
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    return p


def h3(doc, text):
    p = doc.add_heading(text, level=3)
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    return p


def data_table(doc, widths, header, rows, size=8.8, header_size=8.6,
               zebra=True, center_cols=(), bold_first=False, keep_together=None):
    table = doc.add_table(rows=1 + len(rows), cols=len(widths))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table_borders(table)
    table_cell_margins(table)
    # header
    hdr = table.rows[0]
    row_header(hdr)
    row_cant_split(hdr)
    for i, text in enumerate(header):
        cell = hdr.cells[i]
        cell_width(cell, widths[i])
        shade(cell, NAVY)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = 1.1
        run = p.add_run(text)
        set_run(run, size=header_size, bold=True, color=WHITE)
    for r, values in enumerate(rows, start=1):
        row = table.rows[r]
        row_cant_split(row)
        for i, text in enumerate(values):
            cell = row.cells[i]
            cell_width(cell, widths[i])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
            if zebra and r % 2 == 0:
                shade(cell, ZEBRA)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.25
            if i in center_cols:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(str(text))
            set_run(run, size=size, bold=(bold_first and i == 0),
                    color=INK if not (bold_first and i == 0) else NAVY)
    if keep_together is None:
        keep_together = len(rows) <= 9
    if keep_together:
        for row in table.rows[:-1]:
            for cell in row.cells:
                for p in cell.paragraphs:
                    p.paragraph_format.keep_with_next = True
    return table


# ---------------------------------------------------------------- cover
def build_cover(doc):
    add_para(doc, '', after=0)
    add_para(doc, '', after=0)
    band = doc.add_table(rows=1, cols=1)
    band.alignment = WD_TABLE_ALIGNMENT.CENTER
    band.autofit = False
    cell = band.rows[0].cells[0]
    cell_width(cell, 16.6)
    band.rows[0].height = Cm(0.45)
    shade(cell, NAVY)
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    set_run(p.add_run(''), size=1)
    table_borders(band, color=NAVY, size='2', inside=False)

    add_para(doc, '结算复核 · 口径说明', size=10, color=ACCENT, after=18, before=28)
    p = add_para(doc, '最小颗粒度报表', size=27, bold=True, color=NAVY, after=4, line=1.2)
    p = add_para(doc, '72 个字段怎么算', size=34, bold=True, color=NAVY, after=10, line=1.2)
    add_para(doc, '取数位置 · 计算公式 · 三步算法 · 通俗解释', size=13, color=MUTED, after=16)
    rule = add_para(doc, '', after=18)
    bottom_border(rule, color=ACCENT, size='12', space='1')

    meta = [
        ('适用口径', '《颗粒度表计算规则_开发说明书_v2》S0–S6 阶段；2026-12-09 现行实现'),
        ('覆盖范围', '最小颗粒度报表 72 列（A–BT），117 个主体'),
        ('配套文件', '颗粒度表72字段计算速查表_2026-12.xlsx（可筛选、可排序）'),
        ('生成日期', '2026 年 12 月'),
    ]
    table = doc.add_table(rows=len(meta), cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    no_borders(table)
    table_cell_margins(table, 40, 40, 0, 60)
    for i, (k, v) in enumerate(meta):
        c0, c1 = table.rows[i].cells
        cell_width(c0, 3.4)
        cell_width(c1, 13.2)
        for c in (c0, c1):
            c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p0 = c0.paragraphs[0]
        p0.paragraph_format.space_after = Pt(0)
        p0.paragraph_format.line_spacing = 1.3
        set_run(p0.add_run(k), size=9.5, bold=True, color=ACCENT)
        p1 = c1.paragraphs[0]
        p1.paragraph_format.space_after = Pt(0)
        p1.paragraph_format.line_spacing = 1.3
        set_run(p1.add_run(v), size=9.5, color=MUTED)

    for _ in range(5):
        add_para(doc, '', after=0)
    note = add_para(doc, '本文件只解释算法，不参与计算；实际结论以系统运行为准。',
                    size=9, color=MUTED, align='left', after=0)
    bottom_border(note, color=BORDER, size='6', space='6')


# ---------------------------------------------------------------- reading guide
def build_reading_guide(doc):
    h1(doc, '使用说明')
    add_para(doc, '这份文档把最小颗粒度报表的 72 列逐列拆开，回答四个问题：这一列的数从哪里来、用什么公式算、'
                  '用日常话讲是什么意思、系统按哪三步核对。每一列配一张卡片，按报表列顺序 A→BT 排列，'
                  '可以拿着原表一列一列对照阅读。')
    add_para(doc, '文档只解释算法，不参与计算。实际核验时，系统仍按上传的两张表和本次配置的两个参考价运行；'
                  '文中的公式是口径表达，具体金额以本月数据计算为准。')

    h2(doc, '每个字段卡片怎么读')
    rows = [
        ('取数', '从哪张表、哪个页签、哪一列取，按什么键关联。', '先确认数据源对不对。'),
        ('公式', '可以直接照写的计算式，含 ROUND、IF、MAX 等。', '重点看分子、分母和取整位置。'),
        ('通俗解释', '用日常话说清这笔钱、这个比例到底是什么。', '给业务人员看的版本。'),
        ('三步', '第一步取数、第二步计算、第三步比对。', '对应系统里实际执行的校验步骤。'),
        ('边界', '空白、零、缺失、口径未定时怎么处理。', '判断“依据不足”的依据。'),
    ]
    data_table(doc, [2.4, 9.2, 5.0], ['卡片行', '写什么', '怎么用'], rows, size=9)

    h2(doc, '三种结论与差额')
    rows = [
        ('一致', '按本格精度舍入后，核算值等于报表原值。', '正常，无需处理。'),
        ('不一致', '两者不等。差额 = 报表原值 − 核算值；正数表示报表报高了，负数表示报低了。', '进入审批，由人工判断。'),
        ('依据不足', '缺数、零分母、身份或月份不成立，无法比较。', '不给硬结论，列明缺什么。'),
    ]
    data_table(doc, [3.0, 9.6, 4.0], ['结论', '含义', '什么时候出现'], rows, size=9)
    add_para(doc, '还有两种特殊处理：① 报表原格本身就是空白——按“本月无该项”处理，结论记一致，'
                  '不生成核算值和差额；② E 列“属性”——没有主体档案来源，按约定不核算，结论也记一致。'
                  '这两种都不进入审批。', size=9.2, before=5)

    h2(doc, '比较精度与取整')
    add_para(doc, '每个格按它在 Excel 里的显示格式确定小数位，再精确比较，不是全表统一容差。常见为：'
                  '金额 2 位、价格 3 位、电量 4 位、比例 8 位。中间过程仍按各字段规定的顺序取整'
                  '（例如 Q 先逐点保留 4 位电量、2 位价格、2 位金额），最后再按本格精度比对。')
    add_para(doc, '这样处理的原因：报表里看到的数就是按显示位数存的，若用后台更多位数去比，'
                  '会把“显示位数的正常四舍五入”误判成差异。')

    h2(doc, '按处理方式区分的八类字段')
    rows = []
    for m in D.METHODS:
        rows.append((m, METHOD_TEXT[m], COUNTS[m]))
    data_table(doc, [3.0, 11.6, 2.0], ['处理方式', '含义', '列数'], rows,
               size=8.8, center_cols=(2,), bold_first=True)

    h2(doc, '与早期说明书文字的四处差异')
    add_para(doc, '本文按 2026-12-09 的现行实现整理。早期说明书里有四处文字与现在的做法不同，读旧文档时容易误会，这里一次说清：',
             size=9.4, after=4)
    diffs = [
        ('① 继承列不再单列“无需复算”',
         'H、I、AI、环境权益 6 列、追退补 16 列共 25 列，直接把报表原值当作核算值，结论记“一致”，仍按一致/不一致/依据不足三态统计。'),
        ('② 原表空白格不核验',
         '报表本来就没有值的格，按“本月无该项”处理，结论记“一致”，不生成核算值和差额，也不进入审批。'),
        ('③ E 列“属性”不核算',
         '属性要主体档案才能核对，本系统没有档案来源，按约定不核算、记“一致”，只展示原表值。'),
        ('④ 三个购电均价的除数用抄表电量 H',
         'BR、BS、BT 都除以 H（抄表电量），不用日清电量 G；这是业务最终确认的口径。'),
    ]
    for lead, text in diffs:
        p = add_para(doc, '', after=3, indent=0.75)
        set_run(p.add_run(lead + '：'), size=9.2, bold=True, color=NAVY)
        set_run(p.add_run(text), size=9.2, color=INK)


# ---------------------------------------------------------------- overview
def build_overview(doc):
    h1(doc, '一、先看全局')
    add_para(doc, '先记住一个总数：72 列。真正需要系统拿负荷侧明细重算的只有 32 列；5 列用报表内部关系勾稽；'
                  '25 列没有独立来源、直接取原值；剩下 10 列是常量、身份检查和按约定不核对的列。')

    stat = doc.add_table(rows=1, cols=4)
    stat.alignment = WD_TABLE_ALIGNMENT.CENTER
    stat.autofit = False
    table_borders(stat)
    table_cell_margins(stat, 120, 100, 100, 100)
    stat.rows[0].height = Cm(4.6)
    row_cant_split(stat.rows[0])
    cards = [
        ('32', '独立复算', '用负荷侧明细重算后比对', 'EAF1F8'),
        ('5', '表内勾稽', '用报表内部列关系反推', 'E6F2F0'),
        ('25', '直接继承', '原值即核算值，结论一致', 'EDF0F4'),
        ('10', '其他', '常量 2 · 结构身份 5\n不核算 1 · 待确认 2', 'F6F0E4'),
    ]
    for i, (num, label, sub, fill) in enumerate(cards):
        cell = stat.rows[0].cells[i]
        cell_width(cell, 4.15)
        shade(cell, fill)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after = Pt(0)
        set_run(p.add_run(num), size=26, bold=True, color=NAVY)
        p2 = cell.add_paragraph()
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p2.paragraph_format.space_before = Pt(2)
        p2.paragraph_format.space_after = Pt(0)
        set_run(p2.add_run(label), size=10.5, bold=True, color=INK)
        for line in sub.split('\n'):
            p3 = cell.add_paragraph()
            p3.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p3.paragraph_format.space_before = Pt(2)
            p3.paragraph_format.space_after = Pt(0)
            p3.paragraph_format.line_spacing = 1.2
            set_run(p3.add_run(line), size=8.2, color=MUTED)

    add_para(doc, '所以读结果时不必平均用力：32 列独立复算是真正能发现差异的地方；25 列继承列的作用是保证口径完整、'
                  '方便追溯，它们不会产生“不一致”。', before=8)

    h2(doc, '钱是怎么一步步算出来的')
    steps = [
        ('①  按户汇总', '先按主体编码，把负荷侧约 17 万个时点明细汇总成“每户一行”的电量、电费和合约数据。'),
        ('②  先算全市场参数', '用全市场合计推导现货参考价、整体现货电费、整体合约电费、日前实时合约费用和调节资金。'),
        ('③  再算每户', '逐户算调整电量与调整电费、日前与实时电费、合约差价、机制电费。'),
        ('④  最后分摊回收', '三类回收先按户算，再全省汇总成“回收池”，按各户日清电量占比返还。'),
        ('⑤  汇总成购电费', '11 项费用合成购电费，再除以抄表电量，得到三种购电均价。'),
    ]
    for lead, text in steps:
        p = add_para(doc, '', after=4, indent=0.75)
        set_run(p.add_run(lead + '　'), size=9.6, bold=True, color=ACCENT)
        set_run(p.add_run(text), size=9.6, color=INK)


# ---------------------------------------------------------------- data sources
def build_sources(doc):
    doc.add_page_break()
    h1(doc, '二、数据从哪里来')
    add_para(doc, '系统只收两张表：一张是逐点的负荷侧明细，一张是最小颗粒度报表。不依赖规则月结表，'
                  '也不需要上传任何月结参数文件。')

    h2(doc, '两张上传表')
    rows = [
        ('负荷侧基础数据导出', '逐点明细，48 点/日 × 31 天，约 17.26 万行。', '算电量、电费、合约的主数据。'),
        ('最小颗粒度报表', '117 个主体、72 列，日清电量调整后版本。', '提供身份、H/I 两个电量、25 个继承列，同时是逐列核对的基准。'),
    ]
    data_table(doc, [4.2, 8.4, 4.0], ['表', '是什么', '在本文中的角色'], rows, size=9, bold_first=True)
    add_para(doc, '两张表靠 B 列“主体编码”关联。负荷侧 A 列也有名称，但名称存在全角半角、中英文括号差异，'
                  '不能用来关联；用名称会静默掉户而且不报错。', size=9.2, before=4)

    h2(doc, '负荷侧「汇总」里最常用的 16 列')
    rows = [
        ('B', '主体编码', '与报表 B 列关联，找户、取名称和类型。'),
        ('G', '年度合约电量', 'V 中长期合约电量、AA 年度净合约、W 合约差价。'),
        ('J', '月度合约电量', 'V 中长期合约电量、W 合约差价。'),
        ('AC', '日滚买入电量', 'R 买入量、S 买入均价、V、W。'),
        ('AE', '日滚买入电费', 'S 买入均价、W 合约电费。'),
        ('AF', '日滚卖出电量', 'T 卖出量、U 卖出均价、V、W。'),
        ('AH', '日滚卖出电费', 'U 卖出均价、W 合约电费。'),
        ('AI', '省内绿电电量', 'AT 省内绿电、V、Y、W。'),
        ('AL', '(年度)省间绿电电量', 'AA 年度净合约、AQ 省间绿电、V、W。'),
        ('AO', '(月度)省间绿电电量', 'AQ 省间绿电、V、W。'),
        ('Y', '日前电量', 'N 日前电量、P、Q 偏差电费、AM。'),
        ('Z', '日前电价', 'Q 实时电费、W 合约差价、AM。'),
        ('AA', '实时电量', 'K 调整电费、M 现货价、AD/AE、Q、AM。'),
        ('AB', '实时电价', 'K 调整电费、Q 实时电费、AM。'),
        ('AR', '日前市场（电费）', 'M 现货价、O 日前电费、AD 整体现货、AF。'),
        ('AS', '实时市场（电费）', 'M 现货价、AD 整体现货、AF 日前实时合约费用。'),
    ]
    data_table(doc, [1.5, 6.1, 9.0], ['列', '名称', '用在哪'], rows,
               size=8.6, center_cols=(0,), bold_first=True)
    add_para(doc, '另有 5 个合约电费列只在 W“合约差价电费”里用到：I 年度合约电费、L 月度合约电费、'
                  'AK 省内绿电电费、AN 年度省间绿电电费、AQ 月度省间绿电电费。', size=8.8, before=4)

    h2(doc, '最小颗粒度报表的四个角色')
    items = [
        ('提供身份', '主体编码、名称、类型、结算月份，用于 A–F 列的身份检查。'),
        ('提供两个关键电量', 'H 抄表电量（月度计量）、I 日清电量（调整后）。这两个数不重算，但后面很多字段拿它们做分子或分母。'),
        ('提供 25 个继承列', '环境权益 6 列、追退补 16 列、机制电量 AI，加上 H、I 本身，共 25 列直接取原值。'),
        ('作为核对基准', '72 列原值逐格与核算值比较，差额 = 原值 − 核算值。'),
    ]
    for lead, text in items:
        p = add_para(doc, '', after=3, indent=0.75)
        set_run(p.add_run('· ' + lead + '：'), size=9.4, bold=True, color=ACCENT)
        set_run(p.add_run(text), size=9.4, color=INK)

    h2(doc, '界面上只填两个参数')
    rows = [
        ('年度参考价', '344.845 元/MWh', '整体合约电费加权；年度价差的减数。'),
        ('月度参考价', '397.575 元/MWh', '整体合约电费加权；超额价差、年度价差的减数；常量 X、AC 直接取它。'),
    ]
    data_table(doc, [3.4, 4.2, 9.0], ['参数', '默认值', '用在哪'], rows, size=9, bold_first=True)
    add_para(doc, '两个参数在新建任务时填写，可以改，随任务快照保存；历史任务用当时的快照解释，不随参数调整而变。',
             size=9, before=3)

    h2(doc, '写死在代码里的八个规则常量')
    rows = [
        ('K1', '限价系数', '1', '量价复算时的价格缩放。'),
        ('K2', '日前实时回收上下限', '1.1 / 0.9', 'AM 判定：日前电量偏离实时电量超过 10% 才收。'),
        ('K3', '日前实时回收倍数', '1.05', 'AM 的惩罚倍数。'),
        ('K4', '超额获利回收上下限', '1.1 / 0.9', 'AK 判定：签约超过 110% 的部分回收。'),
        ('K5', '超额获利回收倍数', '1.05', 'AK 的惩罚倍数。'),
        ('K6', '年度回收下限', '0.6', 'AO 判定：年度签约低于 60% 的部分回收。'),
        ('K7', '年度回收倍数', '1.05', 'AO 的惩罚倍数。'),
        ('K8', '零售结构', '0.6 / 0.3 / 0.1', '整体合约电费按 60% 年度、30% 月度加权；现货按 10%。'),
    ]
    data_table(doc, [1.3, 4.7, 3.2, 7.4], ['代号', '常量', '取值', '用途'], rows,
               size=8.8, center_cols=(0, 2), bold_first=True)

    h2(doc, 'S0 阶段自算的八个参数')
    rows = [
        ('A1 全市场实时电量', 'Σ负荷侧 AA', 'M、AD、AE 的分母或乘数。'),
        ('A2 现货参考价（全精度）', '(ΣAR + ΣAS) ÷ ΣAA', 'AD 整体现货电费、AK 的超额价差。'),
        ('A3 现货参考价（展示值）', 'ROUND(A2, 3)', '写入 M 列。'),
        ('A4 超额价差', 'ROUND(A3 − 月度参考价, 2)', 'AK 回收单价。'),
        ('A5 年度价差', '年度参考价 − 月度参考价', 'AO 回收单价。'),
        ('A6 整体现货电费', 'ΣAA × A2 × 10%', 'AD、AG。'),
        ('A7 整体合约电费', 'ΣAA × (0.6×年度 + 0.3×月度)', 'AE、AG。'),
        ('A8 调节资金', 'A6 + A7 − (ΣAR + ΣAS + ΣW)', 'AG、AJ。'),
    ]
    data_table(doc, [4.4, 7.4, 4.8], ['参数', '怎么算', '用在哪'], rows, size=8.8, bold_first=True)


# ---------------------------------------------------------------- flow
def build_flow(doc):
    doc.add_page_break()
    h1(doc, '三、计算顺序与五条纪律')
    add_para(doc, '字段不是随便挑着算的，必须按 S0→S6 的顺序：先有全市场参数，才有每户的电费；'
                  '先有每户的回收，才有全省的返还池；最后才能汇总购电费。')

    rows = [
        ('S0', '自算参数', '先汇总全市场日前/实时电费与实时电量，推导现货价和三笔大账。', 'M、AD、AE、AF、AG、X、AC', '负荷侧全市场'),
        ('S1', '逐点聚合', '按主体编码把明细汇总成每户一行。', 'N、O、Q、R、S、T、U、V、Y、AA、AQ、AT', 'S0'),
        ('S2', '基准电量', '取报表 H/I，算调整电量、偏差电量、总结算电量。', 'H、I、J、P、G', '表 B + S1'),
        ('S3', '比例与份额', '用日清电量作分母，算三种比例。', 'Z、AB、AH', 'S2'),
        ('S4', '单户电费', '调整电费、合约差价、机制电费。', 'K、W、AJ', 'S1–S3、S0'),
        ('S5', '回收与返还', '先按户算回收，全省汇总成池，再按 AH 返还。', 'AK、AM、AO、AL、AN、AP', 'S3、S4'),
        ('S6', '汇总与校验', '11 项合成购电费，再算三种均价。', 'BO、BR、BP、BQ、BS、BT', 'S4、S5'),
    ]
    data_table(doc, [1.4, 3.2, 6.6, 3.8, 1.6], ['阶段', '做什么', '具体操作', '主要产出', '依赖'], rows,
               size=8.4, center_cols=(0, 4), bold_first=True, keep_together=False)
    add_para(doc, '顺序不能颠倒：W 要用 S1 的逐点合约汇总；AJ 要用 S3 的返还比例；AL/AN/AP 又要等全省 AK/AM/AO 算完。',
             size=9, before=4)

    h2(doc, '五条不能写错的口径')
    rules = [
        ('① 只认主体编码', '两张表用 B 列编码精确关联，不用名称。名称有全角半角、中英文括号差异，用名称关联会静默掉户。'),
        ('② 现货价分母用实时电量', 'M 的分母是 Σ实时电量，不是 Σ日清电量。用错会让现货价偏 0.02 元，再传导到超额价差和 AK。'),
        ('③ 展示值与计算值分开', 'M 显示 3 位；AD 必须用全精度，否则会差几百元并传导到调节资金。'),
        ('④ 该逐点的必须逐点', 'Q、W、AM 依赖每个时点的量价和价差方向，先汇总会丢信息。'),
        ('⑤ 返还是全省池按份额摊', 'AL/AN/AP 的分子是全省合计；“自己返自己”是历史误称。'),
    ]
    for lead, text in rules:
        p = add_para(doc, '', after=4, indent=0.8)
        set_run(p.add_run(lead + '：'), size=9.6, bold=True, color=NAVY)
        set_run(p.add_run(text), size=9.6, color=INK)


# ---------------------------------------------------------------- field cards
def field_card(doc, f):
    width_name, width_badge = 11.4, 5.2
    table = doc.add_table(rows=6, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table_borders(table)
    table_cell_margins(table, 32, 36, 95, 95)
    color = METHOD_COLORS[f['method']]

    # header row
    hdr = table.rows[0]
    row_cant_split(hdr)
    c0, c1 = hdr.cells
    cell_width(c0, width_name)
    cell_width(c1, width_badge)
    for c in (c0, c1):
        shade(c, color)
        c.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    p0 = c0.paragraphs[0]
    p0.paragraph_format.space_before = Pt(2)
    p0.paragraph_format.space_after = Pt(2)
    p0.paragraph_format.keep_with_next = True
    p0.alignment = WD_ALIGN_PARAGRAPH.LEFT
    set_run(p0.add_run(f"{f['col']}　{f['name']}"), size=11, bold=True, color=WHITE)
    p1 = c1.paragraphs[0]
    p1.paragraph_format.space_before = Pt(2)
    p1.paragraph_format.space_after = Pt(2)
    p1.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    stage = f['stage'] if f['stage'].startswith('S') else None
    if f['method'] in ('结构核验', '身份核验', '不核算') or f['stage'] == '输入':
        badge = f['method']
    else:
        badge = f"{stage} · {f['method']}"
    if f['unit']:
        badge += f" · {f['unit']}"
    set_run(p1.add_run(badge), size=8, color='D6E4F5')

    rows = [
        ('取数', f['source'], 9.0, INK, BODY_FONT, 1.2),
        ('公式', f['formula'], 8.9, '1F3864', BODY_FONT, 1.2),
        ('通俗解释', f['plain'], 9.4, INK, BODY_FONT, 1.3),
        ('三步', f['steps'], 8.7, INK, BODY_FONT, 1.22),
        ('边界', f['boundary'], 8.6, MUTED, BODY_FONT, 1.22),
    ]
    for idx, (label, content, size, text_color, font, line) in enumerate(rows, start=1):
        row = table.rows[idx]
        row_cant_split(row)
        lab, val = row.cells
        cell_width(lab, 2.3)
        cell_width(val, 14.3)
        shade(lab, LIGHT)
        if label == '公式':
            shade(val, 'F6F8FB')
        lab.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        val.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        lp = lab.paragraphs[0]
        lp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        lp.paragraph_format.space_after = Pt(0)
        set_run(lp.add_run(label), size=8.4, bold=True, color=NAVY)
        if label == '三步':
            first = True
            for i, step in enumerate(content):
                vp = val.paragraphs[0] if first else val.add_paragraph()
                first = False
                vp.paragraph_format.space_before = Pt(0)
                vp.paragraph_format.space_after = Pt(0)
                vp.paragraph_format.line_spacing = line
                vp.alignment = WD_ALIGN_PARAGRAPH.LEFT
                set_run(vp.add_run(f'第{"一二三"[i]}步　'), size=size, bold=True, color=color)
                set_run(vp.add_run(step), size=size, color=text_color, font=font)
        else:
            vp = val.paragraphs[0]
            vp.paragraph_format.space_before = Pt(0)
            vp.paragraph_format.space_after = Pt(0)
            vp.paragraph_format.line_spacing = line
            vp.alignment = WD_ALIGN_PARAGRAPH.LEFT
            set_run(vp.add_run(content), size=size, color=text_color, font=font)

    # 一张卡片尽量不跨页：除最后一行外，所有段落与下一行保持在一起。
    for row in table.rows[:-1]:
        for cell in row.cells:
            for p in cell.paragraphs:
                p.paragraph_format.keep_with_next = True

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(2)
    spacer.paragraph_format.line_spacing = 0.4
    set_run(spacer.add_run(''), size=2)


def build_fields(doc):
    h1(doc, '四、逐字段说明')
    add_para(doc, '下面按报表列顺序 A→BT 逐列说明。卡片右上角标了计算阶段、处理方式和单位；列名沿用报表表头原文，'
                  '包括“自己返自己”这类历史叫法，口径以卡片里的公式和解释为准。同一字段如果既出现在报表又在负荷侧，'
                  '文中会写明是哪张表的哪一列。')

    for group in D.GROUPS:
        h2(doc, f"4.{group['code']}　{group['title']}")
        add_para(doc, group['intro'], size=9.6, after=6)
        for f in D.FIELDS:
            if f['col'] in group['cols']:
                field_card(doc, f)


# ---------------------------------------------------------------- appendix
def build_appendix(doc):
    doc.add_page_break()
    h1(doc, '附录 A｜按处理方式速查')
    add_para(doc, '同一处理方式的字段排在一起，方便快速定位“哪些是重算的、哪些是继承的”。')
    for method in D.METHODS:
        cols = [f for f in D.FIELDS if f['method'] == method]
        if not cols:
            continue
        p = add_para(doc, '', after=6, indent=0.0)
        set_run(p.add_run(f'{method}（{len(cols)} 列）　'), size=9.6, bold=True, color=METHOD_COLORS[method])
        text = '、'.join(f"{f['col']} {f['name']}" for f in cols)
        set_run(p.add_run(text), size=8.8, color=INK)

    doc.add_page_break()
    h1(doc, '附录 B｜术语表')
    rows = [
        ('日清电量（I）', '每天按日清口径结算的电量，月底累加。报表 I 列，是签约比例和返还比例的分母。'),
        ('抄表电量（H）', '营销计量抄见的实际用电量。报表 H 列，是购电均价的分母。'),
        ('调整电量（J）', '抄表电量减日清电量的差额，用来把两种口径对齐。'),
        ('日前市场', '提前一天申报、按日前价结算的市场。负荷侧 Y 电量、Z 价格、AR 电费。'),
        ('实时市场', '当天按实际偏差和实时价结算的市场。负荷侧 AA 电量、AB 价格、AS 电费。'),
        ('滚撮（日滚）', '当天买入或卖出的合约交易。负荷侧 AC 买入电量、AF 卖出电量。'),
        ('现货参考价（M）', '(全市场日前电费 + 实时电费) ÷ 全市场实时电量，展示 3 位，计算用全精度。'),
        ('超额价差', '现货参考价（3 位）减月度参考价，保留 2 位；AK 的回收单价。'),
        ('年度价差', '年度参考价减月度参考价，本月为负值；AO 的回收单价。'),
        ('签约比例（Z/AB）', '净合约电量 ÷ 日清电量；年度比例的分母同样是日清电量。'),
        ('返还比例（AH）', '本户日清电量 ÷ 全市场日清电量；所有主体合计为 1。'),
        ('回收池', '全省同类回收费用先汇总成一个池子，再按 AH 分给各户。'),
        ('调节资金（AG）', '整体现货电费 + 整体合约电费 − 日前实时合约费用，是平衡项。'),
        ('三取小', '环境权益电量在合同量、发电分配量、用户用电量三者中取最小值。'),
        ('追退补', '以前月份少计或多计的电量、电费，在本月补上或扣回。'),
        ('表内勾稽', '不依赖外部明细，只用报表内部几列的关系反推本列，再与本列原值比较。'),
    ]
    data_table(doc, [4.4, 12.2], ['术语', '通俗解释'], rows, size=8.8, bold_first=True)


# ---------------------------------------------------------------- document
def build_docx():
    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2.2)
    section.right_margin = Cm(2.2)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(1.8)
    section.header_distance = Cm(1.0)
    section.footer_distance = Cm(1.0)
    section.different_first_page_header_footer = True

    # base styles
    normal = doc.styles['Normal']
    normal.font.name = BODY_FONT
    normal.font.size = Pt(10)
    normal.font.color.rgb = RGBColor.from_string(INK)
    normal.element.get_or_add_rPr()
    rfonts = normal.element.rPr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        normal.element.rPr.insert(0, rfonts)
    rfonts.set(qn('w:ascii'), BODY_FONT)
    rfonts.set(qn('w:hAnsi'), BODY_FONT)
    rfonts.set(qn('w:eastAsia'), BODY_FONT)
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.space_after = Pt(4)

    for name, size, color, before, after in (
            ('Heading 1', 18, NAVY, 8, 10),
            ('Heading 2', 13.5, ACCENT, 14, 6),
            ('Heading 3', 11.5, NAVY, 8, 3)):
        style = doc.styles[name]
        style.font.name = BODY_FONT
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(color)
        rpr = style.element.get_or_add_rPr()
        rf = rpr.find(qn('w:rFonts'))
        if rf is None:
            rf = OxmlElement('w:rFonts')
            rpr.insert(0, rf)
        rf.set(qn('w:ascii'), BODY_FONT)
        rf.set(qn('w:hAnsi'), BODY_FONT)
        rf.set(qn('w:eastAsia'), BODY_FONT)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True

    # header / footer
    header = section.header
    hp = header.paragraphs[0]
    hp.paragraph_format.space_after = Pt(2)
    set_run(hp.add_run('最小颗粒度报表 · 72 字段计算说明'), size=8.5, color=MUTED)
    bottom_border(hp, color=BORDER, size='4', space='2')

    footer = section.footer
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_run(fp.add_run('第 '), size=8.5, color=MUTED)
    add_field(fp, 'PAGE')
    set_run(fp.add_run(' 页 / 共 '), size=8.5, color=MUTED)
    add_field(fp, 'NUMPAGES')
    set_run(fp.add_run(' 页'), size=8.5, color=MUTED)

    props = doc.core_properties
    props.title = '最小颗粒度报表 72 个字段怎么算'
    props.subject = '字段取数、计算公式、三步算法与通俗解释'
    props.author = '结算复核项目'
    props.comments = '依据开发说明书 v2（S0–S6）与 2026-12-09 现行实现整理'

    build_cover(doc)
    doc.add_page_break()
    build_reading_guide(doc)
    build_overview(doc)
    build_sources(doc)
    build_flow(doc)
    build_fields(doc)
    build_appendix(doc)

    doc.save(str(OUT_DOCX))
    return OUT_DOCX


# ---------------------------------------------------------------- xlsx
def build_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = '字段速查'

    headers = ['列', '字段名', '单位', '阶段', '处理方式', '取数位置', '计算公式',
               '通俗解释', '第一步', '第二步', '第三步', '边界与空值']
    widths = [5, 30, 9, 14, 10, 42, 60, 62, 36, 36, 36, 36]

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    t = ws.cell(row=1, column=1, value='颗粒度表 72 字段计算速查表（2026-12）')
    t.font = Font(name='微软雅黑', size=16, bold=True, color='1F3864')
    t.alignment = Alignment(vertical='center')
    ws.row_dimensions[1].height = 30

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
    sub = ws.cell(row=2, column=1,
                  value='每行一个字段：从哪取数、怎么算、通俗解释、三步核对、边界处理。'
                        '与《颗粒度表72字段计算说明_2026-12.docx》配套使用。')
    sub.font = Font(name='微软雅黑', size=9, color='595959')
    sub.alignment = Alignment(vertical='center')
    ws.row_dimensions[2].height = 22

    header_row = 3
    thin = Side(style='thin', color='C9D5E4')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for i, (name, width) in enumerate(zip(headers, widths), start=1):
        c = ws.cell(row=header_row, column=i, value=name)
        c.font = Font(name='微软雅黑', size=9.5, bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1F3864')
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        c.border = border
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.row_dimensions[header_row].height = 30

    def visual_len(text):
        return sum(2 if ord(ch) > 127 else 1 for ch in str(text))

    for r, f in enumerate(D.FIELDS, start=header_row + 1):
        values = [f['col'], f['name'], f['unit'], D.STAGE_TITLES[f['stage']], f['method'],
                  f['source'], f['formula'], f['plain'], f['steps'][0], f['steps'][1],
                  f['steps'][2], f['boundary']]
        for c, value in enumerate(values, start=1):
            cell = ws.cell(row=r, column=c, value=value)
            cell.font = Font(name='Consolas' if c == 7 else '微软雅黑', size=9,
                             bold=(c in (1, 5)),
                             color='1F3864' if c == 1 else '262626')
            cell.alignment = Alignment(horizontal='center' if c in (1, 3) else 'left',
                                       vertical='top', wrap_text=True)
            cell.border = border
        method_cell = ws.cell(row=r, column=5)
        method_cell.fill = PatternFill('solid', fgColor=METHOD_LIGHT[f['method']])
        method_cell.font = Font(name='微软雅黑', size=9, bold=True,
                                color=METHOD_COLORS[f['method']])
        lines = 1
        for i, value in enumerate(values):
            cap = max(8, int(widths[i] * 0.82))
            lines = max(lines, math.ceil(visual_len(value) / cap))
        ws.row_dimensions[r].height = min(240, max(34, lines * 17 + 10))

    last = header_row + len(D.FIELDS)
    ws.auto_filter.ref = f'A{header_row}:L{last}'
    ws.freeze_panes = f'C{header_row + 1}'
    ws.sheet_view.zoomScale = 90
    ws.print_title_rows = f'{header_row}:{header_row}'
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    # ---------- 阅读说明 ----------
    info = wb.create_sheet('阅读说明')
    info.sheet_view.showGridLines = False
    info.column_dimensions['A'].width = 3
    info.column_dimensions['B'].width = 22
    info.column_dimensions['C'].width = 88

    def title(row, text, size=15):
        c = info.cell(row=row, column=2, value=text)
        c.font = Font(name='微软雅黑', size=size, bold=True, color='1F3864')
        return row + 1

    def para(row, text, size=9.5, color='262626', bold=False):
        info.merge_cells(start_row=row, start_column=2, end_row=row, end_column=3)
        c = info.cell(row=row, column=2, value=text)
        c.font = Font(name='微软雅黑', size=size, bold=bold, color=color)
        c.alignment = Alignment(wrap_text=True, vertical='top')
        info.row_dimensions[row].height = max(18, math.ceil(visual_len(text) / 95) * 15 + 6)
        return row + 1

    row = 1
    row = title(row, '阅读说明')
    row = para(row, '本表与 Word 说明逐字段对应。每行一个字段，可按“处理方式”“阶段”筛选，也可按列名排序。')
    row += 1
    row = title(row, '一、八种处理方式', 12)
    method_header = ['处理方式', '含义', '结论怎么出', '列数']
    info.merge_cells(start_row=row, start_column=2, end_row=row, end_column=2)
    for i, text in enumerate(['处理方式', '含义与结论']):
        c = info.cell(row=row, column=2 + i, value=text)
        c.font = Font(name='微软雅黑', size=9.5, bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1F3864')
        c.alignment = Alignment(horizontal='center', vertical='center')
    info.row_dimensions[row].height = 22
    row += 1
    for m in D.METHODS:
        c = info.cell(row=row, column=2, value=m)
        c.font = Font(name='微软雅黑', size=9.5, bold=True, color=METHOD_COLORS[m])
        c.fill = PatternFill('solid', fgColor=METHOD_LIGHT[m])
        c.alignment = Alignment(horizontal='center', vertical='center')
        c.border = border
        c2 = info.cell(row=row, column=3,
                       value=f'{METHOD_TEXT[m]}共 {COUNTS[m]} 列。')
        c2.font = Font(name='微软雅黑', size=9.5, color='262626')
        c2.alignment = Alignment(wrap_text=True, vertical='center')
        c2.border = border
        info.row_dimensions[row].height = 30
        row += 1

    row += 1
    row = title(row, '二、三种结论与差额', 12)
    conclusions = [
        ('一致', '按本格精度舍入后，核算值等于报表原值。', '正常，无需处理。'),
        ('不一致', '两者不等。差额 = 报表原值 − 核算值；正数表示报表报高，负数表示报低。', '进入审批。'),
        ('依据不足', '缺数、零分母、身份或月份不成立，无法比较。', '不给硬结论，列明缺什么。'),
    ]
    for name, meaning, action in conclusions:
        c = info.cell(row=row, column=2, value=name)
        c.font = Font(name='微软雅黑', size=9.5, bold=True, color='1F3864')
        c.alignment = Alignment(horizontal='center', vertical='center')
        c.border = border
        c2 = info.cell(row=row, column=3, value=f'{meaning}{action}')
        c2.font = Font(name='微软雅黑', size=9.5, color='262626')
        c2.alignment = Alignment(wrap_text=True, vertical='center')
        c2.border = border
        info.row_dimensions[row].height = 30
        row += 1
    row = para(row, '特殊处理：报表原格空白 → 按“本月无该项”记一致，不生成核算值与差额；'
                    'E 列属性 → 无档案来源，按约定不核算，记一致。两者都不进入审批。', 9, '595959')
    row += 1
    row = title(row, '三、精度与取整', 12)
    row = para(row, '每个格按它在 Excel 里的显示格式确定小数位后精确比较，不是全表统一容差。'
                    '常见为：金额 2 位、价格 3 位、电量 4 位、比例 8 位。中间过程按各字段规定顺序取整，'
                    '最后再按本格精度比对。')
    row += 1
    row = title(row, '四、计算顺序', 12)
    stages = [
        ('S0 自算参数', '全市场汇总，推导现货价、整体现货/合约电费、调节资金。'),
        ('S1 逐点聚合', '按主体编码把负荷侧明细汇总成每户一行。'),
        ('S2 基准电量', 'H、I 继承；调整电量、偏差电量、总结算电量。'),
        ('S3 比例与份额', '签约比例 Z/AB、返还比例 AH。'),
        ('S4 单户电费', '调整电费 K、合约差价 W、机制电费 AJ。'),
        ('S5 回收与返还', 'AK/AM/AO 按户算，AL/AN/AP 全省池分摊。'),
        ('S6 汇总与校验', '购电费 BO 与三种均价。'),
    ]
    for name, text in stages:
        c = info.cell(row=row, column=2, value=name)
        c.font = Font(name='微软雅黑', size=9.5, bold=True, color='2E5C9A')
        c.alignment = Alignment(horizontal='left', vertical='center')
        c2 = info.cell(row=row, column=3, value=text)
        c2.font = Font(name='微软雅黑', size=9.5, color='262626')
        c2.alignment = Alignment(wrap_text=True, vertical='center')
        info.row_dimensions[row].height = 24
        row += 1

    # ---------- 计算流程 ----------
    flow = wb.create_sheet('计算流程')
    flow.sheet_view.showGridLines = False
    widths_f = [9, 26, 48, 26, 16]
    for i, w in enumerate(widths_f, start=1):
        flow.column_dimensions[get_column_letter(i)].width = w
    flow.merge_cells('A1:E1')
    c = flow.cell(row=1, column=1, value='计算顺序：S0 → S6')
    c.font = Font(name='微软雅黑', size=15, bold=True, color='1F3864')
    flow.row_dimensions[1].height = 30
    flow.merge_cells('A2:E2')
    c = flow.cell(row=2, column=1, value='先参数、再逐户、再回收、最后汇总；顺序不能颠倒。')
    c.font = Font(name='微软雅黑', size=9.5, color='595959')
    flow.row_dimensions[2].height = 20

    flow_headers = ['阶段', '做什么', '具体操作', '主要产出', '依赖']
    for i, text in enumerate(flow_headers, start=1):
        c = flow.cell(row=3, column=i, value=text)
        c.font = Font(name='微软雅黑', size=9.5, bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1F3864')
        c.alignment = Alignment(horizontal='center', vertical='center')
        c.border = border
    flow.row_dimensions[3].height = 24
    flow_rows = [
        ('S0', '自算参数', '汇总全市场日前/实时电费与实时电量，推导现货价和三笔大账。', 'M、AD、AE、AF、AG、X、AC', '负荷侧全市场'),
        ('S1', '逐点聚合', '按主体编码把明细汇总成每户一行。', 'N、O、Q、R、S、T、U、V、Y、AA、AQ、AT', 'S0'),
        ('S2', '基准电量', '取报表 H/I，算调整电量、偏差电量、总结算电量。', 'H、I、J、P、G', '表 B + S1'),
        ('S3', '比例与份额', '用日清电量作分母，算三种比例。', 'Z、AB、AH', 'S2'),
        ('S4', '单户电费', '调整电费、合约差价、机制电费。', 'K、W、AJ', 'S1–S3、S0'),
        ('S5', '回收与返还', '先按户算回收，全省汇总成池，再按 AH 返还。', 'AK、AM、AO、AL、AN、AP', 'S3、S4'),
        ('S6', '汇总与校验', '11 项合成购电费，再算三种均价。', 'BO、BR、BP、BQ、BS、BT', 'S4、S5'),
    ]
    for r, values in enumerate(flow_rows, start=4):
        for i, value in enumerate(values, start=1):
            c = flow.cell(row=r, column=i, value=value)
            c.font = Font(name='微软雅黑', size=9, bold=(i == 1), color='262626')
            c.alignment = Alignment(horizontal='center' if i in (1, 5) else 'left',
                                    vertical='center', wrap_text=True)
            c.border = border
        flow.row_dimensions[r].height = 42

    row = 12
    flow.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    c = flow.cell(row=row, column=1, value='五条不能写错的口径')
    c.font = Font(name='微软雅黑', size=12, bold=True, color='1F3864')
    flow.row_dimensions[row].height = 24
    notes = [
        ('① 只认主体编码', '两张表用 B 列编码精确关联，不用名称。名称有全角半角、括号差异，用名称会静默掉户。'),
        ('② 现货价分母用实时电量', 'M 的分母是 Σ实时电量，不是 Σ日清电量。'),
        ('③ 展示值与计算值分开', 'M 显示 3 位；AD 用全精度，否则会差几百元并传导到调节资金。'),
        ('④ 该逐点的必须逐点', 'Q、W、AM 依赖每个时点的量价和价差方向，先汇总会丢信息。'),
        ('⑤ 返还是全省池按份额摊', 'AL/AN/AP 分子是全省合计，不是本户金额；“自己返自己”是历史误称。'),
    ]
    row += 1
    for lead, text in notes:
        flow.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        c = flow.cell(row=row, column=1, value=f'{lead}：{text}')
        c.font = Font(name='微软雅黑', size=9.5, color='262626')
        c.alignment = Alignment(wrap_text=True, vertical='center')
        flow.row_dimensions[row].height = 24
        row += 1

    wb.properties.title = '颗粒度表 72 字段计算速查表'
    wb.properties.subject = '字段取数、公式、三步算法与边界'
    wb.properties.creator = '结算复核项目'
    wb.save(str(OUT_XLSX))
    return OUT_XLSX


if __name__ == '__main__':
    # 字段名与规则目录逐一核对，避免文档与表头不一致。
    catalog = json.loads((ROOT / 'app' / 'rules' / 'catalog.json').read_text('utf-8'))
    names = {r['column']: r['name'] for r in catalog['rules']}
    for f in D.FIELDS:
        assert names[f['col']] == f['name'], (f['col'], f['name'], names[f['col']])

    docx_path = build_docx()
    xlsx_path = build_xlsx()
    print('DOCX', docx_path, docx_path.stat().st_size)
    print('XLSX', xlsx_path, xlsx_path.stat().st_size)
    print('counts', COUNTS)

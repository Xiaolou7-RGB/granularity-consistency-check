"""Build the final-scope Word report from the business workbook 不一致字段_最终正确算法.xlsx."""
import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

DATA = json.loads(Path('_inconsistent_final.json').read_text(encoding='utf-8'))
OUT = Path('不一致字段计算算法说明_2026-10_最终口径.docx')
NAVY = RGBColor(0x1F, 0x38, 0x64)
GREY = RGBColor(0x59, 0x59, 0x59)
RED = RGBColor(0xB4, 0x1E, 0x1E)
GREEN = RGBColor(0x1E, 0x6B, 0x3A)
HEADER_FILL = '1F4E79'
ZEBRA = 'F2F5FA'
BORDER = 'BFC8D6'

# 业务提供的《不一致字段_最终正确算法》10 个字段；其余 8 个字段两边算法一致。
FINAL = {
    'K': dict(
        status='已定 · 实现已一致',
        formula='K = ROUND((H − I) × 实时全电量均价, 2)；实时全电量均价 = Σ(实时电量 × 实时电价) ÷ Σ实时电量（逐户计算，本月 449~483 元/MWh）',
        code='K = round((H - I) * safe_div(sum(qty_rt * price_rt), sum(qty_rt)), 2)',
        basis='117 户实测：82 户零误差，35 户仅差 1.27 元（纯分位取整）。',
        old='原写 K = (H − I) × (Q ÷ I0)。Q 是实时偏差电费（本月 −811 万），除出来均价 −0.26 元/MWh，113 户不符。',
        base='−2,063,163.87',
        action='现行实现已按本口径（本户实时加权价）。本任务 38 笔差异为分位取整尾差，无需改实现。',
        steps=[('第一步', '取本行 H（抄表电量）、I（日清电量），并按本户逐点汇总实时电量与实时电费。'),
               ('第二步', '实时全电量均价 = Σ(实时电量×实时电价) ÷ Σ实时电量；K = ROUND((H−I) × 均价, 2)。'),
               ('第三步', '与本行 K 原值比较，差额 = 原值 − 核算值。')]),
    'O': dict(
        status='已定 · 需改实现',
        formula='O = Σ(负荷侧.日前电费)　源列本身就是逐点「量×价」的乘积，直接加总，不再做任何舍入',
        code='O = sum(load.fee_da)   # 不做 ROUND',
        basis='117/117 零误差；Σ = 14,547,093,950.12，与报表 O 列完全一致。',
        old='若按 Σ ROUND(ROUND(量,4) × ROUND(价,2), 2) 逐点舍入再合计，会凭空造出 115 笔「原值偏低」差异（本任务正是 115 笔）。',
        base='14,547,093,950.12',
        action='现行实现为逐点舍入，需改为直接加总；本次仅更新文档，代码未动。',
        steps=[('第一步', '按主体、月份取负荷侧逐点明细的日前电费列。'),
               ('第二步', '直接对明细求和，不做逐点舍入。'),
               ('第三步', '与本行 O 原值比较，差额 = 原值 − 核算值。')]),
    'W': dict(
        status='已定 · 需改实现',
        formula='W = ROUND(Σ逐点(合约电费 − 合约电量 × 日前价), 2)　逐点算、逐点不舍入，只在最后整体取 2 位',
        code='W = round(sum(fee_ct - qty_ct * price_da for each point), 2)',
        basis='112 户差、合计仅 110.52 元、单户最大 8.66 元；报表 W 合计 −3,299,294,264.32。',
        old='若逐点 ROUND 到 2 位再合计，同一处舍入被放大 287 倍，单户最大 2,483.19 元（本任务 114 笔）。',
        base='−3,299,294,153.80',
        action='现行实现逐点 ROUND，需改为「逐点不取整、最后整体取 2 位」；本次仅更新文档。',
        steps=[('第一步', '按本户逐点取七类合约电费与合约电量，以及该点日前价。'),
               ('第二步', '逐点计算 合约电费合计 − 合约电量合计 × 日前价，单点不取整。'),
               ('第三步', '全部时点求和后整体 ROUND 到 2 位，与本行 W 原值比较。')]),
    'AD': dict(
        status='已定 · 需改实现',
        formula='AD = Σ实时电量 × 现货参考价(全精度) × 10%；现货参考价 = (Σ日前电费 + Σ实时电费) ÷ Σ实时电量 = 469.815670846（分母是 Σ实时电量，不是 Σ日清电量）',
        code='spot = (sum(O) + sum(Q)) / sum(qty_rt)\nAD = sum(qty_rt) * spot * 0.1   # 全精度，不 ROUND',
        basis='AD = 1,453,897,525.78，与报表差 0.01 元。',
        old='现行实现把「全精度」取成 469.816148（真值 469.815671），AD 差 1,476.36 元，并传导到 AF、AG 共 232 笔。',
        base='1,453,897,525.78',
        action='随 O（直接加总）与 Q 口径修正后，现货参考价按 469.815670846 重算；本次仅更新文档。',
        steps=[('第一步', '汇总全市场 Σ日前电费、Σ实时电费、Σ实时电量。'),
               ('第二步', '现货参考价 = (Σ日前 + Σ实时) ÷ Σ实时电量，保留全精度。'),
               ('第三步', 'AD = Σ实时电量 × 现货参考价 × 10%，按报表格式取 2 位，与本行 AD 原值比较。')]),
    'AF': dict(
        status='已实现 · 未调整 Q',
        formula='AF = ΣO + ΣQ + ΣW　三项同口径；Q 用负荷侧未调整的实时电费 ΣAS（本月 −8,118,692.34；报表 Q 列是调整后的 −7,462,946.17，差 655,746 属 34 户日清调整）',
        code='AF = sum(O) + sum(Q) + sum(W)',
        basis='自算 AF = 11,239,681,103.98，与 AD/AG 链条闭合；报表 AF 也按未调整实时电费计算。',
        old='若改用报表 Q 列的调整后 −7,462,946.17，AF 会多出 655,746，AG 随之偏离报表约 65.57 万，故不采用。',
        base='11,239,681,103.98',
        action='已实现：AF = ΣAR + ΣAS + ΣW（未调整 Q）。',
        steps=[('第一步', '取本次口径的 ΣO、ΣQ（未调整 AS）、ΣW。'),
               ('第二步', '三项相加，保留 2 位。'),
               ('第三步', '与本行 AF 原值比较；差异先按 34 户日清调整解释，再查算法。')]),
    'AJ': dict(
        status='已定 · 业务选回填',
        formula='AJ = ROUND(AG × AH, 2)；AG = AD + AE − AF；AH = 本户 I ÷ 全市场 I。逐户取整后尾差回填给 AH 最大户（方案 B，合计严格等于 AG）',
        code='AJ = round(AG * AH, 2)  # 再对最大户回填尾差，使 ΣAJ = AG',
        basis='报表逐户取整后不回填，117 户合计与 AG 差约 111 元、分摊不闭合。',
        old='我方原实现已回填，与报表必然差 114 笔——这是口径选择造成的差异，不是算错。',
        base='308,208,543.35（AG）',
        action='业务已定：保留尾差回填（方案 B）。实现已一致；本次仅更新文档。',
        steps=[('第一步', '取调节资金 AG 与本行返还比例 AH。'),
               ('第二步', 'AJ = ROUND(AG × AH, 2)，逐户取整。'),
               ('第三步', '把逐户取整的尾差回填给 AH 最大的主体，保证 ΣAJ = AG；再与本行 AJ 原值比较。')]),
    'BR': dict(
        status='已定 · 需改实现（除数 H）',
        formula='BR = IF(H = 0, NULL, BO ÷ H)　分母是抄表电量 H，不是总结算电量 G',
        code='BR = safe_div(BO, H)   # H=0 返回空',
        basis='117/117 零误差；用 ÷G 时，G≠H 的 29 户里 28 户不符，最大差 0.775 元/MWh。',
        old='现行实现写 ÷ G（G 是总结算电量，含追退补），报表分母用 H。',
        base='—（逐户）',
        action='需把除数由 G 改为 H；本次仅更新文档。',
        steps=[('第一步', '取本行购电费 BO（本次核算的 11 项合计）与报表抄表电量 H。'),
               ('第二步', 'H = 0 时不出均价；否则 BR = BO ÷ H。'),
               ('第三步', '与本行 BR 原值比较，差额 = 原值 − 核算值。')]),
    'BS': dict(
        status='已定 · 需改实现（除数 H）',
        formula='BS = IF(H = 0, NULL, BP ÷ H)',
        code='BS = safe_div(BP, H)',
        basis='BS = BP÷H 与报表一致；用 ÷G 有 28 户不符（本任务 28 笔）。',
        old='文档一边写「报表实际按 H 作除数」，一边实现成 BP÷G，自相矛盾，造出 28 笔假差异。',
        base='—（逐户）',
        action='需把除数由 G 改为 H；本次仅更新文档。',
        steps=[('第一步', '取本行购电费 BP 与报表抄表电量 H。'),
               ('第二步', 'H = 0 时不出均价；否则 BS = BP ÷ H。'),
               ('第三步', '与本行 BS 原值比较，差额 = 原值 − 核算值。')]),
    'BT': dict(
        status='已定 · 需改实现（除数 H）',
        formula='BT = IF(H = 0, NULL, BQ ÷ H)',
        code='BT = safe_div(BQ, H)',
        basis='BT = BQ÷H 与报表一致；用 ÷G 有 27 户不符（本任务 27 笔）。',
        old='同 BS：文档写 H、实现成 BQ÷G，造出 27 笔假差异。',
        base='—（逐户）',
        action='需把除数由 G 改为 H；本次仅更新文档。',
        steps=[('第一步', '取本行购电费 BQ 与报表抄表电量 H。'),
               ('第二步', 'H = 0 时不出均价；否则 BT = BQ ÷ H。'),
               ('第三步', '与本行 BT 原值比较，差额 = 原值 − 核算值。')]),
    'AL': dict(
        status='已定 · 实现已一致（改名）',
        formula='AL = −ROUND(Σ全省AK × AH, 2)　分子是全省合计（资金池），不是本户 AK；字段名应为「超额获利返还（全省池按份额摊）」',
        code='AL = -round(sum(AK_all) * AH, 2)',
        basis='117 户可对；报表 ΣAK + ΣAL = −0.02，全省自平。',
        old='字段名「自己返自己」与公式矛盾：若照名字写成 −AK×AH，116 户全错、单户不平但全省仍平，抽样极难发现。',
        base='−1,845,710.09',
        action='现行实现已按全省池（正确），仅需更正字段名；本次仅更新文档。',
        steps=[('第一步', '汇总全省全部主体的超额获利回收费用 AK（资金池）。'),
               ('第二步', 'AL = −ROUND(ΣAK × 本行 AH, 2)。'),
               ('第三步', '与本行 AL 原值比较；全部主体 AL 合计应与 −ΣAK 闭合。')]),
}

NONFINAL_NOTE = {    'Q': '本表未列入：两边算法一致；655,746 元差异来自 34 户日清电量调整（见第四部分）。',
    'S': '本表未列入：两边算法一致；差异属取整尾差。',
    'U': '本表未列入：两边算法一致；差异属取整尾差。',
    'AG': '本表未列入：口径一致（AD + AE − AF）；差异随 AD/AF 传导（AD 差 1,476.36 传导 AF/AG 共 232 笔）。',
    'AK': '本表未列入：两边算法一致；25.56 元为分位取整差异（见第四部分）。',
    'AM': '本表未列入：两边算法一致；2,025.11 元为分位取整差异（见第四部分）。',
    'AN': '本表未列入：两边算法一致；逐户 −ROUND(Σ全省AM × AH, 2)，尾差回填给 AH 最大户，保证 ΣAN = −ΣAM。',
    'BO': '本表未列入：两边算法一致；差异主要来自 Q 的 34 户日清调整（655,746 元，见第四部分）。',
}

STATUS = {'K': '已实现 · 本已一致', 'O': '已实现', 'W': '已实现', 'AD': '已实现',
          'AF': '已实现 · 未调整 Q', 'AJ': '已实现 · 回填', 'BR': '已实现 · 除数 H',
          'BS': '已实现 · 除数 H', 'BT': '已实现 · 除数 H', 'AL': '已实现 · 名称待定'}
ACTIONS = {
    'K': '已实现：本户实时全电量均价（按源值加权），本任务 38 笔为分位取整尾差。',
    'O': '已实现：直接 Σ 负荷侧 AR，不再逐点舍入；本任务已归零。',
    'W': '已实现：逐点用未舍入日前价、单点不取整，月合计整体 ROUND。',
    'AD': '已实现：现货价按 (ΣAR+ΣAS)÷ΣI0 全精度重算。',
    'AJ': '已实现：保留尾差回填（方案 B），合计严格等于 AG。',
    'BR': '已实现：除数改为抄表电量 H。',
    'BS': '已实现：表内勾稽 BP ÷ H；本任务已归零。',
    'BT': '已实现：表内勾稽 BQ ÷ H；本任务已归零。',
    'AL': '实现已一致（全省池分摊）；字段名受报表表头约束暂未改，计算说明已注明。',
}
for _key, _field in FINAL.items():
    _field['status'] = STATUS.get(_key, _field['status'])
    _field['action'] = ACTIONS.get(_key, _field['action'])


def fmt(value, unit):
    if value is None or str(value).strip() == '':
        return '—'
    places = 2 if unit == '元' else 4
    number = Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return f'{number:,.{places}f}'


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
set_run(header.add_run('2026-10 结算核对 · 不一致字段计算算法说明（最终口径）'), size=8.5, color=GREY)
footer = section.footer.paragraphs[0]
footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
set_run(footer.add_run('第 '), size=9, color=GREY)
page_field(footer)
set_run(footer.add_run(' 页'), size=9, color=GREY)

para(document, '2026-10 结算核对', size=13, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, after=2)
para(document, '不一致字段计算算法说明', size=24, bold=True, color=NAVY,
     align=WD_ALIGN_PARAGRAPH.CENTER, after=2, font='微软雅黑')
para(document, '（按最终算法实现后）', size=14, bold=True, color=NAVY,
     align=WD_ALIGN_PARAGRAPH.CENTER, after=6, font='微软雅黑')
sub = para(document, '依据《不一致字段_最终正确算法》整理 · 117 个主体 × 72 个字段 · 说明书 v2 S0–S6 口径',
           size=10.5, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, after=4)
rule_border(sub)
para(document, '2026-10 两表实算 · 规则版本 ' + str(DATA.get('rule_version', ''))[:24] + '… · 生成 ' +
     datetime.now().strftime('%Y-%m-%d %H:%M'), size=9, color=GREY,
     align=WD_ALIGN_PARAGRAPH.CENTER, after=14)

heading(document, '一、文档说明', 1)
mixed(document, [('依据：', True, NAVY),
                 ('本文档按业务提供的《不一致字段_最终正确算法》更新。该表对 10 个字段给出唯一最终算法，'
                  '判定依据是“用负荷侧 17.26 万行逐点明细 + 颗粒度表 117 行原值实测，谁能零误差对上报表谁就算对”；'
                  '其余 8 个字段两边算法一致，不列入该表。', False, None)])
mixed(document, [('结论：', True, NAVY),
                 ('10 个字段已按该表落地；其中 AF 按业务确认采用未调整的实时电费（ΣAS），AJ 保留尾差回填。'
                  '改造后 O、BS、BT 已归零；AD 仅剩 0.01、AF/AG 为 110.65（报表侧口径），其余为报表明细或数据尾差。', False, None)])
mixed(document, [('本文档的差异数字：', True, NAVY),
                 (f"来自按最终算法改造后的 2026-10 两表实算（8,424 格中不一致 {DATA['total']:,} 格、{len(DATA['fields'])} 个字段）；"
                  '改造前为 1,463 格、18 个字段。', False, None)])
mixed(document, [('差额方向：', True, NAVY),
                 ('差额 = 原值 − 核算值，正数表示原值高于核算值，负数为低于。', False, None)])

heading(document, '二、不一致字段总览', 1)
para(document, '按报表列顺序排列。差额范围为本次实算中该字段所有不一致单元格的最小值至最大值；“最终口径”列标明该字段在业务表中的处置。',
     size=9, color=GREY, after=6)
overview = document.add_table(rows=1, cols=6)
overview.alignment = WD_TABLE_ALIGNMENT.CENTER
borders(overview)
cell_margins(overview)
for cell, text in zip(overview.rows[0].cells, ['序号', '字段', '名称', '不一致笔数', '差额范围', '最终口径']):
    cell_text(cell, text, size=9, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF), align=WD_ALIGN_PARAGRAPH.CENTER)
    shade(cell, HEADER_FILL)
repeat_header(overview.rows[0])
for index, field in enumerate(DATA['fields'], start=1):
    rule = field['rule']
    unit = rule.get('unit') or '元'
    low, high = fmt(field['min'], unit), fmt(field['max'], unit)
    span = low if low == high else f'{low} ~ {high}'
    status = FINAL[rule['column']]['status'] if rule['column'] in FINAL else '两边一致'
    row = overview.add_row()
    values = [str(index), rule['column'], rule['name'], f"{field['count']:,}", span, status]
    for position, (cell, text) in enumerate(zip(row.cells, values)):
        color = GREEN if position == 5 and '已定' in text else None
        cell_text(cell, text, size=9, color=color,
                  align=WD_ALIGN_PARAGRAPH.CENTER if position in (0, 1, 3) else None)
        if index % 2 == 0:
            shade(cell, ZEBRA)
widths(overview, [1.0, 1.2, 4.2, 1.9, 3.5, 4.8])
total_row = overview.add_row()
merged = total_row.cells[0].merge(total_row.cells[5])
cell_text(merged, f"合计 {DATA['total']:,} 笔，涉及 {len(DATA['fields'])} 个字段；其中 10 个字段已有最终口径、8 个两边一致",
          size=9, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
shade(merged, 'DCE6F1')
no_split(overview)

document.add_page_break()
heading(document, '三、逐字段计算算法', 1)
para(document, '上半部分为业务表给出最终口径的 10 个字段：先列最终算法、代码写法、实测依据与原口径问题，再列最终步骤与差异示例；'
     '下半部分为两边算法一致的 8 个字段。', size=9, color=GREY, after=8)

for field in DATA['fields']:
    rule = field['rule']
    column = rule['column']
    unit = rule.get('unit') or '元'
    heading(document, f"{column} · {rule['name']}（{rule['id']}）", 2)
    direction = ('全部为原值偏低' if field['positive'] == 0 else
                 '全部为原值偏高' if field['negative'] == 0 else
                 f"正负均有（原值偏高 {field['positive']} 笔、偏低 {field['negative']} 笔）")
    low, high = fmt(field['min'], unit), fmt(field['max'], unit)
    span = low if low == high else f'{low} ~ {high}'
    final = FINAL.get(column)
    status = final['status'] if final else '两边一致'
    mixed(document, [('本次实算：', True, NAVY),
                     (f"不一致 {field['count']:,} 笔、涉及 {field['subjects']} 个主体；"
                      f"差额范围 {span} {unit}，{direction}。", False, None),
                     ('　最终口径：', True, NAVY), (status, True, GREEN if final else GREY)],
          size=9.5, after=6).paragraph_format.keep_with_next = True

    stage, state = rule.get('stage') or '—', rule.get('field_status') or '—'
    stage_text = stage if stage == state else f'{stage} · {state}'
    if final:
        rows = [
            ('阶段 / 状态', f"{stage_text} · 单位 {unit} · 规则 {rule['id']}"),
            ('最终算法', final['formula']),
            ('代码写法', final['code']),
            ('实测依据', final['basis']),
            ('原口径问题', final['old']),
            ('本月基准值', final['base']),
            ('处置', final['action']),
        ]
    else:
        rows = [
            ('阶段 / 状态', f"{stage_text} · 单位 {unit} · 规则 {rule['id']}"),
            ('现行口径', rule.get('formula') or '—'),
            ('取数', rule.get('source') or '—'),
            ('计算说明', rule.get('calculation') or '—'),
            ('边界 / 空值', rule.get('special') or '—'),
            ('本表结论', NONFINAL_NOTE.get(column, '本表未列入：两边算法一致；差异属数据或取整口径。')),
        ]
    info = document.add_table(rows=0, cols=2)
    info.alignment = WD_TABLE_ALIGNMENT.CENTER
    borders(info)
    cell_margins(info)
    for label, value in rows:
        row = info.add_row()
        cell_text(row.cells[0], label, size=9, bold=True, color=NAVY)
        cell_text(row.cells[1], value, size=9)
        shade(row.cells[0], ZEBRA)
    widths(info, [2.4, 14.2])
    for row in info.rows[:-1]:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.keep_with_next = True
    no_split(info)

    para(document, '最终算法步骤' if final else '三步算法', size=9.5, bold=True, color=NAVY,
         before=6, after=2).paragraph_format.keep_with_next = True
    steps = final['steps'] if final else [(s['title'], s['body']) for s in rule.get('steps') or []]
    for title, body in steps:
        mixed(document, [('· ' + title + '：', True, None), (body, False, None)],
              size=9, indent=0.4, after=1)

    para(document, '差异示例', size=9.5, bold=True, color=NAVY,
         before=8, after=3).paragraph_format.keep_with_next = True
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
        cell_text(row.cells[1], f"sheet1!{column}{example['row']}", size=8.5, align=WD_ALIGN_PARAGRAPH.CENTER)
        cell_text(row.cells[2], fmt(example['reported'], unit), size=9, align=WD_ALIGN_PARAGRAPH.RIGHT)
        cell_text(row.cells[3], fmt(example['calculated'], unit), size=9, align=WD_ALIGN_PARAGRAPH.RIGHT)
        cell_text(row.cells[4], fmt(example['difference'], unit), size=9, align=WD_ALIGN_PARAGRAPH.RIGHT, color=RED)
    widths(examples, [6.4, 2.5, 2.6, 2.6, 2.5])
    for row in examples.rows[:-1]:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.keep_with_next = True
    no_split(examples)

document.add_page_break()
heading(document, '四、不属于算法分歧的差异来源', 1)
para(document, '以下三类差异即使按最终口径实现后仍会出现，业务表已定位，不是算错。', size=9, color=GREY, after=6)
appendix = document.add_table(rows=1, cols=4)
appendix.alignment = WD_TABLE_ALIGNMENT.CENTER
borders(appendix)
cell_margins(appendix)
for cell, text in zip(appendix.rows[0].cells, ['差异来源', '涉及字段', '金额 / 数量', '说明']):
    cell_text(cell, text, size=9, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF), align=WD_ALIGN_PARAGRAPH.CENTER)
    shade(cell, HEADER_FILL)
appendix_rows = [
    ('34 户日清电量调整', 'Q、BO', '655,746 元', '颗粒度表文件名即「日清电量调整后」；调整明细只在客户手里，负荷侧和月结表都没有，属数据差异。'),
    ('分位取整', 'AM、AK', '2,025.11 元 / 25.56 元', '报表逐点取整、核算全精度累加，量级约 0.05%，可直接接受。'),
    ('日清电量口径', 'I 列', '1,323.403 MWh', '月结口径 Σ基础数据!Z = 30,946,126.662 与颗粒度表 I 列 30,947,450.065 同名不同数，34 户不一致，需客户明确以哪个为准。'),
]
for values in appendix_rows:
    row = appendix.add_row()
    for cell, text in zip(row.cells, values):
        cell_text(cell, text, size=8.5)
widths(appendix, [3.2, 2.4, 3.4, 7.6])
for row in appendix.rows[:-1]:
    for cell in row.cells:
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.keep_with_next = True
no_split(appendix)
para(document, '按本表 10 条实现后：O、BS、BT 已归零；AD 仅剩 0.01（116 笔）、AF/AG 为 110.65（各 116 笔，报表侧口径），'
     'W 113、BR 74、AL 94、BO 115 等为报表侧或数据尾差；BO 的 65.57 万差额已定位为日清调整、非算法问题。', size=9.5, before=8, after=6)

heading(document, '五、附注', 1)
notes = [
    ('结论口径', '“不一致”指按最终算法重算后与原报表的机器比较结果；本文档数字来自 2026-10 两表实算。'),
    ('版本', '规则版本 ' + str(DATA.get('rule_version', ''))[:24] + '…；最终算法已落地到 spec_v2/v2，并在本次实算中生效。'),
    ('AF / AJ', 'AF 采用未调整的实时电费（ΣAS）；AJ 保留尾差回填，合计严格等于 AG。'),
    ('数据提取', '从本次实算结果取 status = 存在差异 的记录；示例按差额绝对值取前 3；金额保留 2 位、价格保留 4 位小数。'),
]
for title, text in notes:
    mixed(document, [('· ' + title + '：', True, NAVY), (text, False, None)], size=9.5, after=4)

para(document, '（文档结束）', size=9, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, before=18)

document.save(OUT)
print('saved', OUT, 'paragraphs', len(document.paragraphs), 'tables', len(document.tables))

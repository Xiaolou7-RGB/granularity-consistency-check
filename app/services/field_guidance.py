"""Read-only explanations of the existing v2 engine; no calculation or new conclusions.

Inputs are the task's rule/policy snapshot and saved result evidence. Never read the
latest catalog to explain a historical run. Display corrections document the existing
runtime paths (notably AF, BP/BQ and tail allocation) without rewriting old evidence.
"""
from collections import Counter


DIRECT = set('H I AI AR AS AU AV AW AX AY AZ BA BB BC BD BE BF BG BH BI BJ BK BL BM BN'.split())
RELATIONS = set('G BP BQ BS BT'.split())
MARKET = set('L M AD AE AF AG'.split())


def guidance(rule, snapshot, records, *, blank_as_zero_ids=()):
    column = rule['column']
    policy = snapshot.get('policy', {})
    constants = policy.get('constants', {})
    coefficient = constants.get('limit_coefficient', '限价系数')
    upper = constants.get('da_upper', '日前上限系数')
    lower = constants.get('da_lower', '日前下限系数')
    multiple = constants.get('da_multiple', '日前回收倍数')
    contract_upper = constants.get('contract_upper', '签约上限系数')
    contract_multiple = constants.get('contract_multiple', '超额回收倍数')
    annual_lower = constants.get('annual_lower', '年度签约下限')
    annual_multiple = constants.get('annual_multiple', '年度回收倍数')
    annual_weight = constants.get('retail_annual', '年度权重')
    monthly_weight = constants.get('retail_monthly', '月度权重')
    spot_weight = constants.get('retail_spot', '现货权重')
    # Qualified source names prevent confusing load-side G/AL/... with output columns.
    quantities = '负荷.G+负荷.J+负荷.AC+负荷.AF+负荷.AI+负荷.AL+负荷.AO'
    fees = '负荷.I+负荷.L+负荷.AE+负荷.AH+负荷.AK+负荷.AN+负荷.AQ'
    recipes = {
        'A': ('A = 有效主体行次序（从 1 连续编号）', '按原报表有效主体行的先后顺序，检查序号从 1 连续且唯一；保留原行号，不重排原表。'),
        'B': ('报表.B = 负荷.B（主体编码精确关联）', '用报表 B 列编码查找负荷侧本月记录；编码按文本匹配，不按名称选第一条。'),
        'C': ('报表.C = 按编码匹配的负荷.A', '按 B 列编码取得负荷 A 列主体名称，忽略空格、中英文括号及字母大小写差异后比对；同编码多名称保留冲突。'),
        'D': ('报表.D = 按编码匹配的负荷.C', '按主体编码比对批发用户／售电公司类型；同编码多类型或两表类型不符保留不一致。'),
        'E': ('E = 报表.E（仅展示，按约定不核算）', '本次没有主体档案来源，属性保留原报表值；正常主体行按约定不核算，行级异常仍按原机器事实展示。'),
        'F': ('报表.F = 本轮任务结算月份', '解析本行报表月份并与任务月份逐行核对；缺失、无效或跨月时保留原行级问题。'),
        'G': ('G = 报表.H + 报表.AY + 报表.BB', '同一报表行的抄表电量、追退补电量和绿电追退补电量相加。AY/BB 空白按既有表内规则处理，H 为必需输入；这是表内勾稽。'),
        'J': ('J = 报表.H − 报表.I', '本行实际用电量减调整后日清电量得到调整电量；H/I 缺失或无效时留空，不用负荷实时电量替代。'),
        'K': ('K = ROUND((报表.H−报表.I) × 实时加权均价, 2)', '先用负荷 AA 实时电量和 AB 实时价的源值求 Σ(AA×AB×限价系数)÷ΣAA，再乘 H−I。平常取本户范围，本户实时电量合计为 0 时取完整全市场范围；最后保留 2 位。'),
        'L': ('L = Σ全报表主体的 报表.I', '将本轮真实报表全部主体的调整后日清电量相加，全市场值在各户重复展示。任一 I 缺失或无效时，不用部分合计生成确定值。'),
        'M': ('M = ROUND((Σ全市场负荷.AR + Σ全市场负荷.AS) ÷ Σ全市场负荷.AA, 3)', '全市场日前源电费 AR 加实时源电费 AS，除以实时电量 AA；M 保留 3 位，现货价全精度继续供 AD 使用。'),
        'N': ('N = Σ负荷.Y', '按本户编码和任务月份筛选负荷记录，对日前电量 Y 求和，保留源数精度。'),
        'O': ('O = ROUND(Σ负荷.AR, 2)', '负荷 AR 已是逐点日前电费，直接汇总源列后保留 2 位；不再对每个时点重做量价乘积或逐点取整。'),
        'P': ('P = 报表.I − N', '调整后报表日清电量 I 减本次重算的日前电量 N，得到实时市场偏差电量。'),
        'Q': (f'Q = ROUND(Σ ROUND(ROUND(负荷.AA−负荷.Y,4) × ROUND(负荷.AB,2) × {coefficient},2),2)', '逐点用实时电量 AA 减日前电量 Y，偏差量保留 4 位；乘保留 2 位的实时价 AB 与限价系数，每点电费保留 2 位后累加，月合计保留 2 位。'),
        'R': ('R = Σ负荷.AC', '按主体和月份汇总日滚买入电量 AC。'),
        'S': ('S = IF(Σ负荷.AC=0, 空, Σ负荷.AE ÷ Σ负荷.AC)', '本户买入成交电费 AE 合计除以买入电量 AC 合计得到加权价；真实零分母返回空，按原格是否有值决定比较处理。'),
        'T': ('T = Σ负荷.AF', '按主体和月份汇总日滚卖出电量 AF，保留源值正负号。'),
        'U': ('U = IF(Σ负荷.AF=0, 空, Σ负荷.AH ÷ Σ负荷.AF)', '本户卖出成交电费 AH 合计除以卖出电量 AF 合计得到加权价，保留原符号；真实零分母返回空。'),
        'V': ('V = Σ('+quantities+')', '按本户汇总年度、月度、日滚买入、日滚卖出、省内绿电、年度省间绿电和月度省间绿电七类电量后相加。'),
        'W': (f'W = ROUND(Σ逐点[({fees}) − ({quantities}) × 负荷.Z × {coefficient}],2)', '每个时点将七类合约电费相加，减去七类合约电量合计乘该点未舍入的日前价 Z；单点费用不取整，全部时点累加后整体保留 2 位。'),
        'X': ('X = 本轮月度参考价', '直接读取本轮任务保存的月度参考价；不从报表原值倒推，也不另求逐笔成交加权价。'),
        'Y': ('Y = V − AT', '本次核算的中长期合约电量 V 减省内绿电合同电量 AT，得到中长期净合约电量。'),
        'Z': ('Z = IF(报表.I=0, 空, Y ÷ 报表.I)', '本次净合约电量 Y 除以报表调整后日清电量 I；I 缺失、无效或为 0 时不生成比例。'),
        'AA': ('AA = Σ负荷.G + Σ负荷.AL', '本户负荷 G 年度合约电量加 AL 年度省间绿电电量；这里 G、AL 均是负荷侧源列。'),
        'AB': ('AB = IF(报表.I=0, 空, AA ÷ 报表.I)', '本次年度净合约电量 AA 除以报表调整后日清电量 I；缺少必需输入或零分母时不出确定比例。'),
        'AC': ('AC = 本轮月度参考价', '直接使用本轮任务快照中的月度参考价，与本格报表值比较。'),
        'AD': (f'AD = ROUND(Σ全市场负荷.AA × 现货价全精度 × {spot_weight},2)', '全市场实时电量 AA 乘 (ΣAR+ΣAS)÷ΣAA 得到的全精度现货价，再乘现货权重并保留 2 位；不使用 M 的 3 位展示价代入。'),
        'AE': (f'AE = ROUND(Σ全市场负荷.AA × ({annual_weight}×年度参考价 + {monthly_weight}×月度参考价),2)', '全市场实时电量乘年度／月度参考价的规则加权价，整体保留 2 位；两个参考价均取本轮参数快照。'),
        'AF': ('AF = ROUND(Σ全市场负荷.AR + Σ全市场负荷.AS + Σ全市场逐点未舍入合约差价,2)', '全市场汇总负荷源电费 AR、AS，以及按 W 算法得到的逐点未舍入合约差价，再整体保留 2 位；AS 采用负荷源列实时电费。'),
        'AG': ('AG = ROUND(AD,2) + ROUND(AE,2) − ROUND(AF,2)', '整体现货电费、整体合约电费和日前实时合约费用各按既有顺序保留 2 位，再前两项相加减去第三项。'),
        'AH': ('AH = IF(L=0, 空, 报表.I ÷ L)', '本户调整后日清电量 I 除以全市场日清电量 L；全市场 I 必须完整，不能用部分主体合计求返还比例。'),
        'AJ': ('AJ = ROUND(AG × AH,2) + 本户尾差回填', '调节资金乘本户返还比例，每户保留 2 位；全市场取整尾差回填给返还比例最大的主体，使合计闭合至 AG。'),
        'AK': (f'AK = ROUND(MAX(0,Y−{contract_upper}×报表.I) × {contract_multiple} × 超额价差,2)', '净合约电量超过签约上限的部分，乘回收倍数及超额价差后保留 2 位。超额价差按重算 M 的 3 位现货价减月度参考价，再保留 2 位。'),
        'AL': ('AL = ROUND(−Σ全市场重算AK × AH,2) + 本户尾差回填', '汇总全市场重算的超额获利回收池 AK，按本户返还比例负向分摊；逐户保留 2 位，尾差回填给最大份额主体，使返还合计与回收池闭合。'),
        'AM': ('AM = ROUND(Σ逐点 ROUND(满足量价条件时的超限电量 × 回收倍数 × 价差,2),2)', f'逐点将 Y/AA 电量保留 4 位，Z/AB 价格保留 2 位并乘限价系数 {coefficient}。当日前量>{upper}×实时量且日前价<实时价，回收(日前量−{upper}×实时量)×{multiple}×(实时价−日前价)；当日前量<{lower}×实时量且日前价>实时价，回收({lower}×实时量−日前量)×{multiple}×(日前价−实时价)；其他点为 0。单点保留 2 位后月合计保留 2 位。'),
        'AN': ('AN = ROUND(−Σ全市场重算AM × AH,2) + 本户尾差回填', '全市场日前实时偏差回收池 AM 按本户返还比例负向分摊；逐户保留 2 位，尾差回填给最大份额主体，返还合计与回收池闭合。'),
        'AO': (f'AO = IF(年度回收开关关闭,0,ROUND(MAX(0,{annual_lower}×报表.I−AA) × {annual_multiple} × ABS(年度参考价−月度参考价),2))', '按本轮年度回收开关处理。启用时，对年度净合约量不足下限的部分乘规则倍数和年度／月度参考价差的绝对值，再保留 2 位；关闭时按规则不计收。'),
        'AP': ('AP = ROUND(−Σ全市场重算AO × AH,2) + 本户尾差回填', '年度回收池 AO 按返还比例 AH 负向分摊，按既有尾差规则闭合；即使 AO 为 0，也必须满足 AH 等原有依赖条件。'),
        'AQ': ('AQ = Σ负荷.AL + Σ负荷.AO', '本户负荷 AL 年度省间绿电电量与 AO 月度省间绿电电量相加；这里 AL/AO 是负荷列，不是输出表的费用列。'),
        'AT': ('AT = Σ负荷.AI', '按本户编码和任务月份，汇总负荷 AI 列省内绿电合同电量；该源列不同于报表 AI 机制电量。'),
        'BO': ('BO = ROUND(K+O+Q+W+AJ+AK+AM+AL+AN+AO+AP,2)', '将本次重算的十一项费用按原符号相加，再保留 2 位；任一组成项无法核算时，不用部分费用合计冒充完整购电费。'),
        'BP': ('BP = 报表.BQ − (报表.AL+报表.AN+报表.AP)', '用上传报表同一行的 BQ 原值扣除三项返还原值，与 BP 比较。全部输入取原报表，这是表内勾稽。'),
        'BQ': ('BQ = 报表.BP + 报表.AL + 报表.AN + 报表.AP', '用上传报表同一行的 BP 原值加三项返还原值，与 BQ 比较；两列分别检验原表关系，不循环反推改写。'),
        'BR': ('BR = IF(报表.H=0, 空, BO ÷ 报表.H)', '本次核算的购电费 BO 除以报表 H 抄表电量；H 缺失、无效或为 0 时不生成均价。'),
        'BS': ('BS = IF(报表.H=0, 空, 报表.BP ÷ 报表.H)', '取同一行原报表 BP 购电费除以原报表 H 抄表电量，与 BS 比较；这是表内勾稽，零分母返回空。'),
        'BT': ('BT = IF(报表.H=0, 空, 报表.BQ ÷ 报表.H)', '取同一行原报表 BQ 购电费除以原报表 H 抄表电量，与 BT 比较；这是表内勾稽，零分母返回空。'),
    }
    if column in DIRECT:
        formula = f'{column} = 报表.{column}（同一主体原行取值）'
        description = f'从本轮上传报表 sheet1 的 {column} 列直接取原值，本系统没有独立来源重新计算该字段。'
        if column in ('H', 'I'):
            description += '该列为必需输入；缺失或无效时本格及依赖项记不一致，核算值和差额留空，不补零。'
        else:
            description += '原表空白按既定规则记录为未核验，不以 0 填充。'
        role, method, comparison = 'inherited', '取自报表', '同源取数；保留原机器结论，非独立复算。'
    else:
        formula, description = recipes.get(column, (rule.get('formula', ''), rule.get('calculation', '')))
        role, method = ('structure', '结构／身份核对') if column in ('A','B','C','D','F') else ('not_checked', '按约定未核验') if column == 'E' else ('relation', '表内勾稽') if column in RELATIONS else ('market', '全市场复算') if column in MARKET else ('parameter', '参数取值') if column in ('X','AC') else ('independent', '负荷侧复算')
        comparison = '按结构或内容规则核对，不参与金额合计。' if role == 'structure' else '属性按约定不核算；行级异常保留。' if role == 'not_checked' else '按原表本格 Excel 格式精确比较，不设额外容差。'
        method = {
            'J': '报表输入复算', 'AH': '报表输入复算', 'L': '报表全市场汇总',
            'K': '报表与负荷复算', 'P': '报表与负荷复算', 'Z': '报表与负荷复算',
            'AB': '报表与负荷复算', 'AK': '报表与负荷复算',
            'AJ': '资金池分摊', 'AL': '资金池分摊', 'AN': '资金池分摊', 'AP': '资金池分摊',
            'BO': '费用汇总复算',
        }.get(column, method)
    if column == 'AO':
        enabled = policy.get('features', {}).get('annual_recovery_enabled')
        if enabled is False: description += '本轮快照中的年度回收开关关闭。'
        elif enabled is True: description += '本轮快照中的年度回收开关开启。'
    # Execution evidence carries actual source columns even where the old snapshot wording is stale.
    if column in DIRECT or column in RELATIONS:
        sources = [f'颗粒度报表 sheet1，按主体编码及原行定位；目标 {column} 列。']
    elif column == 'AF':
        sources = ['负荷侧「汇总」AR、AS 以及按 W 算法计算的逐点差价；全市场范围。']
    else:
        sources = [rule.get('source', '')]
    unavailable = sum(bool(r.evidence.get('comparison_unavailable')) or r.status in ('依据不足','未执行','不适用') for r in records)
    def unchecked_blank(r):
        return bool(r.evidence.get('blank_report') or r.evidence.get('blank')) and getattr(r,'id',None) not in blank_as_zero_ids
    blank = sum(unchecked_blank(r) for r in records)
    not_checked = sum(bool(r.evidence.get('not_checked')) for r in records)
    unverified = sum(bool(r.evidence.get('not_checked') or unchecked_blank(r)) for r in records)
    reasons = Counter(r.reason for r in records if r.reason)
    boundary = {
        'N': '没有本月匹配负荷记录时整行不可核验；Y 源值缺失不补零，具体缺口保留在逐户证据中。',
        'R': '没有本月匹配负荷记录时整行不可核验；合约量／费按既有成对求和口径处理，空白及单边缺口留证。',
        'T': '没有本月匹配负荷记录时整行不可核验；合约量／费按既有成对求和口径处理，保留源符号和缺口。',
        'AT': '没有本月匹配负荷记录时整行不可核验；合约量／费空白按既有成对规则处理并留证。',
        'W': '合约量／费双方空白按无交易计 0；单边空白沿既有求和口径计入并记录缺口。缺少日前价的时点不参与逐点差价；分时集合冲突等问题按本轮原算法处理。',
        'AF': '先全市场汇总 AR、AS 和逐点未舍入差价，再整体保留 2 位；按本轮原算法范围取数。',
        'AJ': 'AG 与返还比例必须满足原有完整性要求；尾差仅回填给最大份额主体。',
        'AL': '先取得完整 AK 资金池及有效 AH，再负向分摊和回填尾差。',
        'AN': '先取得完整 AM 资金池及有效 AH，再负向分摊和回填尾差。',
        'AP': '先取得完整 AO 资金池及有效 AH；资金池为 0 不绕过返还比例依赖。',
        'BP': '本行 BP/BQ 的两条表内关系分别读取原报表；返还空值沿用既有表内规则，不改写上传值。',
        'BQ': '本行 BP/BQ 的两条表内关系分别读取原报表；返还空值沿用既有表内规则，不循环生成两列。',
    }.get(column, rule.get('special', ''))
    return dict(formula=formula, description=description, source='；'.join(sources), role=role, method=method,
                comparison=comparison, boundary=boundary, rule_version=snapshot.get('version'),
                counts=dict(unavailable=unavailable, blank=blank, not_checked=not_checked, unverified=unverified),
                reasons=[dict(reason=reason, count=count) for reason,count in reasons.most_common(3)])

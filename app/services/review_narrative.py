"""Describe recorded checks in everyday language without changing their results."""
from decimal import Decimal
import re

from app.ingest.excel import value
from app.services.importer_v2 import PAIRS, QCOLS, FCOLS
from app.services.result_status import machine_status, result_evidence


SOURCE_FIELDS = {
    'R05':'主体属性及其生效时间', 'R08':'营销系统的月度计量电量',
    'R35':'中长期曲线偏差损益调节机制电量的明确计算定义',
}
PARAMETERS = {'annual_price':'本月采用的年度参考价','monthly_price':'本月采用的月度参考价',
              'spot_price':'本月采用的现货参考价','contract_upper':'中长期签约比例上限',
              'contract_multiple':'中长期回收倍数'}
LOAD_FIELDS = {'G':'年度合约电量','I':'年度合约电费','J':'月度合约电量','L':'月度合约电费',
               'AC':'日滚买入电量','AE':'日滚买入电费','AF':'日滚卖出电量','AH':'日滚卖出电费',
               'AI':'省内绿电电量','AK':'省内绿电电费','AL':'年度省间绿电电量','AN':'年度省间绿电电费',
               'AO':'月度省间绿电电量','AQ':'月度省间绿电电费',
               'Y':'日前电量','Z':'日前电价','AA':'实时电量','AB':'实时电价',
               'AR':'日前电费','AS':'实时电费'}
INDEPENDENT_METHODS = {
    'B':'核对复核依据表中能否找到这个主体编码',
    'C':'把复核依据表中的主体名称与原表名称对照',
    'D':'把复核依据表中的主体类型与原表类型对照',
    'F':'把记录的结算月份与任务选择的月份对照',
    'I':'把这个主体本月各时段的实时电量加起来，合计保留四位小数',
    'N':'把这个主体本月各时段的日前电量加起来',
    'P':'用各时段的实时电量减去日前电量，再把差量加起来',
    'L':'把批发用户和售电公司本月的实时电量加起来，得到全侧实时电量合计，作为统一分配的分母',
    'M':'把全侧主体的日前电费加起来，再把全侧主体各时段的日前电量保留四位小数后加起来，用日前电费合计除以日前电量合计，得到加权均价',
    'R':'把电量和电费都齐全的日滚买入记录中的电量加起来',
    'S':'把电量和电费都齐全的日滚买入记录中的成交金额和电量分别汇总（保留正负号），再用总金额除以总电量，得到加权价',
    'T':'把电量和电费都齐全的日滚卖出记录中的电量加起来，保留原来的正负号',
    'U':'把电量和电费都齐全的日滚卖出记录中的成交金额和电量分别汇总（保留正负号），再用总金额除以总电量，得到加权价',
    'V':'把年度、月度、日滚买卖及省内外绿电的合约电量加起来，保留原来的正负号',
    'Y':'先汇总年度合约电量和年度省间绿电电量，再汇总月度合约电量、日滚买卖电量和月度省间绿电电量；两部分分别保留四位小数后相加',
    'AA':'把年度合约电量与年度省间绿电电量加起来，合计保留四位小数',
    'AQ':'把年度和月度的省间绿电合同电量加起来',
    'AT':'把省内绿电合同电量加起来',
    'X':'把规定范围内省内年度、月度和月内（日滚）非绿电合约的成交金额加起来，除以相同范围的合同电量；同时要保证量和金额都没有漏项或重复',
    'O':'把负荷侧「汇总」AR 列（日前电费）按主体、月份直接加总，不做逐点舍入，合计保留两位小数',
    'Q':'先把每个时段的实时电量和日前电量各保留四位小数，相减得到偏差电量并保留四位小数，再乘保留两位小数并乘价格处理系数后的实时电价，得到该时段电费并保留两位小数；把各时段电费相加汇总到月，合计再保留两位小数',
    'W':'逐时段把各合同项目的成交电费合计减去各合同项目电量合计乘该点日前价（用原值，不取整），单点不取整；全部时点求和后整体保留两位小数',
    'AM':'逐时段把日前电量和实时电量各保留四位小数、日前电价和实时电价各保留两位小数并乘价格处理系数后判断：日前电量超过实时电量1.1倍且日前电价更低时，用超出1.1倍的电量乘1.05的回收倍数，再乘实时电价高出日前电价的差额，得到该时段回收费用；日前电量低于实时电量0.9倍且日前电价更高时，用不足0.9倍的电量乘1.05的回收倍数，再乘日前电价高出实时电价的差额；其余时段回收费用为0。各时段费用保留两位小数后汇总到月',
    'AC':'读取本月已确认的月度参考价，与原表比较',
    'AD':'把全侧日前电费与实时电费相加，除以全侧实时电量得到现货参考价（全精度），再乘全侧实时电量和现货权重10%，保留两位小数',
    'AE':'用全侧电量乘以年度参考价的60%与月度参考价的30%之和，保留两位小数',
    'AF':'把全侧日前电费、实时偏差电费和合约差价电费加起来',
    'AG':'把整体现货电量电费与整体合约电量电费相加，再减去日前实时合约费用，得到调节资金',
    'AH':'先用本主体本月各时段的实时电量加起来（保留四位小数），得到日清电量；再把全侧主体的日清电量加起来，用本主体的日清电量除以这个合计，得到返还比例；日清电量为零时按规则取零',
    'Z':'用本主体的中长期净合约电量除以日清电量（本月各时段实时电量的合计，保留四位小数）；日清电量为零时按规则取零',
    'AB':'用本主体的年度净合约电量除以日清电量（本月各时段实时电量的合计，保留四位小数）；日清电量为零时按规则取零',
    'AJ':'先用整体现货电量电费加整体合约电量电费、再减去日前实时合约费用，得到调节资金；再用本主体的日清电量除以全侧主体的日清电量合计，得到返还比例；两者相乘并保留两位小数',
    'AK':'先用中长期净合约电量除以日清电量得到中长期签约比例，和本月已确认的签约上限比较；超过上限时，用中长期净合约电量减去上限乘日清电量的差额作为超额电量（保留三位小数），再乘中长期回收倍数和现货参考价减月度参考价的价差（保留两位小数），得到本项费用并保留两位小数；未超过上限时为0',
    'AO':'先用年度净合约电量除以日清电量得到年度签约比例；当它低于60%且年度参考价高于月度参考价时，用60%乘日清电量减去年度净合约电量的差额作为不足电量（保留四位小数），再乘1.05的回收倍数和年度参考价减月度参考价的价差，得到本项费用并保留两位小数；不满足条件时为0',
}
REPORT_METHODS = {
    'G':'把月度计量电量、追退补电量和绿电追退补电量相加',
    'J':'用月度计量电量减去日清电量', 'P':'用日清电量减去日前电量',
    'V':'把中长期净合约电量与省内绿电合同电量相加',
    'Z':'用原表的中长期净合约电量除以日清电量；日清电量为零时按规则取零',
    'AB':'用原表的年度净合约电量除以日清电量；日清电量为零时按规则取零',
    'L':'把原表中全侧主体的日清电量加起来',
    'M':'把原表中全侧主体的日前电费和日前电量分别相加，再用总电费除以总电量',
    'AD':'把原表中全侧主体的日前电费与实时偏差电费加起来，再乘现货权重10%，保留两位小数',
    'AF':'把原表中全侧主体的日前电费、实时偏差电费与合约差价电费相加',
    'K':'先用复核依据表各时段的实时电量和电价算出按电量加权的平均电价，再乘原表的调整电量，保留两位小数',
    'AE':'用原表中全侧主体的实时市场全电量之和，乘以年度参考价的60%与月度参考价的30%之和，保留两位小数',
    'AG':INDEPENDENT_METHODS['AG'],
    'AH':'用原表中本主体的日清电量，除以原表中批发用户和售电公司的实时市场全电量之和，得到返还比例；日清电量为零时按规则取零',
    'AJ':INDEPENDENT_METHODS['AJ'],
    'AK':INDEPENDENT_METHODS['AK'], 'AO':INDEPENDENT_METHODS['AO'],
    'AR':'检查省间绿电环境权益电量是否在零与对应合同电量之间',
    'AU':'检查省内绿电环境权益电量是否在零与对应合同电量之间',
    'AW':'把省间、省内绿电合同电量相加，再减去两项环境权益电量',
    'BR':'用原表的购电费（基础加返还）除以月度计量电量',
    'BS':'用原表的购电费（基础加环境、不含退补）除以月度计量电量',
    'BT':'用原表的购电费（基础加环境加返还）除以月度计量电量',
}


# 单主体算术：report_inputs 顺序恰好对应占位符 {0}{1}…，可直接代入复核依据值。
# 仅收录“本行单元格即可确定结果”的字段；跨主体汇总（L/M/AD/AF/AE/AL/AN/AP）、
# 依赖参数分支（AK/AO/K）等不在此处代入，避免把单一主体格误当作全市场合计。
_ARITHMETIC = {
    'G':  '{0} + {1} + {2}',
    'J':  '{0} - {1}',
    'P':  '{0} - {1}',
    'V':  '{0} + {1}',
    'Z':  '{0} ÷ {1}',
    'AB': '{0} ÷ {1}',
    'AG': '{0} + {1} - {2}',
    'AH': '{0} ÷ {1}',
    'AJ': '{0} × {1}',
    'AW': '{0} + {1} - {2} - {3}',
    'BR': '{0} ÷ {1}',
    'BS': '{0} ÷ {1}',
    'BT': '{0} ÷ {1}',
}
_DIVISION = frozenset(('Z', 'AB', 'AH', 'BR', 'BS', 'BT'))

# 独立路径（分时明细）的代入展示：聚合层记录的首条完整记录样本。
INTERVAL_LABELS = {'Y': '日前电量', 'Z': '日前电价', 'AA': '实时电量', 'AB': '实时电价'}


class Narrative:
    def __init__(self, result, rule, locations, number):
        self.result=result;self.rule=rule;self.ev=result['evidence'];self.locations=locations;self.number=number
        target=self.ev.get('target','').split('/')[-1]
        self.sheet,self.address=target.split('!',1) if '!' in target else ('sheet1',rule['column'])
        match=re.search(r'\d+',self.address)
        self.row=int(match[0]) if match else None
        self.report=locations.get_rows('report',self.sheet,self.row or 1)
        self.headers={role:locations.get_rows(role,sheet).get(1,{}) for role,sheet in [('report',self.sheet),('load','汇总')]}

    def field(self, col, role='report'):
        fallback=(self.rule['name'] if col==self.rule['column'] else col+'列') if role=='report' else LOAD_FIELDS.get(col,col+'列')
        return str(value(self.headers[role],col) or fallback)

    def display(self, raw):
        if raw is None or isinstance(raw,str) and not raw.strip():return '空白'
        if self.rule['column'] in ('B','C','D','E','F'):return str(raw)
        return self.number(raw) or str(raw)

    def source(self):
        target=f'先读取《{self.locations.filename("report")}》「{self.sheet}」页签的{self.address}（{self.rule["name"]}），原表填写的是{self.display(self.result.get("reported"))}。'
        inputs=[ref.split('!',1)[1] for ref in self.ev.get('report_inputs',[]) if ref.startswith('report/'+self.sheet+'!')]
        if not inputs and self.rule['column']=='E' and self.ev.get('level')!='独立复算' and self.row:
            inputs=[f'{col}{self.row}' for col in ('B','C','D','E','F')]
        if inputs:
            fields=[]
            for address in inputs:
                col=re.match('[A-Z]+',address)[0]
                raw=value(self.report.get(self.row,{}),col)
                text=f'{self.field(col)}（{address}）'
                if col not in ('B','C','D','E','F') and self.row in self.report:text+='='+self.display(raw)
                fields.append(text)
            target+='本项还会读取原表中的'+'、'.join(fields)+'。'
        if self.ev.get('role')=='load' or self.ev.get('columns'):
            selection=self.ev.get('selection',{})
            condition='按本月的全侧主体范围' if selection.get('scope')=='all' else '按本主体编码和结算月份'
            month=selection.get('month') or self.ev.get('month')
            if month:condition+=f'（{month}）'
            count=self.ev.get('record_count')
            fields='、'.join(self.field(c,'load')+f'（{c}列）' for c in self.ev.get('columns',[]))
            if self.ev.get('pairs'):
                paired=dict(PAIRS)
                fields='、'.join(self.field(c,'load')+f'及对应电费（{c}、{paired[c]}列）' for c in self.ev['pairs'] if c in paired)
            target+=f'再到《{self.locations.filename("load")}》「汇总」页签，{condition}筛选'
            target+=f'，读取{fields}' if fields else ''
            target+=f'，共找到{count:,}条记录。' if isinstance(count,int) else '。'
        return target

    def gap(self, reason):
        if not reason:return ''
        # Use actual cells to distinguish blanks from saved Excel errors.
        empty=re.findall(r'(?<![A-Z])([A-Z]{1,3})(?:为空或源公式错误|不是数值)',reason)
        if '原格不是数值' in reason:empty.append(self.rule['column'])
        if empty:
            notes=[]
            for col in dict.fromkeys(empty):
                cell=self.report.get(self.row,{}).get(col)
                raw=cell.value if cell else self.result.get('reported') if col==self.rule['column'] else None
                state='公式报错或没有可用的公式结果' if cell and (cell.kind=='e' or cell.formula) else '没有填写' if raw is None or isinstance(raw,str) and not raw.strip() else '不是可计算的数字'
                notes.append(f'{self.field(col)}（{col}{self.row or ""}）{state}')
            return '、'.join(notes)
        if '合同成对空白' in reason or '合约输入存在未确认空白' in reason:
            return '部分合同记录的电量和电费同时为空，或只填了一项；这次只把量和电费都齐全的记录加入计算'
        if '部分量价或成交额空白' in reason:return '部分时段缺少电量、电价或合同成交电费，这次只汇总输入齐全的时段'
        if '没有完整' in reason:return '没有找到所需字段都齐全的记录，暂时算不出可比较的值'
        if '价格处理' in reason:return '上传的电价是否已经完成结算价格处理还没有确认，这次按文件中已有的价格计算，价格处理系数本次按 1 计（未作调整）'
        keys=[label for key,label in PARAMETERS.items() if key in reason]
        if keys:return '还没有提供或确认'+'、'.join(keys)
        if '输出精度' in reason:return '还没有确认结果需要保留几位小数，这次先按未另行舍入的比值比较'
        if '零分母' in reason or 'H真实零' in reason:return '计算时需要作为除数的电量为零，无法继续做除法'
        if '分时集合' in reason or '时点集合' in reason:return '本月的分时记录有缺失、重复或冲突，暂时不能按完整月份计算'
        if '无匹配' in reason or '缺本月源明细' in reason:return '按本主体编码和结算月份，没有在复核依据表中找到对应记录'
        if '全侧' in reason or '全省合同范围' in reason:return '目前还没有确认资料是否覆盖本项要求的全部主体及合同范围'
        if '绿电合同范围' in reason:return '还没有确认绿电合同是否属于同一月份、同一批次及相同的调整范围'
        if '费用代码映射' in reason:return '购电费具体包含哪些收费项目还没有确认，这次先按已有的11项费用合计比较'
        if '成交额是否' in reason:return '合同成交电费的归集方式还没有确认，这次按已有记录计算'
        if '主体月存在多行' in reason:return '同一主体在本月有多行记录，还没有确认这些行应如何分别计算'
        if 'B主体编码为空' in reason:return '原表的主体编码没有填写，无法找到对应主体'
        if 'F月份' in reason:return '原表的结算月份为空、无法识别，或与本次选择的月份不同'
        if '主体名称或类型冲突' in reason:return '复核依据表中同一主体的名称或类型存在不同记录，需要先核实'
        if '缺营销月度计量' in reason:return '没有提供本月营销系统的计量电量，这次只核对原表中相关电量能否相互对上'
        if '反算价格' in reason:return '得到的是用电费除以电量倒算出的单价，与原表的电费不能直接比较'
        if '未明确容差或尾差' in reason:return '算出的是汇总后的偏离量，需要结合尾差处理规则判断，不能直接当作原格的比对值'
        required=SOURCE_FIELDS.get(self.rule['id'])
        supplied=re.search(r'本文件未提供[：:]\s*([^。\n]+)',reason)
        if not required and supplied:required=supplied[1]
        return '上传的复核依据表没有提供'+required if required else f'本项所需的{self.rule["name"]}明细、计算定义或确认资料还不齐全'

    def observations(self):
        reasons=[]
        for reason in [self.ev.get('auxiliary_gap') or self.result.get('reason'),self.ev.get('source_gap'),self.ev.get('independent_gap')]:
            note=self.gap(reason)
            if note and note not in reasons:reasons.append(note)
            for condition in ('价格处理','输出精度','成交额是否'):
                if reason and condition in reason:
                    note=self.gap(condition)
                    if note not in reasons:reasons.append(note)
        pairs=[]
        for col,stats in self.ev.get('pairs',{}).items():
            if stats.get('double_blank'):pairs.append(f'{self.field(col,"load")}及对应电费有{stats["double_blank"]:,}对同时为空')
            if stats.get('single_missing'):pairs.append(f'{self.field(col,"load")}及对应电费有{stats["single_missing"]:,}对只填了一项')
        if pairs:reasons.append('具体来看，'+'，'.join(pairs))
        return '这次发现，'+'；'.join(reasons)+'。' if reasons else ''

    def method(self):
        col=self.rule['column'];check=self.result.get('check_type','')
        # 约定不核算的列（如属性）不再叙述取数与比对方法。
        if self.ev.get('not_checked'):
            return ''
        # 继承列不做独立复算：能勾稽的说明用报表内部关系，其余说明直接取原值。
        if check=='inherited':
            if self.ev.get('level')=='表内勾稽':
                return f"这项按报表内部勾稽关系复算：{self.ev.get('relation','')}。"
            return '这项在说明书 v2 中属于继承字段：直接取颗粒度表同名列的原值，本系统不做独立复算。'
        if check=='structure_identity' or col=='E' and self.ev.get('level')!='独立复算':
            text='按主体编码找到同一主体的记录，逐一对照名称、类型、属性和结算月份是否前后一致；这项是内容核对，不做电量或电费计算'
        elif check=='structure_sequence':text='检查序号有没有重复、有没有缺号，以及是否从1开始连续排列'
        elif check=='display_consistency':text='对照原表中同一结算月各行显示的月度交易均价，看它们是否相同'
        elif check=='adjustment_format':text='检查本格能否读取为数字，包括零和负数'
        elif check=='price_clue':text='用本项电费除以对应电量，得到一个供排查的单价'
        elif check=='allocation_diagnostic':text='把相关主体的分配结果相加，再与待分配的总额比较，查看是否留有差额'
        elif col=='K' and self.ev.get('price_fallback'):
            text=(f'本户实时电量合计为0，本次使用全市场实时加权均价'
                  f'{self.display(self.ev["weighted_price"])} 元/MWh，'
                  '用本行实际用电量减日清电量，再乘该均价并保留两位小数')
        elif self.ev.get('schema')=='sheet1-v2' and self.rule.get('calculation'):
            # 说明书 v2 任务优先用规则快照里的计算说明，避免沿用旧口径文案。
            text=self.rule['calculation']
        elif col in ('AL','AN','AP'):text='把对应项目各主体的回收费加总成资金池，再乘本主体的返还比例（本主体日清电量除以全侧主体的日清电量合计），保留两位小数后取负数'
        elif col in ('BO','BP','BQ'):text='把调整电费、日前电费、实时偏差电费、合约差价电费，以及回收、返还和调节的11项带符号金额相加，合计保留两位小数'
        else:
            independent=check in ('independent','available_value_comparison')
            text=(INDEPENDENT_METHODS if independent else REPORT_METHODS).get(col)
            if not text:return ''
        return ('这项本来要' if self.ev.get('comparison_unavailable') else '核对时，')+text.rstrip('。')+'。'

    def substitution(self):
        expr=_ARITHMETIC.get(self.rule['column'])
        if not expr or self.result.get('calculated') is None:return ''
        inputs=[ref for ref in self.ev.get('report_inputs',[]) if ref.startswith('report/'+self.sheet+'!')]
        if len(inputs)<2:return ''
        operands=[]
        for ref in inputs:
            address=ref.split('!',1)[1]
            c=re.match('[A-Z]+',address)[0]
            raw=value(self.report.get(self.row,{}),c)
            amount=self.number(raw) if raw is not None else None
            if amount is None:return ''
            operands.append((self.field(c),address,amount))
        if self.rule['column'] in _DIVISION and operands[-1][2]=='0':return ''
        filled=expr.format(*[o[2] for o in operands])
        parts='、'.join(f'{name}（{address}）={amount}' for name,address,amount in operands)
        unit=' '+self.result['unit'] if self.result.get('unit') else ''
        return f'代入核对：{parts}，{filled} = {self.display(self.result["calculated"])}{unit}。'

    def interval_sample(self):
        sample=self.ev.get('sample') or {}
        if not sample or self.result.get('calculated') is None:return ''
        col=self.rule['column']
        if col not in ('O','Q','W','AM'):return ''
        shown={}
        for c,v in (sample.get('inputs') or {}).items():
            text=self.number(v)
            if text is None:return ''
            shown[c]=text
        fee=self.number(sample.get('fee'))
        if fee is None:return ''
        k=sample.get('k');knote='' if k in (None,'1') else f'，再乘价格处理系数 {k}'
        two=lambda t:format(Decimal(t).quantize(Decimal('0.01')),'f')
        count=self.ev.get('record_count')
        tail=f'把{count:,}条时段' if isinstance(count,int) else '把全部时段'
        unit=' '+self.result['unit'] if self.result.get('unit') else ''
        if col=='O' and 'Y' in shown and 'Z' in shown:
            body=(f"日前电量 {shown['Y']}（保留四位小数）、日前电价 {shown['Z']}（保留两位小数{knote}），"
                  f"该时段电费 = {shown['Y']} × {shown['Z']} = {fee} 元")
        elif col=='Q' and {'Y','AA','AB'}<=shown.keys():
            dev=format((Decimal(shown['AA'])-Decimal(shown['Y'])).quantize(Decimal('0.0001')),'f')
            body=(f"实时电量 {shown['AA']}、日前电量 {shown['Y']}，偏差电量 = {shown['AA']} − {shown['Y']} = {dev}"
                  f"（各保留四位小数），实时电价 {shown['AB']}（保留两位小数{knote}），该时段电费 = {dev} × {shown['AB']} = {fee} 元")
        elif col=='W' and 'Z' in shown:
            fs=format(sum((Decimal(shown[c]) for c in FCOLS if c in shown),Decimal(0)),'f')
            qs=format(sum((Decimal(shown[c]) for c in QCOLS if c in shown),Decimal(0)),'f')
            body=(f"各合同项目电费合计 {fs}、电量合计 {qs}、日前电价 {shown['Z']}（保留两位小数{knote}），"
                  f"该时段差价电费 = {fs} − {qs} × {shown['Z']} = {fee} 元")
        elif col=='AM' and {'Y','AA','Z','AB'}<=shown.keys():
            body=(f"日前电量 {shown['Y']}、实时电量 {shown['AA']}，日前电价 {two(shown['Z'])}、实时电价 {two(shown['AB'])}{knote}，"
                  f"按日前电量 1.1 倍、0.9 倍的判断规则，该时段回收费 = {fee} 元")
        else:return ''
        return (f'代入核对：以「汇总」页签第 {sample.get("row")} 行为例，{body}；'
                f'{tail}同样算出的电费相加，合计保留两位小数，得到比对值 {self.display(self.result["calculated"])}{unit}。')

    def outcome(self):
        status=machine_status(self.result['status']);original=self.display(self.result.get('reported'));calculated=self.result.get('calculated')
        check=self.result.get('check_type','')
        unit=' '+self.result['unit'] if self.result.get('unit') else ''
        if check=='inherited' and calculated is None and self.ev.get('blank'):
            return (f'原表该格为空白，按本月无该项处理，因此本项结果为“一致”；'
                    '本系统未做独立复算，如需验证请补上传对应台账。')
        if self.ev.get('not_checked'):
            return (f'本项按约定不核算：{self.ev.get("note", "")}。'
                    '原表显示的属性值仅作展示，不参与一致/不一致判定，因此本项结论记为“一致”。')
        if self.ev.get('blank_report'):
            text = f'原表该格为空白，按本月无该项处理，本项不参与核验，结论记为“一致”。'
            if self.ev.get('computed_but_blank'):
                text += f'本次核算的参考值为{self.display(self.ev["computed_but_blank"])}{unit}，未与原表比对。'
            return text
        if result_evidence(self.result['status'], self.ev).get('comparison_unavailable'):
            return '上述输入缺失或无法参与计算，本项未得到可比较的核算结果，结论记为“不一致”；具体原因见上文，未生成差额。'
        if calculated is not None and status in ('一致','存在差异'):
            text=f'得到的比对值是{self.display(calculated)}{unit}，原表是{original}{unit}。'
            delta=self.number(self.ev.get('difference_text',self.result.get('difference')))
            if status=='一致':return text+('两者相同，本项结果为“一致”。' if self.result.get('difference') is None else '两者相同，差额为0，本项结果为“一致”。')
            if delta is not None:
                amount=Decimal(delta)
                text+=f'原表比计算结果{"多" if amount>0 else "少"}{self.number(abs(amount))}{unit}，'
            return text+'本项结果为“不一致”。'
        if status=='一致':return '上述内容检查已完成，所检查的内容符合要求，本项结果为“一致”。'
        if status=='存在差异':return '上述内容检查发现了不符合要求的情况，本项结果为“不一致”。'
        return '本项未得到可与原表比较的核算结果，结论记为“不一致”，请核对输入后重新核验。'


def plain_paragraphs(result, rule, locations, number):
    narrative=Narrative(result,rule,locations,number)
    return [text for text in [narrative.source(),narrative.observations(),narrative.method(),narrative.substitution(),narrative.interval_sample(),narrative.outcome()] if text]

"""R01–R72 handlers, including explicit evidence gaps and independent subchecks."""
from collections import Counter
from decimal import Decimal
from app.rules.engine import REGISTRY,Context,NA,MISSING,cell_value,numeric
from app.rules.numeric import rounded
from app.rules.monthly_comparison import LOGIC_HEADERS, MONTHLY_HEADERS, SHEET, number as monthly_number, worksheet_evidence
from app.ingest.excel import settlement_date
from app.rules.catalog import load
from decimal import ROUND_FLOOR

ZERO=Decimal(0)

def scale(c,col):
    if col not in c.diagnostics.get('comparison_scales',{}):raise ValueError(f'{col} 列没有可确定小数位数的数值样本')
    return c.diagnostics['comparison_scales'][col]

def divide(c,n,d,col):
    if d==0:raise ZeroDivisionError('真实零分母')
    return rounded(n/d,scale(c,col))

def available(c,cols=()):
    if c.a is None:raise ValueError('本主体在本月负荷汇总缺源，需凭证编号、月份和规则适用范围')
    bad=c.diagnostics['load']['quality_failures'].get(c.s['code'])
    if bad:raise ValueError('分时集合缺失、重复或冲突；停止受影响复算')
    if any(c.a.missing[x] for x in cols):raise ValueError('源字段 '+','.join(cols)+' 含空白或错误；不能补零')
    return c.a

def market(c):
    if not c.diagnostics.get('market_scope_confirmed'):raise ValueError('全市场范围尚未确认')
    if c.diagnostics['load']['quality_failures'] or c.diagnostics['load']['cross_month_rows'] or c.diagnostics['load']['duplicate_conflicts']:
        raise ValueError('全市场分时数据不完整或有冲突')
    # Aggregates are the entire uploaded load market, not the report subset.
    for a in c.all_aggregates.values():
        if len(a.identities)!=1 or next(iter(a.identities))[1] not in ('批发用户','售电公司'):
            raise ValueError('市场类型冲突或存在未确认的主体类型')
    return list(c.all_aggregates.values())

def scope_evidence(c,cols):
    return {'role':'load','sheet':'汇总','columns':list(cols),'market_scope':'负荷汇总全部批发用户和售电公司（业务已确认）','subject_count':len(c.all_aggregates),'record_count':sum(len(a.rows) for a in c.all_aggregates.values()),'selection':{'month':c.diagnostics['month'],'scope':'all'}}

def source_rule(rule,cols,places=None):
    def handler(c):c.source_sum(rule,cols,transform=(lambda x:rounded(x,places)) if places is not None else None)
    handler.__name__='rule_'+rule
    return handler

def missing_rule(rule,reason):
    def handler(c):c.missing(rule,reason,evidence={'required_source':c.rules[rule]['source'],'special_conditions':c.rules[rule]['special']})
    handler.__name__='rule_'+rule
    return handler

def r01(c):
    seq=c.v('A'); position=c.subject_rows.index(c.s['row'])+1
    counts=Counter(c.sequence_values)
    c.result('R01','sequence',Decimal(position),cols=('A',),reason='重复序号' if counts[seq]>1 else '')
    if counts[seq]>1 and c.output[-1]['status']=='一致':c.output[-1]['status']='存在差异'

def identity(c,rule,index):
    a=available(c)
    values={p[index] for p in a.identities}
    if len(values)!=1:raise ValueError('同编码源名称或类型存在多个候选，不能取第一条')
    c.result(rule,'identity',values.pop(),evidence={'role':'load','sheet':'汇总','columns':['A' if index==0 else 'C','B','D'],'record_count':len(a.rows)})

def r06(c):
    a=available(c)
    actual=settlement_date(c.v('F')).strftime('%Y-%m')
    c.result('R06','settlement_month',c.diagnostics['month'],cols=('F',),status='一致' if actual==c.diagnostics['month'] else '存在差异',reason='按结算日归月，次日零点不改变结算日归属')

def r07(c):
    c.result('R07','in_report',c.n('H')+c.n('AY')+c.n('BB'),cols=('H','AY','BB'),unit='MWh')
    c.missing('R07','表内勾稽不能证明来源；缺月度营销计量、普通及绿电追退补凭证','source_proof')

def r11(c):
    a=available(c,('AA','AB'))
    if a.sums['AA']==0:c.result('R11','weighted_price',status=NA,reason='实时电量汇总为真实零，实时加权均价不适用');return
    c.missing('R11','缺营销月度计量依据，不能生成调整电费修订值',evidence={'weighted_price_unrounded':str(a.rt_weighted/a.sums['AA']),'weighted_price_precision':'Decimal 65位工作精度，费用最终ROUND2位','source_columns':['AA','AB'],'record_count':len(a.rows)})

def r12(c):
    aa=market(c)
    if any(a.missing['AA'] for a in aa):raise ValueError('全市场实时电量含空白或错误')
    c.result('R12','market_sum',sum((a.sums['AA'] for a in aa),ZERO),unit='MWh',evidence=scope_evidence(c,('AA','C')))

def r13(c):
    cell=c.parameters.get('规则月结!D16')
    c.missing('R13','缺调度日前统一结算点结果的分时价格、月度权重及映射；原表 D16 仅是缓存对照',evidence={'comparison_location':'规则月结!D16','cached_value':str(cell.value) if cell else None,'evidence_level':'formula_cache'})

def r16(c):
    c.result('R16','in_report',c.n('I')-c.n('N'),cols=('I','N'),unit='MWh')
    a=available(c,('AA','Y'))
    c.result('R16','independent_source',a.sums['AA']-a.sums['Y'],unit='MWh',evidence={'role':'load','sheet':'汇总','columns':['AA','Y'],'record_count':len(a.rows),'selection':{'code':c.s['code'],'month':c.diagnostics['month']}})

def contract_quantity(a,cols):
    if any(a.missing[x] for x in cols):raise ValueError('七类合约所需电量字段含空白，须确认是否无交易；不补零')
    return sum((a.sums[x] for x in cols),ZERO)

def r23(c):
    a=available(c)
    if a.contract_missing:raise ValueError('七类合约量/费或日前价有空白/错误，缺无交易依据，不能独立复算合约差价')
    c.result('R23','quantity_price',rounded(a.contract_fee,2),unit='元',evidence={'role':'load','sheet':'汇总','columns':['G','J','AC','AF','AI','AL','AO','I','L','AE','AH','AK','AN','AQ','Z'],'record_count':len(a.rows),'parameter':{'location':'逻辑表!D2','value':str(c.param('逻辑表',2))}})

def month_end_row(c, columns):
    c.month_end.require_columns(SHEET, {column: MONTHLY_HEADERS[column] for column in columns})
    return c.month_end.subject(c.s['name'], c.s['code'])

def workbook_check(c, rule, compare):
    try:
        amount, evidence = compare()
    except ValueError as exc:
        c.missing(rule, str(exc), 'month_end_comparison')
        return
    unit = '元/MWh' if rule == 'R24' else '元'
    if amount is None:
        c.result(rule, 'month_end_comparison', status=NA, unit=unit, evidence=evidence,
                 reason='同主体合约量分母为零，统计均价不适用')
    else:
        c.result(rule, 'month_end_comparison', amount, unit=unit, evidence=evidence,
                 reason='月结工作簿对照，使用已保存的公式结果')

def r24(c):
    def compare():
        row = month_end_row(c, ('AH',))
        c.month_end.require_columns('逻辑表', LOGIC_HEADERS)
        stats = c.logic.by_name.get(row['name'])
        if stats is None:
            raise ValueError('逻辑表 N 列没有同名主体的 X/Y 记录')
        subject_ratio = stats.ratio()
        market_stat = c.logic.market
        try:
            market_ratio = market_stat.ratio()
        except ValueError:
            market_ratio = None
        market_cache = c.parameters.get('规则月结!D15')
        evidence = worksheet_evidence(('AH',), row, scope='subject_statistics',
            logic={'sheet':'逻辑表', 'match_column':'N', **stats.evidence()},
            market_statistics={'sheet':'逻辑表', **market_stat.evidence(),
                'ratio':str(market_ratio) if market_ratio is not None else None,
                'reference':'规则月结!D15', 'cache':str(market_cache.value) if market_cache else None})
        if subject_ratio is None:
            return None, evidence
        places = scale(c, 'X')
        cache = rounded(monthly_number(row, 'AH'), places)
        from_logic = rounded(subject_ratio, places)
        if cache != from_logic:
            raise ValueError(f"规则月结!AH{row['row']} 与逻辑表 X/Y 按报表精度复算不一致")
        return cache, evidence
    workbook_check(c, 'R24', compare)

def r25(c):
    a=available(c)
    value=rounded(contract_quantity(a,('G','AL')),4)+rounded(contract_quantity(a,('J','AC','AF','AO')),4)
    c.result('R25','net_contract',value,unit='MWh',evidence={'role':'load','sheet':'汇总','columns':['G','AL','J','AC','AF','AO'],'record_count':len(a.rows),'selection':{'code':c.s['code'],'month':c.diagnostics['month']}})

def ratio(c,rule,numerator,denominator,col,zero_na=False):
    n,d=c.n(numerator),c.n(denominator)
    if d==0:
        if zero_na:c.result(rule,'in_report',status=NA,reason='H为真实零；均价不适用',cols=(numerator,denominator));return
        c.result(rule,'in_report',ZERO,cols=(numerator,denominator),reason='分母真实零但合约非零：保留业务异常' if n else '真实零分母按原式返回零');return
    c.result(rule,'in_report',divide(c,n,d,col),cols=(numerator,denominator),evidence={'comparison_scale':scale(c,col),'rounding':'ROUND_HALF_UP'})

def r29(c):
    # D4 in the monthly sheet is a reference cache; the raw logic D4 is authoritative.
    original=c.parameters.get('逻辑表!D4')
    if not original or original.formula is not None:raise ValueError('逻辑表 D4 仅有缓存或缺失，需当月市场参考价依据')
    c.result('R29','monthly_parameter',c.param('逻辑表',4),unit='元/MWh',evidence={'role':'settlement','sheet':'逻辑表','location':'D4','monthly_reference':'规则月结!D4','value':str(original.value)})

def spot_pool(c):
    aa=market(c)
    if any(a.da_missing or a.rt_missing for a in aa):raise ValueError('全市场分时量价不完整')
    return sum((a.da+a.rt for a in aa),ZERO)

def r30(c):c.result('R30','market_recalculation',rounded(spot_pool(c)*c.param('规则月结',24),2),unit='元',evidence={**scope_evidence(c,('Y','AA','Z','AB')),'formula':'规则月结!D26 = ROUND(SUM(M:M,N:N)*D24,2)','ratio':str(c.param('规则月结',24))})
def r31(c):
    aa=market(c)
    if any(a.missing['AA'] for a in aa):raise ValueError('全市场实时电量有空白')
    q=sum((a.sums['AA'] for a in aa),ZERO)
    result=rounded(q*(c.param('规则月结',22)*c.param('逻辑表',3)+c.param('规则月结',23)*c.param('逻辑表',4)),2)
    c.result('R31','market_recalculation',result,unit='元',evidence={**scope_evidence(c,('AA',)),'parameters':{f'{s}!D{r}':str(c.param(s,r)) for s,r in [('规则月结',22),('规则月结',23),('逻辑表',3),('逻辑表',4)]}})
def r32(c):
    def compare():
        market(c)
        return c.month_end.market_amount(('M','N','O'))
    workbook_check(c, 'R32', compare)
    try:
        aa=market(c)
        if any(a.contract_missing for a in aa):raise ValueError('全市场合约量费存在空白，资金池不能由部分主体形成')
        total = spot_pool(c)+sum((a.contract_fee for a in aa),ZERO)
    except ValueError as exc:
        c.missing('R32', str(exc), 'market_recalculation')
        return
    c.result('R32','market_recalculation',total,unit='元',evidence=scope_evidence(c,('Y','AA','Z','AB','G','J','AC','AF','AI','AL','AO')))
def r33(c):c.result('R33','in_report',c.n('AD')+c.n('AE')-c.n('AF'),cols=('AD','AE','AF'),unit='元')
def r34(c):
    market(c)
    i,l=c.n('I'),c.n('L')
    if i==0:c.result('R34','in_report',ZERO,cols=('I','L'));return
    if l==0:raise ValueError('主体有电量而全市场分母为零，停止分配')
    ratio(c,'R34','I','L','AH')
def r36(c):
    c.result('R36','in_report',rounded(c.n('AG')*c.n('AH'),2),cols=('AG','AH'),unit='元')
    # An independent pool needs the contract inputs whose blanks cannot be treated as zero.
    market(c)
    if any(a.contract_missing for a in c.all_aggregates.values()):c.missing('R36','全市场合约量费空白；独立调节资金池尚不完整','independent_pool')
    else:
        a=available(c,('AA',));aa=market(c);q=sum((x.sums['AA'] for x in aa),ZERO)
        if q==0:raise ValueError('全市场分母为零')
        spot=spot_pool(c)
        expected_spot=rounded(spot*c.param('规则月结',24),2)
        contract=rounded(q*(c.param('规则月结',22)*c.param('逻辑表',3)+c.param('规则月结',23)*c.param('逻辑表',4)),2)
        pool=expected_spot+contract-spot-sum((x.contract_fee for x in aa),ZERO)
        c.result('R36','independent_pool',rounded(pool*a.sums['AA']/q,2),unit='元',evidence={**scope_evidence(c,('AA',)),'pool':str(pool)})

def green_quantity(contracts,special=False):
    """Pure allocation arithmetic after contract scope and allocation were supplied.

    The caller must supply disjoint provincial/interprovincial user allocations.
    """
    if special:
        return sum((sum((min(Decimal(x) for x in hour) for hour in contract),ZERO).to_integral_value(rounding=ROUND_FLOOR) for contract in contracts),ZERO)
    return sum((min(Decimal(x) for x in contract).to_integral_value(rounding=ROUND_FLOOR) for contract in contracts),ZERO)

def excess_fee(net,daily,upper,multiple,spot,monthly):
    if daily==0:ratio_value=ZERO
    else:ratio_value=net/daily
    q=rounded(net-upper*daily,3) if ratio_value>upper else ZERO
    return rounded(q*multiple*rounded(spot-monthly,2),2)

def annual_fee(annual,daily,lower,multiple,year_price,month_price):
    spread=year_price-month_price
    if spread<=0:return ZERO
    ratio_value=annual/daily if daily else ZERO
    q=rounded(lower*daily-annual,4) if ratio_value<lower else ZERO
    return rounded(q*multiple*spread,2) if ratio_value<lower else ZERO

def net_values(c,a):
    return rounded(contract_quantity(a,('G','AL')),4)+rounded(contract_quantity(a,('J','AC','AF','AO')),4)

def r37(c):
    def compare():
        cols = ('S','R','J','AD','V')
        row = month_end_row(c, cols)
        upper, multiplier, spot, monthly = (c.param(SHEET, n) for n in (11,13,5,4))
        ratio = monthly_number(row, 'S')
        qty = ZERO
        if ratio > upper:
            qty = rounded(monthly_number(row,'R') - upper * monthly_number(row,'J'), 3)
        price_spread = rounded(spot-monthly, 2)
        return rounded(qty * multiplier * price_spread, 2), worksheet_evidence(cols, row,
            excess_quantity=str(qty), price_spread=str(price_spread), upper_limit=str(upper), multiplier=str(multiplier),
            parameters=['规则月结!D11','规则月结!D13','规则月结!D5','规则月结!D4'])
    workbook_check(c, 'R37', compare)
    try:
        a=available(c,('AA',));net=net_values(c,a)
        amount=excess_fee(net,a.sums['AA'],c.param('规则月结',11),c.param('规则月结',13),c.param('规则月结',5),c.param('逻辑表',4))
    except ValueError as exc:
        c.missing('R37', str(exc), 'threshold')
        return
    c.result('R37','threshold',amount,unit='元',evidence={'scope':'subject','net':str(net),'daily':str(a.sums['AA']),'parameters':{f'规则月结!D{r}':str(c.param('规则月结',r)) for r in (11,13,5)},'monthly_reference':str(c.param('逻辑表',4))})

def r38(c):
    def compare():
        market(c)
        row = month_end_row(c, ('Q','Y'))
        pool, pool_evidence = c.month_end.market_amount(('V',))
        share = monthly_number(row, 'Q')
        return -rounded(pool * share, 2), worksheet_evidence(('Q','Y'), row,
            market_pool=pool_evidence, pool=str(pool), share=str(share))
    workbook_check(c, 'R38', compare)
    try:
        refund(c, 'R38', 'excess')
    except ValueError as exc:
        c.missing('R38', str(exc), 'market_allocation')
def r39(c):
    a=available(c)
    if a.recovery_missing:raise ValueError('分时量价或逻辑表 D7/D8/D9 参数不完整')
    c.result('R39','interval_recalculation',rounded(a.recovery,2),unit='元',evidence={'role':'load','sheet':'汇总','columns':['Y','AA','Z','AB'],'record_count':len(a.rows),'selection':{'code':c.s['code'],'month':c.diagnostics['month']},'parameters':{f'逻辑表!D{r}':str(c.param('逻辑表',r)) for r in (2,7,8,9)}})
def r41(c):
    # The price condition alone resolves the zero branch when annual <= monthly.
    y,m=c.param('逻辑表',3),c.param('逻辑表',4)
    if y<=m:result=ZERO
    else:
        a=available(c,('AA',));annual=rounded(contract_quantity(a,('G','AL')),4)
        result=annual_fee(annual,a.sums['AA'],c.param('规则月结',18),c.param('规则月结',19),y,m)
    c.result('R41','annual_threshold',result,unit='元',evidence={'annual_price':str(y),'monthly_price':str(m),'price_spread':str(y-m),'condition':'年度参考价须高于月度参考价'})
def refund(c,rule,which):
    aa=market(c);a=available(c,('AA',))
    if any(x.missing['AA'] for x in aa):raise ValueError('全市场实时电量不完整，停止分配')
    total_q=sum((x.sums['AA'] for x in aa),ZERO)
    if total_q==0:raise ValueError('全市场分母为零，停止分配')
    if which=='excess':
        pool=sum((excess_fee(net_values(c,x),x.sums['AA'],c.param('规则月结',11),c.param('规则月结',13),c.param('规则月结',5),c.param('逻辑表',4)) for x in aa),ZERO)
    elif which=='recovery':
        if any(x.recovery_missing for x in aa):raise ValueError('全市场日前实时回收数据不完整')
        pool=sum((x.recovery for x in aa),ZERO)
    else:
        y,m=c.param('逻辑表',3),c.param('逻辑表',4)
        pool=ZERO if y<=m else sum((annual_fee(rounded(contract_quantity(x,('G','AL')),4),x.sums['AA'],c.param('规则月结',18),c.param('规则月结',19),y,m) for x in aa),ZERO)
    result=-rounded(pool*(a.sums['AA']/total_q if a.sums['AA'] else ZERO),2)
    c.result(rule,'market_allocation',result,unit='元',evidence={**scope_evidence(c,('AA',)),'pool_type':which,'pool':str(pool),'subject_q':str(a.sums['AA']),'market_q':str(total_q)})

def fees(c,rule):
    cols=('K','O','Q','W','AM','AK','AO','AN','AL','AP','AJ')
    try:partial=sum((c.n(x) for x in cols),ZERO)
    except ValueError:partial=None
    c.missing(rule,'缺本列费用代码包含/排除及正负方向映射；可比基础分项不能作为最终购电费',evidence={'comparable_base_components':list(cols),'comparable_base_sum':str(partial) if partial is not None else None,'excluded_refunds':rule=='R68','required_mapping':c.rules[rule]['source']})

def average(c,rule,fee,col):
    ratio(c,rule,fee,'H',col,zero_na=True)
    if c.n('H')!=0:c.missing(rule,'缺对应费用组成映射及营销月度计量来源；表内均价勾稽不证明金额正确','source_proof')

REGISTRY.update({
 'R01':r01,'R03':lambda c:identity(c,'R03',0),'R04':lambda c:identity(c,'R04',1),'R06':r06,'R07':r07,'R11':r11,'R12':r12,'R13':r13,'R16':r16,
 'R18':source_rule('R18',('AC',)),'R19':missing_rule('R19','缺买入合同成交金额与负荷 AE 电费的口径确认及合同明细；不能把差价结算费当成交金额'),
 'R20':source_rule('R20',('AF',)),'R21':missing_rule('R21','缺卖出合同成交金额与负荷 AH 电费的口径确认及合同明细；需统一卖出量费符号'),
 'R22':source_rule('R22',('G','J','AC','AF','AI','AL','AO')),'R23':r23,'R24':r24,'R25':r25,'R26':lambda c:ratio(c,'R26','Y','I','Z'),
 'R27':source_rule('R27',('G','AL'),4),'R28':lambda c:ratio(c,'R28','AA','I','AB'),'R29':r29,'R30':r30,'R31':r31,'R32':r32,'R33':r33,'R34':r34,
 'R35':missing_rule('R35','缺调节机制结算明细：主体编码、月份、机制电量及导出字段映射；不将 AI 直接等同 I 或日清量'),
 'R36':r36,'R37':r37,'R38':r38,'R39':r39,'R40':lambda c:refund(c,'R40','recovery'),'R41':r41,'R42':lambda c:refund(c,'R42','annual'),
 'R43':source_rule('R43',('AL','AO')),
 'R44':missing_rule('R44','缺省间绿电合同编号、类型、分解量、机制外发电分配及用户用电分配；普通逐合同INT，特殊小时三取小后月累计取整'),
 'R45':missing_rule('R45','缺逐笔省间合同权益结算量与环境权益单价；电能量价不能替代权益价'),
 'R46':source_rule('R46',('AI',)),
 'R47':missing_rule('R47','缺省内绿电合同编号、类型及三项分配量；需先扣省间已分配用户用电量，普通逐合同INT，特殊小时月累计取整'),
 'R48':missing_rule('R48','缺逐笔省内合同权益结算量与环境权益单价'),
 'R49':missing_rule('R49','缺合同编号、分解合同量及已结算环境权益量；偏差不等同责任补偿量'),
 'R50':missing_rule('R50','缺绿电合同补偿条款、责任方、偏差量、适用参数、支付方向及入账月份，不能生成统一补偿金额'),
 'R67':lambda c:fees(c,'R67'),'R68':lambda c:fees(c,'R68'),'R69':lambda c:fees(c,'R69'),
 'R70':lambda c:average(c,'R70','BO','BR'),'R71':lambda c:average(c,'R71','BP','BS'),'R72':lambda c:average(c,'R72','BQ','BT')})

for index in range(51,67):
    rule=f'R{index:02}'
    gap='缺正式追退补逐笔凭证、主体编码、业务月份、入账月份、项目/费用代码和带符号量费，项目：'+load()['rules'][index-1]['name']
    if index==52:gap+='；另缺历史业务月主体实时加权价、适用类别及差错原因分支，不能套本期价格'
    if index in (53,63):gap+='；另缺对应2023/2024专项通知与分配清单'
    if index in (54,55,64,65):gap+='；需确认 BC/BL/BM 包含关系，避免重复计入'
    REGISTRY[rule]=missing_rule(rule,gap)

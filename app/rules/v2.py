"""Sheet1 B:N policy, implemented as named computations, never evaluated text.

Available values can be compared without becoming independent dependencies.
No report cell enters compute().
"""
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from app.rules.catalog import load
from app.rules.numeric import rounded, exact_db, report_cell_format
from app.rules.engine import PASS, DIFF, MISSING, NOT_RUN, cell_value, numeric
from app.ingest.probe import read_report_month
from app.services.importer_v2 import PAIRS, QCOLS

D=Decimal

@dataclass
class Value:
    amount: object = None
    reason: str = ''
    evidence: dict = field(default_factory=dict)
    comparable: bool = True
    @property
    def formal(self):return self.amount is not None and not self.reason

def db_number(v):
    if not isinstance(v,D):return None
    try:return exact_db(v)
    except ValueError:return None

def divide(a,b):
    if b==0:raise ValueError('真实零分母，不生成均价')
    return a/b

class Computation:
    def __init__(self,aggregates,diag):
        self.aggregates=aggregates;self.diag=diag;self.options=diag.get('conditions',{});self.cache={}
        self.market_codes=[c for c,a in aggregates.items() if len(a.identities)==1 and next(iter(a.identities))[1] in ('批发用户','售电公司')]

    def param(self,key):
        p=self.options.get('parameters',{}).get(key)
        if not p or not p.get('source') or p.get('month')!=self.diag['month']:
            raise ValueError('缺已确认本月参数：'+key)
        return D(p['value'])

    def scope_reason(self,province=False):
        if not self.options.get('province_scope_confirmed' if province else 'market_scope_confirmed'):
            return '全省合同范围、方向及去重未确认' if province else '全侧范围未经正式确认；仅文件内统计'
        if not self.market_codes or set(self.aggregates)!=set(self.market_codes):return '存在类型冲突或不明类型，范围不足'
        if self.diag['load'].get('quality_failures'):return '全侧存在分时集合缺失、重复或冲突'
        return ''

    def paired(self,a,qs):
        ev={'pairs':{q:{k:str(v) if isinstance(v,D) else v for k,v in a.pairs[q].items()} for q in qs}}
        gaps=[q for q in qs if a.pairs[q]['double_blank'] or a.pairs[q]['single_missing']]
        reason='合同成对空白尚未确认无交易，或量费单边缺失；按完整配对记录计算' if gaps else ''
        return reason,ev

    def compute(self,code,col):
        key=('@market' if col in ('L','M','X','AD','AE','AF') else code,col)
        if key in self.cache:return self.cache[key]
        try:v=self._compute(code,col)
        except (ValueError,KeyError,ArithmeticError) as e:
            a=self.aggregates.get(code)
            ev={'parameter_confirmation':self.options.get('parameters',{})}
            if a:
                ev.update(role='load',sheet='汇总',record_count=len(a.rows),selection={'code':code,'month':self.diag['month']},
                          missing_columns={c:{'count':len(rows),'first_rows':rows[:10]} for c,rows in a.missing.items() if rows},
                          parameter_clues=self.diag.get('parameter_clues',{}))
            if key[0]=='@market':ev.update(role='load',sheet='汇总',selection={'scope':'all','month':self.diag['month']},record_count=sum(len(ag.rows) for ag in self.aggregates.values()))
            v=Value(reason=str(e),evidence=ev)
        self.cache[key]=v
        return v

    def _compute(self,code,col):
        a=self.aggregates.get(code)
        if a is None:return Value(reason='load/汇总按主体编码和结算月无匹配；缺本月源明细或限定范围的正式凭证')
        segments=[]
        for row in a.rows:
            if segments and row==segments[-1][1]+1:segments[-1][1]=row
            else:segments.append([row,row])
        ev=dict(role='load',sheet='汇总',record_count=len(a.rows),selection={'code':code,'month':self.diag['month']},
                source_rows=a.rows[:10],row_segments=segments, parameter_clues=self.diag.get('parameter_clues',{}))
        if col not in ('B','C','D','F') and self.diag['load'].get('quality_failures',{}).get(code):
            return Value(reason='分时集合不完整、重复或冲突；禁止生成确定值',evidence={**ev,'quality':self.diag['load']['quality_failures'][code]})
        if len(a.identities)!=1:return Value(reason='源主体名称或类型冲突；需按有效期核实',evidence=ev)
        name,kind=next(iter(a.identities))
        def strict(cols):
            ev['columns']=list(cols)
            gaps={c:{'count':len(a.missing[c]),'first_rows':a.missing[c][:10]} for c in cols if a.missing[c]}
            if gaps:
                ev['missing_columns']=gaps
                raise ValueError('源字段空白、公式缓存或错误；禁止补零：'+','.join(gaps))
            return sum((a.sums[c] for c in cols),D(0))
        def dependency(c):
            v=self.compute(code,c)
            if not v.formal:raise ValueError(f'依赖核算{c}：{v.reason}')
            return v.amount
        def pooled(c):
            vals=[self.compute(k,c) for k in self.market_codes]
            reasons=[v.reason for v in vals if not v.formal]
            if reasons:raise ValueError('全侧依赖核算'+c+'：'+'；'.join(dict.fromkeys(reasons)))
            return sum((v.amount for v in vals),D(0))
        def market_value(v):
            ev.update(selection={'scope':'all','month':self.diag['month']},subject_count=len(self.market_codes),record_count=sum(len(self.aggregates[k].rows) for k in self.market_codes))
            ev.pop('source_rows',None)
            ev.pop('row_segments',None)
            if not self.market_codes:return Value(reason='未找到可计算的全侧主体记录',evidence=ev)
            return Value(v,self.scope_reason(),ev)
        if col=='B':return Value(code,evidence=ev)
        if col=='C':return Value(name,evidence=ev)
        if col=='D':return Value(kind,evidence=ev)
        if col=='F':return Value(self.diag['month'],evidence=ev)
        if col=='I':return Value(rounded(strict(('AA',)),4),evidence=ev)
        if col=='N':return Value(strict(('Y',)),evidence=ev)
        if col=='P':return Value(strict(('AA',))-strict(('Y',)),evidence={**ev,'columns':['AA','Y']})
        if col=='L':return market_value(pooled('I'))
        if col in ('R','S','T','U','V','Y','AA','AQ','AT','X'):
            qs={'R':('AC',),'S':('AC',),'T':('AF',),'U':('AF',),'V':QCOLS,'Y':('G','AL','J','AC','AF','AO'),
                'AA':('G','AL'),'AQ':('AL','AO'),'AT':('AI',),'X':('G','J','AC','AF')}[col]
            reason,stats=self.paired(a,qs);ev.update(stats,columns=[c for q in qs for c in next(p for p in PAIRS if p[0]==q)])
            if col!='X' and not any(a.pairs[q]['valid'] for q in qs):
                return Value(reason='没有完整配对记录，无法计算可比较数值',evidence=ev)
            qsum=lambda cs:sum((a.pairs[q]['q'] for q in cs),D(0))
            if col in ('S','U'):
                p=a.pairs[qs[0]]
                if not p['valid']:return Value(reason='全部配对量费空白或无有效配对，未确认无交易',evidence=ev)
                if not p['q']:return Value(reason='有效配对电量合计真实零分母，不生成均价',evidence=ev)
                v=p['amount']/p['q']
            elif col=='Y':v=rounded(qsum(('G','AL')),4)+rounded(qsum(('J','AC','AF','AO')),4)
            elif col=='AA':v=rounded(qsum(qs),4)
            elif col=='X':
                allpairs=[ag.pairs[q] for ag in self.aggregates.values() for q in qs]
                if not any(p['valid'] for p in allpairs):return Value(reason='没有完整配对记录，无法计算可比较数值',evidence=ev)
                v=divide(sum((p['amount'] for p in allpairs),D(0)),sum((p['q'] for p in allpairs),D(0)))
                gaps=any(p['double_blank'] or p['single_missing'] for p in allpairs)
                reason='；'.join(filter(None,[self.scope_reason(True),'全省合约输入存在未确认空白' if gaps else '']))
                ev.update(selection={'scope':'all','month':self.diag['month']})
                ev['record_count']=sum(len(ag.rows) for ag in self.aggregates.values());ev.pop('source_rows',None);ev.pop('row_segments',None)
            else:v=qsum(qs)
            return Value(v,reason,ev)
        if col in ('Z','AB'):
            den=dependency('I');num=dependency('Y' if col=='Z' else 'AA')
            if den==0:
                return Value(D(0),evidence={**ev,'business_anomaly':'日清真实零且合约非零' if num!=0 else ''})
            return Value(num/den,evidence=ev)
        if col=='AH':
            i=dependency('I')
            if i==0:return Value(D(0),evidence=ev)
            return Value(divide(i,dependency('L')),evidence=ev)
        if col in ('O','Q','W','AM'):
            ev.update(columns={'O':['Y','Z'],'Q':['Y','AA','AB'],'W':[c for p in PAIRS for c in p]+['Z'],'AM':['Y','AA','Z','AB']}[col],
                      price_state=self.options.get('price_state','unknown'),rounding='量4位、价2位、逐时费2位、月累计2位',
                      sample=a.samples.get(col))
            if a.metric_missing[col]:
                ev['missing_count']=len(a.metric_missing[col]);ev['missing_examples']=a.metric_missing[col][:10]
                if len(a.metric_missing[col])==len(a.rows):return Value(reason='没有完整量价或成交额记录，无法计算可比较数值',evidence=ev)
            v=rounded(a.metrics[col],2)
            reasons=[]
            if a.metric_missing[col]:reasons.append('部分量价或成交额空白；按完整记录计算')
            if self.options.get('price_state','unknown')=='unknown':reasons.append('价格处理状态未确认，按上传价格计算；k未默认生效')
            if col=='W' and not self.options.get('contract_amount_confirmed'):reasons.append('成交额是否为结算前合同归集尚未确认')
            return Value(v,'；'.join(reasons),ev)
        if col=='M':
            den=sum((ag.metrics['rounded_da'] for k,ag in self.aggregates.items() if k in self.market_codes),D(0))
            return market_value(divide(pooled('O'),den))
        if col=='AC':return Value(self.param('monthly_price'),evidence=ev)
        if col=='AD':return market_value(rounded((pooled('O')+pooled('Q'))*D('.10'),2))
        if col=='AE':return market_value(rounded(dependency('L')*(D('.60')*self.param('annual_price')+D('.30')*self.param('monthly_price')),2))
        if col=='AF':return market_value(pooled('O')+pooled('Q')+pooled('W'))
        if col=='AG':return Value(dependency('AD')+dependency('AE')-dependency('AF'),evidence=ev)
        if col=='AJ':return Value(rounded(dependency('AG')*dependency('AH'),2),evidence=ev)
        if col in ('AK','AO'):
            # Read parameters first: a missing month price cannot select a zero branch.
            month_price=self.param('monthly_price')
            if col=='AK':
                spot=self.param('spot_price');upper=self.param('contract_upper');multiple=self.param('contract_multiple')
                ratio=dependency('Z');y=dependency('Y');i=dependency('I')
                v=rounded((rounded(y-upper*i,3) if ratio>upper else D(0))*multiple*rounded(spot-month_price,2),2)
            else:
                annual=self.param('annual_price');ratio=dependency('AB');i=dependency('I');annual_q=dependency('AA')
                v=rounded(rounded(D('.60')*i-annual_q,4)*D('1.05')*(annual-month_price),2) if ratio<D('.60') and annual>month_price else D(0)
            return Value(v,evidence=ev)
        if col in ('AL','AN','AP'):
            source={'AL':'AK','AN':'AM','AP':'AO'}[col]
            return market_value(-rounded(pooled(source)*dependency('AH'),2))
        raise ValueError('规则未声明独立可计算输入')

class Reviewer:
    def __init__(self,tid,subjects,comp,diag):
        self.tid=tid;self.subjects=subjects;self.comp=comp;self.diag=diag;self.rules=diag.get('catalog',load())['rules'];self.out=[]
        self.by_code=Counter(s['code'] for s in subjects)
    def emit(self,s,r,check,v,cols=(),level='独立复算',boolean=False):
        row=s['row'];col=r['column'];raw=s['cells'].get(col,{})
        ev=dict(schema='sheet1-v2',level=level,difference_direction='reported - expected',
                rule_source=f"rules/Sheet1!E{r['source_row']}:N{r['source_row']}",target=f'report/sheet1!{col}{row}',
                report_inputs=[f'report/sheet1!{c}{row}' for c in cols],month=self.diag['month'],
                executed_formula=r['formula'] if level=='独立复算' else r['auxiliary_formula'],boundary=r['special'] if level=='独立复算' else r['boundary'])
        ev.update(v.evidence)
        comparable=v.amount is not None and v.comparable
        reason=v.reason;expected=v.amount if comparable else None;diff=None
        precision=report_cell_format(raw)
        scale=precision['places'] if precision is not None else None
        if not boolean and scale is not None:
            ev['comparison_reported']=format(rounded(D(raw['value']),scale),'f')
            ev['output_precision']={**precision,'basis':'report_cell_format',
                                    'rounding':'ROUND_HALF_UP','unrounded':str(expected) if isinstance(expected,D) else None,
                                    'reported_value':raw['value'],
                                    'source':{'role':'report','sheet':'sheet1','address':f'{col}{row}'}}
        if isinstance(expected,D) and not boolean and scale is not None:
            expected=rounded(expected,scale)
            ev['executed_formula']+=f"\n最终核算值=ROUND(上述计算结果,{scale})；差额=原值−最终核算值"
        if comparable and reason:
            ev.update(source_gap=reason,comparison_basis='available_values')
            reason=''
            if check=='independent':
                check='available_value_comparison';level='已有数据核验';ev['level']=level
                ev['independent_gap']=v.reason
        status=MISSING
        if not reason and expected is not None:
            try:
                original=read_report_month(raw.get('value')) if col=='F' and level=='独立复算' else cell_value(s['cells'],col)
                if boolean:status=PASS if expected else DIFF;expected=None
                else:
                    if isinstance(expected,D) and not isinstance(original,D):raise ValueError('原格不是数值')
                    if isinstance(expected,D) and scale is not None:
                        original=rounded(original,scale)
                        ev['comparison_reported']=format(original,'f')
                    status=PASS if original==expected else DIFF
                    if isinstance(expected,D):
                        delta=original-expected
                        if scale is not None:delta=rounded(delta,scale)
                        diff=db_number(delta)
                        ev['difference_text']=format(delta,'f')
            except ValueError as e:reason=str(e)
        if not comparable and v.amount is not None:ev['candidate']=format(v.amount,'f') if isinstance(v.amount,D) else str(v.amount)
        if col=='J':ev['independent_gap']='缺营销月度计量，独立缺口见R08；本项仅检查H/I/J关系'
        ev['comparison_label']='独立复算一致' if level=='独立复算' and status==PASS else '仅表内勾稽一致' if level=='表内勾稽' and status==PASS else level+'一致' if status==PASS else ''
        if ev.get('comparison_basis')=='available_values' and status in (PASS,DIFF):
            ev['comparison_label']=level+('一致' if status==PASS else '不一致')
        quantity_columns=('G','H','I','J','N','P','R','T','V','Y','AA','AI','AQ','AR','AT','AU','AW','AY','BB')
        price_columns=('M','S','U','X','AC','BR','BS','BT')
        unit='' if boolean or col in ('A','B','C','D','E','F') else 'MWh' if col in quantity_columns else '元/MWh' if col in price_columns else '比例' if col in ('Z','AB','AH') else '元'
        self.out.append(dict(task_id=self.tid,sheet='sheet1',row=row,column=col,code=s['code'],rule_id=r['id'],check_type=check,
            reported=str(raw.get('value')) if raw.get('value') is not None else None,calculated=str(expected) if expected is not None else None,
            reported_numeric=db_number(D(raw['value'])) if raw.get('kind')=='n' and raw.get('value') is not None else None,
            calculated_numeric=db_number(expected),difference=diff,unit=unit,
            status=status,reason=reason,evidence=ev))
    def scope(self):
        reason=self.comp.scope_reason()
        if reason:raise ValueError(reason)
        if any(n!=1 for n in self.by_code.values()):raise ValueError('主体多行，合法子维度及粒度尚待确认；不能重复累计')
        rows=[s for s in self.subjects if s['code'] in self.comp.market_codes]
        if {s['code'] for s in rows}!=set(self.comp.market_codes):raise ValueError('报表缺全侧主体，不能据部分范围判全侧正确')
        return rows
    def aux(self,s,r):
        col=r['column'];cols=();check='auxiliary_relation';level='表内勾稽';ev={}
        n=lambda c:numeric(s['cells'],c)
        try:
            # Reverse views are evidence references, never duplicate approval rows.
            if col in ('B','C','D','F','H','I','N','Y','AA','AT') or '沿用原G' in r['auxiliary_formula'] or '沿用原G列' in r['auxiliary_formula']:
                return
            if col=='A':
                seq=[cell_value(x['cells'],'A') for x in self.subjects]
                ev={'baseline_sequence':sorted(set(self.by_code)).index(s['code'])+1,'actual_rows':[x['row'] for x in self.subjects],
                    'missing_numbers':[str(x) for x in set(map(D,range(1,len(seq)+1)))-set(seq)]}
                v=Value(len(set(seq))==len(seq) and set(seq)==set(map(D,range(1,len(seq)+1))),evidence=ev);cols=('A','B','F');check='structure_sequence'
                return self.emit(s,r,check,v,cols,'结构核验',True)
            if col=='E':
                peers=[x for x in self.subjects if x['code']==s['code']]
                vals={tuple(cell_value(x['cells'],c) for c in ('C','D','E','F')) for x in peers}
                return self.emit(s,r,'structure_identity',Value(len(vals)==1),('B','C','D','E','F'),'结构核验',True)
            if col=='G':cols=('H','AY','BB');v=sum((n(c) for c in cols),D(0))
            elif col=='J':cols=('H','I');v=n('H')-n('I')
            elif col=='P':cols=('I','N');v=n('I')-n('N')
            elif col=='V':
                cols=('Y','AT');v=n('Y')+n('AT');ev['group_rounding_note']='Y分组ROUND4，偏离量仅定位关系，不能确定错误字段'
            elif col in ('Z','AB'):
                numerator='Y' if col=='Z' else 'AA';cols=(numerator,'I');den=n('I');num=n(numerator);v=D(0) if den==0 else num/den
                if den==0 and num!=0:ev['business_anomaly']='日清真实零且合约非零'
            elif col in ('L','M','AD','AF'):
                rows=self.scope();level='跨主体勾稽';ev['participants']=[f"report/sheet1!{r['column']}{x['row']}" for x in rows]
                total=lambda cs:sum((numeric(x['cells'],c) for x in rows for c in cs),D(0))
                cols={'L':('I',),'M':('O','N'),'AD':('O','Q'),'AF':('O','Q','W')}[col]
                if col=='L':v=total(('I',))
                elif col=='M':
                    v=divide(total(('O',)),total(('N',)))
                elif col=='AD':v=rounded(total(cols)*D('.10'),2)
                else:v=total(cols)
            elif col=='AC':
                vals={cell_value(x['cells'],'AC') for x in self.subjects if read_report_month(x['cells'].get('F',{}).get('value'))==self.diag['month']}
                return self.emit(s,r,'display_consistency',Value(len(vals)==1,evidence={'values':sorted(map(str,vals))}),('AC',),'跨主体勾稽',True)
            elif col=='AE':
                cols=('L','AC');official=self.comp.param('monthly_price')
                if n('AC')!=official:raise ValueError('AC参数未独立验证，与正式月价不符')
                v=rounded(n('L')*(D('.60')*self.comp.param('annual_price')+D('.30')*n('AC')),2)
            elif col=='AG':cols=('AD','AE','AF');v=n('AD')+n('AE')-n('AF')
            elif col=='AH':cols=('I','L');v=D(0) if n('I')==0 else divide(n('I'),n('L'))
            elif col=='AJ':cols=('AG','AH');v=rounded(n('AG')*n('AH'),2)
            elif col in ('AL','AN','AP'):
                rows=self.scope();source={'AL':'AK','AN':'AM','AP':'AO'}[col];cols=(source,'AH');pool=sum((numeric(x['cells'],source) for x in rows),D(0));v=-rounded(pool*n('AH'),2)
                ev['pool_balance']=str(pool+sum((numeric(x['cells'],col) for x in rows),D(0)))
                ev['pool']='report/'+source;level='跨主体勾稽'
            elif col in ('AK','AO'):
                cols=('Y','I') if col=='AK' else ('AA','I');i=n('I');q=n(cols[0]);ratio=D(0) if i==0 else q/i
                p=self.comp.param('monthly_price')
                if col=='AK':
                    upper=self.comp.param('contract_upper');multiple=self.comp.param('contract_multiple');spot=self.comp.param('spot_price')
                    v=rounded((rounded(q-upper*i,3) if ratio>upper else D(0))*multiple*rounded(spot-p,2),2)
                else:
                    annual=self.comp.param('annual_price')
                    v=rounded(rounded(D('.60')*i-q,4)*D('1.05')*(annual-p),2) if ratio<D('.60') and annual>p else D(0)
            elif col=='K':
                cols=('J',);a=self.comp.aggregates.get(s['code']);self.comp.compute(s['code'],'I')
                if not a or a.metric_missing['weighted_rt'] or a.missing['AA']:raise ValueError('缺有效基础AA/AB量价')
                if self.diag['load'].get('quality_failures',{}).get(s['code']):raise ValueError('基础AA/AB时点集合不完整或重复，停止加权价核验')
                v=rounded(n('J')*divide(a.metrics['weighted_rt'],a.sums['AA']),2)
                if self.comp.options.get('price_state','unknown')=='unknown':return self.emit(s,r,'mixed_adjustment',Value(v,'价格处理未确认；按上传价格计算'),cols,'混合核验')
                level='混合核验'
            elif col in ('AR','AU','AW'):
                cols={'AR':('AQ',),'AU':('AT',),'AW':('AQ','AT','AR','AU')}[col]
                if not self.comp.options.get('green_scope_confirmed'):raise ValueError('绿电合同范围、业务月、批次和尾差调整尚未确认')
                if col=='AW':v=n('AQ')+n('AT')-n('AR')-n('AU')
                else:return self.emit(s,r,'green_bound',Value(D(0)<=n(col)<=n(cols[0])),cols+ (col,),level,True)
            elif col in ('AS','AV','AX'):
                qty={'AS':'AR','AV':'AU','AX':'AW'}[col];cols=(col,qty);v=divide(n(col),n(qty))
                return self.emit(s,r,'price_clue',Value(v,'反算价格仅供排查；不能证明合同价或补偿额',comparable=False),cols,'排查线索')
            elif col in ('BO','BP','BQ'):
                cols=('K','O','Q','W','AM','AK','AO','AN','AL','AP','AJ');v=rounded(sum((n(c) for c in cols),D(0)),2)
                return self.emit(s,r,'fee_combination_clue',Value(v,'本列费用代码映射未确认；按11项基础组合比较，BP排除退补'),cols,'表内勾稽')
            elif col in ('BR','BS','BT'):
                fee={'BR':'BO','BS':'BP','BT':'BQ'}[col];cols=(fee,'H');h=n('H')
                if h==0:raise ValueError('H真实零；本列零分母分支未确认，不能回退I或置零')
                v=n(fee)/h
            elif 51<=int(r['id'][1:])<=66:
                # A numeric zero is a valid format, never proof of no adjustment.
                numeric(s['cells'],col)
                return self.emit(s,r,'adjustment_format',Value(True,evidence={'business_month':self.diag['month'],'boundary':'只验证数值格式；缺逐笔期间、更正版本及重复凭证'}),(col,'B','F'),'结构核验',True)
            else:return
            self.emit(s,r,check,Value(v,evidence=ev),cols,level)
        except (ValueError,KeyError,ArithmeticError) as e:self.emit(s,r,check,Value(reason=str(e),evidence=ev),cols,level)

    def run(self):
        for s in self.subjects:
            invalid=[]
            if not s['code']:invalid.append('report/sheet1 B主体编码为空')
            if read_report_month(s['cells'].get('F',{}).get('value'))!=self.diag['month']:invalid.append('report/sheet1 F月份缺失、无效或不等于任务月')
            if self.by_code[s['code']]>1:invalid.append('主体月存在多行；合法子维度和可比粒度未确认，禁止重复套整月值')
            for r in self.rules:
                col=r['column']
                if col=='A':pass
                elif invalid:self.emit(s,r,'independent',Value(reason='；'.join(invalid)))
                elif r['capability'].startswith('缺基础资料') or col=='AI':
                    # Shared missing marketing input is recorded on H; J carries its boundary in the relation.
                    if col!='J':self.emit(s,r,'independent',Value(reason=r['source']+' '+r['special'].split('\n')[0]))
                else:self.emit(s,r,'independent',self.comp.compute(s['code'],col))
                if invalid:
                    if col=='A':self.emit(s,r,'structure',Value(reason='；'.join(invalid)),level='结构核验')
                else:self.aux(s,r)
        self.pool_diagnostics()
        return consolidate(self.out)

    def pool_diagnostics(self):
        # These diagnostics have no invented tolerance and do not sum display pools.
        try:rows=self.scope()
        except ValueError:return
        if not rows:return
        first=rows[0];rules={r['id']:r for r in self.rules}
        for rule,col,base,label in [('R34','AH',D(1),'比例合计偏离1'),('R36','AJ',None,'调节资金分配尾差')]:
            try:
                total=sum((numeric(s['cells'],col) for s in rows),D(0))
                if base is None:
                    pools={numeric(s['cells'],'AG') for s in rows}
                    if len(pools)!=1:raise ValueError('AG重复展示值不一致，不选取首行值')
                    base=next(iter(pools))
                ev={'participants':[f"report/sheet1!{col}{s['row']}" for s in rows],'deviation':str(total-base)}
                self.emit(first,rules[rule],'allocation_diagnostic',Value(total-base,label+'；未明确容差或尾差分配规则，仅展示偏离量',ev,comparable=False),(col,),'跨主体勾稽')
            except ValueError as e:self.emit(first,rules[rule],'allocation_diagnostic',Value(reason=str(e)),(col,),'跨主体勾稽')

def consolidate(results):
    """Unexecuted paths are coverage notes, never duplicate approval results.

    This runs before persistence, so grid, single/batch approval, explanations and
    both exports all consume precisely the same set of effective checks.
    """
    by_cell={}
    for r in results:by_cell.setdefault((r['sheet'],r['row'],r['column']),[]).append(r)
    effective=[]
    for rows in by_cell.values():
        independent=next((r for r in rows if r['check_type']=='independent'),None)
        auxiliary=[r for r in rows if r['check_type']!='independent']
        completed=[r for r in rows if r['status'] in (PASS,DIFF)]
        if completed:
            ineffective=[r for r in auxiliary if r['status']==MISSING]
            for r in completed:
                if independent and independent['status']==MISSING:
                    r['evidence']['independent_path']={'status':MISSING,'reason':independent['reason'],'evidence':independent['evidence']}
                    r['evidence']['independent_gap']=independent['reason']
            if ineffective:completed[0]['evidence']['auxiliary_gaps']=[{'check_type':r['check_type'],'reason':r['reason']} for r in ineffective]
            effective.extend(completed)
        elif independent and independent['status']==MISSING and auxiliary:
            gap={'status':MISSING,'reason':independent['reason'],'evidence':independent['evidence']}
            for r in auxiliary:
                r['evidence']['independent_path']=gap
                r['evidence']['independent_gap']=independent['reason']
                if r['status']==MISSING:
                    r['evidence']['auxiliary_gap']=r['reason']
                    r['reason']='独立路径：'+independent['reason']+'；补充路径：'+r['reason']
            effective.extend(auxiliary)
        else:effective.extend(rows)
    return effective

def calculate(tid,subjects,aggregates,parameters,monthly,logic,diag):
    with localcontext() as ctx:
        ctx.prec=65
        results=Reviewer(tid,subjects,Computation(aggregates,diag),diag).run()
    cells={}
    for r in results:cells.setdefault((r['sheet'],r['row'],r['column']),[]).append(r)
    statuses=Counter(DIFF if any(r['status']==DIFF for r in rs) else MISSING if any(r['status']==MISSING for r in rs) else PASS for rs in cells.values())
    independent=[r for r in results if r['check_type']=='independent']
    aux=[r for r in results if r['check_type']!='independent']
    coverage=dict(schema='sheet1-v2',difference_direction='reported - expected',stage='Sheet1-v2',enabled_rules=72,catalog_rules=72,
                  subject_count=len(subjects),cell_count=len(cells),subcheck_count=len(results),cell_statuses=dict(statuses),subcheck_statuses=dict(Counter(r['status'] for r in results)),
                  independent_comparisons=sum(r['status'] in (PASS,DIFF) for r in independent),independent_pass=sum(r['status']==PASS for r in independent),
                  available_value_comparisons=sum(r['evidence'].get('comparison_basis')=='available_values' and r['status'] in (PASS,DIFF) for r in results),
                  auxiliary_checks=len(aux),auxiliary_pass=sum(r['status']==PASS for r in aux),
                  auxiliary_only_cells=sum(any(r['check_type']!='independent' and r['status'] in (PASS,DIFF) for r in rs) and not any(r['check_type']=='independent' and r['status'] in (PASS,DIFF) for r in rs) for rs in cells.values()),
                  candidate_checks=sum('candidate' in r['evidence'] for r in results),missing_checks=sum(r['status']==MISSING for r in results),
                  required_approvals=sum(r['status'] in (DIFF,MISSING) for r in results),relationship_checks=len(aux))
    coverage['both_paths_missing_cells']=statuses[MISSING]
    coverage['independent_gap_cells']=sum(any(r['evidence'].get('independent_gap') for r in rs) for rs in cells.values())
    return results,coverage

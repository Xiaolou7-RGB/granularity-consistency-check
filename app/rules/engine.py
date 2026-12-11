"""Explicit rule registry. Rule-table text is never evaluated as executable code."""
from collections import Counter
from decimal import Decimal, localcontext
from app.rules.catalog import load
from app.rules.numeric import rounded, exact_db
from app.rules.monthly_comparison import MonthlyComparison
from app.ingest.excel import settlement_date
import re

PASS, DIFF, NA, NOT_RUN = '一致','存在差异','不适用','未执行'
M2_RULES = {'R02','R05','R08','R09','R10','R14','R15','R17'}

def cell_value(cells,col):
    c=cells.get(col)
    if not c or c['kind']=='e' or c['value'] is None or (isinstance(c['value'],str) and not c['value'].strip()):
        raise ValueError(f'{col}为空或源公式错误')
    return Decimal(c['value']) if c['kind']=='n' else c['value']

def numeric(cells,col):
    v=cell_value(cells,col)
    if not isinstance(v,Decimal): raise ValueError(f'{col}不是数值')
    return v

class Context:
    def __init__(self,task_id,subject,aggregates,parameters,monthly,logic,diagnostics):
        self.task_id=task_id; self.s=subject; self.a=aggregates.get(subject['code'])
        self.parameters=parameters; self.monthly=monthly; self.logic=logic; self.diagnostics=diagnostics
        self.rules={r['id']:r for r in load()['rules']}
        self.output=[]
        self.all_aggregates=aggregates

    def evidence(self,rule,cols=()):
        r=self.rules[rule]
        return {'rule_source':f"Sheet1!E{r['source_row']}:H{r['source_row']}",
                'target':f"sheet1!{r['column']}{self.s['row']}",'report_inputs':[f"sheet1!{c}{self.s['row']}" for c in cols],
                'month':self.diagnostics['month'],'code':self.s['code'], 'rule_version':load()['version']}

    def result(self,rule,check,calculated=None,status=None,reason='',cols=(),evidence=None,unit=''):
        r=self.rules[rule]
        reported=self.s['cells'].get(r['column'],{}).get('value')
        diff=None
        if status is None:
            try:
                original=cell_value(self.s['cells'],r['column'])
                if isinstance(calculated,Decimal):
                    if not isinstance(original,Decimal): raise ValueError('目标格不是数值')
                    diff=exact_db(calculated-original)
                status=PASS if original==calculated else DIFF
            except ValueError as e: status=DIFF; reason=str(e)
        ev=self.evidence(rule,cols)
        if evidence: ev.update(evidence)
        if status == DIFF and reason and diff is None:
            ev['comparison_unavailable'] = True
        original_numeric=None
        if self.s['cells'].get(r['column'],{}).get('kind')=='n' and reported is not None:original_numeric=exact_db(reported)
        self.output.append(dict(task_id=self.task_id,sheet='sheet1',row=self.s['row'],column=r['column'],code=self.s['code'],rule_id=rule,
                                check_type=check,reported=str(reported) if reported is not None else None,
                                calculated=str(calculated) if calculated is not None else None,reported_numeric=original_numeric,calculated_numeric=exact_db(calculated) if isinstance(calculated,Decimal) else None,difference=diff,unit=unit,status=status,reason=reason,evidence=ev))

    def missing(self,rule,reason,check='required_source',**kwargs): self.result(rule,check,status=DIFF,reason=reason,**kwargs)
    def n(self,c): return numeric(self.s['cells'],c)
    def v(self,c): return cell_value(self.s['cells'],c)
    def param(self,sheet,row,visited=None):
        visited=set() if visited is None else visited
        key=f'{sheet}!D{row}'
        if key in visited:raise ValueError('参数引用循环：'+key)
        visited.add(key)
        c=self.parameters.get(f'{sheet}!D{row}')
        if not c or not isinstance(c.value,Decimal) or c.kind=='e': raise ValueError(f'缺少有效参数 {sheet}!D{row}')
        if c.formula is not None:
            match=re.fullmatch(r"=?'?(逻辑表|规则月结)'?!\$?D\$?(\d+)",c.formula)
            if not match:raise ValueError(f'{key} 为未独立复算的公式缓存，不能用于通过判定')
            resolved=self.param(match[1],int(match[2]),visited)
            if resolved!=c.value:raise ValueError(f'{key} 参数缓存与引用源值冲突')
            return resolved
        return c.value

    def source_sum(self,rule,cols,check='source_sum',transform=None):
        if self.a is None:
            self.missing(rule,'负荷汇总找不到本主体编码；须补本月源数据或核对正式凭证适用范围',check); return
        bad=self.diagnostics['load']['quality_failures'].get(self.s['code'])
        if bad:
            self.missing(rule,'分时集合不完整或存在重复；停止生成修订值',check,evidence={'quality':bad}); return
        missing={c:self.a.missing[c] for c in cols if self.a.missing[c]}
        ev={'role':'load','sheet':'汇总','columns':list(cols),'record_count':len(self.a.rows),'row_range':[min(self.a.rows),max(self.a.rows)],'selection':{'code':self.s['code'],'month':self.diagnostics['month']},'missing_columns':{c:{'count':len(rows),'first_rows':rows[:10]} for c,rows in missing.items()}}
        cached=sum(len(self.a.cached_rows[c]) for c in cols)
        if cached:ev.update(evidence_level='formula_cache_comparison',cached_cell_count=cached,independent_check='quantity_price')
        if missing:
            self.missing(rule,'所需源字段存在空白或错误，不能补零',check,evidence=ev); return
        with localcontext() as ctx:
            ctx.prec=65
            total=sum((self.a.sums[c] for c in cols),Decimal(0))
            if transform: total=transform(total)
        self.result(rule,check,total,evidence=ev,reason='源电费缓存汇总对照；不能代替独立量价复算' if cached else '',unit='MWh' if rule not in ('R15','R17') else '元')

def r02(c):
    if c.a is None: c.missing('R02','按编码及结算月未找到负荷源数据；不认定无交易')
    else: c.result('R02','identity',c.s['code'],evidence={'role':'load','sheet':'汇总','columns':['B','D'],'record_count':len(c.a.rows)})
def r05(c): c.missing('R05','缺主体档案的主体编码、属性、有效期；逻辑表 H 断链或 IFERROR 默认值不作为属性依据')
def r08(c): c.missing('R08','缺营销月度计量清单：主体编码、业务月份、有效计量版本和月度计量电量；月结 I 仅作缓存对照')
def r09(c): c.source_sum('R09',('AA',),transform=lambda x:rounded(x,4))
def r10(c): c.result('R10','in_report',c.n('H')-c.n('I'),cols=('H','I'),unit='MWh')
def r14(c): c.source_sum('R14',('Y',))
def amount_checks(c,rule,source_col,name):
    c.source_sum(rule,(source_col,))
    if c.a is None: c.missing(rule,'缺本主体分时量价数据','quantity_price'); return
    if c.diagnostics['load']['quality_failures'].get(c.s['code']): c.missing(rule,'分时集合不完整或重复','quantity_price'); return
    failures=getattr(c.a,name+'_missing')
    if failures: c.missing(rule,'分时量价或逻辑表 D2 限价系数缺失/错误/仅有公式缓存','quantity_price',evidence={'first_rows':failures[:10],'count':len(failures)}); return
    coeff=c.parameters['逻辑表!D2']
    c.result(rule,'quantity_price',rounded(getattr(c.a,name),2),unit='元',evidence={'role':'load','sheet':'汇总','columns':['Y','Z'] if name=='da' else ['AA','Y','AB'],'record_count':len(c.a.rows),'selection':{'code':c.s['code'],'month':c.diagnostics['month']},'parameter':{'location':'逻辑表!D2','value':str(coeff.value),'formula':coeff.formula},'rounding':'量4位、价2位、逐时费2位后月累计2位'})
def r15(c): amount_checks(c,'R15','AR','da')
def r17(c): amount_checks(c,'R17','AS','rt')

REGISTRY={'R02':r02,'R05':r05,'R08':r08,'R09':r09,'R10':r10,'R14':r14,'R15':r15,'R17':r17}

def calculate(task_id,subjects,aggregates,parameters,monthly,logic,diagnostics,stage='M3'):
    if diagnostics.get('schema')=='sheet1-v2':
        from app.rules.v2 import calculate as calculate_v2
        return calculate_v2(task_id,subjects,aggregates,parameters,monthly,logic,diagnostics)
    results=[]
    month_end = MonthlyComparison(monthly, aggregates, diagnostics)
    with localcontext() as precision:
        precision.prec=65
        for subject in subjects:
            c=Context(task_id,subject,aggregates,parameters,monthly,logic,diagnostics)
            c.month_end = month_end
            c.subject_rows=[s['row'] for s in subjects]
            c.sequence_values=[cell_value(s['cells'],'A') if s['cells'].get('A',{}).get('value') is not None else '' for s in subjects]
            for rule in c.rules:
                if rule not in REGISTRY or (stage=='M2' and rule not in M2_RULES):
                    c.result(rule,'coverage',status=NOT_RUN,reason='本阶段未启用，尚未实现')
                    continue
                try: REGISTRY[rule](c)
                except (ValueError,KeyError,ArithmeticError) as e: c.missing(rule,str(e))
            results.extend(c.output)
    by_cell={}
    for r in results:
        key=(r['sheet'],r['row'],r['column'])
        by_cell.setdefault(key,[]).append(r['status'])
    statuses=Counter()
    for children in by_cell.values():
        statuses[DIFF if DIFF in children else NOT_RUN if NOT_RUN in children else PASS if all(x==PASS for x in children) else NA if all(x in (PASS,NA) for x in children) else DIFF]+=1
    coverage={'stage':stage,'enabled_rules':len(M2_RULES if stage=='M2' else REGISTRY),'catalog_rules':72,'subject_count':len(subjects),'cell_count':len(by_cell),'subcheck_count':len(results),'cell_statuses':dict(statuses),'subcheck_statuses':dict(Counter(r['status'] for r in results))}
    return results,coverage

from app.rules import full

from decimal import Decimal
import pytest
from app.rules.engine import REGISTRY,calculate
from app.rules.full import excess_fee,annual_fee,ratio,average,green_quantity
from app.rules.full import market, r24, r32, r37, r38
from app.rules.monthly_comparison import LOGIC_HEADERS, MONTHLY_HEADERS, LogicStatistics, MonthlyComparison
from app.ingest.excel import Cell
from tests.test_m2 import context,row
from app.services.importer import encode_cells

def test_registry_is_complete():assert set(REGISTRY)=={f'R{i:02}' for i in range(1,73)}

def test_r37_exact_threshold_and_positive_excess():
    assert excess_fee(Decimal('110'),Decimal('100'),Decimal('1.1'),Decimal('1.05'),Decimal('469.816'),Decimal('397.575'))==0
    assert excess_fee(Decimal('110.001'),Decimal('100'),Decimal('1.1'),Decimal('1.05'),Decimal('469.816'),Decimal('397.575'))==Decimal('0.08')

def test_r41_price_and_lower_threshold():
    assert annual_fee(Decimal('60'),Decimal('100'),Decimal('.6'),Decimal('1.05'),Decimal('400'),Decimal('300'))==0
    assert annual_fee(Decimal('59'),Decimal('100'),Decimal('.6'),Decimal('1.05'),Decimal('400'),Decimal('300'))==Decimal('105')
    assert annual_fee(Decimal('0'),Decimal('100'),Decimal('.6'),Decimal('1.05'),Decimal('344.845'),Decimal('397.575'))==0

def test_r26_zero_keeps_business_anomaly():
    c=context();c.s['cells'].update(encode_cells(row(I='0',Y='1',Z='0')))
    ratio(c,'R26','Y','I','Z')
    assert c.output[0]['status']=='一致' and '业务异常' in c.output[0]['reason']

def test_r70_zero_vs_blank():
    c=context();c.s['cells'].update(encode_cells(row(H='0',BO='1',BR='0')))
    average(c,'R70','BO','BR');assert c.output[0]['status']=='不适用'
    c=context();c.s['cells'].pop('H')
    with pytest.raises(ValueError):average(c,'R70','BO','BR')

def test_precision_uses_max_report_column_scale():
    c=context();c.diagnostics['comparison_scales']={'Z':5};c.s['cells'].update(encode_cells(row(I='3',Y='1',Z='.33333')))
    ratio(c,'R26','Y','I','Z');assert c.output[0]['calculated']=='0.33333' and c.output[0]['status']=='一致'

def test_green_normal_and_special_different_rounding_layers():
    assert green_quantity([('1.6','2','3'),('1.6','2','3')])==2
    assert green_quantity([[('1.6','2','3'),('1.6','2','3')]],special=True)==3

def test_single_subject_times_do_not_prove_market_completeness():
    c=context();c.diagnostics['market_scope_confirmed']=False
    with pytest.raises(ValueError,match='全市场范围'):market(c)

def test_month_end_comparisons_keep_scope_and_independent_evidence_separate():
    c = context()
    c.s['name'] = 'x'
    c.s['cells'].update(encode_cells(row(X='3.500', AF='12', AK='75.85', AL='-2.78')))
    c.diagnostics.update(market_scope_confirmed=True, comparison_scales={'X':3})
    c.diagnostics['load'].update(cross_month_rows=[], duplicate_conflicts=[])
    c.diagnostics['settlement'] = {'sheets': {
        '逻辑表': {'headers':LOGIC_HEADERS}, '规则月结': {'headers':MONTHLY_HEADERS},
    }}
    c.parameters.update({f'规则月结!D{n}':Cell(f'D{n}',Decimal(v),v,'n')
                         for n,v in [(11,'1.1'),(13,'1.05'),(5,'469.816'),(4,'397.575')]})
    monthly = {'row':8,'name':'x','cells':encode_cells(row(
        AH='3.5', M='10', N='2', O='-1', Q='.5', S='1.11', R='111', J='100', AD='1', V='5.55', Y='-2.78',
    ))}
    c.logic = LogicStatistics()
    c.logic.add(2, {'N':Cell('N2','x','x','s'), **row(X='2', Y='7')})
    c.logic.add(3, {'N':Cell('N3','其他行','其他行','s'), **row(X='1', Y='7')})
    c.month_end = MonthlyComparison([monthly], c.all_aggregates, c.diagnostics)
    for rule in (r24,r32,r37,r38):
        rule(c)
    by = {(result['rule_id'], result['check_type']):result for result in c.output}
    stats = by['R24','month_end_comparison']
    assert stats['status'] == '一致' and stats['evidence']['market_statistics']['amount'] == '14'
    for rule, amount, status in [('R32','11','存在差异'),('R37','75.85','一致'),('R38','-2.78','一致')]:
        item = by[rule,'month_end_comparison']
        assert item['calculated'] == amount and item['status'] == status
        assert item['evidence']['evidence_level'] == 'formula_cache_comparison'
    for rule, check in [('R32','market_recalculation'),('R37','threshold'),('R38','market_allocation')]:
        assert by[rule,check]['status'] == '依据不足'
    with pytest.raises(ValueError,match='重复'):
        MonthlyComparison([monthly,monthly], c.all_aggregates, c.diagnostics).market_rows

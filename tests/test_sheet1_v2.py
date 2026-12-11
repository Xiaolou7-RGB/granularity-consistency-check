"""Synthetic coverage of the v2 (S0–S6) calculation contract.

All workbooks and aggregates in this module are synthetic: no business file is
read.  The helper functions are shared by the precision and narrative tests.
"""
from decimal import Decimal as D

import pytest

from app.ingest.excel import Cell
from app.rules import spec_v2 as S
from app.rules.catalog import load
from app.rules.engine import DIFF, PASS
from app.rules.v2 import Computation, calculate
from app.services.importer import encode_cells
from app.services.importer_v2 import Aggregate, recovery
from app.services.jobs import validate_conditions

PARAMS = {'annual_reference_price': D('344.845'), 'monthly_reference_price': D('397.575')}
PARAM_TEXT = {'annual_reference_price': '344.845', 'monthly_reference_price': '397.575'}


def source(**changes):
    """One synthetic load-side interval row (汇总 columns as typed cells)."""
    values = {c: '0' for c in (
        'G', 'I', 'J', 'L', 'AC', 'AE', 'AF', 'AH', 'AI', 'AK',
        'AL', 'AN', 'AO', 'AQ', 'Y', 'Z', 'AA', 'AB', 'AR', 'AS')}
    values.update(A='测试主体', B='0001', C='售电公司', **changes)
    return {c: Cell(c + '2', D(v) if c not in ('A', 'B', 'C') and v is not None else v,
                    str(v) if v is not None else None,
                    'n' if c not in ('A', 'B', 'C') else 's') for c, v in values.items()}


def aggregate(*rows, options=None):
    result = Aggregate(options)
    for number, row in enumerate(rows, 2):
        result.add(number, row)
    return result


def make_subject(row=2, code='0001', name='测试主体', kind='售电公司', month='2026-10',
                 formats=None, **target):
    """One report subject; kwargs override the 72 target cells by column letter."""
    values = {rule['column']: Cell(f"{rule['column']}{row}", D(0), '0', 'n')
              for rule in load()['rules']}
    values.update({
        'A': Cell(f'A{row}', D(row - 1), str(row - 1), 'n'),
        'B': Cell(f'B{row}', code, code, 's'),
        'C': Cell(f'C{row}', name, name, 's'),
        'D': Cell(f'D{row}', kind, kind, 's'),
        'E': Cell(f'E{row}', '普通', '普通', 's'),
        'F': Cell(f'F{row}', month, month, 's'),
    })
    for column, value in target.items():
        number_format = (formats or {}).get(column, 'General')
        values[column] = Cell(f'{column}{row}', D(value) if value is not None else None,
                              value, 'n', None, number_format)
    return dict(row=row, code=code, name=name,
                cells=encode_cells(values, include_number_format=True))


def diagnostics():
    return dict(schema='sheet1-v2', month='2026-10', conditions={}, catalog=load(),
                load={'quality_failures': {}}, report={})


def dataset(rows=None, code='0001', options=None, **target):
    """Single-subject synthetic task: one aggregate plus one report row."""
    rows = rows if rows is not None else [source(Y='2', AA='3')]
    return [make_subject(code=code, **target)], {code: aggregate(*rows, options=options)}, diagnostics()


def ledger(entries, options=None):
    """Multi-subject synthetic task.

    ``entries`` is a list of dicts with ``code``, optional ``row``, ``load``
    (list of interval rows), ``report`` (target cells) and ``formats``.
    """
    subjects, aggregates = [], {}
    for index, entry in enumerate(entries):
        code = entry['code']
        subjects.append(make_subject(code=code, row=entry.get('row', index + 2),
                                     formats=entry.get('formats'),
                                     **entry.get('report', {})))
        aggregates[code] = aggregate(*(entry.get('load') or [source()]), options=options)
    return subjects, aggregates, diagnostics()


def run(data, parameters=None):
    subjects, aggregates, diag = data
    results, coverage = calculate('synthetic', subjects, aggregates,
                                  parameters or PARAMS, [], None, diag)
    return {result['column']: result for result in results}, coverage


def rule_for(column):
    return next(rule for rule in load()['rules'] if rule['column'] == column)


# --------------------------------------------------------------------------
# A. 逐点指标：舍入顺序
# --------------------------------------------------------------------------

def test_aggregate_rounds_quantity_price_and_point_fee_before_month_sum():
    rows = [
        source(Y='1.23456', Z='1.005', AA='2.0', AB='2.004',
               G='10', I='100', J='1', L='10', AC='2', AE='20', AF='3', AH='30',
               AI='4', AK='40', AL='5', AN='50', AO='6', AQ='60'),
        source(Y='10', Z='30.009', AA='12', AB='20.006',
               G='20', I='200', J='2', L='20', AC='4', AE='40', AF='6', AH='60',
               AI='8', AK='80', AL='10', AN='100', AO='12', AQ='120'),
    ]
    view = aggregate(*rows)
    # O: 1.2346 × 1.01 → 1.25；10 × 30.01 → 300.10
    assert view.metrics['O'] == D('301.35')
    # Q: 0.7654 × 2.00 → 1.53；2 × 20.01 → 40.02
    assert view.metrics['Q'] == D('41.55')
    # W: (310 − 31 × 1.005) + (620 − 62 × 30.009) = −961.713（逐点不取整、日前价用原值）
    assert view.metrics['W'] == D('-961.713')
    # AM: 第二点跌破 0.9 倍且日前价更高：(10.8 − 10) × 1.05 × (30.01 − 20.01)
    assert view.metrics['AM'] == D('8.40')


def test_rounding_price_to_two_places_changes_the_month_fee():
    row = source(Y='1.23456', Z='1.005')
    rounded_price = aggregate(row).metrics['O']
    # 若先把量价合计再乘未舍入价，本题会得到 1.24 而不是 1.25。
    naive = (D('1.2346') * D('1.005')).quantize(D('0.01'))
    assert rounded_price == D('1.25')
    assert naive == D('1.24')
    assert rounded_price != naive


# --------------------------------------------------------------------------
# B. S0 自算参数
# --------------------------------------------------------------------------

def s0_dataset(**target):
    rows = [source(Y='1000', Z='400', AA='1200', AB='450', G='100', I='50000',
                   AR='400000', AS='90000')]
    return dataset(rows, **{'I': '1200', **target})


def test_s0_derives_market_parameters_from_the_load_side():
    subjects, aggregates, diag = s0_dataset()
    s0 = Computation(aggregates, subjects, diag, PARAMS).s0
    assert s0['sO'] == D('400000.00')
    assert s0['sQ'] == D('90000.00')
    assert s0['sW'] == D('10000.00')
    assert s0['sI0'] == D('1200')
    # 490000 ÷ 1200 = 408.333…，展示值保留 3 位；AD 内部使用全精度。
    assert s0['spot_raw'].quantize(D('0.000001')) == D('408.333333')
    assert s0['spot'] == D('408.333')
    assert s0['AD'] == D('49000.00')
    assert s0['AE'] == D('391415.40')
    assert s0['AF'] == D('500000.00')
    assert s0['AG'] == D('-59584.60')
    assert s0['excess'] == D('10.76')
    assert s0['year_spread'] == D('-52.73')
    assert s0['L'] == D('1200')
    # 整体现货电费用全精度现货价，而不是取 3 位的 408.333。
    assert s0['AD'] != D('1200') * D('408.333') * D('0.10')


# --------------------------------------------------------------------------
# C. 继承列（2026-12-09 起不再单列状态，按三态给出结论）
# --------------------------------------------------------------------------

def test_inherited_columns_report_two_state_conclusions():
    subjects, aggregates, diag = s0_dataset(H='100', AY=None, BB=None, G='100')
    results, coverage = run((subjects, aggregates, diag))
    # 原表有值：以原值作核算值，判一致，并注明未独立复算。
    h = results['H']
    assert h['status'] == PASS
    assert h['check_type'] == 'inherited'
    assert h['calculated'] == h['reported']
    assert h['evidence']['level'] == '取自报表'
    assert '未做独立复算' in h['evidence']['note']
    # 原表空白：判一致，注明本月无该项，不生成核算值。
    blank = results['AY']
    assert blank['status'] == PASS and blank['calculated'] is None
    assert blank['evidence'].get('blank') is True
    # 30 个继承列只使用一致/不一致两态。
    assert len(S.INHERITED_COLUMNS) == 30
    assert coverage['inherited_checks'] == 30
    assert sum(coverage['cell_statuses'].values()) == 72
    assert set(coverage['cell_statuses']) <= {PASS, DIFF}


def test_inherited_relations_are_recomputed_from_the_report():
    # G = H + AY + BB：抄表 100、追退补 +3，报表 G 写 103 → 一致；写 104 → 不一致。
    for reported, expected in (('103', PASS), ('104', DIFF)):
        subjects, aggregates, diag = s0_dataset(G=reported, H='100', AY='3', BB=None)
        result = run((subjects, aggregates, diag))[0]['G']
        assert result['status'] == expected
        assert result['evidence']['level'] == '表内勾稽'
        assert D(result['calculated']) == D('103')
    # BQ = BP + AL + AN + AP
    subjects, aggregates, diag = s0_dataset(BP='1000', AL='10', AN='-4', AP='0', BQ='1006')
    assert run((subjects, aggregates, diag))[0]['BQ']['status'] == PASS
    # BS = BP / H（最终口径：除数取抄表电量 H，不是总结算电量 G）
    subjects, aggregates, diag = s0_dataset(BP='1000', H='2', G='2', BS='500')
    assert run((subjects, aggregates, diag))[0]['BS']['status'] == PASS


def test_inherited_columns_never_require_manual_approval():
    subjects, aggregates, diag = s0_dataset(H='100', G='100', BP='10', BQ='10')
    results, coverage = run((subjects, aggregates, diag))
    required = [result for result in results.values() if result['status'] == DIFF]
    assert coverage['required_approvals'] == len(required)
    assert all(result['check_type'] != 'inherited' or result['status'] == PASS for result in required)


def test_result_status_has_only_two_conclusions():
    from app.services.result_status import STATUSES, display_status, verification_method
    assert STATUSES == ('不一致', '一致')
    # 历史任务里可能残留第四状态，展示层按“一致”换算。
    assert display_status('无需复算') == '一致'
    assert display_status('存在差异') == '不一致'
    assert display_status('依据不足') == '不一致'
    assert verification_method('inherited', {'schema': 'sheet1-v2'}) == '直接取原值'
    assert verification_method('inherited', {'schema': 'sheet1-v2', 'level': '表内勾稽'}) == '颗粒度报表内公式核验'
    assert verification_method('independent', {'schema': 'sheet1-v2'}) == '负荷侧基础数据核验'
    assert verification_method('structure_identity', {'schema': 'sheet1-v2'}) == '颗粒度报表内公式核验'


# --------------------------------------------------------------------------
# D. 已实现列：一致 / 不一致与差额方向
# --------------------------------------------------------------------------

FULL_TARGETS = dict(O='400000', Q='60000', W='-10000', V='150', Y='100', Z='0.1',
                    AH='1', AJ='-12584.6', AL='0', AN='-8400', BO='467415.4',
                    H='1100', I='1000', L='1000')


def full_dataset(**overrides):
    targets = {**FULL_TARGETS, **overrides}
    rows = [source(Y='1000', Z='400', AA='1200', AB='300', G='100', I='50000', AI='50',
                   AR='400000', AS='60000')]
    return dataset(rows, **targets)


IMPLEMENTED = [
    ('O', '400000', '400001', D('1')),
    ('V', '150', '150.5', D('0.5')),
    ('Y', '100', '101', D('1')),
    ('Z', '0.1', '0.2', D('0.1')),
    ('AH', '1', '2', D('1')),
    ('AJ', '-12584.6', '-12584.59', D('0.01')),
    ('AL', '0', '5', D('5')),
    ('AN', '-8400', '-8399', D('1')),
    ('BO', '467415.4', '467415.5', D('0.1')),
]


@pytest.mark.parametrize('column,expected,mismatch,delta', IMPLEMENTED,
                         ids=[item[0] for item in IMPLEMENTED])
def test_implemented_column_agrees_and_difference_is_reported_minus_expected(
        column, expected, mismatch, delta):
    results, _ = run(full_dataset())
    result = results[column]
    assert result['status'] == PASS == '一致'
    assert D(result['calculated']) == D(expected)
    assert result['difference'] == 0
    assert result['evidence']['difference_direction'] == 'reported - expected'
    assert result['evidence']['target'].startswith(f'report/sheet1!{column}')

    results, _ = run(full_dataset(**{column: mismatch}))
    result = results[column]
    assert result['status'] == DIFF == '存在差异'
    assert D(result['calculated']) == D(expected)
    assert D(result['difference']) == delta
    assert D(result['evidence']['difference_text']) == delta
    assert result['evidence']['difference_direction'] == 'reported - expected'


def test_market_columns_use_the_shared_s0_value():
    results, _ = run(full_dataset())
    assert D(results['O']['calculated']) == D('400000')
    assert D(results['Q']['calculated']) == D('60000')
    assert D(results['W']['calculated']) == D('-10000')
    assert D(results['AJ']['calculated']) == D('-12584.6')
    assert D(results['AN']['calculated']) == D('-8400')


# --------------------------------------------------------------------------
# E. 零分母与缺源
# --------------------------------------------------------------------------

@pytest.mark.parametrize('column', ['H', 'I'])
@pytest.mark.parametrize('kind,value', [('n', None), ('n', ''), ('s', '  '), ('e', '#VALUE!')])
def test_required_usage_input_fails_only_its_dependencies(column, kind, value):
    data = full_dataset(**{column: None})
    data[0][0]['cells'][column].update(kind=kind, value=value)
    results, coverage = run(data)
    affected = ('H', 'G', 'J', 'K', 'BO', 'BR', 'BS', 'BT') if column == 'H' else (
        'I', 'J', 'P', 'K', 'Z', 'AB', 'L', 'AH', 'AJ', 'AK', 'AL', 'AN', 'AP', 'BO', 'BR')
    for field in affected:
        result = results[field]
        assert result['status'] == DIFF, (field, result)
        assert result['calculated'] is None and result['difference'] is None
        assert result['reason'] and result['evidence']['comparison_unavailable'] is True
    for field in ('N', 'O', 'Q', 'R', 'T', 'V', 'W', 'Y', 'AA', 'AQ', 'AT', 'AM', 'AO', 'M', 'AD'):
        assert results[field]['calculated'] is not None, (column, field, results[field])
    assert coverage['cell_count'] == 72
    assert set(coverage['cell_statuses']) <= {PASS, DIFF}


def test_missing_i_does_not_create_a_partial_market_total_or_allocations():
    data = ledger([
        dict(code='0001', load=[source(AA='5', AB='100')], report=dict(H='120', I=None)),
        dict(code='0002', load=[source(AA='5', AB='100')], report=dict(H='150', I='100')),
    ])
    subjects, aggregates, diag = data
    results, coverage = calculate('synthetic', subjects, aggregates, PARAMS, [], None, diag)
    by_cell = {(result['row'], result['column']): result for result in results}
    for row in (2, 3):
        for column in ('L', 'AH', 'AJ', 'AL', 'AN', 'AP'):
            result = by_cell[row, column]
            assert result['status'] == DIFF
            assert result['calculated'] is None and result['difference'] is None
        assert by_cell[row, 'O']['calculated'] is not None
    assert by_cell[3, 'K']['calculated'] is not None
    assert 'I2' in by_cell[3, 'L']['reason']
    assert coverage['self_computed']['L'] is None
    assert subjects[0]['cells']['I']['value'] is None


@pytest.mark.parametrize('column', ['S', 'U', 'Z', 'AB', 'BR', 'BS', 'BT'])
@pytest.mark.parametrize('reported', ['0', '12.5', None])
def test_zero_denominator_returns_blank_and_numeric_original_is_inconsistent(column, reported):
    overrides = {column: reported}
    if column in ('Z', 'AB'):
        overrides['I'] = '0'
    if column in ('BR', 'BS', 'BT'):
        overrides['H'] = '0'
    results, _ = run(full_dataset(**overrides))
    result = results[column]
    assert result['calculated'] is None and result['difference'] is None
    assert result['status'] == (PASS if reported is None else DIFF)
    if reported is None:
        assert result['evidence']['blank_report'] is True
    else:
        assert result['evidence']['comparison_unavailable'] is True
        assert '0' in result['reason'] and 'candidate' not in result['evidence']
    if 'H' in overrides:
        assert results['H']['status'] == PASS and D(results['H']['calculated']) == 0
    if 'I' in overrides:
        assert results['I']['status'] == PASS and D(results['I']['calculated']) == 0


@pytest.mark.parametrize('market_price_missing', [False, True])
def test_zero_realtime_quantity_uses_complete_market_realtime_weighted_price(market_price_missing):
    data = ledger([
        dict(code='0001', load=[source(AA='0', AB='777')],
             report=dict(H='110', I='100', K='4007.72'), formats={'K': '0.00'}),
        dict(code='0002', load=[source(AA='2', AB='100.123456', AR='1000', AS='50')],
             report=dict(H='110', I='100', K='1001.23'), formats={'K': '0.00'}),
        dict(code='0003', load=[source(AA='6', AB=None if market_price_missing else '500.987654',
                                       AR='3000', AS='50')], report=dict(H='110', I='100')),
    ])
    subjects, aggregates, diag = data
    results, _ = calculate('synthetic', subjects, aggregates, PARAMS, [], None, diag)
    by_cell = {(result['row'], result['column']): result for result in results}
    fallback = by_cell[2, 'K']
    normal = by_cell[3, 'K']
    assert normal['status'] == PASS and D(normal['calculated']) == D('1001.23')
    assert normal['evidence']['price_fallback'] is False
    if market_price_missing:
        assert fallback['status'] == DIFF
        assert fallback['calculated'] is None and fallback['difference'] is None
        assert '全市场实时电量或实时电价缺失' in fallback['reason']
    else:
        # (2×100.123456 + 6×500.987654)÷8 = 400.7716045；现货参考价是 512.5。
        assert fallback['status'] == PASS and D(fallback['calculated']) == D('4007.72')
        assert fallback['evidence']['weighted_price'] == '400.7716045'
        assert fallback['evidence']['price_fallback'] is True
        assert fallback['evidence']['weighted_price_scope'] == '全市场'
        assert fallback['evidence']['selection']['scope'] == 'all'
        assert fallback['evidence']['record_count'] == 3
    assert by_cell[2, 'O']['calculated'] is not None


def test_zero_buy_quantity_is_inconsistent_without_zero_price():
    results, _ = run(dataset())
    result = results['S']
    assert result['status'] == DIFF
    assert result['evidence']['comparison_unavailable'] is True
    assert result['calculated'] is None
    assert result['difference'] is None
    assert '日滚买入电量合计为 0' in result['reason']


def test_subject_missing_from_load_side_is_inconsistent_for_computed_columns():
    data = dataset()
    data[0][0]['code'] = '9999'
    data[0][0]['cells']['B']['value'] = '9999'
    results, _ = run(data)
    for column in ('O', 'V', 'Y', 'Z', 'AH', 'AJ', 'AL', 'AN', 'BO'):
        result = results[column]
        assert result['status'] == DIFF, (column, result['reason'])
        assert result['evidence']['comparison_unavailable'] is True
        assert result['calculated'] is None
    assert '无匹配记录' in results['O']['reason']


# --------------------------------------------------------------------------
# F. 尾差回填闭合
# --------------------------------------------------------------------------

def tail_dataset():
    entries = [
        dict(code='0001', row=2,
             load=[source(Y='0', Z='400', AA='4', AB='500', G='10', I='3006.44', AS='2000')],
             report=dict(I='1')),
        dict(code='0002', row=3,
             load=[source(Y='0', Z='400', AA='4', AB='500', AS='2000')],
             report=dict(I='7')),
    ]
    return ledger(entries)


def test_tail_allocation_closes_aj_and_al_for_two_subjects():
    subjects, aggregates, diag = tail_dataset()
    comp = Computation(aggregates, subjects, diag, PARAMS)
    assert comp.s0['AG'] == D('3.00')
    codes = [subject['code'] for subject in subjects]
    _, coverage = run(tail_dataset())
    assert coverage['cell_count'] == 144  # 2 主体 × 72 列
    assert coverage['subcheck_count'] == 144
    assert coverage['inherited_checks'] == 60
    aj_total = sum((comp.compute(code, 'AJ').amount for code in codes), D(0))
    al_total = sum((comp.compute(code, 'AL').amount for code in codes), D(0))
    ak_pool = comp.pool('AK')
    assert aj_total == comp.s0['AG']
    assert al_total == -ak_pool
    # 3.00 × 1/8 = 0.375 → 0.38，3.00 × 7/8 = 2.625 → 2.63，尾差 −0.01 回填给份额最大的主体。
    assert comp.compute('0001', 'AJ').amount == D('0.38')
    assert comp.compute('0002', 'AJ').amount == D('2.62')
    assert comp.compute('0002', 'AJ').evidence['tail_allocation'] == '-0.01'
    assert comp.compute('0001', 'AL').amount == D('-119.65')
    assert comp.compute('0002', 'AL').amount == D('-837.56')


# --------------------------------------------------------------------------
# G. 开关与自检
# --------------------------------------------------------------------------

def test_annual_recovery_switch_off_returns_zero_with_evidence():
    subjects, aggregates, diag = s0_dataset()
    comp = Computation(aggregates, subjects, diag, PARAMS)
    value = comp.compute('0001', 'AO')
    assert value.amount == D(0)
    assert value.evidence['switch'] == 'annual_recovery_enabled'
    assert value.evidence['formula_inputs'] == ['AA', 'I']
    results, _ = run((subjects, aggregates, diag))
    assert D(results['AO']['calculated']) == 0
    assert results['AO']['evidence']['switch'] == 'annual_recovery_enabled'


def test_assertions_return_fourteen_items_and_internal_checks_pass():
    subjects, aggregates, diag = tail_dataset()
    _, coverage = run((subjects, aggregates, diag))
    checks = coverage['assertions']
    assert len(checks) == 14
    assert [item['code'] for item in checks] == [f'AS-{index:02}' for index in range(1, 15)]
    by_code = {item['code']: item for item in checks}
    for code in ('AS-01', 'AS-07', 'AS-08'):
        assert by_code[code]['passed'] is True, by_code[code]
    for item in checks:
        assert set(item) == {'code', 'label', 'passed', 'actual', 'expected', 'note', 'tolerance'}
        assert isinstance(item['passed'], bool)


# --------------------------------------------------------------------------
# H. coverage 契约
# --------------------------------------------------------------------------

def test_coverage_exposes_the_v2_contract():
    subjects, aggregates, diag = full_dataset()
    results, coverage = run((subjects, aggregates, diag))
    assert coverage['schema'] == 'sheet1-v2'
    assert coverage['subject_count'] == 1
    assert coverage['cell_count'] == 72
    assert coverage['subcheck_count'] == 72
    assert coverage['inherited_checks'] == 30
    assert coverage['parameters'] == PARAM_TEXT
    assert D(coverage['self_computed']['AG']) == D('-12584.60')
    assert D(coverage['self_computed']['spot']) == D('383.333')
    assert coverage['self_computed']['L'] == '1000'
    for key in ('cell_statuses', 'subcheck_statuses', 'independent_comparisons',
                'independent_pass', 'unavailable_checks', 'required_approvals', 'assertions'):
        assert key in coverage
    inherited = [result for result in results.values() if result['check_type'] == 'inherited']
    assert len(inherited) == 30
    assert coverage['inherited_pass'] == sum(result['status'] == PASS for result in inherited)
    assert sum(coverage['cell_statuses'].values()) == 72


# --------------------------------------------------------------------------
# I. 输入条件
# --------------------------------------------------------------------------

def test_validate_conditions_fills_defaults_for_both_missing_parameters():
    assert validate_conditions({}, '2026-10') == PARAM_TEXT
    assert validate_conditions({'annual_reference_price': '300'}, '2026-10') == {
        'annual_reference_price': '300', 'monthly_reference_price': '397.575'}


def test_validate_conditions_accepts_named_prices_and_stringifies_them():
    assert validate_conditions({'annual_reference_price': '300.5',
                                'monthly_reference_price': 350}, '2026-10') == {
        'annual_reference_price': '300.5', 'monthly_reference_price': '350'}


@pytest.mark.parametrize('options', [
    {'annual_reference_price': 'abc'},
    {'annual_reference_price': '-1'},
    {'monthly_reference_price': '0'},
    {'annual_reference_price': 'NaN'},
])
def test_validate_conditions_rejects_invalid_prices(options):
    with pytest.raises(ValueError, match='参考价须为'):
        validate_conditions(options, '2026-10')


@pytest.mark.parametrize('old_key', [
    'price_state', 'coefficient', 'parameters', 'output_precision', 'market_scope_confirmed'])
def test_validate_conditions_rejects_legacy_keys(old_key):
    with pytest.raises(ValueError, match='未知的核验条件'):
        validate_conditions({old_key: 'x'}, '2026-10')


# --------------------------------------------------------------------------
# J. 单点回收边界（v2 仍沿用严格大于 10% 的口径）
# --------------------------------------------------------------------------

def test_recovery_boundaries_are_strict():
    assert recovery(D('1.10'), D('1'), D('1'), D('2')) == 0
    assert recovery(D('0.90'), D('1'), D('2'), D('1')) == 0
    assert recovery(D('2'), D('1'), D('1'), D('2')) == D('0.95')
    assert recovery(D('0'), D('1'), D('2'), D('1')) == D('0.95')
    assert recovery(D('1.10001'), D('1'), D('1'), D('2')) == 0

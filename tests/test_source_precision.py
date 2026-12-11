"""Final comparison precision follows the uploaded report cell's number format."""
from decimal import localcontext

import pytest

from decimal import Decimal as D

from app.rules import spec_v2 as S
from app.rules.catalog import load
from app.rules.numeric import decimal_places, report_cell_format, report_cell_precision
from app.rules.v2 import Computation, Reviewer, Value
from tests.test_sheet1_v2 import PARAMS, dataset, make_subject, rule_for


def reviewer_for(subjects, aggregates, diag):
    return Reviewer('synthetic', subjects, Computation(aggregates, subjects, diag, PARAMS), diag)


@pytest.mark.parametrize('value,places', [
    ('889.6', 1), ('1.2300', 4), ('-391.035', 3), ('0', 0), ('1E+3', 0), ('1E-4', 4),
])
def test_source_decimal_places(value, places):
    assert decimal_places(D(value)) == places


@pytest.mark.parametrize('kind,value,places', [
    ('n', '397.575000', 3), ('n', '0.00000000', 0), ('n', '550.00', 0),
    ('n', '-1.2300', 2), ('n', '1E-3', 3), ('n', '1E+3', 0),
    ('n', None, None), ('e', '#DIV/0!', None), ('s', '1.12345', None),
])
def test_precision_matches_this_cells_displayed_original(kind, value, places):
    assert report_cell_precision({'kind': kind, 'value': value}) == places


def test_precision_does_not_round_long_originals_to_decimal_context():
    with localcontext() as ctx:
        ctx.prec = 6
        assert report_cell_precision(
            {'kind': 'n', 'value': '0.1234567890123456789012345000'}) == 25


@pytest.mark.parametrize('value,number_format,places,display,percent', [
    ('397.575000', '#0.000', 3, 3, False), ('1.200000', '#0.00', 2, 2, False),
    ('0', '#0.000', 3, 3, False), ('-1.2345', '0.000;[Red](0.00)', 2, 2, False),
    ('0.123456789', '#0.00%', 4, 2, True), ('0', '0.00%', 4, 2, True),
    ('1.2', '0.###', 1, 1, False),
])
def test_original_excel_number_format_defines_precision(value, number_format, places, display, percent):
    info = report_cell_format({'kind': 'n', 'value': value, 'number_format': number_format})
    assert (info['places'], info['display_places'], info['percent']) == (places, display, percent)


COMPUTED_COLUMNS = tuple(
    column for column, spec in S.F.items() if spec[1] in (S.COMPUTED, S.APPROXIMATE))
assert COMPUTED_COLUMNS, 'v2 应至少有一个可算/近似字段'
assert not set(COMPUTED_COLUMNS) & set(S.INHERITED_COLUMNS)


@pytest.mark.parametrize('column', COMPUTED_COLUMNS)
def test_every_computed_field_compares_at_the_cell_precision(column):
    """原值 1.23 与核算值 1.234 按本格 2 位比较后一致，未舍入核算值保留在证据里。"""
    subjects, aggregates, diag = dataset(**{column: '1.23'})
    reviewer = reviewer_for(subjects, aggregates, diag)
    value = Value(D('1.234'))
    reviewer.emit(subjects[0], column, value)
    result = reviewer.out[0]
    assert result['status'] == '一致'
    assert D(result['calculated']) == D('1.23')
    assert result['difference'] == 0
    assert result['evidence']['comparison_reported'] == '1.23'
    assert D(result['evidence']['difference_text']) == 0
    assert result['evidence']['output_precision']['places'] == 2
    assert result['evidence']['output_precision']['basis'] == 'report_cell_format'
    assert result['evidence']['output_precision']['rounding'] == 'ROUND_HALF_UP'
    assert result['evidence']['output_precision']['unrounded'] == '1.234'
    assert '最终核算值=ROUND(上述计算结果,2)' in result['evidence']['executed_formula']
    assert value.amount == D('1.234')


@pytest.mark.parametrize('column', COMPUTED_COLUMNS)
def test_every_computed_field_rounds_the_difference_to_the_same_precision(column):
    subjects, aggregates, diag = dataset(**{column: '1.24'})
    reviewer = reviewer_for(subjects, aggregates, diag)
    reviewer.emit(subjects[0], column, Value(D('1.234')))
    result = reviewer.out[0]
    assert result['status'] == '存在差异'
    assert D(result['calculated']) == D('1.23')
    assert D(result['difference']) == D('0.01')
    assert result['evidence']['difference_text'] == '0.01'


def test_fixed_three_place_format_overrides_shorter_numeric_value():
    subjects, aggregates, diag = dataset(V='1.2300', formats={'V': '#0.000'})
    reviewer = reviewer_for(subjects, aggregates, diag)
    reviewer.emit(subjects[0], 'V', Value(D('1.2301')))
    result = reviewer.out[0]
    assert result['status'] == '一致'
    assert result['calculated'] == '1.230'
    assert result['evidence']['comparison_reported'] == '1.230'
    assert D(result['evidence']['difference_text']) == 0
    assert result['evidence']['output_precision']['places'] == 3


def test_percentage_compares_rounded_original_and_expected_in_storage_units():
    subjects, aggregates, diag = dataset(Z='0.123456789', formats={'Z': '#0.00%'})
    reviewer = reviewer_for(subjects, aggregates, diag)
    reviewer.emit(subjects[0], 'Z', Value(D('0.12349')))
    result = reviewer.out[0]
    assert result['status'] == '一致'
    assert result['calculated'] == '0.1235'
    assert result['evidence']['comparison_reported'] == '0.1235'
    assert result['evidence']['difference_text'] == '0.0000'
    assert result['reported'] == '0.123456789'
    assert result['evidence']['output_precision']['percent'] is True


def test_difference_direction_is_reported_minus_expected():
    subjects, aggregates, diag = dataset(V='1.24')
    reviewer = reviewer_for(subjects, aggregates, diag)
    reviewer.emit(subjects[0], 'V', Value(D('1.234')))
    result = reviewer.out[0]
    assert result['evidence']['difference_direction'] == 'reported - expected'
    assert D(result['difference']) == D('0.01')


def test_engine_calculated_value_is_compared_at_cell_precision_end_to_end():
    from tests.test_sheet1_v2 import full_dataset, run
    results, _ = run(full_dataset())
    # BO 核算值 467415.40 与 General 格式原值 467415.4 应视为一致。
    assert results['BO']['status'] == '一致'
    assert results['BO']['calculated'] == '467415.4'
    assert results['BO']['evidence']['output_precision']['places'] == 1
    assert D(results['BO']['evidence']['output_precision']['unrounded']) == D('467415.40')

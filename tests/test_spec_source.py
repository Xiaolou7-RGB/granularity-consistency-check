"""单元格弹窗的出处：v2 任务引说明书实际页签/行，历史任务保留旧的 Sheet1 行号。"""
from copy import deepcopy

from openpyxl import load_workbook

from app.rules.catalog import load
from app.services.spec_source import (
    DERIVE_SHEET, FIELD_SHEET, PARAMETER_SHEET, SPEC, _columns, citation,
)


def rule(column):
    return next(item for item in load()['rules'] if item['column'] == column)


def test_field_citation_points_at_the_row_that_lists_the_field():
    assert citation(rule('M')) == f'规则快照「{FIELD_SHEET}」第 5 行。'
    assert citation(rule('W')) == f'规则快照「{FIELD_SHEET}」第 31 行。'
    assert citation(rule('AK')) == f'规则快照「{FIELD_SHEET}」第 33 行。'


def test_range_rows_cover_every_inherited_column():
    assert citation(rule('AY')) == f'规则快照「{FIELD_SHEET}」第 42 行。'
    assert citation(rule('BN')) == f'规则快照「{FIELD_SHEET}」第 42 行。'
    assert citation(rule('BP')) == f'规则快照「{FIELD_SHEET}」第 43 行。'


def test_self_derived_parameters_cite_the_parameter_and_its_derivation():
    assert citation(rule('AD')) == f'规则快照「{PARAMETER_SHEET}」A6（第 32 行）；推导见「{DERIVE_SHEET}」第 7 条。'
    assert citation(rule('AE')) == f'规则快照「{PARAMETER_SHEET}」A7（第 33 行）；推导见「{DERIVE_SHEET}」第 8 条。'
    assert citation(rule('AG')) == f'规则快照「{PARAMETER_SHEET}」A8（第 34 行）；推导见「{DERIVE_SHEET}」第 9 条。'
    assert citation(rule('AF')) == f'规则快照「{DERIVE_SHEET}」第 9 条（① + ② + ③）。'


def test_columns_without_a_field_row_fall_back_to_the_rule_id():
    assert citation(rule('A')) == '规则快照 R01（A 列）。'
    assert citation(rule('E')) == '规则快照 R05（E 列）。'
    assert citation(rule('AI')) == '规则快照 R35（AI 列）。'


def test_legacy_snapshots_keep_their_own_source_line():
    historical = deepcopy(rule('O'))
    historical.pop('steps', None)
    assert citation(historical) is None


def test_every_v2_rule_gets_a_citation_that_is_not_the_legacy_sheet():
    for item in load()['rules']:
        text = citation(item)
        assert text, item['id']
        assert 'Sheet1' not in text
        assert '3_字段计算规格」第 31 行' not in text or item['column'] == 'W'


def test_cited_field_rows_really_name_the_column():
    workbook = load_workbook(SPEC, read_only=True, data_only=True)
    try:
        sheet = workbook[FIELD_SHEET]
        rows = {row: str(cell or '') for row, (cell,) in enumerate(
            sheet.iter_rows(min_col=2, max_col=2, values_only=True), start=1)}
    finally:
        workbook.close()
    for item in load()['rules']:
        text = citation(item)
        if FIELD_SHEET not in text:
            continue
        row = int(text.split('第 ')[1].split(' 行')[0])
        assert item['column'] in _columns(rows[row]), (item['column'], row, rows[row])

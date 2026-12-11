"""Reviewer-facing narrative must describe the recorded v2 facts in plain words."""
from openpyxl import Workbook
import pytest

from app.rules.catalog import load
from app.services.explanation_evidence import build_review
from tests.test_sheet1_v2 import dataset, full_dataset, run

RULES = {rule['id']: rule for rule in load()['rules']}
COLUMN_RULES = {rule['column']: rule for rule in load()['rules']}


def report_file(tmp_path, data):
    """A synthetic report workbook holding the same row as the test dataset."""
    path = tmp_path / '待核报表.xlsx'
    subjects = data[0]
    book = Workbook()
    sheet = book.active
    sheet.title = 'sheet1'
    ordered = load()['rules']
    sheet.append([rule['name'] for rule in ordered])
    subject = subjects[0]
    sheet.append([subject['cells'].get(rule['column'], {}).get('value') for rule in ordered])
    book.save(path)
    book.close()
    return {'report': {'name': path.name, 'path': path}, 'load': {'name': '负荷明细.xlsx'}}


def review_for(data, column, files=None):
    results, _ = run(data)
    result = results[column]
    return build_review(result, COLUMN_RULES[column], files or {})


def narrative(data, column, files=None):
    return '\n'.join(review_for(data, column, files)['paragraphs'])


def test_inherited_column_narrative_explains_it_is_taken_from_the_report():
    # 有值的继承列：说明“直接取原值、未做独立复算”，结论仍是一致。
    review = review_for(dataset(H='100'), 'H')
    text = '\n'.join(review['paragraphs'])
    assert '继承字段' in text and '不做独立复算' in text
    assert '本项结果为“一致”' in text
    # 原表空白的继承列：说明按本月无该项处理。
    review = review_for(dataset(AY=None), 'AY')
    text = '\n'.join(review['paragraphs'])
    assert '原表该格为空白' in text and '本月无该项' in text
    assert review['paragraphs'] and all(isinstance(item, str) and item for item in review['paragraphs'])
    # 可勾稽的继承列：说明用报表内部关系复算。
    review = review_for(dataset(G='100', H='100', AY='0', BB='0'), 'G')
    text = '\n'.join(review['paragraphs'])
    assert '报表内部勾稽关系' in text and 'G = H + AY + BB' in text
    assert '本项结果为“一致”' in text


def test_attribute_is_left_unverified_and_never_reported_missing():
    files = {'report': {'name': '待核报表.xlsx'}}
    # 属性没有档案来源：不论原表填没填，都按约定不核算、结论一致。
    for data in (dataset(E=None), dataset()):
        text = narrative(data, 'E', files)
        assert '待核报表.xlsx' in text and 'E2' in text
        assert '属性（E2）' in text or 'E2（属性）' in text
        assert '本项按约定不核算' in text and '不参与一致/不一致判定' in text
        assert '“一致”' in text
        assert '“依据不足”' not in text
        assert all(word not in text for word in ('独立路径', '补充路径', '覆盖说明', '禁止', 'COUNTIF', '差额方向：'))
    assert '原表填写的是空白' in narrative(dataset(E=None), 'E', files)


def test_consistent_computation_describes_source_method_and_outcome():
    text = narrative(full_dataset(), 'O')
    assert '共找到1条记录' in text
    assert '日前电费（AR列）' in text
    assert '直接加总，不再逐点舍入' in text
    assert '两者相同，差额为0，本项结果为“一致”' in text
    # 已改为直接取源列合计，不再出现旧的逐点量价舍入描述。
    assert '单点电费保留 2 位' not in text and '日前电价（Z列）' not in text


def test_difference_outcome_uses_reported_minus_expected():
    text = narrative(full_dataset(O='400001'), 'O')
    assert '原表是400001 元' in text
    assert '原表比计算结果多1 元' in text
    assert '本项结果为“不一致”' in text
    assert 'ROUND(' not in text


def test_report_arithmetic_substitutes_concrete_cells(tmp_path):
    data = full_dataset()
    review = review_for(data, 'J', report_file(tmp_path, data))
    text = '\n'.join(review['paragraphs'])
    assert '代入核对' in text
    assert 'H2）=1100' in text and 'I2）=1000' in text
    assert '1100 - 1000 = 100 MWh' in text
    assert '代入核对' in review['paragraphs'][-2] or '代入核对' in review['paragraphs'][-1]


def test_interval_sample_explains_one_real_recovery_point():
    text = narrative(full_dataset(), 'AM')
    assert '以「汇总」页签第 2 行为例' in text
    assert '日前电量 1000、实时电量 1200' in text
    assert '日前电价 400.00、实时电价 300.00' in text
    assert '该时段回收费 = 8400 元' in text


def test_identity_narrative_preserves_leading_zeroes_without_inventing_difference():
    review = review_for(dataset(), 'B')
    assert '原表填写的是0001' in review['paragraphs'][0]
    assert '比对值是0001' in review['cause'] and '原表是0001' in review['cause']
    assert '差额为0' not in review['cause']


def test_missing_comparison_value_is_not_described_as_zero():
    data = dataset()
    data[0][0]['code'] = '9999'
    data[0][0]['cells']['B']['value'] = '9999'
    text = narrative(data, 'O')
    assert '没有在复核依据表中找到对应记录' in text
    assert '“不一致”' in text
    assert '依据不足' not in text
    assert '0 元' not in text


@pytest.mark.parametrize('column', ['H', 'I'])
def test_missing_required_usage_is_explained_as_inconsistent(column):
    text = narrative(full_dataset(**{column: None}), column)
    assert '“不一致”' in text
    assert '本月无该项' not in text
    assert '因此本项结果为“一致”' not in text


@pytest.mark.parametrize('column', ['O', 'AM', 'H'])
def test_v2_narrative_does_not_repeat_legacy_policy_jargon(column):
    text = narrative(fullDatasetWithMismatch(), column)
    assert all(word not in text for word in (
        '独立路径', '补充路径', '覆盖说明', '候选', 'COUNTIF', '不得', '规则限制'))


def fullDatasetWithMismatch():
    return full_dataset(O='400001', AM='1')

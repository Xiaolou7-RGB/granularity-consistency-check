"""Display-only algorithm references: v2 task snapshots plus legacy fallback."""
from copy import deepcopy
import re

import pytest

from app.rules import spec_v2 as S
from app.rules.catalog import load
from app.services.algorithm_reference import (
    SPEC_FILE, SPEC_SHEET, algorithm_reference, load_reference, parse_steps, plain_terms,
)


def test_all_72_rules_expose_exactly_three_steps_from_the_v2_spec():
    rules = load()['rules']
    assert len(rules) == 72
    assert SPEC_FILE == '颗粒度表计算规则_开发说明书_v2.xlsx'
    assert SPEC_SHEET == '3_字段计算规格'
    for rule in rules:
        reference = algorithm_reference(rule)
        assert reference is not None, rule['id']
        assert reference['file'] == SPEC_FILE
        assert reference['sheet'] == SPEC_SHEET
        assert reference['display_only'] is True
        assert reference['source_row'] == rule['source_row']
        assert [step['title'] for step in reference['steps']] == ['第一步', '第二步', '第三步']
        spec_steps = S.F[rule['column']][6]
        assert len(spec_steps) == 3
        for step, text in zip(reference['steps'], spec_steps, strict=True):
            title, body = text.split('：', 1)
            assert step['title'] == title
            assert step['body'] == body
        # 第三步（与哪里核对）必须与字段规格逐字一致。
        assert reference['steps'][2]['body'] == spec_steps[2].split('：', 1)[1]


def test_reference_returns_the_task_snapshot_steps_verbatim():
    rule = deepcopy(load()['rules'][0])
    rule['steps'] = [
        {'title': '第一步', 'body': '快照第一步'},
        {'title': '第二步', 'body': '快照第二步'},
        {'title': '第三步', 'body': '快照第三步'},
    ]
    reference = algorithm_reference(rule)
    assert [step['body'] for step in reference['steps']] == ['快照第一步', '快照第二步', '快照第三步']
    assert reference['file'] == SPEC_FILE and reference['sheet'] == SPEC_SHEET


def test_legacy_reference_is_only_used_when_the_task_has_no_steps():
    reference = load_reference()
    rule = deepcopy(load()['rules'][0])
    rule['steps'] = ()
    item = algorithm_reference(rule)
    assert item is not None
    expected = reference['rules'][rule['id']]
    assert (item['column'], item['name']) == (expected['column'], expected['name'])
    assert item['file'] == reference['file']
    assert item['sheet'] == reference['sheet']
    assert item['cell'] == expected['cell']
    assert item['steps'][0]['body'] == plain_terms(expected['steps'][0]['body'])
    assert all(not re.search(r'T\d{2}', step['body']) for step in item['steps'])


def test_legacy_reference_does_not_attach_to_a_different_field():
    reference_rules = load_reference()['rules']
    sample = deepcopy(load()['rules'][0])
    sample['steps'] = ()
    assert sample['id'] in reference_rules

    changed_column = deepcopy(sample)
    changed_column['column'] = 'B'
    assert algorithm_reference(changed_column) is None

    changed_name = deepcopy(sample)
    changed_name['name'] = '历史不同含义的字段'
    assert algorithm_reference(changed_name) is None

    unknown = deepcopy(sample)
    unknown['id'] = 'R99'
    assert algorithm_reference(unknown) is None


def test_plain_terms_spells_out_checklist_codes():
    text = '价格乘数取清单T02，阈值及位数按清单已定项，不临时猜数。'
    rewritten = plain_terms(text)
    assert 'T02' not in rewritten
    assert '价格乘数与阈值、位数均按已定项取值' in rewritten

    mixed = plain_terms('按T02核实价格处理，见T17。')
    assert not re.search(r'T\d{2}', mixed)
    assert '价格处理' in mixed and '版本与尾差' in mixed


@pytest.mark.parametrize('text', [
    '第一步：取数\n说明\n第三步：核对\n说明',
    '第二步：计算\n说明\n第一步：取数\n说明\n第三步：核对\n说明',
    '第一步：取数\n第二步：计算\n说明\n第三步：核对\n说明',
])
def test_incomplete_or_reordered_algorithms_are_not_silently_displayed(text):
    with pytest.raises(ValueError):
        parse_steps(text)


def test_parse_steps_keeps_three_ordered_steps():
    steps = parse_steps('第一步：取数\n说明一\n第二步：计算\n说明二\n第三步：核对\n说明三')
    assert [step['title'] for step in steps] == ['第一步：取数', '第二步：计算', '第三步：核对']
    assert [step['body'] for step in steps] == ['说明一', '说明二', '说明三']

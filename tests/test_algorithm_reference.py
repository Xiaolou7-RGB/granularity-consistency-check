from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

from openpyxl import load_workbook
import pytest

from app.rules.catalog import load
from app.services.algorithm_reference import algorithm_reference, load_reference, parse_steps, plain_terms


def test_all_72_step_references_match_the_supplied_workbook_d_column():
    reference = load_reference()
    path = Path('docs') / reference['file']
    assert sha256(path.read_bytes()).hexdigest() == reference['source_sha256']
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = book['字段规则']
        rows = list(sheet.iter_rows(min_row=2, max_row=73, values_only=True))
    finally:
        book.close()
    assert len(reference['rules']) == len(rows) == 72
    for row_number, (row, rule) in enumerate(zip(rows, load()['rules'], strict=True), 2):
        item = algorithm_reference(rule)
        assert (item['column'], item['name']) == row[:2]
        assert item['text'] == row[3]
        assert item['sheet'] == '字段规则' and item['cell'] == f'D{row_number}'
        assert len(item['steps']) == 3 and item['display_only']
        assert '\n'.join(part for step in item['steps'] for part in (step['title'],step['body'])) == plain_terms(row[3].strip())
        assert not re.search(r'T\d{2}', item['steps'][1]['body'] + item['steps'][0]['body'] + item['steps'][2]['body'])
    q = algorithm_reference(load()['rules'][16])
    assert q['cell'] == 'D18' and '实时减日前' in q['steps'][1]['body']


def test_reference_does_not_attach_to_a_different_historical_field():
    rule = deepcopy(load()['rules'][16])
    rule['column'] = 'O'
    assert algorithm_reference(rule) is None
    rule = deepcopy(load()['rules'][16])
    rule['name'] = '历史不同含义的字段'
    assert algorithm_reference(rule) is None


@pytest.mark.parametrize('text', [
    '第一步：取数\n说明\n第三步：核对\n说明',
    '第二步：计算\n说明\n第一步：取数\n说明\n第三步：核对\n说明',
    '第一步：取数\n第二步：计算\n说明\n第三步：核对\n说明',
])
def test_incomplete_or_reordered_algorithms_are_not_silently_displayed(text):
    with pytest.raises(ValueError):
        parse_steps(text)

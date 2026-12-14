"""Exercise the display-only source guide against the actual rules and guidance."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from app.rules.catalog import load
from app.services.field_guidance import guidance


@pytest.fixture(scope='module')
def sources():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required to execute the browser source guide')
    snapshot = load()
    items = [dict(column=r['column'], name=r['name'], guidance=guidance(r, snapshot, []))
             for r in snapshot['rules']]
    data = dict(month='2026-06', items=items,
                files=[dict(role='load', name='本月负荷.xlsx'), dict(role='report', name='本轮报表.xlsx')])
    script = (Path(__file__).parents[1] / 'app/static/field-sources.js').read_text(encoding='utf-8')
    script += """
const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const original = JSON.stringify(data);
const result = {};
for (const field of data.items.slice(6)) {
  const plan = fieldSourceGuide(field, data, {monthly_reference_price:'331.20'});
  if (!plan) throw Error('Missing source for ' + field.column);
  result[field.column] = plan.sections.map(s=>s.label+' '+s.text).concat(plan.scope).join('\\n');
}
if (JSON.stringify(data)!==original) throw Error('Mutated cached response');
const ab = data.items.find(r=>r.column==='AB');
ab.guidance.rule_version = 'historical';
if (fieldSourceGuide(ab,data)!==null) throw Error('Unknown rules must keep their saved source');
process.stdout.write(JSON.stringify(result));
"""
    output = subprocess.run([node, '-e', script], input=json.dumps(data), encoding='utf-8',
                            check=True, capture_output=True)
    return json.loads(output.stdout)


def test_entire_visible_field_range(sources):
    assert len(sources) == 66
    for text in sources.values():
        assert text and 'undefined' not in text and '计算值 ' not in text
    assert '331.20' in sources['AC'] and '本月负荷.xlsx' not in sources['AC']
    assert '本轮报表.xlsx' in sources['AI'] and '本月负荷.xlsx' not in sources['AI']


def test_ratio_and_same_letter_different_workbooks(sources):
    for token in ('分子 · AA 年度交易净合约电量', '负荷侧「汇总」G 列', 'AL 列（年度省间绿电电量）',
                  '分母 · I 各日日清电量累计值', '颗粒度报表「sheet1」I 列', '2026-06', '本月负荷.xlsx', '本轮报表.xlsx'):
        assert token in sources['AB']
    assert '实时电量' not in sources['AB']
    assert 'AA 列（实时电量）' in sources['K']
    assert '扣除 AI 列省内绿电电量' in sources['Z']
    assert '负荷侧「汇总」Y 列' in sources['P']
    assert '源电费' in sources['AF'] and 'AS 列' in sources['AF']


def test_allocation_and_report_only_relations(sources):
    assert '全市场' in sources['AL'] and '返还比例' in sources['AL']
    assert '本轮按规则取 0' in sources['AO']
    assert '年度回收开关' in sources['AP'] and '分摊比例' in sources['AP']
    assert sources['BR'].count('AH · 返还比例') == 1
    for col in ('K','O','Q','W','AJ','AK','AM','AL','AN','AO','AP'):
        assert col+' · ' in sources['BO']
    for col in ('BP','BQ','BS','BT'):
        assert '本月负荷.xlsx' not in sources[col] and '均取上传原值' in sources[col]

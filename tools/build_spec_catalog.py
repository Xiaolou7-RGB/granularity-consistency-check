# -*- coding: utf-8 -*-
"""Rebuild the packaged rule catalogue from the v2 development spec.

The 72 field names and column letters are the report headers and must not change;
only the described source, calculation, formula, boundary and capability text is
replaced with 《颗粒度表计算规则_开发说明书_v2》. Run after editing
app/rules/spec_v2.py:

    uv run python tools/build_spec_catalog.py
"""
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openpyxl.utils import get_column_letter  # noqa: E402

from app.rules import spec_v2 as S  # noqa: E402

CATALOG = ROOT / 'app' / 'rules' / 'catalog.json'
PROVENANCE = '开发说明书v2 · 3_字段计算规格'


def main():
    payload = json.loads(CATALOG.read_text(encoding='utf-8'))
    rules = payload['rules']
    if len(rules) != 72 or [rule['column'] for rule in rules] != list(S.COLUMNS):
        raise SystemExit('内置目录的 72 列顺序与 spec_v2 不一致，先核对列序')
    current = S.F
    for index, rule in enumerate(rules):
        column = rule['column']
        if rule['id'] != f'R{index + 1:02}' or column != get_column_letter(index + 1):
            raise SystemExit(f'规则号与列不对应：{rule["id"]} {column}')
        stage, status, source, calculation, formula, special, steps, unit = current[column]
        parsed = []
        for step in steps:
            title, _, body = step.partition('：')
            parsed.append({'title': title, 'body': body.strip()})
        rule.update(
            source=source, calculation=calculation, formula=formula, special=special,
            capability=status, provenance=PROVENANCE,
            auxiliary_method=f'{stage} · {status}',
            auxiliary_inputs=source, auxiliary_formula=formula, boundary=special,
            stage=stage, field_status=status, unit=unit,
            steps=parsed,
        )
    payload['schema'] = 'sheet1-v2'
    payload['source'] = '颗粒度表计算规则_开发说明书_v2.xlsx'
    payload['source_sheet'] = '3_字段计算规格'
    payload.pop('source_sha256', None)
    CATALOG.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'wrote {CATALOG} ({len(rules)} rules)')


if __name__ == '__main__':
    main()

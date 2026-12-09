"""Read the supplied workbook's D column into the packaged UI reference."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.rules.catalog import load
from app.services.algorithm_reference import REFERENCE, parse_steps


def build(path):
    expected = load()['rules']
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = book['字段规则']
        rows = list(sheet.iter_rows(values_only=True))
    finally:
        book.close()
    if len(rows) != 73 or rows[0][:4] != ('原列', '颗粒度表字段', '公式及取数', '算法（取数→计算→核对）'):
        raise ValueError('字段规则页的范围或表头不匹配')
    rules = {}
    for row_number, (row, rule) in enumerate(zip(rows[1:], expected, strict=True), 2):
        if row[:2] != (rule['column'], rule['name']):
            raise ValueError(f'字段规则!A{row_number}:B{row_number} 与字段目录不匹配')
        if not isinstance(row[3], str) or row[3].startswith('='):
            raise ValueError(f'字段规则!D{row_number} 必须为算法说明文本')
        rules[rule['id']] = {'column': rule['column'], 'name': rule['name'],
                             'cell': f'D{row_number}', 'text': row[3], 'steps': parse_steps(row[3])}
    return {'schema': 'algorithm-reference-v1', 'file': path.name, 'sheet': '字段规则',
            'source_sha256': sha256(path.read_bytes()).hexdigest(), 'rules': rules}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('workbook', type=Path)
    args = parser.parse_args()
    payload = build(args.workbook)
    REFERENCE.write_text(json.dumps(payload, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(f"Imported {len(payload['rules'])} field algorithms from 字段规则!D2:D73")

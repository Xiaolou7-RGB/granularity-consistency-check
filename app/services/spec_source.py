"""《颗粒度表计算规则_开发说明书_v2》里每条规则的位置，用于单元格弹窗的出处标注。

只做说明，不参与任何计算。规则文字来自任务创建时固化的 rules.json 快照；这里只是
把快照里的规则映射回说明书对应页签的行/条，避免继续显示旧《规则表》Sheet1 的行号。

说明书里，72 个报表列并不都在「3_字段计算规格」：
- 大多数字段有单独一行；
- AD/AE/AG 是 S0 自算参数（1_输入与配置 A6/A7/A8，推导见 2_参数自算推导）；
- AF（日前实时合约费用）没有单独参数行，它是 A8 推导里的 ①+②+③；
- A–F（结构核验、主体身份）与 AI（机制电量继承）没有字段行，回退到规则号。
"""
from functools import lru_cache
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

SPEC_FILE = '颗粒度表计算规则_开发说明书_v2.xlsx'
FIELD_SHEET = '3_字段计算规格'
PARAMETER_SHEET = '1_输入与配置'
DERIVE_SHEET = '2_参数自算推导'
SPEC = Path(__file__).resolve().parents[1] / 'rules' / SPEC_FILE

# 自算参数：报表列 → 1_输入与配置 的参数编码；AF 只出现在调节资金 A8 的推导里。
PARAMETER_CELLS = {'AD': 'A6', 'AE': 'A7', 'AG': 'A8'}
PARAMETER_STEPS = {'AD': 7, 'AE': 8, 'AF': 9, 'AG': 9}


def _columns(text):
    """把 «M» / «BP/BQ/BS/BT» / «AR~AX» 这样的字段栏展开成列字母。"""
    text = text.strip()
    if '~' in text:
        left, right = (part.strip() for part in text.split('~', 1))
        if left.isalpha() and right.isalpha():
            start, end = column_index_from_string(left), column_index_from_string(right)
            return [get_column_letter(index) for index in range(start, end + 1)]
    if '/' in text:
        return [part.strip() for part in text.split('/') if part.strip().isalpha()]
    return [text] if text.isalpha() else []


@lru_cache(maxsize=1)
def locations():
    """返回 ({列: 3_字段计算规格 行号}, {参数编码: 1_输入与配置 行号})。"""
    fields, parameters = {}, {}
    try:
        workbook = load_workbook(SPEC, read_only=True, data_only=True)
    except (OSError, KeyError):
        return fields, parameters
    try:
        try:
            sheet = workbook[FIELD_SHEET]
            for row, (cell,) in enumerate(sheet.iter_rows(min_col=2, max_col=2, values_only=True), start=1):
                for column in _columns(str(cell or '')):
                    fields.setdefault(column, row)
        except KeyError:
            pass
        try:
            sheet = workbook[PARAMETER_SHEET]
            for row, (cell,) in enumerate(sheet.iter_rows(min_col=1, max_col=1, values_only=True), start=1):
                code = str(cell or '').strip()
                if code in PARAMETER_CELLS.values():
                    parameters[code] = row
        except KeyError:
            pass
    finally:
        workbook.close()
    return fields, parameters


def citation(rule):
    """弹窗里「查看计算公式」下方的出处；历史任务（快照无 v2 三步算法）返回 None。"""
    if not rule.get('steps'):
        return None
    column = str(rule.get('column', '')).strip()
    fields, parameters = locations()
    if column in PARAMETER_CELLS:
        code = PARAMETER_CELLS[column]
        row = parameters.get(code)
        where = f'{code}（第 {row} 行）' if row else code
        return f'规则快照「{PARAMETER_SHEET}」{where}；推导见「{DERIVE_SHEET}」第 {PARAMETER_STEPS[column]} 条。'
    if column == 'AF':
        return f'规则快照「{DERIVE_SHEET}」第 {PARAMETER_STEPS[column]} 条（① + ② + ③）。'
    row = fields.get(column)
    if row:
        return f'规则快照「{FIELD_SHEET}」第 {row} 行。'
    return f'规则快照 {rule.get("id", "")}（{column} 列）。'

"""Evidence from the supplied month-end worksheet, kept separate from raw-data checks."""
from collections import defaultdict
from decimal import Decimal
from functools import cached_property

from app.ingest.excel import value

SHEET = '规则月结'
LOGIC_HEADERS = {'N': '市场主体', 'X': '中长期合约量', 'Y': '合约量合约价乘积'}
MONTHLY_HEADERS = {
    'M': '日前电费', 'N': '实时电费', 'O': '合约电费', 'Q': '返还比例',
    'R': '中长期净合约量', 'S': '中长期合约比例', 'J': '日清电量',
    'V': '超额获利回收', 'Y': '超额获利返还', 'AD': '超额回收电量',
    'AH': '中长期合约均价',
}


class ContractStatistics:
    def __init__(self):
        self.quantity = Decimal(0)
        self.amount = Decimal(0)
        self.rows = 0
        self.numeric_rows = 0
        self.invalid_rows = []

    def add(self, number, row):
        self.rows += 1
        quantity, amount = value(row, 'X'), value(row, 'Y')
        if quantity is None and amount is None:
            return  # Excel SUM and SUMIFS ignore empty cells.
        if not isinstance(quantity, Decimal) or not isinstance(amount, Decimal):
            self.invalid_rows.append(number)
            return
        self.numeric_rows += 1
        self.quantity += quantity
        self.amount += amount

    def ratio(self):
        if self.invalid_rows or not self.numeric_rows:
            raise ValueError('逻辑表 X/Y 缺有效合约量费或存在异常')
        return self.amount / self.quantity if self.quantity else None

    def evidence(self):
        return {'columns': ['X', 'Y'], 'record_count': self.rows, 'numeric_rows': self.numeric_rows,
                'quantity': str(self.quantity), 'amount': str(self.amount)}


class LogicStatistics:
    def __init__(self):
        self.market = ContractStatistics()
        self.by_name = defaultdict(ContractStatistics)

    def add(self, number, row):
        self.market.add(number, row)
        name = value(row, 'N')
        if name is not None:
            self.by_name[str(name)].add(number, row)


class MonthlyComparison:
    def __init__(self, rows, aggregates, diagnostics):
        self.rows = rows
        self.headers = diagnostics.get('settlement', {}).get('sheets', {})
        self.rows_by_name = defaultdict(list)
        self.codes_by_name = defaultdict(set)
        for row in rows:
            self.rows_by_name[row['name']].append(row)
        for code, aggregate in aggregates.items():
            for name, _ in aggregate.identities:
                self.codes_by_name[name].add(code)
        self.codes = set(aggregates)

    def require_columns(self, sheet, labels):
        headers = self.headers.get(sheet, {}).get('headers', {})
        missing = [column for column, label in labels.items() if headers.get(column) != label]
        if missing:
            raise ValueError(f'{sheet}表头不匹配或缺失：' + '、'.join(missing))

    def subject(self, name, code):
        if self.codes_by_name.get(name) != {code}:
            raise ValueError('月结主体名称未唯一匹配负荷主体编码')
        rows = self.rows_by_name.get(name, [])
        if len(rows) != 1:
            raise ValueError('规则月结 G 列缺少唯一的主体行')
        return rows[0]

    @cached_property
    def market_rows(self):
        codes = set()
        for row in self.rows:
            matches = self.codes_by_name.get(row['name'], set())
            if len(matches) != 1 or codes.intersection(matches):
                raise ValueError('规则月结市场主体存在未匹配或重复行，不能汇总')
            codes.update(matches)
        if not codes or codes != self.codes:
            raise ValueError('规则月结主体范围与负荷汇总市场范围不一致，不能汇总')
        return self.rows

    def market_amount(self, columns):
        self.require_columns(SHEET, {c: MONTHLY_HEADERS[c] for c in columns})
        rows = self.market_rows
        totals = {column: sum((number(row, column) for row in rows), Decimal(0)) for column in columns}
        evidence = worksheet_evidence(columns, scope='market', subject_count=len(rows),
                                      source_rows=sorted(row['row'] for row in rows),
                                      column_totals={column: str(total) for column, total in totals.items()})
        return sum(totals.values(), Decimal(0)), evidence


def number(row, column):
    cell = row['cells'].get(column, {})
    if cell.get('kind') != 'n' or cell.get('value') is None:
        raise ValueError(f"{SHEET}!{column}{row['row']} 为空、公式错误或不是数值")
    return Decimal(cell['value'])


def worksheet_evidence(columns, row=None, **extra):
    evidence = {'role': 'settlement', 'sheet': SHEET, 'columns': list(columns),
                'evidence_level': 'formula_cache_comparison', **extra}
    if row:
        evidence.update(source_row=row['row'], source_cells={
            f"{column}{row['row']}": row['cells'][column]['value']
            for column in columns if column in row['cells']
        })
    return evidence

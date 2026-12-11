"""Load-only generation: reuse Decimal formulas, never create review conclusions."""
from decimal import Decimal, localcontext
from app.rules.v2 import Computation
from app.rules import spec_v2 as S
from app.rules.numeric import rounded

VERSION = 'generated-format-1'
INDEPENDENT = set('M N O Q R S T U V W X Y AA AC AD AE AF AG AM AQ AT'.split())
DEPENDENCIES = {
    'G': ['report.H', 'report.AY', 'report.BB'], 'H': ['report.H'], 'I': ['report.I'],
    'J': ['report.H', 'report.I'], 'K': ['report.H', 'report.I'], 'L': ['report.I（全市场）'],
    'P': ['report.I'], 'Z': ['report.I'], 'AB': ['report.I'], 'AH': ['report.I', 'L'],
    'AJ': ['AH'], 'AK': ['report.I'], 'AL': ['AK（全市场）', 'AH'], 'AN': ['AH'],
    'AO': ['report.I'], 'AP': ['AH'], 'BO': ['K', 'AJ', 'AK', 'AL', 'AN', 'AP'],
    'BP': ['report.BQ', 'report.AL', 'report.AN', 'report.AP'],
    'BQ': ['report.BP', 'report.AL', 'report.AN', 'report.AP'],
    'BR': ['BO', 'report.H'], 'BS': ['report.BP', 'report.H'], 'BT': ['report.BQ', 'report.H'],
}


class _Market:
    def __init__(self, owner): self.owner = owner
    def __getitem__(self, key): return Computation.s0.fget(self.owner)[key]


class LoadComputation(Computation):
    @property
    def s0(self):
        # Old _compute eagerly reads S0. Defer that read only for generation so
        # an unavailable market price does not suppress independent N/O/Q/W.
        return _Market(self)

    def report_number(self, code, column):
        raise ValueError('暂未计算：缺少颗粒度报表 ' + column)


def display_format(rule):
    c, unit = rule['column'], rule['unit']
    places = 3 if c in ('M', 'X', 'AC') else 2 if unit == '元' else 4
    return {'version': VERSION, 'places': places, 'percent': unit == '比例',
            'excel': '0.' + '0' * places + ('%' if unit == '比例' else '')}


def display(value, fmt):
    if value is None: return '—'
    if not isinstance(value, Decimal): return str(value)
    return format(rounded(value * (100 if fmt['percent'] else 1), fmt['places']), 'f') + ('%' if fmt['percent'] else '')


def generate(aggregates, diag, catalog):
    with localcontext() as ctx:
        ctx.prec = 65
        comp = LoadComputation(aggregates, [], diag, {k: Decimal(v) for k, v in catalog['conditions'].items()})
        rows = []
        for index, code in enumerate(sorted(aggregates), 1):
            identities = aggregates[code].identities
            name, kind = next(iter(identities)) if len(identities) == 1 else ('身份冲突', '未分类')
            identity = {'A': str(index), 'B': code, 'C': name, 'D': kind, 'F': diag['month']}
            cells = {}
            for rule in catalog['rules']:
                column = rule['column']; amount = None; reason = ''; evidence = {}
                deps = DEPENDENCIES.get(column, ['report.' + column])
                if column in identity:
                    amount = identity[column]
                    evidence = {'role': 'load', 'sheet': '汇总', 'source_rows': aggregates[code].rows[:10],
                                'columns': {'B': ['B'], 'C': ['A'], 'D': ['C']}.get(column, []),
                                'identity_conflicts': sorted(identities) if len(identities) != 1 else []}
                    if column in ('C', 'D') and len(identities) != 1:
                        amount = None; reason = '同编码主体名称或类型冲突'
                elif column in INDEPENDENT or column == 'AO' and not S.FEATURES['annual_recovery_enabled']:
                    value = comp.compute(code, column)
                    amount, reason, evidence = value.amount, value.reason, value.evidence
                    deps = []
                else:
                    reason = '暂未计算：缺少颗粒度报表来源或依赖 ' + '、'.join(deps)
                fmt = display_format(rule)
                cells[column] = dict(column=column, value_text=str(amount) if amount is not None else None,
                    display_value=display(amount, fmt), unit=rule['unit'],
                    availability='available' if amount is not None else 'source_error' if not deps or column in ('C','D') else 'missing_report',
                    reason=reason, dependencies=deps, evidence=evidence, display_format=fmt,
                    formula='AF = Σ负荷AR + Σ负荷AS + Σ重算W（全市场，沿用当前运行算法）' if column == 'AF' else rule['formula'],
                    rule_version=catalog['version'])
            rows.append(dict(ordinal=index, code=code, name=name, subject_type=kind, cells=cells))
        return rows

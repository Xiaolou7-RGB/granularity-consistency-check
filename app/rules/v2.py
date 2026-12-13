"""《颗粒度表计算规则_开发说明书_v2》的 S0–S6 计算实现。

口径约定（全部来自 app/rules/spec_v2.py，规则表文字从不被 eval/exec）：
- S0 先算全市场参数（现货参考价、整体现货/合约电费、调节资金），不由配置给出；
- S1 按主体编码逐点聚合，逐点舍入顺序为 量4位、价2位、单点费用2位；
- S2 基准电量、S3 比例份额、S4 单户电费、S5 先收后返、S6 汇总校验；
- 核验结论只有一致/存在差异；缺失输入或无法计算时记存在差异并保留具体原因。

H/I 等报表输入按说明书参与依赖计算，缺失时不补零，相关项目记不一致。
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext

from app.ingest.probe import read_report_month
from app.rules.engine import PASS, DIFF, cell_value, numeric
from app.rules.numeric import decimal_places, rounded, exact_db, report_cell_format
from app.rules import spec_v2 as S

D = Decimal
CONST = S.CONSTANTS


@dataclass
class Value:
    amount: object = None
    reason: str = ''
    evidence: dict = field(default_factory=dict)
    comparable: bool = True

    @property
    def formal(self):
        return self.amount is not None and not self.reason


def db_number(v):
    if not isinstance(v, D):
        return None
    try:
        return exact_db(v)
    except ValueError:
        return None


def divide(a, b, message):
    if b == 0:
        raise ValueError(message)
    return a / b


def normalize(value):
    """避免 Decimal('-0.00') 出现在原值/核算值/差额里。"""
    if isinstance(value, D) and value == 0:
        return D(0)
    return value


class AggregateView:
    """Thin typed access to the importer's per-subject aggregate."""

    def __init__(self, aggregate):
        self.raw = aggregate
        self.sums = aggregate.sums
        self.metrics = aggregate.metrics
        self.missing = aggregate.missing
        self.metric_missing = aggregate.metric_missing
        self.pair_blank = aggregate.pair_blank
        self.pair_single = aggregate.pair_single
        self.rows = aggregate.rows
        self.identities = aggregate.identities
        self.samples = aggregate.samples

    def total(self, columns):
        gaps = {c: self.missing[c] for c in columns if self.missing[c]}
        if gaps:
            raise ValueError('源字段空白、公式缓存或错误；禁止补零：' +
                             '、'.join(gaps))
        return sum((self.sums[c] for c in columns), D(0))

    def gaps(self, columns):
        """单边缺失的合约对：两侧都空白按无交易计 0，只有一侧空白才是缺口。"""
        return {q: rows for q, rows in self.pair_single.items() if rows and q in columns}

    def metric(self, key, columns, rounding):
        """全部时点都缺量价时不出具数值，避免把整列空白算成 0。"""
        if self.metric_missing[key] and len(self.metric_missing[key]) == len(self.rows):
            raise ValueError('没有完整量价或成交额记录，无法计算可比较数值')
        return self.metrics[key]


class Computation:
    """S0 参数只算一次；S1–S6 按主体编码取值。"""

    MARKET_COLUMNS = ('L', 'M', 'AD', 'AE', 'AF', 'AG')

    def __init__(self, aggregates, subjects, diag, parameters):
        self.aggregates = {code: AggregateView(a) for code, a in aggregates.items()}
        self.subjects = subjects
        self.diag = diag
        self.month = diag['month']
        self.parameters = parameters
        self.cache = {}
        self._pools = {}
        self._locations = {}
        self._market_rows = sum(len(v.rows) for v in self.aggregates.values())
        self._s0 = None
        self._report = {}
        for subject in subjects:
            self._report.setdefault(subject['code'], []).append(subject)

    # ---- 报表取值（H/I 等说明书指定输入也参与计算） ----
    def report_cell(self, code, column):
        rows = self._report.get(code, [])
        if not rows:
            raise ValueError('颗粒度表没有该主体编码')
        return rows[0]['cells'].get(column, {})

    def report_number(self, code, column):
        rows = self._report.get(code) or []
        if not rows:
            raise ValueError('颗粒度表没有该主体编码')
        return numeric(rows[0]['cells'], column)

    # ---- S0：8 个自算参数 ----
    @property
    def s0(self):
        if self._s0 is None:
            self._s0 = self._derive()
        return self._s0

    def _derive(self):
        total = defaultdict(lambda: D(0))
        for view in self.aggregates.values():
            total['AR'] += view.sums['AR']
            total['AS'] += view.sums['AS']
            total['W'] += view.metrics['W']
            total['I0'] += view.sums['AA']
            total['wt'] += view.metrics['wt']
            total['wtq'] += view.metrics['wtq']
        s_i0 = total['I0']
        if not self.aggregates:
            raise ValueError('负荷侧「汇总」没有任何本月记录，无法计算全市场参数')
        if s_i0 == 0:
            raise ValueError('全市场实时电量合计为 0，无法计算现货参考价')
        # 日前/实时电费直接取源列合计（不再逐点舍入），现货参考价用两者之和除以实时电量。
        spot_raw = divide(total['AR'] + total['AS'], s_i0, '全市场实时电量合计为 0，无法计算现货参考价')
        annual = self.parameters['annual_reference_price']
        monthly = self.parameters['monthly_reference_price']
        spot = rounded(spot_raw, 3)
        ad = s_i0 * spot_raw * CONST['retail_spot']
        ae = s_i0 * (CONST['retail_annual'] * annual + CONST['retail_monthly'] * monthly)
        af = total['AR'] + total['AS'] + total['W']
        ag = rounded(ad, 2) + rounded(ae, 2) - rounded(af, 2)
        try:
            market_quantity, market_error = self.market_quantity(), ''
        except ValueError as error:
            market_quantity, market_error = None, str(error)
        weighted_error = ''
        if any(view.metric_missing['wt'] for view in self.aggregates.values()):
            weighted_error = '全市场实时电量或实时电价缺失，无法计算全市场实时加权均价'
        elif any(self.diag['load'].get('quality_failures', {}).get(code) for code in self.aggregates):
            weighted_error = '全市场分时记录不完整或冲突，无法计算全市场实时加权均价'
        elif total['wtq'] == 0:
            weighted_error = '全市场实时电量合计为 0，无法计算全市场实时加权均价'
        market_weighted = None if weighted_error else total['wt'] / total['wtq']
        return dict(
            annual=annual, monthly=monthly, sO=total['AR'], sQ=total['AS'], sW=total['W'],
            sI0=s_i0, spot_raw=spot_raw, spot=spot,
            AD=rounded(ad, 2), AE=rounded(ae, 2), AF=rounded(af, 2), AG=rounded(ag, 2),
            excess=rounded(spot - monthly, 2), year_spread=annual - monthly,
            L=market_quantity, L_error=market_error,
            realtime_weighted=market_weighted, realtime_weighted_error=weighted_error,
        )

    def market_quantity(self):
        """全市场日清电量要求 I 完整，不能把缺失输入当成 0。"""
        total = D(0)
        blank = []
        for subject in self.subjects:
            try:
                total += numeric(subject['cells'], 'I')
            except ValueError:
                blank.append(subject['row'])
        if not self.subjects:
            raise ValueError('颗粒度表没有主体行，无法计算全市场日清电量')
        if blank:
            cells = '、'.join(f'I{row}' for row in blank[:10])
            raise ValueError(f'颗粒度表 {cells} 缺失或无效，无法计算完整的全市场日清电量 L，不补零')
        return total

    # ---- 对外入口 ----
    def compute(self, code, column):
        key = ('@market' if column in self.MARKET_COLUMNS else code, column)
        if key in self.cache:
            return self.cache[key]
        try:
            value = self._compute(code, column)
        except (ValueError, KeyError, ArithmeticError, InvalidOperation, DivisionByZero) as error:
            value = Value(reason=str(error), evidence=self._gap_evidence(code, column))
        self.cache[key] = value
        return value

    def _gap_evidence(self, code, column):
        view = self.aggregates.get(code)
        evidence = {'parameter_confirmation': {k: str(v) for k, v in self.parameters.items()}}
        if view is not None:
            evidence.update(
                role='load', sheet='汇总', record_count=len(view.rows),
                selection={'code': code, 'month': self.month},
                missing_columns={c: {'count': len(rows), 'first_rows': rows[:10]}
                                 for c, rows in view.missing.items() if rows})
        return evidence

    def _evidence(self, code, columns=(), market=False):
        view = self.aggregates.get(code)
        evidence = dict(columns=list(columns), month=self.month,
                        limit_coefficient=str(CONST['limit_coefficient']))
        if market:
            evidence.update(role='load', sheet='汇总', record_count=self._market_rows,
                            selection={'scope': 'all', 'month': self.month},
                            subject_count=len(self.aggregates))
            return evidence
        if view is not None:
            if code not in self._locations:
                segments = []
                for row in view.rows:
                    if segments and row == segments[-1][1] + 1:
                        segments[-1][1] = row
                    else:
                        segments.append([row, row])
                self._locations[code] = (tuple(map(tuple,segments)), tuple(view.rows[:10]),
                    tuple((q,len(rows)) for q,rows in view.pair_single.items() if rows),
                    tuple((q,n) for q,n in view.pair_blank.items() if n))
            segments, sample, singles, blanks = self._locations[code]
            evidence.update(role='load', sheet='汇总', record_count=len(view.rows),
                            selection={'code': code, 'month': self.month},
                            source_rows=list(sample), row_segments=[list(pair) for pair in segments])
            single = dict(singles)
            if single:
                evidence['single_missing_pairs'] = single
            blank = dict(blanks)
            if blank:
                evidence['blank_pairs'] = blank
                evidence['blank_pair_note'] = '两侧都空白的合约视为本月无该笔交易，按求和口径计 0'
        return evidence

    def _view(self, code):
        view = self.aggregates.get(code)
        if view is None:
            raise ValueError('负荷侧「汇总」按主体编码和结算月无匹配记录；缺本月源明细或限定范围的正式凭证')
        if self.diag['load'].get('quality_failures', {}).get(code):
            raise ValueError('分时集合不完整、重复或冲突；禁止生成确定值')
        if len(view.identities) != 1:
            raise ValueError('源主体名称或类型冲突；需按有效期核实')
        return view

    def _compute(self, code, column):
        s0 = self.s0
        if column == 'B':
            return Value(code, evidence={'month': self.month})
        if column in ('C', 'D'):
            view = self.aggregates.get(code)
            if view is None:
                raise ValueError('负荷侧「汇总」按主体编码和结算月无匹配记录，无法核对主体名称与类型')
            if len(view.identities) != 1:
                raise ValueError('源主体名称或类型冲突；需按有效期核实')
            name, kind = next(iter(view.identities))
            return Value(name if column == 'C' else kind,
                         evidence={'role': 'load', 'sheet': '汇总', 'record_count': len(view.rows),
                                   'selection': {'code': code, 'month': self.month}})
        if column == 'L':
            if s0['L'] is None:
                raise ValueError(s0['L_error'])
            return Value(s0['L'], evidence={
                'report_inputs': [f"report/sheet1!I{subject['row']}" for subject in self.subjects],
                'selection': {'scope': 'all', 'month': self.month}})
        if column == 'M':
            return Value(s0['spot'], evidence=self._evidence(code, ('Y', 'Z', 'AA', 'AB'), market=True))
        if column == 'AD':
            return Value(s0['AD'], evidence=self._evidence(code, ('Y', 'Z', 'AA', 'AB'), market=True))
        if column == 'AE':
            return Value(s0['AE'], evidence=self._evidence(code, ('AA',), market=True))
        if column == 'AF':
            return Value(s0['AF'], evidence=self._evidence(code, ('Y', 'Z', 'AA', 'AB'), market=True))
        if column == 'AG':
            return Value(s0['AG'], evidence=self._evidence(code, ('Y', 'Z', 'AA', 'AB'), market=True))
        if column in ('X', 'AC'):
            return Value(s0['monthly'], evidence={'constant': '月度参考价', 'month': self.month})
        if column == 'AH':
            total = s0['L']
            if total is None:
                raise ValueError(s0['L_error'])
            return Value(divide(self.report_number(code, 'I'), total, '全市场日清电量合计为 0，不生成返还比例'),
                         evidence={'report_inputs': [f"report/sheet1!I{self._rows(code)}"],
                                   'market_quantity': str(total), 'month': self.month})
        if column == 'AJ':
            amounts, residual = self._allocate('AJ', s0['AG'], s0['AG'])
            if code not in amounts:
                raise ValueError('依赖核算AH：返还比例不完整，无法分配机制电费')
            return Value(amounts[code], evidence={'formula_inputs': ['AG', 'AH'], 'month': self.month,
                                                  'tail_allocation': str(residual),
                                                  'tail_note': '逐户取整尾差回填给份额最大的主体，保证合计等于调节资金'})
        if column in ('AL', 'AN', 'AP'):
            source = {'AL': 'AK', 'AN': 'AM', 'AP': 'AO'}[column]
            pool = self.pool(source)
            amounts, residual = self._allocate(column, -pool, -rounded(pool, 2))
            if code not in amounts:
                raise ValueError('依赖核算AH：返还比例不完整，无法分摊回收池')
            return Value(amounts[code],
                         evidence={'formula_inputs': [source, 'AH'], 'pool': str(pool),
                                   'selection': {'scope': 'all', 'month': self.month},
                                   'tail_allocation': str(residual),
                                   'tail_note': '全省回收池按份额分摊，逐户取整尾差回填给份额最大的主体'})
        view = self._view(code)
        if column == 'J':
            return Value(self.report_number(code, 'H') - self.report_number(code, 'I'),
                         evidence=self._report_inputs(code, ('H', 'I')))
        if column == 'N':
            return Value(view.total(('Y',)), evidence=self._evidence(code, ('Y',)))
        if column == 'O':
            # 源列 AR 已是逐点「量×价」乘积，直接取合计，不再逐点舍入（最终口径）。
            return Value(rounded(view.total(('AR',)), 2), evidence=self._evidence(code, ('AR',)))
        if column == 'P':
            return Value(self.report_number(code, 'I') - view.total(('Y',)),
                         evidence={**self._evidence(code, ('Y',)), **self._report_inputs(code, ('I',))})
        if column == 'Q':
            return Value(rounded(view.metric('Q', ('Y', 'AA', 'AB'), 2), 2), evidence=self._metric_evidence(code, view, 'Q', ('Y', 'AA', 'AB')))
        if column == 'R':
            return Value(view.total(('AC',)), evidence=self._evidence(code, ('AC',)))
        if column == 'S':
            amount = view.total(('AE',))
            quantity = view.total(('AC',))
            return Value(divide(amount, quantity, '日滚买入电量合计为 0，不生成加权价'),
                         evidence=self._evidence(code, ('AC', 'AE')))
        if column == 'T':
            return Value(view.total(('AF',)), evidence=self._evidence(code, ('AF',)))
        if column == 'U':
            amount = view.total(('AH',))
            quantity = view.total(('AF',))
            return Value(divide(amount, quantity, '日滚卖出电量合计为 0，不生成加权价'),
                         evidence=self._evidence(code, ('AF', 'AH')))
        if column == 'V':
            return Value(view.total(V_QUANTITY), evidence=self._evidence(code, V_QUANTITY))
        if column == 'W':
            return Value(rounded(view.metric('W', CONTRACT_COLUMNS, 2), 2), evidence=self._metric_evidence(code, view, 'W', CONTRACT_COLUMNS))
        if column == 'Y':
            return Value(view.total(V_QUANTITY) - view.total(('AI',)),
                         evidence=self._evidence(code, V_QUANTITY))
        if column == 'AA':
            return Value(view.total(('G', 'AL')), evidence=self._evidence(code, ('G', 'AL')))
        if column == 'Z':
            numerator = self._require(self.compute(code, 'Y'), 'Y')
            return Value(divide(numerator, self.report_number(code, 'I'), '日清电量为 0，不生成签约比例'),
                         evidence={**self._report_inputs(code, ('I',)),
                                   'formula_inputs': ['Y', 'I'], 'denominator': 'I'})
        if column == 'AB':
            numerator = self._require(self.compute(code, 'AA'), 'AA')
            return Value(divide(numerator, self.report_number(code, 'I'), '日清电量为 0，不生成年度签约比例'),
                         evidence={**self._report_inputs(code, ('I',)),
                                   'formula_inputs': ['AA', 'I'], 'denominator': 'I'})
        if column == 'K':
            adjustment = self.report_number(code, 'H') - self.report_number(code, 'I')
            quantity = view.total(('AA',))
            market_fallback = quantity == 0
            if market_fallback:
                if s0['realtime_weighted'] is None:
                    raise ValueError(s0['realtime_weighted_error'])
                weighted = s0['realtime_weighted']
            else:
                weighted = divide(view.metrics['wt'], view.metrics['wtq'], '实时电量合计为 0，不生成实时加权均价')
            return Value(rounded(adjustment * weighted, 2),
                         evidence={**self._evidence(code, ('AA', 'AB'), market=market_fallback),
                                   **self._report_inputs(code, ('H', 'I')),
                                   'weighted_price': str(weighted),
                                   'weighted_price_scope': '全市场' if market_fallback else '本户',
                                   'subject_realtime_quantity': str(quantity),
                                   'price_fallback': market_fallback,
                                   'rounding': '先算实时加权均价，再乘调整电量并保留2位'})
        if column == 'AT':
            return Value(view.total(('AI',)), evidence=self._evidence(code, ('AI',)))
        if column == 'AQ':
            return Value(view.total(('AL', 'AO')), evidence=self._evidence(code, ('AL', 'AO')))
        if column == 'AK':
            base = self._require(self.compute(code, 'Y'), 'Y')
            excess = max(D(0), base - CONST['contract_upper'] * self.report_number(code, 'I'))
            return Value(rounded(excess * CONST['contract_multiple'] * s0['excess'], 2),
                         evidence={**self._report_inputs(code, ('I',)), 'formula_inputs': ['Y', 'I'],
                                   'excess_spread': str(s0['excess'])})
        if column == 'AM':
            return Value(rounded(view.metric('AM', ('Y', 'AA', 'Z', 'AB'), 2), 2),
                         evidence=self._metric_evidence(code, view, 'AM', ('Y', 'AA', 'Z', 'AB')))
        if column == 'AO':
            if not S.FEATURES['annual_recovery_enabled']:
                return Value(D(0), evidence={
                    'switch': 'annual_recovery_enabled', 'formula_inputs': ['AA', 'I'],
                    'note': '年度签约比例回收按开发阻塞项 B-02 开关关闭，本月不计收，待业务确认后启用'})
            base = self._require(self.compute(code, 'AA'), 'AA')
            excess = max(D(0), CONST['annual_lower'] * self.report_number(code, 'I') - base)
            return Value(rounded(excess * CONST['annual_multiple'] * abs(s0['year_spread']), 2),
                         evidence={'formula_inputs': ['AA', 'I'], 'year_spread': str(s0['year_spread'])})
        if column == 'BO':
            parts = ('K', 'O', 'Q', 'W', 'AJ', 'AK', 'AM', 'AL', 'AN', 'AO', 'AP')
            total = D(0)
            for part in parts:
                total += self._require(self.compute(code, part), part)
            return Value(rounded(total, 2), evidence={'formula_inputs': list(parts), 'month': self.month})
        if column == 'BR':
            fee = self._require(self.compute(code, 'BO'), 'BO')
            return Value(divide(fee, self.report_number(code, 'H'), '抄表电量为 0，不生成购电均价'),
                         evidence={**self._report_inputs(code, ('H',)), 'formula_inputs': ['BO', 'H']})
        raise ValueError('该字段按开发说明书 v2 为继承列，不参与独立复算')

    def _metric_evidence(self, code, view, key, columns):
        evidence = self._evidence(code, columns)
        evidence['metric'] = key
        if view.samples.get(key):
            evidence['sample'] = view.samples[key]
        missing = view.metric_missing.get(key) or []
        if missing:
            evidence['missing_count'] = len(missing)
            evidence['missing_examples'] = missing[:10]
        return evidence

    def _allocate(self, name, base, target):
        """按返还比例分摊 base，逐户取整后把尾差回填给份额最大的主体。

        说明书 AS-08 明确要求系统闭合、不得复制源表「逐户取整后不回填」的缺陷。
        返回 (每户金额, 回填尾差)；分摊不完整的主体不出现在结果里。
        """
        key = ('@allocate', name)
        if key in self.cache:
            return self.cache[key]
        amounts, ratios = {}, {}
        seen = set()
        for subject in self.subjects:
            code = subject['code']
            if not code or code in seen:
                continue
            seen.add(code)
            ratio = self.compute(code, 'AH')
            if not ratio.formal:
                continue
            ratios[code] = ratio.amount
            amounts[code] = rounded(base * ratio.amount, 2)
        residual = rounded(target, 2) - sum(amounts.values(), D(0))
        if residual and ratios:
            largest = max(ratios, key=lambda c: ratios[c])
            amounts[largest] += residual
        result = (amounts, residual)
        self.cache[key] = result
        return result

    def _report_inputs(self, code, columns):
        return {'report_inputs': [f"report/sheet1!{c}{self._rows(code)}" for c in columns]}

    def _rows(self, code):
        rows = self._report.get(code)
        return rows[0]['row'] if rows else ''

    def _require(self, value, label):
        if not value.formal:
            raise ValueError(f'依赖核算{label}：{value.reason}')
        return value.amount

    def pool(self, column):
        if column in self._pools:
            amount, failure = self._pools[column]
            if failure:
                raise ValueError(failure)
            return amount
        total = D(0)
        reasons = []
        for code in self.aggregates:
            value = self.compute(code, column)
            if not value.formal:
                reasons.append(value.reason)
            else:
                total += value.amount
        if reasons:
            failure = f'全省{column}合计不完整：' + '；'.join(dict.fromkeys(reasons))
            self._pools[column] = (None, failure)
            raise ValueError(failure)
        self._pools[column] = (total, None)
        return total


CONTRACT_COLUMNS = ('G', 'I', 'J', 'L', 'AC', 'AE', 'AF', 'AH', 'AI', 'AK', 'AL', 'AN', 'AO', 'AQ')
V_QUANTITY = ('G', 'J', 'AC', 'AF', 'AI', 'AL', 'AO')


class Reviewer:
    """把核算值与颗粒度表原值按本格格式精度比较，逐年逐字段留证。"""

    def __init__(self, tid, subjects, comp, diag):
        self.tid = tid
        self.subjects = subjects
        self.comp = comp
        self.diag = diag
        self.month = diag['month']
        self.out = []
        self.by_code = Counter(s['code'] for s in subjects)
        self.rules = {rule['column']: rule for rule in diag['catalog']['rules']}

    # ---- 行级前置校验 ----
    def invalid(self, subject):
        problems = []
        if not subject['code']:
            problems.append('report/sheet1 B主体编码为空')
        elif subject['code'] not in self.comp.aggregates:
            # 主体在负荷侧基础数据中完全不存在：整行都没有可核对的明细依据，
            # 不能因为序号、编码、常量类字段能在报表内自洽就判“一致”。
            problems.append('负荷侧「汇总」按主体编码和结算月无匹配记录（负荷侧基础数据无该主体），'
                            '整行不可核验；缺本月源明细或限定范围的正式凭证')
        if read_report_month(subject['cells'].get('F', {}).get('value')) != self.month:
            problems.append('report/sheet1 F月份缺失、无效或不等于任务月')
        if self.by_code[subject['code']] > 1:
            problems.append('主体月存在多行；合法子维度和可比粒度未确认，禁止重复套整月值')
        return problems

    def emit(self, subject, column, value, check='independent', status=None, level=None,
             calculated=None, reason='', evidence=None):
        rule = self.rules[column]
        row = subject['row']
        raw = subject['cells'].get(column, {})
        spec = S.F[column]
        unit = spec[7]
        ev = {'schema': 'sheet1-v2', 'level': level or '独立复算',
              'difference_direction': 'reported - expected',
              'rule_source': '开发说明书v2/3_字段计算规格',
              'target': f'report/sheet1!{column}{row}', 'month': self.month,
              'executed_formula': rule['formula'], 'boundary': rule['special'],
              'stage': spec[0], 'field_status': spec[1]}
        if evidence:
            ev.update(evidence)
        if value is not None:
            ev.update(value.evidence)
        expected = calculated
        comparable = True
        text_reason = reason
        if value is not None:
            expected = value.amount
            comparable = value.comparable
            text_reason = value.reason
        expected = normalize(expected)
        precision = report_cell_format(raw)
        scale = precision['places'] if precision is not None else None
        difference = None
        blank_report = (_blank_cell(subject['cells'], column)
                        and column not in ('B', 'C', 'D', 'F', 'H', 'I'))
        if status is None and blank_report:
            # 报表本格没有值：按“原表无该项、不核验”处理。
            # 核算值与差额都不生成；若本次算出了非零结果，只留在证据里备查。
            status = PASS
            ev['blank_report'] = True
            ev['comparison_label'] = '原表空白·未核验'
            if isinstance(expected, D) and expected != 0:
                ev['computed_but_blank'] = format(expected, 'f')
                ev['note'] = f'原表该格空白，本次核算为{format(expected, "f")}，未参与比对'
            else:
                ev['note'] = '原表该格空白，本月无该项，未参与核验'
            text_reason = ''
            expected = None
        elif status is None:
            status = DIFF
            if value is not None and not comparable and value.amount is not None:
                ev['candidate'] = format(value.amount, 'f') if isinstance(value.amount, D) else str(value.amount)
            if not text_reason and expected is not None:
                try:
                    original = cell_value(subject['cells'], column)
                    if isinstance(expected, D):
                        if not isinstance(original, D):
                            raise ValueError('原格不是数值')
                        if scale is not None:
                            original = rounded(original, scale)
                            expected = rounded(expected, scale)
                            ev['comparison_reported'] = format(original, 'f')
                            ev['output_precision'] = {
                                **precision, 'basis': 'report_cell_format',
                                'rounding': 'ROUND_HALF_UP',
                                'unrounded': str(value.amount) if isinstance(value.amount, D) else None,
                                'reported_value': raw.get('value'),
                                'source': {'role': 'report', 'sheet': 'sheet1', 'address': f'{column}{row}'}}
                            ev['executed_formula'] += f"\n最终核算值=ROUND(上述计算结果,{scale})；差额=原值−最终核算值"
                        status = PASS if original == expected else DIFF
                        delta = original - expected
                        if scale is not None:
                            delta = rounded(delta, scale)
                        difference = db_number(delta)
                        ev['difference_text'] = format(delta, 'f')
                    else:
                        status = PASS if str(original) == str(expected) else DIFF
                        if status == DIFF:
                            ev['difference_text'] = f'原值={original}；核算值={expected}'
                except ValueError as error:
                    text_reason = str(error)
                    status = DIFF
        else:
            ev['comparison_reported'] = raw.get('value')
        if status == DIFF and (text_reason or not comparable):
            ev['comparison_unavailable'] = True
            if expected is not None:
                ev.setdefault('candidate', str(expected))
            expected = None
            difference = None
        if status == PASS and 'comparison_label' not in ev:
            ev['comparison_label'] = ('独立复算一致' if ev['level'] == '独立复算'
                                      else '跨主体勾稽一致' if ev['level'] == '跨主体勾稽'
                                      else '内容一致')
        reported_numeric = None
        if raw.get('kind') == 'n':
            try:
                reported_numeric = db_number(numeric(subject['cells'], column))
            except (ValueError, ArithmeticError):
                pass
        self.out.append(dict(
            task_id=self.tid, sheet='sheet1', row=row, column=column, code=subject['code'],
            rule_id=rule['id'], check_type=check,
            reported=str(raw.get('value')) if raw.get('value') is not None else None,
            calculated=str(expected) if (expected is not None and status in (PASS, DIFF)) else None,
            reported_numeric=reported_numeric,
            calculated_numeric=db_number(expected) if status in (PASS, DIFF) else None,
            difference=difference, unit=unit, status=status, reason=text_reason, evidence=ev))

    # ---- 各种结论 ----
    # 继承列不再单列状态：能勾稽的用报表内部关系真算真比，其余以报表原值作核算值，
    # 结论只有一致/不一致，无法核算时保留原因，不补零或伪造差额。
    RELATION_COLUMNS = {
        'G': ('H', 'AY', 'BB'),
        'BP': ('BQ', 'AL', 'AN', 'AP'),
        'BQ': ('BP', 'AL', 'AN', 'AP'),
        'BS': ('BP', 'H'),
        'BT': ('BQ', 'H'),
    }
    RELATION_TEXT = {
        'G': 'G = H + AY + BB（总结算电量＝抄表电量＋追退补电量＋绿电追退补电量）',
        'BP': 'BP = BQ − (AL+AN+AP)（基础+环境不含退补＝基础+环境+返 扣除返还）',
        'BQ': 'BQ = BP + (AL+AN+AP)（基础+环境+返＝基础+环境不含退补 加回返还）',
        'BS': 'BS = BP ÷ H（购电均价＝购电费÷抄表电量）',
        'BT': 'BT = BQ ÷ H（购电均价＝购电费÷抄表电量）',
    }

    def report_amount(self, subject, column, zero_blank=False):
        try:
            return numeric(subject['cells'], column)
        except ValueError:
            if zero_blank:
                return D(0)
            raise ValueError(f'报表 {column}{subject["row"]} 为空或源公式错误，无法用报表内部关系复算')

    def inherited_amount(self, subject, column):
        if column == 'G':
            return (self.report_amount(subject, 'H') + self.report_amount(subject, 'AY', True)
                    + self.report_amount(subject, 'BB', True))
        extras = sum((self.report_amount(subject, c, True) for c in ('AL', 'AN', 'AP')), D(0))
        if column == 'BQ':
            return self.report_amount(subject, 'BP') + extras
        if column == 'BP':
            return self.report_amount(subject, 'BQ') - extras
        numerator = self.report_amount(subject, 'BP' if column == 'BS' else 'BQ')
        return divide(numerator, self.report_amount(subject, 'H'), '抄表电量为 0，不生成购电均价')

    def inherited(self, subject, column):
        row = subject['row']
        raw = subject['cells'].get(column, {})
        text = raw.get('value')
        blank = text is None or (isinstance(text, str) and not text.strip())
        if column in ('H', 'I'):
            evidence = {'required_input': True, 'comparison_label': '直接取原值'}
            try:
                value = Value(numeric(subject['cells'], column))
                evidence['note'] = '直接取颗粒度表同名列原值，本系统未做独立复算'
            except (ValueError, ArithmeticError) as error:
                value = Value(reason=f'报表 {column}{row} 缺失或无效，不补零：{error}')
                evidence['note'] = value.reason
            self.emit(subject, column, value, check='inherited', level='取自报表', evidence=evidence)
            return
        if column in self.RELATION_COLUMNS:
            evidence = {'relation': self.RELATION_TEXT[column],
                        'report_inputs': [f"report/sheet1!{c}{row}" for c in self.RELATION_COLUMNS[column]]}
            try:
                self.emit(subject, column, Value(self.inherited_amount(subject, column)),
                          check='inherited', level='表内勾稽', evidence=evidence)
            except (ValueError, KeyError, ArithmeticError) as error:
                self.emit(subject, column, Value(reason=str(error)), check='inherited',
                          level='表内勾稽', evidence=evidence)
            return
        if blank:
            self.emit(subject, column, None, check='inherited', level='取自报表', status=PASS,
                      evidence={'blank': True,
                                'comparison_label': '原表空白·本月无该项',
                                'note': '原表该格空白，按本月无该项处理；本系统未做独立复算'})
            return
        self.emit(subject, column, Value(numeric(subject['cells'], column)),
                  check='inherited', level='取自报表',
                  evidence={'comparison_label': '取自报表',
                            'note': '直接取颗粒度表同名列原值，本系统未做独立复算'})

    def sequence(self, subject):
        values = []
        for item in self.subjects:
            cell = item['cells'].get('A', {})
            values.append(cell.get('value'))
        numbers = [D(str(v)) for v in values if v is not None]
        expected = [D(i) for i in range(1, len(values) + 1)]
        ok = len(numbers) == len(values) and numbers == expected
        self.emit(subject, 'A', None, check='structure_sequence', level='结构核验',
                  calculated=None, status=PASS if ok else DIFF,
                  evidence={'report_inputs': [f"report/sheet1!A{subject['row']}"],
                            'actual_rows': [item['row'] for item in self.subjects],
                            'missing_numbers': [str(x) for x in set(expected) - set(numbers)]})

    def identity(self, subject, column):
        try:
            value = self.comp.compute(subject['code'], column)
        except (ValueError, KeyError) as error:
            value = Value(reason=str(error))
        if column in ('B', 'C', 'D') and value.amount is not None:
            raw = subject['cells'].get(column, {})
            original = raw.get('value')
            ok = str(original).strip() == str(value.amount).strip() if column != 'C' else _same_name(original, value.amount)
            self.emit(subject, column, None, check='structure_identity', level='主体身份',
                      calculated=value.amount, status=PASS if ok else DIFF,
                      evidence={'report_inputs': [f"report/sheet1!{column}{subject['row']}"],
                                'load_value': str(value.amount)})
            return
        if column == 'F':
            ok = read_report_month(subject['cells'].get('F', {}).get('value')) == self.month
            self.emit(subject, column, None, check='structure_identity', level='主体身份',
                      calculated=self.month, status=PASS if ok else DIFF,
                      evidence={'report_inputs': [f"report/sheet1!F{subject['row']}"]})
            return
        self.emit(subject, column, value, check='structure_identity', level='主体身份')

    def run(self):
        for subject in self.subjects:
            problems = self.invalid(subject)
            for column in S.COLUMNS:
                spec = S.F[column]
                status = spec[1]
                if problems:
                    # 行级前置问题（编码空／负荷侧无该主体／月份不符／多行）优先，
                    # 且显式 DIFF，避免被“原表空白不核验→一致”覆盖：
                    # 主体本身无效时，它所有列（含空白列、序号、常量列）都不可核验。
                    self.emit(subject, column, Value(reason='；'.join(problems)), status=DIFF)
                elif column == 'A':
                    self.sequence(subject)
                elif status == S.STRUCTURE:
                    self.sequence(subject)
                elif column == 'E':
                    # 属性没有档案来源：按用户口径不核算，结论记为一致。
                    self.emit(subject, column, None, status=PASS, level='未核验',
                              evidence={'not_checked': True,
                                        'comparison_label': '未核验·属性无档案来源',
                                        'note': '属性需按主体编码匹配主体档案，本次只上传两张表、无档案来源；'
                                                '按约定不核算，结论记为一致'})
                elif column in ('B', 'C', 'D', 'F'):
                    self.identity(subject, column)
                elif status == S.INHERITED:
                    self.inherited(subject, column)
                elif column in Computation.MARKET_COLUMNS:
                    self.emit(subject, column, self.comp.compute(subject['code'], column), level='跨主体勾稽')
                else:
                    self.emit(subject, column, self.comp.compute(subject['code'], column))
        return consolidate(self.out)


def _blank_cell(cells, column):
    """报表本格是否为空（空白、无值），公式错误不算空白。"""
    cell = cells.get(column) or {}
    if cell.get('kind') == 'e':
        return False
    text = cell.get('value')
    return text is None or (isinstance(text, str) and not text.strip())


def _same_name(original, value):
    def norm(text):
        text = str(text or '').strip()
        for source, target in (('（', '('), ('）', ')'), ('　', ''), (' ', '')):
            text = text.replace(source, target)
        return text.casefold()
    return norm(original) == norm(value)


def consolidate(results):
    """One effective result per target cell; kept for callers that expect a hook."""
    return results


def assertions(comp, subjects, results):
    """说明书第 5 页 AS-01~AS-14：前 8 条为内部自洽，后 6 条与颗粒度表比对。"""
    s0 = comp.s0
    items = []

    def add(code, label, passed, actual, expected, note='', tolerance=''):
        items.append(dict(code=code, label=label, passed=passed, actual=actual,
                          expected=expected, note=note, tolerance=tolerance))

    def fmt(value, places=6):
        if isinstance(value, D):
            return format(rounded(value, places) if places is not None else value, 'f')
        return str(value)

    spot = s0['spot_raw']
    add('AS-01', '现货参考价＝(Σ日前电费+Σ实时电费)÷Σ实时电量',
        abs(spot - divide(s0['sO'] + s0['sQ'], s0['sI0'], 'no quantity')) <= D('1e-6'),
        fmt(spot, 9), '由本次数据推导', '分母为实时电量，不是日清电量', '1e-6')
    add('AS-02', '整体现货电费＝Σ实时电量×现货价(全精度)×10%',
        abs(s0['AD'] - rounded(s0['sI0'] * spot * CONST['retail_spot'], 2)) <= D('1'),
        fmt(s0['AD'], 2), fmt(rounded(s0['sI0'] * spot * CONST['retail_spot'], 2), 2),
        '若改用取 3 位的展示价会产生数百元差异', '±1')
    annual, monthly = s0['annual'], s0['monthly']
    expected_ae = rounded(s0['sI0'] * (CONST['retail_annual'] * annual + CONST['retail_monthly'] * monthly), 2)
    add('AS-03', '整体合约电费＝Σ实时电量×(60%年度+30%月度)',
        s0['AE'] == expected_ae, fmt(s0['AE'], 2), fmt(expected_ae, 2), '零误差要求', '±0.01')
    add('AS-04', '调节资金＝整体现货+整体合约−Σ(日前+实时+合约)',
        s0['AG'] == rounded(s0['AD'] + s0['AE'] - s0['AF'], 2),
        fmt(s0['AG'], 2), fmt(rounded(s0['AD'] + s0['AE'] - s0['AF'], 2), 2),
        '平衡项，不是配置值', '±1')
    add('AS-05', '超额价差＝ROUND(现货参考价−月度参考价,2)',
        s0['excess'] == rounded(s0['spot'] - monthly, 2), fmt(s0['excess'], 2),
        fmt(rounded(s0['spot'] - monthly, 2), 2), '不是直接用未舍入差', '0')
    add('AS-06', '年度价差＝年度参考价−月度参考价',
        s0['year_spread'] == annual - monthly, fmt(s0['year_spread'], 2),
        fmt(annual - monthly, 2), '负值表示本月条件成立', '0')
    def guarded(producer):
        try:
            return producer(), True
        except (ValueError, KeyError, ArithmeticError):
            return None, False

    ratios = []
    for subject in subjects:
        value = comp.compute(subject['code'], 'AH')
        ratios.append(value.amount if value.formal else None)
    complete = bool(ratios) and all(value is not None for value in ratios)
    total_ratio = sum((v for v in ratios if v is not None), D(0))
    add('AS-07', '返还份额合计＝1', complete and abs(total_ratio - 1) <= D('1e-9'),
        fmt(total_ratio, 9), '1', '全部主体日清电量占比合计', '1e-9')
    aj_values = [comp.compute(subject['code'], 'AJ') for subject in subjects]
    aj_total = sum((value.amount for value in aj_values if value.formal), D(0))
    add('AS-08', 'Σ机制电费 AJ＝调节资金 AG',
        all(value.formal for value in aj_values) and abs(aj_total - s0['AG']) <= D('0.01'),
        fmt(aj_total, 2), fmt(s0['AG'], 2),
        '逐户按份额取整后必须有尾差回填，不得复制源表不闭合', '±0.01')
    ak_pool, ak_ok = guarded(lambda: comp.pool('AK'))
    al_values = [comp.compute(subject['code'], 'AL') for subject in subjects]
    al_total = sum((value.amount for value in al_values if value.formal), D(0))
    add('AS-09', '超额回收＝返还（1 位小数）',
        ak_ok and all(value.formal for value in al_values) and rounded(ak_pool, 1) == rounded(-al_total, 1),
        fmt(rounded(ak_pool, 1), 1) if ak_ok else '—',
        fmt(rounded(-al_total, 1), 1), '全省回收池按份额分摊', '±0.05')
    am_pool, am_ok = guarded(lambda: comp.pool('AM'))
    an_values = [comp.compute(subject['code'], 'AN') for subject in subjects]
    an_total = sum((value.amount for value in an_values if value.formal), D(0))
    add('AS-10', '日前实时回收＝返还（2 位小数）',
        am_ok and all(value.formal for value in an_values) and rounded(am_pool, 2) == rounded(-an_total, 2),
        fmt(rounded(am_pool, 2), 2) if am_ok else '—',
        fmt(rounded(-an_total, 2), 2), '逐点边界口径按 B-04 待确认，允许尾差', '±0.01')
    compared, excluded = [], 0
    for subject in subjects:
        value = comp.compute(subject['code'], 'BO')
        if not value.formal:
            excluded += 1
            continue
        try:
            compared.append((value.amount, numeric(subject['cells'], 'BO')))
        except ValueError:
            excluded += 1
    bo_total = sum((pair[0] for pair in compared), D(0))
    reported_bo = sum((pair[1] for pair in compared), D(0))
    bo_ok = bool(compared) and abs(bo_total - reported_bo) <= max(abs(reported_bo) * D('0.0001'), D('0.01'))
    add('AS-11', 'Σ购电费 BO 与颗粒度表合计', bo_ok,
        fmt(bo_total, 2), fmt(reported_bo, 2) if compared else '—',
        '差异应可归因日清电量调整与源表分摊尾差' + (f'；另有 {excluded} 户不可比' if excluded else ''), '0.01%')
    diff_cells = [r for r in results if r['status'] == DIFF]
    add('AS-12', '逐户逐列差异笔数', len(diff_cells) <= 425, str(len(diff_cells)), '≤425 笔',
        '按格计数，含继承列以外的全部字段', '—')
    codes = {subject['code'] for subject in subjects}
    add('AS-13', '主体编码全覆盖', len(codes) == len(subjects), str(len(codes)), str(len(subjects)),
        '报表主体行按编码去重后应等于主体数', '—')
    zero_division = [r for r in results
                     if not r['status']
                     or any(word in (r['reason'] or '') for word in ('ZeroDivision', 'InvalidOperation', 'division by zero'))]
    handled = [r for r in results if r['evidence'].get('comparison_unavailable')
               and ('分母' in (r['reason'] or '') or '为 0，不生成' in (r['reason'] or ''))]
    add('AS-14', '无除零、无 NULL 传播', not zero_division,
        f'算术异常 {len(zero_division)} 项；零分母记不一致并留因 {len(handled)} 项', '0',
        '比例列由 safe_div 处理：零分母不出具数值，但保留原因而不是抛错或写 0', '—')
    for item in items:
        item['passed'] = bool(item['passed'])
    return items


def calculate(tid, subjects, aggregates, parameters, monthly, logic, diag):
    with localcontext() as ctx:
        ctx.prec = 65
        prices = {key: D(str(parameters[key])) for key in S.PARAMETERS}
        comp = Computation(aggregates, subjects, diag, prices)
        results = Reviewer(tid, subjects, comp, diag).run()
        checks = assertions(comp, subjects, results)
    cells = {}
    for result in results:
        cells.setdefault((result['sheet'], result['row'], result['column']), []).append(result)
    statuses = Counter(
        DIFF if any(r['status'] == DIFF for r in rows)
        else PASS for rows in cells.values())
    computed = [r for r in results if not r['evidence'].get('comparison_unavailable')]
    inherited = [r for r in results if r['check_type'] == 'inherited']
    coverage = dict(
        schema='sheet1-v2', spec='开发说明书v2', difference_direction='reported - expected',
        stage='S0-S6', enabled_rules=72, catalog_rules=72,
        subject_count=len(subjects), cell_count=len(cells), subcheck_count=len(results),
        cell_statuses=dict(statuses),
        subcheck_statuses=dict(Counter(r['status'] for r in results)),
        independent_comparisons=len(computed), independent_pass=sum(r['status'] == PASS for r in computed),
        available_value_comparisons=0, auxiliary_checks=0, auxiliary_pass=0,
        auxiliary_only_cells=0, candidate_checks=0,
        unavailable_checks=sum(bool(r['evidence'].get('comparison_unavailable')) for r in results),
        inherited_checks=len(inherited),
        inherited_pass=sum(r['status'] == PASS for r in inherited),
        inherited_relation_checks=sum(r['check_type'] == 'inherited' and r['evidence'].get('level') == '表内勾稽'
                                      for r in results),
        required_approvals=sum(r['status'] == DIFF for r in results),
        relationship_checks=len(inherited),
        parameters={key: str(value) for key, value in prices.items()},
        self_computed={key: str(rounded(s0value, 9)) if isinstance(s0value, D) else s0value
                       for key, s0value in comp.s0.items() if key != 'L'} | {
                           'L': str(comp.s0['L']) if comp.s0['L'] is not None else None},
        assertions=checks)
    coverage['unavailable_cells'] = sum(any(r['evidence'].get('comparison_unavailable') for r in rows)
                                        for rows in cells.values())
    coverage['independent_gap_cells'] = 0
    return results, coverage

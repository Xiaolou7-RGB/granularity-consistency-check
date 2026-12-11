"""对账《公式表核对_与最终算法不一致处.xlsx》的 8 条，打印实现口径与实测证据。

只读：重新扫一遍负荷侧「汇总」（约 17 万行），按两种 AM 公式各算一次，
并与已落库任务的结果对照。用法：
    .venv\\Scripts\\python.exe tools\\verify_audit.py --task <task_id>
"""
import argparse
import sys
from collections import defaultdict
from decimal import Decimal as D, ROUND_HALF_UP

sys.path.insert(0, '.')

from app.ingest.excel import Excel, value  # noqa: E402
from app.services.importer import source_number  # noqa: E402
from app.rules.numeric import rounded  # noqa: E402

LOAD = r'D:\AI Granularity Consistency Check\负荷侧基础数据导出2026-10-01_2026-10-31.xlsx'
REPORT = r'D:\AI Granularity Consistency Check\10月最小颗粒度报表（日清电量调整后）.xlsx'


def num(row, column):
    return value(row, column) if source_number(row, column) else None


def scan():
    """两种 AM 口径、以及「按名称误写」的 AL 口径。"""
    with_formula = defaultdict(lambda: D(0))   # 报表公式：无条件乘价差
    with_direction = defaultdict(lambda: D(0))  # 最终算法：补价格方向
    ak = defaultdict(lambda: D(0))              # 省池用：本户逐点 AK 近似（用报表 AK 合计代替）
    shares = defaultdict(lambda: D(0))
    points = 0
    with Excel(LOAD) as wb:
        for n, row in wb.rows('汇总'):
            if n == 1:
                continue
            code = str(value(row, 'B') or '')
            y, aa, z, ab = (num(row, c) for c in ('Y', 'AA', 'Z', 'AB'))
            if None in (y, aa, z, ab):
                continue
            points += 1
            q_da, q_rt = rounded(y, 4), rounded(aa, 4)
            p_da, p_rt = rounded(z, 2), rounded(ab, 2)
            # 报表公式：只判电量，不判价格方向
            fee = D(0)
            if q_da > D('1.1') * q_rt:
                fee = rounded((q_da - D('1.1') * q_rt) * D('1.05') * (p_rt - p_da), 2)
            elif q_da < D('0.9') * q_rt:
                fee = rounded((D('0.9') * q_rt - q_da) * D('1.05') * (p_da - p_rt), 2)
            with_formula[code] += fee
            # 最终算法：两个分支都要求价格方向相反
            if q_da > D('1.1') * q_rt and p_da < p_rt:
                with_direction[code] += rounded((q_da - D('1.1') * q_rt) * D('1.05') * (p_rt - p_da), 2)
            elif q_da < D('0.9') * q_rt and p_da > p_rt:
                with_direction[code] += rounded((D('0.9') * q_rt - q_da) * D('1.05') * (p_da - p_rt), 2)
    return points, with_formula, with_direction


def report_columns():
    out = defaultdict(dict)
    with Excel(REPORT) as wb:
        for n, row in wb.rows('sheet1'):
            if n == 1:
                continue
            code = str(value(row, 'B') or '')
            if not code:
                continue
            for c in ('AK', 'AL', 'AM', 'AF', 'AG', 'AJ', 'BO', 'K', 'Q'):
                v = num(row, c)
                if v is not None:
                    out[c][code] = v
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--task', required=True)
    args = parser.parse_args()

    points, wrong_am, right_am = scan()
    report = report_columns()
    print(f'负荷侧可用时点 {points:,}')
    print(f'AM 报表公式（缺价格方向）Σ = {sum(wrong_am.values()):,.2f}')
    print(f'AM 最终算法（含价格方向）Σ = {sum(right_am.values()):,.2f}')
    print(f'报表 AM Σ = {sum(report["AM"].values()):,.2f}')
    diff_right = sum(abs(report['AM'].get(c, D(0)) - v) for c, v in right_am.items() if c in report['AM'])
    over1 = sum(1 for c, v in right_am.items()
                if c in report['AM'] and abs(report['AM'][c] - v) >= 1)
    print(f'最终算法 vs 报表：合计差 {diff_right:,.2f}，|差|≥1 元 {over1} 户')

    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.config import settings
    from app.storage.db import engine_for
    from app.storage.models import Result

    engine = engine_for(settings.database_url)
    with Session(engine) as session:
        rows = session.scalars(select(Result).where(
            Result.task_id == args.task,
            Result.column.in_(('AM', 'AL', 'AK', 'AF', 'AG', 'AJ', 'BO', 'Q', 'K')))).all()
    engine.dispose()
    stat = defaultdict(lambda: {'n': 0, 'diff': 0, 'ge1': 0, 'max': D(0)})
    for row in rows:
        if row.reported_numeric is None or row.calculated_numeric is None:
            continue
        delta = row.reported_numeric - row.calculated_numeric
        item = stat[row.column]
        item['n'] += 1
        if delta != 0:
            item['diff'] += 1
        if abs(delta) >= 1:
            item['ge1'] += 1
        if abs(delta) > abs(item['max']):
            item['max'] = delta
    print('\n落库任务实测（原值−核算值）：')
    for column in ('AM', 'AL', 'AF', 'AG', 'AJ', 'BO', 'Q', 'K'):
        item = stat[column]
        print(f'  {column}: 可比 {item["n"]}，不等 {item["diff"]}，|差|≥1 元 {item["ge1"]}，最大差 {item["max"]}')

    with_session = None
    engine = engine_for(settings.database_url)
    with Session(engine) as session:
        rows = session.scalars(select(Result).where(
            Result.task_id == args.task, Result.column.in_(('AK', 'AL')))).all()
        ak_sum = sum(r.calculated_numeric for r in rows if r.column == 'AK' and r.calculated_numeric is not None)
        al_sum = sum(r.calculated_numeric for r in rows if r.column == 'AL' and r.calculated_numeric is not None)
        aj_rows = session.scalars(select(Result).where(
            Result.task_id == args.task, Result.column == 'AJ')).all()
        aj_sum = sum(r.calculated_numeric for r in aj_rows if r.calculated_numeric is not None)
        ag = next((r.calculated_numeric for r in session.scalars(select(Result).where(
            Result.task_id == args.task, Result.column == 'AG')).all() if r.calculated_numeric is not None), None)
    engine.dispose()
    print(f'\n资金池闭合：ΣAK={ak_sum:,.2f}  ΣAL={al_sum:,.2f}  ΣAL+ΣAK={al_sum + ak_sum:,.2f}')
    print(f'尾差回填：ΣAJ={aj_sum:,.2f}  AG={ag:,.2f}  ΣAJ−AG={aj_sum - ag:,.2f}' if ag is not None else '')


if __name__ == '__main__':
    main()

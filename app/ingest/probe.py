from collections import Counter, defaultdict
from decimal import Decimal
from datetime import timedelta, datetime
from pathlib import Path
import json
import time
import psutil
from hashlib import sha256
from app.ingest.excel import Excel, value, fingerprint, settlement_date, timestamp, readonly
from app.rules.catalog import load, check_report_headers
from app.rules.numeric import rounded

def report_rows(path):
    with Excel(path) as wb:
        yield from workbook_report_rows(wb)

def workbook_report_rows(wb):
    if 'sheet1' not in wb.sheets: raise ValueError('待核报表缺少 sheet1')
    for n, row in wb.rows('sheet1'):
        if n == 1:
            yield 'header', n, row
        elif any('合计' in str(value(row, c) or '') for c in ('A', 'B', 'C', 'D', 'E', 'F')):
            yield 'total', n, row
        elif value(row, 'B') is not None and str(value(row, 'B')).strip():
            yield 'subject', n, row
        elif any(c.value is not None and str(c.value).strip() for c in row.values()):
            yield 'unclassified', n, row

def read_report_month(value, **date_options):
    # Unreadable individual cells remain visible to the R06 check.
    if isinstance(value, str):
        value = value.strip().replace('/', '-')
        if value.replace('.','',1).isdigit() and 30000<=Decimal(value)<=80000:value=Decimal(value)
    if isinstance(value,str):
        if len(value) == 7: value += '-01'
    try:
        return settlement_date(value, **date_options).strftime('%Y-%m')
    except (ValueError, OverflowError):
        return None

def calendar_slots(month):
    start = datetime.strptime(month, '%Y-%m')
    d = start
    while d.month == start.month:
        for slot in range(1, 49):
            yield (d.date().isoformat(), (d + timedelta(minutes=30 * slot)).isoformat(sep=' '))
        d += timedelta(days=1)

def quality(keys, expected):
    seen = set(keys)
    return {'missing': sorted(expected - seen), 'unexpected': sorted(seen - expected),
            'duplicates': [{'key': list(k), 'rows': rows} for k, rows in keys.items() if len(rows) > 1]}

def probe(report, load_file, settlement, month, progress=lambda s: None, consume=lambda *args: None, *,
          require_load_month=False):
    started = time.perf_counter()
    timings={};phase_started=started
    process = psutil.Process()
    peak = process.memory_info().rss
    catalog = load()
    sources = {role: {'name': Path(p).name, 'sha256': fingerprint(p)}
               for role, p in [('report', report), ('load', load_file), ('settlement', settlement)]}
    timings['fingerprint_seconds']=round(time.perf_counter()-phase_started,3);phase_started=time.perf_counter()
    subjects, totals, issues, report_header = [], [], [], {}
    raw_report = {}
    scales = defaultdict(int)
    for kind, n, row in report_rows(report):
        consume('report', 'sheet1', n, row)
        if kind == 'header': report_header = row
        elif kind == 'subject':
            subjects.append({'row': n, 'code': str(value(row, 'B')), 'name': str(value(row, 'C'))})
            raw_report[n] = row
            for col,cell in row.items():
                if isinstance(cell.value,Decimal): scales[col]=max(scales[col],max(0,-cell.value.as_tuple().exponent))
        elif kind == 'total': totals.append(n)
        else: issues.append({'row': n, 'reason': kind})
    mismatch = check_report_headers(catalog['rules'], report_header)
    progress('report parsed')
    timings['report_seconds']=round(time.perf_counter()-phase_started,3);phase_started=time.perf_counter()
    load_codes, sums, keys = Counter(), defaultdict(lambda: defaultdict(Decimal)), defaultdict(lambda: defaultdict(list))
    missing_numeric, cross_month, conflicts = [], [], []
    rows_count, blank_rows, header = 0, 0, {}
    load_months = Counter()
    identity = defaultdict(set)
    first_values = {}
    with Excel(load_file) as wb:
        for n, row in wb.rows('汇总'):
            if n == 1: header = {c: x.value for c, x in row.items()}; continue
            consume('load', '汇总', n, row)
            code = value(row, 'B')
            if code is None: blank_rows += 1; continue
            code = str(code)
            day, point = settlement_date(value(row, 'D'), wb.epoch), timestamp(value(row, 'E'), wb.epoch)
            source_month = day.strftime('%Y-%m')
            load_months[source_month] += 1
            if source_month != month: cross_month.append(n)
            key = (day.isoformat(), point.isoformat(sep=' '))
            keys[code][key].append(n)
            identity[code].add((str(value(row, 'A')), str(value(row, 'C'))))
            signature = sha256(repr(tuple((c, cell.kind, cell.raw, str(cell.value)) for c, cell in row.items())).encode()).digest()
            if len(keys[code][key]) > 1 and first_values.get((code, key)) != signature:
                conflicts.append({'code': code, 'rows': keys[code][key].copy()})
            first_values[(code, key)] = signature
            load_codes[code] += 1
            for col in ('Y', 'AA', 'AR', 'AS'):
                v = value(row, col)
                if isinstance(v, Decimal): sums[code][col] += v
                else: missing_numeric.append({'row': n, 'column': col, 'kind': row[col].kind if col in row else 'blank'})
            rows_count += 1
            if rows_count % 10000 == 0:
                peak = max(peak, process.memory_info().rss)
                progress(f'load {rows_count}')
    if require_load_month and load_months and month not in load_months:
        detected = '、'.join(sorted(load_months))
        raise ValueError(f'负荷「汇总」D 列没有 {month} 的记录，读到的结算月份为 {detected}。请选择对应月份或更换复核依据表。')
    expected = set(calendar_slots(month))
    diagnostics = {code: quality(k, expected) for code, k in keys.items()}
    bad = {c: d for c, d in diagnostics.items() if any(d.values())}
    progress('load parsed')
    timings['load_seconds']=round(time.perf_counter()-phase_started,3)
    monthly = {'parameters': {}, 'subject_rows': [], 'other_rows': [], 'sheets': {}}
    with Excel(settlement) as wb:
        for sheet in ('基础数据', '逻辑表', '规则月结'):
            phase_started=time.perf_counter()
            count, codes, names = 0, set(), set()
            # M0 scans the large sheets exactly once and retains only metadata.
            for n, row in wb.rows(sheet):
                if n == 1:
                    monthly['sheets'][sheet] = {'headers': {c: str(x.value) for c, x in row.items()}}
                    continue
                consume('settlement', sheet, n, row)
                count += 1
                if sheet == '基础数据' and value(row, 'C') is not None:
                    codes.add(str(value(row, 'C')))
                    names.add(str(value(row, 'B')))
                if sheet in ('逻辑表', '规则月结') and value(row, 'C') is not None:
                    monthly['parameters'][f'{sheet}!D{n}'] = {'label': str(value(row, 'C')), 'value': str(value(row, 'D')), 'formula': row['D'].formula if 'D' in row else None, 'evidence_level': 'formula_cache' if 'D' in row and row['D'].formula is not None else 'source'}
                if sheet == '规则月结' and value(row, 'G') is not None:
                    name = str(value(row, 'G'))
                    if isinstance(value(row, 'F'), Decimal) and '合计' not in name:
                        monthly['subject_rows'].append({'row': n, 'name': name})
                    else: monthly['other_rows'].append(n)
                if count % 10000 == 0:
                    peak = max(peak, process.memory_info().rss)
                    progress(f'{sheet} {count}')
            monthly['sheets'][sheet].update(physical_rows=count, unique_codes=len(codes), unique_names=len(names))
            timings[sheet+'_seconds']=round(time.perf_counter()-phase_started,3)
    name_codes = defaultdict(set)
    for code, pairs in identity.items():
        for name, _ in pairs: name_codes[name].add(code)
    monthly['unmatched_names'] = [r for r in monthly['subject_rows'] if len(name_codes[r['name']]) != 1]
    sample = {}
    if 9 in raw_report:
        row = raw_report[9]
        code = str(value(row, 'B'))
        sample = {col: str(value(row, col)) for col in ('H', 'I', 'J', 'N', 'O', 'Q')}
        sample.update(R09_calculated=str(rounded(sums[code]['AA'], 4)),
                      R09_difference=str(rounded(sums[code]['AA'], 4) - value(row, 'I')),
                      R10_calculated=str(value(row, 'H') - value(row, 'I')),
                      R10_difference=str(value(row, 'H') - value(row, 'I') - value(row, 'J')))
    with readonly(report) as wb:
        actual_headers = next(wb['sheet1'].iter_rows(max_row=1, values_only=True))
    return {'month': month, 'comparison_scales':dict(scales), 'market_scope_confirmed':True, 'source_files': sources, 'rule_version': catalog['version'],
            'rule_count': len(catalog['rules']), 'header_mismatches': mismatch,
            'report': {'subjects': len(subjects), 'unique_codes': len({s['code'] for s in subjects}), 'columns': len(actual_headers), 'cells': len(subjects) * len(catalog['rules']), 'subject_row_range': [min(raw_report), max(raw_report)], 'total_rows': totals, 'unclassified': issues},
            'load': {'subjects': len(load_codes), 'records': rows_count, 'blank_rows': blank_rows, 'records_by_month': dict(load_months),
                     'records_per_subject': dict(Counter(load_codes.values())), 'quality_failures': bad,
                     'cross_month_rows': cross_month, 'duplicate_conflicts': conflicts,
                     'missing_numeric_count': len(missing_numeric), 'missing_numeric_examples': missing_numeric[:20], 'headers': header},
            'missing_load_subjects': [s for s in subjects if s['code'] not in load_codes],
            'settlement': monthly, 'row9': sample,
            'timings':timings,'elapsed_seconds': round(time.perf_counter() - started, 3), 'sampled_peak_rss_mib': round(max(peak, process.memory_info().rss) / 1048576, 2)}

def main():
    # New CLI is deliberately two-file; the legacy probe() above only serves
    # explicitly invoked historical diagnostics and its regression tests.
    from tools.run_task import main as run_two_file_task
    return run_two_file_task()

if __name__ == '__main__': main()

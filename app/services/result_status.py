"""Two conclusions; legacy records remain readable without rewriting evidence."""
STATUSES = ('不一致', '一致')
STATUS_SOURCES = {
    # These retired values are accepted only when reading historical records.
    '不一致': ('存在差异', '依据不足', '不适用', '未执行'),
    # 「无需复算」是 2026-12-09 上午短暂使用过的第四状态，2026-12-09 起不再产生；
    # 历史结果仍保留该事实，展示层按“一致”换算，避免旧任务出现无法解释的结论。
    '一致': ('一致', '无需复算'),
}


def verification_method(check_type, evidence):
    if evidence.get('schema') != 'sheet1-v2':
        return None
    if evidence.get('level') == '未核验':
        return '未核验'
    if check_type == 'inherited':
        return '颗粒度报表内公式核验' if evidence.get('level') == '表内勾稽' else '直接取原值'
    if check_type in ('independent', 'available_value_comparison'):
        return '负荷侧基础数据核验'
    return '颗粒度报表内公式核验'


def display_status(status):
    return next((label for label, sources in STATUS_SOURCES.items() if status in sources), '不一致')


def machine_status(status):
    return '一致' if display_status(status) == '一致' else '存在差异'


def result_evidence(status, evidence):
    evidence = dict(evidence or {})
    if status in ('依据不足', '不适用', '未执行'):
        evidence['comparison_unavailable'] = True
    return evidence


def normalized_coverage(coverage):
    if not coverage:
        return coverage
    coverage = dict(coverage)
    for key in ('cell_statuses', 'subcheck_statuses'):
        if key not in coverage:
            continue
        counts = {}
        for status, amount in coverage[key].items():
            status = machine_status(status)
            counts[status] = counts.get(status, 0) + amount
        coverage[key] = counts
    for old, current in (('missing_checks', 'unavailable_checks'),
                         ('both_paths_missing_cells', 'unavailable_cells')):
        if old in coverage:
            coverage.setdefault(current, coverage.pop(old))
    return coverage


def final_status(status, decision=None):
    """对外结论：人工通过视为认可原报表值→一致，不通过→不一致，否则沿用机器结论。

    机器结论仍原样保存在 Result.status 与证据里，仅供换算展示，不改写历史结果。
    """
    if decision == '通过':
        return '一致'
    if decision == '不通过':
        return '不一致'
    return display_status(status)


def status_sources(status):
    # Keep old API filters usable for historical clients; the UI offers only 3.
    return STATUS_SOURCES.get(status, (status,))

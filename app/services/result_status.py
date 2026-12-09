"""Three user-facing conclusions, with the original machine evidence retained."""
STATUSES = ('不一致', '依据不足', '一致')
STATUS_SOURCES = {
    '不一致': ('存在差异',),
    '依据不足': ('依据不足', '不适用', '未执行'),
    '一致': ('一致',),
}


def verification_method(check_type, evidence):
    if evidence.get('schema') != 'sheet1-v2':
        return None
    if check_type in ('independent', 'available_value_comparison'):
        return '负荷侧基础数据核验'
    return '颗粒表核验'


def display_status(status):
    return next((label for label, sources in STATUS_SOURCES.items() if status in sources), '依据不足')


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

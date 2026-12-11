from dataclasses import asdict, dataclass
import json
from hashlib import sha256
from functools import lru_cache
from pathlib import Path
from openpyxl.utils import get_column_letter
from app.ingest.excel import Excel, value, fingerprint

BUILTIN = Path(__file__).with_name('catalog.json')

@dataclass(frozen=True)
class Rule:
    id: str
    column: str
    name: str
    source: str
    calculation: str
    formula: str
    special: str
    source_row: int
    capability: str = ''
    provenance: str = ''
    auxiliary_method: str = ''
    auxiliary_inputs: str = ''
    auxiliary_formula: str = ''
    boundary: str = ''
    # 说明书 v2 的计算阶段、字段状态（可算/近似/常量/继承/待确认）与展示用分步算法。
    stage: str = ''
    field_status: str = ''
    unit: str = ''
    steps: tuple = ()

def validate(rules):
    errors, seen = [], {}
    for r in rules:
        if r.id in seen: errors.append(f'Sheet1!B{r.source_row}: duplicate {r.id}, previous row {seen[r.id]}')
        seen[r.id] = r.source_row
        try: index = int(r.id.removeprefix('R'))
        except ValueError: index = 0
        if not 1 <= index <= 72 or r.id != f'R{index:02}':
            errors.append(f'Sheet1!B{r.source_row}: invalid rule {r.id}')
        elif r.column != get_column_letter(index):
            errors.append(f'Sheet1!C{r.source_row}: {r.id} column {r.column!r}, expected {get_column_letter(index)}')
        for key in ('name', 'source', 'calculation', 'formula', 'special', 'capability', 'provenance', 'auxiliary_method', 'auxiliary_inputs', 'auxiliary_formula', 'boundary'):
            if not getattr(r, key):
                column={'name':'D','source':'E','calculation':'F','formula':'G','special':'H','capability':'I','provenance':'J','auxiliary_method':'K','auxiliary_inputs':'L','auxiliary_formula':'M','boundary':'N'}[key]
                errors.append(f'Sheet1!{column}{r.source_row}: missing {key}')
    names = [r.name for r in rules]
    if len(names) != len(set(names)): errors.append('Sheet1!D2:D73: duplicate field name')
    missing = set(f'R{i:02}' for i in range(1, 73)) - seen.keys()
    if missing: errors.append(f'Missing rules: {sorted(missing)}')
    if len(rules) != 72: errors.append(f'Expected 72 rules, got {len(rules)}')
    if errors: raise ValueError('\n'.join(errors))

def from_excel(path):
    with Excel(path) as wb:
        rules = [Rule(*(str(value(row, c) or '').strip() for c in 'BCDEFGH'), n,
                      *(str(value(row, c) or '').strip() for c in 'IJKLMN'))
                 for n, row in wb.rows('Sheet1', limit=73) if n > 1]
    validate(rules)
    return rules

def build(path):
    rules = from_excel(path)
    records=[asdict(r) for r in rules]
    payload = {'schema': 'sheet1-v2', 'version': effective_version(records), 'source_sha256': fingerprint(path), 'rules': records}
    BUILTIN.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    load.cache_clear()
    return payload

@lru_cache(maxsize=1)
def load():
    payload = json.loads(BUILTIN.read_text(encoding='utf-8'))
    validate([Rule(**r) for r in payload['rules']])
    policy_path=Path(__file__).with_name('policy.json')
    if policy_path.exists():
        policy_bytes=policy_path.read_bytes()
        payload['source_version']=payload['version']
        payload['version']=effective_version(payload['rules'],policy_bytes)
        payload['policy']=json.loads(policy_bytes)
    return payload

def effective_version(rules,policy_bytes=None):
    if policy_bytes is None:policy_bytes=Path(__file__).with_name('policy.json').read_bytes()
    return 'rules-'+sha256(json.dumps(rules,ensure_ascii=False,sort_keys=True).encode()+policy_bytes).hexdigest()

def check_report_headers(rules, row):
    return [{'rule': r['id'], 'target': f"sheet1!{r['column']}1", 'expected': r['name'], 'actual': value(row, r['column'])}
            for r in rules if value(row, r['column']) != r['name']]

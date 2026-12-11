"""Compare all business results with the source computer, without writing a database."""
import argparse
from collections import Counter
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ingest.excel import fingerprint
from app.rules.catalog import load
from app.rules.engine import calculate
from app.services.generation import generate
from app.services.importer_v2 import import_task


def canonical(value):
    if isinstance(value, Decimal):
        with localcontext() as context:
            context.prec = 100
            return format(value.normalize(), 'f') if value else '0'
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    return value


def digest(value):
    return sha256(json.dumps(canonical(value), ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode('utf-8')).hexdigest()


BUSINESS_KEYS = ('sheet', 'row', 'column', 'code', 'rule_id', 'check_type', 'reported',
                 'calculated', 'difference', 'unit', 'status', 'reason', 'evidence')


def business_results(results):
    records = [{key: result[key] for key in BUSINESS_KEYS} for result in results]
    return sorted(records, key=lambda r: (r['sheet'], r['row'], r['column'], r['check_type']))


def reference(package):
    delivery = json.loads((package / 'delivery.json').read_text(encoding='utf-8'))
    paths = {}
    for role, source in delivery['inputs'].items():
        path = package / source['path']
        if fingerprint(path) != source['sha256']:
            raise ValueError(f'Input file changed: {role}')
        paths[role] = path
    catalog = {**load(), 'conditions': delivery['conditions']}
    with tempfile.TemporaryDirectory(prefix='granularity-verify-') as temporary:
        directory = Path(temporary)
        (directory / 'rules.json').write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
        dataset = import_task(None, 'delivery-verification', paths, directory,
                              lambda message: print(message, flush=True),
                              month=delivery['month'], persist=False)
        results, coverage = calculate('delivery-verification', *dataset)
        generated = generate(dataset[1], dataset[-1], catalog)
    available = sum(cell['value_text'] is not None for row in generated for cell in row['cells'].values())
    return canonical({
        'schema': 1, 'month': delivery['month'], 'conditions': delivery['conditions'],
        'inputs': {role: item['sha256'] for role, item in delivery['inputs'].items()},
        'rule_version': catalog['version'], 'result_count': len(results),
        'result_sha256': digest(business_results(results)),
        'status_counts': dict(Counter(result['status'] for result in results)),
        'self_computed': coverage.get('self_computed', {}),
        'generated_sha256': digest(generated),
        'generated_stats': {'subjects': len(generated), 'fields': 72, 'available': available,
                            'unavailable': len(generated) * 72 - available},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', required=True, type=Path)
    parser.add_argument('--write-reference', action='store_true')
    arguments = parser.parse_args()
    actual = reference(arguments.package.resolve())
    target = arguments.package / 'baseline' / 'local-reference.json'
    if arguments.write_reference:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(actual, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(actual, ensure_ascii=False, indent=2), flush=True)
        return
    expected = json.loads(target.read_text(encoding='utf-8'))
    differences = [key for key in expected if expected[key] != actual.get(key)]
    if differences:
        print(json.dumps({'passed': False, 'different_keys': differences, 'actual': actual}, ensure_ascii=False, indent=2))
        raise SystemExit(1)
    print(json.dumps({'passed': True, 'results_compared': actual['result_count'],
                      'generated_stats': actual['generated_stats'],
                      'message': 'All numeric results, conclusions and evidence match the source computer.'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

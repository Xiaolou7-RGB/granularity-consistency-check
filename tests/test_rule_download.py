"""The public rule guide must describe the fields and limits in the application."""
from io import BytesIO
import json
from hashlib import sha256
from urllib.parse import unquote

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.api import RULE_DOWNLOAD, RULE_DOWNLOAD_SHEET
from app.main import app
from app.rules.catalog import load
from app.services.field_guidance import guidance
from app.services.generation import INDEPENDENT
from app.services.settlements import FIELD_LIMITS


def test_rule_download_matches_current_fields_and_limits():
    client = TestClient(app)
    version = sha256(RULE_DOWNLOAD.read_bytes()).hexdigest()[:16]
    for route in ('/', '/legacy'):
        assert f'href="/api/rules/download?v={version}"' in client.get(route).text
    response = client.get('/api/rules/download')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'no-store'
    assert RULE_DOWNLOAD.name == '最小颗粒度报表计算规则说明表.xlsx'
    assert RULE_DOWNLOAD.name in unquote(response.headers['content-disposition'])
    book = load_workbook(BytesIO(response.content), read_only=True)
    assert book.sheetnames == [RULE_DOWNLOAD_SHEET, '精度与差异上限', '核对口径']
    catalog = load()
    limits = json.loads(FIELD_LIMITS.read_bytes())['fields']
    formulas = book.active.iter_rows(min_row=7, min_col=2, values_only=True)
    precision = book.worksheets[1].iter_rows(min_row=7, min_col=2, values_only=True)
    generated = INDEPENDENT | {'A','B','C','D','F'}
    if not catalog['policy']['features']['annual_recovery_enabled']:
        generated.add('AO')
    for rule, row, detail in zip(catalog['rules'], formulas, precision, strict=True):
        col = rule['column']
        assert row[:3] == detail[:3] == (col, rule['name'], rule['unit'] or '—')
        assert row[4] == guidance(rule, catalog, [])['formula']
        assert row[3] and row[5] and detail[6]
        assert detail[3] == ('可生成' if col in generated else '待上传报表')
        assert detail[5] == limits.get(col, {}).get('limit', '不适用')
    book.close()

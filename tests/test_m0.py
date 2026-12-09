from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile
import pytest
from openpyxl import Workbook
from openpyxl import load_workbook
from app.ingest.excel import Excel, readonly, value
from app.rules.catalog import from_excel, load, Rule, validate
from app.rules.numeric import rounded, exact_db

def test_catalog_source_and_builtin():
    rules = from_excel(Path('docs/颗粒度表字段规则梳理_补充颗粒度表核验版.xlsx'))
    assert [r.id for r in rules] == [f'R{i:02}' for i in range(1, 73)]
    assert [r.__dict__ for r in rules] == load()['rules']
    assert rules[14].source_row == 16

@pytest.mark.parametrize('field,new,expected', [('id','R01','duplicate'), ('column','','C3')])
def test_catalog_conflicts(field, new, expected):
    rules = [Rule(**r) for r in load()['rules']]
    rules[1] = replace(rules[1], **{field:new})
    with pytest.raises(ValueError, match=expected): validate(rules)

@pytest.mark.parametrize('coordinate,new,expected',[('B3','R01','duplicate'),('C3',None,'C3')])
def test_bad_rule_workbook_copy(tmp_path,coordinate,new,expected):
    p=tmp_path/'规则 异常副本.xlsx'
    wb=load_workbook(Path('docs/颗粒度表字段规则梳理_补充颗粒度表核验版.xlsx'))
    wb['Sheet1'][coordinate]=new;wb.save(p);wb.close()
    with pytest.raises(ValueError,match=expected):from_excel(p)

def test_wrong_dimension_chinese_space_path_exact_tail(tmp_path):
    p = tmp_path / '中文 含空格.xlsx'
    wb = Workbook(); ws = wb.active; ws.title = 'sheet1'
    ws.append(['主体', '值']); ws.append(['0000123', 1]); wb.save(p); wb.close()
    with ZipFile(p) as z: parts = {n: z.read(n) for n in z.namelist()}
    parts['xl/worksheets/sheet1.xml'] = parts['xl/worksheets/sheet1.xml'].replace(b'A1:B2', b'A1:A1').replace(b'<v>1</v>', b'<v>-1.000000000000000000009</v>')
    with ZipFile(p, 'w') as z:
        for n, data in parts.items(): z.writestr(n, data)
    with readonly(p) as book: assert len(list(book['sheet1'].rows)) == 2
    with Excel(p) as book: rows = list(book.rows('sheet1'))
    assert value(rows[1][1], 'A') == '0000123'
    assert value(rows[1][1], 'B') == Decimal('-1.000000000000000000009')
    assert rows[1][1]['B'].raw == '-1.000000000000000000009'

def test_round_and_database_precision():
    assert rounded('-1.005', 2) == Decimal('-1.01')
    assert rounded('0.505', 2) * 2 == Decimal('1.02')
    assert exact_db('-0.000000000000000000001') == Decimal('-0.000000000000000000001')
    with pytest.raises(ValueError): exact_db('0.000000000000000000000000001')

def test_monthly_parameter_area_is_not_subject_area():
    with Excel(Path('..') / '10月结算 规则月结.xlsx') as book:
        rows = dict(book.rows('逻辑表', limit=4))
        assert value(rows[2], 'C') == '限价系数'
        assert value(rows[2], 'D') == Decimal(1)
        assert value(rows[4], 'D') == Decimal('397.575')
        rows = dict(book.rows('规则月结', limit=3))
        assert value(rows[2], 'G')
        assert isinstance(value(rows[2], 'F'), Decimal)

def test_local_home_and_rule_api():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as client:
        assert client.get('/').status_code == 200
        assert client.get('/health').json()['database'] == 'mysql'
        assert len(client.get('/api/rules').json()['rules']) == 72

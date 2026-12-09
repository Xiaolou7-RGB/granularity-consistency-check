from pathlib import Path
from zipfile import ZipFile
from openpyxl import Workbook,load_workbook
from app.services.exporter import append_text,preserve_raw_numbers
from app.ingest.excel import Excel

def test_export_retains_raw_numeric_tail_and_safe_formula_text(tmp_path):
    source=tmp_path/'source.xlsx';target=tmp_path/'result.xlsx'
    wb=Workbook();wb.active['A1']=1;wb.save(source)
    with ZipFile(source) as z: parts={n:z.read(n) for n in z.namelist()}
    parts['xl/worksheets/sheet1.xml']=parts['xl/worksheets/sheet1.xml'].replace(b'<v>1</v>',b'<v>-1.000000000000000000009</v>')
    with ZipFile(source,'w') as z:
        for n,b in parts.items():z.writestr(n,b)
    wb=load_workbook(source);ws=wb.create_sheet('依据');append_text(ws,['=HYPERLINK("x")','-96.71400000']);wb.save(target);wb.close()
    preserve_raw_numbers(source,target)
    with Excel(target) as book:
        row=next(book.rows('Sheet'))[1]
        assert row['A'].raw=='-1.000000000000000000009'
        row=next(book.rows('依据'))[1]
        assert row['A'].formula is None and row['A'].value=='=HYPERLINK("x")'
        assert row['B'].value=='-96.71400000'

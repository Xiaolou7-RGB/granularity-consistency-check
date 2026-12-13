"""Streaming typed XLSX reader. XML numeric lexemes never pass through float.

openpyxl's read-only reader is used for header/type inspection. A parallel OOXML
reader retains raw lexemes, formula caches and coordinates for accounting.
No macro, formula or external link is executed.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, date, timedelta
from decimal import Decimal
from hashlib import file_digest
from pathlib import Path, PurePosixPath
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from openpyxl import load_workbook
from openpyxl.styles.numbers import BUILTIN_FORMATS
from openpyxl.utils.cell import column_index_from_string

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
RNS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
def tag(s): return f'{{{NS}}}{s}'

def fingerprint(path: Path) -> str:
    with Path(path).open('rb') as f:
        return file_digest(f, 'sha256').hexdigest()

@contextmanager
def readonly(path):
    wb = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        for ws in wb:
            # Do not trust workbook dimensions, including A1 or A1:A1.
            ws.reset_dimensions()
        yield wb
    finally:
        wb.close()

@dataclass(frozen=True)
class Cell:
    coordinate: str
    value: object
    raw: str | None
    kind: str
    formula: str | None = None
    number_format: str = 'General'

class Excel:
    def __init__(self, path):
        self.path = Path(path)

    def __enter__(self):
        self.zip = ZipFile(self.path)
        try:
            return self._open()
        except BaseException:
            self.zip.close()
            raise

    def _open(self):
        rels = {x.attrib['Id']: x.attrib['Target'] for x in ET.fromstring(self.zip.read('xl/_rels/workbook.xml.rels'))}
        workbook = ET.fromstring(self.zip.read('xl/workbook.xml'))
        self.epoch = date(1904, 1, 1) if workbook.find(tag('workbookPr')) is not None and workbook.find(tag('workbookPr')).get('date1904') in ('1', 'true') else date(1899, 12, 30)
        self.sheets = {}
        for s in workbook.find(tag('sheets')):
            target = rels[s.attrib[f'{{{RNS}}}id']]
            self.sheets[s.attrib['name']] = target.lstrip('/') if target.startswith('/') else str(PurePosixPath('xl') / target)
        self.strings = []
        self.number_formats = ['General']
        if 'xl/styles.xml' in self.zip.namelist():
            styles = ET.fromstring(self.zip.read('xl/styles.xml'))
            formats = dict(BUILTIN_FORMATS)
            for item in styles.findall(tag('numFmts')+'/'+tag('numFmt')):
                formats[int(item.attrib['numFmtId'])] = item.attrib['formatCode']
            cell_styles = styles.find(tag('cellXfs'))
            if cell_styles is not None:
                self.number_formats = [formats.get(int(item.get('numFmtId','0')),'General') for item in cell_styles]
        if 'xl/sharedStrings.xml' in self.zip.namelist():
            with self.zip.open('xl/sharedStrings.xml') as f:
                root = None
                for event, e in ET.iterparse(f, events=('start', 'end')):
                    if root is None: root = e
                    if event == 'end' and e.tag == tag('si'):
                        self.strings.append(''.join(t.text or '' for t in e.iter(tag('t'))))
                        root.clear()
        return self

    def __exit__(self, *args): self.zip.close()

    def rows(self, sheet, limit=None):
        with self.zip.open(self.sheets[sheet]) as f:
            root = None
            sheet_data = None
            count = 0
            for event, e in ET.iterparse(f, events=('start', 'end')):
                if root is None: root = e
                if event == 'start' and e.tag == tag('sheetData'): sheet_data = e
                if event != 'end' or e.tag != tag('row'): continue
                row = {}
                for c in e.findall(tag('c')):
                    coord = c.attrib['r']
                    col = ''.join(x for x in coord if x.isalpha())
                    v, formula = c.find(tag('v')), c.find(tag('f'))
                    raw = v.text if v is not None else None
                    kind = c.get('t', 'n')
                    value = raw
                    if kind == 's' and raw is not None: value = self.strings[int(raw)]
                    elif kind == 'inlineStr': value = ''.join(x.text or '' for x in c.iter(tag('t')))
                    elif kind == 'n' and raw is not None: value = Decimal(raw)
                    elif kind == 'b' and raw is not None: value = raw == '1'
                    style = int(c.get('s','0'))
                    number_format = self.number_formats[style] if style < len(self.number_formats) else 'General'
                    row[col] = Cell(coord, value, raw, kind, formula.text or '' if formula is not None else None, number_format)
                number = int(e.attrib['r'])
                yield number, row
                e.clear()
                if sheet_data is not None: sheet_data.clear()
                count += 1
                if limit is not None and count >= limit: return

def value(row, col):
    return row[col].value if col in row else None

def decimal_value(row, col):
    c = row.get(col)
    if c is None or c.value is None or c.kind == 'e':
        raise ValueError(f'{col}: blank/error')
    if not isinstance(c.value, Decimal):
        raise ValueError(f'{c.coordinate}: expected numeric cell')
    return c.value

def settlement_date(v, epoch=date(1899, 12, 30)):
    if isinstance(v, Decimal): return epoch + timedelta(days=int(v))
    if isinstance(v, datetime): return v.date()
    if isinstance(v, date): return v
    if isinstance(v, str): return datetime.fromisoformat(v.strip().replace('/', '-')).date()
    raise ValueError(f'Invalid settlement date: {v!r}')

def timestamp(v, epoch=date(1899, 12, 30)):
    if isinstance(v, Decimal):
        seconds = int((v * 86400).to_integral_value())
        return datetime.combine(epoch, datetime.min.time()) + timedelta(seconds=seconds)
    if isinstance(v, datetime): return v
    if isinstance(v, str): return datetime.fromisoformat(v.strip().replace('/', '-'))
    raise ValueError(f'Invalid timestamp: {v!r}')

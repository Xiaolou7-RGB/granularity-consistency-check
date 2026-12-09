"""Local-only structural inspection; does not evaluate or modify Excel files."""
from pathlib import Path
from zipfile import ZipFile
import json
import xml.etree.ElementTree as ET

NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

def inspect(path, allowed_sheets=None):
    with ZipFile(path) as z:
        strings = []
        if "xl/sharedStrings.xml" in z.namelist():
            for _, e in ET.iterparse(z.open("xl/sharedStrings.xml"), events=("end",)):
                if e.tag.endswith("}si"):
                    strings.append("".join(e.itertext()))
                    e.clear()
        rels = {e.attrib["Id"]: e.attrib["Target"] for e in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        result = {"file": path.name, "sheets": []}
        for sheet in ET.fromstring(z.read("xl/workbook.xml")).find("s:sheets", NS):
            if allowed_sheets is not None and sheet.attrib['name'] not in allowed_sheets:continue
            target = rels[sheet.attrib[f"{{{REL}}}id"]]
            member = target.lstrip("/") if target.startswith("/") else "xl/" + target
            rows = []
            dimension = None
            with z.open(member) as stream:
                for _, e in ET.iterparse(stream, events=("end",)):
                    if e.tag.endswith("}dimension"):
                        dimension = e.attrib["ref"]
                    if e.tag.endswith("}row"):
                        cells = {}
                        for c in e:
                            v = c.find("s:v", NS)
                            text = v.text if v is not None else None
                            if c.attrib.get("t") == "s" and text is not None:
                                text = strings[int(text)]
                            if c.attrib.get("t") == "inlineStr":
                                text = "".join(c.find("s:is", NS).itertext())
                            if text is not None:
                                cells[c.attrib["r"]] = text
                        rows.append(cells)
                        if len(rows) == (40 if sheet.attrib["name"] in ("规则月结", "逻辑表") else 3):
                            break
            result["sheets"].append({"name": sheet.attrib["name"], "dimension": dimension, "rows": rows})
        return result

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    output = Path("reports/inspection.json")
    output.parent.mkdir(exist_ok=True)
    inputs=[(root/'10月最小颗粒度报表（日清电量调整后）.xlsx',{'sheet1'}),
            (root/'负荷侧基础数据导出2026-10-01_2026-10-31.xlsx',{'汇总','Sheet1'}),
            (root/'project/docs/颗粒度表字段规则梳理_补充颗粒度表核验版.xlsx',{'Sheet1'})]
    output.write_text(json.dumps([inspect(p,sheets) for p,sheets in inputs], ensure_ascii=False, indent=2), encoding="utf-8")
    print(output.resolve())

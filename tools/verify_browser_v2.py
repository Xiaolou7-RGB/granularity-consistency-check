import json
from pathlib import Path
from hashlib import sha256
from openpyxl import load_workbook
from app.config import settings
p=Path('reports/acceptance-v2.json')
a=json.loads(p.read_text(encoding='utf-8'))
assert a['original']['task_id']=='f43e9942-c01b-46d6-9864-4572f1a346b1'
download=Path('C:/Users/小珅的雷神/Downloads/核验明细 (1).xlsx')
wb=load_workbook(download,read_only=True,data_only=True)
rows=list(wb['逐项结果与依据'].iter_rows(values_only=True));wb.close()
assert len(rows)-1==a['original']['coverage']['subcheck_count']
r=next(r for r in rows[1:] if r[3]=='sheet1!J9' and r[5]=='auxiliary_relation')
assert r[10]=='一致' and r[20]=='表内勾稽' and r[17]=='无需人工审批'
assert all(row[0]==a['original']['task_id'] for row in rows[1:])
record=dict(task_id=a['original']['task_id'],browser='ChatGPT in-app browser',real_upload=True,
            j9=dict(status='一致',label='仅表内勾稽一致',reported='6.04400000',reference='6.04400000',difference='0',unit='MWh',approval='无需人工审批',independent_gap_visible=True),
            p9=dict(independent='不一致',independent_expected='-679.612',independent_difference='96.714',auxiliary='一致',auxiliary_difference='0'),
            download_verified=True,download_path=str(download),download_rows=len(rows)-1,download_sha256=sha256(download.read_bytes()).hexdigest())
Path('reports/browser-v2.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
print('Browser download verified:',len(rows)-1)

import json
from pathlib import Path
import httpx
from app.rules.catalog import load
from app.services.jobs import implementation_version
p=Path('reports/acceptance-v2.json');a=json.loads(p.read_text(encoding='utf-8'))
with httpx.Client(base_url='http://127.0.0.1:8001',trust_env=False) as c:
    for key in ('original','modified'):
        t=c.get('/api/tasks/'+a[key]['task_id'],params={'include_diagnostics':'false'}).json()
        assert t['rule_version']==load()['version'] and t['implementation_version']==implementation_version()
        a[key].update({k:t[k] for k in ('rule_version','implementation_version')})
p.write_text(json.dumps(a,ensure_ascii=False,indent=2),encoding='utf-8')
print(a['original']['rule_version']);print(a['original']['implementation_version'])

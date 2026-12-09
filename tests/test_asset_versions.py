"""An old cached script must not survive a change to frontend precision code."""
from fastapi.testclient import TestClient
from app.main import app
import app.main as main


def test_home_changes_asset_urls_when_content_changes(tmp_path,monkeypatch):
    for name in ('workbench.css','app.js','approvals.js'):
        (tmp_path/name).write_text('original',encoding='utf-8')
    monkeypatch.setattr(main,'STATIC_DIR',tmp_path)
    client=TestClient(app)
    before=client.get('/')
    assert before.status_code==200 and before.headers['cache-control']=='no-cache'
    (tmp_path/'app.js').write_text('updated precision formatting',encoding='utf-8')
    after=client.get('/')
    import re
    urls=lambda text:dict(re.findall(r'/static/([^?" ]+)\?v=([a-f0-9]+)',text))
    old,new=urls(before.text),urls(after.text)
    assert old['app.js']!=new['app.js']
    assert old['approvals.js']==new['approvals.js'] and old['workbench.css']==new['workbench.css']

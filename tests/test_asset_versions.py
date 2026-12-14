"""An old cached script must not survive a change to frontend precision code."""
from fastapi.testclient import TestClient
import pytest
from app.main import app
import app.main as main


@pytest.mark.parametrize('path,changed,unchanged', [('/legacy','app.js','approvals.js'),('/','settlements.js','settlements.css'),('/','field-sources.js','settlements.js')])
def test_home_changes_asset_urls_when_content_changes(tmp_path,monkeypatch,path,changed,unchanged):
    for name in ('workbench.css','app.js','approvals.js','settlements.css','settlements.js','field-sources.js'):
        (tmp_path/name).write_text('original',encoding='utf-8')
    monkeypatch.setattr(main,'STATIC_DIR',tmp_path)
    client=TestClient(app)
    before=client.get(path)
    assert before.status_code==200 and before.headers['cache-control']=='no-cache'
    (tmp_path/changed).write_text('updated precision formatting',encoding='utf-8')
    after=client.get(path)
    import re
    urls=lambda text:dict(re.findall(r'/static/([^?" ]+)\?v=([a-f0-9]+)',text))
    old,new=urls(before.text),urls(after.text)
    assert old[changed]!=new[changed]
    assert old[unchanged]==new[unchanged]

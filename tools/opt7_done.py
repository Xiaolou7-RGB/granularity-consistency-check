"""Test only the isolated opt7_ui fixture with an existing approval."""
from pathlib import Path
import sys,json
from hashlib import sha256
import pymysql
base=Path('.artifacts/optimization7')
sys.path.extend([str(base/'pw'),str(base/'ui')])
from playwright.sync_api import sync_playwright
from PIL import Image,ImageChops
dest=base/sys.argv[1]/'screens'
info=json.loads((base/'before/run.json').read_text(encoding='utf8'))
url='http://127.0.0.1:'+sys.argv[2]
db=pymysql.connect(host='127.0.0.1',port=13379,user='root',password=(base/'key').read_text().strip(),database='opt7_ui',autocommit=True)
def use(i,state):
    with db.cursor() as c:
        c.execute('update settlements set current_task_id=%s,phase=%s where id=%s',(info['runs'][i]['tid'],state,info['sid']))
try:
    use(0,'approved')
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='msedge',headless=True)
        for width in [1440,410]:
            p=b.new_page(viewport={'width':width,'height':960},locale='zh-CN',timezone_id='Asia/Shanghai')
            p.add_init_script("sessionStorage.setItem('settlementId',"+json.dumps(info['sid'])+")")
            p.goto(url+'/#5')
            p.wait_for_function('settlement!==null')
            def capture(name):
                path=dest/f'{width}-{name}.png'
                p.wait_for_timeout(250)
                p.screenshot(path=path,animations='disabled',full_page=True,mask=[p.locator('#run:visible'),p.locator('#doneRecords small:visible')])
                if sys.argv[1]!='before':
                    a=Image.open(base/'before/screens'/path.name).convert('RGB')
                    z=Image.open(path).convert('RGB')
                    assert a.size==z.size and not ImageChops.difference(a,z).getbbox(),name
            capture('done')
            original=p.request.get(url+'/api/settlements/'+info['sid']+'/exports/approved-original')
            assert original.ok and sha256(original.body()).hexdigest()==info['source'][1]
            p.route('**/checks/totals?*',lambda r:r.fulfill(status=503,json={'detail':'test failure'}),times=1)
            p.evaluate('showStep(3).catch(error)')
            capture('error')
            p.locator('#checkGrid button').first.click()
            p.locator('#checkGrid table').first.wait_for()
            p.close()
        b.close()
    print('done + error + retry + approved bytes OK')
finally:
    use(1,'checked')
    db.close()

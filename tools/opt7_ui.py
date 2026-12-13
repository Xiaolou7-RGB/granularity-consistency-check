"""Headless Edge screenshots against the isolated opt7.py serve instance."""
from pathlib import Path
import json,sys,time
base=Path('.artifacts/optimization7')
sys.path.extend([str(base/'pw'),str(base/'ui')])
from playwright.sync_api import sync_playwright
from PIL import Image,ImageChops
version=sys.argv[1]
dest=base/version/'screens'
dest.mkdir(exist_ok=True,parents=True)
info=json.loads((base/version/'run.json').read_text(encoding='utf8'))
url='http://127.0.0.1:'+sys.argv[2]
metrics={}
with sync_playwright() as pw:
    b=pw.chromium.launch(channel='msedge',headless=True)
    for width in (1440,410):
        p=b.new_page(viewport={'width':width,'height':960},locale='zh-CN',timezone_id='Asia/Shanghai')
        p.on('pageerror',lambda e:print(e))
        req=[]
        p.on('request',lambda r:req.append(r.url))
        p.add_init_script("sessionStorage.setItem('settlementId',"+json.dumps(info['sid'])+")")
        p.goto(url+'/#1')
        p.wait_for_function('settlement!==null')
        def snap(name):
            path=dest/f'{width}-{name}.png'
            p.wait_for_timeout(230)
            p.screenshot(path=path,animations='disabled',full_page=True,mask=[p.locator('#run:visible'),p.locator('#doneRecords small:visible'),p.locator('#history:visible')])
            if version!='before':
                a=Image.open(base/'before/screens'/path.name).convert('RGB')
                z=Image.open(path).convert('RGB')
                metrics[path.name]=[a.size,z.size,ImageChops.difference(a,z).getbbox()]
        snap('prep')
        p.evaluate('showStep(2)')
        snap('generated')
        p.evaluate("document.querySelector('.cell.missing').click()")
        snap('detail')
        p.evaluate("$('detail').close(); $('generatedGrid').scrollLeft=620")
        snap('scroll')
        req.clear()
        p.evaluate("""()=>{let x=$('generatedSearch');for(let v of ['不','不存','不存在']){x.value=v;x.dispatchEvent(new Event('input'))}}""")
        p.wait_for_function("$('generatedScope').textContent.includes('筛选 0 个')")
        metrics[str(width)+'-input']=len([u for u in req if '/generated?' in u])
        snap('empty')
        p.evaluate("showStep(3)")
        for v in ['totals','fields','subjects']:
            p.evaluate("v=>{view=v;return renderCheckView()}",v)
            snap(v)
        req.clear()
        metrics[str(width)+'-render']=p.evaluate("""async()=>{let times=[];for(let i=0;i<9;i++){
            let t=performance.now();document.querySelector('[data-view='+['totals','fields','subjects'][i%3]+']').click();
            await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));times.push(performance.now()-t)}return times}""")
        metrics[str(width)+'-cached']=len([u for u in req if '/checks/' in u])
        p.evaluate("showStep(4)")
        snap('approval')
        if p.locator('#submitApproval').is_enabled():
            p.evaluate("document.querySelectorAll('input[value=通过]').forEach(x=>x.click());$('submitApproval').click()")
            p.locator('#confirm').wait_for()
            snap('preview')
            p.evaluate("$('confirm').close()")
        else:
            p.evaluate('showStep(5)')
            snap('done')
        p.close()
        (dest/'metrics.json').write_text(json.dumps(metrics,indent=2))
    b.close()
print(metrics)

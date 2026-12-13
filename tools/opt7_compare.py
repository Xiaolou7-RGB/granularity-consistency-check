"""Compare complete ordered facts and exported XLSX parts. Usage: python tools/opt7_compare.py"""
from pathlib import Path
import gzip,json,zipfile,re,sys
base=Path('.artifacts/optimization7')
out=base/'diff'
out.mkdir(exist_ok=True)
def read(v,name):
    with gzip.open(base/v/(name+'.json.gz'),'rt',encoding='utf8') as f:return json.load(f)
def log(v):return json.loads((base/v/'run.json').read_text(encoding='utf8'))
version='release' if '--release' in sys.argv else 'after'
a,b=log('before'),log(version)
assert a['source']==b['source'] and a['conditions']==b['conditions'] and a['catalog']==b['catalog']
def differences(x,y,p=''):
    if x==y and type(x)==type(y):return
    if type(x)==type(y)==dict:
        for k in x.keys()|y.keys():
            if k not in x or k not in y:yield p+'.'+k,'missing',k in x
            else:yield from differences(x[k],y[k],p+'.'+k)
    elif type(x)==type(y)==list and len(x)==len(y):
        for i,(u,v) in enumerate(zip(x,y)):yield from differences(u,v,p+f'[{i}]')
    else:yield p,str(x)[:512],str(y)[:512]
def compare(key,x,y):
    diff=list(differences(x,y))
    print(key,len(x),len(y),len(diff))
    if diff:
        (out/(key+'.json')).write_text(json.dumps(diff,ensure_ascii=False,indent=2),encoding='utf8')
        raise AssertionError(str(diff[:1]))
compare('generated',read('before','generated'),read(version,'generated'))
for i in range(1,6):
    for k in ('result','coverage'):
        name=k+str(i)
        x,y=read('before',name),read(version,name)
        if k=='result':
            key=lambda r:tuple(r[c] for c in ('sheet','row','column','rule_id','check_type','code'))
            assert len(x)==len(y)==8352 and sorted(map(key,x))==sorted(map(key,y))
        compare(name,x,y)
    if i>=3:compare('repeat'+str(i),read('before','result1'),read(version,'result'+str(i)))
for i in range(6,len(b['runs'])+1):
    for k in ('result','coverage'):
        compare('extra'+k+str(i),read('before',k+'1'),read(version,k+str(i)))
if '--core' in sys.argv:sys.exit()
old,new=[gzip.open(base/v/'intervals.gz').readlines() for v in ('before',version)]
assert len(old)==172608 and old==new
print('intervals',len(old),'mismatches',0)

def norm(v,s):
    data=log(v)
    for i,r in enumerate(data['runs']):s=s.replace(r['tid'],'TASK'+str(i))
    return s
for path in (base/'before').glob('api-*.json.gz'):
    name=path.name.split('.')[0]
    if name in ('api-status','api-approval'):continue
    compare(name,*[json.loads(norm(v,json.dumps(read(v,name)))) for v in ['before',version]])
def parts(v,kind):
    with zipfile.ZipFile(base/v/(kind+'.xlsx')) as z:
        result={}
        for part in z.namelist():
            if part=='docProps/core.xml':continue
            s=norm(v,z.read(part).decode())
            if kind=='approvals' and part.startswith('xl/worksheets/'):
                s=re.sub(r'(<c r="[HIJ][2-9]"[^>]*><is><t>)[^<]+',r'\1TECH',s)
            result[part]=s
        return result
for kind in ('generated','checks','approvals'):
    compare(kind,parts('before',kind),parts(version,kind))

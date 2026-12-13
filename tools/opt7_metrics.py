"""Print reproducible measured samples. P95 uses nearest rank on 20 warm reads."""
import json,statistics as stats,gzip
from pathlib import Path
base=Path('.artifacts/optimization7')
for name in ('before','restore','plain','z','after','release'):
    root=base/name
    print(name)
    if (root/'bench.json').exists():
        for k,v in json.loads((root/'bench.json').read_text()).items():
            a=sorted(r[0] for r in v[1:])
            print(k,v[0],round(stats.median(a),2),a[18],v[-1][1:])
    if (root/'blocks.json').exists():
        d=json.loads((root/'blocks.json').read_text())
        print('blocks',d['details'],d['aggregate'],stats.median(d['samples'][1:]),d['peak'])
    if name=='restore' or not (root/'run.json').exists():continue
    d=json.loads((root/'run.json').read_text(encoding='utf8'))
    for i,r in enumerate([dict(**d['gen'],storage=d['storage'])]+d['runs']):
        store=r['storage']
        print(i,*(round(r[k],3) for k in ['seconds','cpu','sql','scans','peak']),store['loads'],store['intervals'],store['results'],store['evidence'],store['files'],*[sum(t[j] for t in store['tables']) for j in [1,2]])
    if name=='before':continue
    for n in ['generated']+[f'{k}{i}' for i in range(1,len(d['runs'])+1) for k in ('result','coverage')]:
        def data(folder):return gzip.open(folder/(n+'.json.gz')).read()
        expected=n if n=='generated' or (int(n[-1])<6 and not n.endswith('10')) else n.rstrip('0123456789')+'1'
        assert gzip.open(base/'before'/(expected+'.json.gz')).read()==data(root),n
    print('ordered baseline match')

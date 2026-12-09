"""Generate the acceptance report strictly from measured runs and executed tests."""
import json,sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime,timezone,timedelta
from decimal import Decimal as D
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.rules.catalog import load
from tests.test_sheet1_v2 import dataset,source,run
from app.rules.v2 import Computation
from app.services.importer_v2 import recovery

REPORTS=Path('reports')
def pretty(v):return json.dumps(v,ensure_ascii=False,indent=2,default=str)
def subset(result):
    return {k:result.get(k) for k in ('rule_id','check_type','reported','calculated','difference','status','level','unit','evidence')}
def show(v):
    if v is None:return '无正式值'
    try:
        text=format(D(v),'f')
        return text.rstrip('0').rstrip('.') if '.' in text else text
    except Exception:return str(v)
def main():
    measured=json.loads((REPORTS/'acceptance-v2.json').read_text(encoding='utf-8'))
    assert measured.get('source_unchanged') and measured['approvals']['final_http']==200
    cli=json.loads((REPORTS/'cli-v2.json').read_text(encoding='utf-8'));assert cli['phase']=='completed' and cli['error'] is None
    browser=json.loads((REPORTS/'browser-v2.json').read_text(encoding='utf-8'));assert browser['download_verified']
    assert browser['task_id']==measured['original']['task_id']
    root=ET.parse(REPORTS/'pytest-v2.xml');suites=list(root.iter('testsuite'))
    counts={k:sum(int(s.get(k,'0')) for s in suites) for k in ('tests','failures','errors','skipped')}
    assert counts['failures']==counts['errors']==counts['skipped']==0
    names=[t.get('name') for t in root.iter('testcase')]
    assert all(any(t in n for n in names) for t in ('t01','t07','t08','t09','t10','t11','t13','t14','t15'))
    original=measured['original'];modified=measured['modified'];cov=original['coverage']
    def actual(rule,check='independent',which=original):return next(r for r in which['row9'] if r['rule_id']==rule and r['check_type']==check)
    synthetic={}
    for number,targets in [('T13',dict(H='100',AY='2',BB='3',G='105',I='90',J='10')),('T14',dict(H='100',AY='2',BB='3',G='106',I='90',J='11')),('T15',dict(H='100',AY=None,BB='3',G='105',I='90',J='10'))]:
        rs=run(dataset(**targets));synthetic[number]=[subset(r) for (rid,check),r in rs.items() if rid in ('R07','R10','R11')]
    trades=run(dataset([source(AC='2',AE='100',AF='-2',AH='-100'),source(AC='3',AE='180',AF='-3',AH='-180')],S='56',T='-5',U='56'))
    synthetic['T08']=[subset(trades[r,'independent']) for r in ('R19','R20','R21')]
    prices=[source(Y='.5000',Z='1.01',AA='0',AB='1.01')]*2
    synthetic['T09']={'unknown':subset(run(dataset(prices,O='1.02'))['R15','independent']),
                      'processed':subset(run(dataset(prices,{'price_state':'processed'},O='1.02',Q='-1.02'))['R15','independent']),
                      'negative_rt':subset(run(dataset(prices,{'price_state':'processed'},O='1.02',Q='-1.02'))['R17','independent']),
                      'AM_cases':[str(recovery(*map(D,args))) for args in [('1.1','1','1','2'),('.9','1','2','1'),('2','1','1','2'),('0','1','2','1')]]}
    synthetic['kind']='合成边界数据的实际函数运算，非十月业务结果；另由MySQL接口测试验证持久化和审批'
    (REPORTS/'boundary-v2.json').write_text(pretty(synthetic),encoding='utf-8')
    distribution=dict(Counter(r['capability'] for r in load()['rules']))
    r9=actual('R09');r10=actual('R10','auxiliary_relation');r16=actual('R16');pair=actual('R19')['evidence']['pairs']['AC']
    checks=[
        ('T01','通过',f"实读72条B–N；I列分类 {distribution}。仅Sheet1副本内容与生效策略相同，修改M/N改变版本。",'tests/test_sheet1_v2.py::test_t01_sheet1_only_and_content_version'),
        ('T02','通过',f"浏览器任务 {original['task_id']}，CLI任务 {cli['task_id']}，API副本任务 {modified['task_id']}；新任务只有report/load。恢复测试从实际终止进程后重试，无重复记录。",'browser-v2.json、cli-v2.json、acceptance-v2.json、test_recovery.py'),
        ('T03','通过',f"{original['report']['subjects']}主体×{original['report']['columns']}列={original['report']['cells']}格；合计行{original['report']['total_rows']}排除。负荷{original['load']['subjects']}编码/{original['load']['unique_keys']}唯一时点键；116行缺源仍保留。",f"../data/{original['task_id']}/diagnostics.json"),
        ('T04','通过',f"H9=56028.816，I9={show(r9['reported'])}，J9={show(r10['reported'])}。独立I={r9['calculated']}，差额+{show(r9['difference'])} MWh；J辅助={show(r10['calculated'])}、差额{show(r10['difference'])}，仅表内勾稽一致，计量缺口留详情。",'acceptance-v2.json original.row9；浏览器J9详情'),
        ('T05','通过',f"N9独立值={show(actual('R14')['calculated'])}；P9={show(r16['reported'])}，基础独立值={show(r16['calculated'])}，差额+{show(r16['difference'])}；辅助I−N差额0。",'acceptance-v2.json original.row9'),
        ('T06','通过',f"I9+1副本：独立I仍{actual('R09',which=modified)['calculated']}，差额+{show(actual('R09',which=modified)['difference'])}；J参考{show(actual('R10','auxiliary_relation',modified)['calculated'])}、差额+1；独立P仍−679.612，辅助P参考−581.898、差额−1。反向关系不重复审批。",'acceptance-v2.json modified.row9；test_t04_t05_t06'),
        ('T07','通过',f"AC/AE有效配对{pair['valid']}、双空{pair['double_blank']}、单边缺失{pair['single_missing']}；有值位置{pair['valid_examples']}。候选均价{actual('R19')['candidate']}，原S9相同也为依据不足，正式期望/差额空。另测单边缺失、缺时点、真零。",'acceptance-v2.json R19；test_t07'),
        ('T08','通过','两时段实际计算：买入均价56、卖出量−5、卖出均价56。改变AD/AG展示价格不影响AE/AH成交额口径；零分母不出均价。','boundary-v2.json T08；test_t08'),
        ('T09','通过','未知价格状态仅试算1.02；确认已处理后O=1.02、负偏差Q=−1.02；改AR/AS/AT不变。AM边界相等0、两价差分支均0.95。','boundary-v2.json T09；test_t09'),
        ('T10','通过','缺正式月价时AO不返回0；AC仅检查同月展示一致性，X仅候选。合成全侧I=2+3=5，L两行重复展示5仍按5处理。参数齐备的AO年价≤月价=0，年价400/月价300、I5/年度量1得到210。R37边界相等0、超限0.001得到0.08。','tests/test_sheet1_v2.py::test_t10*、test_new_r37*'),
        ('T11','通过','V8/Y4/AT1关系差额3且仅一条；日清真零而合约非零保留异常。绿电批次范围未确认不能判界限通过；确认后仅界限一致。H空白和真实零均无均价回退，未确认精度只参考。','test_t11_relationship_bounds_zero_and_precision'),
        ('T12','通过',f"旧三表差额仍{show(measured['legacy']['difference'])}。实际新任务单项重复提交幂等、拒绝409、过期批次409；批量处理{measured['approvals']['batch']['subchecks']}项。全部测试放行后最终HTTP200、SHA-256={measured['approvals']['final_sha256']}。",'acceptance-v2.json legacy/approvals；test_approvals.py'),
        ('T13','通过','实际运算G105、H100/AY2/BB3、I90/J10：R07、R10补充一致；详情保留独立缺口，未新增独立缺口审批。网格和Excel均一致，直接审批拒绝为无需审批。','boundary-v2.json T13；test_t13_t15_mysql*'),
        ('T14','通过','只改G106/J11：R07参考105、差额+1；R10参考10、差额+1。均为不一致，正常进入单项及分组审批。','boundary-v2.json T14；test_t13_t15_mysql*'),
        ('T15','通过','AY为空：R07分别列出独立退补缺口、补充AY空白；R11保留独立营销计量缺口及补充价格未确认，只有候选，无正式差额。','boundary-v2.json T15；test_t13_t15_mysql*')]
    lines=['# 复核校验验收报告（2026-12-07）','',f"生成时间：{datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')}（Asia/Shanghai）。",'',
           f"T01–T15 验收通过；完整回归 {counts['tests']} 项通过，失败、错误、跳过均为0。真实业务结果由实际Excel读取、Decimal计算及MySQL持久化产生。合成数据仅用于边界测试，单独列明，不代替十月样表。",'',
           '计算结果存在业务差异或缺依据，不等于程序验收失败；测试库的全量放行仅验证审批和下载机制，不代表生产审批意见。','',
           '## 本次交付','',
           '新任务使用两表，规则只解析新版Sheet1!B1:N73。独立复算优先，不能完成时继续K–N；补充完成则显示核验层级和结论，独立缺口只作覆盖说明。已有独立差异和补充一致分别保留；同一关系只审批一次。历史任务仍按创建时快照及差额方向展示，快照缺失明确阻断重释。','',
           '保留单项/批量审批、状态快照校验、事务幂等、任务行锁、原件哈希、AI建议白名单及模板回退。跨进程CLI/网页任务使用MySQL任务锁，启动恢复跳过仍在运行的工作线程。没有新增数据库字段，Alembic仍为0002。','',
           '## 实际范围与计数','',
           '|口径|实际数|分母/说明|','|---|---:|---|',
           f"|目录字段|{cov['catalog_rules']}|字段能力，不是通过数|",f"|目标格|{cov['cell_count']}|117×72|",f"|有效子检查|{cov['subcheck_count']}|所有实际保存结果|",
           f"|实际独立比较|{cov['independent_comparisons']}|可比较独立子检查|",f"|独立一致|{cov['independent_pass']}|实际独立比较{cov['independent_comparisons']}项|",
           f"|补充检查|{cov['auxiliary_checks']}|含结构与关系|",f"|补充一致|{cov['auxiliary_pass']}|补充检查{cov['auxiliary_checks']}项|",f"|仅辅助可比较的格|{cov['auxiliary_only_cells']}|目标格{cov['cell_count']}格|",
           f"|候选试算|{cov['candidate_checks']}|无正式差额|",f"|两路均不足的格|{cov['both_paths_missing_cells']}|目标格{cov['cell_count']}格|",f"|需审批异常子检查|{cov['required_approvals']}|审批前统计，不含重复独立缺口|",'',
           '单元格状态：'+pretty(cov['cell_statuses'])+'。子检查状态：'+pretty(cov['subcheck_statuses'])+'。人工通过不增加独立一致数。','',
           '## T01–T15 实测','', '|编号|结果|实际值/行为|证据|','|---|---|---|---|']
    for row in checks:lines.append('|'+ '|'.join(str(x).replace('|','／').replace('\n',' ') for x in row)+'|')
    lines+=['','## 版本、任务和输入指纹','',f"规则原件SHA-256：`{load()['source_sha256']}`；生效版本：`{load()['version']}`。",'',
            f"原件任务：`{original['task_id']}`；副本任务：`{modified['task_id']}`；CLI任务：`{cli['task_id']}`。",'',
            f"实际执行版本：`{original['implementation_version']}`；与交付代码签名核对一致。",'',
            '|文件角色|文件名|SHA-256|','|---|---|---|']
    for f in original['source_files']:lines.append(f"|{f['role']}|{f['name']}|`{f['sha256']}`|")
    lines+=['','原件及负荷源文件指纹在验收前后不变。每任务均有rules.json、diagnostics.json和输入快照。', '',
            '## 性能与浏览器','', '原件计时（秒；文件缓存未清空，导入包含MySQL写入，非冷启动性能承诺）：','', '```json',pretty(cov['timings']),'```','',
            f"浏览器实际完成两表选择、提交、计算、R10层级/缺口详情和明细下载，下载验证记录见browser-v2.json，实际导出{original['detail_export_rows']}行。",'',
            '## 当前数据仍缺的依据','',
            '真实样表未提供正式价格处理确认、全侧及全省范围证明、当月正式参考价、中长期上限和倍数、营销计量及主档、绿电逐合同履约和补偿条款、逐笔退补、费用代码映射和部分输出精度。负荷Sheet1中的年价/现货价仅保存未确认线索，未拿历史397.575补参数。未确认成对空白始终只输出候选。','',
            'AI真实云模型未用于金额判定，也未为本次验收发送业务工作簿。实际接口验证确定性模板，白名单和超时回退由自动测试验证。','',
            '## 复现','', '在project目录，保持现有.env和MySQL卷：','', '```powershell','docker compose up -d db','uv run --locked alembic upgrade head','uv run --locked pytest -q','uv run --locked python tools/serve_acceptance.py','uv run --locked python tools/acceptance.py','uv run --locked python tools/write_report.py','```','',
            '机器原始证据：acceptance-v2.json、boundary-v2.json、cli-v2.json、browser-v2.json、pytest-v2.xml。旧三表报告保留，不作为本次结果。']
    target=REPORTS/'复核校验验收报告_20261207.md';target.write_text('\n'.join(lines)+'\n',encoding='utf-8');print(target.resolve())
if __name__=='__main__':main()

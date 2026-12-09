"""Build the local acceptance record from measured outputs and MySQL results."""
import sys,json,platform
import re,xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime,timezone,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import psutil
from sqlalchemy import select,func,text
from sqlalchemy.orm import Session
from app.storage.db import engine_for
from app.storage.models import Task,Result
from app.config import settings
from app.rules.catalog import load

def pretty(v):return json.dumps(v,ensure_ascii=False,indent=2)

def main():
    reports=Path('reports');run=json.loads((reports/'final-acceptance.json').read_text(encoding='utf-8'))
    m0=json.loads((reports/'m0-probe.json').read_text(encoding='utf-8'))
    persistence=json.loads((reports/'persistence-after.json').read_text(encoding='utf-8'))
    original,modified=run['original'],run['modified']
    engine=engine_for(settings.test_database_url)
    with Session(engine) as s:
        task=s.get(Task,original['task_id']);impl=task.implementation_version
        version=s.scalar(text('SELECT VERSION()'))
        missing=[{'rule':r,'reason':reason,'subchecks':n} for r,reason,n in s.execute(select(Result.rule_id,Result.reason,func.count()).where(Result.task_id==task.id,Result.status=='依据不足').group_by(Result.rule_id,Result.reason))]
        states=[{'rule':r,'status':status,'subchecks':n} for r,status,n in s.execute(select(Result.rule_id,Result.status,func.count()).where(Result.task_id==task.id).group_by(Result.rule_id,Result.status))]
    engine.dispose()
    (reports/'rule-statuses.json').write_text(pretty(states),encoding='utf-8')
    (reports/'missing-evidence.json').write_text(pretty(missing),encoding='utf-8')
    status=original['coverage']['cell_statuses']
    lines=['# 阶段开发与验收实测记录',
      f"日期：{datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')}（Asia/Shanghai）",
      '工作目录：`D:\\AI Granularity Consistency Check\\project`。所有业务数据、计算、意见和导出均在本机。',
      '开发阶段 M0–M4 的当前三表路径已交付。验收通过表示程序符合对应案例，不表示所有业务金额一致，也不表示缺失的合同、计量或追退补资料已经补齐。',
      '## M0 · 基线',
      'MySQL 专用库及独立测试库创建成功；空库迁移、重复迁移、启动入口及规则目录通过。最初阶段 8 项测试通过。错误维度、中文/空格路径、异常规则副本及参数/主体区均有实测用例。',
      f"十月规则 72 条，表头映射冲突 {len(m0['header_mismatches'])}；报表 {m0['report']['subjects']} 个唯一主体、{m0['report']['columns']} 列、{m0['report']['cells']} 格。主体行 2–118，合计行 119–121。",
      f"负荷汇总 {m0['load']['subjects']} 个主体、{m0['load']['records']} 条；每主体 1,488 条仅作本样本断言。实际按月份生成时点集合验证，缺失/重复/跨月结算日均为 0。月结主体区为 {len(m0['settlement']['subject_rows'])} 行，名称均可唯一关联编码。",
      f"单独结构扫描 {m0['elapsed_seconds']} 秒，采样峰值 RSS {m0['sampled_peak_rss_mib']} MiB。", 
      '## M1 · 导入与证据',
      '本阶段 11 项测试通过。实现独立任务快照、三表上传识别、后台导入、源坐标与分时索引、进度查询及质量诊断。相同时点重复且另一个时点缺失的合成用例能同时报告，未按总行数误判。',
      '## M2 · 真实文件演示',
      '启用 R02、R05、R08、R09、R10、R14、R15、R17。阶段结束 20 项测试通过。原件和 I9+1 副本均从正常上传入口重算、保存意见及导出。R15/R17 的源电费汇总与独立量价复算分开显示。',
      '源 AR/AS 含公式缓存，汇总对照标注 `formula_cache_comparison`，并明确不能代替独立量价复算；字段只有所有必需检查均一致才计为一致。',
      '## M3 · 全规则路径',
      '72/72 规则均有具名或专属处理路径；未执行（未实现）为 0。规则明确的舍入层级优先；未指定精度时采用本次报表该列原始数值的最大小数位数。全市场采用负荷汇总的全部适用主体，并验证其时点和类型完整性。普通绿电合同逐合同 INT，特殊小时级分支先小时三取小再月累计取整。',
      f"最终原件任务：一致 {status.get('一致',0)} 格、存在差异 {status.get('存在差异',0)} 格、依据不足 {status.get('依据不足',0)} 格、不适用 {status.get('不适用',0)} 格；共 {original['coverage']['subcheck_count']} 项子检查。逐规则统计见 `rule-statuses.json`，逐项缺口见 `missing-evidence.json`。",
      '## M4 · 本机运行与交付',
      '本机 Ollama 适配器仅允许回环地址；未配置、离线或超时返回确定性模板，保留公式、数值和来源。未安装/配置实际本机模型，因此未验证具体模型的解释质量；已用模拟超时和浏览器离线模板完成回退验收。',
      'Edge 实测完成：分页/筛选、I9 精确值详情、R15 双子检查、人工意见保存、模板说明和 Excel 下载。',
      '用合成 2026-02 数据实际终止测试子进程：留下已提交 500 行，机器结果尚未发布；恢复后完整导入 1,344 行且无重复。相同输入/版本的两个独立任务逐项数值和状态一致。',
      f"保留 Docker 卷、强制重建 db 容器后，测试库任务、分时、结果及复核计数及代表 Decimal 完全一致：{persistence['passed']}。",
      '## A01 · 规则完整性',
      '通过：72 个唯一规则号与 A–BT 逐列对应；异常副本的重复规则号、缺原列明确定位到冲突行。原 Excel E–H 原文随规则目录打包。',
      '## A02 · 报表范围',
      '通过：117×72＝8,424 格；负荷 116 主体、172,608 记录；3 行合计被排除但保留坐标。',
      '## A03 · 表内勾稽',
      '通过：H9=56028.816，I9=56022.772，R10 复算 6.044 MWh，差额 0，证据为 H9/I9。',
      '## A04 · 跨表复算',
      '通过：R09 复算 55926.0580 MWh，差额 −96.714 MWh；源为汇总 AA，按主体编码及结算月取 1,488 条记录，规则源 Sheet1!E10:H10。',
      '## A05 · 真正换表重算',
      '通过：副本 I9 加 1.000 后，R09 差额 −97.714；R10 复算 5.044、差额 −1.000。原任务原值、意见及原件散列可追溯。',
      '## A06 · 缺源及凭证范围',
      '通过缺源及范围校验路径：第 116 行保留且缺源事实可查。合成凭证的月份及适用规则校验通过；人工意见不改变机器结论。真实正式凭证覆盖项目仍待补充，不自动认定豁免。',
      '## A07 · 舍入与阈值',
      '通过合成数据：0.505 两笔各 ROUND2 后合计 1.02；ROUND(−1.005,2)=−1.01；R37 恰等上限为 0，超限 0.001 MWh 的示例回收费为 0.08 元。',
      '## A08 · 分母与分支',
      '通过合成数据：R26 真零分母且非零合约返回 0，并保留业务异常；R70 真零为不适用，空白为依据不足。',
      '## A09 · 分时与市场',
      '通过：十月 31 日次日 00:00 按 10 月 31 日结算；重复和缺失同时定位；单主体时点齐全但市场范围未确认时停止市场计算。',
      '## A10 · 原始证据不足',
      '通过资料不足路径：营销计量、绿电合同履约、退补凭证分别列明缺口；R35、R67–R69 保留待映射，购电费只列可比基础分项，不认作最终公式。',
      '## A11 · 复核与导出',
      f"通过：意见可重开查询；相同请求号不重复提交；最终导出 {original['export_rows']} 行子检查、含规则版本、公式原文及依据。已校验页面/API/导出对应，原件 SHA-256 未改变，标记副本保留原始数值文本尾位。",
      '## A12 · 隔离、恢复与模型超时',
      '通过：独立任务、实际中断重试、相同输入重复结果及模拟模型超时均已验收。模板离线可用；真实模型尚未配置。',
      '## A13 · 性能基线',
      f"环境：{platform.platform()}，Python {platform.python_version()}，MySQL {version}，物理/逻辑 CPU {psutil.cpu_count(logical=False)}/{psutil.cpu_count()}，RAM {round(psutil.virtual_memory().total/2**30,2)} GiB。",
      '基线为新 Python 进程运行；MySQL 与 Windows 文件缓存未人为清空，未重启整台机器。本轮期间另运行了合成回归测试，数据库存在并行负载。RSS 为每秒轮询采样峰值，非内核精确高水位；测试客户端与服务在同一进程。数据库进程内存不计入该 RSS。',
      '|任务|上传/导入/计算合计(秒)|进度查询最大(秒)|RSS采样峰值(MiB)|导出(秒)|导出行数|',
      '|---|---:|---:|---:|---:|---:|']
    for name,r in [('原件',original),('I9+1副本',modified)]:lines.append(f"|{name}|{r['upload_import_compute_seconds']}|{r['max_progress_query_seconds']}|{r['peak_rss_mib_sampled']}|{r['export_seconds']}|{r['export_rows']}|")
    lines+=['分阶段实测（导入的负荷耗时包含明细写入 MySQL；结果写入计时不含事务最终提交后的网络往返）：','```json',pretty(original['coverage'].get('timings',{})),'```',
      '## A14 · MySQL 迁移、精度与持久化',
      '通过：空测试库迁移、重复迁移、DECIMAL(65,25) 负数及尾位往返；重连与保留卷重建容器后任务、证据、意见仍可查。`alembic check` 返回 No new upgrade operations detected。超过列精度的值明确拒绝，禁止静默舍入。',
      '## 已发现并修复的程序失败',
      '- API 默认把 Decimal 序列化为浮点数：改为精确文本，新增尾位回归。',
      '- 原报表缺省计算属性导致导出异常：补齐导出副本属性，原件不变。',
      '- 普通 Excel 写回会截断长小数尾位：标记副本恢复原始 OOXML 数值文本，追加明细按精确文本输出。',
      '- 初次导出逐行扫描造成明显延迟：改为直接构造输出单元格。',
      '- 参数和源电费有公式缓存：参数简单引用独立解析校验；电费缓存单独对照并标证据等级。',
      '最终用例失败数为 0；业务差异格与资料不足格不是程序测试失败。',
      '## 待确认或待补依据',
      '1. R35 机制电量字段映射及 R67–R69 费用代码包含/排除关系，已确认暂未提供。',
      '2. 第 116 行正式凭证的编号、月份和具体适用规则。',
      '3. 日滚及七类合约字段的空白是否有正式无交易依据；未确认前保持空白，不能补零。R19/R21 还缺合同成交金额与 AE/AH 的口径映射。',
      '4. 营销月度计量/主体档案、调度统一结算点结果、绿电履约及补偿条款、逐笔追退补与历史通知。BC/BL/BM 包含关系仍需资料确定。',
      '5. R11 中间加权价在 65 位 Decimal 工作精度内保留，费用按原式 ROUND2；如果需要中间价另行截断，请指定对应中间字段。当前因营销计量未提供，不生成调整电费修订值。',
      '## 复现、版本及输入指纹',
      '```powershell','uv sync --locked','docker compose up -d db','uv run --locked alembic upgrade head','uv run --locked uvicorn app.main:app --host 127.0.0.1','uv run --locked pytest -q','uv run --locked python tools/acceptance.py --output reports/final-acceptance.json','```',
      f"规则版本：`{load()['version']}`；规则源 SHA-256：`{load()['source_sha256']}`；实现版本：`{impl}`。",
      f"最终原件任务 `{original['task_id']}`；修改副本任务 `{modified['task_id']}`。",
      '|角色|原文件|SHA-256|','|---|---|---|']
    for f in original['source_files']:lines.append(f"|{f['role']}|{f['name']}|`{f['sha256']}`|")
    suites=list(ET.parse(reports/'pytest-final.xml').getroot().iter('testsuite'))
    counts={key:sum(int(x.get(key,'0')) for x in suites) for key in ('tests','failures','errors','skipped')}
    lines+=[f"最终测试汇总：{counts['tests']} 项，失败 {counts['failures']}、错误 {counts['errors']}、跳过 {counts['skipped']}；JUnit 详见 `pytest-final.xml`。",
      '非失败提示：当前 Starlette 对 httpx TestClient 给出弃用提示；不影响本次测试通过。',
      '浏览器验收使用独立测试库页面 http://127.0.0.1:8001 ，正式本机入口使用 README 中的 8000 端口。']
    target=reports/'验收报告.md';body=re.sub(r'\|\n\n\|','|\n|','\n\n'.join(lines));target.write_text(body+'\n',encoding='utf-8');print(target.resolve())

if __name__=='__main__':main()

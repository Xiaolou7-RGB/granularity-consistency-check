# tools

辅助脚本。业务代码在 `app/`，这里的脚本不参与服务运行，只用于生成规则资料、跑真实数据验收和本地演示。全部从项目根目录执行。

## 规则与文档生成

改过 `app/rules/spec_v2.py` 或字段说明后需要重跑。

| 脚本 | 用途 |
|---|---|
| `build_spec_catalog.py` | 由 `app/rules/spec_v2.py` 重建 `app/rules/catalog.json`（72 个字段名和列字母是报表表头，不随文本替换变化） |
| `build_field_guide.py` | 生成《颗粒度表 72 字段计算说明》docx 与速查表 xlsx，文案数据在 `field_guide_data.py` |
| `build_algorithm_reference.py` | 把规则工作簿 D 列读成前端使用的算法参考 JSON |
| `build_handover.py` | 打离线 Windows/Docker 交接包，剔除个人运行时文件 |
| `inspect_inputs.py` | 只读查看两份 Excel 的结构，不计算、不改文件 |

## 真实数据验收

`accept_settlements.py`、`acceptance.py`、`acceptance_legacy.py` 与两个 `serve_*` 只连独立测试库（`TEST_DATABASE_URL`），不碰业务库。

| 脚本 | 用途 |
|---|---|
| `accept_settlements.py` | 两表逐项对照与仅负荷生成验收，可选 `--reference-dir` 指向改动前的 `v2.py`/`importer_v2.py` 副本 |
| `acceptance.py`、`acceptance_legacy.py` | 新 / 旧五步流程的 HTTP + MySQL 全流程验收 |
| `verify_delivery.py` | 与源机器逐项比对业务结果，不写库 |
| `verify_audit.py` | 对账 8 条公式异议，重扫约 17 万行负荷并对照已落库结果 |
| `verify_browser_v2.py`、`verify_versions_v2.py`、`verify_deepseek_service.py`、`persistence_check.py` | 浏览器、规则版本、DeepSeek 连通、持久化各自的小检查 |
| `write_report.py`、`write_report_legacy.py` | 由实测输出生成验收报告，不虚构数据 |
| `app_processes.py` | 只列本工作区的服务进程 |

## 本地起服务 / 跑任务

| 脚本 | 用途 |
|---|---|
| `serve_settlements.py`、`serve_acceptance.py` | 用独立测试库起五步页面做本地验收 |
| `run_task.py` | 不经 HTTP，用同一套服务建并计算两表任务 |
| `configure_deepseek.py` | 查看/配置 DeepSeek，不打印密钥 |

## 优化 7 基准套件

对应《优化 7》，需要独立的 `opt7-mysql` 实例。

| 脚本 | 用途 |
|---|---|
| `opt7.py` | 两轮基准采集 |
| `opt7_compare.py` | 逐项比对完整有序事实与导出 XLSX |
| `opt7_metrics.py` | 打印可复现的耗时样本（P95 用 20 次热读的最近秩） |
| `opt7_ui.py` | 对隔离实例做无头 Edge 截图 |
| `opt7_done.py` | 验证已有审批的完成态夹具 |

## _scratch/

一次性核对脚本，本机保留、不入库（`.gitignore`）。多为打印表头、打印规格书行、探测文件名编码的小脚本，其中 `_real_v2.py` 已被 `opt7.py` 与 `accept_settlements.py` 取代，`_smoke_v2.py` 已被 `tests/` 取代。需要长期保留的逻辑请提到上面的正式脚本里。

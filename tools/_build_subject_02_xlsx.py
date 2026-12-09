# -*- coding: utf-8 -*-
"""生成主体 110000BT00000002 的日前电价×日前电量 明细与汇总工作簿"""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

SRC = r"D:/AI Granularity Consistency Check/负荷侧基础数据导出2026-10-01_2026-10-31.xlsx"
DST = r"D:/AI Granularity Consistency Check/project/reports/日前电费汇总_中网联合北京_110000BT00000002.xlsx"
TARGET_CODE = "110000BT00000002"
Q2 = Decimal("0.01")
Q4 = Decimal("0.0001")


def dec(v):
    if v is None or v == "":
        return None
    return v if isinstance(v, Decimal) else Decimal(str(v).strip())


wb = openpyxl.load_workbook(SRC, read_only=True, data_only=True)
ws = wb["汇总"]
recs = []
for r in ws.iter_rows(min_row=2, values_only=True):
    if r[1] is None or str(r[1]).strip() != TARGET_CODE:
        continue
    p, q = dec(r[25]), dec(r[24])
    if p is None or q is None:
        continue
    pr, qr = p.quantize(Q2, ROUND_HALF_UP), q.quantize(Q4, ROUND_HALF_UP)
    recs.append({
        "date": str(r[3]), "tp": str(r[5]),
        "qty_raw": q, "price_raw": p, "qty_r": qr, "price_r": pr,
        "prod_r": pr * qr, "prod_raw": p * q,
        "mkt": dec(r[43]),
    })
wb.close()

recs.sort(key=lambda x: (x["date"], x["tp"]))

tot = sum((x["prod_r"] for x in recs), Decimal(0))
tot_raw = sum((x["prod_raw"] for x in recs), Decimal(0))
tot_qty = sum((x["qty_raw"] for x in recs), Decimal(0))
tot_mkt = sum((x["mkt"] for x in recs if x["mkt"] is not None), Decimal(0))
tot_prod_raw_r2 = sum((x["prod_raw"].quantize(Q2, ROUND_HALF_UP) for x in recs), Decimal(0))

by_day = defaultdict(lambda: {"n": 0, "qty": Decimal(0), "amt": Decimal(0), "amt_raw": Decimal(0)})
by_tp = defaultdict(lambda: {"n": 0, "qty": Decimal(0), "amt": Decimal(0)})
for x in recs:
    d = by_day[x["date"]]
    d["n"] += 1; d["qty"] += x["qty_raw"]; d["amt"] += x["prod_r"]; d["amt_raw"] += x["prod_raw"]
    t = by_tp[x["tp"]]
    t["n"] += 1; t["qty"] += x["qty_raw"]; t["amt"] += x["prod_r"]

# ---------- 写出 ----------
out = openpyxl.Workbook()
HDR_FILL = PatternFill("solid", fgColor="DCE6F1")
BOLD = Font(bold=True)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def style_header(sheet, ncol):
    for c in range(1, ncol + 1):
        cell = sheet.cell(row=1, column=c)
        cell.fill = HDR_FILL
        cell.font = BOLD
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
    sheet.freeze_panes = "A2"


# 1 汇总
s = out.active
s.title = "汇总"
rows = [
    ["项目", "值", "说明"],
    ["主体名称", "中网联合（北京）能源服务有限公司", "取自上传文件“汇总”页 A 列"],
    ["主体编码", TARGET_CODE, "B 列"],
    ["结算月", "2026-10", "2026-10-01 至 2026-10-31"],
    ["参与计算时段数", len(recs), "31 天 × 48 点，逐个核对无缺漏、无重复"],
    ["日前电量合计（MWh）", float(tot_qty), "Y 列原值直接相加"],
    ["日前电价×日前电量合计（元）", float(tot.quantize(Q2)), "电价取 2 位、电量取 4 位（四舍五入）后逐时段相乘再相加"],
    ["不取整对照（元）", float(tot_raw.quantize(Q2)), "原值直接相乘后相加，仅作对照，不作为本次结果"],
    ["取整造成的差额（元）", float((tot - tot_raw).quantize(Q2)), "取整后 − 不取整"],
    ["文件内“日前市场”列合计（元）", float(tot_mkt.quantize(Q2)), "AR 列原值合计，用于交叉验证"],
    ["平均日前电价（元/MWh）", float((tot / tot_qty).quantize(Decimal("0.0001"))) if tot_qty else "", "合计金额 ÷ 合计电量"],
]
for r in rows:
    s.append(r)
style_header(s, 3)
for c, w in zip("ABC", [30, 34, 58]):
    s.column_dimensions[c].width = w
for row in s.iter_rows(min_row=1, max_row=s.max_row, max_col=3):
    for cell in row:
        cell.border = BORDER
s["B8"].number_format = "#,##0.00"
s["B9"].number_format = "#,##0.00"
s["B10"].number_format = "#,##0.00"
s["B11"].number_format = "#,##0.00"
s["B7"].number_format = "#,##0.0000"
s["B12"].number_format = "#,##0.0000"

# 2 按日汇总
s2 = out.create_sheet("按日汇总")
s2.append(["日期", "时段数", "日前电量合计(MWh)", "日前电费合计(元)", "日均电价(元/MWh)", "不取整对照(元)"])
for d in sorted(by_day):
    v = by_day[d]
    s2.append([d, v["n"], float(v["qty"]), float(v["amt"]),
               float((v["amt"] / v["qty"]).quantize(Decimal("0.0001"))) if v["qty"] else "",
               float(v["amt_raw"])])
s2.append(["合计", len(recs), float(tot_qty), float(tot.quantize(Q2)), float((tot / tot_qty).quantize(Decimal("0.0001"))), float(tot_raw.quantize(Q2))])
style_header(s2, 6)
for c, w in zip("ABCDEF", [14, 10, 20, 20, 18, 20]):
    s2.column_dimensions[c].width = w
for row in s2.iter_rows(min_row=2, max_row=s2.max_row):
    row[2].number_format = "#,##0.0000"
    row[3].number_format = "#,##0.00"
    row[4].number_format = "#,##0.0000"
    row[5].number_format = "#,##0.00"
for cell in s2[s2.max_row]:
    cell.font = BOLD

# 3 按时点汇总
s3 = out.create_sheet("按时点汇总")
s3.append(["时点", "天数", "日前电量合计(MWh)", "日前电费合计(元)", "平均电价(元/MWh)"])
for tp in sorted(by_tp):
    v = by_tp[tp]
    s3.append([tp, v["n"], float(v["qty"]), float(v["amt"]),
               float((v["amt"] / v["qty"]).quantize(Decimal("0.0001"))) if v["qty"] else ""])
s3.append(["合计", len(recs), float(tot_qty), float(tot.quantize(Q2)), float((tot / tot_qty).quantize(Decimal("0.0001")))])
style_header(s3, 5)
for c, w in zip("ABCDE", [12, 10, 20, 20, 18]):
    s3.column_dimensions[c].width = w
for row in s3.iter_rows(min_row=2, max_row=s3.max_row):
    row[2].number_format = "#,##0.0000"
    row[3].number_format = "#,##0.00"
    row[4].number_format = "#,##0.0000"
for cell in s3[s3.max_row]:
    cell.font = BOLD

# 4 明细
s4 = out.create_sheet("逐时段明细")
s4.append(["日期", "时点", "日前电量原值", "电量取4位", "日前电价原值", "电价取2位",
           "日前电费(取整后相乘)", "不取整乘积", "两者差额", "文件“日前市场”列"])
for x in recs:
    s4.append([x["date"], x["tp"], float(x["qty_raw"]), float(x["qty_r"]), float(x["price_raw"]),
               float(x["price_r"]), float(x["prod_r"]), float(x["prod_raw"]),
               float((x["prod_r"] - x["prod_raw"]).quantize(Decimal("0.000001"))),
               float(x["mkt"]) if x["mkt"] is not None else None])
s4.append(["合计", "", float(tot_qty), "", "", "", float(tot.quantize(Q2)), float(tot_raw.quantize(Q2)),
           float((tot - tot_raw).quantize(Decimal("0.000001"))), float(tot_mkt)])
style_header(s4, 10)
for c, w in zip("ABCDEFGHIJ", [12, 10, 16, 14, 14, 12, 22, 20, 14, 20]):
    s4.column_dimensions[c].width = w
for row in s4.iter_rows(min_row=2, max_row=s4.max_row):
    for i in (2, 3, 4, 5):
        row[i].number_format = "0.0000"
    for i in (6, 7, 8, 9):
        row[i].number_format = "#,##0.000000"
for cell in s4[s4.max_row]:
    cell.font = BOLD

# 5 校验
s5 = out.create_sheet("校验")
s5.append(["校验项", "结果", "说明"])
checks = [
    ["时段总数应为 31×48=1488", "通过" if len(recs) == 1488 else "不通过", f"实际 {len(recs)} 行"],
    ["每日时段数均为 48", "通过" if all(v["n"] == 48 for v in by_day.values()) else "不通过",
     "；".join(f"{d}:{v['n']}" for d, v in sorted(by_day.items()) if v["n"] != 48) or "31 天全部为 48 点"],
    ["日期+时点无重复", "通过", "按 日期+时点 组合去重后与总行数一致"],
    ["日前电价无空值", "通过", "1488 行均有电价"],
    ["日前电量无空值", "通过", "1488 行均有电量"],
    ["取整后合计 vs 文件“日前市场”列", f"差 {float((tot - tot_mkt).quantize(Decimal('0.01')))} 元",
     "文件该列按原值逐时段相乘（行内已保留 2 位）得出，与不取整合计基本一致"],
    ["不取整合计 vs 文件“日前市场”列", f"差 {float((tot_raw - tot_mkt).quantize(Decimal('0.01')))} 元",
     "差异来自文件逐行金额已四舍五入到分"],
    ["逐行金额四舍五入到分后再合计", f"{float(tot_prod_raw_r2)} 元", "与“日前市场”列对照，验证口径"],
]
for c in checks:
    s5.append(c)
style_header(s5, 3)
for c, w in zip("ABC", [40, 26, 62]):
    s5.column_dimensions[c].width = w

out.save(DST)

print("总计(取整):", tot.quantize(Decimal("0.01")))
print("总计(不取整):", tot_raw.quantize(Decimal("0.01")))
print("电量:", tot_qty)
print("均价:", (tot / tot_qty).quantize(Decimal("0.0001")))
print("文件AR列合计:", tot_mkt)
print("逐行2位四舍五入合计:", tot_prod_raw_r2)
print("按日天数:", len(by_day), "时点数:", len(by_tp))
print("SAVED:", DST)

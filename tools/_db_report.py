# -*- coding: utf-8 -*-
import os, json, re
import pymysql

env = {}
for line in open(r"D:\AI Granularity Consistency Check\project\.env", encoding="utf-8"):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        env[k] = v.strip().strip("'").strip('"')

url = env["DATABASE_URL"]
m = re.match(r"mysql\+pymysql://([^:]+):([^@]+)@([^:]+):(\d+)/([^?]+)", url)
user, pw, host, port, db = m.groups()

conn = pymysql.connect(host=host, port=int(port), user=user, password=pw, database=db,
                       charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor)
cur = conn.cursor()

cur.execute("SELECT id, month, adjustment_version, phase, rule_version, implementation_version, error, created_at FROM tasks ORDER BY created_at")
tasks = cur.fetchall()
print("=== tasks:", len(tasks))
for t in tasks:
    print(t["id"][:8], t["month"], "|adj:", repr(t["adjustment_version"]), "|", t["phase"],
          "|rule:", (t["rule_version"] or "")[:20], "|impl:", t["implementation_version"], "|err:", t["error"])

print("\n=== per task counts")
for t in tasks:
    tid = t["id"]
    out = [tid[:8]]
    for tbl in ("source_files", "subjects", "intervals", "results", "reviews"):
        cur.execute(f"SELECT COUNT(*) c FROM {tbl} WHERE task_id=%s", (tid,))
        out.append(f"{tbl}={cur.fetchone()['c']}")
    print("  ".join(out))

print("\n=== source_files")
cur.execute("SELECT task_id, role, name, sha256, path FROM source_files ORDER BY task_id, role")
for r in cur.fetchall():
    print(r["task_id"][:8], r["role"], "|", r["name"], "|", r["sha256"][:12], "|", r["path"])

print("\n=== results by status")
cur.execute("SELECT status, COUNT(*) c FROM results GROUP BY status ORDER BY c DESC")
for r in cur.fetchall():
    print(" ", r["status"], r["c"])

print("\n=== results by check_type (top10)")
cur.execute("SELECT check_type, COUNT(*) c FROM results GROUP BY check_type ORDER BY c DESC LIMIT 10")
for r in cur.fetchall():
    print(" ", r["check_type"], r["c"])

print("\n=== reviews")
cur.execute("SELECT id, task_id, result_id, decision, comment, voucher, created_at FROM reviews ORDER BY id")
for r in cur.fetchall():
    v = r["voucher"]
    print(" ", r["id"], r["task_id"][:8], "res", r["result_id"], r["decision"], "|", repr(r["comment"])[:40], "|voucher:", (json.dumps(v, ensure_ascii=False)[:120] if v else None))

print("\n=== 样本 subject.cells keys")
cur.execute("SELECT task_id, sheet, `row`, code, name, cells FROM subjects LIMIT 2")
for r in cur.fetchall():
    print(" ", r["task_id"][:8], r["sheet"], r["row"], r["code"], r["name"])
    c = r["cells"]
    print("    cells type:", type(c).__name__, "keys:", list(c.keys())[:15] if isinstance(c, dict) else None)
    print("    sample:", json.dumps(c, ensure_ascii=False)[:300] if c else None)

print("\n=== 样本 interval.cells keys")
cur.execute("SELECT task_id, role, sheet, `row`, code, settlement_day, slot, q_da, q_rt, p_da, p_rt, cells FROM intervals LIMIT 2")
for r in cur.fetchall():
    print(" ", r["task_id"][:8], r["role"], r["sheet"], r["row"], r["code"], r["settlement_day"], r["slot"],
          "q_da", r["q_da"], "p_da", r["p_da"])
    print("    cells:", json.dumps(r["cells"], ensure_ascii=False)[:300] if r["cells"] else None)

print("\n=== 样本 result 全字段")
cur.execute("SELECT * FROM results ORDER BY id LIMIT 1")
r = cur.fetchone()
for k, v in r.items():
    s = str(v)
    print("  ", k, "=", s[:200])

print("\n=== task.progress / coverage keys")
cur.execute("SELECT id, progress, coverage FROM tasks ORDER BY created_at DESC LIMIT 1")
t = cur.fetchone()
print("  progress keys:", list((t["progress"] or {}).keys()))
print("  coverage keys:", list((t["coverage"] or {}).keys()))
print("  coverage sample:", json.dumps(t["coverage"], ensure_ascii=False)[:500])

conn.close()

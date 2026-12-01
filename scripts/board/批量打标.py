# -*- coding: utf-8 -*-
"""给看板 475 条任务打 阶段/领域/类型 标签。用 号表.json 的 键→号 映射。"""
import json, sys, urllib.request, urllib.error
from pathlib import Path
sys.path.insert(0, ".migration")
from 分类规则 import 阶段, 领域, 类型

URL = "https://www.cn-language.com/board"
TOKEN = "472ca438780c32922053ab9543ba74689e2c8c989ec32b66"

def api(method, path, body=None):
    data = json.dumps(body, ensure_ascii=False).encode() if body else None
    req = urllib.request.Request(URL + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + TOKEN)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"HTTP {e.code}: {e.read().decode()[:200]}")

号表 = json.loads(Path(".migration/号表.json").read_text(encoding="utf-8"))
编排 = json.loads(Path(".migration/任务编排-规范.json").read_text(encoding="utf-8"))
信息 = {t["键"]: t["标题"] for t in 编排["任务们"]}

ok, fail = 0, []
for 键, 号 in sorted(号表.items(), key=lambda kv: kv[1]):
    标题 = 信息.get(键)
    if not 标题:
        fail.append((键, "无标题")); continue
    try:
        ph = 阶段(键, 标题); dm = 领域(键, 标题); tp = 类型(键, 标题)
    except ValueError as e:
        fail.append((键, str(e))); continue
    try:
        api("POST", "/api/task_update", {"号": 号, "阶段": ph, "领域": dm, "类型": tp})
        ok += 1
        if ok % 50 == 0: print(f"  ... 已打 {ok} 条")
    except SystemExit as e:
        fail.append((键, str(e)))

print(f"\n✅ 打标成功 {ok} 条")
if fail:
    print(f"❌ 失败 {len(fail)} 条：")
    for f in fail[:10]: print("  ", f)

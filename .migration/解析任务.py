# -*- coding: utf-8 -*-
"""从 13/14/15/24 抽取全部任务。按表头列名定位，不靠固定列位。只读源文档。"""
import io, json, re, sys
from pathlib import Path

SRC = Path("规范")
PREFIXES = ("SPEC","FE","BR","BE","ASM","LNK","RT","PLT","STD","OS",
            "TOOL","QA","DOC","BOOT","PERF","OPT","ISA")
ID_RE = re.compile(r"^(%s)-\d+[A-Z]?$" % "|".join(PREFIXES))
VALID = {"已立案","阻塞","实现中","已实现","已验收","已搁置","已取消"}
PRIOS = {"P0","P1","P2","—"}

def split_row(row):
    return [c.strip() for c in row.strip().strip("|").split("|")]

def parse_tables(path):
    out = []
    lines = io.open(path, encoding="utf-8").read().split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and "编号" in line:
            header = split_row(line)
            # 定位列索引
            def col(name, default=None):
                for k, h in enumerate(header):
                    if name in h: return k
                return default
            ci_id  = col("编号", 0)
            ci_ttl = col("任务", 1)
            ci_dep = col("依赖")
            ci_pri = col("优先级")
            ci_st  = col("状态")
            ci_goal= col("目标")          # 14 章特有
            j = i + 2
            while j < len(lines):
                row = lines[j].strip()
                if not row.startswith("|"): break
                cells = split_row(row)
                if len(cells) <= ci_id: j += 1; continue
                tid = cells[ci_id]
                if not ID_RE.match(tid): j += 1; continue
                def g(k):
                    return cells[k] if (k is not None and k < len(cells)) else ""
                prio = g(ci_pri).strip()
                if prio not in PRIOS:
                    prio = "P1"      # 兜底前先记录
                state = g(ci_st).strip().rstrip("。.")
                if state not in VALID:
                    state = "已立案"
                note = []
                goal = g(ci_goal).strip()
                if goal and goal not in ("—","-"):
                    note.append(f"目标：{goal}")
                deps = [d.strip() for d in re.split(r"[,、/]", g(ci_dep))
                        if d.strip() and d.strip() not in ("—","-","")]
                out.append({
                    "键": tid, "标题": f"{tid} {g(ci_ttl)}",
                    "优先级": prio, "状态": state, "依赖": deps,
                    "备注": "\n".join(note),
                    "来源": str(path),
                })
                j += 1
            i = j
        else:
            i += 1
    return out

def parse_isa(path):
    """24 章的 '### ISA-xxx：标题' 形式"""
    out, cur = [], None
    for ln in io.open(path, encoding="utf-8").read().split("\n"):
        m = re.match(r"^###\s+(ISA-\d+)\s*[：:]\s*(.+)$", ln.strip())
        if m:
            if cur: out.append(cur)
            cur = {"键": m.group(1), "标题": f"{m.group(1)} {m.group(2)}",
                   "优先级": "P0", "状态": "已立案", "依赖": [],
                   "备注": "", "来源": str(path)}
            continue
        if cur is not None and ln.strip().startswith("-"):
            s = ln.strip()
            if s.startswith("- 状态："):
                st = s.split("：",1)[1].strip().rstrip("。.")
                cur["状态"] = st if st in VALID else "已立案"
            else:
                cur["备注"] += s + "\n"
    if cur: out.append(cur)
    return out

def main():
    tasks = {}
    for name, fn in (("15-总任务立案.md", parse_tables),
                     ("14-优化流水线任务立案.md", parse_tables),
                     ("24-全ISA中文命名任务册.md", parse_isa)):
        p = SRC / name
        if not p.exists():
            print(f"跳过（不存在）: {name}", file=sys.stderr); continue
        got = fn(p)
        print(f"{name}: {len(got)} 条")
        for t in got:
            tasks.setdefault(t["键"], t)
    # 13 章引用但未登记的编号
    s13 = (SRC/"13-待定问题.md")
    if s13.exists():
        ids13 = set(re.findall(r"\b((?:%s)-\d+[A-Z]?)\b" % "|".join(PREFIXES),
                               io.open(s13, encoding="utf-8").read()))
        for m in sorted(ids13 - set(tasks)):
            tasks[m] = {"键": m, "标题": f"{m}（仅在 13 章登记）",
                        "优先级": "P1", "状态": "已立案", "依赖": [],
                        "备注": "来源：规范/13-待定问题.md（无独立任务行）",
                        "来源": "规范/13-待定问题.md"}
    def key(k):
        m = re.match(r"([A-Z]+)-(\d+)([A-Z]?)", k)
        return (m.group(1), int(m.group(2)), m.group(3))
    ordered = sorted(tasks.values(), key=lambda t: key(t["键"]))
    print(f"合计: {len(ordered)}")
    from collections import Counter
    print("优先级:", dict(Counter(t["优先级"] for t in ordered)))
    print("状态:", dict(Counter(t["状态"] for t in ordered)))
    out = {"版本":"v1","说明":"CN 语言规范任务完整编排（任务号由服务器发号）","任务们":ordered}
    Path(".migration/任务编排-规范.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

main()

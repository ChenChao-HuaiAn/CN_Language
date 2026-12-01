# -*- coding: utf-8 -*-
"""修正 [旧号 §x](新文件.md) 里标签的章号 —— 按链接目标文件反推真章号。"""
import io, re
from pathlib import Path

SRC = Path("规范")
# 新文件名 → 新章号
NEW_NUM = {}
for f in SRC.glob("[0-9][0-9]-*.md"):
    NEW_NUM[f.name] = f.name[:2]

pat = re.compile(r"\[(\d{2})(\s*§[^\]]*)\]\(([0-9]{2}-[^)]+\.md)\)")
fixed = 0
for f in sorted(SRC.glob("*.md")):
    t = io.open(f, encoding="utf-8").read()
    def repl(m):
        global fixed
        label_num, label_sec, target = m.group(1), m.group(2), m.group(3)
        true_num = NEW_NUM.get(target)
        if true_num and true_num != label_num:
            fixed += 1
            return f"[{true_num}{label_sec}]({target})"
        return m.group(0)
    nt = pat.sub(repl, t)
    if nt != t:
        io.open(f, "w", encoding="utf-8").write(nt)
        print(f"改: {f.name}")
print(f"\n修正标签章号 {fixed} 处")

# 检查剩余不一致
print("\n=== 复查：标签号 != 链接目标号 ===")
left = 0
for f in sorted(SRC.glob("*.md")):
    for m in pat.finditer(io.open(f, encoding="utf-8").read()):
        if m.group(1) != m.group(3)[:2]:
            left += 1
            if left <= 10: print(f"  {f.name}: {m.group(0)[:80]}")
print(f"剩余不一致: {left}")

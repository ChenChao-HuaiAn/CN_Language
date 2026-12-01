# -*- coding: utf-8 -*-
"""修复规范目录内全部交叉引用（文件链接 + §编号）。先备份，再替换，最后校验。"""
import io, re, shutil
from pathlib import Path

SRC = Path("规范")
BAK = Path(".migration/重编前备份")
if BAK.exists(): shutil.rmtree(BAK)
shutil.copytree(SRC, BAK)
print(f"已备份到 {BAK}")

# 旧文件基名 → 新文件基名
FILE_MAP = {
 "00-总则":"01-总则","01-词法":"02-词法","02-类型系统":"03-类型系统",
 "03-变量与借用":"04-变量与借用","04-表达式与语句":"05-表达式与语句",
 "05-函数与泛型":"06-函数与泛型","06-结构体与枚举":"07-结构体与枚举",
 "07-错误处理":"08-错误处理","08-模块与包":"09-模块与包","09-并发":"10-并发",
 "10-FFI与平台":"11-FFI与平台","11-库分层与标准库":"12-库分层与标准库",
 "12-编译器架构":"13-编译器架构","16-ABI与调用约定":"14-ABI与调用约定",
 "17-构建系统与包管理":"15-构建系统与包管理","18-析构与资源管理":"16-析构与资源管理",
 "19-闭包与迭代器":"17-闭包与迭代器","20-格式化与输出":"18-格式化与输出",
 "21-预导入":"19-预导入","22-标准库API风格":"20-标准库API风格",
 "23-CN汇编语法":"21-CN汇编语法","26-内存分配与分配器":"22-内存分配与分配器",
}
# 旧章号 → 新章号（用于 §x 引用与行文「见 02 §3」）
NUM_MAP = {
 "00":"01","01":"02","02":"03","03":"04","04":"05","05":"06","06":"07",
 "07":"08","08":"09","09":"10","10":"11","11":"12","12":"13","16":"14",
 "17":"15","18":"16","19":"17","20":"18","21":"19","22":"20","23":"21","26":"22",
}
# 被删章号：引用它们的地方要处理（这些章已移出规范）
DELETED = {"13","14","15","24","25"}

stats = {"file_link":0,"sec_ref":0,"deleted_ref":0}
deleted_hits = []

def fix_file_links(text):
    """[xx-名字](xx-名字.md) → 新链接"""
    def repl(m):
        label, target = m.group(1), m.group(2)
        t = target[:-3] if target.endswith(".md") else target
        if t in FILE_MAP:
            stats["file_link"] += 1
            new = FILE_MAP[t]
            # label 里的旧编号也换
            newlabel = label
            for old, newn in NUM_MAP.items():
                if label.startswith(old + "-") or label.startswith(old + " "):
                    newlabel = newn + label[len(old):]
                    break
            return f"[{newlabel}]({new}.md)"
        return m.group(0)
    return re.sub(r"\[([^\]]+)\]\(([0-9A-Za-z\u4e00-\u9fa5\-]+\.md)\)", repl, text)

def fix_sec_refs(text):
    """`02 §3` / 03 §1.2 / [05 §6.2.2] 等 → 新章号。只改「两位数字 + 空格 + §」形式。"""
    def repl(m):
        old = m.group(1)
        if old in NUM_MAP:
            stats["sec_ref"] += 1
            return NUM_MAP[old] + m.group(2)
        if old in DELETED:
            stats["deleted_ref"] += 1
            deleted_hits.append(m.group(0))
        return m.group(0)
    # 形如 02 §3、16 §3.4、`09 §2`
    return re.sub(r"\b(\d{2})(\s*§)", repl, text)

def fix_bare_chapter_refs(text):
    """形如「见 03-变量与借用」「[03-变量与借用 §6.1]」的旧基名（已由 file_link 处理 md 链接）"""
    for old in sorted(FILE_MAP, key=len, reverse=True):
        new = FILE_MAP[old]
        text = text.replace(old + " ", new + " ")
    return text

for f in sorted(SRC.glob("*.md")):
    orig = io.open(f, encoding="utf-8").read()
    t = fix_file_links(orig)
    t = fix_sec_refs(t)
    t = fix_bare_chapter_refs(t)
    if t != orig:
        io.open(f, "w", encoding="utf-8").write(t)
        print(f"改: {f.name}")

print(f"\n统计: 文件链接 {stats['file_link']} 处，§引用 {stats['sec_ref']} 处")
print(f"指向已删除章的引用 {stats['deleted_ref']} 处")
if deleted_hits:
    from collections import Counter
    print("样本:", Counter(deleted_hits).most_common(12))

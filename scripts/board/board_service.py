#!/usr/bin/env python3
"""CN Language · 编译器任务看板服务（只读网页 + Bearer 写通道）。

设计约定（用户 2026-11-06 裁决；2026-11-21 新项目重置）：
- 网页只读：登录后只能 GET；所有 POST 只接受 Bearer 令牌（AI/CLI）。
- 写操作由 AI 在任务节点调用 CLI：立案/领取/挂起/收工/裁决备案/删除。
- 任务号纯数字，服务端自增，从 1 开始，只增不减；删除为软删除（保留审计）。
- 完成超过 30 天的任务归入归档视图，默认不在列表/看板显示。
- 五项：任务、裁决、交接、教训、覆盖；不含意图/在飞/CI/发号台账。

部署：systemd `cn-board`，环境变量 CN_BOARD_PORT / CN_BOARD_TOKEN /
CN_BOARD_DB / CN_WEB_USER / CN_WEB_PASS。凭据不入 git。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# ---------- 可调常量 ----------
PORT = int(os.environ.get("CN_BOARD_PORT", "8301"))
DB_PATH = os.environ.get("CN_BOARD_DB", str(Path(__file__).with_name("cn_board.db")))
TOKEN = os.environ.get("CN_BOARD_TOKEN", "")
WEB_USER = os.environ.get("CN_WEB_USER", "")
WEB_PASS = os.environ.get("CN_WEB_PASS", "")
SESSION_SECONDS = 7 * 24 * 3600
COOKIE_NAME = "cn_board_session"
ARCHIVE_DAYS = 30
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
MAX_BODY = 1024 * 1024

STATES = ("⬜", "🏃", "⏸", "⏳", "✅")
PRIORITIES = ("P0", "P1", "P2", "P3")
WRITE_LOCK = threading.Lock()
WWW_DIR = Path(__file__).with_name("board_www")
DB: sqlite3.Connection | None = None

# 任务分支白名单（#184）：只允许 `任务/<号>[-描述]`；描述允许中文，
# 禁止空白与路径分隔符；默认分支一律拒绝。
任务分支正则 = re.compile(r"^任务/\d+(?:-[^\s/\\]+)?$")
默认分支名 = frozenset({"develop", "main", "master", "trunk"})


def 合法任务分支(名: str) -> bool:
    """分支名字段校验：必须匹配任务分支白名单，默认分支一律拒绝。"""
    if 名 in 默认分支名:
        return False
    return 任务分支正则.fullmatch(名) is not None


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def now_ts() -> float:
    return time.time()


def db() -> sqlite3.Connection:
    assert DB is not None
    return DB


def init_db(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS 任务(
          号 INTEGER PRIMARY KEY,
          标题 TEXT NOT NULL,
          状态 TEXT NOT NULL DEFAULT '⬜',
          优先级 TEXT NOT NULL DEFAULT 'P2',
          前置 TEXT NOT NULL DEFAULT '',
          备注 TEXT NOT NULL DEFAULT '',
          分支 TEXT NOT NULL DEFAULT '',
          收口sha TEXT NOT NULL DEFAULT '',
          归属 TEXT NOT NULL DEFAULT '',
          当前动作 TEXT NOT NULL DEFAULT '',
          阻塞原因 TEXT NOT NULL DEFAULT '',
          恢复条件 TEXT NOT NULL DEFAULT '',
          确认意见 TEXT NOT NULL DEFAULT '',
          已删除 INTEGER NOT NULL DEFAULT 0,
          删除原因 TEXT NOT NULL DEFAULT '',
          删除时刻 TEXT NOT NULL DEFAULT '',
          来源 TEXT NOT NULL DEFAULT '',
          阶段 TEXT NOT NULL DEFAULT '',
          领域 TEXT NOT NULL DEFAULT '',
          类型 TEXT NOT NULL DEFAULT '',
          创建时刻 TEXT NOT NULL,
          创建时戳 REAL NOT NULL,
          更新时刻 TEXT NOT NULL,
          更新时戳 REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_任务_状态 ON 任务(状态);
        CREATE INDEX IF NOT EXISTS idx_任务_更新 ON 任务(更新时戳);

        CREATE TABLE IF NOT EXISTS 裁决项(
          号 INTEGER PRIMARY KEY,
          标题 TEXT NOT NULL,
          优先级 TEXT NOT NULL DEFAULT 'P2',
          讲解 TEXT NOT NULL DEFAULT '',
          选项们 TEXT NOT NULL,
          状态 TEXT NOT NULL DEFAULT '待裁决',
          关联任务 INTEGER,
          创建时刻 TEXT NOT NULL,
          创建时戳 REAL NOT NULL,
          更新时刻 TEXT NOT NULL,
          更新时戳 REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS 裁决记录(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          号 INTEGER NOT NULL,
          选项键 TEXT NOT NULL,
          选项描述 TEXT NOT NULL DEFAULT '',
          裁决人 TEXT NOT NULL DEFAULT '',
          意见 TEXT NOT NULL DEFAULT '',
          时刻 TEXT NOT NULL,
          时戳 REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_裁决记录_号 ON 裁决记录(号);

        CREATE TABLE IF NOT EXISTS 交接(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          机器 TEXT NOT NULL DEFAULT '',
          条目 TEXT NOT NULL,
          时刻 TEXT NOT NULL,
          时戳 REAL NOT NULL,
          来源 TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS 教训(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          标题 TEXT NOT NULL UNIQUE,
          正文 TEXT NOT NULL DEFAULT '',
          权重 INTEGER NOT NULL DEFAULT 5,
          标注 TEXT NOT NULL DEFAULT '',
          时刻 TEXT NOT NULL,
          时戳 REAL NOT NULL,
          来源 TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS 覆盖单元(
          单元ID TEXT PRIMARY KEY,
          标题 TEXT NOT NULL DEFAULT '',
          正例 TEXT NOT NULL DEFAULT '',
          边界例 TEXT NOT NULL DEFAULT '',
          负例 TEXT NOT NULL DEFAULT '',
          端到端 TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS 覆盖豁免(
          用例 TEXT PRIMARY KEY,
          理由 TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS 覆盖用例(
          用例名 TEXT PRIMARY KEY,
          文件 TEXT NOT NULL DEFAULT '',
          行号 INTEGER NOT NULL DEFAULT 0,
          源码 TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS 用例号(
          id INTEGER PRIMARY KEY,
          用例名 TEXT NOT NULL,
          类型 TEXT NOT NULL DEFAULT '',
          说明 TEXT NOT NULL DEFAULT '',
          时刻 TEXT NOT NULL,
          时戳 REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS 会话(
          会话id TEXT PRIMARY KEY,
          时戳 REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS 序列(
          名 TEXT PRIMARY KEY,
          值 INTEGER NOT NULL
        );
        """
    )
    cols = {row["name"] for row in con.execute("PRAGMA table_info(任务)")}
    # 旧库迁移：逐列补齐（幂等）。列名/定义为代码常量，不来自外部输入。
    for 列, 定义 in (
        ("确认意见", "TEXT NOT NULL DEFAULT ''"),
        ("已删除", "INTEGER NOT NULL DEFAULT 0"),
        ("删除原因", "TEXT NOT NULL DEFAULT ''"),
        ("删除时刻", "TEXT NOT NULL DEFAULT ''"),
        ("阶段", "TEXT NOT NULL DEFAULT ''"),
        ("领域", "TEXT NOT NULL DEFAULT ''"),
        ("类型", "TEXT NOT NULL DEFAULT ''"),
    ):
        if 列 not in cols:
            con.execute(f"ALTER TABLE 任务 ADD COLUMN {列} {定义}")
    # 新列索引（旧库 ALTER 后补建）
    for 列 in ("阶段", "领域", "类型"):
        con.execute(f"CREATE INDEX IF NOT EXISTS idx_任务_{列} ON 任务({列})")
    con.commit()
    return con


def next_seq(con: sqlite3.Connection, name: str) -> int:
    con.execute("INSERT INTO 序列(名,值) VALUES(?,0) ON CONFLICT(名) DO NOTHING", (name,))
    con.execute("UPDATE 序列 SET 值=值+1 WHERE 名=?", (name,))
    row = con.execute("SELECT 值 FROM 序列 WHERE 名=?", (name,)).fetchone()
    return int(row[0])


# ---------- 任务 ----------

def task_dict(row: sqlite3.Row, cutoff: float) -> dict:
    archived = row["状态"] == "✅" and float(row["更新时戳"]) < cutoff
    return {
        "号": int(row["号"]),
        "标题": row["标题"],
        "状态": row["状态"],
        "优先级": row["优先级"],
        "前置": row["前置"],
        "备注": row["备注"],
        "分支": row["分支"],
        "收口sha": row["收口sha"],
        "归属": row["归属"],
        "当前动作": row["当前动作"],
        "阻塞原因": row["阻塞原因"],
        "恢复条件": row["恢复条件"],
        "确认意见": row["确认意见"],
        "已删除": bool(row["已删除"]),
        "删除原因": row["删除原因"],
        "删除时刻": row["删除时刻"],
        "来源": row["来源"],
        "阶段": row["阶段"] if "阶段" in row.keys() else "",
        "领域": row["领域"] if "领域" in row.keys() else "",
        "类型": row["类型"] if "类型" in row.keys() else "",
        "创建时刻": row["创建时刻"],
        "更新时刻": row["更新时刻"],
        "归档": archived,
    }


def query_tasks(params: dict) -> dict:
    con = db()
    cutoff = now_ts() - ARCHIVE_DAYS * 86400
    status = (params.get("status") or "all").strip()
    priority = (params.get("priority") or "").strip()
    q = (params.get("q") or "").strip()
    阶段 = (params.get("阶段") or "").strip()
    领域 = (params.get("领域") or "").strip()
    类型 = (params.get("类型") or "").strip()
    排序 = (params.get("sort") or "号降").strip()
    include_archived = (params.get("include_archived") or "0") in ("1", "true", "yes")
    include_deleted = (params.get("include_deleted") or "0") in ("1", "true", "yes")
    try:
        page = max(1, int(params.get("page") or 1))
        size = min(MAX_PAGE_SIZE, max(1, int(params.get("page_size") or DEFAULT_PAGE_SIZE)))
    except ValueError:
        raise ApiError(400, "分页参数必须是整数")

    where = ["1=1"] if include_deleted else ["已删除=0"]
    args: list = []
    if status in STATES:
        where.append("状态=?")
        args.append(status)
    elif status not in ("", "all"):
        raise ApiError(400, "未知任务状态")
    if priority:
        if priority not in PRIORITIES:
            raise ApiError(400, "未知优先级")
        where.append("优先级=?")
        args.append(priority)
    if 阶段:
        where.append("阶段=?")
        args.append(阶段)
    if 领域:
        where.append("领域=?")
        args.append(领域)
    if 类型:
        where.append("类型=?")
        args.append(类型)
    if q:
        where.append("(标题 LIKE ? OR 备注 LIKE ? OR 当前动作 LIKE ? OR 阻塞原因 LIKE ?)")
        like = "%" + q + "%"
        args.extend([like, like, like, like])
    if not include_archived:
        where.append("(状态 != '✅' OR 更新时戳 >= ?)")
        args.append(cutoff)
    where_sql = " AND ".join(where)

    total = con.execute(f"SELECT COUNT(*) FROM 任务 WHERE {where_sql}", args).fetchone()[0]
    pages = max(1, (int(total) + size - 1) // size)
    if page > pages:
        page = pages
    # 排序：默认任务号降序（大的在上，新任务永远在最前）
    if 排序 == "状态":
        order_sql = ("CASE 状态 WHEN '🏃' THEN 0 WHEN '⏸' THEN 1 "
                     "WHEN '⏳' THEN 2 WHEN '⬜' THEN 3 ELSE 4 END, 号 DESC")
    elif 排序 == "更新":
        order_sql = "更新时戳 DESC, 号 DESC"
    elif 排序 == "优先级":
        order_sql = "优先级, 号 DESC"
    elif 排序 == "号":
        order_sql = "号"
    else:
        order_sql = "号 DESC"
    rows = con.execute(
        f"""SELECT * FROM 任务 WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?""",
        args + [size, (page - 1) * size],
    ).fetchall()

    # 统计始终排除已删除任务（软删除不计入工作量/归档）。
    count_args: list = []
    count_where = "已删除=0"
    if not include_archived:
        count_where += " AND (状态 != '✅' OR 更新时戳 >= ?)"
        count_args.append(cutoff)
    counts = {s: 0 for s in STATES}
    for row in con.execute(f"SELECT 状态, COUNT(*) AS n FROM 任务 WHERE {count_where} GROUP BY 状态", count_args):
        if row["状态"] in counts:
            counts[row["状态"]] = int(row["n"])
    archived = con.execute(
        "SELECT COUNT(*) FROM 任务 WHERE 已删除=0 AND 状态='✅' AND 更新时戳 < ?", (cutoff,)
    ).fetchone()[0]

    # 分类计数：阶段恒按全库统计（侧栏用）；领域/类型按当前阶段子集统计（Tab 用）
    分类 = {}
    # 阶段：全库
    分类["阶段"] = {
        r[0] or "未分类": int(r[1])
        for r in con.execute(
            f"SELECT 阶段, COUNT(*) FROM 任务 WHERE {count_where} GROUP BY 阶段",
            count_args,
        )
    }
    # 领域/类型：若已按阶段筛选，则在该子集内统计
    base_where = count_where
    base_args = list(count_args)
    if 阶段:
        base_where += " AND 阶段=?"
        base_args.append(阶段)
    for 字段 in ("领域", "类型"):
        分类[字段] = {
            r[0] or "未分类": int(r[1])
            for r in con.execute(
                f"SELECT {字段}, COUNT(*) FROM 任务 WHERE {base_where} GROUP BY {字段}",
                base_args,
            )
        }

    return {
        "任务们": [task_dict(r, cutoff) for r in rows],
        "总数": int(total),
        "页": page,
        "页数": pages,
        "每页": size,
        "状态计数": counts,
        "归档数": int(archived),
        "分类计数": 分类,
    }


def get_task(task_id: int, include_deleted: bool = False) -> dict:
    cutoff = now_ts() - ARCHIVE_DAYS * 86400
    sql = "SELECT * FROM 任务 WHERE 号=?" + ("" if include_deleted else " AND 已删除=0")
    row = db().execute(sql, (task_id,)).fetchone()
    if row is None:
        raise ApiError(404, "任务不存在或已删除")
    return task_dict(row, cutoff)


def create_task(data: dict) -> dict:
    title = (data.get("标题") or "").strip()
    if not title:
        raise ApiError(400, "标题不能为空")
    priority = (data.get("优先级") or "P2").strip()
    if priority not in PRIORITIES:
        raise ApiError(400, "优先级必须是 P0~P3")
    con = db()
    ts = now_ts()
    text = now_text()
    with WRITE_LOCK:
        with con:
            num = next_seq(con, "任务")
            con.execute(
                """INSERT INTO 任务(号,标题,状态,优先级,前置,备注,来源,阶段,领域,类型,
                                   创建时刻,创建时戳,更新时刻,更新时戳)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (num, title, "⬜", priority, (data.get("前置") or "").strip(),
                 (data.get("备注") or "").strip(), (data.get("来源") or "AI").strip(),
                 (data.get("阶段") or "").strip(),
                 (data.get("领域") or "").strip(),
                 (data.get("类型") or "").strip(),
                 text, ts, text, ts),
            )
    return {"号": num}


def update_task(task_id: int, data: dict) -> dict:
    allowed = ("标题", "状态", "优先级", "前置", "备注", "分支", "收口sha",
               "归属", "当前动作", "阻塞原因", "恢复条件", "来源",
               "阶段", "领域", "类型")
    con = db()
    cutoff = now_ts() - ARCHIVE_DAYS * 86400
    with WRITE_LOCK:
        with con:
            row = con.execute(
                "SELECT * FROM 任务 WHERE 号=? AND 已删除=0", (task_id,)
            ).fetchone()
            if row is None:
                raise ApiError(404, "任务不存在或已删除")
            merged = {k: row[k] for k in row.keys()}
            for key in allowed:
                if key in data and data[key] is not None:
                    merged[key] = str(data[key]).strip()

            if merged["分支"] and not 合法任务分支(merged["分支"]):
                raise ApiError(400, "分支名必须是 任务/<任务号>[-描述]，禁止默认分支")
            if merged["标题"] == "":
                raise ApiError(400, "标题不能为空")
            if merged["状态"] not in STATES:
                raise ApiError(400, "未知任务状态")
            if merged["优先级"] not in PRIORITIES:
                raise ApiError(400, "优先级必须是 P0~P3")
            if merged["状态"] == "🏃":
                if not merged["归属"]:
                    raise ApiError(400, "置进行中需要归属（领取人）")
                if not merged["当前动作"]:
                    raise ApiError(400, "置进行中需要当前动作（正在做什么）")
            if merged["状态"] == "⏸":
                if not merged["阻塞原因"]:
                    raise ApiError(400, "置挂起需要阻塞原因")
                if not merged["恢复条件"]:
                    raise ApiError(400, "置挂起需要恢复条件（等待什么）")
            if merged["状态"] == "✅" and not merged["收口sha"]:
                raise ApiError(400, "完成任务需要收口 sha")
            if merged["状态"] == "⏳" and not merged["收口sha"]:
                raise ApiError(400, "待批准任务需要收口 sha")
            if row["状态"] == "⏳" and merged["状态"] == "✅":
                raise ApiError(400, "待批准任务须通过「确认」接口置完成")

            con.execute(
                """UPDATE 任务 SET 标题=?,状态=?,优先级=?,前置=?,备注=?,分支=?,收口sha=?,
                   归属=?,当前动作=?,阻塞原因=?,恢复条件=?,来源=?,
                   阶段=?,领域=?,类型=?,更新时刻=?,更新时戳=?
                   WHERE 号=?""",
                (merged["标题"], merged["状态"], merged["优先级"], merged["前置"],
                 merged["备注"], merged["分支"], merged["收口sha"], merged["归属"],
                 merged["当前动作"], merged["阻塞原因"], merged["恢复条件"], merged["来源"],
                 merged.get("阶段", ""), merged.get("领域", ""), merged.get("类型", ""),
                 now_text(), now_ts(), task_id),
            )
    return get_task(task_id)


def confirm_task(task_id: int, data: dict) -> dict:
    """用户确认待批准任务：⏳ → ✅，并记录批准依据（#118）。"""
    意见 = str(data.get("意见") or "").strip()
    if not 意见:
        raise ApiError(400, "确认需要意见（批准依据）")
    con = db()
    with WRITE_LOCK:
        with con:
            row = con.execute(
                "SELECT * FROM 任务 WHERE 号=? AND 已删除=0", (task_id,)
            ).fetchone()
            if row is None:
                raise ApiError(404, "任务不存在或已删除")
            if row["状态"] != "⏳":
                raise ApiError(409, "只有待批准任务可以确认")
            if not row["收口sha"]:
                raise ApiError(400, "待批准任务缺收口 sha，不能确认")
            con.execute(
                "UPDATE 任务 SET 状态=?,确认意见=?,更新时刻=?,更新时戳=? WHERE 号=?",
                ("✅", 意见, now_text(), now_ts(), task_id),
            )
    return get_task(task_id)


def 解析前置号(前置: str) -> set[int]:
    """从前置字段提取任务号：支持 `#89, #46`、`294` 等；非数字 token（如 A1.3）忽略。"""
    号们: set[int] = set()
    for token in re.split(r"[,，;；\s]+", 前置):
        token = token.strip().lstrip("#").strip()
        if token.isdigit():
            号们.add(int(token))
    return 号们


def delete_task(task_id: int, data: dict) -> dict:
    """软删除待办任务：仅 ⬜ 可删、原因必填、禁止留下悬空前置引用。"""
    原因 = str(data.get("原因") or "").strip()
    if not 原因:
        raise ApiError(400, "删除需要原因（非空）")
    con = db()
    cutoff = now_ts() - ARCHIVE_DAYS * 86400
    with WRITE_LOCK:
        with con:
            row = con.execute(
                "SELECT * FROM 任务 WHERE 号=? AND 已删除=0", (task_id,)
            ).fetchone()
            if row is None:
                raise ApiError(404, "任务不存在或已删除")
            if row["状态"] != "⬜":
                raise ApiError(409, f"只有待办任务可以删除；当前状态 {row['状态']}")
            引用者: list[int] = []
            for other in con.execute(
                "SELECT 号,前置 FROM 任务 WHERE 已删除=0 AND 号!=?", (task_id,)
            ).fetchall():
                if task_id in 解析前置号(other["前置"]):
                    引用者.append(int(other["号"]))
            if 引用者:
                raise ApiError(
                    409,
                    "任务被以下任务作为前置引用，不能删除："
                    + ", ".join(f"#{n}" for n in sorted(引用者)),
                )
            时刻 = now_text()
            快照 = task_dict(row, cutoff)
            con.execute(
                """UPDATE 任务 SET 已删除=1,删除原因=?,删除时刻=?,更新时刻=?,更新时戳=?
                   WHERE 号=?""",
                (原因, 时刻, 时刻, now_ts(), task_id),
            )
    快照["已删除"] = True
    快照["删除原因"] = 原因
    快照["删除时刻"] = 时刻
    return {"已删除": True, "任务": 快照}


# ---------- 裁决 ----------

def adjudication_dict(row: sqlite3.Row, records: list) -> dict:
    try:
        options = json.loads(row["选项们"])
    except json.JSONDecodeError:
        options = []
    return {
        "号": int(row["号"]),
        "标题": row["标题"],
        "优先级": row["优先级"],
        "讲解": row["讲解"],
        "选项们": options,
        "状态": row["状态"],
        "关联任务": int(row["关联任务"]) if row["关联任务"] is not None else None,
        "记录们": records,
        "创建时刻": row["创建时刻"],
        "更新时刻": row["更新时刻"],
    }


def list_adjudications(params: dict) -> dict:
    con = db()
    status = (params.get("status") or "").strip()
    if status:
        rows = con.execute(
            "SELECT * FROM 裁决项 WHERE 状态=? ORDER BY 更新时戳 DESC", (status,)
        ).fetchall()
    else:
        rows = con.execute(
            """SELECT * FROM 裁决项
               ORDER BY CASE 状态 WHEN '待裁决' THEN 0 ELSE 1 END, 更新时戳 DESC"""
        ).fetchall()
    out = []
    for row in rows:
        records = con.execute(
            "SELECT 选项键,选项描述,裁决人,意见,时刻 FROM 裁决记录 WHERE 号=? ORDER BY id", (row["号"],)
        ).fetchall()
        out.append(adjudication_dict(row, [dict(r) for r in records]))
    return {"项们": out}


def add_adjudication(data: dict) -> dict:
    title = (data.get("标题") or "").strip()
    if not title:
        raise ApiError(400, "裁决标题不能为空")
    options = data.get("选项们")
    if not isinstance(options, list) or not options:
        raise ApiError(400, "裁决项至少需要一个选项")
    keys = set()
    clean = []
    for opt in options:
        if not isinstance(opt, dict):
            raise ApiError(400, "选项格式错误")
        key = str(opt.get("键") or "").strip()
        desc = str(opt.get("描述") or "").strip()
        if not key or not desc:
            raise ApiError(400, "选项需要 键 与 描述")
        if key in keys:
            raise ApiError(400, "选项键重复")
        keys.add(key)
        clean.append({"键": key, "描述": desc, "推荐": bool(opt.get("推荐"))})
    task_id = data.get("关联任务")
    if task_id is not None:
        try:
            task_id = int(task_id)
        except (TypeError, ValueError):
            raise ApiError(400, "关联任务必须是任务号")
        if db().execute("SELECT 1 FROM 任务 WHERE 号=?", (task_id,)).fetchone() is None:
            raise ApiError(400, "关联任务不存在")
    con = db()
    ts = now_ts()
    text = now_text()
    with WRITE_LOCK:
        with con:
            num = next_seq(con, "裁决")
            con.execute(
                """INSERT INTO 裁决项(号,标题,优先级,讲解,选项们,状态,关联任务,创建时刻,创建时戳,更新时刻,更新时戳)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (num, title, (data.get("优先级") or "P2"), (data.get("讲解") or ""),
                 json.dumps(clean, ensure_ascii=False), "待裁决", task_id, text, ts, text, ts),
            )
    return {"号": num}


def adjudicate(data: dict) -> dict:
    try:
        num = int(data.get("号"))
    except (TypeError, ValueError):
        raise ApiError(400, "裁决号必须是整数")
    key = str(data.get("选项键") or "").strip()
    if not key:
        raise ApiError(400, "缺少选项键")
    con = db()
    with WRITE_LOCK:
        with con:
            row = con.execute("SELECT * FROM 裁决项 WHERE 号=?", (num,)).fetchone()
            if row is None:
                raise ApiError(404, "裁决项不存在")
            if row["状态"] == "已裁决":
                raise ApiError(409, "已裁决，不能重复提交")
            options = json.loads(row["选项们"])
            chosen = next((o for o in options if o["键"] == key), None)
            if chosen is None:
                raise ApiError(400, "选项键不存在")
            actor = str(data.get("裁决人") or "ChenChao")
            comment = str(data.get("意见") or "")
            ts = now_ts()
            text = now_text()
            con.execute(
                """INSERT INTO 裁决记录(号,选项键,选项描述,裁决人,意见,时刻,时戳)
                   VALUES(?,?,?,?,?,?,?)""",
                (num, key, chosen["描述"], actor, comment, text, ts),
            )
            con.execute(
                "UPDATE 裁决项 SET 状态='已裁决',更新时刻=?,更新时戳=? WHERE 号=?",
                (text, ts, num),
            )
    return {"号": num, "选项键": key, "选项描述": chosen["描述"], "裁决人": actor}


# ---------- 交接 / 教训 / 覆盖 ----------

def list_handoff(params: dict) -> dict:
    try:
        limit = min(200, max(1, int(params.get("limit") or 50)))
        offset = max(0, int(params.get("offset") or 0))
    except ValueError:
        raise ApiError(400, "分页参数必须是整数")
    rows = db().execute(
        "SELECT id,机器,条目,时刻,来源 FROM 交接 ORDER BY id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ).fetchall()
    total = db().execute("SELECT COUNT(*) FROM 交接").fetchone()[0]
    return {"条目们": [dict(r) for r in rows], "总数": int(total), "限额": limit, "偏移": offset}


def add_handoff(data: dict) -> dict:
    entry = (data.get("条目") or "").strip()
    if not entry:
        raise ApiError(400, "交接条目不能为空")
    con = db()
    with WRITE_LOCK:
        with con:
            cur = con.execute(
                "INSERT INTO 交接(机器,条目,时刻,时戳,来源) VALUES(?,?,?,?,?)",
                ((data.get("机器") or "local").strip(), entry, now_text(), now_ts(),
                 (data.get("来源") or "AI").strip()),
            )
    return {"id": int(cur.lastrowid)}


def list_lessons(params: dict) -> dict:
    try:
        limit = min(200, max(1, int(params.get("limit") or 50)))
        offset = max(0, int(params.get("offset") or 0))
    except ValueError:
        raise ApiError(400, "分页参数必须是整数")
    min_weight = 0
    if params.get("high_weight"):
        try:
            min_weight = int(params["high_weight"])
        except ValueError:
            raise ApiError(400, "权重必须是整数")
    rows = db().execute(
        "SELECT id,标题,正文,权重,标注,时刻,来源 FROM 教训 WHERE 权重>=? ORDER BY 权重 DESC, id DESC LIMIT ? OFFSET ?",
        (min_weight, limit, offset),
    ).fetchall()
    total = db().execute("SELECT COUNT(*) FROM 教训 WHERE 权重>=?", (min_weight,)).fetchone()[0]
    return {"条目们": [dict(r) for r in rows], "总数": int(total), "限额": limit, "偏移": offset}


def delete_lesson(data: dict) -> dict:
    """删除教训（误登记清理）；不存在 = 404，不静默成功。"""
    try:
        num = int(data.get("号"))
    except (TypeError, ValueError):
        raise ApiError(400, "教训号必须是整数")
    con = db()
    with WRITE_LOCK:
        with con:
            row = con.execute("SELECT id,标题 FROM 教训 WHERE id=?", (num,)).fetchone()
            if row is None:
                raise ApiError(404, "教训不存在")
            con.execute("DELETE FROM 教训 WHERE id=?", (num,))
    return {"号": num, "标题": row["标题"], "已删除": True}


def add_lesson(data: dict) -> dict:
    title = (data.get("标题") or "").strip()
    if not title:
        raise ApiError(400, "教训标题不能为空")
    try:
        weight = int(data.get("权重") or 5)
    except (TypeError, ValueError):
        raise ApiError(400, "权重必须是整数")
    if weight < 1 or weight > 10:
        raise ApiError(400, "权重范围 1~10")
    con = db()
    with WRITE_LOCK:
        with con:
            con.execute(
                """INSERT INTO 教训(标题,正文,权重,标注,时刻,时戳,来源)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(标题) DO UPDATE SET
                     正文=excluded.正文,权重=excluded.权重,标注=excluded.标注,
                     时刻=excluded.时刻,时戳=excluded.时戳,来源=excluded.来源""",
                (title, (data.get("正文") or "").strip(), weight,
                 (data.get("标注") or "").strip(), now_text(), now_ts(),
                 (data.get("来源") or "AI").strip()),
            )
    return {"标题": title}


def get_case_detail(name: str) -> dict:
    row = db().execute(
        "SELECT 用例名,文件,行号,源码 FROM 覆盖用例 WHERE 用例名=?", (name,)
    ).fetchone()
    if row is None:
        return {"用例名": name, "文件": "", "行号": 0, "源码": ""}
    return dict(row)


def import_cases(data: dict) -> dict:
    cases = data.get("用例们") or []
    if not isinstance(cases, list):
        raise ApiError(400, "用例们必须是数组")
    con = db()
    with WRITE_LOCK:
        with con:
            for c in cases:
                name = str(c.get("用例名") or "").strip()
                if not name:
                    continue
                con.execute(
                    """INSERT INTO 覆盖用例(用例名,文件,行号,源码) VALUES(?,?,?,?)
                       ON CONFLICT(用例名) DO UPDATE SET
                         文件=excluded.文件,行号=excluded.行号,源码=excluded.源码""",
                    (name, str(c.get("文件") or ""), int(c.get("行号") or 0),
                     str(c.get("源码") or "")),
                )
    return {"导入": len(cases)}


def list_coverage() -> dict:
    con = db()
    units = [dict(r) for r in con.execute(
        "SELECT 单元ID,标题,正例,边界例,负例,端到端 FROM 覆盖单元 ORDER BY 单元ID"
    ).fetchall()]
    exemptions = [dict(r) for r in con.execute(
        "SELECT 用例,理由 FROM 覆盖豁免 ORDER BY 用例"
    ).fetchall()]
    return {"单元们": units, "豁免们": exemptions}


def update_coverage(data: dict) -> dict:
    unit = (data.get("单元ID") or "").strip()
    if not unit:
        raise ApiError(400, "缺少单元ID")
    con = db()
    with WRITE_LOCK:
        with con:
            con.execute(
                """INSERT INTO 覆盖单元(单元ID,标题,正例,边界例,负例,端到端)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(单元ID) DO UPDATE SET
                     标题=excluded.标题,正例=excluded.正例,边界例=excluded.边界例,
                     负例=excluded.负例,端到端=excluded.端到端""",
                (unit, (data.get("标题") or unit), (data.get("正例") or ""),
                 (data.get("边界例") or ""), (data.get("负例") or ""),
                 (data.get("端到端") or "")),
            )
    return {"单元ID": unit}


def add_coverage_exempt(data: dict) -> dict:
    case = (data.get("用例") or "").strip()
    reason = (data.get("理由") or "").strip()
    if not case or not reason:
        raise ApiError(400, "豁免需要 用例 与 理由")
    con = db()
    with WRITE_LOCK:
        with con:
            con.execute(
                """INSERT INTO 覆盖豁免(用例,理由) VALUES(?,?)
                   ON CONFLICT(用例) DO UPDATE SET 理由=excluded.理由""",
                (case, reason),
            )
    return {"用例": case}


def list_cases() -> dict:
    rows = db().execute(
        "SELECT id,用例名,类型,说明,时刻 FROM 用例号 ORDER BY id"
    ).fetchall()
    return {"用例们": [dict(r) for r in rows]}


def add_case(data: dict) -> dict:
    name = (data.get("用例名") or "").strip()
    if not name:
        raise ApiError(400, "用例名不能为空")
    con = db()
    with WRITE_LOCK:
        with con:
            num = next_seq(con, "用例")
            con.execute(
                "INSERT INTO 用例号(id,用例名,类型,说明,时刻,时戳) VALUES(?,?,?,?,?,?)",
                (num, name, (data.get("类型") or "").strip(),
                 (data.get("说明") or "").strip(), now_text(), now_ts()),
            )
    return {"号": num}


# ---------- 认证 ----------

def check_web_credentials(user: str, password: str) -> bool:
    if not WEB_USER or not WEB_PASS:
        return False
    return secrets.compare_digest(user, WEB_USER) and secrets.compare_digest(password, WEB_PASS)


def create_session() -> str:
    sid = secrets.token_urlsafe(32)
    con = db()
    with WRITE_LOCK:
        with con:
            con.execute("DELETE FROM 会话 WHERE 时戳<?", (now_ts() - SESSION_SECONDS,))
            con.execute("INSERT INTO 会话(会话id,时戳) VALUES(?,?)", (sid, now_ts()))
    return sid


def session_valid(sid: str) -> bool:
    if not sid:
        return False
    row = db().execute("SELECT 时戳 FROM 会话 WHERE 会话id=?", (sid,)).fetchone()
    return bool(row) and float(row[0]) >= now_ts() - SESSION_SECONDS


def delete_session(sid: str) -> None:
    if not sid:
        return
    con = db()
    with WRITE_LOCK:
        with con:
            con.execute("DELETE FROM 会话 WHERE 会话id=?", (sid,))


def cookie_value(handler, name: str) -> str:
    raw = handler.headers.get("Cookie", "")
    cookie = SimpleCookie()
    try:
        cookie.load(raw)
    except Exception:
        return ""
    morsel = cookie.get(name)
    return morsel.value if morsel else ""


def actor(handler):
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        tok = auth[len("Bearer "):].strip()
        if TOKEN and secrets.compare_digest(tok, TOKEN):
            return ("token", "cli")
    sid = cookie_value(handler, COOKIE_NAME)
    if session_valid(sid):
        return ("web", WEB_USER or "web")
    return None


def login_page() -> str:
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CN Language · 任务看板 · 登录</title>
<style>
:root{color-scheme:light dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f0e8;color:#211d17;
font-family:system-ui,"Noto Sans SC","Microsoft YaHei",sans-serif}
@media (prefers-color-scheme:dark){body{background:#15130f;color:#f4eee4}}
.card{width:min(380px,92vw);background:#fffdf9;border:1px solid #e5ddd1;border-radius:18px;padding:26px;
box-shadow:0 24px 80px rgba(60,45,30,.18)}
@media (prefers-color-scheme:dark){.card{background:#201c16;border-color:#342e26;box-shadow:0 24px 80px rgba(0,0,0,.5)}}
.brand{display:flex;align-items:center;gap:11px;margin-bottom:20px}
.mark{width:42px;height:42px;border-radius:12px;background:linear-gradient(145deg,#b03a2e,#8c2b21);
color:#fff;display:grid;place-items:center;font-weight:700;font-size:16px}
h1{font-size:16px;margin:0;font-weight:600}
.sub{font-size:11px;color:#756d61;margin-top:3px}
label{display:block;font-size:11px;color:#756d61;margin:11px 0 5px}
input{width:100%;padding:9px 11px;border:1px solid #e5ddd1;border-radius:9px;background:#faf5ec;
color:inherit;font:inherit;outline:0}
input:focus{border-color:#b03a2e;box-shadow:0 0 0 3px #f7e8e4}
button{width:100%;margin-top:16px;padding:10px;border:0;border-radius:10px;background:#b03a2e;color:#fff;
font:inherit;font-weight:600;cursor:pointer}
button:hover{background:#8c2b21}
.err{min-height:18px;margin-top:9px;font-size:11px;color:#b3261e}
</style></head><body>
<div class="card">
  <div class="brand"><div class="mark">CN</div><div><h1>CN Language</h1><div class="sub">任务看板 · 只读视图</div></div></div>
  <label for="u">用户名</label><input id="u" autocomplete="username">
  <label for="p">密码</label><input id="p" type="password" autocomplete="current-password">
  <button id="go" type="button">登录</button>
  <div class="err" id="err" role="alert"></div>
</div>
<script>
(function(){
  const go=document.getElementById("go"), err=document.getElementById("err");
  async function login(){
    err.textContent="";
    const 用户名=document.getElementById("u").value, 密码=document.getElementById("p").value;
    try{
      const r=await fetch("api/login",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({用户名,密码})});
      const d=await r.json().catch(()=>({}));
      if(!r.ok){err.textContent=d.error||"登录失败";return;}
      location.reload();
    }catch(e){err.textContent="网络错误："+e;}
  }
  go.addEventListener("click",login);
  document.getElementById("p").addEventListener("keydown",(e)=>{if(e.key==="Enter")login();});
})();
</script></body></html>"""


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "CNBoard/1.0"

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, ctype: str, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj, extra=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def _html(self, status: int, html: str):
        self._send(status, html.encode("utf-8"), "text/html; charset=utf-8")

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "Content-Length 非法")
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ApiError(413, "请求体过大")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "请求体必须是 UTF-8 JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return data

    def _static(self, name: str):
        path = WWW_DIR / name
        if not path.exists() or not path.is_file():
            self._json(404, {"error": "文件不存在"})
            return
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }.get(path.suffix, "application/octet-stream")
        self._send(200, path.read_bytes(), ctype)

    def do_GET(self):
        path = urlparse(self.path).path
        query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        who = actor(self)
        try:
            if path in ("/board.css", "/board.js", "/map.json"):
                self._static(path.lstrip("/"))
                return
            if path == "/api/me":
                if who is None:
                    self._json(401, {"error": "未登录"})
                else:
                    self._json(200, {"用户": who[1], "通道": who[0]})
                return
            if path.startswith("/api/"):
                if who is None:
                    self._json(401, {"error": "未登录"})
                    return
                if path == "/api/tasks":
                    self._json(200, query_tasks(query))
                elif re.fullmatch(r"/api/task/\d+", path):
                    include_deleted = (query.get("include_deleted") or "0") in ("1", "true", "yes")
                    self._json(200, get_task(int(path.rsplit("/", 1)[1]), include_deleted))
                elif path == "/api/adjudications":
                    self._json(200, list_adjudications(query))
                elif path == "/api/handoff":
                    self._json(200, list_handoff(query))
                elif path == "/api/lessons":
                    self._json(200, list_lessons(query))
                elif path == "/api/coverage":
                    self._json(200, list_coverage())
                elif path == "/api/case_detail":
                    self._json(200, get_case_detail(query.get("name", "")))
                elif path == "/api/cases":
                    self._json(200, list_cases())
                else:
                    self._json(404, {"error": "未知接口"})
                return
            if path in ("/", "/index.html"):
                if who is None:
                    self._html(200, login_page())
                else:
                    self._static("index.html")
                return
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            self._json(404, {"error": "未知路径"})
        except ApiError as e:
            self._json(e.status, {"error": e.message})
        except Exception as e:
            self._json(500, {"error": f"内部错误：{e}"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            data = self._body()
            if path == "/api/login":
                user = str(data.get("用户名") or "")
                password = str(data.get("密码") or "")
                if not check_web_credentials(user, password):
                    time.sleep(0.25)
                    self._json(401, {"error": "用户名或密码错误"})
                    return
                sid = create_session()
                self._json(200, {"ok": True, "用户": user}, [
                    ("Set-Cookie", f"{COOKIE_NAME}={sid}; Max-Age={SESSION_SECONDS}; Path=/; HttpOnly; SameSite=Lax")
                ])
                return
            if path == "/api/logout":
                delete_session(cookie_value(self, COOKIE_NAME))
                self._json(200, {"ok": True}, [
                    ("Set-Cookie", f"{COOKIE_NAME}=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax")
                ])
                return

            who = actor(self)
            if who is None:
                self._json(401, {"error": "未登录"})
                return
            if who[0] != "token":
                self._json(403, {"error": "网页只读：写操作只接受 Bearer 令牌（AI/CLI）"})
                return

            if path == "/api/task_create":
                self._json(201, create_task(data))
            elif path == "/api/task_update":
                try:
                    num = int(data.get("号"))
                except (TypeError, ValueError):
                    raise ApiError(400, "任务号必须是整数")
                self._json(200, {"任务": update_task(num, data)})
            elif path == "/api/task_confirm":
                try:
                    num = int(data.get("号"))
                except (TypeError, ValueError):
                    raise ApiError(400, "任务号必须是整数")
                self._json(200, {"任务": confirm_task(num, data)})
            elif path == "/api/task_delete":
                try:
                    num = int(data.get("号"))
                except (TypeError, ValueError):
                    raise ApiError(400, "任务号必须是整数")
                self._json(200, delete_task(num, data))
            elif path == "/api/adjudication_add":
                self._json(201, add_adjudication(data))
            elif path == "/api/adjudicate":
                self._json(200, adjudicate(data))
            elif path == "/api/handoff_add":
                self._json(201, add_handoff(data))
            elif path == "/api/lesson_add":
                self._json(201, add_lesson(data))
            elif path == "/api/lesson_delete":
                self._json(200, delete_lesson(data))
            elif path == "/api/coverage_update":
                self._json(200, update_coverage(data))
            elif path == "/api/case_import":
                self._json(200, import_cases(data))
            elif path == "/api/coverage_exempt_add":
                self._json(200, add_coverage_exempt(data))
            elif path == "/api/case_add":
                self._json(201, add_case(data))
            else:
                self._json(404, {"error": "未知接口"})
        except ApiError as e:
            self._json(e.status, {"error": e.message})
        except Exception as e:
            self._json(500, {"error": f"内部错误：{e}"})


def serve(host: str = "0.0.0.0", port: int = PORT):
    global DB
    DB = init_db(DB_PATH)
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"CN board listening on http://{host}:{httpd.server_address[1]}  db={DB_PATH}")
    httpd.serve_forever()


def main():
    if "--selftest" in sys.argv:
        import selftest
        selftest.main()
        return
    serve()


if __name__ == "__main__":
    main()

"""Quantaly 数据库读取模块 - 从知识星球数据库读取话题与评论

数据库 schema 依赖 quantaly 项目（Go）创建的表结构。
quantaly 源码归档于 `vendor/zsxq-collector/`，如需追溯 schema 请参考
`vendor/zsxq-collector/store/` 下的 Go 定义。

数据库文件路径：~/.quantaly/quantaly.db（由 quantaly 运行时自动创建）
"""
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timedelta

from typing import Optional

DEFAULT_DB_PATH = Path.home() / ".quantaly" / "quantaly.db"


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """获取数据库连接"""
    path = db_path or str(DEFAULT_DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def get_groups(db_path: Optional[str] = None) -> list[dict]:
    """获取所有星球/群组"""
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT group_id, name, type, member_count FROM groups ORDER BY member_count DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_topics(
    group_id: Optional[int] = None,
    days: int = 7,
    db_path: Optional[str] = None,
) -> list[dict]:
    """获取话题列表

    Args:
        group_id: 指定星球 ID，None 则获取全部
        days: 最近 N 天的话题
        db_path: 数据库路径

    Returns:
        list of dict with keys: topic_id, group_id, topic_type, created_at, text
    """
    conn = get_connection(db_path)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

    query = """
        SELECT t.topic_id, t.group_id, t.topic_type, t.created_at, t.raw
        FROM topics t
        WHERE t.created_at >= ?
    """
    params: list = [since]

    if group_id is not None:
        query += " AND t.group_id = ?"
        params.append(group_id)

    query += " ORDER BY t.created_at DESC"
    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for row in rows:
        d = dict(row)
        # 从 raw JSON 中提取正文（支持多种格式）
        try:
            raw = json.loads(d.get("raw", "{}"))
            text = ""
            # talk 类型帖子
            if "talk" in raw:
                text = raw["talk"].get("text", "")
            # question/answer 类型帖子
            elif "question" in raw:
                text = raw["question"].get("text", "")
            # 直接的 text 字段
            elif "text" in raw:
                text = raw["text"]
            d["text"] = text
            # 从 raw JSON 中提取星球名称
            d["group_name"] = raw.get("group", {}).get("name", "未知星球")
        except (json.JSONDecodeError, AttributeError):
            d["text"] = ""
            d["group_name"] = "未知星球"
        results.append(d)

    return results


def get_comments(
    topic_id: Optional[int] = None,
    db_path: Optional[str] = None,
) -> list[dict]:
    """获取评论"""
    conn = get_connection(db_path)
    query = "SELECT comment_id, topic_id, owner_name, likes_count, raw FROM comments"
    params: list = []

    if topic_id is not None:
        query += " WHERE topic_id = ?"
        params.append(topic_id)

    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for row in rows:
        d = dict(row)
        try:
            raw = json.loads(d.get("raw", "{}"))
            d["text"] = raw.get("text", "")
        except (json.JSONDecodeError, AttributeError):
            d["text"] = ""
        results.append(d)

    return results


def get_posts_by_stock(stock_code: str, days: int = 7, db_path: Optional[str] = None) -> list[dict]:
    """按股票代码查询相关话题帖子

    Args:
        stock_code: 股票代码（如 '000001'）
        days: 最近 N 天的话题
        db_path: 数据库路径

    Returns:
        list of dict with keys: topic_id, group_id, topic_type, created_at, text, group_name
    """
    conn = get_connection(db_path)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

    query = """
        SELECT t.topic_id, t.group_id, t.topic_type, t.created_at, t.raw
        FROM topics t
        WHERE t.created_at >= ?
    """
    params: list = [since]
    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for row in rows:
        d = dict(row)
        try:
            raw = json.loads(d.get("raw", "{}"))
            text = ""
            if "talk" in raw:
                text = raw["talk"].get("text", "")
            elif "question" in raw:
                text = raw["question"].get("text", "")
            elif "text" in raw:
                text = raw["text"]
            d["text"] = text
            d["group_name"] = raw.get("group", {}).get("name", "未知星球")
        except (json.JSONDecodeError, AttributeError):
            d["text"] = ""
            d["group_name"] = "未知星球"

        # 按股票代码过滤：文本中包含该代码
        if stock_code in d.get("text", ""):
            results.append(d)

    return results


def get_all_text_for_extraction(days: int = 7, db_path: Optional[str] = None) -> str:
    """获取所有话题+评论文本，用于股票代码提取"""
    topics = get_topics(days=days, db_path=db_path)
    parts = []
    for t in topics:
        if t.get("text"):
            parts.append(t["text"])
        comments = get_comments(topic_id=t["topic_id"], db_path=db_path)
        for c in comments:
            if c.get("text"):
                parts.append(c["text"])
    return "\n".join(parts)


def get_topic_count(db_path: Optional[str] = None) -> dict:
    """获取各星球的话题统计（从 topics.raw JSON 中提取星球名称）"""
    topics = get_topics(days=9999, db_path=db_path)
    counts: dict[str, int] = {}
    for t in topics:
        name = t.get("group_name", "未知星球")
        counts[name] = counts.get(name, 0) + 1
    # 按数量降序排列
    return dict(sorted(counts.items(), key=lambda x: x[1], reverse=True))


if __name__ == "__main__":
    print("=== Quantaly 数据库概览 ===")
    groups = get_groups()
    for g in groups:
        print(f"  {g['name']} ({g['type']}) - {g['member_count']} members")

    print(f"\n=== 话题统计 ===")
    stats = get_topic_count()
    for name, cnt in stats.items():
        print(f"  {name}: {cnt} topics")

    print(f"\n=== 最近话题 (7天) ===")
    topics = get_topics(days=7)
    print(f"  共 {len(topics)} 条")
    for t in topics[:5]:
        preview = t.get("text", "")[:80].replace("\n", " ")
        print(f"  [{t['group_name']}] {preview}...")

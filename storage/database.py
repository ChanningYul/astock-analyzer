"""Quantaly 数据库读取模块 - 从知识星球数据库读取话题与评论

数据库 schema 依赖 quantaly 项目（Go）创建的表结构。
quantaly 源码归档于 `vendor/zsxq-collector/`，如需追溯 schema 请参考
`vendor/zsxq-collector/store/` 下的 Go 定义。

数据库文件路径：~/.quantaly/quantaly.db（由 quantaly 运行时自动创建）

默认扫描目标星球：
- 28855458518111 调研纪要（权重 2）
- 51111221541414 黑马调研（权重 1）
"""
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "quantaly.db"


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


# ---------------------------------------------------------------------------
# 星球权重配置（group_id → weight）
# 28855458518111 调研纪要（权重 2）
# 51111221541414 黑马调研（权重 1）
# ---------------------------------------------------------------------------
TARGET_GROUPS = {
    28855458518111: 2,
    51111221541414: 1,
}


def _parse_topic_row(row: dict) -> dict:
    """解析 topics 表的一行记录，提取完整文本、group_name 和 group_id

    注意：topics.group_id 列可能为 0（quantaly bug），
    真实 group 信息在 raw JSON 的 group.group_id 字段中。
    """
    try:
        raw = json.loads(row.get("raw", "{}"))
        group_info = raw.get("group", {})

        # 收集所有 talk/text（可能有多条回复）
        texts: list[str] = []
        # 方式1: talk 是 dict（含 owner + text）
        if "talk" in raw:
            talk = raw["talk"]
            if isinstance(talk, dict):
                texts.append(talk.get("text", ""))
            elif isinstance(talk, list):
                for m in talk:
                    if isinstance(m, dict):
                        texts.append(m.get("text", ""))
        # 方式2: question 结构
        if "question" in raw:
            q = raw["question"]
            if isinstance(q, dict):
                texts.append(q.get("text", ""))
        # 方式3: 直接 text 字段
        if "text" in raw:
            texts.append(raw["text"])

        row["text"] = "\n".join(texts).strip()
        row["group_name"] = group_info.get("name", "未知星球")
        row["group_id"] = group_info.get("group_id", row.get("group_id", 0))
    except (json.JSONDecodeError, AttributeError):
        row["text"] = ""
        row["group_name"] = "未知星球"
    return row


def get_weighted_topics(
    days: int = 7,
    db_path: Optional[str] = None,
) -> list[dict]:
    """获取加权话题列表

    从 TARGET_GROUPS 中的星球获取话题，每条记录附带 weight 字段。
    权重：28855458518111 → 2，51111221541414 → 1。

    注意：topics.group_id SQL 列可能为 0，真实 group_id 从 raw JSON 中提取。

    Returns:
        list of dict with keys: topic_id, group_id, topic_type, created_at,
        text, group_name, weight
    """
    conn = get_connection(db_path)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

    # 注意：SQL 列 group_id 可能为 0，真实值在 raw JSON 中
    query = """
        SELECT t.topic_id, t.group_id, t.topic_type, t.created_at, t.raw
        FROM topics t
        WHERE t.created_at >= ?
        ORDER BY t.created_at DESC
    """
    rows = conn.execute(query, (since,)).fetchall()
    conn.close()

    results = []
    for row in rows:
        d = dict(row)
        d = _parse_topic_row(d)
        # 用 raw JSON 中解析出的 group_id 做权重过滤
        real_gid = d.get("group_id", 0)
        if real_gid in TARGET_GROUPS:
            d["weight"] = TARGET_GROUPS[real_gid]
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


def get_posts_by_stock(
    stock_code: str, days: int = 7, db_path: Optional[str] = None
) -> list[dict]:
    """按股票代码查询相关话题帖子

    从 TARGET_GROUPS 中的星球获取话题，并按 group_id 附带 weight。

    Args:
        stock_code: 股票代码（如 '000001'）
        days: 最近 N 天的话题
        db_path: 数据库路径

    Returns:
        list of dict with keys: topic_id, group_id, topic_type, created_at,
        text, group_name, weight
    """
    conn = get_connection(db_path)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

    group_ids = list(TARGET_GROUPS.keys())
    placeholders = ",".join("?" * len(group_ids))
    query = f"""
        SELECT t.topic_id, t.group_id, t.topic_type, t.created_at, t.raw
        FROM topics t
        WHERE t.created_at >= ?
          AND t.group_id IN ({placeholders})
        ORDER BY t.created_at DESC
    """
    rows = conn.execute(query, [since] + group_ids).fetchall()
    conn.close()

    results = []
    for row in rows:
        d = dict(row)
        d = _parse_topic_row(d)
        d["weight"] = TARGET_GROUPS.get(d["group_id"], 1)
        if stock_code in d.get("text", ""):
            results.append(d)

    return results


def get_topic_count(db_path: Optional[str] = None) -> dict:
    """获取 TARGET_GROUPS 各星球的话题统计"""
    conn = get_connection(db_path)
    group_ids = list(TARGET_GROUPS.keys())
    placeholders = ",".join("?" * len(group_ids))
    query = f"""
        SELECT t.group_id, COUNT(*) as cnt
        FROM topics t
        WHERE t.group_id IN ({placeholders})
        GROUP BY t.group_id
    """
    rows = conn.execute(query, group_ids).fetchall()
    conn.close()

    # 查星球名称
    groups = {g["group_id"]: g["name"] for g in get_groups(db_path)}
    counts: dict[str, int] = {}
    for row in rows:
        name = groups.get(row["group_id"], str(row["group_id"]))
        counts[name] = row["cnt"]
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
    topics = get_weighted_topics(days=7)
    print(f"  共 {len(topics)} 条（加权）")
    for t in topics[:5]:
        preview = t.get("text", "")[:80].replace("\n", " ")
        print(f"  [{t['group_name']} x{t['weight']}] {preview}...")

"""股票实体提取模块 - 从文本中识别股票代码

性能优化版 v2: Trie 树 + 正则 6 位数字（两路并行）
"""
import re
from typing import Optional

import pandas as pd

# 6位数字代码正则
STOCK_CODE_PATTERN = re.compile(r"(\d{6})")


def _looks_like_date(code: str) -> bool:
    if len(code) != 6:
        return False
    try:
        m, d = int(code[:2]), int(code[2:])
        return 1 <= m <= 12 and 1 <= d <= 31
    except ValueError:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Trie 树：多模字符串匹配 O(text_length)，替代 O(num_names) 的暴力 in 搜索
# ─────────────────────────────────────────────────────────────────────────────

class _NameTrieNode:
    __slots__ = ("children", "code")
    def __init__(self):
        self.children: dict[str, _NameTrieNode] = {}
        self.code: Optional[str] = None  # 到达此节点的名字对应的代码


class _NameTrie:
    def __init__(self):
        self.root = _NameTrieNode()

    def insert(self, name: str, code: str) -> None:
        node = self.root
        for ch in name:
            if ch not in node.children:
                node.children[ch] = _NameTrieNode()
            node = node.children[ch]
        # 同一节点可能被多次插入（不同名字映射到同一代码），保留任意一个
        if node.code is None:
            node.code = code

    def scan(self, text: str) -> list[str]:
        """扫描文本，返回所有匹配到的股票代码（去重）"""
        found: list[str] = []
        n = len(text)
        for i in range(n):
            node = self.root
            j = i
            while j < n and text[j] in node.children:
                node = node.children[text[j]]
                j += 1
                if node.code:
                    if node.code not in found:
                        found.append(node.code)
        return found


# ─────────────────────────────────────────────────────────────────────────────
# 全局 Trie 实例（由 build_trie 初始化，线程安全）
# ─────────────────────────────────────────────────────────────────────────────

_trie: Optional[_NameTrie] = None
_code_set: set[str] = set()


def _ensure_trie(stock_df: Optional[pd.DataFrame]) -> None:
    global _trie, _code_set
    if _trie is not None:
        return
    _trie = _NameTrie()
    if stock_df is not None:
        seen_names: dict[str, str] = {}  # name → code（处理重名）
        for _, row in stock_df.iterrows():
            code = str(row["code"])
            name = row.get("name", "")
            if not name or not code or len(name) < 2:
                continue
            # 全名（优先）
            if name not in seen_names:
                seen_names[name] = code
            # 简称
            short = name
            for suffix in ["股份", "A股", "B股", "集团", "公司"]:
                if short.endswith(suffix):
                    short = short[:-len(suffix)]
                    if short not in seen_names and len(short) >= 2:
                        seen_names[short] = code

        for name, code in seen_names.items():
            _trie.insert(name, code)
            _code_set.add(code)


def clear_trie() -> None:
    """清除全局 Trie 缓存（用于测试或重载）"""
    global _trie, _code_set
    _trie = None
    _code_set = set()


def extract_stock_codes(text: str, stock_df: Optional[pd.DataFrame] = None) -> list[str]:
    """从文本中提取股票代码

    双路并行：
      1. 正则提取 6 位数字 → 在已知代码集合中 O(1) 查找
      2. Trie 扫描中文名称 → O(text_length)
    """
    if not text:
        return []

    _ensure_trie(stock_df)

    codes: set[str] = set()

    # 策略1: 6位数字正则
    for m in STOCK_CODE_PATTERN.findall(text):
        if m in _code_set and not _looks_like_date(m):
            codes.add(m)

    # 策略2: Trie 扫描中文名称
    if _trie is not None:
        for code in _trie.scan(text):
            codes.add(code)

    return sorted(list(codes))


def extract_stock_codes_advanced(text: str,
                                   stock_df: Optional[pd.DataFrame] = None
                                   ) -> dict:
    """高级提取 - 返回代码列表（与原接口兼容）"""
    return {"all": extract_stock_codes(text, stock_df)}


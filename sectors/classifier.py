"""板块分类模块 - 将知识星球话题按行业板块分类

v4: 正则预匹配优化。
对每篇话题一次性找出所有关键词位置，避免 N×M 次字符串搜索。
"""

import re
from dataclasses import dataclass

# ─────────────────────────────────────────────────────────────────────────────
# 板块关键词定义（长词优先，避免短词误匹配）
# ─────────────────────────────────────────────────────────────────────────────

SECTOR_KEYWORDS: list[tuple[str, str]] = [
    # ── 算力核心 ────────────────────────────────────────────
    ("光模块",                     "光模块"),
    ("光通信",                     "光模块"),
    ("光器件",                     "光模块"),
    ("光芯片",                     "光模块"),
    ("中际旭创",                   "光模块"),
    ("新易盛",                     "光模块"),
    ("华工科技",                   "光模块"),
    ("博创科技",                   "光模块"),
    ("剑桥科技",                   "光模块"),
    ("德科立",                     "光模块"),
    ("联特科技",                   "光模块"),
    ("天孚通信",                   "光模块"),
    ("太辰光",                     "光模块"),
    ("CPO封装",                    "光模块"),
    ("CPO技术",                    "光模块"),
    ("LPO技术",                    "光模块"),
    ("EML",                        "光模块"),
    ("EML激光器",                  "光模块"),

    ("PCB",                        "PCB"),
    ("印制电路板",                 "PCB"),
    ("覆铜板",                     "PCB"),
    ("生益科技",                   "PCB"),
    ("华正新材",                   "PCB"),
    ("南亚新材",                   "PCB"),
    ("超华科技",                   "PCB"),
    ("中英科技",                   "PCB"),
    ("IC载板",                     "PCB"),
    ("ABF载板",                    "PCB"),
    ("FC-BGA",                     "PCB"),
    ("封装基板",                   "PCB"),

    ("液冷",                       "液冷"),
    ("液冷散热",                   "液冷"),
    ("温控系统",                   "液冷"),
    ("英维克",                     "液冷"),
    ("维谛技术",                   "液冷"),
    ("佳力图",                     "液冷"),
    ("依米康",                     "液冷"),
    ("高澜股份",                   "液冷"),
    ("朗进科技",                   "液冷"),
    ("液冷板",                     "液冷"),
    ("波纹管",                     "液冷"),
    ("Manifold",                   "液冷"),

    ("HBM",                        "存储"),
    ("HBM3",                       "存储"),
    ("长江存储",                   "存储"),
    ("长存Xtacking",               "存储"),
    ("兆易创新",                   "存储"),
    ("北京君正",                   "存储"),
    ("澜起科技",                   "存储"),
    ("聚辰股份",                   "存储"),
    ("普冉股份",                   "存储"),
    ("江波龙",                     "存储"),
    ("佰维存储",                   "存储"),
    ("德明利",                     "存储"),
    ("朗科科技",                   "存储"),
    ("大普微",                     "存储"),
    ("NAND",                       "存储"),
    ("DRAM",                       "存储"),

    ("算力芯片",                   "算力芯片"),
    ("AI芯片",                     "算力芯片"),
    ("GPU",                        "算力芯片"),
    ("ASIC",                       "算力芯片"),
    ("AI服务器",                   "算力芯片"),
    ("芯原股份",                   "算力芯片"),
    ("海光信息",                   "算力芯片"),
    ("寒武纪",                     "算力芯片"),
    ("燧原科技",                   "算力芯片"),
    ("燧原",                       "算力芯片"),
    ("沐曦",                       "算力芯片"),
    ("摩尔线程",                   "算力芯片"),
    ("天数智芯",                   "算力芯片"),
    ("登临科技",                   "算力芯片"),
    ("平头哥",                     "算力芯片"),
    ("昆仑芯",                     "算力芯片"),
    ("比特大陆",                   "算力芯片"),
    ("嘉楠科技",                   "算力芯片"),

    ("算力租赁",                   "算力租赁"),
    ("智算中心",                   "算力租赁"),
    ("超算中心",                   "算力租赁"),
    ("云端算力",                   "算力租赁"),
    ("中科曙光",                   "算力租赁"),
    ("光环新网",                   "算力租赁"),
    ("首都在线",                   "算力租赁"),
    ("数据港",                     "算力租赁"),
    ("网宿科技",                   "算力租赁"),

    ("人形机器人",                 "人形机器人"),
    ("具身智能",                   "人形机器人"),
    ("仿生机器人",                 "人形机器人"),
    ("谐波减速器",                 "人形机器人"),
    ("RV减速器",                   "人形机器人"),
    ("绿的谐波",                   "人形机器人"),
    ("宇树科技",                   "人形机器人"),
    ("宇树机器人",                 "人形机器人"),
    ("智元机器人",                 "人形机器人"),
    ("傅利叶智能",                 "人形机器人"),
    ("众擎机器人",                 "人形机器人"),
    ("Figure AI",                  "人形机器人"),
    ("Unitree",                    "人形机器人"),
    ("Optimus",                    "人形机器人"),

    # ── 能源金属 ────────────────────────────────────────────
    ("碳酸锂",                     "能源金属"),
    ("氢氧化锂",                   "能源金属"),
    ("锂盐",                       "能源金属"),
    ("锂矿",                       "能源金属"),
    ("赣锋锂业",                   "能源金属"),
    ("天齐锂业",                   "能源金属"),
    ("盐湖股份",                   "能源金属"),
    ("藏格矿业",                   "能源金属"),
    ("西藏矿业",                   "能源金属"),
    ("西藏珠峰",                   "能源金属"),
    ("融捷股份",                   "能源金属"),
    ("雅化集团",                   "能源金属"),
    ("盛新锂能",                   "能源金属"),
    ("中矿资源",                   "能源金属"),
    ("永兴材料",                   "能源金属"),
    ("江特电机",                   "能源金属"),

    # ── 小金属 ──────────────────────────────────────────────
    ("稀土",                       "小金属"),
    ("稀土永磁",                   "小金属"),
    ("钕铁硼",                     "小金属"),
    ("镨钕氧化物",                 "小金属"),
    ("北方稀土",                   "小金属"),
    ("五矿稀土",                   "小金属"),
    ("中国稀土",                   "小金属"),
    ("广晟有色",                   "小金属"),
    ("盛和资源",                   "小金属"),
    ("中科三环",                   "小金属"),
    ("正海磁材",                   "小金属"),
    ("金力永磁",                   "小金属"),
    ("宁波韵升",                   "小金属"),
    ("英洛华",                     "小金属"),
    ("银河磁体",                   "小金属"),
    ("厦门钨业",                   "小金属"),
    ("章源钨业",                   "小金属"),
    ("翔鹭钨业",                   "小金属"),
    ("金钼股份",                   "小金属"),
    ("锡业股份",                   "小金属"),
    ("华钰矿业",                   "小金属"),

    # ── 商业航天（精确匹配航天，排除光伏混淆词）─────────────
    ("商业航天",                   "商业航天"),
    ("卫星互联网",                 "商业航天"),
    ("低轨卫星互联网",             "商业航天"),
    ("星链计划",                   "商业航天"),
    ("Starlink",                   "商业航天"),
    ("Starship",                   "商业航天"),
    ("星舰",                       "商业航天"),
    ("猎鹰火箭",                   "商业航天"),
    ("Falcon",                     "商业航天"),
    ("火箭回收",                   "商业航天"),
    ("复用火箭",                   "商业航天"),
    ("东方空间",                   "商业航天"),
    ("深蓝航天",                   "商业航天"),
    ("星河动力",                   "商业航天"),
    ("中科宇航",                   "商业航天"),
    ("星际荣耀",                   "商业航天"),
    ("零壹空间",                   "商业航天"),
    ("蓝箭航天",                   "商业航天"),
    ("天兵科技",                   "商业航天"),
    ("相对论航天",                 "商业航天"),
    ("千帆星座",                   "商业航天"),
    ("G60星链",                    "商业航天"),
    ("鸿鹄星座",                   "商业航天"),
    ("AST SpaceMobile",            "商业航天"),
    ("OneWeb",                     "商业航天"),
    ("Rocket Lab",                 "商业航天"),
    ("测运控",                     "商业航天"),
    ("遥感卫星",                   "商业航天"),
    ("通信卫星",                   "商业航天"),
    ("卫星制造",                   "商业航天"),
    ("卫星批量化",                 "商业航天"),
    ("火箭批量化",                 "商业航天"),
    ("上海沪工",                   "商业航天"),
    ("航天电器",                   "商业航天"),
    ("康拓红外",                   "商业航天"),
    ("中国卫通",                   "商业航天"),
    ("中国卫星",                   "商业航天"),
    ("天银机电",                   "商业航天"),

    # ── 化工 ───────────────────────────────────────────────
    ("化工",                       "化工"),
    ("氟化工",                     "化工"),
    ("磷化工",                     "化工"),
    ("硅化工",                     "化工"),
    ("钛白粉",                     "化工"),
    ("MDI",                        "化工"),
    ("TDI",                        "化工"),
    ("EVA",                        "化工"),
    ("POE",                        "化工"),
    ("电子化学品",                 "化工"),
    ("湿电子化学品",               "化工"),
    ("电子特气",                   "化工"),
    ("光刻胶",                     "化工"),
    ("六氟磷酸锂",                 "化工"),
    ("电解液",                     "化工"),
    ("PVDF",                       "化工"),
    ("电池化学品",                 "化工"),
    ("赛轮轮胎",                   "化工"),
    ("中国巨石",                   "化工"),
    ("九丰能源",                   "化工"),
    ("万华化学",                   "化工"),
    ("卫星化学",                   "化工"),
    ("恒力石化",                   "化工"),
    ("荣盛石化",                   "化工"),
    ("东方盛虹",                   "化工"),
    ("桐昆股份",                   "化工"),
    ("华鲁恒升",                   "化工"),
    ("宝丰能源",                   "化工"),
    ("三美股份",                   "化工"),
    ("永和股份",                   "化工"),
    ("昊华科技",                   "化工"),
    ("华特气体",                   "化工"),
    ("雅克科技",                   "化工"),
    ("江丰电子",                   "化工"),
    ("晶瑞电材",                   "化工"),
    ("新宙邦",                     "化工"),
    ("天赐材料",                   "化工"),
    ("多氟多",                     "化工"),
    ("天奈科技",                   "化工"),
    ("信德新材",                   "化工"),

    # ── 绿电 ───────────────────────────────────────────────
    ("光伏",                       "绿电"),
    ("光伏组件",                   "绿电"),
    ("光伏逆变器",                 "绿电"),
    ("光伏支架",                   "绿电"),
    ("光伏银浆",                   "绿电"),
    ("光伏硅片",                   "绿电"),
    ("硅料",                       "绿电"),
    ("多晶硅",                     "绿电"),
    ("颗粒硅",                     "绿电"),
    ("HJT电池",                    "绿电"),
    ("TOPCon电池",                 "绿电"),
    ("BC电池",                     "绿电"),
    ("钙钛矿电池",                 "绿电"),
    ("薄膜光伏",                   "绿电"),
    ("晶盛机电",                   "绿电"),
    ("迈为股份",                   "绿电"),
    ("捷佳伟创",                   "绿电"),
    ("奥特维",                     "绿电"),
    ("高测股份",                   "绿电"),
    ("金刚光伏",                   "绿电"),
    ("通威股份",                   "绿电"),
    ("隆基绿能",                   "绿电"),
    ("晶科能源",                   "绿电"),
    ("天合光能",                   "绿电"),
    ("阿特斯",                     "绿电"),
    ("晶澳科技",                   "绿电"),
    ("东方日升",                   "绿电"),
    ("亿晶光电",                   "绿电"),
    ("横店东磁",                   "绿电"),
    ("爱旭股份",                   "绿电"),
    ("钧达股份",                   "绿电"),
    ("福斯特",                     "绿电"),
    ("海优威",                     "绿电"),
    ("固德威",                     "绿电"),
    ("锦浪科技",                   "绿电"),
    ("阳光电源",                   "绿电"),
    ("上能电气",                   "绿电"),
    ("风电",                       "绿电"),
    ("海上风电",                   "绿电"),
    ("风电整机",                   "绿电"),
    ("风电叶片",                   "绿电"),
    ("风电轴承",                   "绿电"),
    ("风电塔筒",                   "绿电"),
    ("金风科技",                   "绿电"),
    ("明阳智能",                   "绿电"),
    ("运达股份",                   "绿电"),
    ("三一重能",                   "绿电"),
    ("电气风电",                   "绿电"),
    ("光伏出海",                   "绿电"),
    ("光伏设备出海",               "绿电"),

    # ── 算电协同 ───────────────────────────────────────────
    ("算电协同",                   "算电协同"),
    ("算力消纳",                   "算电协同"),
    ("算力调度",                   "算电协同"),
    ("绿电算力",                   "算电协同"),
    ("清洁能源算力",               "算电协同"),
    ("算力西移",                   "算电协同"),
    ("PUE",                        "算电协同"),
    ("数据中心能效",               "算电协同"),

    # ── 电力设备 ───────────────────────────────────────────
    ("储能",                       "电力设备"),
    ("电化学储能",                 "电力设备"),
    ("大储",                       "电力设备"),
    ("工商业储能",                 "电力设备"),
    ("户用储能",                   "电力设备"),
    ("储能PCS",                    "电力设备"),
    ("储能BMS",                    "电力设备"),
    ("构网型储能",                 "电力设备"),
    ("高压级联",                   "电力设备"),
    ("充电桩",                     "电力设备"),
    ("换电站",                     "电力设备"),
    ("虚拟电厂",                   "电力设备"),
    ("抽水蓄能",                   "电力设备"),
    ("压缩空气储能",               "电力设备"),
    ("液流电池",                   "电力设备"),
    ("钠离子电池",                 "电力设备"),
    ("全钒液流",                   "电力设备"),
    ("锂电设备",                   "电力设备"),
    ("锂电设备商",                 "电力设备"),
    ("先导智能",                   "电力设备"),
    ("杭可科技",                   "电力设备"),
    ("赢合科技",                   "电力设备"),
    ("利元亨",                     "电力设备"),
    ("先惠技术",                   "电力设备"),
    ("联赢激光",                   "电力设备"),
    ("德龙激光",                   "电力设备"),
    ("纳科诺尔",                   "电力设备"),
    ("宏工科技",                   "电力设备"),
    ("荣旗科技",                   "电力设备"),
    ("招标股份",                   "电力设备"),
    ("锡装股份",                   "电力设备"),
    ("复合铜箔",                   "电力设备"),
    ("复合铝箔",                   "电力设备"),
    ("复合集流体",                 "电力设备"),
    ("宁德时代",                   "电力设备"),
    ("亿纬锂能",                   "电力设备"),
    ("国轩高科",                   "电力设备"),
    ("鹏辉能源",                   "电力设备"),
    ("欣旺达",                     "电力设备"),
    ("派能科技",                   "电力设备"),
    ("禾望电气",                   "电力设备"),
    ("特变电工",                   "电力设备"),
    ("国电南瑞",                   "电力设备"),
    ("许继电气",                   "电力设备"),
    ("平高电气",                   "电力设备"),
    ("中国西电",                   "电力设备"),
    ("思源电气",                   "电力设备"),
    ("中天科技",                   "电力设备"),
    ("亨通光电",                   "电力设备"),
    ("东方电缆",                   "电力设备"),
    ("汇川技术",                   "电力设备"),
]


# ─────────────────────────────────────────────────────────────────────────────
# 数据结构
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class SectorStock:
    code: str
    name: str
    weight: int
    mentions: list[str]


@dataclass
class SectorResult:
    name: str
    total_mentions: int
    stocks: list[SectorStock]


# ─────────────────────────────────────────────────────────────────────────────
# 预编译：一次性正则匹配所有关键词（按长度降序避免短词先匹配）
# ─────────────────────────────────────────────────────────────────────────────

# 按关键词长度降序排列，使长词优先匹配（如 "HBM3" 在 "HBM" 之前）
_SORTED_KEYWORDS: list[tuple[str, str]] = sorted(SECTOR_KEYWORDS, key=lambda x: -len(x[0]))

# 构建单个正则：所有关键词用 | 连接（已按长度降序）
_KW_PATTERN = re.compile("|".join(re.escape(k) for k, _ in _SORTED_KEYWORDS))

# 关键词长度缓存：keyword → len
_KW_LEN: dict[str, int] = {kw: len(kw) for kw, _ in _SORTED_KEYWORDS}

# 上下文窗口半径
WINDOW = 500

# 句子分隔符（按标点切分，保留分隔符本身便于定位）
_SENTENCE_DELIMITER = re.compile(r'[。！？；\n]')


def _split_sentences(text: str) -> list[tuple[int, int, str]]:
    """将文本切分为句子，返回 [(start, end, sentence_text), ...]"""
    sentences = []
    prev = 0
    for m in _SENTENCE_DELIMITER.finditer(text):
        end = m.end()
        sentences.append((prev, end, text[prev:end]))
        prev = end
    if prev < len(text):
        sentences.append((prev, len(text), text[prev:]))
    return sentences


def _sentence_for_position(pos: int,
                            sentences: list[tuple[int, int, str]]) -> int:
    """返回给定位置所属的句子索引（-1 表示未找到）"""
    for i, (s_start, s_end, _) in enumerate(sentences):
        if s_start <= pos < s_end:
            return i
    return -1


def _codes_in_sentences(sentence_idx: int,
                         sentences: list[tuple[int, int, str]],
                         cp: list[tuple[int, str, str]]
                         ) -> list[tuple[str, str]]:
    """返回属于指定句子的股票代码列表"""
    s_start, s_end, _ = sentences[sentence_idx]
    return [(code, name) for pos, code, name in cp
            if s_start <= pos < s_end]


def _scan_keywords(text: str) -> list[tuple[int, int, str, str]]:
    """扫描文本中所有关键词，返回 [(pos, end, keyword, sector), ...] 按 pos 升序"""
    hits = []
    for m in _KW_PATTERN.finditer(text):
        kw = m.group()
        kw_len = _KW_LEN[kw]
        # 从 SECTOR_KEYWORDS 找 sector（SORTED 中同一 kw 可能有重复 sector，取第一个）
        sector = next(s for k, s in _SORTED_KEYWORDS if k == kw)
        hits.append((m.start(), m.start() + kw_len, kw, sector))
    hits.sort(key=lambda x: x[0])
    return hits


def _scan_stock_codes(text: str, stock_df) -> list[tuple[int, str, str]]:
    """返回 [(pos, code, name), ...] 按 pos 升序

    同时支持：
    1. 直接正则找6位数字代码
    2. Trie 扫中文名称（返回名称所在位置，而非代码数字位置）
    """
    from extractors.stock_extractor import _trie, _code_set, _looks_like_date

    positions = []
    seen_codes: set[str] = set()

    # 策略1: 6位数字代码（直接正则）
    for m in re.finditer(r"\d{6}", text):
        code = m.group()
        if code in _code_set and not _looks_like_date(code):
            if code not in seen_codes:
                positions.append((m.start(), code, ""))
                seen_codes.add(code)

    # 策略2: Trie 扫描中文名称 → 用名称位置（非代码数字位置）
    if _trie is not None:
        # Trie.scan 返回匹配到的 code 列表，但不知道位置
        matched_codes = _trie.scan(text)
        name_to_code: dict[str, str] = {}
        if stock_df is not None:
            for _, row in stock_df.iterrows():
                code = str(row["code"])
                name = row.get("name", "")
                if code in matched_codes:
                    name_to_code[name] = code
        # 在文本中定位名称
        for name, code in name_to_code.items():
            if code in seen_codes:
                continue
            try:
                pos = text.index(name)
                positions.append((pos, code, name))
                seen_codes.add(code)
            except ValueError:
                pass

    positions.sort(key=lambda x: x[0])
    return positions


def _window_codes_for_hit(hit_pos: int, hit_end: int,
                           code_positions: list[tuple[int, str, str]]
                           ) -> list[tuple[str, str]]:
    """返回落在 [hit_pos-WINDOW, hit_end+WINDOW] 窗口内的股票代码"""
    lo = hit_pos - WINDOW
    hi = hit_end + WINDOW
    return [(code, name) for pos, code, name in code_positions if lo <= pos <= hi]


def classify_topics(topics: list[dict], stock_df=None) -> list[SectorResult]:
    """对话题列表进行板块分类（句子级精确匹配）

    关键词与股票必须在同一句子内才建立关联。
    """
    from extractors.stock_extractor import _ensure_trie, _looks_like_date

    # 构建一次 Trie（供所有话题复用）
    _ensure_trie(stock_df)

    sector_stocks: dict[str, dict[str, SectorStock]] = {}

    for topic in topics:
        text = topic.get("text", "")
        if not text:
            continue
        weight = topic.get("weight", 1)

        # 预扫描
        kw_hits = _scan_keywords(text)       # [(pos, end, kw, sector)]
        code_pos = _scan_stock_codes(text, stock_df)  # [(pos, code, name)]
        if not kw_hits or not code_pos:
            continue

        # 句子切分（用于句子级匹配）
        sentences = _split_sentences(text)

        # 建立 code → name 映射
        code_to_name = {code: name for pos, code, name in code_pos}

        for hit_pos, hit_end, kw, sector in kw_hits:
            linked_codes: set[str] = set()

            # 句子级精确匹配：关键词与股票必须在同一句子内
            kw_sentence_idx = _sentence_for_position(hit_pos, sentences)
            if kw_sentence_idx >= 0:
                in_sentence = _codes_in_sentences(
                    kw_sentence_idx, sentences, code_pos
                )
                for code, name in in_sentence:
                    linked_codes.add(code)

            # ⚠️ 窗口兜底已移除：避免跨句子误关联
            # 宁可漏掉一些，也不接受窗口带来的大量误报

            if not linked_codes:
                continue

            if sector not in sector_stocks:
                sector_stocks[sector] = {}

            for code in linked_codes:
                name = code_to_name.get(code, "")
                if code not in sector_stocks[sector]:
                    sector_stocks[sector][code] = SectorStock(
                        code=code, name=name, weight=0, mentions=[]
                    )
                sector_stocks[sector][code].weight += weight
                if kw not in sector_stocks[sector][code].mentions:
                    sector_stocks[sector][code].mentions.append(kw)

    results: list[SectorResult] = []
    for sector_name, stocks_map in sector_stocks.items():
        stocks = sorted(stocks_map.values(), key=lambda s: s.weight, reverse=True)
        total = sum(s.weight for s in stocks)
        results.append(SectorResult(
            name=sector_name,
            total_mentions=total,
            stocks=stocks,
        ))

    results.sort(key=lambda r: r.total_mentions, reverse=True)
    return results


# ─────────────────────────────────────────────────────────────────────────────
# Emoji
# ─────────────────────────────────────────────────────────────────────────────

SECTOR_EMOJI: dict[str, str] = {
    "光模块":       "💡",
    "PCB":          "🔲",
    "液冷":         "❄️",
    "存储":         "💾",
    "算力芯片":     "🧠",
    "算力租赁":     "☁️",
    "人形机器人":   "🤖",
    "能源金属":     "⚡",
    "小金属":       "🔩",
    "商业航天":     "🚀",
    "化工":         "🧪",
    "绿电":         "🌞",
    "算电协同":     "⚡",
    "电力设备":     "🔌",
}


def get_sector_emoji(name: str) -> str:
    return SECTOR_EMOJI.get(name, "📊")

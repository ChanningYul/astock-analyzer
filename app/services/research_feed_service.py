"""按日期聚合知识星球帖子，并按板块名称命中或个股映射板块分类。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ResearchItem, Sector, StockProfile, StockSector
from app.services.common import split_codes


SH_TZ = ZoneInfo('Asia/Shanghai')

PRIORITY_MAP: dict[tuple[str, str], int] = {
    ('topic_classifier', 'concept'): 300,
    ('akshare_concept', 'concept'): 210,
    ('tushare_concept', 'concept'): 200,
    ('akshare_industry', 'industry'): 110,
    ('tushare_industry', 'industry'): 100,
}


def _naive_bounds_for_sh_calendar_day(cal: date) -> tuple[datetime, datetime]:
    day_start_sh = datetime.combine(cal, time.min, tzinfo=SH_TZ)
    day_end_sh = day_start_sh + timedelta(days=1)
    lo = day_start_sh.astimezone(timezone.utc).replace(tzinfo=None)
    hi = day_end_sh.astimezone(timezone.utc).replace(tzinfo=None)
    return lo, hi


def parse_calendar_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def sh_today() -> date:
    return datetime.now(SH_TZ).date()


def list_research_items_for_day(session: Session, cal: date) -> list[ResearchItem]:
    lo, hi = _naive_bounds_for_sh_calendar_day(cal)
    return list(
        session.execute(
            select(ResearchItem)
            .where(ResearchItem.published_at.isnot(None))
            .where(ResearchItem.published_at >= lo)
            .where(ResearchItem.published_at < hi)
            .order_by(ResearchItem.published_at.desc())
        )
        .scalars()
        .all()
    )


def _sectors_sorted_for_match(session: Session) -> list[Sector]:
    rows = session.execute(select(Sector)).scalars().all()
    rows.sort(key=lambda s: (-len(s.name or ''), s.name or ''))
    return rows


def _bulk_primary_sector_for_stocks(session: Session, codes: list[str]) -> dict[str, tuple[str, str]]:
    if not codes:
        return {}
    rows = session.execute(
        select(StockSector.stock_code, Sector.sector_id, Sector.name, StockSector.source, StockSector.relation_type).join(
            Sector, Sector.sector_id == StockSector.sector_id
        ).where(StockSector.stock_code.in_(codes))
    ).all()
    ranked: dict[str, tuple[int, str, str]] = {}
    for stock_code, sector_id, name, source, relation_type in rows:
        prio = PRIORITY_MAP.get((source or '', relation_type or ''), 0)
        current = ranked.get(stock_code)
        if current is None or prio > current[0]:
            ranked[stock_code] = (prio, sector_id, name or sector_id)
    return {code: (v[1], v[2]) for code, v in ranked.items()}


def _bulk_stock_names(session: Session, codes: list[str]) -> dict[str, str]:
    if not codes:
        return {}
    profiles = session.execute(select(StockProfile).where(StockProfile.code.in_(codes))).scalars().all()
    return {p.code: p.name or p.code for p in profiles}


def classify_item_sectors(
    item: ResearchItem, sectors_ordered: list[Sector], primary_by_code: dict[str, tuple[str, str]]
) -> list[tuple[str, str, str]]:
    """返回 (sector_id, sector_name, reason_tag)，reason_tag 为 direct 或 stock:代码。"""
    text = f'{item.title or ""}\n{item.content or ""}'
    seen: dict[str, str] = {}
    for sector in sectors_ordered:
        name = (sector.name or '').strip()
        if len(name) < 2:
            continue
        if name in text:
            seen[sector.sector_id] = 'direct'

    for code in split_codes(item.stock_codes):
        pair = primary_by_code.get(code)
        if pair is None:
            continue
        sid, sname = pair
        if sid not in seen:
            seen[sid] = f'stock:{code}'

    sid_to_name = {s.sector_id: (s.name or s.sector_id) for s in sectors_ordered}
    return [(sid, sid_to_name.get(sid, sid), tag) for sid, tag in seen.items()]


def build_daily_classification(session: Session, *, cal: date) -> tuple[
    list[ResearchItem],
    list[dict],
    list[dict],
    dict[str, list[tuple[str, str, str]]],
    dict[str, str],
]:
    items = list_research_items_for_day(session, cal)
    sectors_ordered = _sectors_sorted_for_match(session)
    all_codes: set[str] = set()
    for item in items:
        all_codes.update(split_codes(item.stock_codes))
    codes_list = list(all_codes)
    primary_by_code = _bulk_primary_sector_for_stocks(session, codes_list)
    names_by_code = _bulk_stock_names(session, codes_list)

    sector_buckets: dict[str, dict[str, object]] = {}
    stock_buckets: dict[str, dict[str, object]] = {}
    item_sector_tags: dict[str, list[tuple[str, str, str]]] = {}

    def touch_sector_bucket(sid: str, label: str, published_at: datetime | None) -> None:
        bucket = sector_buckets.setdefault(
            sid, {'key': sid, 'label': label, 'last_published_at': None, 'post_count': 0}
        )
        bucket['post_count'] = int(bucket['post_count']) + 1
        lp = bucket['last_published_at']
        if published_at and (lp is None or published_at > lp):
            bucket['last_published_at'] = published_at

    def touch_stock_bucket(code: str, published_at: datetime | None) -> None:
        label = names_by_code.get(code, code)
        bucket = stock_buckets.setdefault(
            code, {'key': code, 'label': label, 'last_published_at': None, 'post_count': 0}
        )
        bucket['post_count'] = int(bucket['post_count']) + 1
        lp = bucket['last_published_at']
        if published_at and (lp is None or published_at > lp):
            bucket['last_published_at'] = published_at

    for item in items:
        combos = classify_item_sectors(item, sectors_ordered, primary_by_code)
        item_sector_tags[item.item_id] = combos
        for sid, lbl, _tag in combos:
            touch_sector_bucket(sid, lbl, item.published_at)
        for code in split_codes(item.stock_codes):
            touch_stock_bucket(code, item.published_at)

    def bucket_sort(lst: list[dict]) -> list[dict]:
        def keyfn(b):
            lp = b.get('last_published_at')
            ts = lp.timestamp() if isinstance(lp, datetime) else 0
            pc = int(b['post_count'])
            # 同一时间轴下先看最近帖子时间，再看当日命中条数
            return (-ts, -pc)

        return sorted(lst, key=keyfn)

    sectors_out = bucket_sort(list(sector_buckets.values()))
    stocks_out = bucket_sort(list(stock_buckets.values()))

    for b in sectors_out + stocks_out:
        lp = b.get('last_published_at')
        b['last_published_at'] = lp.isoformat() if isinstance(lp, datetime) else None

    return items, sectors_out, stocks_out, item_sector_tags, names_by_code


def serialize_item_public(item: ResearchItem) -> dict:
    codes = split_codes(item.stock_codes)
    return {
        'item_id': item.item_id,
        'title': item.title or '',
        'content': item.content or '',
        'published_at': item.published_at.isoformat() if item.published_at else None,
        'group_name': item.group_name or '',
        'stock_codes': codes,
    }


def daily_meta_payload(session: Session, *, cal: date) -> dict:
    _items, sectors_list, stocks_list, _tags, _names = build_daily_classification(session, cal=cal)
    return {
        'date': cal.isoformat(),
        'sectors': sectors_list,
        'stocks': stocks_list,
    }


def daily_posts_payload(
    session: Session,
    *,
    cal: date,
    group_by: str,
    bucket_key: str,
) -> dict:
    _, _s, _k, item_sector_tags, names_by_code = build_daily_classification(session, cal=cal)
    items = list_research_items_for_day(session, cal)

    gb = group_by.strip().lower()
    filtered_with_meta: list[tuple[ResearchItem, list[str]]] = []

    for item in items:
        if gb == 'stock':
            if bucket_key not in split_codes(item.stock_codes):
                continue
            filtered_with_meta.append((item, ['mentioned_stock']))
            continue

        combos = item_sector_tags.get(item.item_id, [])
        tags: list[str] = []
        for sid, lbl, rtag in combos:
            if sid == bucket_key or lbl == bucket_key:
                if rtag.startswith('stock:'):
                    tags.append(f"via_stock={rtag.replace('stock:', '')}")
                elif rtag == 'direct':
                    tags.append('sector_name')
        if tags:
            filtered_with_meta.append((item, tags))

    filtered_with_meta.sort(key=lambda pair: pair[0].published_at or datetime.min, reverse=True)

    out_items = []
    for item, ms in filtered_with_meta:
        payload = serialize_item_public(item)
        codes = payload['stock_codes']
        payload['stock_codes_detail'] = [{'code': c, 'name': names_by_code.get(c, c)} for c in codes]
        payload['match_sources'] = ms
        out_items.append(payload)

    return {'date': cal.isoformat(), 'group_by': gb, 'key': bucket_key, 'items': out_items}

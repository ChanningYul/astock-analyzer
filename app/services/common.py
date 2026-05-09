from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models import SyncSetting


def utc_now() -> datetime:
    return datetime.utcnow()


def make_id(prefix: str) -> str:
    return f'{prefix}_{uuid.uuid4().hex[:24]}'


def get_setting(session: Session, key: str, default: str = '') -> str:
    item = session.get(SyncSetting, key)
    return item.value if item else default


def set_setting(session: Session, key: str, value: str) -> None:
    item = session.get(SyncSetting, key)
    if item is None:
        item = SyncSetting(key=key, value=value)
        session.add(item)
    else:
        item.value = value
    session.flush()


def parse_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.replace('Z', '+00:00')
    for candidate in (text, text.replace('/', '-')):
        try:
            value = datetime.fromisoformat(candidate)
            if value.tzinfo is not None:
                return value.astimezone(timezone.utc).replace(tzinfo=None)
            return value
        except ValueError:
            continue
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def split_codes(raw: str) -> list[str]:
    if not raw:
        return []
    return [item for item in raw.split(',') if item]


def join_codes(codes: list[str]) -> str:
    return ','.join(sorted(set(codes)))

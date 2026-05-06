from __future__ import annotations

import io
import json
import sqlite3
from datetime import timedelta

import pandas as pd
import qrcode
import qrcode.image.svg
import requests
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import AuthSession, ResearchItem, StockProfile, ZsxqGroup
from app.services.common import get_setting, join_codes, json_dumps, make_id, parse_datetime, set_setting, utc_now
from extractors.stock_extractor import clear_trie, extract_stock_codes


class ZsxqService:
    BASE_URL = 'https://api.zsxq.com'

    def __init__(self, session: Session):
        self.session = session

    def get_token(self) -> str:
        return get_setting(self.session, 'zsxq.token', settings.zsxq_token)

    def set_token(self, token: str) -> None:
        set_setting(self.session, 'zsxq.token', token.strip())
        set_setting(self.session, 'zsxq.token_status', 'configured')
        self.session.commit()

    def get_status(self) -> dict:
        token = self.get_token()
        last_group = self.session.execute(select(ZsxqGroup).order_by(desc(ZsxqGroup.last_synced_at))).scalars().first()
        return {
            'configured': bool(token),
            'token_preview': f'***{token[-4:]}' if token else '',
            'token_status': get_setting(self.session, 'zsxq.token_status', 'missing' if not token else 'configured'),
            'login_required': get_setting(self.session, 'zsxq.token_status', 'missing') in {'missing', 'expired'},
            'last_synced_at': last_group.last_synced_at.isoformat() if last_group and last_group.last_synced_at else None,
        }

    def create_login_session(self) -> dict:
        session_id = make_id('login')
        # 二维码指向引导页，用户扫码后看到步骤说明和 token 提交表单
        guide_path = f'/api/zsxq/login/guide/{session_id}'
        image = qrcode.make(guide_path, image_factory=qrcode.image.svg.SvgImage, box_size=8)
        buffer = io.BytesIO()
        image.save(buffer)
        session = AuthSession(
            session_id=session_id,
            session_type='zsxq_qr',
            qr_content=guide_path,
            login_url=settings.zsxq_login_url,
            status='pending',
            expires_at=utc_now() + timedelta(minutes=10),
        )
        self.session.add(session)
        self.session.commit()
        return {
            'session_id': session_id,
            'login_url': settings.zsxq_login_url,
            'guide_path': guide_path,
            'qr_svg': buffer.getvalue().decode('utf-8'),
            'status': 'pending',
            'expires_at': session.expires_at.isoformat() if session.expires_at else None,
            'instructions': [
                '用手机扫描二维码，打开 Token 获取引导页。',
                '在引导页中打开知识星球网页版并登录。',
                '登录后获取 Cookie 中的 zsxq_access_token 并粘贴提交。',
            ],
        }

    def _headers(self, token: str) -> dict:
        return {
            'Cookie': f'zsxq_access_token={token}',
            'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
            'Origin': 'https://wx.zsxq.com',
            'Referer': 'https://wx.zsxq.com/',
        }

    def _api_get(self, path: str, params: dict | None = None) -> dict:
        token = self.get_token()
        if not token:
            raise RuntimeError('缺少知识星球 token')
        response = requests.get(
            f'{self.BASE_URL}{path}',
            headers=self._headers(token),
            params=params or {},
            timeout=20,
        )
        if response.status_code == 401:
            set_setting(self.session, 'zsxq.token_status', 'expired')
            self.session.commit()
            raise RuntimeError('知识星球 token 已过期')
        response.raise_for_status()
        payload = response.json()
        set_setting(self.session, 'zsxq.token_status', 'valid')
        self.session.flush()
        return payload.get('resp_data', {})

    def refresh_groups_from_api(self) -> list[dict]:
        data = self._api_get('/v2/groups')
        groups = []
        for raw_group in data.get('groups', []):
            group_id = int(raw_group.get('group_id', 0))
            if not group_id:
                continue
            group = self.session.get(ZsxqGroup, group_id)
            if group is None:
                group = ZsxqGroup(group_id=group_id, enabled=True, weight=1)
                self.session.add(group)
            group.name = raw_group.get('name', '')
            group.group_type = raw_group.get('type', '')
            group.member_count = int(raw_group.get('statistics', {}).get('members', {}).get('count', 0) or 0)
            groups.append(
                {
                    'group_id': group_id,
                    'name': group.name,
                    'group_type': group.group_type,
                    'member_count': group.member_count,
                    'enabled': group.enabled,
                    'weight': group.weight,
                }
            )
        self.session.commit()
        return groups

    def save_group_configs(self, items: list[dict]) -> list[dict]:
        for payload in items:
            group = self.session.get(ZsxqGroup, payload['group_id'])
            if group is None:
                group = ZsxqGroup(group_id=payload['group_id'])
                self.session.add(group)
            group.name = payload.get('name', group.name)
            group.group_type = payload.get('group_type', group.group_type)
            group.enabled = bool(payload.get('enabled', group.enabled))
            group.weight = int(payload.get('weight', group.weight or 1))
        self.session.commit()
        return self.list_groups()

    def list_groups(self) -> list[dict]:
        groups = self.session.execute(select(ZsxqGroup).order_by(desc(ZsxqGroup.enabled), ZsxqGroup.group_id)).scalars().all()
        return [
            {
                'group_id': item.group_id,
                'name': item.name,
                'group_type': item.group_type,
                'enabled': item.enabled,
                'weight': item.weight,
                'member_count': item.member_count,
                'last_synced_at': item.last_synced_at.isoformat() if item.last_synced_at else None,
            }
            for item in groups
        ]

    def _load_stock_df(self) -> pd.DataFrame | None:
        profiles = self.session.execute(select(StockProfile)).scalars().all()
        if profiles:
            clear_trie()
            return pd.DataFrame([{'code': item.code, 'name': item.name} for item in profiles if item.name])
        return None

    def _parse_topic(self, raw_topic: dict) -> dict | None:
        topic_id = int(raw_topic.get('topic_id', 0))
        if not topic_id:
            return None
        group_info = raw_topic.get('group') or {}
        group_id = int(raw_topic.get('group_id') or group_info.get('group_id') or 0)
        texts: list[str] = []
        for key in ('talk', 'question', 'answer'):
            block = raw_topic.get(key)
            if isinstance(block, dict):
                texts.append(str(block.get('text', '')))
            elif isinstance(block, list):
                texts.extend(str(item.get('text', '')) for item in block if isinstance(item, dict))
        if raw_topic.get('text'):
            texts.append(str(raw_topic['text']))
        content = "\n".join(text for text in texts if text).strip()
        return {
            'topic_id': topic_id,
            'group_id': group_id,
            'group_name': group_info.get('name', ''),
            'created_at': raw_topic.get('create_time') or raw_topic.get('created_at') or '',
            'content': content,
            'raw_json': raw_topic,
        }

    def _upsert_research_item(self, payload: dict, stock_df: pd.DataFrame | None, weight: int = 1) -> None:
        item_id = f'zsxq_{payload["topic_id"]}'
        item = self.session.get(ResearchItem, item_id)
        if item is None:
            item = ResearchItem(item_id=item_id, source='zsxq', source_item_id=str(payload['topic_id']))
            self.session.add(item)
        codes = extract_stock_codes(payload['content'], stock_df) if stock_df is not None else []
        title = payload['content'].replace("\n", ' ').strip()[:80] if payload['content'] else f'主题 {payload["topic_id"]}'
        item.group_id = payload['group_id']
        item.group_name = payload['group_name']
        item.title = title
        item.content = payload['content']
        item.published_at = parse_datetime(payload['created_at'])
        item.stock_codes = join_codes(codes)
        item.raw_json = json_dumps(payload['raw_json'])

        group = self.session.get(ZsxqGroup, payload['group_id'])
        if group is None:
            group = ZsxqGroup(group_id=payload['group_id'], enabled=True, weight=weight, name=payload['group_name'])
            self.session.add(group)
        group.name = payload['group_name'] or group.name
        group.last_synced_at = utc_now()

    def _sync_topics_from_api(self, days: int = 7) -> int:
        groups = self.session.execute(select(ZsxqGroup).where(ZsxqGroup.enabled.is_(True))).scalars().all()
        if not groups:
            self.refresh_groups_from_api()
            groups = self.session.execute(select(ZsxqGroup).where(ZsxqGroup.enabled.is_(True))).scalars().all()
        cutoff = utc_now() - timedelta(days=days)
        stock_df = self._load_stock_df()
        total = 0
        for group in groups:
            end_time = None
            while True:
                params = {'scope': 'all', 'count': '20'}
                if end_time:
                    params['end_time'] = end_time
                data = self._api_get(f'/v2/groups/{group.group_id}/topics', params)
                topics = data.get('topics', [])
                if not topics:
                    break
                stop = False
                for raw_topic in topics:
                    parsed = self._parse_topic(raw_topic)
                    if parsed is None:
                        continue
                    created_at = parse_datetime(parsed['created_at'])
                    if created_at and created_at < cutoff:
                        stop = True
                        break
                    self._upsert_research_item(parsed, stock_df, weight=group.weight)
                    total += 1
                last_create_time = topics[-1].get('create_time')
                if stop or not last_create_time or last_create_time == end_time:
                    break
                end_time = last_create_time
        self.session.commit()
        return total

    def _import_from_legacy_sqlite(self, days: int = 30) -> int:
        if not settings.legacy_zsxq_db_path.exists():
            return 0
        connection = sqlite3.connect(settings.legacy_zsxq_db_path)
        connection.row_factory = sqlite3.Row
        cutoff = (utc_now() - timedelta(days=days)).strftime('%Y-%m-%d')
        rows = connection.execute(
            'SELECT topic_id, group_id, created_at, raw FROM topics WHERE created_at >= ? ORDER BY created_at DESC',
            (cutoff,),
        ).fetchall()
        connection.close()
        stock_df = self._load_stock_df()
        total = 0
        for row in rows:
            raw_topic = json.loads(row['raw'])
            parsed = self._parse_topic(raw_topic)
            if parsed is None:
                continue
            self._upsert_research_item(parsed, stock_df)
            total += 1
        self.session.commit()
        return total

    def sync_topics(self, days: int = 7) -> dict:
        imported = 0
        error = ''
        token = self.get_token()
        if token:
            try:
                imported = self._sync_topics_from_api(days=days)
            except Exception as exc:
                error = str(exc)
        if imported == 0:
            imported = self._import_from_legacy_sqlite(days=max(days, 30))
        return {'count': imported, 'error': error}

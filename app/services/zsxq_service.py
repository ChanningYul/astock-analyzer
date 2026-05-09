from __future__ import annotations

import base64
import io
import json
import logging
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


logger = logging.getLogger(__name__)


class ZsxqService:
    BASE_URL = 'https://api.zsxq.com'

    def __init__(self, session: Session):
        self.session = session

    def _get_or_create_group(self, group_id: int, *, cache: dict[int, ZsxqGroup] | None = None) -> ZsxqGroup:
        if cache is not None and group_id in cache:
            return cache[group_id]
        group = self.session.get(ZsxqGroup, group_id)
        if group is None:
            group = next(
                (obj for obj in self.session.new if isinstance(obj, ZsxqGroup) and obj.group_id == group_id),
                None,
            )
        if group is None:
            group = ZsxqGroup(group_id=group_id)
            self.session.add(group)
        if cache is not None:
            cache[group_id] = group
        return group

    def _get_or_create_research_item(self, item_id: str, source_item_id: str) -> ResearchItem:
        cache = getattr(self, '_research_item_sync_cache', None)
        if cache is not None and item_id in cache:
            return cache[item_id]
        item = self.session.get(ResearchItem, item_id)
        if item is None:
            item = self.session.execute(
                select(ResearchItem).where(ResearchItem.source_item_id == source_item_id)
            ).scalar_one_or_none()
        if item is None:
            item = next(
                (obj for obj in self.session.new if isinstance(obj, ResearchItem) and obj.item_id == item_id),
                None,
            )
        if item is None:
            item = ResearchItem(item_id=item_id, source='zsxq', source_item_id=source_item_id)
            self.session.add(item)
        if cache is not None:
            cache[item_id] = item
        return item

    def get_token(self) -> str:
        return get_setting(self.session, 'zsxq.token', settings.zsxq_token)

    def set_token(self, token: str) -> None:
        set_setting(self.session, 'zsxq.token', token.strip())
        set_setting(self.session, 'zsxq.token_status', 'configured')
        self.session.commit()

    @staticmethod
    def _looks_like_sqlite(path) -> bool:
        try:
            with open(path, 'rb') as handle:
                return handle.read(16) == b'SQLite format 3\x00'
        except OSError:
            return False

    def _resolve_legacy_sqlite_path(self):
        configured = settings.legacy_zsxq_db_path
        candidates = [configured]
        if configured.suffix != '.db':
            candidates.append(configured.with_suffix('.db'))

        for candidate in candidates:
            if candidate.exists() and self._looks_like_sqlite(candidate):
                return candidate
        return None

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

    def create_login_session(self, public_base_url: str) -> dict:
        session_id = make_id('login')
        # 二维码指向引导页，用户扫码后看到步骤说明和 token 提交表单
        guide_path = f'/api/zsxq/login/guide/{session_id}'
        guide_url = f'{public_base_url.rstrip("/")}{guide_path}'
        image = qrcode.make(guide_url, image_factory=qrcode.image.svg.SvgImage, box_size=8)
        buffer = io.BytesIO()
        image.save(buffer)
        qr_svg = buffer.getvalue().decode('utf-8')
        qr_data_url = f'data:image/svg+xml;base64,{base64.b64encode(qr_svg.encode("utf-8")).decode("ascii")}'
        session = AuthSession(
            session_id=session_id,
            session_type='zsxq_qr',
            qr_content=guide_url,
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
            'guide_url': guide_url,
            'qr_svg': qr_svg,
            'qr_data_url': qr_data_url,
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
        logger.info('请求知识星球接口: path=%s params=%s', path, params or {})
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
        logger.info('知识星球接口请求完成: path=%s status=%s', path, response.status_code)
        return payload.get('resp_data', {})

    def refresh_groups_from_api(self) -> list[dict]:
        try:
            logger.info('开始刷新知识星球分组列表')
            data = self._api_get('/v2/groups')
            groups = []
            group_cache: dict[int, ZsxqGroup] = {}
            for raw_group in data.get('groups', []):
                group_id = int(raw_group.get('group_id', 0))
                if not group_id:
                    continue
                group = self._get_or_create_group(group_id, cache=group_cache)
                if group.created_at is None:
                    group.enabled = True
                    group.weight = 1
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
            logger.info('知识星球分组刷新完成: count=%s', len(groups))
            return groups
        except Exception:
            self.session.rollback()
            logger.exception('刷新知识星球分组失败')
            raise

    def save_group_configs(self, items: list[dict]) -> list[dict]:
        try:
            logger.info('开始保存知识星球分组配置: count=%s', len(items))
            group_cache: dict[int, ZsxqGroup] = {}
            for payload in items:
                group = self._get_or_create_group(payload['group_id'], cache=group_cache)
                group.name = payload.get('name', group.name)
                group.group_type = payload.get('group_type', group.group_type)
                group.enabled = bool(payload.get('enabled', group.enabled))
                group.weight = int(payload.get('weight', group.weight or 1))
            self.session.commit()
            logger.info('知识星球分组配置保存完成')
            return self.list_groups()
        except Exception:
            self.session.rollback()
            logger.exception('保存知识星球分组配置失败')
            raise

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
        item = self._get_or_create_research_item(item_id, str(payload['topic_id']))
        codes = extract_stock_codes(payload['content'], stock_df) if stock_df is not None else []
        title = payload['content'].replace("\n", ' ').strip()[:80] if payload['content'] else f'主题 {payload["topic_id"]}'
        item.group_id = payload['group_id']
        item.group_name = payload['group_name']
        item.title = title
        item.content = payload['content']
        item.published_at = parse_datetime(payload['created_at'])
        item.stock_codes = join_codes(codes)
        item.raw_json = json_dumps(payload['raw_json'])

        group = self._get_or_create_group(payload['group_id'])
        if not group.name:
            group.weight = weight
        group.name = payload['group_name'] or group.name
        group.last_synced_at = utc_now()

    def _sync_topics_from_api(self, days: int = 7) -> int:
        try:
            logger.info('开始通过知识星球 API 同步话题: days=%s', days)
            groups = self.session.execute(select(ZsxqGroup).where(ZsxqGroup.enabled.is_(True))).scalars().all()
            if not groups:
                self.refresh_groups_from_api()
                groups = self.session.execute(select(ZsxqGroup).where(ZsxqGroup.enabled.is_(True))).scalars().all()
            logger.info('待同步知识星球分组数: %s', len(groups))
            cutoff = utc_now() - timedelta(days=days)
            stock_df = self._load_stock_df()
            total = 0
            self._research_item_sync_cache: dict[str, ResearchItem] = {}
            for group in groups:
                logger.info('开始同步分组话题: group_id=%s name=%s', group.group_id, group.name)
                end_time = None
                group_count = 0
                page_count = 0
                while True:
                    params = {'scope': 'all', 'count': '20'}
                    if end_time:
                        params['end_time'] = end_time
                    data = self._api_get(f'/v2/groups/{group.group_id}/topics', params)
                    topics = data.get('topics', [])
                    if not topics:
                        break
                    page_count += 1
                    logger.info('分组话题分页抓取: group_id=%s page=%s fetched=%s', group.group_id, page_count, len(topics))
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
                        group_count += 1
                    last_create_time = topics[-1].get('create_time')
                    if stop or not last_create_time or last_create_time == end_time:
                        break
                    end_time = last_create_time
                logger.info('分组话题同步完成: group_id=%s name=%s imported=%s pages=%s', group.group_id, group.name, group_count, page_count)
            self.session.commit()
            logger.info('知识星球 API 同步完成: total=%s', total)
            return total
        except Exception:
            self.session.rollback()
            logger.exception('通过知识星球 API 同步话题失败')
            raise
        finally:
            if hasattr(self, '_research_item_sync_cache'):
                del self._research_item_sync_cache

    def _import_from_legacy_sqlite(self, days: int = 30) -> int:
        sqlite_path = self._resolve_legacy_sqlite_path()
        if sqlite_path is None:
            logger.info('未找到可用的旧知识星球 SQLite 数据库，跳过导入')
            return 0
        logger.info('开始从旧 SQLite 导入知识星球数据: path=%s days=%s', sqlite_path, days)
        connection = sqlite3.connect(sqlite_path)
        connection.row_factory = sqlite3.Row
        cutoff = (utc_now() - timedelta(days=days)).strftime('%Y-%m-%d')
        rows = connection.execute(
            'SELECT topic_id, group_id, created_at, raw FROM topics WHERE created_at >= ? ORDER BY created_at DESC',
            (cutoff,),
        ).fetchall()
        connection.close()
        stock_df = self._load_stock_df()
        total = 0
        self._research_item_sync_cache: dict[str, ResearchItem] = {}
        try:
            for row in rows:
                raw_topic = json.loads(row['raw'])
                parsed = self._parse_topic(raw_topic)
                if parsed is None:
                    continue
                self._upsert_research_item(parsed, stock_df)
                total += 1
        finally:
            del self._research_item_sync_cache
        self.session.commit()
        logger.info('旧 SQLite 导入完成: imported=%s', total)
        return total

    def sync_topics(self, days: int = 7) -> dict:
        imported = 0
        error = ''
        token = self.get_token()
        logger.info('开始同步知识星球数据: days=%s token_configured=%s', days, bool(token))
        if token:
            try:
                imported = self._sync_topics_from_api(days=days)
            except Exception as exc:
                self.session.rollback()
                error = str(exc)
                logger.warning('知识星球 API 同步失败，准备尝试旧库导入: error=%s', error)
        if imported == 0:
            try:
                imported = self._import_from_legacy_sqlite(days=max(days, 30))
            except Exception as exc:
                self.session.rollback()
                error = str(exc)
                logger.exception('旧 SQLite 导入失败')
        logger.info('知识星球同步结束: imported=%s error=%s', imported, error or '')
        return {'count': imported, 'error': error}

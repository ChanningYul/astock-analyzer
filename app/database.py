from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings


engine = create_engine(settings.database_url, future=True, poolclass=NullPool)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
Base = declarative_base()


def _get_column_type(conn, table_name: str, column_name: str) -> str | None:
    return conn.execute(
        text(
            '''
            SELECT data_type
            FROM information_schema.columns
            WHERE table_name = :table_name AND column_name = :column_name
            '''
        ),
        {'table_name': table_name, 'column_name': column_name},
    ).scalar_one_or_none()


def _rebuild_zsxq_groups_with_bigint(conn) -> None:
    conn.execute(text('DROP TABLE IF EXISTS zsxq_groups__migrated'))
    conn.execute(
        text(
            '''
            CREATE TABLE zsxq_groups__migrated (
                group_id BIGINT NOT NULL,
                name VARCHAR,
                group_type VARCHAR,
                weight INTEGER,
                enabled BOOLEAN,
                member_count INTEGER,
                last_synced_at TIMESTAMP,
                created_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP NOT NULL,
                PRIMARY KEY (group_id)
            )
            '''
        )
    )
    conn.execute(
        text(
            '''
            INSERT INTO zsxq_groups__migrated (
                group_id, name, group_type, weight, enabled,
                member_count, last_synced_at, created_at, updated_at
            )
            SELECT
                CAST(group_id AS BIGINT), name, group_type, weight, enabled,
                member_count, last_synced_at, created_at, updated_at
            FROM zsxq_groups
            '''
        )
    )
    conn.execute(text('DROP TABLE zsxq_groups'))
    conn.execute(text('ALTER TABLE zsxq_groups__migrated RENAME TO zsxq_groups'))


def _rebuild_research_items_with_bigint(conn) -> None:
    conn.execute(text('DROP TABLE IF EXISTS research_items__migrated'))
    conn.execute(
        text(
            '''
            CREATE TABLE research_items__migrated (
                item_id VARCHAR NOT NULL,
                source VARCHAR,
                source_item_id VARCHAR UNIQUE,
                group_id BIGINT,
                group_name VARCHAR,
                title VARCHAR,
                content VARCHAR,
                published_at TIMESTAMP,
                stock_codes VARCHAR,
                raw_json VARCHAR,
                created_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP NOT NULL,
                PRIMARY KEY (item_id)
            )
            '''
        )
    )
    conn.execute(
        text(
            '''
            INSERT INTO research_items__migrated (
                item_id, source, source_item_id, group_id, group_name,
                title, content, published_at, stock_codes, raw_json,
                created_at, updated_at
            )
            SELECT
                item_id, source, source_item_id, CAST(group_id AS BIGINT), group_name,
                title, content, published_at, stock_codes, raw_json,
                created_at, updated_at
            FROM research_items
            '''
        )
    )
    conn.execute(text('DROP TABLE research_items'))
    conn.execute(text('ALTER TABLE research_items__migrated RENAME TO research_items'))
    conn.execute(text('CREATE INDEX IF NOT EXISTS ix_research_items_source ON research_items(source)'))
    conn.execute(text('CREATE INDEX IF NOT EXISTS ix_research_items_published_at ON research_items(published_at)'))


def _ensure_sectors_data_source_sync_column(conn) -> None:
    if _get_column_type(conn, 'sectors', 'akshare_cons_synced_at') is None:
        conn.execute(text('ALTER TABLE sectors ADD COLUMN akshare_cons_synced_at TIMESTAMP'))


def _drop_legacy_news_table(conn) -> None:
    conn.execute(text('DROP TABLE IF EXISTS news_items'))


def _ensure_bigint_columns() -> None:
    with engine.begin() as conn:
        zsxq_group_id_type = _get_column_type(conn, 'zsxq_groups', 'group_id')
        if zsxq_group_id_type and str(zsxq_group_id_type).upper() in {'INTEGER', 'INT', 'INT4', 'INT32'}:
            _rebuild_zsxq_groups_with_bigint(conn)

        research_group_id_type = _get_column_type(conn, 'research_items', 'group_id')
        if research_group_id_type and str(research_group_id_type).upper() in {'INTEGER', 'INT', 'INT4', 'INT32'}:
            _rebuild_research_items_with_bigint(conn)

        _ensure_sectors_data_source_sync_column(conn)
        _drop_legacy_news_table(conn)


def init_db() -> None:
    from app import models as _models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _ensure_bigint_columns()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

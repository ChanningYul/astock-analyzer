from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


_ENV_PATTERN = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)=(.*)$')


def load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ENV_PATTERN.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        os.environ.setdefault(key, value)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_env_file(PROJECT_ROOT / '.env')


@dataclass(slots=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    log_dir: Path = Path(os.environ.get('ASTOCK_LOG_DIR', PROJECT_ROOT / 'log'))
    data_dir: Path = Path(os.environ.get('ASTOCK_DATA_DIR', PROJECT_ROOT / 'data'))
    duckdb_path: Path = Path(os.environ.get('ASTOCK_DUCKDB_PATH', PROJECT_ROOT / 'data' / 'astock.duckdb'))
    legacy_zsxq_db_path: Path = Path(
        os.environ.get('LEGACY_ZSXQ_DB_PATH', PROJECT_ROOT / 'data' / 'quantaly.db')
    )
    frontend_dir: Path = PROJECT_ROOT / 'frontend'
    zsxq_login_url: str = os.environ.get('ZSXQ_LOGIN_URL', 'https://wx.zsxq.com/')
    zsxq_token: str = os.environ.get('ZSXQ_TOKEN', '')
    llm_api_key: str = os.environ.get('LLM_API_KEY', os.environ.get('ZHIPU_API_KEY', ''))
    llm_api_url: str = os.environ.get('LLM_API_URL', 'https://open.bigmodel.cn/api/paas/v4/chat/completions')
    llm_model_name: str = os.environ.get('LLM_MODEL_NAME', 'glm-5.1')
    zhipu_api_key: str = os.environ.get('ZHIPU_API_KEY', '')
    # AKShare 东方财富板块成分股增量同步：超过该间隔才重新拉取成分（小时）。<=0 表示每次都拉全量成分。
    akshare_sector_ttl_hours: float = float(
        os.environ.get('ASTOCK_AKSHARE_SECTOR_TTL_HOURS', os.environ.get('ASTOCK_TUSHARE_SECTOR_TTL_HOURS', '24'))
    )

    @property
    def database_url(self) -> str:
        return f'duckdb:///{self.duckdb_path}'


settings = Settings()
settings.log_dir.mkdir(parents=True, exist_ok=True)
settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.duckdb_path.parent.mkdir(parents=True, exist_ok=True)

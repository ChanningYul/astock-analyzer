from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config import settings


def configure_logging(level: int = logging.INFO) -> None:
    """配置根日志：终端 + 项目根目录 log/app.log（轮转）。"""
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    log_path = settings.log_dir / 'app.log'
    resolved = str(log_path.resolve())

    fmt = logging.Formatter('%(asctime)s [%(name)s] %(levelname)s: %(message)s')
    root = logging.getLogger()
    root.setLevel(level)

    for h in root.handlers:
        if isinstance(h, RotatingFileHandler) and getattr(h, 'baseFilename', None) == resolved:
            break
    else:
        fh = RotatingFileHandler(log_path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding='utf-8')
        fh.setFormatter(fmt)
        root.addHandler(fh)

    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)

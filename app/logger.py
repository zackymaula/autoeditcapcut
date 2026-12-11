"""Logging configuration with rotating file handler and optional UI callback."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Optional


class CallbackLogHandler(logging.Handler):
    """Forward formatted log records to a thread-safe GUI/listener callback."""

    def __init__(self, callback: Callable[[str], None]) -> None:
        super().__init__()
        self._callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self._callback(msg)
        except Exception:
            self.handleError(record)


def setup_logging(
    log_dir: Path,
    ui_callback: Optional[Callable[[str], None]] = None,
    level: int = logging.INFO,
) -> logging.Logger:
    """Configure application-wide logger writing to file and optional callback."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "capcut_auto_editor.log"

    logger = logging.getLogger("capcut_auto_editor")
    logger.setLevel(level)
    logger.handlers.clear()
    logger.propagate = False

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if ui_callback is not None:
        cb_handler = CallbackLogHandler(ui_callback)
        cb_handler.setFormatter(formatter)
        logger.addHandler(cb_handler)

    return logger

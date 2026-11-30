"""Logging levels for managed service processes."""

from __future__ import annotations

import logging
import sys
from enum import StrEnum


class LogLevel(StrEnum):
    INFO = "INFO"
    WARN = "WARN"
    DEBUG = "DEBUG"
    TRACE = "TRACE"
    NONE = "NONE"
    ERROR = "ERROR"


def configure_logging(level: LogLevel) -> None:
    trace = 5
    logging.addLevelName(trace, "TRACE")
    threshold = {
        LogLevel.INFO: logging.INFO,
        LogLevel.WARN: logging.WARNING,
        LogLevel.DEBUG: logging.DEBUG,
        LogLevel.TRACE: trace,
        LogLevel.NONE: logging.CRITICAL,
        LogLevel.ERROR: logging.ERROR,
    }[level]
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.disable(sys.maxsize if level == LogLevel.NONE else threshold - 1)
    loggers = [logging.getLogger()]
    loggers.extend(logger for logger in logging.root.manager.loggerDict.values() if isinstance(logger, logging.Logger))
    for logger in loggers:
        logger.setLevel(threshold)
        for handler in logger.handlers:
            handler.setLevel(logging.NOTSET)

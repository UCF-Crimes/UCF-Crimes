"""Logging configuration shared by every entry point.

Call ``setup_logging()`` once at startup; modules log through ``logging.getLogger(__name__)``.

Under systemd, stderr goes to the journal, which adds its own timestamps. Each line is
then prefixed with its syslog priority (``<3>`` for errors, and so on) so journald records
the real level: ``journalctl -p warning`` filters on it and ``journalctl`` colours it.
Run by hand, lines get a timestamp instead.

``LOG_LEVEL`` (DEBUG, INFO, WARNING, ERROR) overrides the default level of INFO.
"""

from __future__ import annotations

import logging
import os
import sys

# Syslog priorities used by journald.
_PRIORITIES = {
    logging.DEBUG: 7,
    logging.INFO: 6,
    logging.WARNING: 4,
    logging.ERROR: 3,
    logging.CRITICAL: 2,
}

# Libraries that log every request at INFO or DEBUG.
_QUIET_LOGGERS = ("urllib3", "selenium", "PIL", "asyncio")


class JournalFormatter(logging.Formatter):
    """Prefix every line, tracebacks included, with the record's syslog priority."""

    def format(self, record: logging.LogRecord) -> str:
        priority = next((p for level, p in sorted(_PRIORITIES.items(), reverse=True) if record.levelno >= level), 7)
        return "\n".join(f"<{priority}>{line}" for line in super().format(record).splitlines())


def stderr_is_journal() -> bool:
    """True when systemd connected stderr to the journal (see ``JOURNAL_STREAM`` in systemd.exec(5))."""
    stream = os.environ.get("JOURNAL_STREAM", "")
    if ":" not in stream:
        return False
    try:
        stat = os.fstat(sys.stderr.fileno())
    except (OSError, ValueError):
        return False
    return stream == f"{stat.st_dev}:{stat.st_ino}"


def setup_logging(level: str | int | None = None) -> None:
    """Configure the root logger to write to stderr, in journal or console format."""
    level = level or os.environ.get("LOG_LEVEL", "INFO")
    handler = logging.StreamHandler(sys.stderr)
    if stderr_is_journal():
        handler.setFormatter(JournalFormatter("%(levelname)s %(name)s: %(message)s"))
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    sys.excepthook = _log_uncaught


def _log_uncaught(exc_type, exc_value, exc_traceback) -> None:
    """Log a crash through the configured handler so it keeps the journal priority."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    logging.getLogger("uncaught").critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_traceback))

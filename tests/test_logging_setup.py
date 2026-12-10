import logging
import os
import sys

import logging_setup
from logging_setup import JournalFormatter, setup_logging, stderr_is_journal


def _record(level, msg, exc_info=None):
    return logging.LogRecord("x", level, __file__, 1, msg, None, exc_info)


def test_journal_formatter_prefixes_every_line_with_priority():
    formatter = JournalFormatter("%(levelname)s %(name)s: %(message)s")
    assert formatter.format(_record(logging.INFO, "hello")) == "<6>INFO x: hello"
    assert formatter.format(_record(logging.WARNING, "a\nb")) == "<4>WARNING x: a\n<4>b"
    try:
        raise ValueError("boom")
    except ValueError:
        out = formatter.format(_record(logging.ERROR, "failed", sys.exc_info()))
    lines = out.splitlines()
    assert lines[0] == "<3>ERROR x: failed"
    assert len(lines) > 2 and all(line.startswith("<3>") for line in lines)
    assert lines[-1] == "<3>ValueError: boom"


def test_custom_levels_map_to_nearest_priority():
    formatter = JournalFormatter("%(message)s")
    assert formatter.format(_record(logging.DEBUG, "d")) == "<7>d"
    assert formatter.format(_record(25, "between info and warning")) == "<6>between info and warning"
    assert formatter.format(_record(logging.CRITICAL, "c")) == "<2>c"


def test_journal_detection(monkeypatch):
    stat = os.fstat(sys.stderr.fileno())
    monkeypatch.setenv("JOURNAL_STREAM", f"{stat.st_dev}:{stat.st_ino}")
    assert stderr_is_journal()
    monkeypatch.setenv("JOURNAL_STREAM", "1:2")
    assert not stderr_is_journal()
    monkeypatch.delenv("JOURNAL_STREAM")
    assert not stderr_is_journal()


def test_setup_logging_uses_level_and_quiets_libraries(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.delenv("JOURNAL_STREAM", raising=False)
    setup_logging()
    try:
        assert logging.getLogger().level == logging.DEBUG
        assert logging.getLogger("urllib3").level == logging.WARNING
        assert sys.excepthook is logging_setup._log_uncaught
    finally:
        sys.excepthook = sys.__excepthook__
        logging.getLogger().handlers.clear()

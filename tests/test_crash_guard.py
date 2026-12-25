from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path

import pytest

from envarium.infrastructure import logging_setup
from envarium.infrastructure.crash_guard import CrashGuard


@pytest.fixture
def log_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "logs"
    root.mkdir()
    monkeypatch.setattr(
        logging_setup,
        "user_log_dir",
        lambda *args, **kwargs: str(root),
    )
    return root


def test_excepthook_logs_and_notifies(
    log_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    notifications: list[str] = []
    guard = CrashGuard(notifications.append)
    guard.install()
    try:
        with caplog.at_level(logging.CRITICAL):
            try:
                raise RuntimeError("boom")
            except RuntimeError:
                sys.excepthook(*sys.exc_info())

        assert len(notifications) == 1
        assert "RuntimeError: boom" in notifications[0]
        assert str(log_root / "envarium.log") in notifications[0]
        assert str(log_root / "faults.log") in notifications[0]
        assert any(
            record.levelno == logging.CRITICAL and "未处理异常" in record.message
            for record in caplog.records
        )
        assert (log_root / "faults.log").exists()
    finally:
        guard.close()


def test_thread_excepthook_logs_and_notifies(
    log_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    notifications: list[str] = []
    guard = CrashGuard(notifications.append)
    guard.install()
    try:
        with caplog.at_level(logging.CRITICAL):

            def fail() -> None:
                raise ValueError("worker-boom")

            thread = threading.Thread(target=fail, name="worker")
            thread.start()
            thread.join()

        assert notifications
        assert "ValueError: worker-boom" in notifications[0]
        assert any("线程未处理异常" in record.message for record in caplog.records)
    finally:
        guard.close()


def test_close_restores_hooks(log_root: Path) -> None:
    original_excepthook = sys.excepthook
    original_threading_hook = threading.excepthook
    guard = CrashGuard()
    guard.install()

    assert sys.excepthook is not original_excepthook
    assert threading.excepthook is not original_threading_hook

    guard.close()

    assert sys.excepthook is original_excepthook
    assert threading.excepthook is original_threading_hook


def test_keyboard_interrupt_delegates_to_previous_hook(
    log_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[type[BaseException]] = []
    monkeypatch.setattr(
        sys, "excepthook", lambda exc_type, _value, _traceback: calls.append(exc_type)
    )
    guard = CrashGuard(lambda _message: pytest.fail("不应通知用户"))
    guard.install()
    try:
        sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    finally:
        guard.close()

    assert calls == [KeyboardInterrupt]

"""未处理异常与致命崩溃的日志兜底。"""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import TextIO

from envarium.infrastructure.logging_setup import log_file_path

logger = logging.getLogger(__name__)


class CrashGuard:
    """记录未处理异常并通知界面；启用 native fault 转储。"""

    def __init__(self, notify: Callable[[str], None] | None = None) -> None:
        self._notify = notify
        self._fault_file: TextIO | None = None
        self._log_path: Path | None = None
        self._fault_path: Path | None = None
        self._previous_excepthook = sys.excepthook
        self._previous_threading_hook = threading.excepthook

    def install(self) -> None:
        """安装钩子并把崩溃转储写入日志目录。"""
        self._previous_excepthook = sys.excepthook
        self._previous_threading_hook = threading.excepthook
        self._log_path = log_file_path()
        self._fault_path = self._log_path.with_name("faults.log")
        self._fault_file = self._fault_path.open("a", encoding="utf-8")
        faulthandler.enable(file=self._fault_file, all_threads=True)
        sys.excepthook = self._handle_exception
        threading.excepthook = self._handle_thread_exception

    def close(self) -> None:
        """关闭转储文件并还原钩子。"""
        sys.excepthook = self._previous_excepthook
        threading.excepthook = self._previous_threading_hook
        if self._fault_file is not None:
            faulthandler.disable()
            self._fault_file.close()
            self._fault_file = None

    def _handle_exception(
        self,
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            self._previous_excepthook(exc_type, exc_value, exc_traceback)
            return
        logger.critical("未处理异常", exc_info=(exc_type, exc_value, exc_traceback))
        self._notify_user(exc_type, exc_value)

    def _handle_thread_exception(self, args: threading.ExceptHookArgs) -> None:
        if args.exc_type is None or issubclass(args.exc_type, SystemExit):
            return
        if issubclass(args.exc_type, KeyboardInterrupt):
            self._previous_excepthook(
                args.exc_type, args.exc_value, args.exc_traceback
            )
            return
        thread_name = args.thread.name if args.thread is not None else ""
        logger.critical(
            "线程未处理异常：%s",
            thread_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        self._notify_user(args.exc_type, args.exc_value)

    def _notify_user(
        self, exc_type: type[BaseException], exc_value: BaseException
    ) -> None:
        if self._notify is None:
            return
        log_path = self._log_path or log_file_path()
        fault_path = self._fault_path or log_path.with_name("faults.log")
        message = (
            f"发生未处理的错误：{exc_type.__name__}: {exc_value}\n\n"
            f"详细日志：{log_path}\n"
            f"崩溃转储：{fault_path}"
        )
        try:
            self._notify(message)
        except Exception:
            logger.exception("显示崩溃提示失败")

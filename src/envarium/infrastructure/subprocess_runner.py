"""所有外部命令的唯一执行入口：超时、取消、编码、日志集中在此处理。"""

from __future__ import annotations

import locale
import logging
import os
import queue
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from envarium.core.cancellation import CancelledError, CancelToken
from envarium.infrastructure.run_log import RunLog

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 60.0
_POLL_INTERVAL_SECONDS = 0.1
_KILL_TIMEOUT_SECONDS = 10.0
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SubprocessTimeoutError(RuntimeError):
    """子进程在限定时间内未结束。"""

    def __init__(self, command: Sequence[str], timeout: float) -> None:
        super().__init__(f"命令超时（{timeout:g}s）：{' '.join(command)}")
        self.command = tuple(command)
        self.timeout = timeout


@dataclass(frozen=True, slots=True)
class CommandResult:
    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def _decode_output(raw: bytes) -> str:
    """子进程输出可能是 UTF-8（conda/pip --json）或系统 ANSI 代码页，按序尝试。"""
    for encoding in ("utf-8", locale.getpreferredencoding(False)):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _pump_bytes(stream: BinaryIO, chunks: list[bytes]) -> None:
    for chunk in iter(lambda: stream.read(8192), b""):
        chunks.append(chunk)


def _pump_lines(stream: BinaryIO, lines: queue.Queue[str | None]) -> None:
    try:
        for raw_line in stream:
            lines.put(_decode_output(raw_line).rstrip("\r\n"))
    finally:
        lines.put(None)


class SubprocessRunner:
    """封装 subprocess 调用，屏蔽 Windows 控制台窗口与编码差异。"""

    def __init__(
        self, timeout: float = DEFAULT_TIMEOUT_SECONDS, run_log: RunLog | None = None
    ) -> None:
        self._timeout = timeout
        self._run_log = run_log

    def _record_command(self, args: tuple[str, ...]) -> None:
        if self._run_log is not None:
            self._run_log.record_command(args)

    def run(
        self,
        command: Sequence[str | Path],
        *,
        cwd: Path | None = None,
        timeout: float | None = None,
        cancel: CancelToken | None = None,
    ) -> CommandResult:
        args = tuple(str(part) for part in command)
        limit = timeout or self._timeout
        logger.debug("执行命令：%s", args)
        self._record_command(args)
        process = subprocess.Popen(
            args,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_NO_WINDOW,
        )
        assert process.stdout is not None and process.stderr is not None
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        readers = (
            threading.Thread(target=_pump_bytes, args=(process.stdout, stdout_chunks), daemon=True),
            threading.Thread(target=_pump_bytes, args=(process.stderr, stderr_chunks), daemon=True),
        )
        for reader in readers:
            reader.start()
        deadline = time.monotonic() + limit
        try:
            returncode = self._wait(process, args, deadline, limit, cancel)
        finally:
            if process.poll() is None:
                self._abort(process)
            for reader in readers:
                reader.join(timeout=5)
            process.stdout.close()
            process.stderr.close()
        result = CommandResult(
            args,
            returncode,
            _decode_output(b"".join(stdout_chunks)),
            _decode_output(b"".join(stderr_chunks)),
        )
        logger.debug(
            "命令结束 rc=%s stdout=%r stderr=%r",
            result.returncode,
            result.stdout,
            result.stderr,
        )
        if not result.ok and self._run_log is not None:
            self._run_log.record_error(f"命令失败，返回码 {result.returncode}")
        return result

    def stream(
        self,
        command: Sequence[str | Path],
        *,
        on_line: Callable[[str], None],
        cwd: Path | None = None,
        timeout: float | None = None,
        cancel: CancelToken | None = None,
    ) -> int:
        """逐行输出到回调，用于安装/卸载等需要实时日志的长操作。

        输出读取放在独立线程，等待循环每 0.1 秒检查一次超时与取消，
        因此即使子进程没有输出也能及时中止。
        """
        args = tuple(str(part) for part in command)
        limit = timeout or self._timeout
        logger.debug("执行命令（流式）：%s", args)
        self._record_command(args)
        process = subprocess.Popen(
            args,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=_NO_WINDOW,
        )
        assert process.stdout is not None
        lines: queue.Queue[str | None] = queue.Queue()
        reader = threading.Thread(target=_pump_lines, args=(process.stdout, lines), daemon=True)
        reader.start()
        deadline = time.monotonic() + limit
        try:
            while True:
                if cancel is not None and cancel.is_cancelled:
                    self._abort(process)
                    raise CancelledError
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._abort(process)
                    raise SubprocessTimeoutError(args, limit)
                try:
                    line = lines.get(timeout=min(_POLL_INTERVAL_SECONDS, remaining))
                except queue.Empty:
                    continue
                if line is None:
                    break
                if line:
                    on_line(line)
                    if self._run_log is not None:
                        self._run_log.record_output(line)
            returncode = self._wait(process, args, deadline, limit, cancel)
        finally:
            if process.poll() is None:
                self._abort(process)
            reader.join(timeout=5)
            process.stdout.close()
        logger.debug("命令结束 rc=%s", returncode)
        if returncode != 0 and self._run_log is not None:
            self._run_log.record_error(f"命令失败，返回码 {returncode}")
        return returncode

    def _wait(
        self,
        process: subprocess.Popen[bytes],
        args: tuple[str, ...],
        deadline: float,
        limit: float,
        cancel: CancelToken | None,
    ) -> int:
        while True:
            returncode = process.poll()
            if returncode is not None:
                return returncode
            if cancel is not None and cancel.is_cancelled:
                self._abort(process)
                raise CancelledError
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._abort(process)
                raise SubprocessTimeoutError(args, limit)
            try:
                return process.wait(timeout=min(_POLL_INTERVAL_SECONDS, remaining))
            except subprocess.TimeoutExpired:
                continue

    def _abort(self, process: subprocess.Popen[bytes]) -> None:
        """结束整棵子进程树，避免 conda 这类包装进程留下孤儿子进程。"""
        if process.poll() is not None:
            return
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True,
                    timeout=_KILL_TIMEOUT_SECONDS,
                    creationflags=_NO_WINDOW,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                logger.warning("taskkill 失败，回退为直接结束进程 %s", process.pid)
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=_KILL_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            logger.warning("子进程 %s 未能在终止后退出", process.pid)

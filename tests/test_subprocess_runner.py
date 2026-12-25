from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from envarium.core.cancellation import CancelledError, CancelToken
from envarium.infrastructure.subprocess_runner import (
    SubprocessRunner,
    SubprocessTimeoutError,
)

_HANG = "import time\ntime.sleep(30)\n"
_HANG_WITH_PID = "import os, time\nprint(os.getpid(), flush=True)\ntime.sleep(30)\n"
_HANG_WITH_CHILD = (
    "import os, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
    "print(os.getpid(), child.pid, flush=True)\n"
    "time.sleep(30)\n"
)


def is_process_running(pid: int) -> bool:
    result = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    return str(pid) in result.stdout


def test_run_returns_exit_code_and_captures_output() -> None:
    result = SubprocessRunner().run(
        [
            sys.executable,
            "-c",
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(2)",
        ],
        timeout=30,
    )

    assert result.returncode == 2
    assert result.stdout.strip() == "out"
    assert result.stderr.strip() == "err"


def test_stream_forwards_lines_and_returns_exit_code() -> None:
    lines: list[str] = []

    code = SubprocessRunner().stream(
        [sys.executable, "-c", "import sys; print('first'); print('second'); sys.exit(3)"],
        on_line=lines.append,
        timeout=30,
    )

    assert code == 3
    assert lines == ["first", "second"]


def test_stream_raises_timeout_when_process_hangs_without_output() -> None:
    lines: list[str] = []
    started = time.monotonic()

    with pytest.raises(SubprocessTimeoutError):
        SubprocessRunner().stream(
            [sys.executable, "-c", _HANG_WITH_PID],
            on_line=lines.append,
            timeout=0.5,
        )

    assert time.monotonic() - started < 10
    assert len(lines) == 1
    assert not is_process_running(int(lines[0]))


def test_stream_cancel_kills_process_tree() -> None:
    runner = SubprocessRunner()
    cancel = CancelToken()
    lines: list[str] = []
    ready = threading.Event()
    errors: list[BaseException] = []

    def on_line(line: str) -> None:
        lines.append(line)
        ready.set()

    def work() -> None:
        try:
            runner.stream(
                [sys.executable, "-c", _HANG_WITH_CHILD],
                on_line=on_line,
                timeout=30,
                cancel=cancel,
            )
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=work)
    started = time.monotonic()
    thread.start()
    assert ready.wait(10), "子进程未在预期时间内启动"
    parent_pid, child_pid = (int(part) for part in lines[0].split())
    cancel.cancel()
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], CancelledError)
    assert time.monotonic() - started < 10
    assert not is_process_running(parent_pid)
    assert not is_process_running(child_pid)


def test_run_raises_timeout() -> None:
    started = time.monotonic()

    with pytest.raises(SubprocessTimeoutError):
        SubprocessRunner().run([sys.executable, "-c", _HANG], timeout=0.5)

    assert time.monotonic() - started < 10


def test_run_cancels_running_process() -> None:
    cancel = CancelToken()
    errors: list[BaseException] = []

    def work() -> None:
        try:
            SubprocessRunner().run(
                [sys.executable, "-c", _HANG], timeout=30, cancel=cancel
            )
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=work)
    thread.start()
    time.sleep(0.5)
    cancel.cancel()
    thread.join(timeout=10)

    assert not thread.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], CancelledError)

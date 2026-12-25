"""概览数据汇总：系统、Python/pip、conda、环境清单与维护操作的唯一入口。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from envarium.core.cancellation import CancelToken
from envarium.core.models import (
    Environment,
    EnvKind,
    OverviewData,
    PythonToolchain,
)
from envarium.core.ports import LineSink, RuntimeProbe


class OverviewService:
    """对界面暴露的概览唯一入口。"""

    def __init__(self, probe: RuntimeProbe) -> None:
        self._probe = probe

    def snapshot(self, environments: Sequence[Environment]) -> OverviewData:
        """汇总运行时与环境信息；阻塞调用，应由后台任务执行。"""
        return OverviewData(
            system=self._probe.system_info(),
            pythons=self._probe.python_toolchains(
                [item for item in environments if item.kind is EnvKind.PYTHON]
            ),
            conda=self._probe.conda_runtime(),
            venvs=[item for item in environments if item.kind is EnvKind.VENV],
            conda_environments=[
                item for item in environments if item.kind is EnvKind.CONDA
            ],
        )

    def upgrade_pip(
        self, toolchain: PythonToolchain, log: LineSink, cancel: CancelToken
    ) -> None:
        """升级系统 Python 附带的 pip；阻塞调用，应由后台任务执行。"""
        self._probe.upgrade_pip(toolchain.environment.interpreter, log, cancel)

    def upgrade_conda(self, executable: Path, log: LineSink, cancel: CancelToken) -> None:
        """升级 base 环境中的 conda；阻塞调用，应由后台任务执行。"""
        self._probe.upgrade_conda(executable, log, cancel)

    def clean_pip_cache(self, interpreter: Path, log: LineSink, cancel: CancelToken) -> None:
        self._probe.clean_pip_cache(interpreter, log, cancel)

    def clean_conda(self, executable: Path, log: LineSink, cancel: CancelToken) -> None:
        self._probe.clean_conda(executable, log, cancel)

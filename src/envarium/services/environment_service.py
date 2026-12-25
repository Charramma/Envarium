"""环境库编排：发现、持久化、统计缓存与所有管理操作。"""

from __future__ import annotations

import itertools
import logging
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError, ErrorKind, classify_os_error
from envarium.core.models import (
    CondaChannel,
    Environment,
    EnvironmentLibraryState,
    EnvironmentMetrics,
    EnvKind,
    ExportFormat,
    MetricsCacheEntry,
    PackageDiff,
    TerminalKind,
    normalize_path,
)
from envarium.core.ports import EnvironmentLibraryStore, EnvironmentOperator, PlatformProvider
from envarium.services.export import render_export

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VenvRequest:
    """创建 venv 的输入。"""

    interpreter: Path
    target: Path
    system_site_packages: bool = False


@dataclass(frozen=True, slots=True)
class CondaRequest:
    """创建 conda 环境的输入。"""

    name: str
    python_version: str = ""
    channel: CondaChannel = CondaChannel.DEFAULTS


def merge_environments(groups: Iterable[Sequence[Environment]]) -> list[Environment]:
    """按来源优先级合并环境列表，同一路径上的环境以先出现者为准（conda 优先）。"""
    unique: dict[str, Environment] = {}
    for environment in itertools.chain.from_iterable(groups):
        unique.setdefault(environment.key, environment)
    return sorted(unique.values(), key=lambda environment: environment.name.lower())


class EnvironmentService:
    """对 UI 暴露的环境库唯一入口。"""

    def __init__(
        self,
        provider: PlatformProvider,
        operations: EnvironmentOperator,
        store: EnvironmentLibraryStore,
    ) -> None:
        self._provider = provider
        self._operations = operations
        self._store = store
        self._metrics: dict[str, MetricsCacheEntry] = dict(
            store.load_environment_library().metrics
        )

    def cached(self) -> list[Environment]:
        """上次刷新持久化的环境快照，用于秒开首屏。"""
        environments = list(self._store.load_environment_library().environments.values())
        return self._annotate(merge_environments([environments]))

    def refresh(self) -> list[Environment]:
        """全量重新发现环境并写回派生缓存，阻塞调用，应由后台任务执行。"""
        state = self._store.load_environment_library()
        manual_environments = [
            self._refresh_manual(path, state.environments)
            for path in state.manual_paths
        ]
        environments = self._annotate(
            merge_environments(
                [
                    self._provider.discover_conda_environments(),
                    self._provider.discover_installations(),
                    manual_environments,
                ]
            )
        )
        known_keys = {environment.key for environment in environments}
        self._metrics = {
            key: entry for key, entry in self._metrics.items() if key in known_keys
        }
        environment_cache = {environment.key: environment for environment in environments}
        self._store.update_environment_library(
            lambda current: current.model_copy(
                update={
                    "environments": environment_cache,
                    "metrics": self._metrics,
                }
            )
        )
        logger.info("环境刷新完成：%d 个", len(environments))
        return environments

    def create(self, request: VenvRequest | CondaRequest, cancel: CancelToken) -> Environment:
        """创建环境并立即纳入环境库。"""
        if isinstance(request, VenvRequest):
            target = self._operations.create_venv(
                request.interpreter,
                request.target,
                system_site_packages=request.system_site_packages,
                cancel=cancel,
            )
            return self._backfill(self._recheck(target), remember=True)
        name = self._validate_name(request.name)
        path = self._operations.create_conda(name, request.python_version, request.channel, cancel)
        return self._backfill(self._recheck(path))

    def conda_python_versions(self, channel: CondaChannel) -> list[str]:
        """列出频道当前可安装的 Python 版本，阻塞调用，应由后台任务执行。"""
        return self._operations.list_conda_python_versions(channel)

    def add_manual(self, path: Path) -> Environment:
        """把环境库之外的目录加入管理。"""
        environment = self._provider.inspect(path)
        if environment is None:
            raise AppError(f"该目录不是可识别的 Python 环境：{path}", kind=ErrorKind.INVALID)
        state = self._store.load_environment_library()
        known = {normalize_path(path) for path in state.manual_paths}
        known.update(state.environments)
        if environment.key in known:
            raise AppError(f"该环境已在环境库中：{environment.name}", kind=ErrorKind.INVALID)
        return self._backfill(environment, remember=True)

    def forget(self, environment: Environment) -> list[Environment]:
        """从环境库移除记录（用于清理已失效的路径）。"""
        self._forget(environment)
        return self.cached()

    def forget_many(self, environments: Sequence[Environment]) -> list[Environment]:
        """批量移除环境库记录，不删除磁盘目录；返回剩余环境。"""
        self._remove_keys({environment.key for environment in environments})
        return self.cached()

    def remove(self, environment: Environment, cancel: CancelToken) -> None:
        if not environment.removable:
            raise AppError(
                "系统安装的 Python 与 conda base 环境不支持删除。", kind=ErrorKind.INVALID
            )
        self._operations.remove(environment, cancel)
        self._forget(environment)

    def rename(
        self, environment: Environment, new_name: str, cancel: CancelToken
    ) -> Environment:
        if not environment.renamable:
            raise AppError("该环境不支持重命名。", kind=ErrorKind.INVALID)
        name = self._validate_name(new_name)
        new_path = self._operations.rename(environment, name, cancel)
        self._forget(environment)
        return self._backfill(
            self._recheck(new_path), remember=environment.kind is EnvKind.VENV
        )

    def clone(self, environment: Environment, new_name: str, cancel: CancelToken) -> Environment:
        if not environment.cloneable:
            raise AppError("仅 conda 环境支持克隆。", kind=ErrorKind.INVALID)
        name = self._validate_name(new_name)
        new_path = self._operations.clone(environment, name, cancel)
        return self._backfill(self._recheck(new_path))

    def export(
        self, environment: Environment, target: Path, export_format: ExportFormat
    ) -> Path:
        """按指定格式导出环境信息；阻塞调用，应由后台任务执行。"""
        content = render_export(
            environment,
            self._operations.list_packages(environment),
            self.metrics(environment),
            export_format,
        )
        try:
            target.write_text(content, encoding="utf-8")
        except OSError as error:
            raise classify_os_error(error, target) from error
        logger.info("已导出环境信息：%s -> %s", environment.name, target)
        return target

    def compare(self, left: Environment, right: Environment) -> list[PackageDiff]:
        """比较两个环境的包版本；阻塞调用，应由后台任务执行。"""
        left_packages = {
            package.name.lower(): package
            for package in self._operations.list_packages(left)
        }
        right_packages = {
            package.name.lower(): package
            for package in self._operations.list_packages(right)
        }
        return [
            PackageDiff(
                name=(left_packages.get(name) or right_packages[name]).name,
                left_version=(
                    left_packages[name].version if name in left_packages else ""
                ),
                right_version=(
                    right_packages[name].version if name in right_packages else ""
                ),
            )
            for name in sorted(left_packages.keys() | right_packages.keys())
        ]

    def metrics(self, environment: Environment) -> EnvironmentMetrics | None:
        """已计算且未过期的统计；过期或未计算时返回 None。"""
        cached = self._metrics.get(environment.key)
        if cached is None:
            return None
        if cached.signature != self._provider.metrics_signature(environment.path):
            self._metrics.pop(environment.key, None)
            return None
        return cached.metrics

    def measure(self, environments: Iterable[Environment]) -> dict[str, EnvironmentMetrics]:
        """计算并缓存环境统计，阻塞调用，应由后台任务执行。"""
        measured: dict[str, EnvironmentMetrics] = {}
        changed = False
        for environment in environments:
            metrics = self.metrics(environment)
            if metrics is None:
                if not environment.available or not environment.path.is_dir():
                    continue
                signature = self._provider.metrics_signature(environment.path)
                metrics = self._provider.directory_metrics(environment.path)
                self._metrics[environment.key] = MetricsCacheEntry(
                    signature=signature, metrics=metrics
                )
                changed = True
            measured[environment.key] = metrics
        if changed:
            self._store.update_environment_library(
                lambda state: state.model_copy(update={"metrics": self._metrics})
            )
        return measured

    def activation_command(self, environment: Environment, terminal: TerminalKind) -> str:
        """生成在终端中激活环境的命令，与打开终端使用同一实现。"""
        return self._operations.activation_command(environment, terminal)

    def open_terminal(self, environment: Environment, terminal: TerminalKind) -> None:
        self._operations.open_terminal(environment, terminal)

    def _annotate(self, environments: Sequence[Environment]) -> list[Environment]:
        """刷新由文件系统推导的运行时状态：是否可用、是否孤儿、是否在当前 PATH 中。"""
        active = shutil.which("python")
        active_key = normalize_path(Path(active).resolve()) if active else ""
        annotated: list[Environment] = []
        for environment in environments:
            orphaned = self._provider.is_orphaned(environment)
            interpreter_ready = environment.interpreter.is_file()
            annotated.append(
                environment.model_copy(
                    update={
                        "available": interpreter_ready and not orphaned,
                        "orphaned": orphaned,
                        "on_path": bool(active_key)
                        and interpreter_ready
                        and normalize_path(environment.interpreter.resolve()) == active_key,
                    }
                )
            )
        return annotated

    def _refresh_manual(
        self, path: Path, cached: dict[str, Environment]
    ) -> Environment:
        if path.is_dir():
            inspected = self._provider.inspect(path)
            if inspected is not None:
                return inspected
        previous = cached.get(normalize_path(path))
        if previous is not None:
            return previous
        return Environment(
            name=path.name or str(path),
            path=path,
            kind=EnvKind.VENV,
            version="",
            interpreter=path / "Scripts" / "python.exe",
            available=False,
        )

    def _recheck(self, path: Path) -> Environment:
        environment = self._provider.inspect(path)
        if environment is None:
            raise AppError("操作已完成，但复检环境失败，请点击「刷新」后重试。")
        return environment

    def _backfill(self, environment: Environment, *, remember: bool = False) -> Environment:
        annotated = self._annotate([environment])[0]
        self._metrics.pop(annotated.key, None)

        def update(state: EnvironmentLibraryState) -> EnvironmentLibraryState:
            manual_paths = state.manual_paths
            if remember:
                manual_paths = [
                    item
                    for item in state.manual_paths
                    if normalize_path(item) != annotated.key
                ] + [annotated.path]
            return state.model_copy(
                update={
                    "manual_paths": manual_paths,
                    "environments": {
                        **{
                            key: entry
                            for key, entry in state.environments.items()
                            if key != annotated.key
                        },
                        annotated.key: annotated,
                    },
                    "metrics": {
                        key: entry
                        for key, entry in state.metrics.items()
                        if key != annotated.key
                    },
                }
            )

        self._store.update_environment_library(update)
        return annotated

    def _forget(self, environment: Environment) -> None:
        self._remove_keys({environment.key})

    def _remove_keys(self, keys: set[str]) -> None:
        self._metrics = {
            key: entry for key, entry in self._metrics.items() if key not in keys
        }
        self._store.update_environment_library(
            lambda state: state.model_copy(
                update={
                    "manual_paths": [
                        item
                        for item in state.manual_paths
                        if normalize_path(item) not in keys
                    ],
                    "environments": {
                        key: entry
                        for key, entry in state.environments.items()
                        if key not in keys
                    },
                    "metrics": {
                        key: entry
                        for key, entry in state.metrics.items()
                        if key not in keys
                    },
                }
            )
        )

    @staticmethod
    def _validate_name(new_name: str) -> str:
        name = new_name.strip()
        if not name or Path(name).name != name:
            raise AppError("名称不能为空，且不能包含路径分隔符。", kind=ErrorKind.INVALID)
        return name

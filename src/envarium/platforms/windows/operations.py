"""Windows 环境操作：创建、删除、重命名、克隆、包管理与终端唤起。"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError, ErrorKind, classify_os_error
from envarium.core.models import (
    CondaChannel,
    DependencyCheck,
    Environment,
    EnvKind,
    Package,
    PackageSource,
    TerminalKind,
)
from envarium.core.naming import normalize_dist_name
from envarium.core.ports import LineSink
from envarium.core.versions import sort_versions
from envarium.infrastructure.subprocess_runner import CommandResult, SubprocessRunner
from envarium.platforms.windows.conda_adapter import conda_root, find_conda
from envarium.platforms.windows.filesystem import remove_tree, rename_directory
from envarium.platforms.windows.package_metadata import archive_sizes, installed_sizes

logger = logging.getLogger(__name__)

_CREATE_TIMEOUT = 1200.0
_QUERY_TIMEOUT = 180.0
_PACKAGE_TIMEOUT = 1800.0
_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
_AVAILABLE_VERSIONS_RE = re.compile(r"Available versions:\s*(.+)")


def _parse_pip_versions_json(payload: str) -> list[str] | None:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("versions")
    if isinstance(raw, dict):
        raw = list(raw)
    if not isinstance(raw, list):
        return None
    return [str(version) for version in raw]


def _parse_pip_versions_text(output: str) -> list[str]:
    for line in output.splitlines():
        match = _AVAILABLE_VERSIONS_RE.search(line)
        if match:
            return [part.strip() for part in match.group(1).split(",") if part.strip()]
    return []


def _check(result: CommandResult) -> CommandResult:
    if result.ok:
        return result
    detail = (result.stderr or result.stdout).strip()
    message = f"命令返回码 {result.returncode}：{' '.join(result.command)}"
    raise AppError(message, detail=detail[-2000:])


def _conda_prefix(result: CommandResult) -> Path:
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AppError("无法解析 conda 输出中的环境路径。", detail=result.stdout[-2000:]) from error
    raw = (
        payload.get("dst_prefix") or payload.get("prefix")
        if isinstance(payload, dict)
        else None
    )
    if not raw:
        raise AppError("conda 未返回新环境路径。", detail=result.stdout[-2000:])
    return Path(str(raw))


def _load_items(payload: str) -> list[dict[str, object]]:
    """解析 conda / pip 的包列表 JSON。"""
    try:
        items = json.loads(payload)
    except json.JSONDecodeError as error:
        raise AppError("无法解析包列表输出。", detail=str(error)) from error
    return items if isinstance(items, list) else []


def _stable_python_versions(payload: str) -> list[str]:
    """从 conda search 的 JSON 结果提取稳定三段版本号，由新到旧。"""
    versions = {
        item["version"]
        for items in json.loads(payload).values()
        for item in items
        if re.fullmatch(r"\d+\.\d+\.\d+", item["version"])
    }
    return sorted(
        versions,
        key=lambda version: tuple(int(part) for part in version.split(".")),
        reverse=True,
    )


class WindowsOperations:
    """实现 EnvironmentOperator 协议。"""

    def __init__(self, runner: SubprocessRunner, conda: Path | None = None) -> None:
        self._runner = runner
        self._conda_path = conda
        self._python_versions: dict[CondaChannel, list[str]] = {}

    def _conda(self) -> Path:
        executable = self._conda_path or find_conda()
        if executable is None:
            raise AppError(
                "未找到 conda 可执行文件，请确认已安装 Anaconda / Miniconda。",
                kind=ErrorKind.NOT_FOUND,
            )
        return executable

    def _conda_root(self) -> Path:
        return conda_root(self._conda())

    def create_venv(
        self,
        interpreter: Path,
        target: Path,
        *,
        system_site_packages: bool,
        cancel: CancelToken,
    ) -> Path:
        if target.exists():
            if not target.is_dir():
                raise AppError(f"目标路径已存在同名文件：{target}", kind=ErrorKind.INVALID)
            try:
                if any(target.iterdir()):
                    raise AppError(f"目标目录非空：{target}", kind=ErrorKind.INVALID)
            except OSError as error:
                raise classify_os_error(error, target) from error
        command: list[str | Path] = [interpreter, "-m", "venv"]
        if system_site_packages:
            command.append("--system-site-packages")
        command.append(target)
        _check(self._runner.run(command, timeout=_CREATE_TIMEOUT, cancel=cancel))
        logger.info("已创建 venv：%s", target)
        return target

    def create_conda(
        self, name: str, python_version: str, channel: CondaChannel, cancel: CancelToken
    ) -> Path:
        # conda 不指定包会创建空环境（没有 python.exe），必须显式安装 python
        spec = f"python={python_version}" if python_version else "python"
        command = [
            self._conda(),
            "create",
            "-y",
            "-n",
            name,
            "-c",
            channel,
            spec,
            "--json",
        ]
        result = _check(self._runner.run(command, timeout=_CREATE_TIMEOUT, cancel=cancel))
        logger.info("已创建 conda 环境：%s", name)
        return _conda_prefix(result)

    def list_conda_python_versions(self, channel: CondaChannel) -> list[str]:
        cached = self._python_versions.get(channel)
        if cached is None:
            cached = self._python_versions[channel] = self._query_python_versions(
                channel
            )
        return list(cached)

    def _query_python_versions(self, channel: CondaChannel) -> list[str]:
        """优先读 conda 本地索引（数秒返回），索引不可用时回退联网查询。"""
        for extra in (["--offline"], []):
            result = self._runner.run(
                [self._conda(), "search", "python", "--json", *extra, "-c", channel],
                timeout=_QUERY_TIMEOUT,
            )
            if result.ok:
                versions = _stable_python_versions(result.stdout)
                if versions:
                    return versions
        raise AppError(
            "无法获取 conda 可用的 Python 版本。",
            detail=(result.stderr or result.stdout).strip()[-1000:],
        )

    def remove(self, environment: Environment, cancel: CancelToken) -> None:
        if environment.kind is EnvKind.CONDA:
            _check(
                self._runner.run(
                    [self._conda(), "env", "remove", "-y", "-p", str(environment.path)],
                    timeout=_CREATE_TIMEOUT,
                    cancel=cancel,
                )
            )
            if environment.path.exists():
                remove_tree(environment.path)
            return
        cancel.raise_if_cancelled()
        remove_tree(environment.path)

    def rename(self, environment: Environment, new_name: str, cancel: CancelToken) -> Path:
        if environment.kind is EnvKind.CONDA:
            result = _check(
                self._runner.run(
                    [
                        self._conda(),
                        "rename",
                        "-p",
                        str(environment.path),
                        new_name,
                        "--json",
                    ],
                    timeout=_CREATE_TIMEOUT,
                    cancel=cancel,
                )
            )
            return _conda_prefix(result)
        new_path = environment.path.with_name(new_name)
        rename_directory(environment.path, new_path)
        return new_path

    def clone(self, environment: Environment, new_name: str, cancel: CancelToken) -> Path:
        result = _check(
            self._runner.run(
                [
                    self._conda(),
                    "create",
                    "-y",
                    "--clone",
                    str(environment.path),
                    "-n",
                    new_name,
                    "--json",
                ],
                timeout=_CREATE_TIMEOUT,
                cancel=cancel,
            )
        )
        logger.info("已克隆环境：%s -> %s", environment.name, new_name)
        return _conda_prefix(result)

    def list_packages(self, environment: Environment) -> list[Package]:
        if environment.kind is EnvKind.CONDA:
            result = _check(
                self._runner.run(
                    [self._conda(), "list", "-p", str(environment.path), "--json"],
                    timeout=_QUERY_TIMEOUT,
                )
            )
            return self._parse_conda_packages(result.stdout, environment.path)

        result = _check(
            self._runner.run(
                [environment.interpreter, "-m", "pip", "list", "--format=json"],
                timeout=_QUERY_TIMEOUT,
            )
        )
        return self._parse_pip_packages(result.stdout, environment.path)

    @staticmethod
    def _parse_conda_packages(payload: str, environment_path: Path) -> list[Package]:
        installed = installed_sizes(environment_path)
        archive = archive_sizes(environment_path)
        packages: list[Package] = []
        for item in _load_items(payload):
            name = str(item.get("name", ""))
            if not name:
                continue
            key = normalize_dist_name(name)
            size = installed.get(key)
            size_from_archive = False
            if size is None:
                size = archive.get(key)
                size_from_archive = size is not None
            packages.append(
                Package(
                    name=name,
                    version=str(item.get("version", "")),
                    source=PackageSource.PYPI
                    if str(item.get("channel", "")).lower() == PackageSource.PYPI.value
                    else PackageSource.CONDA,
                    size_bytes=size,
                    size_from_archive=size_from_archive,
                )
            )
        return packages

    @staticmethod
    def _parse_pip_packages(payload: str, environment_path: Path) -> list[Package]:
        installed = installed_sizes(environment_path)
        packages: list[Package] = []
        for item in _load_items(payload):
            name = str(item.get("name", ""))
            if not name:
                continue
            packages.append(
                Package(
                    name=name,
                    version=str(item.get("version", "")),
                    source=PackageSource.PYPI,
                    size_bytes=installed.get(normalize_dist_name(name)),
                )
            )
        return packages

    def install(
        self,
        environment: Environment,
        specs: Sequence[str],
        source: PackageSource,
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        specs = [spec.strip() for spec in specs if spec.strip()]
        if not specs:
            raise AppError("请填写要安装的包。", kind=ErrorKind.INVALID)
        if environment.kind is EnvKind.CONDA and source is PackageSource.CONDA:
            command = [self._conda(), "install", "-y", "-p", str(environment.path), *specs]
        else:
            command = [environment.interpreter, "-m", "pip", "install", *specs]
        self._run_stream(command, environment, log, action="安装", cancel=cancel)

    def uninstall(
        self,
        environment: Environment,
        package: Package,
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        if environment.kind is EnvKind.CONDA and package.source is PackageSource.CONDA:
            command = [self._conda(), "remove", "-y", "-p", str(environment.path), package.name]
        else:
            command = [environment.interpreter, "-m", "pip", "uninstall", "-y", package.name]
        self._run_stream(command, environment, log, action="卸载", cancel=cancel)

    def upgrade(
        self,
        environment: Environment,
        package: Package,
        version: str | None,
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        if environment.kind is EnvKind.CONDA and package.source is PackageSource.CONDA:
            if version:
                command = [
                    self._conda(),
                    "install",
                    "-y",
                    "-p",
                    str(environment.path),
                    f"{package.name}={version}",
                ]
            else:
                command = [
                    self._conda(),
                    "update",
                    "-y",
                    "-p",
                    str(environment.path),
                    package.name,
                ]
        else:
            spec = f"{package.name}=={version}" if version else package.name
            command = [environment.interpreter, "-m", "pip", "install", "--upgrade", spec]
        self._run_stream(command, environment, log, action="升级", cancel=cancel)

    def upgrade_all(
        self,
        environment: Environment,
        packages: Sequence[Package],
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        conda_packages = [p for p in packages if p.source is PackageSource.CONDA]
        pypi_packages = [p for p in packages if p.source is PackageSource.PYPI]
        if environment.kind is EnvKind.CONDA and conda_packages:
            self._run_stream(
                [self._conda(), "update", "-y", "-p", str(environment.path), "--all"],
                environment,
                log,
                action="更新 conda 包",
                cancel=cancel,
            )
        if environment.kind is EnvKind.CONDA and not pypi_packages:
            if not conda_packages:
                log("没有可更新的包。")
            return
        outdated = _check(
            self._runner.run(
                [environment.interpreter, "-m", "pip", "list", "--outdated", "--format=json"],
                timeout=_QUERY_TIMEOUT,
                cancel=cancel,
            )
        )
        names = [
            str(item.get("name", ""))
            for item in _load_items(outdated.stdout)
            if item.get("name")
        ]
        if environment.kind is EnvKind.CONDA:
            # pip 也会看到 conda 管理的包，只更新确实由 PyPI 安装的那些
            allowed = {normalize_dist_name(p.name) for p in pypi_packages}
            names = [name for name in names if normalize_dist_name(name) in allowed]
        if not names:
            log("PyPI 包均为最新版本。")
            return
        log("正在更新 PyPI 包：" + "、".join(names))
        self._run_stream(
            [environment.interpreter, "-m", "pip", "install", "--upgrade", *names],
            environment,
            log,
            action="更新 PyPI 包",
            cancel=cancel,
        )

    def list_package_versions(self, environment: Environment, package: Package) -> list[str]:
        if environment.kind is EnvKind.CONDA and package.source is PackageSource.CONDA:
            result = _check(
                self._runner.run(
                    [self._conda(), "search", package.name, "--json"],
                    timeout=_QUERY_TIMEOUT,
                )
            )
            try:
                payload = json.loads(result.stdout)
            except json.JSONDecodeError as error:
                raise AppError(
                    "无法解析 conda 版本列表。", detail=result.stdout[-2000:]
                ) from error
            if not isinstance(payload, dict):
                return []
            return sort_versions(
                str(item.get("version", ""))
                for items in payload.values()
                if isinstance(items, list)
                for item in items
                if isinstance(item, dict)
            )
        return self._pip_package_versions(environment, package.name)

    def _pip_package_versions(self, environment: Environment, name: str) -> list[str]:
        base = [environment.interpreter, "-m", "pip", "index", "versions", name]
        result = self._runner.run([*base, "--json"], timeout=_QUERY_TIMEOUT)
        versions = _parse_pip_versions_json(result.stdout) if result.ok else None
        if versions is not None:
            return sort_versions(versions)
        combined = f"{result.stdout}\n{result.stderr}".lower()
        if "no such option" in combined or "unknown option" in combined:
            result = self._runner.run(base, timeout=_QUERY_TIMEOUT)
            if not result.ok:
                detail = (result.stderr or result.stdout).strip()[-1000:]
                raise AppError(f"无法获取 {name} 的可用版本。", detail=detail)
            return sort_versions(_parse_pip_versions_text(result.stdout))
        if not result.ok:
            detail = (result.stderr or result.stdout).strip()[-1000:]
            raise AppError(f"无法获取 {name} 的可用版本。", detail=detail)
        return sort_versions(_parse_pip_versions_text(result.stdout))

    def check_dependencies(self, environment: Environment) -> DependencyCheck:
        result = self._runner.run(
            [environment.interpreter, "-m", "pip", "check"],
            timeout=_QUERY_TIMEOUT,
        )
        if result.ok:
            return DependencyCheck()
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part.strip()
        )
        lowered = output.lower()
        if "no module named pip" in lowered or "no module named 'pip'" in lowered:
            return DependencyCheck(error="未安装 pip，无法执行依赖检查。")
        issues = [line.strip() for line in output.splitlines() if line.strip()]
        if not issues:
            raise AppError(
                f"依赖检查失败（返回码 {result.returncode}）。",
                detail=(result.stderr or result.stdout).strip()[-1000:],
            )
        return DependencyCheck(issues=issues)

    def _run_stream(
        self,
        command: Sequence[str | Path],
        environment: Environment,
        log: LineSink,
        *,
        action: str,
        cancel: CancelToken,
    ) -> None:
        returncode = self._runner.stream(
            command,
            on_line=log,
            cwd=environment.path if environment.path.is_dir() else None,
            timeout=_PACKAGE_TIMEOUT,
            cancel=cancel,
        )
        if returncode != 0:
            raise AppError(f"{action}失败（返回码 {returncode}），详见上方输出。")

    def activation_command(self, environment: Environment, terminal: TerminalKind) -> str:
        use_cmd = terminal is TerminalKind.CMD
        if environment.kind is EnvKind.CONDA:
            if use_cmd:
                activate = self._conda_root() / "Scripts" / "activate.bat"
                return f'call "{activate}" "{environment.path}"'
            return (
                f'& "{self._conda()}" shell.powershell hook | Out-String | Invoke-Expression; '
                f'conda activate "{environment.path}"'
            )
        if environment.kind is EnvKind.VENV:
            if use_cmd:
                return f'call "{environment.path / "Scripts" / "activate.bat"}"'
            return f'& "{environment.path / "Scripts" / "Activate.ps1"}"'
        if use_cmd:
            return f'set "PATH={environment.path};%PATH%"'
        return f'$env:Path = "{environment.path};" + $env:Path'

    def open_terminal(self, environment: Environment, terminal: TerminalKind) -> None:
        if not environment.path.is_dir():
            raise AppError(f"环境路径不存在：{environment.path}", kind=ErrorKind.NOT_FOUND)
        command = self.activation_command(environment, terminal)
        args: list[str]
        if terminal is TerminalKind.CMD:
            args = ["cmd.exe", "/k", command]
        else:
            args = ["powershell.exe", "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", command]
            if terminal is TerminalKind.WINDOWS_TERMINAL:
                terminal_app = shutil.which("wt")
                if terminal_app is not None:
                    args = [terminal_app, "-d", str(environment.path), *args]
        try:
            subprocess.Popen(args, cwd=environment.path, creationflags=_NEW_CONSOLE)
        except OSError as error:
            raise classify_os_error(error, environment.path) from error

"""Windows 用户级镜像配置：安全写入 pip.ini 与用户级 .condarc，支持备份与恢复。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from configupdater import ConfigUpdater
from platformdirs import user_config_dir
from pydantic import BaseModel, Field

from envarium.core.errors import AppError, ErrorKind, classify_os_error
from envarium.core.mirror_presets import MIRRORS, Mirror
from envarium.infrastructure.subprocess_runner import CommandResult, SubprocessRunner
from envarium.platforms.windows.conda_adapter import find_conda

_COMMAND_TIMEOUT = 60.0
_MANIFEST_NAME = "manifest.json"
_MIRROR_CHANNELS = frozenset(
    channel for mirror in MIRRORS for channel in mirror.conda_channels
)


class _BackupEntry(BaseModel):
    path: str
    existed: bool
    backup: str | None = None


class _BackupManifest(BaseModel):
    entries: list[_BackupEntry] = Field(default_factory=list)


def default_pip_ini() -> Path:
    """pip 在 Windows 上的用户级配置文件。"""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "pip" / "pip.ini"


def default_backup_dir() -> Path:
    return Path(user_config_dir("Envarium", appauthor=False)) / "mirror-backup"


def write_pip_mirror(index_url: str, path: Path) -> None:
    """只修改 [global] 的 index-url，保留注释、空行与其他段；空地址表示移除镜像。"""
    try:
        if not path.is_file():
            if not index_url:
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            updater = ConfigUpdater()
            updater.add_section("global")
            updater.set("global", "index-url", index_url)
            with path.open("w", encoding="utf-8") as handle:
                updater.write(handle)
            return
        updater = ConfigUpdater()
        updater.read(path, encoding="utf-8")
        if not updater.has_section("global"):
            if not index_url:
                return
            updater.add_section("global")
        if index_url:
            updater.set("global", "index-url", index_url)
        elif updater.has_option("global", "index-url"):
            updater.remove_option("global", "index-url")
        else:
            return
        updater.update_file()
    except OSError as error:
        raise classify_os_error(error, path) from error


def conda_user_rc(runner: SubprocessRunner, conda: Path) -> Path:
    """向 conda 询问用户级配置文件路径，避免猜测或误改 base/系统配置。"""
    result = runner.run([conda, "info", "--json"], timeout=_COMMAND_TIMEOUT)
    _check(result)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AppError("无法解析 conda info 输出。", detail=str(error)) from error
    rc_path = payload.get("user_rc_path")
    if not isinstance(rc_path, str) or not rc_path:
        raise AppError("conda 未提供用户级配置文件路径，无法安全写入镜像源。")
    return Path(rc_path)


def write_conda_mirror(
    runner: SubprocessRunner,
    conda: Path,
    rc_path: Path,
    channels: tuple[str, ...],
) -> None:
    """更新用户级 channels：替换镜像预设地址，保留用户自定义频道。"""
    current = _read_conda_channels(runner, conda, rc_path)
    custom = [channel for channel in current if channel not in _MIRROR_CHANNELS]
    desired = [*channels, *custom]
    if desired == current:
        return
    base = [conda, "config", "--file", str(rc_path)]
    if current:
        _check(runner.run([*base, "--remove-key", "channels"], timeout=_COMMAND_TIMEOUT))
    # --add 每次插到列表最前，倒序添加才能保持镜像频道在前、自定义频道在后
    for channel in reversed(desired):
        _check(
            runner.run([*base, "--add", "channels", channel], timeout=_COMMAND_TIMEOUT)
        )


def _read_conda_channels(runner: SubprocessRunner, conda: Path, rc_path: Path) -> list[str]:
    if not rc_path.is_file():
        return []
    result = runner.run(
        [conda, "config", "--file", str(rc_path), "--show", "channels", "--json"],
        timeout=_COMMAND_TIMEOUT,
    )
    _check(result)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AppError("无法解析 conda channels 配置。", detail=str(error)) from error
    raw = payload.get("channels", [])
    return [str(channel) for channel in raw] if isinstance(raw, list) else []


def _check(result: CommandResult) -> None:
    if result.ok:
        return
    detail = (result.stderr or result.stdout).strip()
    raise AppError(f"conda 配置命令失败（返回码 {result.returncode}）", detail=detail[-1000:])


class WindowsMirrorConfig:
    """实现 MirrorOperator：只操作当前用户级配置，首次改动前自动备份原文件。"""

    def __init__(
        self,
        runner: SubprocessRunner,
        *,
        conda: Path | None = None,
        pip_ini: Path | None = None,
        backup_dir: Path | None = None,
    ) -> None:
        self._runner = runner
        self._conda = conda
        self._pip_ini = pip_ini
        self._backup_dir = backup_dir

    def apply(self, mirror: Mirror) -> None:
        pip_path = self._pip_ini or default_pip_ini()
        conda = self._conda or find_conda()
        conda_rc = conda_user_rc(self._runner, conda) if conda is not None else None
        self._snapshot(pip_path)
        if conda_rc is not None:
            self._snapshot(conda_rc)
        write_pip_mirror(mirror.pip_index_url, pip_path)
        if conda is not None and conda_rc is not None:
            write_conda_mirror(self._runner, conda, conda_rc, mirror.conda_channels)

    def restore(self) -> None:
        manifest = self._load_manifest()
        if not manifest.entries:
            raise AppError("没有可恢复的镜像配置备份。", kind=ErrorKind.INVALID)
        root = self._backup_root()
        try:
            for entry in manifest.entries:
                target = Path(entry.path)
                if not entry.existed:
                    target.unlink(missing_ok=True)
                    continue
                backup = root / (entry.backup or "")
                if not backup.is_file():
                    raise AppError(
                        f"镜像配置备份文件缺失：{backup}", kind=ErrorKind.NOT_FOUND
                    )
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, target)
            shutil.rmtree(root)
        except OSError as error:
            raise classify_os_error(error, root) from error

    def backup_available(self) -> bool:
        return (self._backup_root() / _MANIFEST_NAME).is_file()

    def _backup_root(self) -> Path:
        return self._backup_dir or default_backup_dir()

    def _snapshot(self, target: Path) -> None:
        """首次改动前记录原文件；已有记录时不覆盖，保证恢复回到最初状态。"""
        manifest = self._load_manifest()
        key = str(target)
        if any(entry.path == key for entry in manifest.entries):
            return
        entry = _BackupEntry(path=key, existed=target.is_file())
        if entry.existed:
            root = self._backup_root()
            entry.backup = f"{len(manifest.entries)}-{target.name}"
            try:
                root.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, root / entry.backup)
            except OSError as error:
                raise classify_os_error(error, target) from error
        manifest.entries.append(entry)
        self._save_manifest(manifest)

    def _load_manifest(self) -> _BackupManifest:
        path = self._backup_root() / _MANIFEST_NAME
        if not path.is_file():
            return _BackupManifest()
        try:
            return _BackupManifest.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise AppError(
                "镜像配置备份清单损坏，无法恢复。", kind=ErrorKind.INVALID, detail=str(error)
            ) from error

    def _save_manifest(self, manifest: _BackupManifest) -> None:
        path = self._backup_root() / _MANIFEST_NAME
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        except OSError as error:
            raise classify_os_error(error, path) from error

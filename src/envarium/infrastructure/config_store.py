"""本地配置持久化：%LOCALAPPDATA%\\Envarium\\config.json。"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

from platformdirs import user_config_dir
from pydantic import BaseModel, ConfigDict, Field

from envarium.core.models import (
    Environment,
    EnvironmentLibraryState,
    MetricsCacheEntry,
    TerminalKind,
)

logger = logging.getLogger(__name__)


class Theme(StrEnum):
    LIGHT = "light"
    DARK = "dark"


class DerivedCache(BaseModel):
    """可丢弃的派生缓存：环境快照与统计结果，均可重新发现或测量重建。"""

    environments: dict[str, Environment] = Field(default_factory=dict)
    metrics: dict[str, MetricsCacheEntry] = Field(default_factory=dict)


class AppConfig(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    theme: Theme = Theme.LIGHT
    terminal: TerminalKind = TerminalKind.POWERSHELL
    manual_paths: list[Path] = Field(default_factory=list)
    cache: DerivedCache = Field(default_factory=DerivedCache)


class ConfigStore:
    """配置的唯一读写入口。"""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or Path(user_config_dir("Envarium", appauthor=False)) / "config.json"
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> AppConfig:
        with self._lock:
            return self._load()

    def save(self, config: AppConfig) -> None:
        with self._lock:
            self._save(config)

    def update(self, transform: Callable[[AppConfig], AppConfig]) -> AppConfig:
        """基于最新配置执行一次读改写，避免并发写回覆盖其他字段。"""
        with self._lock:
            updated = transform(self._load())
            self._save(updated)
            return updated

    def load_environment_library(self) -> EnvironmentLibraryState:
        with self._lock:
            return self._library_state(self._load())

    def update_environment_library(
        self, transform: Callable[[EnvironmentLibraryState], EnvironmentLibraryState]
    ) -> EnvironmentLibraryState:
        """原子读改写环境库内容，保留主题等其它配置。"""
        with self._lock:
            config = self._load()
            updated = transform(self._library_state(config))
            self._save(
                config.model_copy(
                    update={
                        "manual_paths": updated.manual_paths,
                        "cache": config.cache.model_copy(
                            update={
                                "environments": updated.environments,
                                "metrics": updated.metrics,
                            }
                        ),
                    }
                )
            )
            return updated

    @staticmethod
    def _library_state(config: AppConfig) -> EnvironmentLibraryState:
        return EnvironmentLibraryState(
            manual_paths=list(config.manual_paths),
            environments=dict(config.cache.environments),
            metrics=dict(config.cache.metrics),
        )

    def _load(self) -> AppConfig:
        if not self._path.exists():
            return AppConfig()
        return AppConfig.model_validate_json(self._path.read_text(encoding="utf-8"))

    def _save(self, config: AppConfig) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps(config.model_dump(mode="json"), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.debug("配置已保存：%s", self._path)

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from envarium.core.models import (
    Environment,
    EnvironmentLibraryState,
    EnvironmentMetrics,
    EnvKind,
    MetricsCacheEntry,
    TerminalKind,
)
from envarium.infrastructure.config_store import AppConfig, ConfigStore, DerivedCache, Theme


def test_missing_config_returns_defaults(tmp_path: Path) -> None:
    config = ConfigStore(tmp_path / "config.json").load()

    assert config == AppConfig()


def test_config_roundtrip(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "nested" / "config.json")
    environment = Environment(
        name="dev",
        path=tmp_path / "dev",
        kind=EnvKind.VENV,
        version="3.13.5",
        interpreter=tmp_path / "dev" / "Scripts" / "python.exe",
    )
    store.save(
        AppConfig(
            theme=Theme.DARK,
            terminal=TerminalKind.CMD,
            manual_paths=[environment.path],
            cache=DerivedCache(environments={environment.key: environment}),
        )
    )

    loaded = store.load()

    assert loaded.theme is Theme.DARK
    assert loaded.terminal is TerminalKind.CMD
    assert loaded.manual_paths == [environment.path]
    assert loaded.cache.environments == {environment.key: environment}


def test_update_preserves_metrics_and_other_fields(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    entry = MetricsCacheEntry(
        signature=(1, 2, 3),
        metrics=EnvironmentMetrics(
            size_bytes=64,
            modified_at=datetime(2026, 1, 2, 3, 4, 5),
            writable=True,
        ),
    )
    store.save(AppConfig(theme=Theme.DARK))
    store.update(
        lambda config: config.model_copy(
            update={
                "cache": config.cache.model_copy(update={"metrics": {"env": entry}})
            }
        )
    )

    updated = store.update(
        lambda config: config.model_copy(update={"terminal": TerminalKind.CMD})
    )

    assert updated.cache.metrics == {"env": entry}
    loaded = store.load()
    assert loaded.theme is Theme.DARK
    assert loaded.terminal is TerminalKind.CMD
    assert loaded.cache.metrics == {"env": entry}
    assert loaded.cache.metrics["env"].signature == (1, 2, 3)


def test_environment_library_store_roundtrip_preserves_settings(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    store.save(AppConfig(theme=Theme.DARK, terminal=TerminalKind.CMD))
    environment = Environment(
        name="dev",
        path=tmp_path / "dev",
        kind=EnvKind.VENV,
        version="3.13.5",
        interpreter=tmp_path / "dev" / "Scripts" / "python.exe",
    )
    state = EnvironmentLibraryState(
        manual_paths=[environment.path],
        environments={environment.key: environment},
    )

    updated = store.update_environment_library(lambda current: state)

    assert updated == state
    loaded = store.load_environment_library()
    assert loaded == state
    config = store.load()
    assert config.theme is Theme.DARK
    assert config.terminal is TerminalKind.CMD


def test_legacy_environment_snapshots_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "manual_environments": [{"name": "old"}],
                "known_environments": [{"name": "old"}],
            }
        ),
        encoding="utf-8",
    )

    config = ConfigStore(path).load()

    assert config.theme is Theme.DARK
    assert config.manual_paths == []
    assert config.cache.environments == {}
    assert config.cache.metrics == {}

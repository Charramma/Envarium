from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError, ErrorKind
from envarium.core.models import (
    CondaChannel,
    Environment,
    EnvironmentLibraryState,
    EnvironmentMetrics,
    EnvKind,
    ExportFormat,
    Package,
    TerminalKind,
)
from envarium.infrastructure.config_store import AppConfig, ConfigStore, DerivedCache
from envarium.platforms.windows import filesystem
from envarium.services.environment_service import (
    CondaRequest,
    EnvironmentService,
    VenvRequest,
    merge_environments,
)


def make_environment(path: Path, kind: EnvKind, name: str, version: str = "3.12.0") -> Environment:
    return Environment(
        name=name,
        path=path,
        kind=kind,
        version=version,
        interpreter=path / "python.exe",
    )


def create_real_environment(root: Path, kind: EnvKind, name: str) -> Environment:
    path = root / name
    path.mkdir(parents=True)
    if kind is EnvKind.VENV:
        (path / "Scripts").mkdir()
        interpreter = path / "Scripts" / "python.exe"
    else:
        interpreter = path / "python.exe"
    interpreter.write_bytes(b"")
    (path / "payload.bin").write_bytes(b"x" * 64)
    return Environment(name=name, path=path, kind=kind, version="3.12.0", interpreter=interpreter)


class MemoryLibraryStore:
    def __init__(self) -> None:
        self.state = EnvironmentLibraryState()

    def load_environment_library(self) -> EnvironmentLibraryState:
        return self.state

    def update_environment_library(
        self, transform: Callable[[EnvironmentLibraryState], EnvironmentLibraryState]
    ) -> EnvironmentLibraryState:
        self.state = transform(
            EnvironmentLibraryState(
                manual_paths=list(self.state.manual_paths),
                environments=dict(self.state.environments),
                metrics=dict(self.state.metrics),
            )
        )
        return self.state


class StubProvider:
    def __init__(
        self,
        installations: list[Environment] | None = None,
        conda: list[Environment] | None = None,
        inspected: dict[str, Environment] | None = None,
        orphaned: set[str] | None = None,
    ) -> None:
        self._installations = installations or []
        self._conda = conda or []
        self._inspected = inspected or {}
        self._orphaned = orphaned or set()

    def discover_installations(self) -> list[Environment]:
        return self._installations

    def discover_conda_environments(self) -> list[Environment]:
        return self._conda

    def inspect(self, path: Path) -> Environment | None:
        return self._inspected.get(str(path))

    def metrics_signature(self, path: Path) -> tuple[int, ...]:
        return filesystem.metrics_signature(path)

    def directory_metrics(self, path: Path) -> EnvironmentMetrics:
        return filesystem.directory_metrics(path)

    def is_orphaned(self, environment: Environment) -> bool:
        return environment.key in self._orphaned


class NoDiscoveryProvider(StubProvider):
    def discover_installations(self) -> list[Environment]:
        raise AssertionError("管理操作后不应全量发现系统安装")

    def discover_conda_environments(self) -> list[Environment]:
        raise AssertionError("管理操作后不应全量发现 conda 环境")


class StubOperations:
    def __init__(
        self,
        packages: dict[str, list[Package]] | None = None,
        *,
        conda_path: Path | None = None,
        renamed_path: Path | None = None,
        cloned_path: Path | None = None,
    ) -> None:
        self.created_venv: tuple[Path, Path, bool] | None = None
        self.created_conda: tuple[str, str, CondaChannel] | None = None
        self.renamed: tuple[Environment, str] | None = None
        self.cloned: tuple[Environment, str] | None = None
        self.removed: Environment | None = None
        self._packages = packages or {}
        self._conda_path = conda_path
        self._renamed_path = renamed_path
        self._cloned_path = cloned_path

    def create_venv(
        self, interpreter: Path, target: Path, *, system_site_packages: bool, cancel: CancelToken
    ) -> Path:
        self.created_venv = (interpreter, target, system_site_packages)
        return target

    def create_conda(
        self, name: str, python_version: str, channel: CondaChannel, cancel: CancelToken
    ) -> Path:
        self.created_conda = (name, python_version, channel)
        assert self._conda_path is not None
        return self._conda_path

    def remove(self, environment: Environment, cancel: CancelToken) -> None:
        self.removed = environment

    def rename(self, environment: Environment, new_name: str, cancel: CancelToken) -> Path:
        self.renamed = (environment, new_name)
        assert self._renamed_path is not None
        return self._renamed_path

    def clone(self, environment: Environment, new_name: str, cancel: CancelToken) -> Path:
        self.cloned = (environment, new_name)
        assert self._cloned_path is not None
        return self._cloned_path

    def list_packages(self, environment: Environment) -> list[Package]:
        return self._packages.get(environment.key, [])

    def activation_command(self, environment: Environment, terminal: TerminalKind) -> str:
        return f"{terminal.value}::{environment.name}"


def test_merge_prefers_conda_over_other_sources(tmp_path: Path) -> None:
    shared = tmp_path / "miniconda3"
    conda = make_environment(shared, EnvKind.CONDA, "base")
    installed = make_environment(shared, EnvKind.PYTHON, "Python 3.12")

    merged = merge_environments([[conda], [], [installed]])

    assert len(merged) == 1
    assert merged[0].kind is EnvKind.CONDA


def test_merge_sorts_by_name(tmp_path: Path) -> None:
    zulu = make_environment(tmp_path / "zulu", EnvKind.VENV, "zulu")
    alpha = make_environment(tmp_path / "alpha", EnvKind.VENV, "alpha")

    merged = merge_environments([[zulu, alpha]])

    assert [environment.name for environment in merged] == ["alpha", "zulu"]


def test_refresh_persists_snapshot(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    install_root = tmp_path / "Python313"
    conda_root = tmp_path / "miniconda3"
    provider = StubProvider(
        installations=[make_environment(install_root, EnvKind.PYTHON, "Python 3.13")],
        conda=[make_environment(conda_root, EnvKind.CONDA, "base")],
    )
    service = EnvironmentService(provider, StubOperations(), store)

    refreshed = service.refresh()

    assert {environment.name for environment in refreshed} == {"Python 3.13", "base"}
    assert [environment.name for environment in service.cached()] == [
        environment.name for environment in refreshed
    ]


def test_cached_returns_last_snapshot(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    stub = make_environment(tmp_path / "env", EnvKind.VENV, "cached-env")
    store.save(AppConfig(cache=DerivedCache(environments={stub.key: stub})))
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    assert [environment.name for environment in service.cached()] == ["cached-env"]


def test_refresh_marks_orphaned_venv_unavailable(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    orphan = create_real_environment(tmp_path, EnvKind.VENV, "orphan")
    provider = StubProvider(installations=[orphan], orphaned={orphan.key})
    service = EnvironmentService(provider, StubOperations(), store)

    refreshed = service.refresh()

    assert refreshed[0].orphaned is True
    assert refreshed[0].available is False


def test_forget_many_removes_records_without_deleting_directories(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    first = create_real_environment(tmp_path, EnvKind.VENV, "first")
    second = create_real_environment(tmp_path, EnvKind.VENV, "second")
    provider = StubProvider(
        inspected={str(first.path): first, str(second.path): second}
    )
    service = EnvironmentService(provider, StubOperations(), store)
    service.add_manual(first.path)
    service.add_manual(second.path)

    remaining = service.forget_many([first])

    assert [environment.name for environment in remaining] == ["second"]
    assert first.path.is_dir()
    config = store.load()
    assert config.manual_paths == [second.path]
    assert first.key not in config.cache.environments


def test_manual_environment_marks_missing_path_as_unavailable(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    missing = make_environment(tmp_path / "gone", EnvKind.VENV, "gone")
    store.save(AppConfig(manual_paths=[missing.path]))
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    refreshed = service.refresh()

    assert [environment.name for environment in refreshed] == ["gone"]
    assert refreshed[0].available is False


def test_refresh_marks_environment_whose_interpreter_is_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ConfigStore(tmp_path / "config.json")
    activated = create_real_environment(tmp_path, EnvKind.VENV, "activated")
    other = create_real_environment(tmp_path, EnvKind.VENV, "other")
    service = EnvironmentService(
        StubProvider(installations=[activated, other]), StubOperations(), store
    )
    monkeypatch.setattr(
        "envarium.services.environment_service.shutil.which",
        lambda name: str(activated.interpreter) if name == "python" else None,
    )

    refreshed = {environment.name: environment for environment in service.refresh()}

    assert refreshed["activated"].on_path is True
    assert refreshed["other"].on_path is False


def test_add_manual_persists_and_validates(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    real = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    provider = NoDiscoveryProvider(inspected={str(real.path): real})
    service = EnvironmentService(provider, StubOperations(), store)

    added = service.add_manual(real.path)

    assert added.key == real.key
    config = store.load()
    assert config.manual_paths == [real.path]
    assert real.key in config.cache.environments
    with pytest.raises(AppError) as error:
        service.add_manual(tmp_path / "unknown")
    assert error.value.kind is ErrorKind.INVALID
    assert error.value.message.startswith("该目录不是可识别的")


def test_add_manual_rejects_environment_already_known(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    real = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    store.save(AppConfig(cache=DerivedCache(environments={real.key: real})))
    service = EnvironmentService(
        StubProvider(inspected={str(real.path): real}), StubOperations(), store
    )

    with pytest.raises(AppError) as error:
        service.add_manual(real.path)

    assert error.value.kind is ErrorKind.INVALID


def test_create_venv_remembers_environment(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    target = tmp_path / "venvs" / "dev"
    created = create_real_environment(tmp_path / "venvs", EnvKind.VENV, "dev")
    provider = NoDiscoveryProvider(inspected={str(target): created})
    operations = StubOperations()
    service = EnvironmentService(provider, operations, store)

    result = service.create(VenvRequest(tmp_path / "python.exe", target), CancelToken())

    assert operations.created_venv == (tmp_path / "python.exe", target, False)
    assert result.key == created.key
    config = store.load()
    assert config.manual_paths == [created.path]
    assert created.key in config.cache.environments


def test_create_conda_backfills_cache_without_refresh(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    target = tmp_path / "miniconda3" / "envs" / "dev"
    created = create_real_environment(target.parent, EnvKind.CONDA, "dev")
    provider = NoDiscoveryProvider(inspected={str(target): created})
    operations = StubOperations(conda_path=target)
    service = EnvironmentService(provider, operations, store)

    result = service.create(
        CondaRequest("dev", "3.12", CondaChannel.DEFAULTS), CancelToken()
    )

    assert operations.created_conda == ("dev", "3.12", CondaChannel.DEFAULTS)
    assert result.key == created.key
    config = store.load()
    assert config.manual_paths == []
    assert created.key in config.cache.environments


def test_create_conda_validates_name(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    with pytest.raises(AppError) as error:
        service.create(CondaRequest("bad/name", "3.12"), CancelToken())

    assert error.value.kind is ErrorKind.INVALID


def test_rename_venv_backfills_cache_without_refresh(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    old = create_real_environment(tmp_path, EnvKind.VENV, "old")
    new = create_real_environment(tmp_path, EnvKind.VENV, "new")
    store.save(
        AppConfig(
            manual_paths=[old.path],
            cache=DerivedCache(environments={old.key: old}),
        )
    )
    provider = NoDiscoveryProvider(inspected={str(new.path): new})
    operations = StubOperations(renamed_path=new.path)
    service = EnvironmentService(provider, operations, store)

    result = service.rename(old, "new", CancelToken())

    assert operations.renamed == (old, "new")
    assert result.key == new.key
    config = store.load()
    assert config.manual_paths == [new.path]
    assert old.key not in config.cache.environments
    assert new.key in config.cache.environments


def test_rename_conda_backfills_cache_without_refresh(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    old = create_real_environment(tmp_path, EnvKind.CONDA, "old")
    new = create_real_environment(tmp_path, EnvKind.CONDA, "new")
    store.save(
        AppConfig(
            manual_paths=[old.path],
            cache=DerivedCache(environments={old.key: old}),
        )
    )
    provider = NoDiscoveryProvider(inspected={str(new.path): new})
    operations = StubOperations(renamed_path=new.path)
    service = EnvironmentService(provider, operations, store)

    result = service.rename(old, "new", CancelToken())

    assert result.key == new.key
    config = store.load()
    assert config.manual_paths == []
    assert old.key not in config.cache.environments
    assert new.key in config.cache.environments


def test_clone_conda_backfills_cache_without_refresh(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    source = create_real_environment(tmp_path, EnvKind.CONDA, "source")
    cloned = create_real_environment(tmp_path, EnvKind.CONDA, "copy")
    store.save(AppConfig(cache=DerivedCache(environments={source.key: source})))
    provider = NoDiscoveryProvider(inspected={str(cloned.path): cloned})
    operations = StubOperations(cloned_path=cloned.path)
    service = EnvironmentService(provider, operations, store)

    result = service.clone(source, "copy", CancelToken())

    assert operations.cloned == (source, "copy")
    assert result.key == cloned.key
    config = store.load()
    assert source.key in config.cache.environments
    assert cloned.key in config.cache.environments


def test_activation_command_delegates_to_operations(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = make_environment(tmp_path / "env", EnvKind.VENV, "dev")
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    command = service.activation_command(environment, TerminalKind.CMD)

    assert command == "cmd::dev"


def test_remove_rejects_system_python(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    operations = StubOperations()
    service = EnvironmentService(StubProvider(), operations, store)
    installed = make_environment(tmp_path / "Python313", EnvKind.PYTHON, "Python 3.13")

    with pytest.raises(AppError) as error:
        service.remove(installed, CancelToken())

    assert error.value.kind is ErrorKind.INVALID
    assert operations.removed is None


def test_measure_caches_metrics_until_environment_disappears(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    measured = service.measure([environment])

    assert measured[environment.key].size_bytes == 64
    assert service.metrics(environment) is not None
    environment.path.rename(tmp_path / "moved")
    assert service.metrics(environment) is None


def test_measure_persists_metrics_for_next_service_instance(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    expected = service.measure([environment])[environment.key]

    stored = store.load().cache.metrics[environment.key]
    assert stored.metrics == expected

    class FailOnTraversalProvider(StubProvider):
        def directory_metrics(self, path: Path) -> EnvironmentMetrics:
            raise AssertionError("签名有效时不应重新遍历环境目录")

    restarted = EnvironmentService(
        FailOnTraversalProvider(), StubOperations(), store
    )

    assert restarted.metrics(environment) == expected
    assert restarted.measure([environment])[environment.key] == expected


def test_measure_uses_provider_metrics_port(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")

    class RecordingProvider(StubProvider):
        measure_calls = 0

        def metrics_signature(self, path: Path) -> tuple[int, ...]:
            return (7, 8, 9)

        def directory_metrics(self, path: Path) -> EnvironmentMetrics:
            self.measure_calls += 1
            return EnvironmentMetrics(
                size_bytes=123,
                modified_at=datetime(2026, 1, 2, 3, 4, 5),
                writable=False,
            )

    provider = RecordingProvider()
    service = EnvironmentService(provider, StubOperations(), store)

    measured = service.measure([environment])

    assert measured[environment.key].size_bytes == 123
    assert provider.measure_calls == 1
    assert store.load().cache.metrics[environment.key].signature == (7, 8, 9)


def test_service_depends_only_on_library_store_port(tmp_path: Path) -> None:
    real = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    store = MemoryLibraryStore()
    service = EnvironmentService(
        StubProvider(inspected={str(real.path): real}), StubOperations(), store
    )

    added = service.add_manual(real.path)
    assert added.key == real.key
    assert store.state.manual_paths == [real.path]

    measured = service.measure([real])
    assert store.state.metrics[real.key].metrics == measured[real.key]

    assert service.forget(real) == []
    assert store.state.manual_paths == []
    assert store.state.environments == {}
    assert store.state.metrics == {}


def test_measure_recomputes_metrics_when_signature_changes(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(StubProvider(), StubOperations(), store)
    first = service.measure([environment])[environment.key]

    site_packages = environment.path / "Lib" / "site-packages"
    site_packages.mkdir(parents=True)
    (site_packages / "added.bin").write_bytes(b"x" * 100)

    restarted = EnvironmentService(StubProvider(), StubOperations(), store)
    assert restarted.metrics(environment) is None
    updated = restarted.measure([environment])[environment.key]

    assert updated.size_bytes == first.size_bytes + 100
    assert store.load().cache.metrics[environment.key].metrics == updated


def test_refresh_persists_manual_path_and_single_environment_cache(
    tmp_path: Path,
) -> None:
    store = ConfigStore(tmp_path / "config.json")
    real = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    provider = StubProvider(
        installations=[real], inspected={str(real.path): real}
    )
    service = EnvironmentService(provider, StubOperations(), store)

    service.add_manual(real.path)

    config = store.load()
    assert config.manual_paths == [real.path]
    assert list(config.cache.environments) == [real.key]
    raw = store.path.read_text(encoding="utf-8")
    assert "manual_environments" not in raw
    assert "known_environments" not in raw


def test_refresh_rebuilds_discarded_environment_cache(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    real = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(
        StubProvider(installations=[real]), StubOperations(), store
    )
    service.refresh()
    store.update(
        lambda config: config.model_copy(update={"cache": DerivedCache()})
    )

    restarted = EnvironmentService(
        StubProvider(installations=[real]), StubOperations(), store
    )
    assert restarted.cached() == []
    assert [environment.key for environment in restarted.refresh()] == [real.key]
    assert real.key in store.load().cache.environments


def test_refresh_prunes_metrics_for_removed_environments(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(
        StubProvider(installations=[environment]), StubOperations(), store
    )
    service.refresh()
    service.measure([environment])
    assert environment.key in store.load().cache.metrics

    restarted = EnvironmentService(StubProvider(), StubOperations(), store)
    restarted.refresh()

    assert store.load().cache.metrics == {}


def test_remove_clears_persisted_metrics(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(StubProvider(), StubOperations(), store)
    service.measure([environment])

    service.remove(environment, CancelToken())

    assert environment.key not in store.load().cache.metrics


def test_forget_removes_invalid_record(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    missing = make_environment(tmp_path / "gone", EnvKind.VENV, "gone")
    store.save(
        AppConfig(
            manual_paths=[missing.path],
            cache=DerivedCache(environments={missing.key: missing}),
        )
    )
    service = EnvironmentService(NoDiscoveryProvider(), StubOperations(), store)

    remaining = service.forget(missing)

    assert remaining == []
    config = store.load()
    assert config.manual_paths == []
    assert config.cache.environments == {}


def test_export_requirements_lists_pinned_packages(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    operations = StubOperations(
        {
            environment.key: [
                Package(name="numpy", version="2.1.3"),
                Package(name="pip", version="24.0"),
            ]
        }
    )
    service = EnvironmentService(StubProvider(), operations, store)

    target = service.export(
        environment, tmp_path / "requirements.txt", ExportFormat.REQUIREMENTS
    )

    assert target.read_text(encoding="utf-8") == "numpy==2.1.3\npip==24.0\n"


def test_export_environment_yml_requires_conda(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    service = EnvironmentService(StubProvider(), StubOperations(), store)

    with pytest.raises(AppError) as error:
        service.export(environment, tmp_path / "environment.yml", ExportFormat.CONDA_ENV)

    assert error.value.kind is ErrorKind.INVALID


def test_export_environment_yml_contains_python_and_packages(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.CONDA, "ml")
    operations = StubOperations(
        {
            environment.key: [
                Package(name="python", version="3.12.0"),
                Package(name="numpy", version="2.1.3"),
            ]
        }
    )
    service = EnvironmentService(StubProvider(), operations, store)

    target = service.export(
        environment, tmp_path / "environment.yml", ExportFormat.CONDA_ENV
    )

    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "name: ml"
    assert "  - python=3.12.0" in lines
    assert "  - numpy=2.1.3" in lines


def test_export_json_snapshot_contains_environment_and_packages(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    environment = create_real_environment(tmp_path, EnvKind.VENV, "dev")
    operations = StubOperations(
        {environment.key: [Package(name="requests", version="2.32.0")]}
    )
    service = EnvironmentService(StubProvider(), operations, store)

    target = service.export(environment, tmp_path / "snapshot.json", ExportFormat.JSON)

    snapshot = json.loads(target.read_text(encoding="utf-8"))
    assert snapshot["environment"]["name"] == "dev"
    assert snapshot["packages"] == [
        {"name": "requests", "version": "2.32.0", "source": "conda"}
    ]


def test_compare_reports_differences_in_both_directions(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path / "config.json")
    left = create_real_environment(tmp_path, EnvKind.VENV, "left")
    right = create_real_environment(tmp_path, EnvKind.VENV, "right")
    operations = StubOperations(
        {
            left.key: [
                Package(name="numpy", version="2.0.0"),
                Package(name="only-left", version="1.0"),
            ],
            right.key: [
                Package(name="numpy", version="2.1.3"),
                Package(name="only-right", version="1.0"),
            ],
        }
    )
    service = EnvironmentService(StubProvider(), operations, store)

    diffs = {diff.name: diff for diff in service.compare(left, right)}

    assert diffs["numpy"].differs is True
    assert (diffs["numpy"].left_version, diffs["numpy"].right_version) == ("2.0.0", "2.1.3")
    assert diffs["only-left"].right_version == ""
    assert diffs["only-right"].left_version == ""

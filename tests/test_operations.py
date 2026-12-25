from __future__ import annotations

import json
import stat
from datetime import datetime
from pathlib import Path

import pytest

from envarium.core.cancellation import CancelledError, CancelToken
from envarium.core.errors import AppError, ErrorKind
from envarium.core.models import (
    CondaChannel,
    DependencyCheck,
    Environment,
    EnvKind,
    Package,
    PackageSource,
    TerminalKind,
)
from envarium.platforms.windows.filesystem import (
    directory_metrics,
    metrics_signature,
    remove_tree,
)
from envarium.platforms.windows.operations import WindowsOperations
from envarium.platforms.windows.provider import WindowsProvider


def make_environment(tmp_path: Path, kind: EnvKind, name: str = "env") -> Environment:
    path = tmp_path / name
    path.mkdir(parents=True)
    if kind is EnvKind.VENV:
        (path / "Scripts").mkdir()
        interpreter = path / "Scripts" / "python.exe"
    else:
        interpreter = path / "python.exe"
    interpreter.write_bytes(b"")
    return Environment(
        name=name, path=path, kind=kind, version="3.12.0", interpreter=interpreter
    )


def make_operations(tmp_path: Path, runner) -> tuple[WindowsOperations, Path]:
    conda = tmp_path / "miniconda3" / "Scripts" / "conda.exe"
    conda.parent.mkdir(parents=True, exist_ok=True)
    conda.write_bytes(b"")
    return WindowsOperations(runner, conda=conda), conda


def test_create_venv_invokes_module(tmp_path: Path, fake_runner) -> None:
    interpreter = tmp_path / "python.exe"
    target = tmp_path / "venvs" / "dev"
    runner = fake_runner({(str(interpreter), "-m", "venv", str(target)): ""})
    operations = WindowsOperations(runner)

    result = operations.create_venv(
        interpreter, target, system_site_packages=False, cancel=CancelToken()
    )

    assert runner.calls == [(str(interpreter), "-m", "venv", str(target))]
    assert result == target


def test_create_venv_with_system_site_packages(tmp_path: Path, fake_runner) -> None:
    interpreter = tmp_path / "python.exe"
    target = tmp_path / "dev"
    runner = fake_runner(
        {(str(interpreter), "-m", "venv", "--system-site-packages", str(target)): ""}
    )

    WindowsOperations(runner).create_venv(
        interpreter, target, system_site_packages=True, cancel=CancelToken()
    )

    assert runner.calls[-1][3] == "--system-site-packages"


def test_create_venv_rejects_non_empty_target(tmp_path: Path, fake_runner) -> None:
    target = tmp_path / "dev"
    target.mkdir()
    (target / "existing.txt").write_text("occupied", encoding="utf-8")

    with pytest.raises(AppError) as error:
        WindowsOperations(fake_runner({})).create_venv(
            tmp_path / "python.exe", target, system_site_packages=False, cancel=CancelToken()
        )

    assert error.value.kind is ErrorKind.INVALID


def test_create_conda_uses_name_and_version(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    created = tmp_path / "miniconda3" / "envs" / "dev"
    command = (str(conda), "create", "-y", "-n", "dev", "-c", "defaults", "python=3.12", "--json")
    runner.responses[command] = json.dumps({"success": True, "prefix": str(created)})

    result = operations.create_conda("dev", "3.12", CondaChannel.DEFAULTS, CancelToken())

    assert result == created
    assert runner.calls == [command]


def test_create_conda_installs_python_when_version_omitted(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    command = (str(conda), "create", "-y", "-n", "dev", "-c", "defaults", "python", "--json")
    runner.responses[command] = json.dumps(
        {"success": True, "prefix": str(tmp_path / "miniconda3" / "envs" / "dev")}
    )

    operations.create_conda("dev", "", CondaChannel.DEFAULTS, CancelToken())

    assert runner.calls == [command]


def test_create_conda_uses_selected_channel(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    command = (
        str(conda),
        "create",
        "-y",
        "-n",
        "dev",
        "-c",
        "conda-forge",
        "python=3.12.4",
        "--json",
    )
    runner.responses[command] = json.dumps(
        {"success": True, "prefix": str(tmp_path / "miniconda3" / "envs" / "dev")}
    )

    operations.create_conda("dev", "3.12.4", CondaChannel.CONDA_FORGE, CancelToken())

    assert runner.calls == [command]


def test_list_conda_python_versions_reads_local_index_and_caches(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    payload = json.dumps(
        {
            "python": [
                {"version": "3.13.0"},
                {"version": "3.13.0"},
                {"version": "3.12.7"},
                {"version": "3.14.0rc1"},
                {"version": "3.13"},
            ]
        }
    )
    runner.responses[
        (str(conda), "search", "python", "--json", "--offline", "-c", "defaults")
    ] = payload

    versions = operations.list_conda_python_versions(CondaChannel.DEFAULTS)
    operations.list_conda_python_versions(CondaChannel.DEFAULTS)

    assert versions == ["3.13.0", "3.12.7"]
    assert len(runner.calls) == 1


def test_list_conda_python_versions_falls_back_to_online_without_local_index(
    tmp_path: Path, fake_runner
) -> None:
    _, conda = make_operations(tmp_path, fake_runner({}))
    offline = (str(conda), "search", "python", "--json", "--offline", "-c", "defaults")
    online = (str(conda), "search", "python", "--json", "-c", "defaults")
    runner = fake_runner(
        {offline: "", online: json.dumps({"python": [{"version": "3.12.7"}]})},
        returncodes={offline: 1},
    )
    operations = WindowsOperations(runner, conda=conda)

    assert operations.list_conda_python_versions(CondaChannel.DEFAULTS) == ["3.12.7"]
    assert runner.calls == [offline, online]


def test_list_packages_parses_conda_json(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    runner.responses[
        (str(conda), "list", "-p", str(environment.path), "--json")
    ] = json.dumps(
        [
            {"name": "numpy", "version": "2.0.0", "channel": "conda-forge"},
            {"name": "pip", "version": "24.0", "channel": "defaults"},
            {"name": "requests", "version": "2.32.0", "channel": "pypi"},
        ]
    )

    packages = operations.list_packages(environment)

    assert [(package.name, package.source) for package in packages] == [
        ("numpy", PackageSource.CONDA),
        ("pip", PackageSource.CONDA),
        ("requests", PackageSource.PYPI),
    ]


def test_list_packages_parses_pip_json(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    runner = fake_runner({})
    runner.responses[
        (str(environment.interpreter), "-m", "pip", "list", "--format=json")
    ] = json.dumps([{"name": "requests", "version": "2.32.0"}])

    packages = WindowsOperations(runner).list_packages(environment)

    assert [(package.name, package.source) for package in packages] == [
        ("requests", PackageSource.PYPI)
    ]


def test_install_uses_conda_for_conda_environment(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    lines: list[str] = []

    operations.install(
        environment, ["numpy", "pandas"], PackageSource.CONDA, lines.append, CancelToken()
    )

    assert runner.calls == [
        (str(conda), "install", "-y", "-p", str(environment.path), "numpy", "pandas")
    ]


def test_install_uses_pip_for_pypi_source_in_conda_environment(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, _conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.install(
        environment,
        ["some-pypi-only"],
        PackageSource.PYPI,
        lambda _line: None,
        CancelToken(),
    )

    assert runner.calls == [
        (str(environment.interpreter), "-m", "pip", "install", "some-pypi-only")
    ]


def test_install_uses_pip_for_venv(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    runner = fake_runner({})
    lines: list[str] = []

    WindowsOperations(runner).install(
        environment, ["requests"], PackageSource.PYPI, lines.append, CancelToken()
    )

    assert runner.calls == [
        (str(environment.interpreter), "-m", "pip", "install", "requests")
    ]


def test_install_failure_raises_app_error(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (str(environment.interpreter), "-m", "pip", "install", "broken")
    runner = fake_runner({}, stream_returncodes={command: 1})

    with pytest.raises(AppError) as error:
        WindowsOperations(runner).install(
            environment, ["broken"], PackageSource.PYPI, lambda _line: None, CancelToken()
        )

    assert error.value.kind is ErrorKind.COMMAND


def test_uninstall_uses_conda_remove_for_conda_package(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.uninstall(
        environment, Package(name="numpy", version="2.0.0"), lambda _line: None, CancelToken()
    )

    assert runner.calls == [
        (str(conda), "remove", "-y", "-p", str(environment.path), "numpy")
    ]


def test_uninstall_uses_pip_for_pypi_package_in_conda_environment(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, _conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.uninstall(
        environment,
        Package(name="requests", version="2.32.0", source=PackageSource.PYPI),
        lambda _line: None,
        CancelToken(),
    )

    assert runner.calls == [
        (str(environment.interpreter), "-m", "pip", "uninstall", "-y", "requests")
    ]


def test_uninstall_uses_pip_for_venv(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    runner = fake_runner({})

    WindowsOperations(runner).uninstall(
        environment,
        Package(name="requests", version="2.32.0", source=PackageSource.PYPI),
        lambda _line: None,
        CancelToken(),
    )

    assert runner.calls == [
        (str(environment.interpreter), "-m", "pip", "uninstall", "-y", "requests")
    ]


def test_remove_venv_deletes_directory(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)

    WindowsOperations(fake_runner({})).remove(environment, CancelToken())

    assert not environment.path.exists()


def test_remove_venv_stops_when_cancelled(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    cancel = CancelToken()
    cancel.cancel()

    with pytest.raises(CancelledError):
        WindowsOperations(fake_runner({})).remove(environment, cancel)

    assert environment.path.exists()


def test_remove_conda_invokes_cli_and_cleans_leftovers(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    runner.responses[
        (str(conda), "env", "remove", "-y", "-p", str(environment.path))
    ] = ""

    operations.remove(environment, CancelToken())

    assert runner.calls == [
        (str(conda), "env", "remove", "-y", "-p", str(environment.path))
    ]
    assert not environment.path.exists()


def test_rename_venv_moves_directory(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV, name="old")

    result = WindowsOperations(fake_runner({})).rename(environment, "new", CancelToken())

    assert not environment.path.exists()
    assert result == tmp_path / "new"
    assert result.is_dir()


def test_rename_conda_parses_new_prefix(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path / "miniconda3" / "envs", EnvKind.CONDA, "old")
    destination = tmp_path / "miniconda3" / "envs" / "new"
    command = (str(conda), "rename", "-p", str(environment.path), "new", "--json")
    runner.responses[command] = json.dumps({"success": True, "dst_prefix": str(destination)})

    result = operations.rename(environment, "new", CancelToken())

    assert result == destination
    assert runner.calls == [command]


def test_clone_uses_conda_clone(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    destination = tmp_path / "miniconda3" / "envs" / "copy"
    command = (
        str(conda),
        "create",
        "-y",
        "--clone",
        str(environment.path),
        "-n",
        "copy",
        "--json",
    )
    runner.responses[command] = json.dumps({"success": True, "dst_prefix": str(destination)})

    result = operations.clone(environment, "copy", CancelToken())

    assert result == destination
    assert runner.calls[-1] == command


def test_upgrade_conda_package_to_latest(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.upgrade(
        environment, Package(name="numpy", version="1.26.0"), None, lambda _l: None, CancelToken()
    )

    assert runner.calls == [
        (str(conda), "update", "-y", "-p", str(environment.path), "numpy")
    ]


def test_upgrade_conda_package_to_selected_version(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.upgrade(
        environment,
        Package(name="numpy", version="1.26.0"),
        "2.0.0",
        lambda _l: None,
        CancelToken(),
    )

    assert runner.calls == [
        (str(conda), "install", "-y", "-p", str(environment.path), "numpy=2.0.0")
    ]


def test_upgrade_pypi_package_uses_pip(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    environment = make_environment(tmp_path, EnvKind.VENV)

    WindowsOperations(runner).upgrade(
        environment,
        Package(name="requests", version="2.31.0", source=PackageSource.PYPI),
        None,
        lambda _l: None,
        CancelToken(),
    )

    assert runner.calls == [
        (str(environment.interpreter), "-m", "pip", "install", "--upgrade", "requests")
    ]


def test_upgrade_pypi_package_to_selected_version_in_conda_env(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, _conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.upgrade(
        environment,
        Package(name="requests", version="2.31.0", source=PackageSource.PYPI),
        "2.32.3",
        lambda _l: None,
        CancelToken(),
    )

    assert runner.calls == [
        (
            str(environment.interpreter),
            "-m",
            "pip",
            "install",
            "--upgrade",
            "requests==2.32.3",
        )
    ]


def test_upgrade_failure_raises_app_error(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (str(environment.interpreter), "-m", "pip", "install", "--upgrade", "broken")
    runner = fake_runner({}, stream_returncodes={command: 2})

    with pytest.raises(AppError) as error:
        WindowsOperations(runner).upgrade(
            environment,
            Package(name="broken", version="1.0", source=PackageSource.PYPI),
            None,
            lambda _l: None,
            CancelToken(),
        )

    assert error.value.kind is ErrorKind.COMMAND


def test_upgrade_all_updates_conda_then_outdated_pypi(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    packages = [
        Package(name="numpy", version="1.26.0", source=PackageSource.CONDA),
        Package(name="requests", version="2.31.0", source=PackageSource.PYPI),
    ]
    outdated = (str(environment.interpreter), "-m", "pip", "list", "--outdated", "--format=json")
    runner.responses[outdated] = json.dumps(
        [
            {
                "name": "requests",
                "version": "2.31.0",
                "latest_version": "2.32.3",
            }
        ]
    )
    lines: list[str] = []

    operations.upgrade_all(environment, packages, lines.append, CancelToken())

    assert runner.calls == [
        (str(conda), "update", "-y", "-p", str(environment.path), "--all"),
        outdated,
        (str(environment.interpreter), "-m", "pip", "install", "--upgrade", "requests"),
    ]


def test_upgrade_all_only_updates_pypi_packages_in_conda_env(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    packages = [
        Package(name="numpy", version="1.26.0", source=PackageSource.CONDA),
        Package(name="requests", version="2.31.0", source=PackageSource.PYPI),
    ]
    outdated = (str(environment.interpreter), "-m", "pip", "list", "--outdated", "--format=json")
    runner.responses[outdated] = json.dumps([{"name": "numpy"}, {"name": "requests"}])

    operations.upgrade_all(environment, packages, lambda _l: None, CancelToken())

    assert runner.calls == [
        (str(conda), "update", "-y", "-p", str(environment.path), "--all"),
        outdated,
        (str(environment.interpreter), "-m", "pip", "install", "--upgrade", "requests"),
    ]


def test_upgrade_all_skips_pip_when_no_pypi_packages_in_conda_env(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    operations.upgrade_all(
        environment,
        [Package(name="numpy", version="1.26.0", source=PackageSource.CONDA)],
        lambda _l: None,
        CancelToken(),
    )

    assert runner.calls == [
        (str(conda), "update", "-y", "-p", str(environment.path), "--all")
    ]


def test_upgrade_all_venv_updates_outdated_packages(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    environment = make_environment(tmp_path, EnvKind.VENV)
    outdated = (str(environment.interpreter), "-m", "pip", "list", "--outdated", "--format=json")
    runner.responses[outdated] = json.dumps(
        [{"name": "requests"}, {"name": "urllib3"}]
    )

    WindowsOperations(runner).upgrade_all(
        environment,
        [Package(name="requests", version="2.31.0", source=PackageSource.PYPI)],
        lambda _l: None,
        CancelToken(),
    )

    assert runner.calls == [
        outdated,
        (
            str(environment.interpreter),
            "-m",
            "pip",
            "install",
            "--upgrade",
            "requests",
            "urllib3",
        ),
    ]


def test_upgrade_all_venv_reports_when_everything_is_current(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    environment = make_environment(tmp_path, EnvKind.VENV)
    outdated = (str(environment.interpreter), "-m", "pip", "list", "--outdated", "--format=json")
    runner.responses[outdated] = "[]"
    lines: list[str] = []

    WindowsOperations(runner).upgrade_all(
        environment,
        [Package(name="requests", version="2.32.3", source=PackageSource.PYPI)],
        lines.append,
        CancelToken(),
    )

    assert runner.calls == [outdated]
    assert lines


def test_list_package_versions_conda_sorted_semantically(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    command = (str(conda), "search", "numpy", "--json")
    runner.responses[command] = json.dumps(
        {
            "defaults": [{"version": "2.0.0"}, {"version": "1.26.4"}, {"version": "2.0.0"}],
            "conda-forge": [{"version": "2.1.0"}, {"version": "1.26.10"}, {"version": "2.0.0rc1"}],
        }
    )

    versions = operations.list_package_versions(
        environment, Package(name="numpy", version="1.26.4")
    )

    assert versions == ["2.1.0", "2.0.0", "2.0.0rc1", "1.26.10", "1.26.4"]
    assert runner.calls == [command]


def test_list_package_versions_pypi_json(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    runner = fake_runner({})
    command = (
        str(environment.interpreter),
        "-m",
        "pip",
        "index",
        "versions",
        "requests",
        "--json",
    )
    runner.responses[command] = json.dumps(
        {"name": "requests", "versions": ["2.31.0", "2.32.3", "2.30.0"]}
    )

    versions = WindowsOperations(runner).list_package_versions(
        environment, Package(name="requests", version="2.31.0", source=PackageSource.PYPI)
    )

    assert versions == ["2.32.3", "2.31.0", "2.30.0"]


def test_list_package_versions_pypi_falls_back_to_text_output(
    tmp_path: Path, fake_runner
) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    json_command = (
        str(environment.interpreter),
        "-m",
        "pip",
        "index",
        "versions",
        "requests",
        "--json",
    )
    text_command = (str(environment.interpreter), "-m", "pip", "index", "versions", "requests")
    runner = fake_runner(
        {
            json_command: "",
            text_command: (
                "requests (2.31.0)\n"
                "Available versions: 2.32.3, 2.31.0, 2.30.0\n"
                "  INSTALLED: 2.31.0\n"
                "  LATEST: 2.32.3\n"
            ),
        },
        returncodes={json_command: 1},
        stderrs={json_command: "ERROR: no such option: --json\n"},
    )

    versions = WindowsOperations(runner).list_package_versions(
        environment, Package(name="requests", version="2.31.0", source=PackageSource.PYPI)
    )

    assert versions == ["2.32.3", "2.31.0", "2.30.0"]
    assert runner.calls == [json_command, text_command]


def test_list_package_versions_keeps_unparseable_versions_at_end(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    command = (str(conda), "search", "pkg", "--json")
    runner.responses[command] = json.dumps(
        {"defaults": [{"version": "weird-build"}, {"version": "1.0.0"}]}
    )

    versions = operations.list_package_versions(
        environment, Package(name="pkg", version="1.0.0")
    )

    assert versions == ["1.0.0", "weird-build"]


def test_list_package_versions_raises_when_query_fails(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (
        str(environment.interpreter),
        "-m",
        "pip",
        "index",
        "versions",
        "missing",
        "--json",
    )
    runner = fake_runner(
        {command: ""},
        returncodes={command: 1},
        stderrs={command: "ERROR: No matching distribution"},
    )

    with pytest.raises(AppError):
        WindowsOperations(runner).list_package_versions(
            environment, Package(name="missing", version="1.0", source=PackageSource.PYPI)
        )


def test_check_dependencies_ok(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (str(environment.interpreter), "-m", "pip", "check")
    runner = fake_runner({command: "No broken requirements found.\n"})

    result = WindowsOperations(runner).check_dependencies(environment)

    assert result == DependencyCheck()
    assert result.ok


def test_check_dependencies_reports_conflicts(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (str(environment.interpreter), "-m", "pip", "check")
    conflict = "requests 2.31.0 has requirement urllib3<1.27, but you have urllib3 2.0.0."
    runner = fake_runner({command: conflict + "\n"}, returncodes={command: 1})

    result = WindowsOperations(runner).check_dependencies(environment)

    assert result.issues == [conflict]
    assert result.error == ""
    assert not result.ok


def test_check_dependencies_reports_missing_pip(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (str(environment.interpreter), "-m", "pip", "check")
    runner = fake_runner(
        {command: ""},
        returncodes={command: 1},
        stderrs={command: f"{environment.interpreter}: No module named pip\n"},
    )

    result = WindowsOperations(runner).check_dependencies(environment)

    assert result.issues == []
    assert result.error


def test_check_dependencies_failure_without_output_raises(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    command = (str(environment.interpreter), "-m", "pip", "check")
    runner = fake_runner({command: ""}, returncodes={command: 1})

    with pytest.raises(AppError):
        WindowsOperations(runner).check_dependencies(environment)


def _write_record(site_packages: Path, dist_name: str, entries: list[str]) -> None:
    dist_info = site_packages / f"{dist_name}.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "RECORD").write_text("\n".join(entries) + "\n", encoding="utf-8")


def test_list_packages_reads_sizes_from_record_and_conda_archive(
    tmp_path: Path, fake_runner
) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)
    site = environment.path / "Lib" / "site-packages"
    _write_record(
        site,
        "numpy-2.0.0",
        [
            "numpy/__init__.py,sha256=a,100",
            "numpy/__pycache__/__init__.cpython-312.pyc,,",
        ],
    )
    _write_record(site, "requests-2.32.0", ["requests/__init__.py,sha256=c,70"])
    meta = environment.path / "conda-meta"
    meta.mkdir()
    (meta / "numpy-2.0.0-py312_0.json").write_text(
        json.dumps({"name": "numpy", "version": "2.0.0", "size": 999}), encoding="utf-8"
    )
    (meta / "scipy-1.11.0-py312_0.json").write_text(
        json.dumps({"name": "scipy", "version": "1.11.0", "size": 12345}), encoding="utf-8"
    )
    runner.responses[(str(conda), "list", "-p", str(environment.path), "--json")] = json.dumps(
        [
            {"name": "numpy", "version": "2.0.0", "channel": "conda-forge"},
            {"name": "scipy", "version": "1.11.0", "channel": "defaults"},
            {"name": "requests", "version": "2.32.0", "channel": "pypi"},
        ]
    )

    packages = {package.name: package for package in operations.list_packages(environment)}

    assert (packages["numpy"].size_bytes, packages["numpy"].size_from_archive) == (100, False)
    assert (packages["scipy"].size_bytes, packages["scipy"].size_from_archive) == (12345, True)
    assert (packages["requests"].size_bytes, packages["requests"].size_from_archive) == (70, False)


def test_list_packages_missing_size_stays_unknown(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    runner = fake_runner({})
    runner.responses[
        (str(environment.interpreter), "-m", "pip", "list", "--format=json")
    ] = json.dumps([{"name": "requests", "version": "2.32.0"}])

    packages = WindowsOperations(runner).list_packages(environment)

    assert packages[0].size_bytes is None
    assert packages[0].size_from_archive is False


def test_activation_command_for_venv(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV)
    operations = WindowsOperations(fake_runner({}))

    powershell = operations.activation_command(environment, TerminalKind.POWERSHELL)
    cmd = operations.activation_command(environment, TerminalKind.CMD)

    assert powershell == f'& "{environment.path / "Scripts" / "Activate.ps1"}"'
    assert cmd == f'call "{environment.path / "Scripts" / "activate.bat"}"'


def test_activation_command_for_conda(tmp_path: Path, fake_runner) -> None:
    runner = fake_runner({})
    operations, conda = make_operations(tmp_path, runner)
    environment = make_environment(tmp_path, EnvKind.CONDA)

    powershell = operations.activation_command(environment, TerminalKind.POWERSHELL)
    cmd = operations.activation_command(environment, TerminalKind.CMD)

    assert "shell.powershell hook" in powershell
    assert f'conda activate "{environment.path}"' in powershell
    assert cmd == (
        f'call "{conda.parent.parent / "Scripts" / "activate.bat"}" "{environment.path}"'
    )


def test_directory_metrics_sums_nested_files(tmp_path: Path) -> None:
    nested = tmp_path / "Lib" / "site-packages"
    nested.mkdir(parents=True)
    (nested / "package.bin").write_bytes(b"x" * 120)
    (tmp_path / "root.bin").write_bytes(b"y" * 30)

    metrics = directory_metrics(tmp_path)

    assert metrics.size_bytes == 150
    assert metrics.writable
    assert metrics.modified_at > datetime(2000, 1, 1)


def test_remove_tree_reports_missing_path(tmp_path: Path) -> None:
    with pytest.raises(AppError) as error:
        remove_tree(tmp_path / "gone")

    assert error.value.kind is ErrorKind.NOT_FOUND


def test_remove_tree_clears_readonly_files(tmp_path: Path) -> None:
    target = tmp_path / "env"
    target.mkdir()
    readonly = target / "locked.txt"
    readonly.write_text("locked", encoding="utf-8")
    readonly.chmod(stat.S_IREAD)

    remove_tree(target)

    assert not target.exists()


def test_metrics_signature_changes_with_state_directory(tmp_path: Path) -> None:
    environment = tmp_path / "env"
    environment.mkdir()
    before = metrics_signature(environment)

    (environment / "Lib" / "site-packages").mkdir(parents=True)

    assert metrics_signature(environment) != before


def test_windows_provider_detects_orphan_venv_with_missing_base(
    tmp_path: Path, fake_runner
) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV, "orphan")
    (environment.path / "pyvenv.cfg").write_text(
        "home = C:\\missing-python\nversion = 3.12.0\n", encoding="utf-8"
    )

    assert WindowsProvider(fake_runner({})).is_orphaned(environment) is True


def test_windows_provider_accepts_venv_with_existing_base(tmp_path: Path, fake_runner) -> None:
    base = tmp_path / "Python313"
    base.mkdir()
    (base / "python.exe").write_bytes(b"")
    environment = make_environment(tmp_path, EnvKind.VENV, "dev")
    (environment.path / "pyvenv.cfg").write_text(
        f"home = {base}\nversion = 3.12.0\n", encoding="utf-8"
    )

    assert WindowsProvider(fake_runner({})).is_orphaned(environment) is False


def test_windows_provider_only_flags_venv_as_orphaned(tmp_path: Path, fake_runner) -> None:
    environment = make_environment(tmp_path, EnvKind.CONDA, "data")

    assert WindowsProvider(fake_runner({})).is_orphaned(environment) is False


def test_windows_provider_missing_venv_directory_is_not_orphaned(
    tmp_path: Path, fake_runner
) -> None:
    environment = make_environment(tmp_path, EnvKind.VENV, "gone")
    environment = environment.model_copy(
        update={"path": tmp_path / "missing", "interpreter": tmp_path / "missing" / "python.exe"}
    )

    assert WindowsProvider(fake_runner({})).is_orphaned(environment) is False


def test_windows_provider_delegates_metrics_port(tmp_path: Path, fake_runner) -> None:
    (tmp_path / "payload.bin").write_bytes(b"x" * 10)
    provider = WindowsProvider(fake_runner({}))

    assert provider.metrics_signature(tmp_path) == metrics_signature(tmp_path)
    assert provider.directory_metrics(tmp_path).size_bytes == 10


def test_provider_inspect_conda_does_not_run_subprocess(
    tmp_path: Path, fake_runner, monkeypatch
) -> None:
    root = tmp_path / "miniconda3"
    base = root
    (base / "conda-meta").mkdir(parents=True)
    (base / "python.exe").write_bytes(b"")
    (base / "conda-meta" / "python-3.12.4-h1234_0.json").write_text(
        "{}", encoding="utf-8"
    )
    data = root / "envs" / "data"
    (data / "conda-meta").mkdir(parents=True)
    (data / "python.exe").write_bytes(b"")
    (data / "conda-meta" / "python-3.11.9-h1234_0.json").write_text(
        "{}", encoding="utf-8"
    )
    conda = root / "Scripts" / "conda.exe"
    conda.parent.mkdir(parents=True)
    conda.write_bytes(b"")
    runner = fake_runner({})
    monkeypatch.setattr(
        "envarium.platforms.windows.provider.find_conda", lambda: conda
    )
    provider = WindowsProvider(runner)

    inspected_base = provider.inspect(base)
    inspected_data = provider.inspect(data)

    assert inspected_base is not None
    assert inspected_base.name == "base"
    assert inspected_base.is_base is True
    assert inspected_data is not None
    assert inspected_data.name == "data"
    assert inspected_data.is_base is False
    assert inspected_data.version == "3.11.9"
    assert runner.calls == []

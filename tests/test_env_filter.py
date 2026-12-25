from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from envarium.core.models import Environment, EnvKind
from envarium.ui.widgets.env_filter import EnvironmentFilter, version_branch
from envarium.ui.widgets.env_table import SORT_ROLE, EnvironmentTableModel


@pytest.fixture(scope="module")
def app() -> QCoreApplication:
    return QCoreApplication.instance() or QCoreApplication([])


def make_environment(root: Path, name: str, kind: EnvKind, version: str) -> Environment:
    path = root / name
    return Environment(
        name=name,
        path=path,
        kind=kind,
        version=version,
        interpreter=path / "Scripts" / "python.exe",
    )


@pytest.fixture
def proxy(app: QCoreApplication, tmp_path: Path) -> EnvironmentFilter:
    model = EnvironmentTableModel()
    model.set_environments(
        [
            make_environment(tmp_path, "Python312", EnvKind.PYTHON, "3.12.7"),
            make_environment(tmp_path, "miniconda3", EnvKind.CONDA, "3.12.8"),
            make_environment(tmp_path, "data-science", EnvKind.CONDA, "3.11.9"),
            make_environment(tmp_path, ".venv", EnvKind.VENV, "3.13.5"),
            make_environment(tmp_path, "legacy", EnvKind.VENV, "3.1.2"),
        ]
    )
    proxy = EnvironmentFilter()
    proxy.setSourceModel(model)
    proxy.setSortRole(SORT_ROLE)
    return proxy


def names(proxy: EnvironmentFilter) -> list[str]:
    return [proxy.index(row, 0).data() for row in range(proxy.rowCount())]


def test_version_branch_keeps_major_and_minor() -> None:
    assert version_branch("3.12.4") == "3.12"
    assert version_branch("3.1") == "3.1"
    assert version_branch("") == ""


def test_filter_by_kind(proxy: EnvironmentFilter) -> None:
    proxy.set_kind(EnvKind.CONDA)

    assert sorted(names(proxy)) == ["data-science", "miniconda3"]


def test_filter_by_version_does_not_match_prefix(proxy: EnvironmentFilter) -> None:
    proxy.set_version("3.1")

    assert names(proxy) == ["legacy"]


def test_filter_by_needle_matches_name_and_path(proxy: EnvironmentFilter) -> None:
    proxy.set_needle("VENV")

    assert names(proxy) == [".venv"]


def test_filters_combine(proxy: EnvironmentFilter) -> None:
    proxy.set_kind(EnvKind.CONDA)
    proxy.set_version("3.11")

    assert names(proxy) == ["data-science"]

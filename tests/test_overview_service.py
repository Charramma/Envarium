from __future__ import annotations

from pathlib import Path

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError
from envarium.core.models import (
    CondaRuntime,
    Environment,
    EnvKind,
    Package,
    PythonToolchain,
    SystemInfo,
)
from envarium.services.overview_service import OverviewService

SYSTEM = SystemInfo(
    name="Windows",
    release="11",
    version="10.0.22631",
    machine="x64",
    display="Windows 11 / x64",
)


class FakeProbe:
    def __init__(self) -> None:
        self.toolchain_inputs: list[list[Environment]] = []
        self.upgraded: list[Path] = []
        self.cleaned_pip: list[Path] = []
        self.cleaned_conda: list[Path] = []

    def system_info(self) -> SystemInfo:
        return SYSTEM

    def python_toolchains(
        self, installations: list[Environment]
    ) -> list[PythonToolchain]:
        self.toolchain_inputs.append(list(installations))
        return [PythonToolchain(environment=item) for item in installations]

    def conda_runtime(self) -> CondaRuntime | None:
        return CondaRuntime(executable=Path("C:/miniconda3/conda.exe"), version="24.9.2")

    def upgrade_pip(self, interpreter: Path, log, cancel: CancelToken) -> None:
        log("upgrading")
        self.upgraded.append(interpreter)

    def upgrade_conda(self, executable: Path, log, cancel: CancelToken) -> None:
        log("upgrading conda")
        self.upgraded.append(executable)

    def clean_pip_cache(self, interpreter: Path, log, cancel: CancelToken) -> None:
        log("cleaning pip cache")
        self.cleaned_pip.append(interpreter)

    def clean_conda(self, executable: Path, log, cancel: CancelToken) -> None:
        log("cleaning conda cache")
        self.cleaned_conda.append(executable)


class FakeOperator:
    def __init__(
        self,
        packages: dict[str, list[Package]] | None = None,
        failures: set[str] | None = None,
    ) -> None:
        self.packages = packages or {}
        self.failures = failures or set()
        self.calls: list[Environment] = []

    def list_packages(self, environment: Environment) -> list[Package]:
        self.calls.append(environment)
        if environment.name in self.failures:
            raise AppError("读取失败")
        return list(self.packages.get(environment.key, []))


def make_environment(tmp_path: Path, kind: EnvKind, name: str) -> Environment:
    path = tmp_path / name
    path.mkdir(parents=True)
    return Environment(
        name=name, path=path, kind=kind, version="3.12.0", interpreter=path / "python.exe"
    )


def test_snapshot_partitions_environments_by_kind(tmp_path: Path) -> None:
    probe = FakeProbe()
    service = OverviewService(probe, FakeOperator())
    python = make_environment(tmp_path, EnvKind.PYTHON, "Python313")
    venv = make_environment(tmp_path, EnvKind.VENV, "dev")
    conda = make_environment(tmp_path, EnvKind.CONDA, "base")

    data = service.snapshot([python, venv, conda])

    assert [item.name for item in data.venvs] == ["dev"]
    assert [item.name for item in data.conda_environments] == ["base"]
    assert [item.environment.name for item in data.pythons] == ["Python313"]
    assert data.system == SYSTEM
    assert data.conda is not None and data.conda.version == "24.9.2"
    assert probe.toolchain_inputs == [[python]]


def test_upgrade_pip_delegates_to_probe_with_interpreter(tmp_path: Path) -> None:
    probe = FakeProbe()
    service = OverviewService(probe, FakeOperator())
    environment = make_environment(tmp_path, EnvKind.PYTHON, "Python313")
    toolchain = PythonToolchain(environment=environment)
    lines: list[str] = []

    service.upgrade_pip(toolchain, lines.append, CancelToken())

    assert probe.upgraded == [environment.interpreter]
    assert lines == ["upgrading"]


def test_clean_methods_delegate_to_probe() -> None:
    probe = FakeProbe()
    service = OverviewService(probe, FakeOperator())
    interpreter = Path("C:/Python313/python.exe")
    conda = Path("C:/miniconda3/Scripts/conda.exe")
    lines: list[str] = []

    service.clean_pip_cache(interpreter, lines.append, CancelToken())
    service.clean_conda(conda, lines.append, CancelToken())

    assert probe.cleaned_pip == [interpreter]
    assert probe.cleaned_conda == [conda]
    assert lines == ["cleaning pip cache", "cleaning conda cache"]


def test_hygiene_reports_duplicates_across_available_environments(tmp_path: Path) -> None:
    python = make_environment(tmp_path, EnvKind.PYTHON, "Python313")
    dev = make_environment(tmp_path, EnvKind.VENV, "dev")
    base = make_environment(tmp_path, EnvKind.CONDA, "base")
    operator = FakeOperator(
        packages={
            python.key: [
                Package(name="numpy", version="1.26.4"),
                Package(name="requests", version="2.31.0"),
            ],
            dev.key: [
                Package(name="NumPy", version="2.0.0"),
                Package(name="requests", version="2.32.3"),
                Package(name="pandas", version="2.2.0"),
            ],
            base.key: [
                Package(name="numpy", version="1.24.0"),
                Package(name="requests", version="2.31.0"),
            ],
        }
    )
    service = OverviewService(FakeProbe(), operator)

    report = service.hygiene([python, dev, base], CancelToken())

    assert report.scanned_environments == 3
    assert report.skipped_environments == []
    assert [
        (item.name, item.environment_count, item.versions)
        for item in report.duplicate_packages
    ] == [
        ("numpy", 3, ["2.0.0", "1.26.4", "1.24.0"]),
        ("requests", 3, ["2.32.3", "2.31.0"]),
    ]


def test_hygiene_skips_failed_environments_and_reports_them(tmp_path: Path) -> None:
    first = make_environment(tmp_path, EnvKind.VENV, "first")
    broken = make_environment(tmp_path, EnvKind.VENV, "broken")
    third = make_environment(tmp_path, EnvKind.CONDA, "third")
    operator = FakeOperator(
        packages={
            first.key: [Package(name="numpy", version="2.0.0")],
            third.key: [Package(name="numpy", version="1.26.4")],
        },
        failures={"broken"},
    )
    service = OverviewService(FakeProbe(), operator)

    report = service.hygiene([first, broken, third], CancelToken())

    assert report.scanned_environments == 2
    assert report.skipped_environments == ["broken"]
    assert [(item.name, item.environment_count) for item in report.duplicate_packages] == [
        ("numpy", 2)
    ]


def test_hygiene_ignores_unavailable_and_orphaned_environments(tmp_path: Path) -> None:
    available = make_environment(tmp_path, EnvKind.VENV, "available")
    orphaned = make_environment(tmp_path, EnvKind.VENV, "orphaned").model_copy(
        update={"orphaned": True, "available": False}
    )
    gone = make_environment(tmp_path, EnvKind.VENV, "gone").model_copy(
        update={"available": False}
    )
    operator = FakeOperator(
        packages={available.key: [Package(name="requests", version="2.32.3")]}
    )
    service = OverviewService(FakeProbe(), operator)

    report = service.hygiene([available, orphaned, gone], CancelToken())

    assert report.scanned_environments == 1
    assert report.duplicate_packages == []
    assert operator.calls == [available]

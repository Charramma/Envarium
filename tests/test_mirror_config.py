from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from envarium.core.errors import AppError, ErrorKind
from envarium.core.mirror_presets import MIRRORS
from envarium.platforms.windows.mirror_config import (
    WindowsMirrorConfig,
    write_conda_mirror,
    write_pip_mirror,
)

TSINGHUA = next(mirror for mirror in MIRRORS if mirror.key == "tsinghua")
ALIYUN = next(mirror for mirror in MIRRORS if mirror.key == "aliyun")
OFFICIAL = next(mirror for mirror in MIRRORS if mirror.key == "official")
CONDA = Path("conda.exe")


def test_write_pip_mirror_keeps_comments_and_other_sections(tmp_path: Path) -> None:
    path = tmp_path / "pip.ini"
    path.write_text(
        "; 用户注释\n"
        "[global]\n"
        "timeout = 30\n"
        "index-url = https://old.example/simple\n"
        "\n"
        "[install]\n"
        "trusted-host = pypi.example\n",
        encoding="utf-8",
    )

    write_pip_mirror("https://mirror.example/simple", path)

    text = path.read_text(encoding="utf-8")
    assert "; 用户注释" in text
    assert "timeout = 30" in text
    assert "index-url = https://mirror.example/simple" in text
    assert "https://old.example/simple" not in text
    assert "[install]" in text
    assert "trusted-host = pypi.example" in text


def test_write_pip_mirror_official_removes_only_index_url(tmp_path: Path) -> None:
    path = tmp_path / "pip.ini"
    path.write_text(
        "[global]\ntimeout = 30\nindex-url = https://mirror.example/simple\n"
        "[install]\ntrusted-host = pypi.example\n",
        encoding="utf-8",
    )

    write_pip_mirror("", path)

    text = path.read_text(encoding="utf-8")
    assert "index-url" not in text
    assert "timeout = 30" in text
    assert "[install]" in text
    assert "trusted-host = pypi.example" in text


def test_write_pip_mirror_creates_missing_file_only_for_mirror(tmp_path: Path) -> None:
    path = tmp_path / "pip" / "pip.ini"

    write_pip_mirror("", path)
    assert not path.exists()

    write_pip_mirror("https://mirror.example/simple", path)
    assert "index-url = https://mirror.example/simple" in path.read_text(encoding="utf-8")


def test_write_pip_mirror_adds_global_section_when_missing(tmp_path: Path) -> None:
    path = tmp_path / "pip.ini"
    path.write_text("[install]\ntrusted-host = pypi.example\n", encoding="utf-8")

    write_pip_mirror("https://mirror.example/simple", path)

    text = path.read_text(encoding="utf-8")
    assert "[global]" in text
    assert "index-url = https://mirror.example/simple" in text
    assert "trusted-host = pypi.example" in text


def test_write_conda_mirror_keeps_custom_channels_and_targets_user_rc(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    rc = tmp_path / ".condarc"
    rc.write_text("channels:\n", encoding="utf-8")
    current = [*TSINGHUA.conda_channels, "conda-forge", "https://custom.example/label/dev"]
    responses = {
        (str(CONDA), "config", "--file", str(rc), "--show", "channels", "--json"): json.dumps(
            {"channels": current}
        ),
        (str(CONDA), "config", "--file", str(rc), "--remove-key", "channels"): "",
    }
    desired = [*ALIYUN.conda_channels, "conda-forge", "https://custom.example/label/dev"]
    for channel in reversed(desired):
        responses[
            (str(CONDA), "config", "--file", str(rc), "--add", "channels", channel)
        ] = ""
    runner = fake_runner(responses)

    write_conda_mirror(runner, CONDA, rc, ALIYUN.conda_channels)

    config_calls = runner.calls[1:]
    assert all("--file" in call and str(rc) in call for call in config_calls)
    assert runner.calls[0] == (
        str(CONDA),
        "config",
        "--file",
        str(rc),
        "--show",
        "channels",
        "--json",
    )
    adds = [call[-1] for call in runner.calls if "--add" in call]
    # --add 插到列表最前，因此按倒序执行后列表顺序为 desired
    assert adds == list(reversed(desired))


def test_write_conda_mirror_official_only_removes_preset_mirrors(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    rc = tmp_path / ".condarc"
    rc.write_text("channels:\n", encoding="utf-8")
    current = [*TSINGHUA.conda_channels, "conda-forge"]
    runner = fake_runner(
        {
            (str(CONDA), "config", "--file", str(rc), "--show", "channels", "--json"): json.dumps(
                {"channels": current}
            ),
            (str(CONDA), "config", "--file", str(rc), "--remove-key", "channels"): "",
            (
                str(CONDA),
                "config",
                "--file",
                str(rc),
                "--add",
                "channels",
                "conda-forge",
            ): "",
        }
    )

    write_conda_mirror(runner, CONDA, rc, OFFICIAL.conda_channels)

    adds = [call[-1] for call in runner.calls if "--add" in call]
    assert adds == ["conda-forge"]


def test_write_conda_mirror_skips_when_channels_already_match(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    rc = tmp_path / ".condarc"
    rc.write_text("channels:\n", encoding="utf-8")
    channel = TSINGHUA.conda_channels[0]
    runner = fake_runner(
        {
            (str(CONDA), "config", "--file", str(rc), "--show", "channels", "--json"): json.dumps(
                {"channels": [channel]}
            )
        }
    )

    write_conda_mirror(runner, CONDA, rc, (channel,))

    assert runner.calls == [
        (str(CONDA), "config", "--file", str(rc), "--show", "channels", "--json")
    ]


def test_write_conda_mirror_ignores_missing_rc_for_official(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    rc = tmp_path / ".condarc"
    runner = fake_runner({})

    write_conda_mirror(runner, CONDA, rc, OFFICIAL.conda_channels)

    assert runner.calls == []
    assert not rc.exists()


def test_write_conda_mirror_raises_on_failed_command(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    rc = tmp_path / ".condarc"
    rc.write_text("channels:\n", encoding="utf-8")
    show = (str(CONDA), "config", "--file", str(rc), "--show", "channels", "--json")
    runner = fake_runner({show: ""}, returncodes={show: 1})

    with pytest.raises(AppError) as error:
        write_conda_mirror(runner, CONDA, rc, OFFICIAL.conda_channels)

    assert error.value.kind is ErrorKind.COMMAND


def _apply_responses(
    rc: Path, *, current: list[str], channels: tuple[str, ...]
) -> dict[tuple[str, ...], str]:
    responses = {
        (str(CONDA), "info", "--json"): json.dumps({"user_rc_path": str(rc)}),
        (str(CONDA), "config", "--file", str(rc), "--show", "channels", "--json"): json.dumps(
            {"channels": current}
        ),
    }
    preset = {channel for mirror in MIRRORS for channel in mirror.conda_channels}
    desired = [*channels, *(channel for channel in current if channel not in preset)]
    if desired != current:
        if current:
            responses[(str(CONDA), "config", "--file", str(rc), "--remove-key", "channels")] = ""
        for channel in reversed(desired):
            responses[
                (str(CONDA), "config", "--file", str(rc), "--add", "channels", channel)
            ] = ""
    return responses


def test_apply_and_restore_round_trip_keeps_original_files(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    pip_path = tmp_path / "pip.ini"
    original_pip = "; 保留注释\n[global]\ntimeout = 30\nindex-url = https://origin.example/simple\n"
    pip_path.write_text(original_pip, encoding="utf-8")
    rc = tmp_path / ".condarc"
    original_rc = "channels:\n  - conda-forge\n"
    rc.write_text(original_rc, encoding="utf-8")
    backup_dir = tmp_path / "backup"

    runner = fake_runner(
        _apply_responses(rc, current=["conda-forge"], channels=TSINGHUA.conda_channels)
    )
    config = WindowsMirrorConfig(
        runner, conda=CONDA, pip_ini=pip_path, backup_dir=backup_dir
    )
    assert config.backup_available() is False

    config.apply(TSINGHUA)

    assert config.backup_available() is True
    assert TSINGHUA.pip_index_url in pip_path.read_text(encoding="utf-8")
    assert "; 保留注释" in pip_path.read_text(encoding="utf-8")
    assert "conda-forge" in [call[-1] for call in runner.calls if "--add" in call]

    config.restore()

    assert pip_path.read_text(encoding="utf-8") == original_pip
    assert rc.read_text(encoding="utf-8") == original_rc
    assert config.backup_available() is False
    assert not backup_dir.exists()


def test_repeated_apply_keeps_first_snapshot(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    pip_path = tmp_path / "pip.ini"
    original_pip = "[global]\ntimeout = 30\n"
    pip_path.write_text(original_pip, encoding="utf-8")
    rc = tmp_path / ".condarc"
    original_rc = "channels:\n  - conda-forge\n"
    rc.write_text(original_rc, encoding="utf-8")
    backup_dir = tmp_path / "backup"

    WindowsMirrorConfig(
        fake_runner(
            _apply_responses(
                rc, current=["conda-forge"], channels=TSINGHUA.conda_channels
            )
        ),
        conda=CONDA,
        pip_ini=pip_path,
        backup_dir=backup_dir,
    ).apply(TSINGHUA)
    current = [*TSINGHUA.conda_channels, "conda-forge"]
    config = WindowsMirrorConfig(
        fake_runner(_apply_responses(rc, current=current, channels=ALIYUN.conda_channels)),
        conda=CONDA,
        pip_ini=pip_path,
        backup_dir=backup_dir,
    )
    config.apply(ALIYUN)

    config.restore()

    assert pip_path.read_text(encoding="utf-8") == original_pip
    assert rc.read_text(encoding="utf-8") == original_rc


def test_apply_and_restore_removes_files_that_did_not_exist(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    pip_path = tmp_path / "pip.ini"
    rc = tmp_path / ".condarc"
    backup_dir = tmp_path / "backup"
    first, second = TSINGHUA.conda_channels
    runner = fake_runner(
        {
            (str(CONDA), "info", "--json"): json.dumps({"user_rc_path": str(rc)}),
            (str(CONDA), "config", "--file", str(rc), "--add", "channels", second): "",
            (str(CONDA), "config", "--file", str(rc), "--add", "channels", first): "",
        }
    )
    config = WindowsMirrorConfig(
        runner, conda=CONDA, pip_ini=pip_path, backup_dir=backup_dir
    )

    config.apply(TSINGHUA)

    assert pip_path.is_file()
    assert not rc.exists()
    # 模拟 conda 写入后生成用户级 .condarc
    rc.write_text("channels:\n", encoding="utf-8")

    config.restore()

    assert not pip_path.exists()
    assert not rc.exists()
    assert not backup_dir.exists()


def test_apply_does_not_touch_pip_when_conda_info_fails(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    pip_path = tmp_path / "pip.ini"
    original = "[global]\ntimeout = 30\n"
    pip_path.write_text(original, encoding="utf-8")
    backup_dir = tmp_path / "backup"
    runner = fake_runner({(str(CONDA), "info", "--json"): "{}"})
    config = WindowsMirrorConfig(
        runner, conda=CONDA, pip_ini=pip_path, backup_dir=backup_dir
    )

    with pytest.raises(AppError):
        config.apply(TSINGHUA)

    assert pip_path.read_text(encoding="utf-8") == original
    assert config.backup_available() is False


def test_restore_without_backup_raises(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    config = WindowsMirrorConfig(
        fake_runner({}), conda=CONDA, pip_ini=tmp_path / "pip.ini", backup_dir=tmp_path / "b"
    )

    with pytest.raises(AppError) as error:
        config.restore()

    assert error.value.kind is ErrorKind.INVALID


def test_restore_reports_corrupted_manifest(
    tmp_path: Path, fake_runner: Callable[..., object]
) -> None:
    backup_dir = tmp_path / "backup"
    backup_dir.mkdir()
    (backup_dir / "manifest.json").write_text("{broken", encoding="utf-8")
    config = WindowsMirrorConfig(
        fake_runner({}), conda=CONDA, pip_ini=tmp_path / "pip.ini", backup_dir=backup_dir
    )

    with pytest.raises(AppError) as error:
        config.restore()

    assert error.value.kind is ErrorKind.INVALID

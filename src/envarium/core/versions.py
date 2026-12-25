"""版本号排序：按 PEP 440 语义比较，无法解析的版本排在末尾。"""

from __future__ import annotations

from collections.abc import Iterable

from packaging.version import InvalidVersion, Version


def sort_versions(versions: Iterable[str], *, reverse: bool = True) -> list[str]:
    """去重、去空白后按语义版本排序；非法版本号始终排在有效版本之后。"""
    valid: list[str] = []
    invalid: list[str] = []
    for version in {version.strip() for version in versions if version.strip()}:
        try:
            Version(version)
        except InvalidVersion:
            invalid.append(version)
        else:
            valid.append(version)
    return sorted(valid, key=Version, reverse=reverse) + sorted(invalid, reverse=reverse)

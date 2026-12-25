"""环境列表筛选：类型、主次版本与关键字三个条件的组合。"""

from __future__ import annotations

from typing import Protocol, cast

from PySide6.QtCore import QModelIndex, QSortFilterProxyModel

from envarium.core.models import Environment, EnvKind


def version_branch(version: str) -> str:
    """版本筛选的粒度：主次版本，例如 3.12.4 -> 3.12。"""
    return ".".join(version.split(".")[:2])


class EnvironmentSource(Protocol):
    """筛选器对源模型的最低要求。"""

    def environment_at(self, row: int) -> Environment: ...


class EnvironmentFilter(QSortFilterProxyModel):
    """按类型、主次版本与关键字过滤环境列表。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._needle = ""
        self._kind: EnvKind | None = None
        self._version = ""

    def set_needle(self, needle: str) -> None:
        self.beginFilterChange()
        self._needle = needle.strip().lower()
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def set_kind(self, kind: EnvKind | None) -> None:
        self.beginFilterChange()
        self._kind = kind
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def set_version(self, version: str) -> None:
        self.beginFilterChange()
        self._version = version
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = cast(EnvironmentSource, self.sourceModel())
        environment = model.environment_at(source_row)
        if self._kind is not None and environment.kind is not self._kind:
            return False
        if self._version and version_branch(environment.version) != self._version:
            return False
        if not self._needle:
            return True
        return (
            self._needle in environment.name.lower()
            or self._needle in str(environment.path).lower()
        )

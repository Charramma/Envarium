"""包管理页：查看包信息、处理依赖冲突，执行安装、卸载与升级。"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from envarium.core.cancellation import CancelToken
from envarium.core.models import (
    DependencyCheck,
    Environment,
    EnvKind,
    Package,
    PackageSnapshot,
    PackageSource,
)
from envarium.core.ports import LineSink
from envarium.services.package_service import PackageService
from envarium.ui.formatting import format_size
from envarium.ui.labels import KIND_LABELS, PACKAGE_SOURCE_LABELS
from envarium.ui.tasks import BackgroundRunner, JobHandle
from envarium.ui.widgets.combo import ComboBox
from envarium.ui.widgets.page_header import PageHeader

_HEADERS = ("名称", "版本", "大小", "来源")
_SIZE_COLUMN = 2
_INVALID_INDEX = QModelIndex()
PackageKey = tuple[str, str, str]


class PackageTableModel(QAbstractTableModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._packages: list[Package] = []
        self._mono = QFont("Consolas")
        self._mono.setPointSize(10)

    def package_at(self, row: int) -> Package:
        return self._packages[row]

    def set_packages(self, packages: list[Package]) -> None:
        self.beginResetModel()
        self._packages = list(packages)
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = _INVALID_INDEX) -> int:
        return 0 if parent.isValid() else len(self._packages)

    def columnCount(self, parent: QModelIndex = _INVALID_INDEX) -> int:
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0):
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section]
        if role == Qt.ItemDataRole.TextAlignmentRole and section == _SIZE_COLUMN:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def data(self, index: QModelIndex, role: int = 0):
        if not index.isValid():
            return None
        package = self._packages[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            if index.column() == 0:
                return package.name
            if index.column() == 1:
                return package.version
            if index.column() == _SIZE_COLUMN:
                if package.size_bytes is None:
                    return "—"
                return format_size(package.size_bytes)
            return PACKAGE_SOURCE_LABELS[package.source]
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() == _SIZE_COLUMN:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.FontRole and index.column() in (1, _SIZE_COLUMN):
            return self._mono
        if role == Qt.ItemDataRole.ToolTipRole:
            if index.column() == _SIZE_COLUMN:
                if package.size_bytes is None:
                    return "未找到该包的大小记录"
                if package.size_from_archive:
                    return "conda 归档包大小，解压后实际占用可能更大"
                return "已安装文件大小（来自 RECORD）"
            return f"{package.name} {package.version}（{PACKAGE_SOURCE_LABELS[package.source]}）"
        return None


class _PackageFilter(QSortFilterProxyModel):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._needle = ""

    def set_needle(self, needle: str) -> None:
        self._needle = needle.strip().lower()
        self.beginFilterChange()
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        if not self._needle:
            return True
        package: Package = self.sourceModel().package_at(source_row)
        return self._needle in package.name.lower()

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        if left.column() == _SIZE_COLUMN:
            model: PackageTableModel = self.sourceModel()
            left_size = model.package_at(left.row()).size_bytes
            right_size = model.package_at(right.row()).size_bytes
            return (left_size if left_size is not None else -1) < (
                right_size if right_size is not None else -1
            )
        return super().lessThan(left, right)


class PackagesPage(QWidget):
    def __init__(
        self,
        service: PackageService,
        runner: BackgroundRunner,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._runner = runner
        self._environments: list[Environment] = []
        self._by_key: dict[str, Environment] = {}
        self._packages: list[Package] = []
        self._busy = False
        self._job: JobHandle | None = None
        self._version_cache: dict[PackageKey, list[str]] = {}
        self._version_request = 0
        self._versions_key: PackageKey | None = None
        self._versions_failed = False

        self._combo = ComboBox()
        self._combo.setMinimumWidth(360)

        self._refresh_button = QPushButton("刷新")
        self._update_all_button = QPushButton("全部更新")
        self._status = QLabel()
        self._status.setObjectName("StatusLabel")

        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索包名")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(220)

        self._conflict = QLabel()
        self._conflict.setObjectName("WarningLabel")
        self._conflict.setWordWrap(True)
        self._conflict.setVisible(False)

        self._model = PackageTableModel(self)
        self._proxy = _PackageFilter(self)
        self._proxy.setSourceModel(self._model)

        self._table = QTableView()
        self._table.setModel(self._proxy)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setShowGrid(False)
        self._table.setWordWrap(False)
        self._table.setAlternatingRowColors(True)
        self._table.setSortingEnabled(True)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(38)
        self._table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        header = self._table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(_SIZE_COLUMN, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(1, 150)
        self._table.setColumnWidth(_SIZE_COLUMN, 100)
        self._table.setColumnWidth(3, 90)

        self._install_input = QLineEdit()
        self._install_input.setPlaceholderText(
            "输入包名，多个用空格分隔，例如 numpy pandas==2.2.0"
        )
        self._source_combo = ComboBox()
        for source in PackageSource:
            self._source_combo.addItem(PACKAGE_SOURCE_LABELS[source], source.value)
        self._source_combo.setFixedWidth(110)
        self._install_button = QPushButton("安装")
        self._install_button.setObjectName("Primary")

        self._version_combo = ComboBox()
        self._version_combo.setFixedWidth(180)
        self._apply_version_button = QPushButton("切换版本")
        self._upgrade_button = QPushButton("升级到最新")
        self._uninstall_button = QPushButton("卸载")
        self._cancel_button = QPushButton("取消")
        self._cancel_button.setVisible(False)

        environment_label = QLabel("当前环境")
        environment_label.setObjectName("FieldLabel")
        environment_row = QHBoxLayout()
        environment_row.setContentsMargins(0, 0, 0, 0)
        environment_row.setSpacing(8)
        environment_row.addWidget(environment_label)
        environment_row.addWidget(self._combo)
        environment_row.addWidget(self._refresh_button)
        environment_row.addWidget(self._update_all_button)
        environment_row.addStretch(1)

        search_row = QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(8)
        search_row.addWidget(self._search)
        search_row.addStretch(1)

        install_bar = QFrame()
        install_bar.setObjectName("CommandBar")
        install_row = QHBoxLayout(install_bar)
        install_row.setContentsMargins(8, 8, 8, 8)
        install_row.setSpacing(8)
        install_row.addWidget(self._install_input, 1)
        install_row.addWidget(self._source_combo)
        install_row.addWidget(self._install_button)

        package_row = QHBoxLayout()
        package_row.setContentsMargins(0, 0, 0, 0)
        package_row.setSpacing(8)
        package_row.addWidget(self._version_combo)
        package_row.addWidget(self._apply_version_button)
        package_row.addWidget(self._upgrade_button)
        package_row.addStretch(1)
        package_row.addWidget(self._uninstall_button)
        package_row.addWidget(self._cancel_button)

        header = PageHeader("包管理", "查看并管理所选环境中的已安装包")
        header.add_action(self._status)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(header)
        layout.addLayout(environment_row)
        layout.addLayout(search_row)
        layout.addWidget(self._conflict)
        layout.addWidget(self._table, 1)
        layout.addWidget(install_bar)
        layout.addLayout(package_row)

        self._combo.currentIndexChanged.connect(self._on_environment_changed)
        self._refresh_button.clicked.connect(self._reload)
        self._update_all_button.clicked.connect(self._upgrade_all)
        self._search.textChanged.connect(self._proxy.set_needle)
        self._table.selectionModel().currentRowChanged.connect(
            lambda _current, _previous: self._on_selection_changed()
        )
        self._version_combo.currentIndexChanged.connect(
            lambda _index: self._update_buttons()
        )
        self._apply_version_button.clicked.connect(self._apply_version)
        self._upgrade_button.clicked.connect(self._upgrade_latest)
        self._install_button.clicked.connect(self._install)
        self._uninstall_button.clicked.connect(self._uninstall)
        self._cancel_button.clicked.connect(self._cancel_stream)
        self._install_input.returnPressed.connect(self._install)

        self._update_buttons()

    def set_environments(self, environments: list[Environment]) -> None:
        previous = self._current_key()
        self._environments = list(environments)
        self._by_key = {environment.key: environment for environment in environments}
        self._combo.blockSignals(True)
        self._combo.clear()
        for environment in environments:
            suffix = "" if environment.available else "（已失效）"
            version = environment.version or "—"
            self._combo.addItem(
                f"{environment.name} · {KIND_LABELS[environment.kind]} · {version}{suffix}",
                environment.key,
            )
        if self._combo.count():
            index = self._combo.findData(previous) if previous else -1
            self._combo.setCurrentIndex(index if index >= 0 else 0)
        self._combo.blockSignals(False)
        self._on_environment_changed()

    def show_environment(self, environment: Environment) -> None:
        index = self._combo.findData(environment.key)
        if index < 0:
            return
        if index == self._combo.currentIndex():
            self._on_environment_changed()
        else:
            self._combo.setCurrentIndex(index)

    def _current_key(self) -> str | None:
        return self._combo.currentData() if self._combo.count() else None

    def _current_environment(self) -> Environment | None:
        key = self._current_key()
        return self._by_key.get(key) if key else None

    def _is_current(self, environment: Environment) -> bool:
        return self._current_key() == environment.key

    def _on_environment_changed(self) -> None:
        environment = self._current_environment()
        self._packages = []
        self._model.set_packages([])
        self._search.clear()
        self._clear_versions()
        self._set_conflict(None)
        self._update_buttons()
        if environment is None:
            self._status.setText("未选择环境")
            return
        self._reload()

    def _reload(self) -> None:
        environment = self._current_environment()
        if environment is None or self._busy:
            return
        self._refresh_button.setEnabled(False)
        self._status.setText("正在读取包列表…")
        self._runner.submit(
            lambda _cancel: self._service.inspect(environment),
            on_done=lambda snapshot: self._on_snapshot(environment, snapshot),
            on_error=lambda error: self._on_snapshot_failed(environment, error),
        )

    def _on_snapshot(self, environment: Environment, snapshot: PackageSnapshot) -> None:
        self._refresh_button.setEnabled(True)
        if not self._is_current(environment):
            return
        selected = self._selected_package()
        selected_key = (
            (selected.name.lower(), selected.source) if selected is not None else None
        )
        selection = self._table.selectionModel()
        selection.blockSignals(True)
        try:
            self._packages = snapshot.packages
            self._model.set_packages(snapshot.packages)
            self._restore_selection(selected_key)
        finally:
            selection.blockSignals(False)
        self._set_conflict(snapshot.dependency_check)
        self._status.setText(f"共 {len(snapshot.packages)} 个包")
        self._sync_versions()
        self._update_buttons()

    def _on_snapshot_failed(self, environment: Environment, error: Exception) -> None:
        self._refresh_button.setEnabled(True)
        if not self._is_current(environment):
            return
        self._set_conflict(None)
        self._status.setText(f"读取失败：{error}")

    def _restore_selection(self, selected_key: tuple[str, PackageSource] | None) -> None:
        if selected_key is not None:
            for row, package in enumerate(self._packages):
                if (package.name.lower(), package.source) == selected_key:
                    proxy_index = self._proxy.mapFromSource(self._model.index(row, 0))
                    self._table.setCurrentIndex(proxy_index)
                    self._table.scrollTo(proxy_index)
                    return
        self._table.selectionModel().clear()

    def _set_conflict(self, check: DependencyCheck | None) -> None:
        if check is None or check.ok:
            self._conflict.clear()
            self._conflict.setToolTip("")
            self._conflict.setVisible(False)
            return
        if check.error:
            self._conflict.setText(f"依赖检查不可用：{check.error}")
            self._conflict.setToolTip(check.error)
        else:
            summary = (
                f"pip check 发现 {len(check.issues)} 项依赖冲突：{check.issues[0]}"
            )
            if len(check.issues) > 1:
                summary += f" 等 {len(check.issues)} 项"
            self._conflict.setText(summary)
            self._conflict.setToolTip("\n".join(check.issues))
        self._conflict.setVisible(True)

    def _selected_package(self) -> Package | None:
        index = self._table.currentIndex()
        if not index.isValid():
            return None
        return self._model.package_at(self._proxy.mapToSource(index).row())

    @staticmethod
    def _package_key(environment: Environment, package: Package) -> PackageKey:
        return (environment.key, package.name.lower(), package.source.value)

    def _on_selection_changed(self) -> None:
        self._sync_versions()
        self._update_buttons()

    def _clear_versions(self) -> None:
        self._version_request += 1
        self._versions_key = None
        self._versions_failed = False
        self._version_combo.blockSignals(True)
        self._version_combo.clear()
        self._version_combo.blockSignals(False)
        self._version_combo.setEnabled(False)
        self._version_combo.setToolTip("")

    def _sync_versions(self) -> None:
        environment = self._current_environment()
        package = self._selected_package()
        self._version_request += 1
        request = self._version_request
        self._versions_failed = False
        self._version_combo.blockSignals(True)
        self._version_combo.clear()
        self._version_combo.blockSignals(False)
        self._version_combo.setToolTip("")
        if environment is None or package is None:
            self._versions_key = None
            self._version_combo.setEnabled(False)
            return
        key = self._package_key(environment, package)
        self._versions_key = key
        cached = self._version_cache.get(key)
        if cached is not None:
            self._populate_versions(package, cached)
        elif self._busy or not environment.available:
            self._fill_versions([(package.version, package.version)])
        else:
            self._fill_versions([("正在获取版本…", None)])
            self._runner.submit(
                lambda _cancel: self._service.versions(environment, package),
                on_done=lambda versions: self._on_versions(
                    environment, package, request, versions
                ),
                on_error=lambda error: self._on_versions_failed(
                    environment, package, request, error
                ),
            )

    def _fill_versions(self, items: list[tuple[str, str | None]]) -> None:
        self._version_combo.blockSignals(True)
        self._version_combo.clear()
        for label, value in items:
            self._version_combo.addItem(label, value)
        self._version_combo.blockSignals(False)

    def _populate_versions(self, package: Package, versions: list[str]) -> None:
        candidates = list(dict.fromkeys(version for version in versions if version))
        ordered = list(dict.fromkeys([*candidates, package.version]))
        latest = candidates[0] if candidates else ""
        items: list[tuple[str, str | None]] = []
        for version in ordered:
            tags: list[str] = []
            if version == package.version:
                tags.append("当前")
            if version == latest:
                tags.append("最新")
            label = f"{version}（{'，'.join(tags)}）" if tags else version
            items.append((label, version))
        self._fill_versions(items)
        current = self._version_combo.findData(package.version)
        self._version_combo.blockSignals(True)
        self._version_combo.setCurrentIndex(current if current >= 0 else 0)
        self._version_combo.blockSignals(False)
        self._version_combo.setToolTip(f"共 {len(candidates)} 个可选版本")

    def _is_active_version_target(
        self, environment: Environment, package: Package, request: int
    ) -> bool:
        if request != self._version_request or not self._is_current(environment):
            return False
        selected = self._selected_package()
        return selected is not None and self._package_key(
            environment, selected
        ) == self._package_key(environment, package)

    def _on_versions(
        self, environment: Environment, package: Package, request: int, versions: list[str]
    ) -> None:
        if not self._is_active_version_target(environment, package, request):
            return
        self._version_cache[self._package_key(environment, package)] = versions
        self._populate_versions(package, versions)
        self._update_buttons()

    def _on_versions_failed(
        self, environment: Environment, package: Package, request: int, error: Exception
    ) -> None:
        if not self._is_active_version_target(environment, package, request):
            return
        self._versions_failed = True
        self._fill_versions([("版本获取失败", None)])
        self._version_combo.setToolTip(str(error))
        self._update_buttons()

    def _update_buttons(self) -> None:
        environment = self._current_environment()
        available = (
            environment is not None and environment.available and not self._busy
        )
        is_conda = environment is not None and environment.kind is EnvKind.CONDA
        package = self._selected_package()
        self._source_combo.setEnabled(available and is_conda)
        if environment is not None and not is_conda:
            self._source_combo.setCurrentIndex(
                self._source_combo.findData(PackageSource.PYPI.value)
            )
        self._install_button.setEnabled(available)
        self._update_all_button.setEnabled(available and bool(self._packages))
        self._uninstall_button.setEnabled(available and package is not None)
        self._upgrade_button.setEnabled(available and package is not None)
        version_ready = (
            available
            and package is not None
            and environment is not None
            and self._versions_key == self._package_key(environment, package)
        )
        selected_version = self._version_combo.currentData()
        self._version_combo.setEnabled(
            version_ready and (selected_version is not None or self._versions_failed)
        )
        self._apply_version_button.setEnabled(
            version_ready
            and package is not None
            and selected_version is not None
            and selected_version != package.version
        )

    def _install(self) -> None:
        environment = self._current_environment()
        specs = self._install_input.text().split()
        if environment is None or not specs:
            return
        self._install_input.clear()
        source = PackageSource(self._source_combo.currentData())
        self._run_stream(
            "安装",
            lambda log, cancel: self._service.install(
                environment, specs, source, log, cancel
            ),
        )

    def _uninstall(self) -> None:
        environment = self._current_environment()
        package = self._selected_package()
        if environment is None or package is None:
            return
        confirmed = QMessageBox.question(
            self,
            "卸载包",
            f"确定从「{environment.name}」卸载 "
            f"{PACKAGE_SOURCE_LABELS[package.source]} 包 {package.name} {package.version}？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return
        self._run_stream(
            "卸载",
            lambda log, cancel: self._service.uninstall(environment, package, log, cancel),
        )

    def _upgrade_latest(self) -> None:
        environment = self._current_environment()
        package = self._selected_package()
        if environment is None or package is None:
            return
        self._run_stream(
            "升级",
            lambda log, cancel: self._service.upgrade(
                environment, package, None, log, cancel
            ),
        )

    def _apply_version(self) -> None:
        environment = self._current_environment()
        package = self._selected_package()
        version = self._version_combo.currentData()
        if (
            environment is None
            or package is None
            or not isinstance(version, str)
            or version == package.version
        ):
            return
        self._run_stream(
            "切换版本",
            lambda log, cancel: self._service.upgrade(
                environment, package, version, log, cancel
            ),
        )

    def _upgrade_all(self) -> None:
        environment = self._current_environment()
        if environment is None or not self._packages:
            return
        detail = (
            "将先更新 conda 包，再更新 PyPI 包。"
            if environment.kind is EnvKind.CONDA
            else "将更新所有过期的 PyPI 包。"
        )
        confirmed = QMessageBox.question(
            self,
            "全部更新",
            f"确定更新「{environment.name}」中的全部包？\n{detail}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return
        packages = list(self._packages)
        self._run_stream(
            "全部更新",
            lambda log, cancel: self._service.upgrade_all(
                environment, packages, log, cancel
            ),
        )

    def _run_stream(self, action: str, work: Callable[[LineSink, CancelToken], None]) -> None:
        self._busy = True
        self._combo.setEnabled(False)
        self._refresh_button.setEnabled(False)
        self._cancel_button.setEnabled(True)
        self._cancel_button.setVisible(True)
        self._update_buttons()
        self._status.setText(f"正在{action}…")
        self._job = self._runner.submit_stream(
            work,
            on_line=lambda _line: None,
            on_done=lambda _result: self._on_stream_done(action),
            on_error=self._on_stream_failed,
            on_cancelled=lambda: self._on_stream_cancelled(),
        )

    def _cancel_stream(self) -> None:
        if self._job is None:
            return
        self._job.cancel()
        self._cancel_button.setEnabled(False)
        self._status.setText("正在取消…")

    def _on_stream_done(self, action: str) -> None:
        self._finish_stream(f"{action}完成")
        self._reload()

    def _on_stream_cancelled(self) -> None:
        self._finish_stream("已取消")
        self._reload()

    def _on_stream_failed(self, error: Exception) -> None:
        self._finish_stream("操作失败")
        QMessageBox.critical(self, "操作失败", str(error))

    def _finish_stream(self, status: str) -> None:
        self._busy = False
        self._job = None
        self._combo.setEnabled(True)
        self._refresh_button.setEnabled(True)
        self._cancel_button.setVisible(False)
        self._status.setText(status)
        self._update_buttons()

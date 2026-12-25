"""环境列表页：搜索筛选、异步统计与详情联动。"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QModelIndex, QPoint, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from envarium.core.models import Environment, EnvironmentMetrics, EnvKind, Package
from envarium.infrastructure.config_store import AppConfig
from envarium.services.environment_service import EnvironmentService
from envarium.services.package_service import PackageService
from envarium.ui.environment_actions import EnvironmentActions
from envarium.ui.labels import KIND_LABELS
from envarium.ui.tasks import BackgroundRunner
from envarium.ui.theme.tokens import Palette
from envarium.ui.widgets.combo import ComboBox
from envarium.ui.widgets.detail_panel import DetailPanel
from envarium.ui.widgets.env_filter import EnvironmentFilter, version_branch
from envarium.ui.widgets.env_table import (
    COLUMN_KIND,
    SORT_ROLE,
    EnvironmentTableModel,
    KindBadgeDelegate,
)
from envarium.ui.widgets.page_header import PageHeader


class EnvironmentsPage(QWidget):
    environments_changed = Signal(object)
    metrics_changed = Signal(object)
    manage_packages_requested = Signal(object)

    def __init__(
        self,
        service: EnvironmentService,
        package_service: PackageService,
        runner: BackgroundRunner,
        config: AppConfig,
        palette: Palette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._package_service = package_service
        self._runner = runner
        self._config = config
        self._palette = palette
        self._refreshing = False
        self._environments: list[Environment] = []
        self._current: Environment | None = None
        self._metrics: EnvironmentMetrics | None = None
        self._packages: list[Package] | None = None
        self._packages_error = ""

        self._model = EnvironmentTableModel(self)
        self._proxy = EnvironmentFilter(self)
        self._proxy.setSourceModel(self._model)
        self._proxy.setSortRole(SORT_ROLE)
        self._proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

        self._controller = EnvironmentActions(
            service, runner, config, self, lambda: self._environments
        )
        self._controller.changed.connect(self._reload_cached)
        self._controller.manage_packages_requested.connect(
            self.manage_packages_requested.emit
        )

        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索名称或路径")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(220)

        self._kind_filter = ComboBox()
        self._kind_filter.addItem("全部类型", "")
        for kind in EnvKind:
            self._kind_filter.addItem(KIND_LABELS[kind], kind.value)

        self._version_filter = ComboBox()
        for combo in (self._kind_filter, self._version_filter):
            combo.setSizeAdjustPolicy(ComboBox.SizeAdjustPolicy.AdjustToContents)
            combo.setMinimumWidth(100)

        self._refresh_button = QPushButton("刷新")

        self._new_button = QPushButton("新建环境")
        self._new_button.setObjectName("Primary")
        self._add_button = QPushButton("添加已有环境")

        self._status = QLabel()
        self._status.setObjectName("StatusLabel")

        header = PageHeader("环境", "发现并管理本机 Python 解释器、venv 与 conda 环境")
        header.add_action(self._status)
        header.add_action(self._refresh_button)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(8)
        toolbar.addWidget(self._search)
        toolbar.addWidget(self._kind_filter)
        toolbar.addWidget(self._version_filter)
        toolbar.addStretch(1)
        toolbar.addWidget(self._new_button)
        toolbar.addWidget(self._add_button)

        self._table = self._build_table(palette)
        self._empty = self._build_empty_state()
        self._stack = QStackedWidget()
        self._stack.addWidget(self._table)
        self._stack.addWidget(self._empty)

        self._detail = DetailPanel(self)
        self._build_actions()

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(14)
        left.addWidget(header)
        left.addLayout(toolbar)
        left.addWidget(self._stack, 1)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)
        root.addLayout(left, 1)
        root.addWidget(self._detail)

        self._search.textChanged.connect(self._on_search_changed)
        self._kind_filter.currentIndexChanged.connect(self._on_kind_filter_changed)
        self._version_filter.currentIndexChanged.connect(self._on_version_filter_changed)
        self._refresh_button.clicked.connect(self.refresh)
        self._new_button.clicked.connect(self._controller.create)
        self._add_button.clicked.connect(self._controller.add)
        self._table.selectionModel().currentRowChanged.connect(
            self._on_current_row_changed
        )

        self.show_environments(self._service.cached())
        self._measure_all()
        self.refresh()

    def environments(self) -> list[Environment]:
        return list(self._environments)

    def apply_palette(self, palette: Palette) -> None:
        self._palette = palette
        delegate = self._table.itemDelegateForColumn(COLUMN_KIND)
        if isinstance(delegate, KindBadgeDelegate):
            delegate.set_palette(palette)
        self._table.viewport().update()

    def show_environments(self, environments: list[Environment]) -> None:
        self._environments = list(environments)
        self._model.set_environments(environments)
        self._rebuild_version_filter()
        self._update_count_status()
        self.environments_changed.emit(self._environments)
        self._restore_selection()
        self._sync_actions(self._current)
        self._stack.setCurrentWidget(self._table if environments else self._empty)

    def refresh(self) -> None:
        if self._refreshing:
            return
        self._refreshing = True
        self._refresh_button.setEnabled(False)
        self._set_status("正在扫描环境…")
        self._runner.submit(
            lambda _cancel: self._service.refresh(),
            on_done=self._on_refreshed,
            on_error=self._on_refresh_failed,
        )

    def _build_table(self, palette: Palette) -> QTableView:
        table = QTableView()
        table.setModel(self._proxy)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        table.setAlternatingRowColors(True)
        table.setSortingEnabled(True)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._show_context_menu)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(38)
        table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        table.setItemDelegateForColumn(COLUMN_KIND, KindBadgeDelegate(palette, table))

        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        for column in (1, 2, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 128)
        table.setColumnWidth(1, 80)
        table.setColumnWidth(2, 88)
        table.setColumnWidth(3, 86)
        table.setColumnWidth(4, 146)
        table.setColumnWidth(5, 72)
        return table

    def _build_empty_state(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(10)

        empty_title = QLabel("还没有发现 Python 环境")
        empty_title.setObjectName("EmptyTitle")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        empty_hint = QLabel(
            "点击「新建环境」创建 venv 或 conda 环境，或用「添加已有环境」纳入本机上的其他环境。"
        )
        empty_hint.setObjectName("EmptyHint")
        empty_hint.setWordWrap(True)
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_hint.setMaximumWidth(440)

        create_button = QPushButton("新建环境")
        create_button.setObjectName("Primary")
        create_button.clicked.connect(self._controller.create)

        layout.addWidget(empty_title)
        layout.addWidget(empty_hint)
        layout.addSpacing(4)
        layout.addWidget(create_button, 0, Qt.AlignmentFlag.AlignCenter)
        return widget

    def _build_actions(self) -> None:
        self._terminal_action = self._make_action(
            "打开终端", lambda: self._controller.open_terminal(self._current)
        )
        self._copy_path_action = self._make_action(
            "复制路径", lambda: self._controller.copy_path(self._current)
        )
        self._copy_activation_action = self._make_action(
            "复制激活命令",
            lambda: self._controller.copy_activation_command(self._current),
        )
        self._packages_action = self._make_action(
            "包管理", lambda: self._controller.manage_packages(self._current)
        )
        self._rename_action = self._make_action(
            "重命名", lambda: self._controller.rename(self._current)
        )
        self._clone_action = self._make_action(
            "克隆", lambda: self._controller.clone(self._current)
        )
        self._export_action = self._make_action(
            "导出信息…", lambda: self._controller.export(self._current)
        )
        self._compare_action = self._make_action(
            "环境对比…", lambda: self._controller.compare(self._current)
        )
        self._delete_action = self._make_action(
            "删除", lambda: self._controller.delete(self._current), danger=True
        )
        self._forget_action = self._make_action(
            "移除记录", lambda: self._controller.forget(self._current)
        )
        self._actions = [
            self._terminal_action,
            self._copy_path_action,
            self._copy_activation_action,
            self._packages_action,
            self._rename_action,
            self._clone_action,
            self._export_action,
            self._compare_action,
            self._delete_action,
            self._forget_action,
        ]
        self._detail.set_actions(self._actions)

    def _make_action(
        self, text: str, slot: Callable[[], None], *, danger: bool = False
    ) -> QAction:
        action = QAction(text, self)
        action.triggered.connect(slot)
        if danger:
            action.setProperty("danger", True)
        return action

    def _set_status(self, text: str, *, error: bool = False) -> None:
        self._status.setText(text)
        if bool(self._status.property("error")) is error:
            return
        self._status.setProperty("error", error)
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)

    def _on_refreshed(self, environments: list[Environment]) -> None:
        self._refreshing = False
        self._refresh_button.setEnabled(True)
        self.show_environments(environments)
        self._measure_all()

    def _on_refresh_failed(self, error: Exception) -> None:
        self._refreshing = False
        self._refresh_button.setEnabled(True)
        self._set_status(f"扫描失败：{error}", error=True)

    def _reload_cached(self) -> None:
        self.show_environments(self._service.cached())
        self._measure_all()

    def _measure_all(self) -> None:
        if not self._environments:
            return
        snapshot = list(self._environments)
        self._runner.submit(
            lambda _cancel: self._service.measure(snapshot),
            on_done=self._on_metrics_ready,
        )

    def _on_metrics_ready(self, metrics: dict[str, EnvironmentMetrics]) -> None:
        self._model.set_metrics(metrics)
        self.metrics_changed.emit(metrics)
        if self._current is None:
            return
        measured = metrics.get(self._current.key)
        if measured is not None:
            self._metrics = measured
            self._render_detail()

    def _rebuild_version_filter(self) -> None:
        """版本选项只来自当前类型下的环境，避免选出必然为空的条件。"""
        kind = self._selected_kind()
        previous = self._version_filter.currentData()
        versions = sorted(
            {
                version_branch(environment.version)
                for environment in self._environments
                if environment.version
                and (kind is None or environment.kind is kind)
            }
        )
        self._version_filter.blockSignals(True)
        self._version_filter.clear()
        self._version_filter.addItem("全部版本", "")
        for version in versions:
            self._version_filter.addItem(version, version)
        index = self._version_filter.findData(previous)
        self._version_filter.setCurrentIndex(index if index >= 0 else 0)
        self._version_filter.blockSignals(False)
        self._proxy.set_version(self._version_filter.currentData() or "")

    def _selected_kind(self) -> EnvKind | None:
        value = self._kind_filter.currentData()
        return EnvKind(value) if value else None

    def _restore_selection(self) -> None:
        wanted = self._current.key if self._current is not None else ""
        for row in range(self._model.rowCount()):
            if self._model.environment_at(row).key != wanted:
                continue
            proxy_index = self._proxy.mapFromSource(self._model.index(row, 0))
            if proxy_index.isValid():
                self._table.selectRow(proxy_index.row())
                return
        if self._model.rowCount():
            self._table.selectRow(0)
        else:
            self._show_selection(None)

    def _on_kind_filter_changed(self, index: int) -> None:
        self._proxy.set_kind(self._selected_kind())
        self._rebuild_version_filter()
        self._update_count_status()

    def _on_version_filter_changed(self, index: int) -> None:
        self._proxy.set_version(self._version_filter.itemData(index) or "")
        self._update_count_status()

    def _on_search_changed(self, text: str) -> None:
        self._proxy.set_needle(text)
        self._update_count_status()

    def _update_count_status(self) -> None:
        total = len(self._environments)
        shown = self._proxy.rowCount()
        self._set_status(
            f"共 {total} 个环境" if shown == total else f"显示 {shown} / {total} 个环境"
        )

    def _on_current_row_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            self._show_selection(None)
            return
        source = self._proxy.mapToSource(current)
        self._show_selection(self._model.environment_at(source.row()))

    def _show_selection(self, environment: Environment | None) -> None:
        self._current = environment
        self._metrics = self._service.metrics(environment) if environment else None
        self._packages = None
        self._packages_error = ""
        self._sync_actions(environment)
        self._render_detail()
        if environment is None or not environment.available:
            return
        self._load_packages(environment)

    def _sync_actions(self, environment: Environment | None) -> None:
        has_selection = environment is not None
        usable = has_selection and environment.available
        self._terminal_action.setEnabled(usable)
        self._copy_path_action.setEnabled(has_selection)
        self._copy_activation_action.setEnabled(usable)
        self._packages_action.setEnabled(usable)
        self._rename_action.setEnabled(usable and environment.renamable)
        self._clone_action.setEnabled(usable and environment.cloneable)
        self._export_action.setEnabled(usable)
        self._compare_action.setEnabled(len(self._environments) > 1)
        self._delete_action.setEnabled(usable and environment.removable)
        self._forget_action.setEnabled(has_selection and not environment.available)
        self._detail.sync_actions()

    def _render_detail(self) -> None:
        self._detail.show_environment(
            self._current,
            metrics=self._metrics,
            packages=self._packages,
            packages_error=self._packages_error,
        )

    def _is_current(self, environment: Environment) -> bool:
        return self._current is not None and self._current.key == environment.key

    def _load_packages(self, environment: Environment) -> None:
        self._runner.submit(
            lambda _cancel: self._package_service.list(environment),
            on_done=lambda packages: self._on_packages(environment, packages),
            on_error=lambda error: self._on_packages_failed(environment, error),
        )

    def _on_packages(self, environment: Environment, packages: list[Package]) -> None:
        if not self._is_current(environment):
            return
        self._packages = packages
        self._packages_error = ""
        self._render_detail()

    def _on_packages_failed(self, environment: Environment, error: Exception) -> None:
        if not self._is_current(environment):
            return
        self._packages = None
        self._packages_error = str(error)
        self._render_detail()

    def _show_context_menu(self, position: QPoint) -> None:
        index = self._table.indexAt(position)
        if index.isValid():
            self._table.selectRow(index.row())
        menu = QMenu(self)
        for action in self._actions:
            menu.addAction(action)
        menu.exec(self._table.viewport().mapToGlobal(position))

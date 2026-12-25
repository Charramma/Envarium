"""概览页：系统与工具链信息、受管理的环境清单。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from envarium.core.cancellation import CancelToken
from envarium.core.models import (
    CondaRuntime,
    Environment,
    EnvironmentMetrics,
    OverviewData,
    PythonToolchain,
)
from envarium.core.ports import LineSink
from envarium.services.environment_service import EnvironmentService
from envarium.services.overview_service import OverviewService
from envarium.ui.formatting import breakable_path, format_size
from envarium.ui.labels import KIND_LABELS
from envarium.ui.tasks import BackgroundRunner, JobHandle
from envarium.ui.widgets.page_header import PageHeader
from envarium.ui.widgets.section_card import SectionCard

logger = logging.getLogger(__name__)


def _clear_layout(layout: QLayout) -> None:
    """移除布局内的全部子项，用于重复渲染动态区块。"""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
            continue
        child = item.layout()
        if child is not None:
            _clear_layout(child)


class OverviewPage(QWidget):
    """展示运行时信息、卫生清理与磁盘占用，并作为默认首页。"""

    refresh_requested = Signal()
    environments_cleaned = Signal(object)

    def __init__(
        self,
        service: OverviewService,
        environment_service: EnvironmentService,
        runner: BackgroundRunner,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._environment_service = environment_service
        self._runner = runner
        self._environments: list[Environment] = []
        self._metrics: dict[str, EnvironmentMetrics] = {}
        self._data: OverviewData | None = None
        self._probed_keys: tuple[tuple[str, str, bool, bool], ...] | None = None
        self._probe_token = 0
        self._job: JobHandle | None = None
        self._pip_interpreter: Path | None = None
        self._conda_runtime: CondaRuntime | None = None
        self._cleaning_orphans = False
        self._pending_orphan_count = 0

        self._status = QLabel()
        self._status.setObjectName("StatusLabel")
        self._cancel_button = QPushButton("取消任务")
        self._cancel_button.setVisible(False)
        self._cancel_button.clicked.connect(self._cancel_task)
        self._refresh_button = QPushButton("刷新")
        self._refresh_button.setObjectName("Primary")
        self._refresh_button.clicked.connect(self.refresh)

        header = PageHeader("概览", "本机 Python 运行时、环境与磁盘占用的统一视图")
        header.add_action(self._status)
        header.add_action(self._cancel_button)
        header.add_action(self._refresh_button)

        system_card = SectionCard("操作系统")
        python_card = SectionCard("Python 与 pip")
        conda_card = SectionCard("conda")
        hygiene_card = SectionCard("卫生清理")
        usage_card = SectionCard("磁盘占用排行")
        venv_card = SectionCard("venv 环境")
        conda_env_card = SectionCard("conda 环境")
        self._system_body = system_card.body
        self._python_body = python_card.body
        self._conda_body = conda_card.body
        self._hygiene_body = hygiene_card.body
        self._usage_body = usage_card.body
        self._venv_body = venv_card.body
        self._conda_env_body = conda_env_card.body

        container = QWidget()
        grid = QGridLayout(container)
        grid.setContentsMargins(0, 0, 6, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.addWidget(system_card, 0, 0)
        grid.addWidget(python_card, 0, 1)
        grid.addWidget(hygiene_card, 1, 0)
        grid.addWidget(usage_card, 1, 1)
        grid.addWidget(conda_card, 2, 0)
        grid.addWidget(venv_card, 2, 1)
        grid.addWidget(conda_env_card, 3, 0, 1, 2)
        grid.setRowStretch(4, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(container)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(header)
        layout.addWidget(scroll, 1)

    def set_environments(self, environments: Sequence[Environment]) -> None:
        """接收环境库的刷新结果；环境未变化时不重复探测。"""
        environments = list(environments)
        self._environments = environments
        keys = self._environment_keys()
        if keys == self._probed_keys:
            return
        self._probe()

    def set_metrics(self, metrics: dict[str, EnvironmentMetrics]) -> None:
        """接收环境页异步计算的磁盘占用统计。"""
        self._metrics = dict(metrics)
        self._render_usage()

    def refresh(self) -> None:
        self._probe()
        self.refresh_requested.emit()

    def _environment_keys(self) -> tuple[tuple[str, str, bool, bool], ...]:
        return tuple(
            (item.key, item.version, item.available, item.orphaned)
            for item in self._environments
        )

    def _probe(self) -> None:
        self._probe_token += 1
        token = self._probe_token
        environments = list(self._environments)
        self._status.setText("正在读取运行时信息…")
        self._status.setToolTip("")
        self._runner.submit(
            lambda _cancel: self._service.snapshot(environments),
            on_done=lambda data: self._show_data(token, data),
            on_error=lambda error: self._show_error(token, error),
        )

    def _show_data(self, token: int, data: OverviewData) -> None:
        if token != self._probe_token:
            return
        self._data = data
        self._probed_keys = self._environment_keys()
        self._conda_runtime = data.conda
        self._pip_interpreter = next(
            (
                toolchain.environment.interpreter
                for toolchain in data.pythons
                if toolchain.pip_path is not None
            ),
            None,
        )
        if self._pip_interpreter is None:
            base = next(
                (
                    environment
                    for environment in data.conda_environments
                    if environment.is_base and environment.available
                ),
                None,
            )
            if base is not None:
                self._pip_interpreter = base.interpreter
        self._render_system(data)
        self._render_pythons(data)
        self._render_conda(data)
        self._render_hygiene()
        self._render_usage()
        self._render_venvs(data.venvs)
        self._render_conda_environments(data.conda_environments)
        self._status.setText("")

    def _show_error(self, token: int, error: Exception) -> None:
        if token != self._probe_token:
            return
        logger.warning("读取运行时信息失败：%s", error)
        self._status.setText("运行时信息读取失败")
        self._status.setToolTip(str(error))

    def _render_hygiene(self) -> None:
        body = self._hygiene_body
        _clear_layout(body)

        pip_row = QHBoxLayout()
        pip_row.setSpacing(10)
        pip_row.addWidget(self._text("pip 缓存"))
        if self._pip_interpreter is None:
            pip_row.addWidget(self._hint("未检测到可用的 pip。"), 1)
        else:
            pip_row.addWidget(self._hint(breakable_path(str(self._pip_interpreter))), 1)
        pip_button = QPushButton("清理 pip 缓存")
        pip_button.setEnabled(self._pip_interpreter is not None and self._job is None)
        pip_button.clicked.connect(
            lambda _checked=False, interpreter=self._pip_interpreter: (
                self._clean_pip_cache(interpreter)
            )
        )
        pip_row.addWidget(pip_button)
        body.addLayout(pip_row)

        conda_row = QHBoxLayout()
        conda_row.setSpacing(10)
        conda_row.addWidget(self._text("conda 缓存"))
        if self._conda_runtime is None:
            conda_row.addWidget(self._hint("未检测到 conda。"), 1)
        else:
            conda_row.addWidget(self._hint(breakable_path(str(self._conda_runtime.executable))), 1)
        conda_button = QPushButton("清理 conda 缓存")
        conda_button.setEnabled(self._conda_runtime is not None and self._job is None)
        conda_button.clicked.connect(
            lambda _checked=False, runtime=self._conda_runtime: self._clean_conda(runtime)
        )
        conda_row.addWidget(conda_button)
        body.addLayout(conda_row)

        body.addWidget(self._separator())
        orphans = [
            environment
            for environment in self._environments
            if environment.orphaned or not environment.available
        ]
        orphan_row = QHBoxLayout()
        orphan_row.setSpacing(10)
        if orphans:
            orphan_row.addWidget(
                self._text(f"失效/孤儿环境：{len(orphans)} 个", "ItemTitle")
            )
            orphan_row.addStretch(1)
            clean_button = QPushButton("清理记录")
            clean_button.setEnabled(
                not self._cleaning_orphans and self._job is None
            )
            clean_button.clicked.connect(
                lambda _checked=False: self._clean_orphans()
            )
            orphan_row.addWidget(clean_button)
            body.addLayout(orphan_row)
            for environment in orphans[:5]:
                reason = (
                    "孤儿：基础解释器已丢失"
                    if environment.orphaned
                    else "已失效：路径不存在"
                )
                row = QHBoxLayout()
                row.setSpacing(10)
                row.addWidget(self._text(environment.name, "ItemTitle"))
                row.addStretch(1)
                reason_label = self._hint(reason)
                reason_label.setWordWrap(False)
                row.addWidget(reason_label)
                body.addLayout(row)
                body.addWidget(self._hint(breakable_path(str(environment.path))))
            if len(orphans) > 5:
                body.addWidget(self._hint(f"另有 {len(orphans) - 5} 个环境未列出。"))
        else:
            orphan_row.addWidget(self._hint("没有失效或孤儿环境。"))
            orphan_row.addStretch(1)
            body.addLayout(orphan_row)

    def _render_usage(self) -> None:
        body = self._usage_body
        _clear_layout(body)
        if not self._environments:
            body.addWidget(self._hint("尚未发现环境。"))
            return
        ranked: list[tuple[Environment, int]] = []
        missing = 0
        for environment in self._environments:
            if not environment.available:
                continue
            metrics = self._metrics.get(environment.key)
            if metrics is None:
                missing += 1
                continue
            ranked.append((environment, metrics.size_bytes))
        if not ranked:
            body.addWidget(self._hint("正在统计环境磁盘占用…"))
            return
        ranked.sort(key=lambda item: item[1], reverse=True)
        total = sum(size for _, size in ranked)
        largest = ranked[0][1] or 1
        body.addWidget(
            self._text(
                f"共 {len(ranked)} 个可用环境，合计占用 {format_size(total)}",
                "ItemTitle",
            )
        )
        for environment, size in ranked[:10]:
            row = QVBoxLayout()
            row.setSpacing(4)
            top = QHBoxLayout()
            top.setSpacing(10)
            name_label = self._text(environment.name)
            name_label.setToolTip(str(environment.path))
            top.addWidget(name_label)
            top.addWidget(self._hint(KIND_LABELS[environment.kind]))
            top.addStretch(1)
            size_label = self._text(format_size(size))
            size_label.setToolTip(str(environment.path))
            top.addWidget(size_label)
            row.addLayout(top)
            bar = QProgressBar()
            bar.setObjectName("UsageBar")
            bar.setRange(0, 1000)
            bar.setValue(round(size * 1000 / largest))
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(bar)
            body.addLayout(row)
        if len(ranked) > 10:
            body.addWidget(
                self._hint(f"仅显示占用最大的前 10 个环境，共 {len(ranked)} 个。")
            )
        if missing:
            body.addWidget(self._hint(f"另有 {missing} 个环境的占用正在统计中…"))

    def _render_system(self, data: OverviewData) -> None:
        _clear_layout(self._system_body)
        self._system_body.addWidget(self._text(data.system.display))
        self._system_body.addWidget(
            self._hint(f"内核版本 {data.system.version} · {data.system.machine}")
        )

    def _render_pythons(self, data: OverviewData) -> None:
        _clear_layout(self._python_body)
        if not data.pythons:
            self._python_body.addWidget(self._hint("未发现从 python.org 安装的 Python。"))
            return
        for index, toolchain in enumerate(data.pythons):
            if index:
                self._python_body.addWidget(self._separator())
            self._python_body.addWidget(
                self._text(f"Python {toolchain.environment.version}", "ItemTitle")
            )
            self._python_body.addWidget(
                self._hint(breakable_path(str(toolchain.environment.interpreter)))
            )
            self._python_body.addLayout(self._pip_row(toolchain))

    def _pip_row(self, toolchain: PythonToolchain) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._text(f"pip {toolchain.pip_version or '未检测到 pip'}"))
        if toolchain.pip_path is not None:
            row.addWidget(self._hint(breakable_path(str(toolchain.pip_path))), 1)
        else:
            row.addStretch(1)
        if toolchain.externally_managed:
            row.addWidget(self._hint("外部管理的 Python，不支持升级 pip"))
        button = QPushButton("升级 pip")
        button.setEnabled(
            toolchain.pip_path is not None
            and not toolchain.externally_managed
            and self._job is None
        )
        button.clicked.connect(
            lambda _checked=False, item=toolchain: self._upgrade_pip(item)
        )
        row.addWidget(button)
        return row

    def _render_conda(self, data: OverviewData) -> None:
        _clear_layout(self._conda_body)
        if data.conda is None:
            self._conda_body.addWidget(
                self._hint("未检测到 conda（Anaconda / Miniconda）。")
            )
            return
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._text(f"conda {data.conda.version or '版本未知'}"))
        row.addStretch(1)
        button = QPushButton("升级 conda")
        button.setEnabled(self._job is None)
        button.clicked.connect(
            lambda _checked=False, runtime=data.conda: self._upgrade_conda(runtime)
        )
        row.addWidget(button)
        self._conda_body.addLayout(row)
        self._conda_body.addWidget(self._hint(breakable_path(str(data.conda.executable))))

    def _render_venvs(self, environments: Sequence[Environment]) -> None:
        self._render_environment_list(
            self._venv_body, environments, "尚未纳入任何 venv 环境。"
        )

    def _render_conda_environments(self, environments: Sequence[Environment]) -> None:
        self._render_environment_list(
            self._conda_env_body, environments, "未检测到 conda 环境。"
        )

    def _render_environment_list(
        self,
        body: QVBoxLayout,
        environments: Sequence[Environment],
        empty_hint: str,
    ) -> None:
        """渲染「名称 + Python 版本 + 路径」的环境清单。"""
        _clear_layout(body)
        if not environments:
            body.addWidget(self._hint(empty_hint))
            return
        for index, environment in enumerate(environments):
            if index:
                body.addWidget(self._separator())
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(self._text(environment.name, "ItemTitle"))
            row.addWidget(self._hint(f"Python {environment.version or '未知'}"))
            row.addStretch(1)
            body.addLayout(row)
            body.addWidget(self._hint(breakable_path(str(environment.path))))

    def _upgrade_pip(self, toolchain: PythonToolchain) -> None:
        self._start_task(
            running=f"正在升级 Python {toolchain.environment.version} 的 pip…",
            failure="升级 pip 失败",
            success="pip 已升级",
            work=lambda log, cancel: self._service.upgrade_pip(toolchain, log, cancel),
        )

    def _upgrade_conda(self, runtime: CondaRuntime) -> None:
        self._start_task(
            running="正在升级 conda…",
            failure="升级 conda 失败",
            success="conda 已升级",
            work=lambda log, cancel: self._service.upgrade_conda(
                runtime.executable, log, cancel
            ),
        )

    def _clean_pip_cache(self, interpreter: Path | None) -> None:
        if interpreter is None:
            return
        confirmed = QMessageBox.question(
            self,
            "清理 pip 缓存",
            "确定执行 pip cache purge，清空当前用户的 pip 下载缓存？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return
        self._start_task(
            running="正在清理 pip 缓存…",
            failure="清理 pip 缓存失败",
            success="pip 缓存已清理",
            work=lambda log, cancel: self._service.clean_pip_cache(
                interpreter, log, cancel
            ),
        )

    def _clean_conda(self, runtime: CondaRuntime | None) -> None:
        if runtime is None:
            return
        confirmed = QMessageBox.question(
            self,
            "清理 conda 缓存",
            "确定执行 conda clean --all -y，清理 conda 的包缓存、压缩包与索引缓存？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return
        self._start_task(
            running="正在清理 conda 缓存…",
            failure="清理 conda 缓存失败",
            success="conda 缓存已清理",
            work=lambda log, cancel: self._service.clean_conda(
                runtime.executable, log, cancel
            ),
        )

    def _clean_orphans(self) -> None:
        if self._cleaning_orphans:
            return
        if self._job is not None:
            self._status.setText("已有任务在进行，请等待或取消。")
            return
        orphans = [
            environment
            for environment in self._environments
            if environment.orphaned or not environment.available
        ]
        if not orphans:
            return
        confirmed = QMessageBox.question(
            self,
            "清理环境记录",
            f"确定从环境库移除 {len(orphans)} 个失效/孤儿环境的记录？\n"
            "只移除记录，不会删除磁盘上的目录。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return
        self._cleaning_orphans = True
        self._pending_orphan_count = len(orphans)
        self._render_hygiene()
        self._status.setText(f"正在清理 {len(orphans)} 个环境记录…")
        self._runner.submit(
            lambda _cancel: self._environment_service.forget_many(orphans),
            on_done=self._on_orphans_cleaned,
            on_error=self._on_orphans_failed,
        )

    def _on_orphans_cleaned(self, remaining: list[Environment]) -> None:
        count = self._pending_orphan_count
        self._cleaning_orphans = False
        self._pending_orphan_count = 0
        self.environments_cleaned.emit(remaining)
        self._status.setText(f"已清理 {count} 个环境记录")
        self._render_hygiene()

    def _on_orphans_failed(self, error: Exception) -> None:
        self._cleaning_orphans = False
        self._pending_orphan_count = 0
        self._status.setText("清理环境记录失败")
        self._render_hygiene()
        QMessageBox.critical(self, "清理环境记录失败", str(error))

    def _start_task(
        self,
        *,
        running: str,
        failure: str,
        success: str,
        work: Callable[[LineSink, CancelToken], None],
    ) -> None:
        if self._job is not None:
            self._status.setText("已有任务在进行，请等待或取消。")
            return
        self._status.setText(running)
        self._cancel_button.setEnabled(True)
        self._cancel_button.setVisible(True)
        self._job = self._runner.submit_stream(
            work,
            on_line=lambda _line: None,
            on_done=lambda _result: self._task_finished(success),
            on_error=lambda error: self._task_failed(failure, error),
            on_cancelled=self._task_cancelled,
        )
        self._refresh_task_controls()

    def _refresh_task_controls(self) -> None:
        """按当前任务状态重建操作按钮，避免持有跨事件循环的控件引用。"""
        if self._data is not None:
            self._render_pythons(self._data)
            self._render_conda(self._data)
        self._render_hygiene()

    def _cancel_task(self) -> None:
        if self._job is None:
            return
        self._job.cancel()
        self._cancel_button.setEnabled(False)
        self._status.setText("正在取消…")

    def _task_finished(self, status: str) -> None:
        self._close_task()
        self._status.setText(status)
        self._probe()

    def _task_cancelled(self) -> None:
        self._close_task()
        self._status.setText("已取消")
        self._probe()

    def _task_failed(self, title: str, error: Exception) -> None:
        self._close_task()
        self._status.setText(title)
        QMessageBox.critical(self, title, str(error))

    def _close_task(self) -> None:
        self._job = None
        self._cancel_button.setVisible(False)
        self._refresh_task_controls()

    @staticmethod
    def _text(value: str, object_name: str = "DetailValue") -> QLabel:
        label = QLabel(value)
        label.setObjectName(object_name)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _hint(value: str) -> QLabel:
        label = OverviewPage._text(value, "Hint")
        return label

    @staticmethod
    def _separator() -> QFrame:
        line = QFrame()
        line.setObjectName("Separator")
        line.setFixedHeight(1)
        return line

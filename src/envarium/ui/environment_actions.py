"""环境管理动作：对话框交互与后台操作编排。

页面只负责装配与渲染，这里承接所有会打开对话框、发起后台任务的动作，
成功后统一发出 `changed`，由页面决定如何刷新。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QWidget,
)

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError
from envarium.core.models import Environment, EnvironmentMetrics, EnvKind, ExportFormat
from envarium.infrastructure.config_store import AppConfig
from envarium.services.environment_service import EnvironmentService
from envarium.ui.dialogs import (
    CompareDialog,
    DeleteEnvironmentDialog,
    NewEnvironmentDialog,
)
from envarium.ui.labels import EXPORT_LABELS
from envarium.ui.tasks import BackgroundRunner, JobHandle
from envarium.ui.widgets.busy_dialog import BusyDialog


class EnvironmentActions(QObject):
    """把用户操作翻译成服务调用；环境为空时静默忽略。"""

    changed = Signal()
    manage_packages_requested = Signal(object)

    def __init__(
        self,
        service: EnvironmentService,
        runner: BackgroundRunner,
        config: AppConfig,
        parent: QWidget,
        environments: Callable[[], list[Environment]],
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._runner = runner
        self._config = config
        self._parent = parent
        self._environments = environments
        self._busy: BusyDialog | None = None
        self._job: JobHandle | None = None

    def open_terminal(self, environment: Environment | None) -> None:
        if environment is None:
            return
        try:
            self._service.open_terminal(environment, self._config.terminal)
        except AppError as error:
            QMessageBox.warning(self._parent, "无法打开终端", str(error))

    def copy_path(self, environment: Environment | None) -> None:
        if environment is None:
            return
        QGuiApplication.clipboard().setText(str(environment.path))

    def copy_activation_command(self, environment: Environment | None) -> None:
        if environment is None:
            return
        try:
            command = self._service.activation_command(
                environment, self._config.terminal
            )
        except AppError as error:
            QMessageBox.warning(self._parent, "无法生成激活命令", str(error))
            return
        QGuiApplication.clipboard().setText(command)

    def manage_packages(self, environment: Environment | None) -> None:
        if environment is not None:
            self.manage_packages_requested.emit(environment)

    def create(self) -> None:
        dialog = NewEnvironmentDialog(
            self._environments(), self._service, self._runner, self._parent
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        request = dialog.request()
        self._run("正在创建环境…", lambda cancel: self._service.create(request, cancel))

    def add(self) -> None:
        directory = QFileDialog.getExistingDirectory(self._parent, "选择环境目录")
        if not directory:
            return
        self._run(
            "正在添加环境…", lambda _cancel: self._service.add_manual(Path(directory))
        )

    def rename(self, environment: Environment | None) -> None:
        if environment is None:
            return
        name, accepted = QInputDialog.getText(
            self._parent, "重命名环境", "新名称", text=environment.name
        )
        if not accepted or not name.strip():
            return
        if environment.kind is EnvKind.VENV:
            confirmed = QMessageBox.question(
                self._parent,
                "重命名 venv",
                "venv 重命名只会修改目录名，内部记录的基础解释器路径不会更新，"
                "部分脚本可能失效。是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmed != QMessageBox.StandardButton.Yes:
                return
        self._run(
            "正在重命名环境…", lambda cancel: self._service.rename(environment, name, cancel)
        )

    def clone(self, environment: Environment | None) -> None:
        if environment is None:
            return
        name, accepted = QInputDialog.getText(
            self._parent, "克隆环境", "新环境名称", text=f"{environment.name}-copy"
        )
        if not accepted or not name.strip():
            return
        self._run(
            "正在克隆环境…", lambda cancel: self._service.clone(environment, name, cancel)
        )

    def export(self, environment: Environment | None) -> None:
        if environment is None:
            return
        formats = [ExportFormat.REQUIREMENTS, ExportFormat.JSON]
        if environment.kind is EnvKind.CONDA:
            formats.insert(1, ExportFormat.CONDA_ENV)
        target, selected = QFileDialog.getSaveFileName(
            self._parent,
            "导出环境信息",
            str(Path.home() / f"{environment.name}-{formats[0].file_name}"),
            ";;".join(EXPORT_LABELS[item] for item in formats),
        )
        if not target:
            return
        export_format = next(
            (item for item in formats if EXPORT_LABELS[item] == selected), formats[0]
        )
        self._run(
            "正在导出环境信息…",
            lambda _cancel: self._service.export(environment, Path(target), export_format),
            notify=False,
        )

    def compare(self, environment: Environment | None) -> None:
        dialog = CompareDialog(
            self._environments(),
            self._service,
            self._runner,
            initial=environment,
            parent=self._parent,
        )
        dialog.exec()

    def delete(self, environment: Environment | None) -> None:
        if environment is None:
            return
        metrics = self._service.metrics(environment)
        if metrics is None:
            self._runner.submit(
                lambda _cancel: self._service.measure([environment]),
                on_done=lambda measured: self._confirm_delete(
                    environment, measured.get(environment.key)
                ),
                on_error=self._fail,
            )
            return
        self._confirm_delete(environment, metrics)

    def forget(self, environment: Environment | None) -> None:
        if environment is None:
            return
        self._run("正在移除记录…", lambda _cancel: self._service.forget(environment))

    def _confirm_delete(
        self, environment: Environment, metrics: EnvironmentMetrics | None
    ) -> None:
        dialog = DeleteEnvironmentDialog(environment, metrics, self._parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._run("正在删除环境…", lambda cancel: self._service.remove(environment, cancel))

    def _run(
        self, label: str, work: Callable[[CancelToken], object], *, notify: bool = True
    ) -> None:
        """后台执行并显示模态进度；notify 为真时结束后发出 changed 通知页面刷新。"""
        busy = BusyDialog(label, self._parent)
        busy.cancel_requested.connect(self._cancel_busy)
        busy.show()
        self._busy = busy
        self._job = self._runner.submit(
            work,
            on_done=lambda result: self._finish(result, notify),
            on_error=self._fail,
            on_cancelled=lambda: self._finish(None, notify),
        )

    def _cancel_busy(self) -> None:
        if self._job is None or self._busy is None:
            return
        self._job.cancel()
        self._busy.mark_cancelling()

    def _finish(self, _result: object, notify: bool) -> None:
        self._close_busy()
        if notify:
            self.changed.emit()

    def _fail(self, error: Exception) -> None:
        self._close_busy()
        QMessageBox.critical(self._parent, "操作失败", str(error))

    def _close_busy(self) -> None:
        self._job = None
        if self._busy is None:
            return
        self._busy.close()
        self._busy.deleteLater()
        self._busy = None

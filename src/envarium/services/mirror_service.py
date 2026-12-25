"""镜像源配置服务：对界面屏蔽用户级配置写入与备份恢复细节。"""

from __future__ import annotations

from envarium.core.mirror_presets import Mirror
from envarium.core.ports import MirrorOperator


class MirrorService:
    """镜像源写入、备份状态与恢复的唯一入口。"""

    def __init__(self, operator: MirrorOperator) -> None:
        self._operator = operator

    def apply(self, mirror: Mirror) -> None:
        self._operator.apply(mirror)

    def restore(self) -> None:
        self._operator.restore()

    def backup_available(self) -> bool:
        return self._operator.backup_available()

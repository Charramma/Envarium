"""读取已安装包的大小：pip RECORD 的解压后大小与 conda-meta 的归档包大小。"""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path

from envarium.core.naming import normalize_dist_name

logger = logging.getLogger(__name__)

_SITE_PACKAGES = Path("Lib") / "site-packages"
_DIST_INFO_SUFFIX = ".dist-info"


def installed_sizes(environment_path: Path) -> dict[str, int]:
    """扫描 site-packages 下各 `*.dist-info/RECORD`，累加已安装文件大小。

    只读取 RECORD 中记录的大小列，不逐个 stat 文件：空大小条目（如 __pycache__）
    在真实环境中有数万条，逐条 stat 会显著拖慢读取。
    """
    site_packages = environment_path / _SITE_PACKAGES
    if not site_packages.is_dir():
        return {}
    sizes: dict[str, int] = {}
    for dist_info in site_packages.glob(f"*{_DIST_INFO_SUFFIX}"):
        record = dist_info / "RECORD"
        if not record.is_file():
            continue
        dist_name, _, _ = dist_info.name[: -len(_DIST_INFO_SUFFIX)].rpartition("-")
        if not dist_name:
            continue
        total = 0
        try:
            with record.open(encoding="utf-8", newline="") as handle:
                for row in csv.reader(handle):
                    raw_size = row[2].strip() if len(row) > 2 else ""
                    if raw_size.isdigit():
                        total += int(raw_size)
        except (OSError, csv.Error):
            logger.debug("跳过无法读取的 RECORD：%s", record)
            continue
        sizes[normalize_dist_name(dist_name)] = total
    return sizes


def archive_sizes(environment_path: Path) -> dict[str, int]:
    """读取 conda-meta 中记录的归档包大小，用作没有 RECORD 时的回退。"""
    meta_dir = environment_path / "conda-meta"
    if not meta_dir.is_dir():
        return {}
    sizes: dict[str, int] = {}
    for meta_file in meta_dir.glob("*.json"):
        try:
            payload = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        name = payload.get("name")
        size = payload.get("size")
        if isinstance(name, str) and isinstance(size, int) and size > 0:
            key = normalize_dist_name(name)
            sizes[key] = max(sizes.get(key, 0), size)
    return sizes

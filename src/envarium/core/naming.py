"""包名归一化：PEP 503 规则，使 pip 与 conda 的包名可以互相匹配。"""

from __future__ import annotations

import re


def normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()

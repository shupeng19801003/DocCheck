"""默认 SR 规则包：从磁盘读取（相对路径相对仓库根）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.catalog import repo_root


def resolve_rules_path(raw: str) -> Path:
    p = Path(raw.strip()).expanduser()
    if p.is_absolute():
        return p.resolve()
    return (repo_root() / p).resolve()


def load_ruleset_from_path(path: Path) -> tuple[str, str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rid = str(data.get("ruleset_id") or "unknown")
    rver = str(data.get("ruleset_version") or "unknown")
    return rid, rver, data


def try_load_default_rules(
    default_rules_path_str: str,
) -> tuple[str, str, dict[str, Any] | None]:
    """
    读取默认规则 JSON。失败时返回 ("unknown","unknown",None)，由调用方写 limitations / warnings。
    """
    try:
        p = resolve_rules_path(default_rules_path_str)
        return load_ruleset_from_path(p)
    except (OSError, json.JSONDecodeError, ValueError):
        return "unknown", "unknown", None

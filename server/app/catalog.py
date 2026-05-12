"""加载 proposal-section-catalog.json，供章节定位使用。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


def repo_root() -> Path:
    """仓库根目录 server/app/catalog.py → parents[2]。"""
    return Path(__file__).resolve().parents[2]


def default_catalog_path() -> Path:
    return repo_root() / "docs" / "proposal-section-catalog.json"


def resolve_catalog_path(path_str: str | None) -> Path:
    """空串则用默认词表；相对路径相对仓库根解析。"""
    raw = (path_str or "").strip()
    if not raw:
        return default_catalog_path()
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p
    return (repo_root() / p).resolve()


@dataclass(frozen=True)
class CatalogSection:
    section_id: str
    display_name: str
    aliases: tuple[str, ...]
    match_keywords_zh: tuple[str, ...]
    match_heading_hints: tuple[str, ...]


@dataclass(frozen=True)
class ProposalCatalog:
    schema_version: str
    sections: tuple[CatalogSection, ...]

    def by_id(self) -> dict[str, CatalogSection]:
        return {s.section_id: s for s in self.sections}


def load_proposal_catalog(
    path: Path | str | None = None,
) -> ProposalCatalog:
    """从 JSON 文件加载词表；path 为空则使用仓库 docs 下默认文件。"""
    p = Path(path) if path else default_catalog_path()
    if not p.is_file():
        raise FileNotFoundError(f"proposal catalog 不存在: {p}")
    raw = json.loads(p.read_text(encoding="utf-8"))
    return _parse_catalog(raw)


def _parse_catalog(raw: dict[str, Any]) -> ProposalCatalog:
    ver = str(raw.get("schema_version", "0.0.0"))
    items: list[CatalogSection] = []
    for row in raw.get("sections") or []:
        sid = str(row.get("section_id") or "").strip()
        if not sid:
            continue
        items.append(
            CatalogSection(
                section_id=sid,
                display_name=str(row.get("display_name") or sid),
                aliases=tuple(str(x) for x in (row.get("aliases") or []) if x),
                match_keywords_zh=tuple(
                    str(x) for x in (row.get("match_keywords_zh") or []) if x
                ),
                match_heading_hints=tuple(
                    str(x) for x in (row.get("match_heading_hints") or []) if x
                ),
            )
        )
    return ProposalCatalog(schema_version=ver, sections=tuple(items))


@lru_cache(maxsize=4)
def get_catalog_cached(path_resolved: str) -> ProposalCatalog:
    """按解析后的绝对路径缓存。"""
    return load_proposal_catalog(Path(path_resolved))

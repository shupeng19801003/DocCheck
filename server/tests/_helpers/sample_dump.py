"""程序化 SR 单测产物 → JSON schema 样例（给前端贴用）。

每次调用 ``dump_sample`` 在
``<repo>/docs/_schema_samples/programmatic/<sr_xxx>/<scenario>.json``
落一份 **合并后** 的 item JSON（即 FE 实际从 ``items[]`` 拿到的形状）。

设环境变量 ``DOCCHECK_SKIP_SCHEMA_SAMPLES=1`` 可关闭落盘（CI 想跳过时用）。
"""

from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SAMPLES_ROOT = _REPO_ROOT / "docs" / "_schema_samples" / "programmatic"
_AGGREGATE_FILENAME = "all_samples.json"


def _dir_name(sr_code: str) -> str:
    """``SR-013`` → ``sr013``。"""
    return sr_code.lower().replace("-", "")


def _stub_item(sr_code: str) -> dict[str, Any]:
    """没有真实 LLM 结果时的最小 item 壳。"""
    return {
        "id": sr_code,
        "rule_code": sr_code,
        "conclusion": None,
        "rationale": None,
        "evidence": None,
    }


def write_merged_item_sample(
    *,
    sr_code: str,
    scenario: str,
    programmatic_block: dict[str, Any],
    attach_fn: Callable[[list[dict[str, Any]], dict[str, Any]], list[dict[str, Any]]],
    base_item: dict[str, Any] | None = None,
) -> Path | None:
    """落一份 merged item JSON，返回写入路径（被禁用时返回 None）。"""
    if os.environ.get("DOCCHECK_SKIP_SCHEMA_SAMPLES") == "1":
        return None
    item = dict(base_item) if base_item else _stub_item(sr_code)
    merged = attach_fn([item], programmatic_block)
    out_dir = _SAMPLES_ROOT / _dir_name(sr_code)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{scenario}.json"
    out_path.write_text(
        json.dumps(merged[0], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_path


def _dir_to_sr_code(dir_name: str) -> str:
    """``sr013`` → ``SR-013``。"""
    return dir_name[:2].upper() + "-" + dir_name[2:]


def build_aggregate_sample_file() -> Path | None:
    """扫描 per-file 样例，汇总成 ``all_samples.json``（FE 想一文件吃完时用这个）。"""
    if os.environ.get("DOCCHECK_SKIP_SCHEMA_SAMPLES") == "1":
        return None
    if not _SAMPLES_ROOT.exists():
        return None
    by_sr: dict[str, dict[str, Any]] = {}
    for sr_dir in sorted(_SAMPLES_ROOT.iterdir()):
        if not sr_dir.is_dir() or not sr_dir.name.startswith("sr"):
            continue
        scenarios: dict[str, Any] = {}
        for f in sorted(sr_dir.glob("*.json")):
            try:
                scenarios[f.stem] = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
        if scenarios:
            by_sr[_dir_to_sr_code(sr_dir.name)] = scenarios
    aggregate = {
        "schema_version": "1.0.0",
        "description": (
            "由程序化 SR 单测产出的全部 merged-item 样例聚合。"
            "FE 取这一份即可拿到所有 SR 的所有场景；单文件浏览见同目录下 sr*/ 子目录。"
        ),
        "sr_count": len(by_sr),
        "scenario_count": sum(len(s) for s in by_sr.values()),
        "by_sr": by_sr,
    }
    out_path = _SAMPLES_ROOT / _AGGREGATE_FILENAME
    out_path.write_text(
        json.dumps(aggregate, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_path


# 进程结束时自动重建聚合文件（无论这次跑了几个测试模块，都会以磁盘上当前所有
# per-file 样例为准重建一次；不写中间状态、可重入。）
atexit.register(build_aggregate_sample_file)


class ProgrammaticSampleMixin:
    """给 ``unittest.TestCase`` 加 ``self.dump_sample(prog_block)``。

    子类要设：
      - ``sample_sr_code``：如 ``"SR-013"``
      - ``sample_attach_fn``：必须用 ``staticmethod(attach_xxx_programmatic_to_items)`` 包一层
      - ``sample_base_item``（可选）：现实的 item 壳（带 LLM 字段），默认用最小 stub
    """

    sample_sr_code: str = ""
    sample_attach_fn: Callable[..., list[dict[str, Any]]] | None = None
    sample_base_item: dict[str, Any] | None = None

    def dump_sample(
        self,
        programmatic_block: dict[str, Any],
        *,
        scenario: str | None = None,
        base_item: dict[str, Any] | None = None,
    ) -> Path | None:
        if not self.sample_sr_code or self.sample_attach_fn is None:
            raise RuntimeError(
                "ProgrammaticSampleMixin 需要子类设置 sample_sr_code 与 sample_attach_fn"
            )
        scenario_name = scenario or self._testMethodName.removeprefix("test_")  # type: ignore[attr-defined]
        return write_merged_item_sample(
            sr_code=self.sample_sr_code,
            scenario=scenario_name,
            programmatic_block=programmatic_block,
            attach_fn=self.sample_attach_fn,
            base_item=base_item or self.sample_base_item,
        )

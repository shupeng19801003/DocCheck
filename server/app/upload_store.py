"""
上传 PDF 持久化（按内容哈希去重）+ 过期清理。

结构
----
``{storage_dir}/blobs/{sha256[0:2]}/{sha256}.pdf`` —— 原始 PDF（同 hash 仅一份）。
``{storage_dir}/jobs/{job_id}.json`` —— 该 job 的元数据：
    {"job_id", "filename", "sha256", "size", "uploaded_at", "blob_path"}

清理：每次保存调用一次 ``sweep_expired``，按 mtime 删除 ``upload_retention_days``
之外的 blob 与 job 元数据；blob 仍被任一新元数据引用时不会被删（按引用计数）。

设计动机
--------
- 流水线下游仍直接吃 ``pdf_bytes``，本模块只负责副本持久化（不改变热路径行为）。
- 同一份 PDF 多次上传：去重；
- TTL 过后客户端若需要重审，必须重新上传（与 JobStore 的内存 TTL 行为对齐）。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


_BLOBS_DIR = "blobs"
_JOBS_DIR = "jobs"


@dataclass(frozen=True)
class StoredUpload:
    job_id: str
    filename: str | None
    sha256: str
    size: int
    blob_path: Path
    meta_path: Path
    uploaded_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "job_id": self.job_id,
            "filename": self.filename,
            "sha256": self.sha256,
            "size": self.size,
            "blob_path": str(self.blob_path),
            "meta_path": str(self.meta_path),
            "uploaded_at": self.uploaded_at,
        }


def _ensure_dirs(storage_dir: Path) -> tuple[Path, Path]:
    blobs = storage_dir / _BLOBS_DIR
    jobs = storage_dir / _JOBS_DIR
    blobs.mkdir(parents=True, exist_ok=True)
    jobs.mkdir(parents=True, exist_ok=True)
    return blobs, jobs


def _blob_path_for(blobs_dir: Path, sha256: str) -> Path:
    return blobs_dir / sha256[:2] / f"{sha256}.pdf"


def save_upload(
    *,
    storage_dir: str | Path,
    job_id: str,
    pdf_bytes: bytes,
    filename: str | None,
) -> StoredUpload:
    """落盘一份 PDF + 该 job 的元数据；同 hash 不重复写 blob。"""
    storage = Path(storage_dir)
    blobs_dir, jobs_dir = _ensure_dirs(storage)

    sha = hashlib.sha256(pdf_bytes).hexdigest()
    blob = _blob_path_for(blobs_dir, sha)
    if not blob.exists():
        blob.parent.mkdir(parents=True, exist_ok=True)
        # 先写临时文件再 rename，避免半写
        tmp = blob.with_suffix(".pdf.tmp")
        tmp.write_bytes(pdf_bytes)
        tmp.replace(blob)
    else:
        # 触碰 mtime 让 LRU 清理感知到「最近被复用」
        try:
            blob.touch()
        except OSError:
            pass

    meta = jobs_dir / f"{job_id}.json"
    payload = {
        "job_id": job_id,
        "filename": filename,
        "sha256": sha,
        "size": len(pdf_bytes),
        "blob_path": str(blob),
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }
    meta.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return StoredUpload(
        job_id=job_id,
        filename=filename,
        sha256=sha,
        size=len(pdf_bytes),
        blob_path=blob,
        meta_path=meta,
        uploaded_at=payload["uploaded_at"],
    )


def load_meta(storage_dir: str | Path, job_id: str) -> dict | None:
    p = Path(storage_dir) / _JOBS_DIR / f"{job_id}.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load_pdf_bytes(storage_dir: str | Path, job_id: str) -> bytes | None:
    """以 job_id 反查并读出原 PDF 字节（缺失或损坏返回 None）。"""
    meta = load_meta(storage_dir, job_id)
    if not meta:
        return None
    blob = Path(meta.get("blob_path") or "")
    if not blob.is_file():
        return None
    try:
        return blob.read_bytes()
    except OSError:
        return None


def normalize_sha256_hex(raw: str | None) -> str | None:
    """64 位小写十六进制 SHA-256；非法则 None。"""
    if not raw:
        return None
    s = re.sub(r"\s+", "", str(raw)).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", s):
        return None
    return s


def blob_path_for_sha256(storage_dir: str | Path, sha256_hex: str) -> Path | None:
    hn = normalize_sha256_hex(sha256_hex)
    if not hn:
        return None
    blobs_dir = Path(storage_dir) / _BLOBS_DIR
    return _blob_path_for(blobs_dir, hn)


def load_pdf_bytes_by_hash(storage_dir: str | Path, sha256_hex: str) -> bytes | None:
    """按内容哈希读 blob；文件不存在或非法哈希返回 None。"""
    blob = blob_path_for_sha256(storage_dir, sha256_hex)
    if blob is None or not blob.is_file():
        return None
    try:
        return blob.read_bytes()
    except OSError:
        return None


def describe_upload_blob(storage_dir: str | Path, sha256_hex: str) -> dict[str, object]:
    """供 GET /uploads/{sha256}：是否存在、大小、mtime；不含 PDF 正文。"""
    hn = normalize_sha256_hex(sha256_hex)
    if not hn:
        return {"exists": False, "sha256": str(sha256_hex), "error": "invalid_sha256"}
    blob = blob_path_for_sha256(storage_dir, hn)
    if blob is None or not blob.is_file():
        return {"exists": False, "sha256": hn, "size": 0}
    try:
        st = blob.stat()
        return {
            "exists": True,
            "sha256": hn,
            "size": int(st.st_size),
            "mtime_utc": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        }
    except OSError:
        return {"exists": False, "sha256": hn, "size": 0}


def latest_filename_for_sha(storage_dir: str | Path, sha256_hex: str) -> str | None:
    """从仍存活的 job 元数据中反查最近一次上传使用的原始文件名（可选）。"""
    hn = normalize_sha256_hex(sha256_hex)
    if not hn:
        return None
    jobs_dir = Path(storage_dir) / _JOBS_DIR
    if not jobs_dir.is_dir():
        return None
    candidates: list[tuple[float, str | None]] = []
    for meta_path in jobs_dir.glob("*.json"):
        try:
            st = meta_path.stat()
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(payload.get("sha256") or "").lower() != hn:
            continue
        candidates.append((st.st_mtime, payload.get("filename")))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    fn = candidates[0][1]
    return str(fn) if fn else None


def sweep_expired(storage_dir: str | Path, *, retention_days: int) -> dict[str, int]:
    """删除超过 retention_days 未被访问的 job 元数据；blob 在引用归零后删除。

    返回：``{"jobs_removed": N, "blobs_removed": M}``。
    """
    if retention_days <= 0:
        return {"jobs_removed": 0, "blobs_removed": 0}
    storage = Path(storage_dir)
    if not storage.exists():
        return {"jobs_removed": 0, "blobs_removed": 0}
    blobs_dir, jobs_dir = _ensure_dirs(storage)

    cutoff = time.time() - retention_days * 86400.0
    jobs_removed = 0
    referenced_shas: set[str] = set()

    # 1. 删过期 job 元数据；同时收集仍存活 job 引用的 blob
    if jobs_dir.exists():
        for meta_path in jobs_dir.glob("*.json"):
            try:
                stat = meta_path.stat()
            except OSError:
                continue
            if stat.st_mtime < cutoff:
                try:
                    meta_path.unlink()
                    jobs_removed += 1
                except OSError:
                    pass
            else:
                try:
                    payload = json.loads(meta_path.read_text(encoding="utf-8"))
                    sha = payload.get("sha256")
                    if isinstance(sha, str):
                        referenced_shas.add(sha)
                except (OSError, json.JSONDecodeError):
                    continue

    # 2. blob：mtime 过期且无引用 → 删
    blobs_removed = 0
    if blobs_dir.exists():
        for blob_path in blobs_dir.rglob("*.pdf"):
            sha = blob_path.stem
            if sha in referenced_shas:
                continue
            try:
                stat = blob_path.stat()
            except OSError:
                continue
            if stat.st_mtime < cutoff:
                try:
                    blob_path.unlink()
                    blobs_removed += 1
                except OSError:
                    pass

    return {"jobs_removed": jobs_removed, "blobs_removed": blobs_removed}

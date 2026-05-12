from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from contextlib import asynccontextmanager
from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.responses import JSONResponse, Response

from app.config import Settings, get_settings
from app.errors import safe_error_str
from app.job_store import JobStore
from app.job_worker import run_formal_review_job
from app.llm_capabilities import (
    probe_json_object_support,
    reset_llm_capabilities_cache,
    set_llm_supports_json_object,
)
from app.logging_setup import configure_logging
from app.pdf_extract import sniff_pdf
from app.rules_parameters import parse_ruleset_parameters_form
from app.runtime_check import enforce_single_worker_process
from app.schemas.response import PollJobResponse, UploadBlobInfo
from app.upload_store import (
    describe_upload_blob,
    latest_filename_for_sha,
    load_pdf_bytes_by_hash,
    normalize_sha256_hex,
    save_upload,
    sweep_expired,
)


@asynccontextmanager
async def _lifespan(app: FastAPI):  # noqa: ARG001
    enforce_single_worker_process()
    cfg = get_settings()
    configure_logging(json_logs=cfg.structured_logs)
    reset_llm_capabilities_cache()
    if cfg.llm_api_key.strip():
        ok = probe_json_object_support(
            base_url=cfg.llm_base_url,
            api_key=cfg.llm_api_key,
            model=cfg.llm_model,
            timeout_s=5.0,
        )
        set_llm_supports_json_object(ok)
    yield


app = FastAPI(
    title="形式审查服务",
    version="0.1.0",
    description="PRD：docs/形式审查服务-PRD.md",
    lifespan=_lifespan,
)

# 进程内单例（单 worker 进程共享）
_settings = get_settings()

_origins_raw = (_settings.cors_allow_origins or "").strip()
if _origins_raw:
    _origins = [o.strip() for o in _origins_raw.split(",") if o.strip()]
    if _origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

_store = JobStore(_settings.job_ttl_seconds)
_job_sem = asyncio.Semaphore(max(1, _settings.max_concurrent_jobs))

_api_key_allow = {
    k.strip() for k in (_settings.api_keys or "").split(",") if k.strip()
}

_JOBS_RATE = (_settings.rate_limit_jobs or "").strip()


def _api_key_allowed(req_key: str, allowed: set[str]) -> bool:
    """常量时间比较 API Key（多 key 长度可不一致，不等长时跳过该候选）。"""
    if not req_key or not allowed:
        return False
    for candidate in allowed:
        try:
            if hmac.compare_digest(req_key, candidate):
                return True
        except ValueError:
            continue
    return False


def _rate_limit_identity(request: Request) -> str:
    raw = (
        request.headers.get("X-API-Key")
        or request.headers.get("x-api-key")
        or ""
    ).strip()
    if raw:
        return "k:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return "ip:" + get_remote_address(request)


limiter = Limiter(key_func=_rate_limit_identity)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


F = TypeVar("F", bound=Callable[..., Any])


def _decorate_jobs_post(fn: F) -> F:
    """仅对 ``POST …/jobs`` 系列应用 slowapi 限流（空字符串关闭）。"""
    if _JOBS_RATE:
        return limiter.limit(_JOBS_RATE)(fn)
    return fn


@app.middleware("http")
async def _api_key_gate(request: Request, call_next):
    if not _api_key_allow:
        return await call_next(request)
    if request.url.path in ("/health", "/health/deep"):
        return await call_next(request)
    key = (request.headers.get("X-API-Key") or request.headers.get("x-api-key") or "").strip()
    if _api_key_allowed(key, _api_key_allow):
        return await call_next(request)
    return JSONResponse(
        status_code=401,
        content={"detail": "invalid_or_missing_api_key"},
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/deep")
def health_deep() -> dict[str, Any]:
    """进程健康 + JobStore 规模 + LLM 可达性（约 3s 超时，与 /health 一样免 API Key）。"""
    out: dict[str, Any] = {
        "status": "ok",
        "jobstore_size": _store.count_jobs(),
        "llm_reachable": False,
        "latency_ms": None,
    }
    key = (_settings.llm_api_key or "").strip()
    if not key:
        return out
    t0 = time.perf_counter()
    try:
        from openai import OpenAI

        client = OpenAI(
            base_url=_settings.llm_base_url.rstrip("/"),
            api_key=key,
            timeout=3.0,
            max_retries=0,
        )
        client.models.list()
        out["llm_reachable"] = True
    except Exception as e:
        out["error"] = safe_error_str(e, max_len=200)
    out["latency_ms"] = int((time.perf_counter() - t0) * 1000)
    return out


class CreateJobByHashBody(BaseModel):
    """按已上传 PDF 的 SHA-256 复用本地 blob 创建审查任务（免重复传 multipart）。"""

    sha256: str = Field(..., description="64 位十六进制 SHA-256（大小写均可）")
    rules_json: str | None = Field(
        default=None,
        description="可选：完整 SR 规则包 JSON 字符串；缺省时读默认路径",
    )
    ruleset_parameters: dict[str, Any] | None = None
    prompt: str | None = None


@app.post(
    "/v1/formal-review/jobs",
    status_code=status.HTTP_202_ACCEPTED,
)
@_decorate_jobs_post
async def create_job(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_settings)],
    document: Annotated[UploadFile | None, File()] = None,
    rules: Annotated[UploadFile | None, File()] = None,
    prompt: Annotated[str | None, Form()] = None,
    ruleset_parameters: Annotated[str | None, Form()] = None,
) -> dict[str, str]:
    """
    multipart：document=PDF，rules=JSON（可选，缺省可在后续版本读默认文件）。
    prompt / ruleset_parameters 与 PRD §9.1 对齐。
    """
    pdf_bytes: bytes | None = None
    fname: str | None = None
    if document is not None:
        pdf_bytes = await document.read()
        if pdf_bytes and not sniff_pdf(pdf_bytes):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="document 不是有效的 PDF 文件头",
            )
        if len(pdf_bytes) > settings.max_upload_bytes:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="document 超过大小上限",
            )
        fname = document.filename

    rules_bytes: bytes | None = None
    if rules is not None:
        rules_bytes = await rules.read()

    params: dict | None = None
    if ruleset_parameters is not None and str(ruleset_parameters).strip():
        try:
            params = parse_ruleset_parameters_form(ruleset_parameters)
        except (json.JSONDecodeError, ValueError):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="ruleset_parameters 必须是合法 JSON 对象字符串",
            )

    rec = _store.create()

    upload_meta: dict | None = None
    if pdf_bytes is not None:
        try:
            stored = save_upload(
                storage_dir=settings.upload_storage_dir,
                job_id=rec.job_id,
                pdf_bytes=pdf_bytes,
                filename=fname,
            )
            upload_meta = {
                "sha256": stored.sha256,
                "size": stored.size,
                "stored_path": str(stored.blob_path),
                "uploaded_at": stored.uploaded_at,
            }
            sweep_expired(
                settings.upload_storage_dir,
                retention_days=settings.upload_retention_days,
            )
        except OSError:
            # 落盘失败不阻断主流程：仍继续审查，但 meta 不带 sha256
            upload_meta = None

    async def _job() -> None:
        async with _job_sem:
            rp = prompt.strip() if isinstance(prompt, str) and prompt.strip() else None
            await run_formal_review_job(
                store=_store,
                settings=settings,
                job_id=rec.job_id,
                pdf_bytes=pdf_bytes,
                filename=fname,
                rules_bytes=rules_bytes,
                ruleset_parameters=params,
                upload_meta=upload_meta,
                review_prompt=rp,
            )

    background_tasks.add_task(_job)
    return {"job_id": rec.job_id, "status": "queued"}


@app.post(
    "/v1/formal-review/jobs/by-hash",
    status_code=status.HTTP_202_ACCEPTED,
)
@_decorate_jobs_post
async def create_job_by_hash(
    request: Request,
    background_tasks: BackgroundTasks,
    settings: Annotated[Settings, Depends(get_settings)],
    body: CreateJobByHashBody,
) -> dict[str, str]:
    """
    JSON body：复用 ``upload_storage_dir/blobs/<sha[:2]>/<sha>.pdf``。
    blob 缺失或过期清理后返回 **404**；非法哈希 **422**。
    """
    hn = normalize_sha256_hex(body.sha256)
    if not hn:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="sha256 非法")

    pdf_bytes = load_pdf_bytes_by_hash(settings.upload_storage_dir, hn)
    if not pdf_bytes or not sniff_pdf(pdf_bytes):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail="该 hash 无可用 PDF（未上传或已过期清理），请重新上传",
        )
    if len(pdf_bytes) > settings.max_upload_bytes:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="PDF 体积超过上限",
        )

    fname = latest_filename_for_sha(settings.upload_storage_dir, hn) or f"{hn[:16]}.pdf"

    rules_bytes: bytes | None = None
    if body.rules_json is not None and str(body.rules_json).strip():
        rules_bytes = str(body.rules_json).strip().encode("utf-8")

    params = body.ruleset_parameters
    rec = _store.create()

    upload_meta: dict | None = {
        "sha256": hn,
        "size": len(pdf_bytes),
        "stored_path": "",
        "uploaded_at": "",
        "reused_via": "sha256",
    }
    try:
        stored = save_upload(
            storage_dir=settings.upload_storage_dir,
            job_id=rec.job_id,
            pdf_bytes=pdf_bytes,
            filename=fname,
        )
        upload_meta = {
            "sha256": stored.sha256,
            "size": stored.size,
            "stored_path": str(stored.blob_path),
            "uploaded_at": stored.uploaded_at,
            "reused_via": "sha256",
        }
        sweep_expired(
            settings.upload_storage_dir,
            retention_days=settings.upload_retention_days,
        )
    except OSError:
        upload_meta = None

    async def _job() -> None:
        async with _job_sem:
            rp2 = (
                str(body.prompt).strip()
                if body.prompt is not None and str(body.prompt).strip()
                else None
            )
            await run_formal_review_job(
                store=_store,
                settings=settings,
                job_id=rec.job_id,
                pdf_bytes=pdf_bytes,
                filename=fname,
                rules_bytes=rules_bytes,
                ruleset_parameters=params,
                upload_meta=upload_meta,
                review_prompt=rp2,
            )

    background_tasks.add_task(_job)
    return {"job_id": rec.job_id, "status": "queued"}


@app.get("/v1/formal-review/uploads/{sha256}", response_model=UploadBlobInfo)
def get_upload_by_hash(
    sha256: str,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, object]:
    """查询某 hash 的 blob 是否存在及元信息（不返回 PDF 正文）。"""
    out = dict(describe_upload_blob(settings.upload_storage_dir, sha256))
    if out.get("exists"):
        fn = latest_filename_for_sha(settings.upload_storage_dir, sha256)
        if fn:
            out["filename"] = fn
    return out


@app.delete(
    "/v1/formal-review/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def cancel_job(job_id: str) -> Response:
    """对 queued/running 任务软取消（流水线内轮询）；不存在 → 404；已终态 → 409。"""
    rec = _store.get(job_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="job_not_found")
    if rec.status not in ("queued", "running"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="job_not_cancellable")
    if not _store.request_cancel(job_id):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="job_not_cancellable")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/v1/formal-review/jobs/{job_id}", response_model=PollJobResponse)
def get_job(job_id: str) -> dict:
    rec = _store.get(job_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="job 不存在或已过期")

    if rec.status == "failed":
        return {
            "job_id": rec.job_id,
            "status": "failed",
            "error": rec.error or {"code": "unknown", "message": ""},
        }

    if rec.status in ("queued", "running"):
        return {"job_id": rec.job_id, "status": rec.status}

    if rec.result is None:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="job_result_missing",
        )
    return rec.result

"""HTTP 响应模型（OpenAPI / 防漏字段）。"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class JobQueuedResponse(BaseModel):
    job_id: str
    status: Literal["queued"] = "queued"


class JobRunningResponse(BaseModel):
    job_id: str
    status: Literal["running"] = "running"


class JobFailedResponse(BaseModel):
    job_id: str
    status: Literal["failed"] = "failed"
    error: dict[str, Any]


class FormalReviewCompletedResponse(BaseModel):
    """与 ``build_completed_payload`` 顶层结构对齐；富 JSON 允许扩展键。"""

    model_config = ConfigDict(extra="allow")

    schema_version: str
    job_id: str
    status: Literal["completed"] = "completed"


PollJobResponse = Annotated[
    Union[
        JobQueuedResponse,
        JobRunningResponse,
        JobFailedResponse,
        FormalReviewCompletedResponse,
    ],
    Field(discriminator="status"),
]


class UploadBlobInfo(BaseModel):
    """``describe_upload_blob`` 结果；可能含 filename / size / sha256 等。"""

    model_config = ConfigDict(extra="allow")

    exists: bool

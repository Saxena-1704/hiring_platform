"""Job request and response schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


JobStatus = Literal["draft", "active", "paused", "closed"]


class JobCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    requirements: dict | None = None
    employment_type: str | None = Field(default=None, max_length=50)
    experience_required: str | None = Field(default=None, max_length=100)


class JobUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    requirements: dict | None = None
    employment_type: str | None = Field(default=None, max_length=50)
    experience_required: str | None = Field(default=None, max_length=100)


class JobStatusUpdate(BaseModel):
    status: JobStatus


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    job_id: int
    organization_id: int
    created_by: int
    title: str
    description: str | None = None
    requirements: dict | None = None
    employment_type: str | None = None
    experience_required: str | None = None
    status: JobStatus | None = None
    created_at: datetime | None = None

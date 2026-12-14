"""Resume upload, parsing, and structured extraction schemas."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class PersonalInformation(BaseModel):
    name: str | None = None
    email: EmailStr | None = None
    phone: str | None = None
    location: str | None = None


class WorkExperience(BaseModel):
    title: str | None = None
    organization: str | None = None
    description: str | None = None
    dates: str | None = None
    responsibilities: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)


class Project(BaseModel):
    name: str | None = None
    technology_stack: list[str] = Field(default_factory=list)
    description: str | None = None
    dates: str | None = None


class Education(BaseModel):
    degree: str | None = None
    institution: str | None = None
    dates: str | None = None
    details: str | None = None


class ParsedResume(BaseModel):
    personal_information: PersonalInformation = Field(default_factory=PersonalInformation)
    professional_summary: str | None = None
    skills: list[str] = Field(default_factory=list)
    work_experience: list[WorkExperience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)


class ResumeParseRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    parse_id: int
    resume_id: int
    parser_version: str | None = None
    extracted_data: dict | None = None
    status: Literal["pending", "processing", "completed", "failed"] | None = None
    created_at: datetime | None = None


class ParsedResumeResponse(BaseModel):
    parse_id: int
    resume_id: int
    parser_version: str | None = None
    extracted_data: ParsedResume
    status: Literal["completed"] = "completed"
    created_at: datetime | None = None


class ResumeParsingStatusResponse(BaseModel):
    parse_id: int | None = None
    resume_id: int
    parser_version: str | None = None
    status: Literal["pending", "processing", "completed", "failed"] | None = None
    created_at: datetime | None = None


class ResumeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    resume_id: int
    candidate_id: int
    file_name: str
    uploaded_at: datetime | None = None
    parse_runs: list[ResumeParseRunResponse] = Field(default_factory=list)


class ResumeTextParseRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)


class ResumeUploadAuthorizeRequest(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=50 * 1024 * 1024)


class ResumeUploadAuthorizeResponse(BaseModel):
    upload_url: str
    object_key: str
    bucket: str
    token: str
    headers: dict[str, str] = Field(default_factory=dict)
    expires_in_seconds: int
    max_size_bytes: int


class ResumeUploadConfirmRequest(BaseModel):
    object_key: str = Field(min_length=1, max_length=1024)
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=255)


class ResumeDownloadResponse(BaseModel):
    download_url: str
    expires_in_seconds: int

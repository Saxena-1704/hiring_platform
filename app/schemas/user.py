"""Authentication and user profile schemas."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class OrganizationRegistration(BaseModel):
    """Details for creating a brand-new organization during registration."""

    name: str = Field(min_length=1, max_length=200)
    website: str | None = Field(default=None, max_length=255)
    industry: str | None = Field(default=None, max_length=150)


class RecruiterRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    designation: str | None = Field(default=None, max_length=100)
    organization: OrganizationRegistration | None = Field(
        default=None,
        description="Create a new organization with these details; this never joins an existing organization by name.",
    )


class CandidateRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    phone: str | None = Field(default=None, max_length=20)
    university: str | None = Field(default=None, max_length=200)
    degree: str | None = Field(default=None, max_length=150)
    graduation_year: int | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class RecruiterProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recruiter_id: int
    designation: str | None = None
    created_at: datetime | None = None


class CandidateProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    candidate_id: int
    phone: str | None = None
    university: str | None = None
    degree: str | None = None
    graduation_year: int | None = None
    created_at: datetime | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    name: str
    email: EmailStr
    user_type: str
    is_active: bool | None = None
    created_at: datetime | None = None
    recruiter: RecruiterProfile | None = None
    candidate: CandidateProfile | None = None

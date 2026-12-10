"""Organization request and response schemas."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    website: str | None = Field(default=None, max_length=255)
    industry: str | None = Field(default=None, max_length=150)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    website: str | None = Field(default=None, max_length=255)
    industry: str | None = Field(default=None, max_length=150)


class AddOrganizationMember(BaseModel):
    email: EmailStr


class OrganizationMemberRoleUpdate(BaseModel):
    role: str = Field(pattern="^(admin|recruiter)$")


class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    organization_id: int
    name: str
    website: str | None = None
    industry: str | None = None
    created_by: int
    created_at: datetime | None = None


class MemberUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    name: str
    email: EmailStr


class OrganizationMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    organization_member_id: int
    organization_id: int
    recruiter_id: int
    role: str
    joined_at: datetime | None = None
    recruiter: "RecruiterMemberResponse"


class RecruiterMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recruiter_id: int
    designation: str | None = None
    user: MemberUserResponse


class OrganizationDetailResponse(OrganizationResponse):
    members: list[OrganizationMemberResponse] = Field(default_factory=list)

"""Authentication routes."""

from fastapi import APIRouter, Depends, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.core.security import http_bearer, revoke_access_token
from app.database import get_db
from app.models.user import User
from app.schemas.user import (
    CandidateRegistration,
    LoginRequest,
    RecruiterRegistration,
    TokenResponse,
    UserResponse,
)
from app.services.auth_service import authenticate_user, register_candidate, register_recruiter


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register/recruiter", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def recruiter_registration(data: RecruiterRegistration, db: Session = Depends(get_db)) -> User:
    return register_recruiter(db, data)


@router.post("/register/candidate", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def candidate_registration(data: CandidateRegistration, db: Session = Depends(get_db)) -> User:
    return register_candidate(db, data)


@router.post("/login", response_model=TokenResponse)
def login(data: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    return TokenResponse(access_token=authenticate_user(db, data))


@router.get("/me", response_model=UserResponse)
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials = Depends(http_bearer),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    del current_user  # Authentication is required before revocation.
    revoke_access_token(credentials.credentials, db)
    return {"message": "Successfully logged out"}

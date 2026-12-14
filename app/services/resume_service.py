from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import uuid

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.models.resume import Resume
from app.models.resume_parse_run import ResumeParseRun
from app.models.user import User
from app.services.resume_intelligence.engine import ResumeIntelligenceEngine
from app.services.storage import (
    InvalidResumeFile,
    ResumeStorageError as StorageError,
    delete_stored_resume,
    download_resume_bytes,
    get_resume_storage,
    store_resume_upload,
)
from app.utils.file_handler import file_hash, is_safe_local_resume_path

logger = logging.getLogger(__name__)


class ResumeService:
    def __init__(self, storage=None, engine: ResumeIntelligenceEngine | None = None) -> None:
        self.storage = storage or get_resume_storage()
        self.engine = engine or ResumeIntelligenceEngine()

    @staticmethod
    def _candidate_id(current_user: User) -> int:
        if current_user.user_type != "candidate" or current_user.candidate is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Candidate access required")
        return current_user.candidate.candidate_id

    def _owned_resume(self, db: Session, current_user: User, resume_id: int) -> Resume:
        candidate_id = self._candidate_id(current_user)
        resume = db.scalar(
            select(Resume)
            .options(selectinload(Resume.parse_runs))
            .where(Resume.resume_id == resume_id, Resume.candidate_id == candidate_id)
        )
        if resume is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")
        return resume

    @staticmethod
    def _latest_successful_parse(db: Session, resume_id: int) -> ResumeParseRun | None:
        return db.scalar(
            select(ResumeParseRun)
            .where(ResumeParseRun.resume_id == resume_id, ResumeParseRun.status == "completed")
            .order_by(ResumeParseRun.parse_id.desc())
        )

    async def upload(self, db: Session, current_user: User, upload: UploadFile) -> Resume:
        candidate_id = self._candidate_id(current_user)
        read = getattr(upload, "read")
        try:
            content = await read(self.storage.max_size + 1)
        except TypeError:
            content = await read()
        content_hash = file_hash(content)
        existing = None
        if hasattr(Resume, "file_hash"):
            existing = db.scalar(
                select(Resume).where(Resume.candidate_id == candidate_id, Resume.file_hash == content_hash)
            )
        if existing is not None:
            return existing
        try:
            extension = self.storage.validate_upload(
                filename=getattr(upload, "filename", None) or "resume",
                content=content,
                max_size=self.storage.max_size,
                content_type=getattr(upload, "content_type", None),
            )
            key = f"resumes/candidates/{candidate_id}/{uuid.uuid4().hex}{extension}"
            content_type = getattr(upload, "content_type", None) or self.storage.content_type_for_name(getattr(upload, "filename", None) or f"resume{extension}")
            self.storage.backend.upload_bytes(key=key, content=content, content_type=content_type, upsert=False)
        except InvalidResumeFile as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except StorageError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Resume storage is unavailable") from exc

        resume_kwargs = dict(
            candidate_id=candidate_id,
            file_name=Path(getattr(upload, "filename", None) or key).name,
            file_url=key,
        )
        if hasattr(Resume, "file_hash"):
            resume_kwargs["file_hash"] = content_hash
        resume = Resume(**resume_kwargs)
        db.add(resume)
        try:
            db.commit()
        except Exception:
            db.rollback()
            try:
                self.storage.delete(key)
            except Exception:
                pass
            raise
        db.refresh(resume)
        # Preserve legacy behavior: parsing is best-effort; uploaded original remains valid.
        await self.parse_existing_resume_async(db, resume, suppress_errors=True)
        db.refresh(resume)
        return resume

    def _latest_parse(self, db: Session, resume_id: int) -> ResumeParseRun | None:
        return db.scalar(select(ResumeParseRun).where(ResumeParseRun.resume_id == resume_id).order_by(ResumeParseRun.parse_id.desc()))

    def _mark_latest_failed(self, db: Session, resume_id: int) -> ResumeParseRun | None:
        latest = self._latest_parse(db, resume_id)
        if latest is None:
            return None
        latest.status = "failed"
        latest.extracted_data = {"error": "Resume parsing failed"}
        db.commit()
        db.refresh(latest)
        return latest

    def parse_existing_resume(
        self,
        db: Session,
        resume: Resume,
        *,
        retry: bool = False,
        suppress_errors: bool = False,
    ) -> ResumeParseRun:
        existing = self._latest_successful_parse(db, resume.resume_id)
        if existing is not None and not retry:
            logger.info(
                "Resume parse cache hit: resume_id=%s parse_id=%s parser_version=%s",
                resume.resume_id,
                existing.parse_id,
                existing.parser_version,
            )
            return existing

        run = ResumeParseRun(
            resume_id=resume.resume_id,
            parser_version=getattr(self.engine, "parser_version", None),
            status="processing",
            extracted_data={"stage": "parsing"},
        )
        db.add(run)
        logger.info(
            "Resume parse started: resume_id=%s parse_id=pending retry=%s parser_version=%s",
            resume.resume_id,
            retry,
            getattr(self.engine, "parser_version", None),
        )
        try:
            db.commit()
            # Use local path when available for compatibility with legacy extractors/tests.
            try:
                parsed = self.engine.parse_file(self.storage.path_for(resume.file_url))
            except Exception:
                content = download_resume_bytes(resume.file_url)
                ext = Path(resume.file_name or resume.file_url).suffix or Path(resume.file_url).suffix
                parsed = self.engine.parse_bytes(content, filename=resume.file_name or f"resume{ext}")
            run.status = "completed"
            run.extracted_data = parsed.model_dump(mode="json")
            db.commit()
            db.refresh(run)
            return run
        except Exception as exc:
            db.rollback()
            failed_run = db.get(ResumeParseRun, run.parse_id)
            if failed_run is not None:
                failed_run.status = "failed"
                failed_run.extracted_data = {"error": "Resume parsing failed"}
                db.commit()
                db.refresh(failed_run)
            if suppress_errors:
                return failed_run or run
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    async def parse_existing_resume_async(self, db: Session, resume: Resume, *, retry: bool = False, suppress_errors: bool = False) -> ResumeParseRun:
        """Parse without holding a DB transaction across extraction/LLM work."""
        existing = self._latest_successful_parse(db, resume.resume_id)
        if existing is not None and not retry:
            return existing

        run = ResumeParseRun(resume_id=resume.resume_id, status="processing", extracted_data={"stage": "parsing"})
        db.add(run)
        try:
            db.commit()
            db.refresh(run)
        except Exception:
            db.rollback()
            raise

        resume_id = resume.resume_id
        file_ref = resume.file_url
        file_name = resume.file_name or f"resume{Path(resume.file_url).suffix or '.pdf'}"

        def _parse() -> dict:
            try:
                parsed_obj = self.engine.parse_file(self.storage.path_for(file_ref))
            except Exception:
                content = download_resume_bytes(file_ref)
                parsed_obj = self.engine.parse_bytes(content, filename=file_name)
            return parsed_obj.model_dump(mode="json")

        try:
            payload = await asyncio.to_thread(_parse)
        except Exception as exc:
            db.rollback()
            failed_run = db.get(ResumeParseRun, run.parse_id)
            if failed_run is None:
                failed_run = self._latest_parse(db, resume_id)
            if failed_run is not None:
                failed_run.status = "failed"
                failed_run.extracted_data = {"error": "Resume parsing failed"}
                db.commit()
                db.refresh(failed_run)
            if suppress_errors:
                return failed_run or run
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Resume parsing failed") from exc

        db.rollback()
        completed = db.get(ResumeParseRun, run.parse_id)
        if completed is None:
            completed = self._latest_parse(db, resume_id)
        if completed is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Resume parse run was not found")
        completed.status = "completed"
        completed.extracted_data = payload
        db.commit()
        db.refresh(completed)
        logger.info(
            "Resume parse completed: resume_id=%s parse_id=%s parser_version=%s fields=%s",
            resume_id,
            completed.parse_id,
            completed.parser_version,
            sorted(payload.keys()),
        )
        return completed

    def parse_resume(self, db: Session, current_user: User, resume_id: int, retry: bool = False) -> ResumeParseRun:
        resume = self._owned_resume(db, current_user, resume_id)
        return self.parse_existing_resume(db, resume, retry=retry)

    async def parse_resume_async(self, db: Session, current_user: User, resume_id: int, retry: bool = False) -> ResumeParseRun:
        resume = self._owned_resume(db, current_user, resume_id)
        return await self.parse_existing_resume_async(db, resume, retry=retry)

    def latest_parsed_resume(self, db: Session, resume: Resume) -> ResumeParseRun:
        parsed = self._latest_successful_parse(db, resume.resume_id)
        if parsed is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume has not been parsed successfully")
        return parsed

    def latest_parsing_status(self, db: Session, resume: Resume) -> ResumeParseRun:
        latest = self._latest_parse(db, resume.resume_id)
        if latest is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No parsing run exists for this resume")
        return latest

    def parsing_history_for_resume(self, db: Session, resume: Resume) -> list[ResumeParseRun]:
        return list(
            db.scalars(
                select(ResumeParseRun)
                .where(ResumeParseRun.resume_id == resume.resume_id)
                .order_by(ResumeParseRun.parse_id)
            ).all()
        )

    def list_resumes(self, db: Session, current_user: User) -> list[Resume]:
        candidate_id = self._candidate_id(current_user)
        return list(
            db.scalars(
                select(Resume).options(selectinload(Resume.parse_runs)).where(
                    Resume.candidate_id == candidate_id
                ).order_by(Resume.resume_id)
            ).all()
        )

    def get_resume(self, db: Session, current_user: User, resume_id: int) -> Resume:
        return self._owned_resume(db, current_user, resume_id)

    def parsing_history(self, db: Session, current_user: User, resume_id: int) -> list[ResumeParseRun]:
        resume = self._owned_resume(db, current_user, resume_id)
        return sorted(resume.parse_runs, key=lambda run: run.parse_id)

    def delete_resume(self, db: Session, current_user: User, resume_id: int) -> None:
        resume = self._owned_resume(db, current_user, resume_id)
        file_url = resume.file_url
        try:
            for run in list(resume.parse_runs):
                db.delete(run)
            db.delete(resume)
            db.commit()
        except Exception:
            db.rollback()
            raise
        self.storage.delete(file_url)

    def authorize_upload(self, current_user: User, data):
        candidate_id = self._candidate_id(current_user)
        if data.size_bytes > self.storage.max_size:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Resume file exceeds the file size limit")
        try:
            signed = self.storage.create_signed_upload(filename=data.file_name, content_type=data.content_type, candidate_id=candidate_id)
        except InvalidResumeFile as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except StorageError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Resume storage is unavailable") from exc
        from app.config import get_settings
        settings = get_settings()
        return {
            "upload_url": signed["signed_url"],
            "object_key": signed["key"],
            "bucket": signed.get("bucket", settings.supabase_resume_bucket),
            "token": signed["token"],
            "headers": {
                "Content-Type": str(signed.get("content_type") or data.content_type),
                "x-upsert": "false",
            },
            "expires_in_seconds": settings.resume_upload_url_ttl_seconds,
            "max_size_bytes": self.storage.max_size,
        }

    def confirm_upload(self, db: Session, current_user: User, *, key: str, file_name: str, content_type: str) -> Resume:
        candidate_id = self._candidate_id(current_user)
        try:
            meta = self.storage.verify_uploaded_object(key=key, candidate_id=candidate_id, original_file_name=file_name, content_type=content_type)
        except InvalidResumeFile as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except StorageError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Resume storage is unavailable") from exc

        content_hash = str(meta["file_hash"])
        existing = db.scalar(
            select(Resume).options(selectinload(Resume.parse_runs)).where(Resume.candidate_id == candidate_id, Resume.file_hash == content_hash)
        )
        if existing is not None:
            # Idempotent confirm: same candidate+same content => keep canonical record.
            if existing.file_url != key:
                delete_stored_resume(key)
            return existing

        # Guard duplicate key confirm races.
        by_key = db.scalar(select(Resume).where(Resume.file_url == key))
        if by_key is not None:
            if by_key.candidate_id != candidate_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Resume upload cannot be confirmed")
            return by_key

        resume = Resume(candidate_id=candidate_id, file_name=file_name, file_url=key, file_hash=content_hash)
        db.add(resume)
        try:
            db.commit()
        except Exception:
            db.rollback()
            # Avoid orphan object when DB record cannot be persisted.
            delete_stored_resume(key)
            raise
        db.refresh(resume)
        return resume

    async def confirm_upload_and_parse(self, db: Session, current_user: User, data) -> Resume:
        resume = self.confirm_upload(db, current_user, key=data.object_key, file_name=data.file_name, content_type=data.content_type)
        await self.parse_existing_resume_async(db, resume, suppress_errors=True)
        db.refresh(resume)
        return resume

    def get_download_url(self, db: Session, current_user: User, resume_id: int):
        resume = self._owned_resume(db, current_user, resume_id)
        from app.config import get_settings
        settings = get_settings()
        try:
            url = self.storage.create_signed_download(
                key=resume.file_url,
                expires_in=settings.resume_signed_url_ttl_seconds,
                download_name=resume.file_name,
            )
        except InvalidResumeFile as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found") from exc
        except StorageError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Resume download is unavailable") from exc
        return {"download_url": url, "expires_in_seconds": settings.resume_signed_url_ttl_seconds}

    def parse_text(self, current_user: User, text: str) -> ParsedResume:
        self._candidate_id(current_user)
        try:
            return self.engine.parse_text(text)
        except Exception as exc:
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Resume text could not be parsed") from exc

"""Database-backed resume management coordinator."""

from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.resume import Resume
from app.models.resume_parse_run import ResumeParseRun
from app.models.user import User
from app.schemas.resume import ParsedResume
from app.services.resume_intelligence.engine import ResumeIntelligenceEngine
from app.services.resume_intelligence.extractors import ResumeExtractionError
from app.utils.file_handler import InvalidResumeFile, ResumeStorage


class ResumeService:
    """Coordinate ownership, storage, parsing, and persistence."""

    def __init__(self, storage: ResumeStorage | None = None, engine: ResumeIntelligenceEngine | None = None) -> None:
        self.storage = storage or ResumeStorage()
        self.engine = engine or ResumeIntelligenceEngine()

    @staticmethod
    def _candidate_id(current_user: User) -> int:
        if current_user.user_type != "candidate" or current_user.candidate is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Candidate access is required")
        return current_user.candidate.candidate_id

    def _owned_resume(self, db: Session, current_user: User, resume_id: int) -> Resume:
        candidate_id = self._candidate_id(current_user)
        resume = db.scalar(
            select(Resume).options(selectinload(Resume.parse_runs)).where(
                Resume.resume_id == resume_id, Resume.candidate_id == candidate_id
            )
        )
        if resume is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")
        return resume

    async def upload(self, db: Session, current_user: User, upload: UploadFile) -> Resume:
        candidate_id = self._candidate_id(current_user)
        content = await upload.read(self.storage.max_size + 1)
        try:
            file_url, _ = self.storage.save_upload(upload.filename or "resume", content)
        except InvalidResumeFile as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        resume = Resume(candidate_id=candidate_id, file_name=Path(upload.filename or "resume").name, file_url=file_url)
        try:
            db.add(resume)
            db.commit()
            db.refresh(resume)
            # Parsing is best-effort: the uploaded original remains valid if
            # the provider or extractor is temporarily unavailable.
            self.parse_existing_resume(db, resume, suppress_errors=True)
            return resume
        except Exception:
            db.rollback()
            self.storage.delete(file_url)
            raise

    def parse_text(self, current_user: User, text: str) -> ParsedResume:
        self._candidate_id(current_user)
        return self.engine.parse_text(text)

    def _latest_parse(self, db: Session, resume_id: int) -> ResumeParseRun | None:
        return db.scalar(
            select(ResumeParseRun)
            .where(ResumeParseRun.resume_id == resume_id)
            .order_by(ResumeParseRun.parse_id.desc())
        )

    def _latest_successful_parse(self, db: Session, resume_id: int) -> ResumeParseRun | None:
        return db.scalar(
            select(ResumeParseRun)
            .where(ResumeParseRun.resume_id == resume_id, ResumeParseRun.status == "completed")
            .order_by(ResumeParseRun.parse_id.desc())
        )

    def parse_existing_resume(
        self,
        db: Session,
        resume: Resume,
        *,
        retry: bool = False,
        suppress_errors: bool = False,
    ) -> ResumeParseRun:
        """Parse a resume once, preserving all runs and optionally retrying failures."""
        cached = self._latest_successful_parse(db, resume.resume_id)
        if cached is not None and not retry:
            return cached

        run = ResumeParseRun(
            resume_id=resume.resume_id,
            parser_version=self.engine.parser_version,
            status="pending",
        )
        try:
            db.add(run)
            db.commit()
            db.refresh(run)
            run.status = "processing"
            db.commit()
            parsed = self.engine.parse_file(self.storage.path_for(resume.file_url))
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
            if suppress_errors:
                return failed_run or run
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    def parse_resume(self, db: Session, current_user: User, resume_id: int, retry: bool = False) -> ResumeParseRun:
        resume = self._owned_resume(db, current_user, resume_id)
        return self.parse_existing_resume(db, resume, retry=retry)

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

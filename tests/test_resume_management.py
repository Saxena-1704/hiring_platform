"""Tests for reusable resume intelligence and candidate-owned resume management."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from docx import Document
from fastapi import HTTPException

from app.core.dependencies import require_roles
from app.models.candidate import Candidate
from app.models.resume import Resume
from app.models.resume_parse_run import ResumeParseRun
from app.models.user import User
from app.services.resume_intelligence.engine import ResumeIntelligenceEngine
from app.services.resume_intelligence.extractors import PDFExtractor, ResumeExtractionError
from app.services.resume_intelligence.providers import GroqResumeProvider
from app.services.resume_service import ResumeService
from app.schemas.resume import ParsedResume
from app.utils.file_handler import InvalidResumeFile, ResumeStorage


def mocked_groq_provider(content: str) -> GroqResumeProvider:
    """Build a provider backed by a deterministic, non-networking mock client."""
    completion = Mock()
    completion.choices = [Mock(message=Mock(content=content))]
    client = Mock()
    client.chat.completions.create.return_value = completion
    return GroqResumeProvider(client=client, model="test-model")


def candidate_user(candidate_id=5, user_id=5, user_type="candidate"):
    return User(
        user_id=user_id,
        name="Candidate",
        email=f"candidate{user_id}@example.com",
        password_hash="unused",
        user_type=user_type,
        candidate=Candidate(candidate_id=candidate_id, user_id=user_id),
    )


class Result:
    def __init__(self, values):
        self.values = values

    def all(self):
        return self.values


class ResumeSession:
    def __init__(self, *, scalar_values=None, list_values=None, get_values=None):
        self.scalar_values = list(scalar_values or [])
        self.list_values = list_values or []
        self.get_values = list(get_values or [])
        self.objects = []
        self.committed = False
        self.deleted = []

    def add(self, obj):
        self.objects.append(obj)

    def flush(self):
        for obj in self.objects:
            if isinstance(obj, Resume) and obj.resume_id is None:
                obj.resume_id = 20
            if isinstance(obj, ResumeParseRun) and obj.parse_id is None:
                obj.parse_id = 30

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def refresh(self, _obj):
        pass

    def scalar(self, _statement):
        return self.scalar_values.pop(0) if self.scalar_values else None

    def scalars(self, _statement):
        return Result(self.list_values)

    def get(self, _model, _identifier):
        if self.get_values:
            return self.get_values.pop(0)
        return next((obj for obj in reversed(self.objects) if isinstance(obj, _model)), None)

    def delete(self, obj):
        self.deleted.append(obj)


class DeterministicEngine:
    parser_version = "test-parser:1"

    def __init__(self, parsed=None, error=None):
        self.parsed = parsed or ParsedResume(professional_summary="Parsed once", skills=["Python"])
        self.error = error
        self.calls = 0

    def parse_text(self, _text):
        return self.parsed

    def parse_file(self, _path):
        self.calls += 1
        if self.error:
            raise self.error
        return self.parsed


class FakeUpload:
    def __init__(self, filename: str, content: bytes):
        self.filename = filename
        self.content = content

    async def read(self, _limit: int) -> bytes:
        return self.content


def test_pasted_text_parser_extracts_structured_information_and_missing_values():
    parsed = ResumeIntelligenceEngine(structured_provider=mocked_groq_provider(
        '{"personal_information":{"name":"Jane Doe","email":"jane@example.com"},'
        '"professional_summary":"Backend engineer building reliable APIs.",'
        '"skills":["Python","FastAPI","PostgreSQL"],'
        '"work_experience":[{"title":"Software Engineer","responsibilities":["Built hiring APIs"]}],'
        '"education":[{"degree":"BS Computer Science"}],"projects":[]}'
    )).parse_text(
        """Jane Doe
jane@example.com | +1 555 123 4567

Summary
Backend engineer building reliable APIs.

Skills
Python, FastAPI, PostgreSQL, Python

Experience
Software Engineer
- Built hiring APIs

Education
BS Computer Science
"""
    )
    assert parsed.personal_information.name == "Jane Doe"
    assert str(parsed.personal_information.email) == "jane@example.com"
    assert parsed.professional_summary == "Backend engineer building reliable APIs."
    assert parsed.skills == ["Python", "FastAPI", "PostgreSQL"]
    assert parsed.work_experience[0].title == "Software Engineer"
    assert parsed.education[0].degree == "BS Computer Science"
    assert parsed.projects == []
    assert parsed.personal_information.location is None


def test_groq_provider_uses_structured_json_and_pydantic_validation():
    class Message:
        content = '{"personal_information":{"name":"Jane Doe","email":"jane@example.com"},"skills":["Python"]}'

    class Completion:
        choices = [type("Choice", (), {"message": Message()})()]

    class Completions:
        def __init__(self):
            self.kwargs = None

        def create(self, **kwargs):
            self.kwargs = kwargs
            return Completion()

    completions = Completions()
    client = type("Client", (), {"chat": type("Chat", (), {"completions": completions})()})()
    provider = GroqResumeProvider(client=client, model="test-model")
    parsed = provider.parse_text("Jane Doe\njane@example.com\nSkills: Python")
    assert parsed.personal_information.name == "Jane Doe"
    assert parsed.skills == ["Python"]
    assert completions.kwargs["model"] == "test-model"
    assert completions.kwargs["response_format"] == {"type": "json_object"}


def test_groq_provider_rejects_empty_or_invalid_structured_responses():
    with pytest.raises(ValueError, match="empty structured response"):
        mocked_groq_provider("").parse_text("resume")

    with pytest.raises(ValueError):
        mocked_groq_provider("not-json").parse_text("resume")

    with pytest.raises(ValueError):
        mocked_groq_provider('{"personal_information":{"email":"not-an-email"}}').parse_text("resume")


def test_docx_extraction_and_pdf_failure(tmp_path: Path):
    document = Document()
    document.add_paragraph("Jane Doe")
    document.add_paragraph("jane@example.com")
    docx_path = tmp_path / "resume.docx"
    document.save(docx_path)
    parsed = ResumeIntelligenceEngine(structured_provider=mocked_groq_provider(
        '{"personal_information":{"name":"Jane Doe","email":"jane@example.com"}}'
    )).parse_file(docx_path)
    assert parsed.personal_information.name == "Jane Doe"
    assert str(parsed.personal_information.email) == "jane@example.com"

    pdf_path = tmp_path / "scanned.pdf"
    pdf_path.write_bytes(b"%PDF-not-a-real-text-document")
    with pytest.raises(ResumeExtractionError):
        PDFExtractor().extract_text(pdf_path)


def test_storage_validates_content_size_and_filename(tmp_path: Path):
    storage = ResumeStorage(tmp_path, max_size=8)
    with pytest.raises(InvalidResumeFile):
        storage.save_upload("resume.exe", b"bad")
    with pytest.raises(InvalidResumeFile):
        storage.save_upload("resume.pdf", b"not-pdf")
    with pytest.raises(InvalidResumeFile):
        storage.save_upload("resume.pdf", b"%PDF-123456")

    key, path = storage.save_upload("../../resume.pdf", b"%PDF-1.7")
    assert Path(key).name == key
    assert path.parent == tmp_path.resolve()
    storage.delete(key)
    assert not path.exists()


def test_resume_ownership_and_candidate_access_are_enforced(tmp_path: Path):
    service = ResumeService(storage=ResumeStorage(tmp_path))
    with pytest.raises(HTTPException) as error:
        service.get_resume(ResumeSession(scalar_values=[None]), candidate_user(), 20)
    assert error.value.status_code == 404

    with pytest.raises(HTTPException) as role_error:
        require_roles("candidate")(candidate_user(user_type="recruiter"))
    assert role_error.value.status_code == 403


def test_resume_listing_history_and_delete_coordinate_storage(tmp_path: Path):
    storage = ResumeStorage(tmp_path)
    service = ResumeService(storage=storage)
    resume = Resume(resume_id=20, candidate_id=5, file_name="resume.pdf", file_url="file.pdf")
    run = ResumeParseRun(parse_id=30, resume_id=20, status="completed", extracted_data={"skills": ["Python"]})
    resume.parse_runs = [run]
    stored = storage._safe_path("file.pdf")
    stored.write_bytes(b"%PDF-1.7")

    assert service.list_resumes(ResumeSession(list_values=[resume]), candidate_user()) == [resume]
    assert service.parsing_history(ResumeSession(scalar_values=[resume]), candidate_user(), 20) == [run]
    db = ResumeSession(scalar_values=[resume])
    service.delete_resume(db, candidate_user(), 20)
    assert {type(item) for item in db.deleted} == {Resume, ResumeParseRun}
    assert not stored.exists()


def test_upload_automatically_parses_but_preserves_resume_on_failure(tmp_path: Path):
    storage = ResumeStorage(tmp_path)
    engine = DeterministicEngine()
    service = ResumeService(storage=storage, engine=engine)
    upload = FakeUpload("resume.pdf", b"%PDF-1.7")
    db = ResumeSession()
    coroutine = service.upload(db, candidate_user(), upload)
    with pytest.raises(StopIteration) as completed:
        coroutine.send(None)
    resume = completed.value.value
    assert engine.calls == 1
    assert db.objects[-1].status == "completed"
    assert resume.file_url

    failing = ResumeService(storage=storage, engine=DeterministicEngine(error=ValueError("provider unavailable")))
    upload2 = FakeUpload("resume.pdf", b"%PDF-1.7")
    db2 = ResumeSession()
    coroutine = failing.upload(db2, candidate_user(user_id=6, candidate_id=6), upload2)
    with pytest.raises(StopIteration) as completed:
        coroutine.send(None)
    resume2 = completed.value.value
    assert resume2.file_url
    assert db2.objects[-1].status == "failed"


def test_successful_parse_is_reused_and_history_status_are_available(tmp_path: Path):
    cached = ResumeParseRun(parse_id=41, resume_id=20, parser_version="cached", status="completed", extracted_data={"skills": ["Python"]})
    resume = Resume(resume_id=20, candidate_id=5, file_name="resume.pdf", file_url="resume.pdf")
    engine = DeterministicEngine()
    service = ResumeService(storage=ResumeStorage(tmp_path), engine=engine)
    db = ResumeSession(scalar_values=[cached])
    assert service.parse_existing_resume(db, resume) is cached
    assert engine.calls == 0

    latest = ResumeParseRun(parse_id=42, resume_id=20, status="processing")
    history = [cached, latest]
    db2 = ResumeSession(scalar_values=[latest], list_values=history)
    assert service.latest_parsing_status(db2, resume) is latest
    assert service.parsing_history_for_resume(db2, resume) == history
    assert service.latest_parsed_resume(ResumeSession(scalar_values=[cached]), resume) is cached


def test_manual_retry_creates_a_new_parse_run_after_failure(tmp_path: Path):
    failed = ResumeParseRun(parse_id=50, resume_id=20, status="failed", extracted_data={"error": "Resume parsing failed"})
    resume = Resume(resume_id=20, candidate_id=5, file_name="resume.pdf", file_url="resume.pdf")
    storage = ResumeStorage(tmp_path)
    storage._safe_path("resume.pdf").write_bytes(b"%PDF-1.7")
    engine = DeterministicEngine()
    service = ResumeService(storage=storage, engine=engine)
    db = ResumeSession(scalar_values=[None])
    result = service.parse_existing_resume(db, resume, retry=True)
    assert result.status == "completed"
    assert engine.calls == 1

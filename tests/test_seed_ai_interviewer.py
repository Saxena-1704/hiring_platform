"""Tests for the idempotent AI interviewer seed helper."""

from app.models.ai_interviewer import AIInterviewer
from app.models.organization import Organization
from scripts.seed_ai_interviewer import (
    DEFAULT_CONFIGURATION,
    DEFAULT_MODEL_NAME,
    DEFAULT_NAME,
    seed_organization,
)


class SeedDB:
    def __init__(self, existing: AIInterviewer | None = None):
        self.existing = existing
        self.added = []

    def scalar(self, _statement):
        return self.existing

    def add(self, value):
        self.added.append(value)
        if isinstance(value, AIInterviewer) and value.ai_interviewer_id is None:
            value.ai_interviewer_id = 1


def test_seed_creates_groq_interviewer() -> None:
    db = SeedDB()
    organization = Organization(organization_id=8, name="Acme")

    interviewer = seed_organization(db, organization)

    assert interviewer.organization_id == 8
    assert interviewer.name == DEFAULT_NAME
    assert interviewer.model_provider == "groq"
    assert interviewer.model_name == DEFAULT_MODEL_NAME
    assert interviewer.is_active is True
    assert interviewer.configuration == DEFAULT_CONFIGURATION
    assert interviewer in db.added


def test_seed_updates_existing_interviewer_without_duplicating() -> None:
    existing = AIInterviewer(
        ai_interviewer_id=3,
        organization_id=8,
        name=DEFAULT_NAME,
        model_provider="rule_based",
        is_active=False,
    )
    db = SeedDB(existing)
    organization = Organization(organization_id=8, name="Acme")

    interviewer = seed_organization(db, organization)

    assert interviewer is existing
    assert interviewer.model_provider == "groq"
    assert interviewer.is_active is True
    assert db.added == []

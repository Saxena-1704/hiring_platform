"""Idempotently seed the default AI interviewer for one or more organizations."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal, engine
from app.models.ai_interviewer import AIInterviewer
from app.models.organization import Organization

DEFAULT_NAME = "AI Interviewer"
DEFAULT_MODEL_NAME = "openai/gpt-oss-120b"
DEFAULT_SYSTEM_PROMPT = (
    "You are a warm, professional human interviewer. Ask only the planned interview "
    "questions, listen carefully, and keep follow-ups short, specific, and encouraging."
)
DEFAULT_VOICE = "9626c31c-bec5-4cca-baa8-f8ba9e84c8bc"
DEFAULT_CONFIGURATION = {"max_follow_ups": 2, "temperature": 0.4}


def seed_organization(db: Session, organization: Organization) -> AIInterviewer:
    interviewer = db.scalar(
        select(AIInterviewer).where(
            AIInterviewer.organization_id == organization.organization_id,
            AIInterviewer.name == DEFAULT_NAME,
        )
    )
    if interviewer is None:
        interviewer = AIInterviewer(
            organization_id=organization.organization_id,
            name=DEFAULT_NAME,
        )
        db.add(interviewer)
    interviewer.model_provider = "groq"
    interviewer.model_name = DEFAULT_MODEL_NAME
    interviewer.system_prompt = DEFAULT_SYSTEM_PROMPT
    interviewer.voice = DEFAULT_VOICE
    interviewer.configuration = dict(DEFAULT_CONFIGURATION)
    interviewer.is_active = True
    return interviewer


def run(organization_id: int | None = None) -> int:
    if engine is None:
        print("DATABASE_URL is required to seed the AI interviewer", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        query = select(Organization).order_by(Organization.organization_id)
        if organization_id is not None:
            query = query.where(Organization.organization_id == organization_id)
        organizations = list(db.scalars(query))
        if not organizations:
            print("No matching organizations found; nothing to seed.", file=sys.stderr)
            return 1
        for organization in organizations:
            seed_organization(db, organization)
        db.commit()
    print(f"Seeded AI interviewer for {len(organizations)} organization(s).")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the default AI interviewer.")
    parser.add_argument(
        "--organization-id",
        type=int,
        default=None,
        help="Seed only this organization. Defaults to every organization.",
    )
    args = parser.parse_args(argv)
    return run(args.organization_id)


if __name__ == "__main__":
    raise SystemExit(main())

"""Safe local->Supabase resume storage migration utility.

Dry-run by default. Never deletes local originals.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models.resume import Resume
from app.services.storage.local_storage import LocalFileStorage
from app.services.storage.supabase_storage import SupabaseStorage
from app.utils.file_handler import ResumeStorage


@dataclass
class MigrationItem:
    resume_id: int
    key: str
    action: str
    detail: str | None = None


def migrate(*, apply: bool = False) -> dict:
    settings = get_settings()
    local = ResumeStorage(backend=LocalFileStorage(settings.resume_storage_dir))
    remote = SupabaseStorage.from_settings(settings)
    report: list[MigrationItem] = []
    db = SessionLocal()
    try:
        resumes = list(db.scalars(select(Resume).order_by(Resume.resume_id)).all())
        for resume in resumes:
            key = resume.file_url
            local_path = local.root / key
            if not local_path.exists():
                report.append(MigrationItem(resume.resume_id, key, "skipped_missing_local", "Local original not found"))
                continue
            content = local_path.read_bytes()
            remote_meta = remote.get_metadata(key)
            if remote_meta and remote_meta.size == len(content):
                report.append(MigrationItem(resume.resume_id, key, "ok_already_migrated", None))
                continue
            if not apply:
                report.append(MigrationItem(resume.resume_id, key, "would_upload", None))
                continue
            content_type = "application/pdf" if key.lower().endswith(".pdf") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            remote.upload_bytes(key=key, content=content, content_type=content_type, upsert=True)
            verified = remote.download_bytes(key)
            if verified != content:
                raise RuntimeError(f"Integrity verification failed for resume {resume.resume_id}")
            # DB already stores key; touch no-op update for explicit verification path.
            resume.file_url = key
            db.add(resume)
            db.commit()
            report.append(MigrationItem(resume.resume_id, key, "uploaded_verified", None))
        return {"apply": apply, "count": len(report), "items": [asdict(i) for i in report]}
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Perform uploads (default is dry-run)")
    args = parser.parse_args()
    print(json.dumps(migrate(apply=args.apply), indent=2))


if __name__ == "__main__":
    main()

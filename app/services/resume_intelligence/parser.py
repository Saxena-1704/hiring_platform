"""Format-independent heuristic structured resume parser."""

import re

from app.schemas.resume import Education, ParsedResume, PersonalInformation, Project, WorkExperience


class ResumeParser:
    """Parse plain text into a stable schema; an LLM can replace this class later."""

    parser_version = "heuristic-v1"
    _section_names = {
        "summary": "summary", "professional summary": "summary", "profile": "summary",
        "skills": "skills", "technical skills": "skills",
        "experience": "experience", "work experience": "experience", "employment": "experience",
        "projects": "projects", "education": "education", "certifications": "certifications",
        "certificates": "certifications", "achievements": "achievements", "awards": "achievements",
    }

    def parse(self, text: str) -> ParsedResume:
        cleaned = text.replace("\r\n", "\n").strip()
        if not cleaned:
            return ParsedResume()
        lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
        sections = self._sections(lines)
        return ParsedResume(
            personal_information=self._personal_information(lines),
            professional_summary=self._join(sections.get("summary", [])),
            skills=self._list_section(sections.get("skills", [])),
            work_experience=self._experience(sections.get("experience", [])),
            projects=self._projects(sections.get("projects", [])),
            education=self._education(sections.get("education", [])),
            certifications=self._list_section(sections.get("certifications", [])),
            achievements=self._list_section(sections.get("achievements", [])),
        )

    def _sections(self, lines: list[str]) -> dict[str, list[str]]:
        sections: dict[str, list[str]] = {value: [] for value in self._section_names.values()}
        current: str | None = None
        for line in lines:
            key = re.sub(r"[:\-]+$", "", line.casefold()).strip()
            if key in self._section_names:
                current = self._section_names[key]
            elif current:
                sections[current].append(line)
        return sections

    def _personal_information(self, lines: list[str]) -> PersonalInformation:
        all_text = " ".join(lines)
        email_match = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", all_text)
        phone_match = re.search(r"(?:\+?\d[\d\s().-]{7,}\d)", all_text)
        name = lines[0] if lines and "@" not in lines[0] else None
        return PersonalInformation(
            name=name,
            email=email_match.group(0) if email_match else None,
            phone=phone_match.group(0).strip() if phone_match else None,
        )

    @staticmethod
    def _join(lines: list[str]) -> str | None:
        return " ".join(lines).strip() or None

    @staticmethod
    def _list_section(lines: list[str]) -> list[str]:
        values: list[str] = []
        for line in lines:
            values.extend(part.strip() for part in re.split(r"[,|•]", line.lstrip("-* ").strip()) if part.strip())
        return values

    def _experience(self, lines: list[str]) -> list[WorkExperience]:
        if not lines:
            return []
        entries: list[WorkExperience] = []
        current: WorkExperience | None = None
        for line in lines:
            if not line.startswith(("-", "*", "•")) and current is None:
                current = WorkExperience(title=line)
                entries.append(current)
            elif current is None:
                current = WorkExperience()
                entries.append(current)
                current.responsibilities.append(line.lstrip("-*• "))
            else:
                current.responsibilities.append(line.lstrip("-*• "))
        return entries

    def _projects(self, lines: list[str]) -> list[Project]:
        if not lines:
            return []
        return [Project(name=lines[0], description=self._join(lines[1:]))]

    def _education(self, lines: list[str]) -> list[Education]:
        if not lines:
            return []
        return [Education(degree=lines[0], details=self._join(lines[1:]))]

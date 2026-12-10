"""Validation for parsed resume output."""

from app.schemas.resume import ParsedResume


class ResumeValidator:
    """Validate and normalize parser output without inventing information."""

    def validate(self, parsed: ParsedResume) -> ParsedResume:
        parsed.skills = self._unique_clean(parsed.skills)
        parsed.certifications = self._unique_clean(parsed.certifications)
        parsed.achievements = self._unique_clean(parsed.achievements)
        return parsed

    @staticmethod
    def _unique_clean(values: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for value in values:
            cleaned = value.strip()
            key = cleaned.casefold()
            if cleaned and key not in seen:
                result.append(cleaned)
                seen.add(key)
        return result

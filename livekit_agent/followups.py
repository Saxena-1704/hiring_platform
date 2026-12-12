from __future__ import annotations

import json
from dataclasses import dataclass

from groq import Groq


@dataclass(frozen=True)
class FollowUpDecision:
    follow_up: str | None
    reason: str


class GroqFollowUpDecider:
    def __init__(self, *, api_key: str, model: str, temperature: float = 0.2, timeout: float = 8.0) -> None:
        self.client = Groq(api_key=api_key, timeout=timeout, max_retries=0)
        self.model = model
        self.temperature = temperature

    def decide(self, *, question: str, answer: str, expected_topics: list[str], candidate_summary: str | None, competency: str) -> FollowUpDecision:
        prompt = (
            "Decide whether an interviewer should ask one short follow-up question.\n"
            f"Planned question: {question}\n"
            f"Competency: {competency}\n"
            f"Expected topics: {', '.join(expected_topics) if expected_topics else 'none'}\n"
            f"Candidate summary (facts only): {candidate_summary or 'none'}\n"
            f"Candidate answer: {answer}\n\n"
            "Rules:\n"
            "- Return JSON object with keys needs_follow_up (bool), follow_up_question (string), reason (string).\n"
            "- Ask a follow-up only when it adds signal: clarify vagueness, probe how something was built, ask why a specific technology/choice was used, or ask a concrete technical how-it-works question grounded in the answer.\n"
            "- Do NOT repeat the planned question. Do NOT invent resume facts. Do NOT ask multi-part questions.\n"
            "- Keep follow-up under 28 words and as one question.\n"
            "- If answer is already clear and specific, set needs_follow_up=false and follow_up_question=''."
        )
        completion = self.client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are an interview follow-up planner. Return only JSON."},
                {"role": "user", "content": prompt},
            ],
        )
        content = completion.choices[0].message.content or ""
        try:
            payload = json.loads(content)
        except Exception:
            return FollowUpDecision(None, "invalid_json")
        if not isinstance(payload, dict):
            return FollowUpDecision(None, "invalid_payload")
        needs = bool(payload.get("needs_follow_up"))
        follow_up = str(payload.get("follow_up_question") or "").strip()
        reason = str(payload.get("reason") or "").strip() or "llm"
        if not needs or not follow_up:
            return FollowUpDecision(None, reason)
        if len(follow_up) > 220 or "?" not in follow_up:
            return FollowUpDecision(None, "invalid_follow_up")
        lowered = follow_up.casefold()
        if question.casefold().strip()[:60] in lowered:
            return FollowUpDecision(None, "repeat")
        return FollowUpDecision(" ".join(follow_up.split()), reason)

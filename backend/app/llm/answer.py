"""Answer providers. A provider receives ONLY the question and the retrieved evidence items
(ids E1..En) and returns claims, each citing evidence ids. The server then validates every
claim (app.retrieval.grounding); a provider is never trusted on its own.

  extractive  deterministic, local, no API key (default; used by all automated tests).
              Answers by quoting evidence sentences / structured fact cards.
  anthropic   optional external model (LLM_PROVIDER=anthropic, ANTHROPIC_API_KEY,
              LLM_MODEL_ANSWER). Falls back to extractive if the call fails.
"""

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Protocol

from app.config import get_settings

log = logging.getLogger("practicedesk.answer")
NOT_FOUND = "Not found in the indexed documents."


@dataclass
class Claim:
    text: str
    evidence_ids: list[str]
    role: str = "answer"  # answer | qualifier | related | gap


@dataclass
class ProviderAnswer:
    status: str  # answered | not_found | conflict
    claims: list[Claim] = field(default_factory=list)
    explanation: str = ""


class AnswerProvider(Protocol):
    name: str
    model: str | None
    external: bool

    def answer(self, question: str, evidence: list[dict]) -> ProviderAnswer: ...


class ExtractiveAnswerProvider:
    name, model, external = "extractive", None, False

    def answer(self, question: str, evidence: list[dict]) -> ProviderAnswer:
        from app.retrieval.extractive import answer

        return answer(question, evidence)


SYSTEM_PROMPT = """You answer questions for an accounting practice using ONLY the evidence items provided.
Rules:
- Every claim must cite the ids (E1, E2, ...) of the evidence items that directly support it.
- Never use outside knowledge. Never combine facts about different parties (for example a seller's GSTIN is not the manufacturer's GSTIN).
- Keep values exactly as printed. If the evidence marks a value as needing review, say so.
- If the evidence does not establish the answer, return status "not_found" and no claims.
- If evidence items disagree, or one provision overrides another, return both and explain; use status "conflict" only if the evidence does not say which one applies.
Reply with JSON only: {"status": "answered|not_found|conflict", "claims": [{"text": "...", "evidence_ids": ["E1"]}], "explanation": "..."}"""


class AnthropicAnswerProvider:
    """Optional real model. Only the retrieved evidence is sent. Model name from settings."""

    name, external = "anthropic", True

    def __init__(self, model: str, client=None):
        self.model = model
        if client is None:
            import anthropic

            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
        self._client = client

    def answer(self, question: str, evidence: list[dict]) -> ProviderAnswer:
        items = [{"id": e["id"], "document": e["document"], "page": e["page"], "section": e["section"],
                  "kind": e["kind"], "text": e["text"]} for e in evidence]
        response = self._client.messages.create(
            model=self.model,
            max_tokens=8000,  # room for the model's own reasoning plus a short JSON answer
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": json.dumps({"question": question, "evidence": items})}],
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError(f"no usable answer (stop_reason={response.stop_reason})")
        raw = "".join(b.text for b in response.content if b.type == "text").strip()
        if raw.startswith("```"):
            raw = raw.strip("`").removeprefix("json").strip()
        data = json.loads(raw)
        claims = [Claim(str(c.get("text", "")), [str(i) for i in c.get("evidence_ids", [])])
                  for c in data.get("claims", []) if isinstance(c, dict)]
        status = data.get("status") if data.get("status") in ("answered", "not_found", "conflict") else "answered"
        return ProviderAnswer(status, claims, str(data.get("explanation", "")))


class FallbackAnswerProvider:
    """Real provider first; on any error the deterministic extractive answer is used and the
    response reports that the fallback happened."""

    def __init__(self, primary: AnswerProvider):
        self.primary, self.fallback = primary, ExtractiveAnswerProvider()
        self.name, self.model, self.external = primary.name, primary.model, True
        self.last_error: str | None = None

    def answer(self, question: str, evidence: list[dict]) -> ProviderAnswer:
        try:
            self.last_error = None
            return self.primary.answer(question, evidence)
        except Exception as exc:  # network, quota, refusal, malformed JSON
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]
            log.warning("answer provider failed, using extractive fallback: %s", self.last_error)
            return self.fallback.answer(question, evidence)


def get_answer_provider() -> AnswerProvider:
    s = get_settings()
    if s.llm_provider == "anthropic" and s.llm_model_answer and os.environ.get("ANTHROPIC_API_KEY"):
        return FallbackAnswerProvider(AnthropicAnswerProvider(s.llm_model_answer))
    return ExtractiveAnswerProvider()


def provider_status() -> dict:
    s = get_settings()
    p = get_answer_provider()
    missing = []
    if s.llm_provider == "anthropic":
        if not s.llm_model_answer:
            missing.append("LLM_MODEL_ANSWER")
        if not os.environ.get("ANTHROPIC_API_KEY"):
            missing.append("ANTHROPIC_API_KEY")
    return {"provider": p.name, "model": p.model, "external_model_available": p.external,
            "configured_provider": s.llm_provider, "missing_configuration": missing}

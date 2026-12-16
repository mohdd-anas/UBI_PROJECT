"""Vision provider interface for difficult image regions (handwriting, ambiguous marks).

The extraction pipeline never depends on a specific vendor: it calls
get_vision_provider() and works with whatever comes back. Model names and the
provider come from configuration (LLM_PROVIDER, LLM_MODEL_VISION).

Contract: read_region() returns what the model can READ in the crop, with its own
legibility judgement, or None if it cannot help. It must never be asked to "fix"
OCR or infer missing values; the pipeline only uses it as a second opinion and
reports disagreements for human review.

Phase 3 ships only the deterministic path: with no external provider configured
(the default, and in every automated test) uncertain regions stay flagged and
documents still complete.
"""

from dataclasses import dataclass
from typing import Literal, Protocol

from app.config import get_settings

Legibility = Literal["clear", "uncertain", "illegible"]


@dataclass(frozen=True)
class VisionReading:
    text: str
    legibility: Legibility
    model: str


class VisionProvider(Protocol):
    name: str
    available: bool

    def read_region(self, png: bytes, ocr_text: str) -> VisionReading | None: ...


class UnavailableVisionProvider:
    """No external vision: flagged regions remain flagged for human review."""

    available = False

    def __init__(self, name: str, reason: str):
        self.name = name
        self.reason = reason

    def read_region(self, png: bytes, ocr_text: str) -> VisionReading | None:
        return None


def get_vision_provider() -> VisionProvider:
    s = get_settings()
    if s.llm_provider in ("fake", "none", ""):
        return UnavailableVisionProvider(s.llm_provider or "none", "no external vision provider configured")
    # A real provider (e.g. Anthropic, model from LLM_MODEL_VISION) plugs in here.
    # Not implemented yet: until it is, configuration falls back to the deterministic path.
    return UnavailableVisionProvider(s.llm_provider, f"vision provider '{s.llm_provider}' is not implemented yet")

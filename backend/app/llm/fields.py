"""Optional model-assisted field extraction, used ONLY for mandatory fields the
deterministic extractor could not find, and only when a provider is configured.

The model must cite the source line ids its value came from. app.structuring.assist then
checks that the value is literally supported by those lines; unsupported proposals are
discarded with a warning. A model answer is never accepted on its own authority.
Default (and in all automated tests unless a stub is injected): unavailable.
"""

from dataclasses import dataclass
from typing import Protocol

from app.config import get_settings


@dataclass(frozen=True)
class FieldProposal:
    name: str
    value: str
    line_ids: list[str]


class FieldProvider(Protocol):
    name: str
    available: bool

    def propose(self, document_type: str, wanted: list[str], lines: list[dict]) -> list[FieldProposal]: ...


class UnavailableFieldProvider:
    available = False

    def __init__(self, name: str, reason: str):
        self.name, self.reason = name, reason

    def propose(self, document_type, wanted, lines) -> list[FieldProposal]:
        return []


def get_field_provider() -> FieldProvider:
    s = get_settings()
    if s.llm_provider in ("fake", "none", ""):
        return UnavailableFieldProvider(s.llm_provider or "none", "no external provider configured")
    return UnavailableFieldProvider(s.llm_provider, f"field provider '{s.llm_provider}' is not implemented yet")

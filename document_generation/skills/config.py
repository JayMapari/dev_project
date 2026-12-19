"""Application-owned mappings between Module 02 documents and Agent Skills."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class SkillResolverConfig:
    """Deterministic routing rules kept outside portable SKILL.md metadata."""

    document_type_to_skill: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({
        "research_paper": "general-research-paper",
        "ieee_style_research_paper_draft": "ieee-conference-paper",
        "ieee_research_paper": "ieee-conference-paper",
        "literature_review": "literature-review",
        "technical_report": "technical-report",
        "research_report": "technical-report",
    }))
    template_id_to_skill: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({
        "ieee-conference": "ieee-conference-paper",
        "ieee_conference": "ieee-conference-paper",
        "ieee-numeric": "ieee-conference-paper",
        "ieee_numeric": "ieee-conference-paper",
        "literature-review": "literature-review",
        "technical-report": "technical-report",
    }))
    fallback_skill: str | None = None


DEFAULT_SKILL_RESOLVER_CONFIG = SkillResolverConfig()

__all__ = ["DEFAULT_SKILL_RESOLVER_CONFIG", "SkillResolverConfig"]

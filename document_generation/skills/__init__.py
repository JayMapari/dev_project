"""Progressive, standard-compatible document skill management."""

from pathlib import Path

from document_generation.skills.config import DEFAULT_SKILL_RESOLVER_CONFIG, SkillResolverConfig
from document_generation.skills.models import SkillMetadata
from document_generation.skills.registry import (
    SkillDiscoveryIssue,
    SkillNotFoundError,
    SkillRegistry,
    SkillRegistryError,
    SkillResourceError,
    SkillResourceInfo,
)
from document_generation.skills.resolver import (
    SkillResolutionError,
    SkillResolver,
    SkillSelection,
    UnsupportedDocumentTypeError,
)


def create_default_skill_registry() -> SkillRegistry:
    """Create and discover the four bundled academic document skills."""
    registry = SkillRegistry(Path(__file__).with_name("definitions"))
    registry.discover()
    return registry


__all__ = [
    "DEFAULT_SKILL_RESOLVER_CONFIG", "SkillDiscoveryIssue", "SkillMetadata", "SkillNotFoundError",
    "SkillRegistry", "SkillRegistryError", "SkillResolutionError", "SkillResolver", "SkillResolverConfig",
    "SkillResourceError", "SkillResourceInfo", "SkillSelection", "UnsupportedDocumentTypeError",
    "create_default_skill_registry",
]

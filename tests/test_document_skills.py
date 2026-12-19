"""Tests for the local Agent Skills registry and deterministic resolver."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from document_generation import Document
from document_generation.skills import (
    SkillMetadata,
    SkillNotFoundError,
    SkillRegistry,
    SkillRegistryError,
    SkillResolutionError,
    SkillResolver,
    SkillResolverConfig,
    SkillResourceError,
    UnsupportedDocumentTypeError,
    create_default_skill_registry,
)


def write_skill(root: Path, name: str, *, body: bytes = b"\n# Instructions\n", header: str | None = None) -> Path:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    frontmatter = header or f"name: {name}\ndescription: Does a useful thing when this skill is selected.\n"
    (directory / "SKILL.md").write_bytes(b"---\n" + frontmatter.encode("utf-8") + b"---\n" + body)
    return directory


def document(document_type: str = "research_paper", template_id: str = "generic") -> Document:
    return Document.model_validate({
        "metadata": {"title": "A Research Document", "document_type": document_type},
        "content": {"sections": [{
            "title": "Findings", "content_blocks": [{"type": "paragraph", "text": "Supported content."}],
        }]},
        "formatting": {"template_id": template_id},
    })


def test_bundled_skills_use_standard_metadata_and_resolve() -> None:
    registry = create_default_skill_registry()
    assert {skill.name for skill in registry.list_skills()} == {
        "general-research-paper", "ieee-conference-paper", "technical-report", "literature-review",
    }
    resolver = SkillResolver(registry)
    assert resolver.resolve(document()).skill.name == "general-research-paper"
    assert resolver.resolve(document("ieee_style_research_paper_draft")).skill.name == "ieee-conference-paper"
    assert resolver.resolve(document("research_paper", "ieee-conference")).skill.name == "ieee-conference-paper"
    assert resolver.resolve(document("literature_review")).skill.name == "literature-review"
    assert resolver.resolve(document("technical_report")).skill.name == "technical-report"


def test_metadata_validation_enforces_agent_skills_fields() -> None:
    valid = SkillMetadata.model_validate({
        "name": "good-skill", "description": "Useful when the task needs this skill.",
        "license": "MIT", "compatibility": "Local document pipeline", "metadata": {"version": "1"},
        "allowed-tools": "Read",
    })
    assert valid.allowed_tools == "Read"
    for name in ("Upper", "-starts", "ends-", "double--hyphen", "under_score"):
        with pytest.raises(ValidationError):
            SkillMetadata.model_validate({"name": name, "description": "Valid description."})
    with pytest.raises(ValidationError):
        SkillMetadata.model_validate({"name": "ok", "description": ""})
    with pytest.raises(ValidationError):
        SkillMetadata.model_validate({"name": "ok", "description": "Valid description.", "metadata": {"x": 1}})


def test_discovery_reads_frontmatter_only_and_instructions_are_lazy(tmp_path: Path) -> None:
    write_skill(tmp_path, "lazy-skill", body=b"\xffbody is not UTF-8")
    registry = SkillRegistry(tmp_path)
    metadata = registry.discover()
    assert [item.name for item in metadata] == ["lazy-skill"]
    assert "Instructions" not in metadata[0].model_dump_json()
    with pytest.raises(SkillRegistryError, match="UTF-8"):
        registry.load_skill_instructions("lazy-skill")


@pytest.mark.parametrize("header", [
    "name: [bad\ndescription: broken\n",
    "name: malformed\nname: duplicate\ndescription: duplicate key\n",
    "description: missing name\n",
    "name: wrong-name\ndescription: Valid description.\n",
    "name: too-long\ndescription: " + "x" * 1025 + "\n",
])
def test_malformed_missing_or_invalid_metadata_is_reported(tmp_path: Path, header: str) -> None:
    directory_name = "wrong-folder" if "wrong-name" in header else "invalid-skill"
    write_skill(tmp_path, directory_name, header=header)
    registry = SkillRegistry(tmp_path)
    assert registry.discover() == []
    assert len(registry.issues) == 1
    assert registry.issues[0].code == "invalid-skill"


def test_frontmatter_without_a_closing_delimiter_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "open-header"
    directory.mkdir()
    (directory / "SKILL.md").write_text(
        "---\nname: open-header\ndescription: Valid description.\n# never closed\n", encoding="utf-8"
    )
    registry = SkillRegistry(tmp_path)
    assert registry.discover() == []
    assert "closing delimiter" in registry.issues[0].message


def test_missing_skill_file_and_root_are_reported(tmp_path: Path) -> None:
    (tmp_path / "missing-skill").mkdir()
    missing_root = tmp_path / "not-created"
    registry = SkillRegistry([tmp_path, missing_root])
    assert registry.discover() == []
    assert {issue.code for issue in registry.issues} == {"invalid-skill", "missing-root"}


def test_duplicate_names_across_roots_are_disabled(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    write_skill(first, "same-skill")
    write_skill(second, "same-skill")
    registry = SkillRegistry([first, second])
    assert registry.discover() == []
    assert any(issue.code == "duplicate-name" for issue in registry.issues)
    with pytest.raises(SkillNotFoundError, match="ambiguous"):
        registry.get_skill_metadata("same-skill")


def test_discovery_rejects_symlink_skill_directory(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    write_skill(outside, "linked-skill")
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / "linked-skill").symlink_to(outside / "linked-skill", target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks is unavailable in this Windows environment")
    registry = SkillRegistry(root)
    assert registry.discover() == []
    assert registry.issues[0].code == "symlink-skill"


def test_progressive_resource_list_and_explicit_load(tmp_path: Path) -> None:
    skill_dir = write_skill(tmp_path, "resource-skill", body=b"\nBody.")
    reference = skill_dir / "references" / "notes.md"
    reference.parent.mkdir()
    reference.write_bytes(b"reference bytes")
    script = skill_dir / "scripts" / "sample.py"
    script.parent.mkdir()
    script.write_text("raise RuntimeError('must not execute')", encoding="utf-8")
    registry = SkillRegistry(tmp_path)
    registry.discover()
    assert registry.load_skill_instructions("resource-skill") == "Body."
    resources = registry.list_skill_resources("resource-skill")
    assert {item.path for item in resources} == {"references/notes.md", "scripts/sample.py"}
    assert registry.load_skill_resource("resource-skill", "references/notes.md") == b"reference bytes"
    assert registry.load_skill_resource("resource-skill", "scripts/sample.py").startswith(b"raise RuntimeError")


def test_resource_symlink_escape_is_rejected(tmp_path: Path) -> None:
    skill_dir = write_skill(tmp_path, "resource-link-skill")
    outside = tmp_path / "private.txt"
    outside.write_text("outside", encoding="utf-8")
    references = skill_dir / "references"
    references.mkdir()
    try:
        (references / "private.txt").symlink_to(outside)
    except OSError:
        pytest.skip("creating symlinks is unavailable in this Windows environment")
    registry = SkillRegistry(tmp_path)
    registry.discover()
    with pytest.raises(SkillResourceError, match="symlink"):
        registry.load_skill_resource("resource-link-skill", "references/private.txt")


def test_loading_rechecks_skill_root_after_discovery(tmp_path: Path) -> None:
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    write_skill(root, "moveable-skill")
    write_skill(outside, "replacement-skill")
    registry = SkillRegistry(root)
    registry.discover()
    (root / "moveable-skill").rename(root / "moveable-original")
    try:
        (root / "moveable-skill").symlink_to(outside / "replacement-skill", target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks is unavailable in this Windows environment")
    with pytest.raises(SkillRegistryError, match="symlink"):
        registry.load_skill_instructions("moveable-skill")


@pytest.mark.parametrize("path", [
    "../outside.txt", "references/../../outside.txt", "SKILL.md", "C:/outside.txt",
    "references\\..\\outside.txt", "/absolute/path", "references/",
])
def test_resource_loader_rejects_traversal_or_non_resource_paths(tmp_path: Path, path: str) -> None:
    write_skill(tmp_path, "safe-skill")
    registry = SkillRegistry(tmp_path)
    registry.discover()
    with pytest.raises(SkillResourceError):
        registry.load_skill_resource("safe-skill", path)


def test_resource_and_skill_size_limits(tmp_path: Path) -> None:
    skill_dir = write_skill(tmp_path, "bounded-skill")
    resource_dir = skill_dir / "assets"
    resource_dir.mkdir()
    (resource_dir / "large.bin").write_bytes(b"12345")
    registry = SkillRegistry(tmp_path, max_resource_bytes=4, max_skill_bytes=1024)
    registry.discover()
    with pytest.raises(SkillResourceError, match="size limit"):
        registry.load_skill_resource("bounded-skill", "assets/large.bin")

    oversized = SkillRegistry(tmp_path, max_skill_bytes=8)
    assert oversized.discover() == []
    assert "size limit" in oversized.issues[0].message


def test_resolver_priority_explicit_then_template_then_document_type(tmp_path: Path) -> None:
    for name in ("explicit-skill", "template-skill", "type-skill", "fallback-skill"):
        write_skill(tmp_path, name)
    registry = SkillRegistry(tmp_path)
    registry.discover()
    config = SkillResolverConfig(
        document_type_to_skill={"research_paper": "type-skill"},
        template_id_to_skill={"special-template": "template-skill"},
        fallback_skill="fallback-skill",
    )
    resolver = SkillResolver(registry, config)
    doc = document("research_paper", "special-template")
    assert resolver.resolve(doc).skill.name == "template-skill"
    assert resolver.resolve(doc, explicit_skill="explicit-skill").skill.name == "explicit-skill"
    assert resolver.resolve(document("research_paper")).skill.name == "type-skill"
    assert resolver.resolve(document("unknown_type")).skill.name == "fallback-skill"

    case_insensitive_config = SkillResolverConfig(
        document_type_to_skill={"Research_Paper": "type-skill"}, template_id_to_skill={}
    )
    assert SkillResolver(registry, case_insensitive_config).resolve(document()).skill.name == "type-skill"


def test_resolver_reports_unsupported_types_and_missing_configured_skills(tmp_path: Path) -> None:
    write_skill(tmp_path, "available-skill")
    registry = SkillRegistry(tmp_path)
    registry.discover()
    resolver = SkillResolver(registry, SkillResolverConfig(document_type_to_skill={}, template_id_to_skill={}))
    with pytest.raises(UnsupportedDocumentTypeError, match="No document skill"):
        resolver.resolve(document("medical_chart"))
    with pytest.raises(SkillResolutionError, match="unavailable"):
        SkillResolver(registry, SkillResolverConfig(
            document_type_to_skill={"research_paper": "missing-skill"}, template_id_to_skill={}
        )).resolve(document())
    with pytest.raises(SkillResolutionError, match="unavailable"):
        resolver.resolve(document("unknown_type"), explicit_skill="missing-skill")


def test_invalid_frontmatter_size_is_bounded(tmp_path: Path) -> None:
    write_skill(tmp_path, "large-header", header="description: " + "x" * 300 + "\n")
    registry = SkillRegistry(tmp_path, max_frontmatter_bytes=64)
    assert registry.discover() == []
    assert "size limit" in registry.issues[0].message

"""Safe, progressive discovery and loading for Agent Skills directories."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import yaml
from yaml.constructor import ConstructorError
from yaml.resolver import BaseResolver

from document_generation.skills.models import SkillMetadata


_RESOURCE_DIRECTORIES = frozenset({"references", "scripts", "assets"})
_FRONTMATTER_DELIMITER = b"---"


class SkillRegistryError(ValueError):
    """Base error for invalid, unavailable, or unsafe skills."""


class SkillNotFoundError(SkillRegistryError):
    """A requested skill is not present or is ambiguous."""


class SkillResourceError(SkillRegistryError):
    """A requested skill resource is invalid or unsafe."""


@dataclass(frozen=True)
class SkillDiscoveryIssue:
    code: str
    message: str
    root: str
    skill_directory: str | None = None


@dataclass(frozen=True)
class SkillResourceInfo:
    path: str
    size_bytes: int


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """PyYAML SafeLoader variant that rejects duplicate mapping keys."""


def _construct_unique_mapping(loader: _UniqueKeySafeLoader, node: yaml.nodes.MappingNode, deep: bool = False):
    loader.flatten_mapping(node)
    result: dict[object, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in result
        except TypeError as exc:
            raise ConstructorError("while constructing a mapping", node.start_mark,
                                   "found an unhashable key", key_node.start_mark) from exc
        if duplicate:
            raise ConstructorError("while constructing a mapping", node.start_mark,
                                   f"found duplicate key {key!r}", key_node.start_mark)
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeySafeLoader.add_constructor(BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


class SkillRegistry:
    """Discover skills from one or more trusted roots without loading their bodies.

    Only YAML frontmatter is read by :meth:`discover`. Instructions and resources
    are opened only through their explicit load methods. No resource is executed.
    """

    def __init__(
        self,
        skill_dirs: str | Path | Iterable[str | Path],
        *,
        max_frontmatter_bytes: int = 64 * 1024,
        max_skill_bytes: int = 1024 * 1024,
        max_resource_bytes: int = 2 * 1024 * 1024,
    ) -> None:
        if isinstance(skill_dirs, (str, Path)):
            skill_dirs = [skill_dirs]
        self._roots = tuple(Path(root).expanduser().resolve() for root in skill_dirs)
        if not self._roots:
            raise ValueError("at least one skill directory is required")
        for label, value in (
            ("max_frontmatter_bytes", max_frontmatter_bytes),
            ("max_skill_bytes", max_skill_bytes),
            ("max_resource_bytes", max_resource_bytes),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"{label} must be a positive integer")
        self.max_frontmatter_bytes = max_frontmatter_bytes
        self.max_skill_bytes = max_skill_bytes
        self.max_resource_bytes = max_resource_bytes
        self._skills: dict[str, tuple[SkillMetadata, Path, Path]] = {}
        self._issues: list[SkillDiscoveryIssue] = []
        self._duplicates: set[str] = set()
        self._discovered = False

    @property
    def issues(self) -> tuple[SkillDiscoveryIssue, ...]:
        return tuple(self._issues)

    def discover(self) -> list[SkillMetadata]:
        """Read and validate metadata for direct child skills in every root."""
        self._skills.clear()
        self._issues.clear()
        self._duplicates.clear()
        self._discovered = True

        for root in self._roots:
            if not root.exists():
                self._issues.append(SkillDiscoveryIssue("missing-root", "Configured skill directory does not exist.", str(root)))
                continue
            if not root.is_dir():
                self._issues.append(SkillDiscoveryIssue("invalid-root", "Configured skill root is not a directory.", str(root)))
                continue
            try:
                directories = sorted(root.iterdir(), key=lambda path: path.name)
            except OSError:
                self._issues.append(SkillDiscoveryIssue("unreadable-root", "Configured skill directory could not be listed.", str(root)))
                continue

            for directory in directories:
                if directory.is_symlink():
                    self._issues.append(SkillDiscoveryIssue(
                        "symlink-skill", "Skill directories cannot be symlinks.", str(root), directory.name
                    ))
                    continue
                if not directory.is_dir():
                    continue
                try:
                    self._register_directory(root, directory)
                except Exception as exc:
                    self._issues.append(SkillDiscoveryIssue(
                        "invalid-skill", self._safe_error(exc), str(root), directory.name
                    ))

        return [self._skills[name][0] for name in sorted(self._skills)]

    def list_skills(self) -> list[SkillMetadata]:
        """Return discovered metadata only; never load skill instructions."""
        self._ensure_discovered()
        return [self._skills[name][0] for name in sorted(self._skills)]

    def get_skill_metadata(self, name: str) -> SkillMetadata:
        """Return one skill's validated metadata without reading its body."""
        self._ensure_discovered()
        if name in self._duplicates:
            raise SkillNotFoundError(f"skill {name!r} is ambiguous because its name is duplicated")
        try:
            return self._skills[name][0]
        except KeyError as exc:
            raise SkillNotFoundError(f"skill {name!r} was not discovered") from exc

    def load_skill_instructions(self, name: str) -> str:
        """Load the Markdown body for an explicitly selected skill."""
        skill_dir, root = self._skill_directory(name)
        skill_file = self._safe_file(skill_dir, skill_dir / "SKILL.md", root=root)
        try:
            if skill_file.stat().st_size > self.max_skill_bytes:
                raise SkillRegistryError("SKILL.md exceeds the configured size limit")
            with skill_file.open("rb") as stream:
                content = stream.read(self.max_skill_bytes + 1)
        except OSError as exc:
            raise SkillRegistryError("SKILL.md could not be read") from exc
        if len(content) > self.max_skill_bytes:
            raise SkillRegistryError("SKILL.md exceeds the configured size limit")
        frontmatter, body = self._parse_frontmatter(content)
        if len(frontmatter) + 8 > self.max_frontmatter_bytes:
            raise SkillRegistryError("SKILL.md YAML frontmatter exceeds the configured size limit")
        self._validate_frontmatter(frontmatter, name)
        try:
            return body.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            raise SkillRegistryError("SKILL.md must be UTF-8 encoded") from exc

    def list_skill_resources(self, name: str) -> list[SkillResourceInfo]:
        """List files in references/, scripts/, and assets/ without reading them."""
        skill_dir, root = self._skill_directory(name)
        found: list[SkillResourceInfo] = []
        for folder_name in sorted(_RESOURCE_DIRECTORIES):
            folder = skill_dir / folder_name
            if folder.is_symlink():
                raise SkillResourceError(f"{folder_name}/ cannot be a symlink")
            if not folder.exists():
                continue
            if not folder.is_dir():
                raise SkillResourceError(f"{folder_name}/ must be a directory")
            for path in sorted(folder.rglob("*")):
                if path.is_symlink():
                    raise SkillResourceError("skill resources cannot contain symlinks")
                if not path.is_file():
                    continue
                self._safe_file(skill_dir, path, root=root)
                try:
                    size = path.stat().st_size
                except OSError as exc:
                    raise SkillResourceError("skill resource metadata could not be read") from exc
                found.append(SkillResourceInfo(path.relative_to(skill_dir).as_posix(), size))
        return found

    def load_skill_resource(self, name: str, relative_path: str) -> bytes:
        """Load an explicitly requested resource as bytes; never execute it."""
        skill_dir, root = self._skill_directory(name)
        resource_path = self._validated_resource_path(skill_dir, relative_path)
        resource_path = self._safe_file(skill_dir, resource_path, root=root)
        try:
            if resource_path.stat().st_size > self.max_resource_bytes:
                raise SkillResourceError("skill resource exceeds the configured size limit")
            with resource_path.open("rb") as stream:
                content = stream.read(self.max_resource_bytes + 1)
        except OSError as exc:
            raise SkillResourceError("skill resource could not be read") from exc
        if len(content) > self.max_resource_bytes:
            raise SkillResourceError("skill resource exceeds the configured size limit")
        return content

    def _register_directory(self, root: Path, directory: Path) -> None:
        skill_file = self._safe_file(directory, directory / "SKILL.md", root=root)
        try:
            size = skill_file.stat().st_size
        except OSError as exc:
            raise SkillRegistryError("SKILL.md metadata could not be read") from exc
        if size > self.max_skill_bytes:
            raise SkillRegistryError("SKILL.md exceeds the configured size limit")
        frontmatter = self._read_frontmatter(skill_file)
        metadata = self._validate_frontmatter(frontmatter, directory.name)
        if metadata.name in self._skills or metadata.name in self._duplicates:
            self._skills.pop(metadata.name, None)
            if metadata.name not in self._duplicates:
                self._issues.append(SkillDiscoveryIssue(
                    "duplicate-name", f"More than one skill declares the name {metadata.name!r}; all copies are disabled.",
                    str(root), directory.name
                ))
            self._duplicates.add(metadata.name)
            return
        self._skills[metadata.name] = (metadata, directory, root)

    @staticmethod
    def _validate_frontmatter(frontmatter: bytes, directory_name: str) -> SkillMetadata:
        try:
            raw = yaml.load(frontmatter, Loader=_UniqueKeySafeLoader)
        except yaml.YAMLError as exc:
            raise SkillRegistryError("SKILL.md has malformed YAML frontmatter") from exc
        if not isinstance(raw, dict) or any(not isinstance(key, str) for key in raw):
            raise SkillRegistryError("SKILL.md frontmatter must be a YAML mapping with string keys")
        metadata = SkillMetadata.model_validate(raw)
        if directory_name != metadata.name:
            raise SkillRegistryError("skill name must match its containing directory name")
        return metadata

    def _read_frontmatter(self, skill_file: Path) -> bytes:
        try:
            with skill_file.open("rb") as stream:
                first = stream.readline(self.max_frontmatter_bytes + 1)
                if first.removesuffix(b"\n").removesuffix(b"\r") != _FRONTMATTER_DELIMITER:
                    raise SkillRegistryError("SKILL.md must start with YAML frontmatter delimited by ---")
                chunks = [first]
                total = len(first)
                while total <= self.max_frontmatter_bytes:
                    line = stream.readline(self.max_frontmatter_bytes - total + 1)
                    if not line:
                        break
                    chunks.append(line)
                    total += len(line)
                    if total > self.max_frontmatter_bytes:
                        raise SkillRegistryError("SKILL.md YAML frontmatter exceeds the configured size limit")
                    if line.removesuffix(b"\n").removesuffix(b"\r") == _FRONTMATTER_DELIMITER:
                        return b"".join(chunks)[len(first):-len(line)]
                raise SkillRegistryError("SKILL.md YAML frontmatter is missing its closing delimiter or exceeds the size limit")
        except OSError as exc:
            raise SkillRegistryError("SKILL.md could not be read") from exc

    @classmethod
    def _parse_frontmatter(cls, content: bytes) -> tuple[bytes, bytes]:
        first_end = content.find(b"\n")
        if first_end < 0 or content[:first_end].removesuffix(b"\r") != _FRONTMATTER_DELIMITER:
            raise SkillRegistryError("SKILL.md must start with YAML frontmatter delimited by ---")
        cursor = first_end + 1
        while cursor <= len(content):
            line_end = content.find(b"\n", cursor)
            if line_end < 0:
                line_end = len(content)
                next_cursor = len(content)
            else:
                next_cursor = line_end + 1
            line = content[cursor:line_end].removesuffix(b"\r")
            if line == _FRONTMATTER_DELIMITER:
                return content[first_end + 1:cursor], content[next_cursor:]
            if next_cursor == len(content):
                break
            cursor = next_cursor
        raise SkillRegistryError("SKILL.md YAML frontmatter is missing its closing delimiter")

    def _skill_directory(self, name: str) -> tuple[Path, Path]:
        self._ensure_discovered()
        if name in self._duplicates:
            raise SkillNotFoundError(f"skill {name!r} is ambiguous because its name is duplicated")
        try:
            return self._skills[name][1], self._skills[name][2]
        except KeyError as exc:
            raise SkillNotFoundError(f"skill {name!r} was not discovered") from exc

    def _safe_file(self, skill_dir: Path, path: Path, *, root: Path | None = None) -> Path:
        if skill_dir.is_symlink() or path.is_symlink():
            raise SkillRegistryError("skill files cannot be symlinks")
        try:
            resolved_skill = skill_dir.resolve(strict=True)
            resolved_file = path.resolve(strict=True)
            resolved_file.relative_to(resolved_skill)
            if root is not None:
                resolved_skill.relative_to(root.resolve())
        except (OSError, ValueError) as exc:
            raise SkillRegistryError("skill path escapes its configured directory or does not exist") from exc
        if not resolved_file.is_file():
            raise SkillRegistryError("skill path must refer to a regular file")
        current = path.parent
        while current != skill_dir:
            if current.is_symlink():
                raise SkillRegistryError("skill paths cannot pass through symlink directories")
            current = current.parent
        return resolved_file

    @staticmethod
    def _validated_resource_path(skill_dir: Path, relative_path: str) -> Path:
        if not isinstance(relative_path, str) or not relative_path or "\\" in relative_path:
            raise SkillResourceError("resource path must be a non-empty relative POSIX path")
        path = Path(relative_path)
        parts = relative_path.split("/")
        if path.is_absolute() or any(part in {"", ".", ".."} for part in parts):
            raise SkillResourceError("resource path must not be absolute or contain traversal segments")
        if parts[0] not in _RESOURCE_DIRECTORIES:
            raise SkillResourceError("resources must be inside references/, scripts/, or assets/")
        if len(parts) < 2:
            raise SkillResourceError("resource path must identify a file inside an allowed resource directory")
        return skill_dir.joinpath(*parts)

    def _ensure_discovered(self) -> None:
        if not self._discovered:
            self.discover()

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        if isinstance(exc, SkillRegistryError):
            return str(exc)
        if exc.__class__.__name__ == "ValidationError":
            return "SKILL.md metadata does not match the Agent Skills schema."
        return "Skill could not be discovered because its metadata or files are invalid."


__all__ = [
    "SkillDiscoveryIssue", "SkillNotFoundError", "SkillRegistry", "SkillRegistryError",
    "SkillResourceError", "SkillResourceInfo",
]

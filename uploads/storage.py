"""Private local object storage with safe keys and atomic promotion."""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Protocol
from uuid import UUID


ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "webp"}
_KEY_RE = re.compile(r"^objects/[0-9a-f-]{36}\.(pdf|png|jpg|jpeg|webp)$")


class ResourceTooLarge(Exception):
    """An incoming stream exceeded the configured byte limit."""


@dataclass(frozen=True)
class StagedObject:
    path: Path
    size: int
    sha256: str


class ResourceStorage(Protocol):
    """Backend contract implemented by local storage today and object storage later."""

    def stage(self, source: BinaryIO, max_bytes: int) -> StagedObject: ...
    def promote(self, staged: StagedObject, resource_id: str, extension: str) -> str: ...
    def open(self, key: str) -> BinaryIO: ...
    def delete(self, key: str) -> None: ...
    def discard(self, staged: StagedObject) -> None: ...
    def cleanup_incomplete(self) -> int: ...


class LocalResourceStorage:
    """Local private storage; keys are backend-neutral and safe for future S3 use."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.temp_dir = self.root / ".tmp"
        self.objects_dir = self.root / "objects"
        self.temp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.objects_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            os.chmod(self.root, 0o700)
            os.chmod(self.temp_dir, 0o700)
            os.chmod(self.objects_dir, 0o700)

    def stage(self, source: BinaryIO, max_bytes: int) -> StagedObject:
        """Copy to a private temporary file while enforcing size and computing SHA-256."""
        source.seek(0)
        descriptor, name = tempfile.mkstemp(prefix="upload-", suffix=".part", dir=self.temp_dir)
        temp_path = Path(name)
        size = 0
        digest = hashlib.sha256()
        try:
            with os.fdopen(descriptor, "wb") as target:
                while True:
                    chunk = source.read(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise ResourceTooLarge()
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if size == 0:
                raise ValueError("The uploaded file is empty.")
            return StagedObject(temp_path, size, digest.hexdigest())
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

    def promote(self, staged: StagedObject, resource_id: str, extension: str) -> str:
        """Atomically move a validated temporary file to a generated object key."""
        parsed_id = str(UUID(resource_id))
        suffix = extension.lower().lstrip(".")
        if suffix not in ALLOWED_EXTENSIONS:
            raise ValueError("Unsupported resource extension")
        key = f"objects/{parsed_id}.{suffix}"
        destination = self._resolve(key, must_exist=False)
        if destination.exists():
            raise FileExistsError("Generated resource identifier already exists")
        os.replace(staged.path, destination)
        if os.name != "nt":
            os.chmod(destination, 0o600)
        return key

    def path_for(self, key: str) -> Path:
        """Resolve a database key without allowing traversal or symlink escapes."""
        path = self._resolve(key, must_exist=True)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError("Resource object is unavailable")
        return path

    def open(self, key: str) -> BinaryIO:
        """Open a validated private object for authenticated streaming."""
        return self.path_for(key).open("rb")

    def delete(self, key: str) -> None:
        """Delete one generated object key only."""
        path = self._resolve(key, must_exist=False)
        if path.is_symlink():
            path.unlink(missing_ok=True)
        else:
            path.unlink(missing_ok=True)

    def discard(self, staged: StagedObject) -> None:
        """Remove an incomplete or rejected upload."""
        try:
            staged.path.resolve().relative_to(self.temp_dir.resolve())
        except ValueError:
            return
        staged.path.unlink(missing_ok=True)

    def cleanup_incomplete(self, max_age_seconds: int = 3600) -> int:
        """Remove stale temporary uploads without racing an active worker."""
        removed = 0
        cutoff = time.time() - max(60, max_age_seconds)
        for path in self.temp_dir.glob("upload-*.part"):
            try:
                if path.stat().st_mtime <= cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
        return removed

    def _resolve(self, key: str, *, must_exist: bool) -> Path:
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise ValueError("Invalid resource storage key")
        posix = PurePosixPath(key)
        if posix.is_absolute() or ".." in posix.parts:
            raise ValueError("Invalid resource storage key")
        candidate = (self.root / Path(*posix.parts)).resolve(strict=must_exist)
        try:
            candidate.relative_to(self.root)
        except ValueError:
            raise ValueError("Invalid resource storage key") from None
        return candidate

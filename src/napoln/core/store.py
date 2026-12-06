"""Content-addressed store operations.

The store lives at ~/.napoln/store/ and holds immutable upstream snapshots
of skills, identified by {version}-{hash-prefix}/.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from napoln.core.hasher import hash_skill
from napoln.core.home import NAPOLN_DIR
from napoln.core.safepath import check_hash, check_install_id, check_ref, ensure_within
from napoln.errors import StoreError, UnsafePathError

_ENTRY_NAME_RE = re.compile(r".+-[0-9a-f]{7,64}")
_MAX_ENTRY_NAME_LENGTH = 250


def get_store_dir(napoln_home: Path) -> Path:
    """Return the store directory path, creating it if needed."""
    store = napoln_home / "store"
    store.mkdir(parents=True, exist_ok=True)
    return store


def entry_dir_name(version: str, content_hash: str) -> str:
    """Return the store directory name for a version and content hash.

    A '/' in a branch version is written as '%2F', so every store entry is a
    single directory directly under its skill's directory.
    """
    return f"{version.replace('/', '%2F')}-{content_hash}"


def _entry_path(store: Path, skill_name: str, version: str, content_hash: str) -> Path:
    """Build {store}/{skill_name}/{entry_dir_name} from checked parts.

    Raises:
        UnsafePathError: If a part is unsafe or the result resolves outside the store.
    """
    check_install_id(skill_name)
    check_ref(version, "version")
    check_hash(content_hash)
    path = store / skill_name / entry_dir_name(version, content_hash)
    return ensure_within(store, path, "store path")


def _hash_skill(skill_dir: Path, skill_name: str) -> str:
    """Hash a skill directory, raising StoreError for names or trees it cannot hash."""
    try:
        return hash_skill(skill_dir)
    except UnicodeEncodeError as e:
        raise StoreError(
            f"Cannot store {skill_name}: a file name is not valid UTF-8",
            cause=str(e),
            fix="Rename the file so its name is valid UTF-8.",
        ) from e
    except RecursionError as e:
        raise StoreError(
            f"Cannot store {skill_name}: its directory tree is too deeply nested",
            cause=str(e),
            fix="Flatten the skill's directory structure.",
        ) from e


def store_skill(
    skill_dir: Path, skill_name: str, version: str, napoln_home: Path
) -> tuple[Path, str]:
    """Store a skill in the content-addressed store.

    Copies the skill directory into the store at:
        {napoln_home}/store/{skill_name}/{version}-{hash_prefix}/

    If the exact same version+hash already exists, this is a no-op.

    Args:
        skill_dir: Path to the skill directory to store.
        skill_name: Name of the skill.
        version: Version string.
        napoln_home: Path to the napoln home directory.

    Returns:
        Tuple of (store_path, hash_prefix).

    Raises:
        StoreError: If an existing entry is corrupt or a file name is not valid UTF-8.
        UnsafePathError: If the name or version is not safe to use in a path.
    """
    content_hash = _hash_skill(skill_dir, skill_name)
    store_path = _entry_path(napoln_home / "store", skill_name, version, content_hash)
    if len(store_path.name) > _MAX_ENTRY_NAME_LENGTH:
        raise UnsafePathError(
            f"Invalid version {version!r}",
            cause=f"its store directory name is longer than {_MAX_ENTRY_NAME_LENGTH} characters",
            fix="Use a shorter version or branch name.",
        )
    get_store_dir(napoln_home)

    if store_path.exists():
        # Already stored — verify integrity
        existing_hash = _hash_skill(store_path, skill_name)
        if existing_hash != content_hash:
            raise StoreError(
                f"Store corruption detected for {skill_name}/{store_path.name}",
                cause=f"Expected hash {content_hash}, got {existing_hash}",
                fix="Run `napoln config doctor` to diagnose and repair.",
            )
        return store_path, content_hash

    # Create parent and copy to a temp dir first (pseudo-atomic)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = store_path.parent / f".{store_path.name}.tmp"
    try:
        if temp_path.exists():
            shutil.rmtree(temp_path)
        shutil.copytree(str(skill_dir), str(temp_path))

        # Remove provenance file if it was copied from a previous placement
        napoln_file = temp_path / NAPOLN_DIR
        if napoln_file.exists():
            napoln_file.unlink()

        # Atomic rename
        temp_path.rename(store_path)
    except RecursionError as e:
        raise StoreError(
            f"Cannot store {skill_name}: its directory tree is too deeply nested",
            cause=str(e),
            fix="Flatten the skill's directory structure.",
        ) from e
    finally:
        if temp_path.exists():
            shutil.rmtree(temp_path, ignore_errors=True)

    return store_path, content_hash


def get_stored_skill(
    skill_name: str, version: str, content_hash: str, napoln_home: Path
) -> Path | None:
    """Look up a stored skill by name, version, and hash.

    Returns:
        Path to the stored skill directory, or None if not found.

    Raises:
        UnsafePathError: If the name, version, or hash is not safe to use in a path.
    """
    store = get_store_dir(napoln_home)
    store_path = _entry_path(store, skill_name, version, content_hash)
    if len(store_path.name) <= _MAX_ENTRY_NAME_LENGTH and store_path.exists():
        return store_path
    if "/" in version:
        legacy = ensure_within(
            store, store / skill_name / f"{version}-{content_hash}", "store path"
        )
        if len(legacy.name) <= _MAX_ENTRY_NAME_LENGTH and legacy.exists():
            return legacy
    return None


def list_stored_versions(skill_name: str, napoln_home: Path) -> list[tuple[str, str, Path]]:
    """List all stored versions of a skill.

    Returns:
        List of (version, hash_prefix, path) tuples.

    Raises:
        UnsafePathError: If the name is not safe to use in a path.
    """
    store = get_store_dir(napoln_home)
    skill_store = ensure_within(store, store / check_install_id(skill_name), "store path")
    if not skill_store.exists():
        return []

    versions = []
    for entry in sorted(skill_store.iterdir()):
        if entry.is_dir() and "-" in entry.name and not entry.name.startswith("."):
            parts = entry.name.rsplit("-", 1)
            if len(parts) == 2:
                versions.append((parts[0].replace("%2F", "/"), parts[1], entry))
    return versions


def iter_store_entries(napoln_home: Path) -> list[Path]:
    """Return every store entry directory, sorted, without following symlinks.

    Only directories named `<version>-<hash>` directly under a skill's
    directory count as entries. Anything else is skipped, including nested
    directories that older versions created for branch names with '/'.
    """
    store = napoln_home / "store"
    if not store.is_dir():
        return []
    entries: list[Path] = []
    for skill_dir in sorted(store.iterdir()):
        if skill_dir.is_symlink() or not skill_dir.is_dir():
            continue
        for entry in sorted(skill_dir.iterdir()):
            if entry.is_symlink() or not entry.is_dir() or entry.name.startswith("."):
                continue
            if _ENTRY_NAME_RE.fullmatch(entry.name):
                entries.append(entry)
    return entries


def verify_store_entry(store_path: Path) -> bool:
    """Verify a store entry's integrity by re-hashing.

    Returns:
        True if the hash matches, False if corrupted.
    """
    dir_name = store_path.name
    if "-" not in dir_name:
        return False
    expected_hash = dir_name.rsplit("-", 1)[1]
    actual_hash = hash_skill(store_path)
    return actual_hash == expected_hash

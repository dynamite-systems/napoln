"""Reflink/copy placement with fallback.

Primary: reflink (copy-on-write) via the `reflink` package.
Fallback: full copy via shutil.copy2 if reflink is unavailable.
"""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from napoln.core.home import NAPOLN_DIR
from napoln.core._version import __version__
from napoln.errors import PlacementError


def _reflink_copy(src: Path, dst: Path) -> None:
    """Attempt a reflink (copy-on-write) clone of a single file.

    Every reflink failure is raised as OSError so callers fall back to a copy.
    The reflink package raises a bare ``Exception`` for errno values it does not
    map, such as ENOTSUP from clonefile on non-APFS macOS volumes. Other
    subclasses of ``Exception`` outside its documented failure modes still
    propagate.

    Raises:
        PlacementError: If a path is not valid UTF-8. A copy could not be
            recorded in provenance either, so nothing is placed.
    """
    try:
        import reflink as reflink_mod
    except ImportError:
        raise OSError("reflink not available")

    try:
        from reflink.error import ReflinkImpossibleError

        _reflink_errors = (OSError, NotImplementedError, ReflinkImpossibleError)
    except ImportError:
        _reflink_errors = (OSError, NotImplementedError)

    try:
        reflink_mod.reflink(str(src), str(dst))
    except _reflink_errors:
        raise OSError("reflink not supported")
    except UnicodeEncodeError as e:
        raise PlacementError(
            f"Cannot place {src.name}: the path is not valid UTF-8",
            cause=str(e),
            fix="Install from a path whose name is valid UTF-8.",
        ) from e
    except Exception as e:
        if type(e) is not Exception:
            raise
        raise OSError(f"reflink failed: {e}") from e


def clone_file(src: Path, dst: Path) -> str:
    """Clone a file using reflink with copy fallback.

    Args:
        src: Source file path.
        dst: Destination file path.

    Returns:
        "clone" if reflink succeeded, "copy" if fallback was used.
    """
    try:
        _reflink_copy(src, dst)
        return "clone"
    except OSError:
        shutil.copy2(str(src), str(dst))
        return "copy"


def place_skill(store_path: Path, target_dir: Path) -> str:
    """Place a skill from the store to a target directory.

    All files from store_path are cloned/copied to target_dir.
    The link mode is determined by the first file and used consistently.

    Args:
        store_path: Path to the skill in the content-addressed store.
        target_dir: Path to the target agent skill directory.

    Returns:
        "clone" or "copy" depending on the link mode used.

    Raises:
        PlacementError: If placement fails due to filesystem issues.
    """
    try:
        if target_dir.exists():
            shutil.rmtree(target_dir)
    except OSError as e:
        raise PlacementError(
            f"Failed to remove existing placement directory: {target_dir}",
            cause=str(e),
            fix="Check file permissions and ensure no other process is using the directory.",
        ) from e

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise PlacementError(
            f"Failed to create placement directory: {target_dir}",
            cause=str(e),
            fix="Check parent directory permissions.",
        ) from e

    link_mode: str | None = None

    for src_file in sorted(store_path.rglob("*")):
        if src_file.is_file():
            rel = src_file.relative_to(store_path)
            dst_file = target_dir / rel
            try:
                dst_file.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                raise PlacementError(
                    f"Failed to create directory: {dst_file.parent}",
                    cause=str(e),
                    fix="Check parent directory permissions.",
                ) from e
            mode = clone_file(src_file, dst_file)
            if link_mode is None:
                link_mode = mode
                # If first file failed reflink, don't try again
                if mode == "copy":
                    _use_copy_only(store_path, target_dir, rel)
                    return "copy"

    return link_mode or "copy"


def _use_copy_only(store_path: Path, target_dir: Path, already_copied: Path) -> None:
    """Copy remaining files after reflink fallback was triggered."""
    for src_file in sorted(store_path.rglob("*")):
        if src_file.is_file():
            rel = src_file.relative_to(store_path)
            if rel == already_copied:
                continue
            dst_file = target_dir / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(src_file), str(dst_file))


def write_provenance(
    target_dir: Path,
    source: str,
    version: str,
    store_hash: str,
    link_mode: str,
) -> None:
    """Write the napoln provenance file to a placement.

    An existing provenance symlink is replaced rather than written through.

    Raises:
        PlacementError: If the provenance cannot be encoded, such as a source
            path containing non-UTF-8 bytes.
    """
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    provenance = (
        f'source = "{source}"\n'
        f'version = "{version}"\n'
        f'store_hash = "{store_hash}"\n'
        f'link_mode = "{link_mode}"\n'
        f'installed = "{now}"\n'
        f'napoln_version = "{__version__}"\n'
    )
    provenance_path = target_dir / NAPOLN_DIR
    if provenance_path.is_symlink():
        provenance_path.unlink()
    try:
        provenance_path.write_text(provenance)
    except UnicodeEncodeError as e:
        raise PlacementError(
            f"Cannot write provenance for {target_dir}",
            cause=str(e),
            fix="Install from a path whose name is valid UTF-8.",
        ) from e


def restore_placement(
    store_path: Path,
    placement_path: Path,
    source: str,
    version: str,
    store_hash: str,
) -> str | None:
    """Place a skill from the store if the placement doesn't already exist.

    Returns the link mode ("clone" or "copy") if placed, or None if already present.
    """
    if placement_path.exists():
        return None

    link_mode = place_skill(store_path, placement_path)
    write_provenance(placement_path, source, version, store_hash, link_mode)
    return link_mode

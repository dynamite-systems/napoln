"""Skill name namespacing for collision avoidance."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from napoln.core.manifest import Manifest, SkillEntry
from napoln.core.resolver import ResolvedSource, SourceType, parse_source
from napoln.core.safepath import ensure_within
from napoln.errors import ResolverError, UnsafePathError

_UNSAFE_NAMESPACE_CHARS = re.compile(r"[^A-Za-z0-9._+-]")


@dataclass(frozen=True)
class InstallIdResolution:
    """Outcome of resolving a `(manifest, resolved_source, upstream_name)` triple
    to the install id used as the manifest's primary key and placement directory.

    `existing` is set when this exact source already has an entry in the manifest
    (under any id), or when a skill of the same upstream name from the same git
    repo does and its recorded path no longer holds a skill (the skill moved
    within its repo). The caller can short-circuit
    re-installs by checking `existing.source`, `existing.version` and
    `existing.store_hash`.

    `collision_with` is set when the upstream name is already taken in the
    manifest by a *different* source — the install id was namespaced and the
    field carries the conflicting source for messaging.
    """

    install_id: str
    existing: SkillEntry | None
    collision_with: str | None


def resolve_install_id(
    manifest: Manifest, resolved: ResolvedSource, upstream_name: str
) -> InstallIdResolution:
    """Decide what install id to use when installing `resolved` as `upstream_name`.

    Four cases:
      1. This exact source is already recorded under some id → reuse that id,
         return its `existing` entry so the caller can detect a no-op re-install.
      2. A skill with the same upstream name from the same git repo is recorded
         under some id, and its recorded path no longer holds a skill in the
         checkout → it moved within the repo; reuse that id and entry.
      3. The upstream name is taken by a different source → namespace the install
         id and report the conflicting source via `collision_with`. If that
         namespaced id is also taken, a short hash of the source is added to
         the namespace.

    Raises:
        ResolverError: If every hashed namespace for the source is taken.
      4. None of the above → install id equals `upstream_name`.
    """
    for install_id, entry in manifest.skills.items():
        if entry.source == resolved.source_id and entry.name == upstream_name:
            return InstallIdResolution(install_id, entry, None)

    for install_id, entry in manifest.skills.items():
        if entry.name == upstream_name and _moved_within_repo(entry.source, resolved):
            return InstallIdResolution(install_id, entry, None)

    conflict = manifest.skills.get(upstream_name)
    if conflict is not None and conflict.source != resolved.source_id:
        install_id = namespace_for(resolved, upstream_name)
        if install_id in manifest.skills:
            namespace, _, name = install_id.rpartition(":")
            digest = hashlib.sha256(resolved.source_id.encode("utf-8", "replace")).hexdigest()
            candidates = (f"{namespace}-{digest[:size]}:{name}" for size in range(7, 65))
            install_id = next((c for c in candidates if c not in manifest.skills), "")
            if not install_id:
                raise ResolverError(
                    f"Cannot choose an install id for '{upstream_name}' from {resolved.source_id}",
                    cause="every namespaced id for this source is already in the manifest",
                    fix="Install it under another name with --name.",
                )
        return InstallIdResolution(install_id, None, conflict.source)

    return InstallIdResolution(upstream_name, None, None)


def _moved_within_repo(source: str, resolved: ResolvedSource) -> bool:
    """Whether manifest `source` is in the same git repo as `resolved` and its path
    no longer holds a skill in the checkout `resolved` came from."""
    if resolved.source_type != SourceType.GIT or resolved.parsed is None:
        return False
    try:
        parsed = parse_source(source)
    except ResolverError:
        return False
    if parsed.source_type != SourceType.GIT:
        return False
    if (parsed.host, parsed.owner, parsed.repo) != (
        resolved.parsed.host,
        resolved.parsed.owner,
        resolved.parsed.repo,
    ):
        return False
    repo_id = f"{parsed.host}/{parsed.owner}/{parsed.repo}"
    checkout = resolved.skill_dir
    for _ in Path(resolved.source_id.removeprefix(repo_id).strip("/")).parts:
        checkout = checkout.parent
    old_path = (
        source.removeprefix(repo_id).strip("/") if source.startswith(repo_id) else parsed.path
    )
    try:
        old_skill_md = ensure_within(
            checkout, checkout / old_path / "SKILL.md", "recorded skill path"
        )
    except UnsafePathError:
        return False
    return not old_skill_md.is_file()


def namespace_for(resolved: ResolvedSource, skill_name: str) -> str:
    """Compute a deterministic namespaced skill name.

    Used when a skill name already exists in the target manifest under a
    different source. The namespace is derived from the source identity, not
    the skill name, so the same source always produces the same namespace.

    Format:
        git    -> "<owner>.<repo>:<skill_name>"
        local  -> "<parent-dir-name>:<skill_name>"

    Characters that are not safe in a path component are replaced with '-',
    and leading '.', '+' and '-' are dropped, so the namespace is always safe.
    """
    if resolved.source_type == SourceType.GIT and resolved.parsed is not None:
        namespace = f"{resolved.parsed.owner}.{resolved.parsed.repo}"
    elif resolved.source_type == SourceType.LOCAL:
        # No parent segment available — use the skill dir name itself as a
        # last-resort namespace. Better than producing "<empty>:<name>".
        namespace = Path(resolved.source_id).parent.name or Path(resolved.source_id).name
    else:
        # Defensive fallback for any future source_type. Should be unreachable today.
        namespace = resolved.source_id.replace("/", ".").replace(":", "")
    return f"{_safe_namespace(namespace)}:{skill_name}"


def _safe_namespace(namespace: str) -> str:
    """Replace characters that are unsafe in a path component, keeping the result non-empty."""
    return _UNSAFE_NAMESPACE_CHARS.sub("-", namespace).lstrip(".+-") or "_"

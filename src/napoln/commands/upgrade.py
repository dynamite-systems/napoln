"""napoln upgrade — Upgrade one or all skills."""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import cast

from napoln import output
from napoln.core import linker, manifest, merger, parking, store
from napoln.core.home import get_napoln_home
from napoln.core.resolver import (
    ParsedSource,
    ResolvedSource,
    SourceType,
    check_project_source,
    parse_source,
    resolve_git,
    resolve_local,
)
from napoln.errors import (
    PlacementError,
    ResolverError,
    SourcePathNotFoundError,
    StoreError,
    UnsafePathError,
)


def run_upgrade(
    name: str | None = None,
    version_constraint: str | None = None,
    agent_ids: list[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
    scope: str = "global",
    project_root: Path | None = None,
    allow_outside_sources: bool = False,
) -> int:
    """Execute the upgrade command.

    Args:
        allow_outside_sources: Allow local sources in the project manifest
            that resolve outside the project.

    Returns:
        Exit code (0=success, 1=error, 2=conflicts).
    """
    import os

    napoln_home = get_napoln_home()
    home = Path(os.environ.get("HOME", Path.home()))
    manifest_path = manifest.get_manifest_path(napoln_home, scope, project_root)
    mf = manifest.read_manifest(manifest_path, project_root if scope == "project" else None)

    if not mf.skills:
        output.info("No skills installed.")
        return 0

    skills_to_upgrade = [name] if name else list(mf.skills.keys())
    exit_code = 0

    if dry_run:
        output.dry_run_header()

    for skill_name in skills_to_upgrade:
        if skill_name not in mf.skills:
            output.error(f"Skill '{skill_name}' is not installed.")
            exit_code = 1
            continue

        entry = mf.skills[skill_name]
        code = _upgrade_skill(
            skill_name,
            entry,
            napoln_home,
            home,
            mf,
            manifest_path,
            version_constraint,
            agent_ids,
            dry_run,
            force,
            scope,
            project_root,
            allow_outside_sources,
            named=name is not None,
        )
        if code > exit_code:
            exit_code = code

    if dry_run:
        output.dry_run_footer()

    return exit_code


def _upgrade_skill(
    skill_name: str,
    entry: manifest.SkillEntry,
    napoln_home: Path,
    home: Path,
    mf: manifest.Manifest,
    manifest_path: Path,
    version_constraint: str | None,
    agent_ids: list[str] | None,
    dry_run: bool,
    force: bool,
    scope: str,
    project_root: Path | None,
    allow_outside_sources: bool = False,
    named: bool = False,
) -> int:
    """Upgrade a single skill. Returns exit code.

    A skill that is off for any agent is skipped, because the manifest holds
    one version for all of them. That is an error if the user named the skill.
    """
    try:
        placement_paths = manifest.check_entry(skill_name, entry, home, scope, project_root)
        off = parking.off_agents(placement_paths)
        if off:
            message = (
                f"'{skill_name}' is off for {parking.agent_names(off)}, so it was not upgraded"
            )
            if named:
                output.error(message, fix=parking.on_hint(skill_name, scope))
                return 1
            output.info(message)
            return 0
        outside = None
        if scope == "project" and project_root is not None:
            outside = check_project_source(
                skill_name, entry.source, project_root, allow_outside_sources
            )
    except UnsafePathError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1
    if outside is not None:
        output.warning(f"Using local source outside the project for '{skill_name}': {outside}")

    if entry.source == "bundled":
        output.info(f"Cannot upgrade '{skill_name}': unsupported source type.")
        return 0

    source = entry.source
    # Resolve new version from source
    try:
        parsed = parse_source(entry.source, project_root if scope == "project" else None)
        if version_constraint:
            parsed.version = version_constraint

        resolved: ResolvedSource
        if parsed.source_type == SourceType.LOCAL:
            resolved = resolve_local(parsed)
        elif parsed.source_type == SourceType.GIT:
            cache_dir = napoln_home / "cache"
            # Without --version, stay on the branch the skill was installed
            # from; the manifest source carries no @ref, only entry.version.
            try:
                result = resolve_git(parsed, cache_dir, installed_ref=entry.version)
            except SourcePathNotFoundError:
                # The skill moved within its repo; look it up by name instead.
                result = _rediscover_moved_skill(
                    parsed, cache_dir, entry.name or skill_name, entry.version, scope
                )
                source = result.source_id
            # resolve_git can return a list for multi-skill repos;
            # during upgrade the manifest source already has a path,
            # so we always expect a single result.
            if isinstance(result, list):
                result_list = cast(list[ResolvedSource], result)
                match = [r for r in result_list if r.skill_name == skill_name]
                if not match:
                    output.error(f"Skill '{skill_name}' not found in resolved sources.")
                    return 1
                resolved = match[0]
            else:
                resolved = result
        else:
            output.info(f"Cannot upgrade '{skill_name}': unsupported source type.")
            return 0
    except (ResolverError, UnsafePathError) as e:
        output.error(f"Failed to resolve update for '{skill_name}': {e}", cause=e.cause, fix=e.fix)
        return 1

    if resolved.notice:
        output.info(resolved.notice)
    if source != entry.source:
        output.info(f"'{skill_name}' moved upstream: {entry.source} → {source}")

    # Check if there's actually a new version
    from napoln.core.hasher import hash_skill

    new_hash = hash_skill(resolved.skill_dir)
    if new_hash == entry.store_hash and not force:
        output.info(f"'{skill_name}' is already up to date (v{entry.version}).")
        if source != entry.source and not dry_run:
            entry.source = source
            manifest.write_manifest(mf, manifest_path)
        return 0

    new_version = resolved.version

    if dry_run:
        output.would(f"upgrade '{skill_name}' from v{entry.version} to v{new_version}")

    # Store new version
    if not dry_run:
        try:
            new_store_path, new_content_hash = store.store_skill(
                resolved.skill_dir, skill_name, new_version, napoln_home
            )
        except (StoreError, UnsafePathError, OSError) as e:
            output.error(f"Failed to store '{skill_name}' v{new_version}: {e}")
            return 1
    else:
        new_content_hash = new_hash
        output.would(f"store '{skill_name}' v{new_version}")

    # Get old store base
    try:
        old_store = store.get_stored_skill(skill_name, entry.version, entry.store_hash, napoln_home)
    except UnsafePathError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1

    # Merge/replace placements
    agents_to_upgrade = agent_ids if agent_ids else list(entry.agents.keys())
    has_conflicts = False

    for agent_id in agents_to_upgrade:
        if agent_id not in entry.agents:
            continue

        placement = entry.agents[agent_id]
        placement_path = placement_paths[agent_id]
        placement_conflicted = False

        replace = force or not old_store or not placement_path.exists()
        if dry_run:
            if replace:
                output.would(f"replace placement at {placement_path}")
            else:
                output.would(f"merge changes into {placement_path}")
            continue

        updated: list[str] = []
        conflicted: list[str] = []
        try:
            if replace or old_store is None:
                # Force or no base for merge — full replace
                linker.place_skill(new_store_path, placement_path)
            else:
                # Three-way merge
                updated, conflicted = merger.merge_skill(placement_path, old_store, new_store_path)
        except (PlacementError, UnsafePathError, OSError) as e:
            output.error(f"Failed to update '{skill_name}' at {placement_path}: {e}")
            return 1

        if replace:
            output.success(f"Replaced '{skill_name}' at {placement_path}")
        elif conflicted:
            has_conflicts = True
            placement_conflicted = True
            output.warning(
                f"Conflicts in '{skill_name}' at {placement_path}: " + ", ".join(conflicted)
            )
        elif updated:
            output.success(
                f"Merged '{skill_name}' at {placement_path} ({len(updated)} files updated)"
            )
        else:
            output.info(f"No changes needed for '{skill_name}' at {placement_path}")

        # Only update provenance for clean placements
        if not placement_conflicted:
            try:
                linker.write_provenance(
                    placement_path,
                    source,
                    new_version,
                    new_content_hash,
                    placement.link_mode,
                )
            except (PlacementError, OSError) as e:
                output.error(f"Failed to write provenance for '{skill_name}': {e}")
                return 1

    if not dry_run:
        if has_conflicts:
            # Keep old version in manifest so re-running upgrade works.
            # The new version is in the store for the next merge attempt.
            output.warning(
                f"'{skill_name}' upgraded with conflicts. "
                f"Resolve them, then run `napoln upgrade {skill_name}` again."
            )
        else:
            entry.source = source
            entry.version = new_version
            entry.store_hash = new_content_hash
            from napoln.core.manifest import now_iso

            entry.updated = now_iso()
            manifest.write_manifest(mf, manifest_path)
            output.success(f"Upgraded '{skill_name}' to v{new_version}")

    return 2 if has_conflicts else 0


def _rediscover_moved_skill(
    parsed: ParsedSource,
    cache_dir: Path,
    upstream_name: str,
    installed_ref: str,
    scope: str,
) -> ResolvedSource:
    """Find a skill by name anywhere in its repo after its recorded path vanished.

    Raises ResolverError unless exactly one skill directory matches.
    """
    recorded_path = parsed.path
    repo_source = f"{parsed.host}/{parsed.owner}/{parsed.repo}"
    flags = (" -p" if scope == "project" else "") + (
        f" --version {shlex.quote(parsed.version)}" if parsed.version else ""
    )
    not_found = ResolverError(
        f"Path '{recorded_path}' does not exist in the repository "
        f"and no skill named '{upstream_name}' was found elsewhere in it",
        fix=f"Check the repository, then re-add the skill:\n  napoln add {repo_source}/<path>{flags}",
    )
    parsed.path = ""
    try:
        result = resolve_git(
            parsed, cache_dir, skill_filter=upstream_name, installed_ref=installed_ref
        )
    except ResolverError:
        raise not_found
    if isinstance(result, list):
        candidates = cast(list[ResolvedSource], result)
        paths = "\n".join(f"  napoln add {shlex.quote(r.source_id)}{flags}" for r in candidates)
        raise ResolverError(
            f"Path '{recorded_path}' does not exist in the repository "
            f"and {len(candidates)} skills named '{upstream_name}' were found elsewhere in it",
            fix=f"Re-add the skill from the intended location:\n{paths}",
        )
    if result.source_id == repo_source or result.skill_dir.name != upstream_name:
        raise not_found
    return result

"""napoln install — Restore skill placements from manifests."""

from __future__ import annotations

from pathlib import Path

from napoln import output
from napoln.core import linker, manifest, parking, resolver
from napoln.core.home import NAPOLN_DIR, get_napoln_home
from napoln.errors import ManifestError, NapolnError, PlacementError, UnsafePathError


def _sync_manifest(
    mf: manifest.Manifest,
    scope: str,
    dry_run: bool,
    project_root: Path | None = None,
    allow_outside_sources: bool = False,
) -> tuple[int, int]:
    """Sync placements for a single manifest.

    For a project manifest, local sources must stay inside the project
    unless allow_outside_sources is set.

    Returns:
        (synced_count, error_count)
    """
    synced = 0
    errors = 0
    napoln_home = get_napoln_home()
    home = Path.home()

    for skill_name, entry in sorted(mf.skills.items()):
        try:
            placement_paths = manifest.check_entry(skill_name, entry, home, scope, project_root)
            off = parking.off_agents(placement_paths)
            if off:
                output.info(f"'{skill_name}' is off for {parking.agent_names(off)}; left off")
                placement_paths = {a: p for a, p in placement_paths.items() if a not in off}
                if not placement_paths:
                    continue
            outside = None
            if scope == "project" and project_root is not None:
                outside = resolver.check_project_source(
                    skill_name, entry.source, project_root, allow_outside_sources
                )
        except UnsafePathError as e:
            output.error(str(e), cause=e.cause, fix=e.fix)
            errors += 1
            continue
        if outside is not None:
            output.warning(f"Using local source outside the project for '{skill_name}': {outside}")

        try:
            store_path = resolver.ensure_stored(
                skill_name,
                entry.version,
                entry.store_hash,
                entry.source,
                napoln_home,
                project_root if scope == "project" else None,
            )
        except UnsafePathError as e:
            output.error(str(e), cause=e.cause, fix=e.fix)
            errors += 1
            continue
        except (NapolnError, OSError):
            output.warning(
                f"Cannot restore '{skill_name}' — source unavailable. Run `napoln add` to re-fetch."
            )
            errors += 1
            continue

        for placement_path in placement_paths.values():
            if dry_run:
                if not placement_path.exists():
                    output.would(f"place '{skill_name}' at {placement_path}")
                    synced += 1
            else:
                try:
                    result = linker.restore_placement(
                        store_path, placement_path, entry.source, entry.version, entry.store_hash
                    )
                    if result is not None:
                        output.success(f"Restored '{skill_name}' to {placement_path}")
                        synced += 1
                except (PlacementError, OSError) as e:
                    output.error(f"Failed to restore '{skill_name}' to {placement_path}: {e}")
                    errors += 1

    return synced, errors


def _report_sync(scope: str, total: int, synced: int, errors: int) -> None:
    """Print the summary line for one manifest."""
    if errors:
        output.warning(f"{scope.capitalize()} skills: {synced} restored, {errors} failed")
    elif synced:
        output.success(f"Synced {total} {scope} skills ({synced} restored)")
    else:
        output.success(f"Synced {total} {scope} skills (all up to date)")


def run_install(
    project_only: bool = False,
    global_only: bool = False,
    dry_run: bool = False,
    allow_outside_sources: bool = False,
) -> int:
    """Execute the install command.

    Syncs both global and project manifests by default.

    Args:
        allow_outside_sources: Allow local sources in the project manifest
            that resolve outside the project.

    Returns:
        Exit code (0=success, 1=errors).
    """
    napoln_home = get_napoln_home()

    if dry_run:
        output.dry_run_header()

    total_synced = 0
    total_errors = 0
    total_skills = 0

    # Global manifest
    if not project_only:
        global_path = manifest.get_manifest_path(napoln_home)
        global_mf = manifest.read_manifest(global_path)
        if global_mf.skills:
            synced, errors = _sync_manifest(global_mf, "global", dry_run)
            total_synced += synced
            total_errors += errors
            total_skills += len(global_mf.skills)
            if not dry_run:
                _report_sync("global", len(global_mf.skills), synced, errors)

    # Project manifest
    if not global_only:
        project_root = Path.cwd()
        project_path = project_root / NAPOLN_DIR / "manifest.toml"
        try:
            use_project = project_path.exists() and not manifest.is_global_manifest(
                napoln_home, project_root
            )
        except ManifestError as e:
            output.error(str(e), cause=e.cause, fix=e.fix)
            total_errors += 1
            use_project = False
        if use_project:
            project_mf = manifest.read_manifest(project_path, project_root)
            if project_mf.skills:
                synced, errors = _sync_manifest(
                    project_mf, "project", dry_run, project_root, allow_outside_sources
                )
                total_synced += synced
                total_errors += errors
                total_skills += len(project_mf.skills)
                if not dry_run:
                    _report_sync("project", len(project_mf.skills), synced, errors)

    if total_skills == 0:
        output.info("No manifests found.")

    if dry_run:
        output.dry_run_footer()

    return 1 if total_errors > 0 else 0

"""napoln install — Restore skill placements from manifests."""

from __future__ import annotations

from pathlib import Path

from napoln import output
from napoln.core import linker, manifest, resolver
from napoln.core.home import NAPOLN_DIR, get_napoln_home
from napoln.errors import NapolnError, PlacementError, UnsafePathError


def _sync_manifest(
    mf: manifest.Manifest,
    scope: str,
    dry_run: bool,
    project_root: Path | None = None,
) -> tuple[int, int]:
    """Sync placements for a single manifest.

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
        except UnsafePathError as e:
            output.error(str(e), cause=e.cause, fix=e.fix)
            errors += 1
            continue

        try:
            store_path = resolver.ensure_stored(
                skill_name, entry.version, entry.store_hash, entry.source, napoln_home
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


def run_install(
    project_only: bool = False,
    global_only: bool = False,
    dry_run: bool = False,
) -> int:
    """Execute the install command.

    Syncs both global and project manifests by default.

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
                if synced > 0:
                    output.success(
                        f"Synced {len(global_mf.skills)} global skills ({synced} restored)"
                    )
                else:
                    output.success(f"Synced {len(global_mf.skills)} global skills (all up to date)")

    # Project manifest
    if not global_only:
        project_path = Path.cwd() / NAPOLN_DIR / "manifest.toml"
        if project_path.exists():
            project_mf = manifest.read_manifest(project_path)
            if project_mf.skills:
                synced, errors = _sync_manifest(project_mf, "project", dry_run, Path.cwd())
                total_synced += synced
                total_errors += errors
                total_skills += len(project_mf.skills)
                if not dry_run:
                    if synced > 0:
                        output.success(
                            f"Synced {len(project_mf.skills)} project skills ({synced} restored)"
                        )
                    else:
                        output.success(
                            f"Synced {len(project_mf.skills)} project skills (all up to date)"
                        )

    if total_skills == 0:
        output.info("No manifests found.")

    if dry_run:
        output.dry_run_footer()

    return 1 if total_errors > 0 else 0

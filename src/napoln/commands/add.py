"""napoln add — Install a skill from a git source or local path."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from napoln import output
from napoln.core import agents as agents_mod
from napoln.core import linker, manifest, parking, store, validator
from napoln.core.home import ensure_napoln_dirs, get_napoln_home
from napoln.core.naming import resolve_install_id
from napoln.core.resolver import (
    ParsedSource,
    ResolvedSource,
    SourceType,
    extract_description,
    resolve_version,
    parse_source,
    resolve_git,
    resolve_local,
)
from napoln.core.safepath import check_install_id, check_ref, check_tree
from napoln.errors import (
    ManifestError,
    MultipleSkillsError,
    PlacementError,
    ResolverError,
    StoreError,
    UnsafePathError,
)
from napoln.prompts import SkillChoice, pick_skills


def run_add(
    source: str,
    agent_ids: list[str] | None = None,
    version_constraint: str | None = None,
    scope: str = "global",
    project_root: Path | None = None,
    skill_name_override: str | None = None,
    skill_filter: str | None = None,
    dry_run: bool = False,
) -> int:
    """Execute the add command.

    Args:
        skill_filter: '--skill' value. '*' = all, 'name' = specific, None = single/error.

    Returns:
        Exit code (0=success, 1=error, 2=warnings).
    """
    napoln_home: Path = get_napoln_home()
    home: Path = Path.home()

    _ensure_initialized(napoln_home)

    try:
        parsed: ParsedSource = parse_source(source)
    except ResolverError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1

    resolved_result: ResolvedSource | list[ResolvedSource] | None
    try:
        match parsed.source_type:
            case SourceType.REGISTRY:
                output.error(
                    "Registry sources are not yet available.",
                    fix=f"Use a git source instead:\n  napoln add github.com/owner/{source}",
                )
                return 1
            case SourceType.LOCAL:
                resolved_result = resolve_local(parsed)
                resolved_result.source_id = manifest.source_record(
                    resolved_result.source_id, scope, project_root
                )
            case SourceType.GIT:
                if version_constraint:
                    parsed.version = version_constraint
                resolved_result = resolve_git(
                    parsed, napoln_home / "cache", skill_filter=skill_filter
                )
            case _:
                output.error(f"Unknown source type: {parsed.source_type}")
                return 1
    except MultipleSkillsError as e:
        # Interactive picker for multi-skill repos
        resolved_result = _pick_from_multi_skill_repo(
            e, parsed, source, version_constraint, napoln_home
        )
        if resolved_result is None:
            return 1
    except (ResolverError, UnsafePathError) as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1

    # Normalize to a list. ty's isinstance narrowing on a `T | list[T]` union
    # leaves a quirky intersection, so cast through after the runtime check.
    resolved_list: list[ResolvedSource]
    if isinstance(resolved_result, list):
        resolved_list = cast(list[ResolvedSource], resolved_result)
    else:
        resolved_list = [resolved_result]

    if resolved_list and resolved_list[0].notice:
        output.info(resolved_list[0].notice)

    # Detect agents — prefer configured defaults over auto-detection
    default_agent_ids: list[str] = agents_mod.load_default_agent_ids(napoln_home)
    agent_configs: list[agents_mod.AgentConfig]
    try:
        agent_configs = agents_mod.resolve_agents(
            agent_ids, home, project_root, scope, default_agent_ids=default_agent_ids
        )
    except ValueError as e:
        output.error(str(e))
        return 1

    if not agent_configs:
        output.error(
            "No agents detected.",
            fix="Specify agents with --agents, e.g.:\n  napoln add <source> --agents claude-code,pi",
        )
        return 1

    # If the user has multiple agents installed but never configured defaults,
    # nudge them toward `napoln setup` so they don't keep spray-installing.
    if agent_ids is None and not default_agent_ids and scope == "global" and len(agent_configs) > 1:
        output.info(
            f"Installing to all {len(agent_configs)} detected agents. "
            "Run `napoln setup` to choose defaults."
        )

    if dry_run:
        output.dry_run_header()

    # Install bootstrap skill on first run
    try:
        _install_bootstrap_skill(napoln_home, home, agent_configs, scope, project_root, dry_run)
    except UnsafePathError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1

    # Load manifest once
    manifest_path: Path = manifest.get_manifest_path(napoln_home, scope, project_root)
    mf: manifest.Manifest = manifest.read_manifest(
        manifest_path, project_root if scope == "project" else None
    )

    # Show summary when installing multiple skills
    if len(resolved_list) > 1 and not dry_run:
        skill_names = [r.skill_name or r.skill_dir.name for r in resolved_list]
        agent_names = [a.display_name for a in agent_configs]
        output.install_summary(skill_names, agent_names, scope)

    # Install each skill
    worst_exit = 0
    installed_count = 0
    for resolved in resolved_list:
        skill_name = skill_name_override or resolved.skill_name or resolved.skill_dir.name
        code = _install_single_skill(
            resolved,
            skill_name,
            agent_configs,
            napoln_home,
            home,
            scope,
            project_root,
            mf,
            manifest_path,
            dry_run,
        )
        if code > worst_exit:
            worst_exit = code
        if code != 1:
            installed_count += 1

    if dry_run and installed_count:
        output.would("update manifest")
        output.dry_run_footer()

    if len(resolved_list) > 1 and not dry_run and installed_count:
        output.success(f"Installed {installed_count} skill(s) from {source}")

    return worst_exit


def _ensure_initialized(napoln_home: Path) -> None:
    """Ensure napoln home directory structure exists."""
    ensure_napoln_dirs(napoln_home)

    config_path = napoln_home / "config.toml"
    if not config_path.exists():
        import tomli_w

        config = {
            "napoln": {
                "default_agents": [],
                "default_scope": "global",
            },
            "telemetry": {
                "enabled": False,
                "anonymous_id": "",
            },
        }
        config_path.write_text(tomli_w.dumps(config))


def _install_bootstrap_skill(
    napoln_home: Path,
    home: Path,
    agent_configs: list[agents_mod.AgentConfig],
    scope: str,
    project_root: Path | None,
    dry_run: bool = False,
) -> None:
    """Install the napoln-manage bootstrap skill if not already installed."""
    manifest_path = manifest.get_manifest_path(napoln_home, scope, project_root)
    mf = manifest.read_manifest(manifest_path, project_root if scope == "project" else None)

    if "napoln-manage" in mf.skills:
        return

    # Find bundled skill
    skill_dir = Path(__file__).parent.parent / "skills" / "napoln-manage"
    if not skill_dir.exists() or not (skill_dir / "SKILL.md").exists():
        return

    if dry_run:
        output.would("install bootstrap skill 'napoln-manage'")
        return

    # Store it
    store_path, content_hash = store.store_skill(skill_dir, "napoln-manage", "0.1.0", napoln_home)

    # Place it
    placements_map = agents_mod.deduplicate_placements(
        agent_configs, "napoln-manage", home, scope, project_root
    )
    if any(parking.is_off(target_path) for target_path in placements_map):
        return
    agent_placements: dict[str, manifest.AgentPlacement] = {}

    for target_path, path_agents in placements_map.items():
        link_mode = linker.place_skill(store_path, target_path)
        linker.write_provenance(target_path, "bundled", "0.1.0", content_hash, link_mode)
        for agent in path_agents:
            agent_placements[agent.id] = manifest.AgentPlacement(
                path=manifest.placement_record(target_path, scope, project_root),
                link_mode=link_mode,
                scope=scope,
            )

    mf = manifest.add_skill_to_manifest(
        mf, "napoln-manage", "bundled", "0.1.0", content_hash, agent_placements
    )
    manifest.write_manifest(mf, manifest_path)


def _install_single_skill(
    resolved: ResolvedSource,
    skill_name: str,
    agent_configs: list[agents_mod.AgentConfig],
    napoln_home: Path,
    home: Path,
    scope: str,
    project_root: Path | None,
    mf: manifest.Manifest,
    manifest_path: Path,
    dry_run: bool,
) -> int:
    """Install a single resolved skill. Returns exit code."""
    # Validate
    result = validator.validate_skill(resolved.skill_dir)
    exit_code = 0

    if not result.is_valid:
        for err in result.errors:
            output.error(err.message)
        if not result.name:
            output.error(f"Cannot install '{skill_name}': skill has no valid name.")
            return 1

    if result.has_warnings:
        for warn in result.warnings:
            output.warning(warn.message)
        exit_code = 2

    version: str = resolved.version
    upstream_name: str = skill_name

    try:
        resolution = resolve_install_id(mf, resolved, upstream_name)
    except ResolverError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1
    install_id: str = resolution.install_id

    try:
        off = (
            parking.off_agents(
                parking.placement_paths(install_id, resolution.existing, home, scope, project_root)
            )
            if resolution.existing is not None
            else []
        )
    except UnsafePathError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1

    if resolution.existing is not None:
        if (
            resolution.existing.source == resolved.source_id
            and resolution.existing.version == version
            and resolution.existing.store_hash
        ):
            output.info(f"'{install_id}' v{version} is already installed.")
            if off:
                output.info(
                    f"It is off for {parking.agent_names(off)}. "
                    f"{parking.on_hint(install_id, scope)}"
                )
            return 0
        if off:
            output.error(
                f"'{install_id}' is already installed and is off for {parking.agent_names(off)}",
                fix=parking.on_hint(install_id, scope),
            )
            return 1
    elif resolution.collision_with is not None:
        output.info(
            f"Skill name collision detected. "
            f"Installing as '{install_id}' to avoid conflict with "
            f"skill from {resolution.collision_with}."
        )

    try:
        check_install_id(install_id)
        check_ref(version, "version")
        placements_map = agents_mod.deduplicate_placements(
            agent_configs, install_id, home, scope, project_root
        )
        for target_path in placements_map:
            if parking.is_off(target_path):
                output.error(
                    f"A copy of '{install_id}' that was turned off is still at "
                    f"{parking.parked_path(target_path)}",
                    fix="Move or delete it, then run the command again.",
                )
                return 1
    except UnsafePathError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return 1

    if dry_run:
        output.would(f"store skill '{install_id}' v{version}")
        for target_path, path_agents in placements_map.items():
            agent_names = ", ".join(a.display_name for a in path_agents)
            output.would(f"place '{install_id}' in {target_path} ({agent_names})")
        return exit_code

    # Store
    try:
        store_path, content_hash = store.store_skill(
            resolved.skill_dir, install_id, version, napoln_home
        )
    except (StoreError, UnsafePathError, OSError) as e:
        output.error(f"Failed to store skill '{install_id}': {e}")
        return 1

    # Place
    agent_placements: dict[str, manifest.AgentPlacement] = {}

    for target_path, path_agents in placements_map.items():
        try:
            link_mode = linker.place_skill(store_path, target_path)
            linker.write_provenance(
                target_path, resolved.source_id, version, content_hash, link_mode
            )
            output.success(f"Placed '{install_id}' in {target_path} ({link_mode})")
            for agent in path_agents:
                agent_placements[agent.id] = manifest.AgentPlacement(
                    path=manifest.placement_record(target_path, scope, project_root),
                    link_mode=link_mode,
                    scope=scope,
                )
        except (PlacementError, OSError) as e:
            output.error(f"Failed to place '{install_id}' for {path_agents[0].display_name}: {e}")
            return 1

    # Update manifest
    manifest.add_skill_to_manifest(
        mf,
        install_id,
        resolved.source_id,
        version,
        content_hash,
        agent_placements,
        name=upstream_name,
    )
    manifest.write_manifest(mf, manifest_path)
    output.success(f"Added '{install_id}' v{version}")

    return exit_code


def _pick_from_multi_skill_repo(
    err: MultipleSkillsError,
    parsed: ParsedSource,
    source: str,
    version_constraint: str | None,
    napoln_home: Path,
) -> list[ResolvedSource] | None:
    """Show an interactive picker for multi-skill repos.

    Returns a list of ResolvedSource, or None if the user cancels.
    """

    if err.notice:
        output.info(err.notice)
    try:
        for skill_dir in err.skill_dirs:
            check_tree(err.repo_dir, skill_dir)
    except UnsafePathError as e:
        output.error(str(e), cause=e.cause, fix=e.fix)
        return None
    output.info(f"Found {len(err.skill_dirs)} skills in {source}")

    # Collect sources already recorded in any reachable manifest so we can
    # flag matching entries in the picker as installed.
    installed_sources: set[str] = set()
    for scope, root in (("global", None), ("project", Path.cwd())):
        mf_path = manifest.get_manifest_path(napoln_home, scope, root)
        if not mf_path.exists():
            continue
        try:
            mf = manifest.read_manifest(mf_path)
        except ManifestError:
            continue
        for entry in mf.skills.values():
            installed_sources.add(entry.source)

    source_id = f"{parsed.host}/{parsed.owner}/{parsed.repo}" if parsed.host else source

    choices = []
    for sd in sorted(err.skill_dirs, key=lambda d: d.name):
        rel = sd.relative_to(err.repo_dir)
        sid = f"{source_id}/{rel}" if str(rel) != "." else source_id
        choices.append(
            SkillChoice(
                name=sd.name,
                description=extract_description(sd),
                path=sd,
                installed=sid in installed_sources,
            )
        )

    selected = pick_skills(choices)
    if not selected:
        output.info("No skills selected.")
        return None

    # Resolve the git ref for version
    ref = parsed.version or version_constraint or ""

    results = []
    for choice in selected:
        try:
            version = resolve_version(choice.path, ref, err.repo_dir)
        except UnsafePathError as e:
            output.error(str(e), cause=e.cause, fix=e.fix)
            return None
        rel = choice.path.relative_to(err.repo_dir)
        sid = f"{source_id}/{rel}" if str(rel) != "." else source_id
        results.append(
            ResolvedSource(
                source_type=SourceType.GIT,
                source_id=sid,
                skill_dir=choice.path,
                version=version,
                cleanup=False,
                skill_name=choice.name,
                parsed=parsed,
            )
        )

    return results

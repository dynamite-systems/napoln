"""napoln off / napoln on — Hide installed skills from agents, and bring them back."""

from __future__ import annotations

import os
from pathlib import Path

from napoln import output
from napoln.core import manifest, parking
from napoln.core.agents import AGENTS
from napoln.core.home import get_napoln_home
from napoln.errors import PlacementError, UnsafePathError


def run_off(
    names: list[str],
    agent_ids: list[str] | None = None,
    scope: str = "global",
    project_root: Path | None = None,
    dry_run: bool = False,
) -> int:
    """Turn skills off.

    Args:
        names: Install ids of the skills.
        agent_ids: Only turn off these agents' placements.
        scope: "global" or "project".
        project_root: Project root for project scope.
        dry_run: Show what would happen without applying.

    Returns:
        Exit code (0=success, 1=error, 2=an agent can still see a skill
        through a copy that this command does not manage).
    """
    return _run(names, agent_ids, scope, project_root, dry_run, turn_on=False)


def run_on(
    names: list[str],
    agent_ids: list[str] | None = None,
    scope: str = "global",
    project_root: Path | None = None,
    dry_run: bool = False,
) -> int:
    """Turn skills back on. Takes the same arguments as run_off.

    Returns:
        Exit code (0=success, 1=error).
    """
    return _run(names, agent_ids, scope, project_root, dry_run, turn_on=True)


def _run(
    names: list[str],
    agent_ids: list[str] | None,
    scope: str,
    project_root: Path | None,
    dry_run: bool,
    turn_on: bool,
) -> int:
    for agent_id in agent_ids or []:
        if agent_id not in AGENTS:
            output.error(f"Unknown agent: {agent_id}. Available: {', '.join(AGENTS)}")
            return 1

    manifest_path = manifest.get_manifest_path(get_napoln_home(), scope, project_root)
    mf = manifest.read_manifest(manifest_path, project_root if scope == "project" else None)

    if dry_run:
        output.dry_run_header()
    exit_code = 0
    for name in names:
        if name not in mf.skills:
            output.error(f"'{name}' is not installed.", fix="Run `napoln list` to see names.")
            exit_code = 1
            continue
        try:
            code = _switch(name, mf.skills[name], agent_ids, scope, project_root, dry_run, turn_on)
        except (PlacementError, UnsafePathError) as e:
            output.error(str(e), cause=e.cause, fix=e.fix)
            code = 1
        if code and exit_code != 1:
            exit_code = code
    if dry_run:
        output.dry_run_footer()
    return exit_code


def _switch(
    name: str,
    entry: manifest.SkillEntry,
    agent_ids: list[str] | None,
    scope: str,
    project_root: Path | None,
    dry_run: bool,
    turn_on: bool,
) -> int:
    """Turn one skill off or on. Everything is checked before anything moves.

    Raises:
        PlacementError: If the skill cannot be turned off or on.
        UnsafePathError: If a manifest path is not safe.
    """
    home = Path.home()
    word = "on" if turn_on else "off"
    paths = parking.placement_paths(name, entry, home, scope, project_root)
    selected = list(dict.fromkeys(agent_ids or paths))
    not_installed = [a for a in selected if a not in paths]
    if not_installed or not selected:
        raise PlacementError(
            f"'{name}' is not installed for {parking.agent_names(not_installed) or 'any agent'}"
        )

    moves: dict[Path, Path] = {}
    for agent_id in selected:
        path = paths[agent_id]
        parking.check_no_conflict(path)
        if parking.is_off(path):
            if turn_on:
                moves.setdefault(parking.location(path), path)
        elif not os.path.lexists(path):
            raise PlacementError(
                f"'{name}' is missing at {path}",
                fix="Run `napoln install` to restore it.",
            )
        elif not turn_on:
            moves.setdefault(parking.location(path), path)

    if not moves:
        output.info(f"'{name}' is already {word} for {parking.agent_names(selected)}")
        return 0

    _check_other_agents(
        name, paths, selected, set(moves), scope, project_root, turn_on, bool(agent_ids)
    )

    for path in moves.values():
        if dry_run:
            output.would(f"turn {word} '{name}' at {path}")
        elif turn_on:
            parking.turn_on(path)
        else:
            parking.turn_off(path)
    if not dry_run:
        output.success(f"Turned {word} '{name}' for {parking.agent_names(selected)}")

    if turn_on:
        return 0
    return _warn_still_visible(name, selected, set(moves), project_root)


def _check_other_agents(
    name: str,
    paths: dict[str, Path],
    selected: list[str],
    moved: set[Path],
    scope: str,
    project_root: Path | None,
    turn_on: bool,
    explicit: bool,
) -> None:
    """Refuse to affect an agent the user did not name, and mention shared folders.

    Raises:
        PlacementError: If the skill is installed for another agent that would
            be affected, or a named agent would still see it elsewhere.
    """
    word = "on" if turn_on else "off"
    readers = parking.find_readers(name, Path.home(), scope, project_root)
    others = [a for a in readers if a not in selected]

    def refuse(message: str, needed: list[str]) -> PlacementError:
        flags = f"{' -p' if scope == 'project' else ''} --agents {','.join([*selected, *needed])}"
        return PlacementError(message, fix=f"Run `napoln {word} {name}{flags}`.")

    affected = []
    for agent_id in others:
        if turn_on:
            changes = any(parking.location(p) in moved for p in readers[agent_id])
        else:
            before = parking.still_visible(readers[agent_id], set())
            changes = bool(before) and not parking.still_visible(readers[agent_id], moved)
        if changes:
            affected.append(agent_id)

    sharing = [
        a
        for a in paths
        if a not in selected
        and (parking.location(paths[a]) in moved or (a in affected and not turn_on))
    ]
    if sharing:
        raise refuse(
            f"Turning '{name}' {word} for {parking.agent_names(selected)} would also turn it "
            f"{word} for {parking.agent_names(sharing)}, which uses the same folder",
            sharing,
        )

    if turn_on:
        for agent_id in selected:
            target = parking.link_target_off(paths[agent_id])
            if target is not None and parking.location(target) not in moved:
                owners = [
                    a for a in paths if parking.location(paths[a]) == parking.location(target)
                ]
                raise refuse(
                    f"'{name}' for {parking.agent_names([agent_id])} is a link to {target}, "
                    "which is off too",
                    owners,
                )
    else:
        for agent_id in selected:
            seen = {parking.location(p) for p in parking.still_visible(readers[agent_id], moved)}
            owners = [a for a in paths if parking.location(paths[a]) in seen]
            if owners:
                raise refuse(
                    f"{parking.agent_names([agent_id])} also reads the copy of '{name}' "
                    f"installed for {parking.agent_names(owners)}, so it would still see it",
                    owners,
                )

    untracked = [a for a in affected if a not in sharing]
    if untracked and explicit:
        output.info(f"This folder is also read by {parking.agent_names(untracked)}")


def _warn_still_visible(
    name: str, selected: list[str], moved: set[Path], project_root: Path | None
) -> int:
    """Warn about copies that napoln did not turn off, in either scope.

    Returns:
        2 if a selected agent can still see the skill, otherwise 0.
    """
    root = project_root or Path.cwd()
    found: dict[Path, tuple[Path, list[str]]] = {}
    for scope in ("global", "project"):
        readers = parking.find_readers(name, Path.home(), scope, root)
        for agent_id in selected:
            for path in parking.still_visible(readers.get(agent_id, []), moved):
                _, seen_by = found.setdefault(parking.location(path), (path, []))
                if agent_id not in seen_by:
                    seen_by.append(agent_id)
    for path, seen_by in found.values():
        output.warning(f"{parking.agent_names(seen_by)} can still see '{name}' at {path}")
    return 2 if found else 0

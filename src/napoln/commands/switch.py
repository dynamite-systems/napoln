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

    readers = parking.find_readers(name, home, scope, project_root)
    _check_other_agents(name, paths, selected, readers, scope, turn_on)
    if turn_on:
        _check_link_targets(name, paths, selected, set(moves))
    if agent_ids:
        untracked = [
            a for a in readers if a not in paths and parking.view_changes(readers[a], set(moves))
        ]
        if untracked:
            output.info(f"This folder is also read by {parking.agent_names(untracked)}")
    still_visible = {} if turn_on else _find_visible(name, selected, set(moves), project_root)

    for path in moves.values():
        if dry_run:
            output.would(f"turn {word} '{name}' at {path}")
        elif turn_on:
            parking.turn_on(path)
        else:
            parking.turn_off(path)
    if not dry_run:
        output.success(f"Turned {word} '{name}' for {parking.agent_names(selected)}")

    for path, seen_by in still_visible.items():
        output.warning(f"{parking.agent_names(seen_by)} can still see '{name}' at {path}")
    return 2 if still_visible else 0


def _check_other_agents(
    name: str,
    paths: dict[str, Path],
    selected: list[str],
    readers: dict[str, list[Path]],
    scope: str,
    turn_on: bool,
) -> None:
    """Check that the selected agents can be switched without any others.

    Raises:
        PlacementError: If other installed agents must be switched as well.
    """
    group = list(selected)
    while more := parking.agents_to_include(paths, group, readers, turn_on):
        group += more
    others = group[len(selected) :]
    if others:
        word = "on" if turn_on else "off"
        flag = " -p" if scope == "project" else ""
        raise PlacementError(
            f"'{name}' cannot be turned {word} for {parking.agent_names(selected)} only",
            cause=f"it shares files with {parking.agent_names(others)}",
            fix=f"Run `napoln {word} {name}{flag} --agents {','.join(group)}`.",
        )


def _check_link_targets(
    name: str, paths: dict[str, Path], selected: list[str], moved: set[Path]
) -> None:
    """Check that no selected placement is a link to something that stays off.

    Raises:
        PlacementError: If a link would be turned on without its target.
    """
    for agent_id in selected:
        for target in parking.link_chain(paths[agent_id]):
            if target not in moved and parking.is_off(target):
                raise PlacementError(
                    f"'{name}' for {parking.agent_names([agent_id])} is a link to {target}, "
                    "which is off too",
                    fix="Turn that skill on first.",
                )


def _find_visible(
    name: str, selected: list[str], moved: set[Path], project_root: Path | None
) -> dict[Path, list[str]]:
    """Return copies in either scope that agents will still see, and which agents."""
    found: dict[Path, list[str]] = {}
    for scope in ("global", "project"):
        readers = parking.find_readers(name, Path.home(), scope, project_root or Path.cwd())
        for agent_id in selected:
            for path in readers.get(agent_id, []):
                if parking.is_visible(path, moved):
                    seen_by = found.setdefault(parking.location(path), [])
                    if agent_id not in seen_by:
                        seen_by.append(agent_id)
    return found

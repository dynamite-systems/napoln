"""Turn a placement off by moving it out of the agent's skills directory.

Agents scan their skills directories recursively, so a renamed folder inside
one is still found. A skill that is off is parked in a directory next to the
skills directory instead: `~/.claude/skills/x` moves to
`~/.claude/.skills.napoln-off/x`. The move is a single rename, so the parked
folder is the original one, with its edits, file modes, and links.

The parked copy is the only record that a placement is off. The manifest does
not change, and an interrupted command leaves every placement either on or off.
"""

from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path

from napoln.core.agents import AGENTS, check_placement_path
from napoln.core.manifest import SkillEntry
from napoln.errors import PlacementError, UnsafePathError


def location(path: Path) -> Path:
    """Return path with symlinks in its parent resolved, but not path itself.

    Two placements with the same location are the same folder on disk.
    """
    return path.parent.resolve() / path.name


def parked_path(placement: Path) -> Path:
    """Return where a placement is kept while it is off.

    Raises:
        UnsafePathError: If the parking directory is a symlink, for example
            one committed to a project.
    """
    root = placement.parent.resolve()
    parking = root.parent / f".{root.name}.napoln-off"
    if parking.is_symlink():
        raise UnsafePathError(
            f"Invalid directory for skills that are off: {parking}",
            cause="it is a symlink",
            fix="Remove the symlink, then run the command again.",
        )
    return parking / placement.name


def is_off(placement: Path) -> bool:
    """Return True if a placement has a parked copy."""
    return os.path.lexists(parked_path(placement))


def placement_paths(
    install_id: str, entry: SkillEntry, home: Path, scope: str, project_root: Path | None
) -> dict[str, Path]:
    """Return an entry's placement paths by agent id, without following them.

    A placement that is a symlink to another skills directory is allowed,
    because turning a skill off or on moves the link and not its target.

    Raises:
        UnsafePathError: If a path is not in a skills directory for the scope.
    """
    return {
        agent_id: check_placement_path(
            placement.path, install_id, home, scope, project_root, follow=False
        )
        for agent_id, placement in entry.agents.items()
    }


def off_agents(paths: dict[str, Path]) -> list[str]:
    """Return the agent ids whose placement is off."""
    return [agent_id for agent_id, path in paths.items() if is_off(path)]


def agent_names(agent_ids: list[str]) -> str:
    """Return display names for agent ids, separated by commas."""
    return ", ".join(AGENTS[a].display_name if a in AGENTS else a for a in agent_ids)


def on_hint(install_id: str, scope: str) -> str:
    """Return the advice to turn a skill on first."""
    flag = " -p" if scope == "project" else ""
    return f"Turn it on first with `napoln on {install_id}{flag}`."


def check_no_conflict(placement: Path) -> None:
    """Check that a placement is not both parked and present.

    Raises:
        PlacementError: If something now sits where the parked copy came from.
    """
    if is_off(placement) and os.path.lexists(placement):
        raise PlacementError(
            f"'{placement.name}' is off, but there is also something at {placement}",
            cause=f"the copy that was turned off is at {parked_path(placement)}",
            fix="Move or delete one of the two, then run the command again.",
        )


def find_readers(
    install_id: str, home: Path, scope: str, project_root: Path | None
) -> dict[str, list[Path]]:
    """Return every path where each agent looks for a skill in one scope."""
    base = project_root if scope == "project" and project_root is not None else home
    return {
        agent.id: [base / directory / install_id for directory in agent.read_dirs(scope)]
        for agent in AGENTS.values()
    }


def link_chain(path: Path) -> list[Path]:
    """Return the location of path and of every link target it leads to.

    Links are followed as if everything that is off were back in place.
    """
    chain: list[Path] = []
    current = location(path)
    while current not in chain:
        chain.append(current)
        held = _held_at(current)
        if held.is_symlink():
            current = location(current.parent / os.readlink(held))
    return chain


def is_visible(path: Path, changed: set[Path]) -> bool:
    """Return True if a skill can be read at path.

    Args:
        path: Where an agent looks for the skill.
        changed: Locations to treat as switched, from on to off or off to on.
    """
    chain = link_chain(path)
    if any(_is_hidden(place) != (place in changed) for place in chain):
        return False
    return (_held_at(chain[-1]) / "SKILL.md").is_file()


def agents_to_include(
    paths: dict[str, Path], selected: list[str], readers: dict[str, list[Path]], turn_on: bool
) -> list[str]:
    """Return the other installed agents that must be switched with the selected ones.

    An agent is included if the switch would change whether it sees the skill,
    or if a selected agent reads or links to its copy.
    """
    changed = {location(paths[a]) for a in selected if is_off(paths[a]) == turn_on}
    chains = [
        link_chain(path)
        for agent_id in selected
        for path in ([paths[agent_id]] if turn_on else readers[agent_id])
    ]
    needed = {place for chain in chains if turn_on or changed.isdisjoint(chain) for place in chain}
    return [
        agent_id
        for agent_id, path in paths.items()
        if agent_id not in selected
        and is_off(path) == turn_on
        and (location(path) in changed | needed or view_changes(readers[agent_id], changed))
    ]


def view_changes(paths: list[Path], changed: set[Path]) -> bool:
    """Return True if an agent reading paths would gain or lose the skill."""
    before = any(is_visible(path, set()) for path in paths)
    return before != any(is_visible(path, changed) for path in paths)


def turn_off(placement: Path) -> None:
    """Move a placement to its parking directory.

    Raises:
        PlacementError: If the placement cannot be moved. It is left in place.
    """
    parked = parked_path(placement)
    ignore = parked.parent / ".gitignore"
    try:
        parked.parent.mkdir(exist_ok=True)
        if not os.path.lexists(ignore):
            ignore.write_text("*\n", encoding="utf-8")
    except OSError as e:
        raise PlacementError(f"Could not create {parked.parent}", cause=str(e)) from e
    try:
        _move(placement, parked)
    finally:
        _remove_if_empty(parked.parent)


def turn_on(placement: Path) -> None:
    """Move a parked placement back to where it was.

    Raises:
        PlacementError: If the placement cannot be moved. It stays parked.
    """
    parked = parked_path(placement)
    try:
        placement.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise PlacementError(f"Could not create {placement.parent}", cause=str(e)) from e
    _move(parked, placement)
    _remove_if_empty(parked.parent)


def delete(placement: Path) -> Path:
    """Delete a placement, on or off, and return the path it was deleted from."""
    held = parked_path(placement) if is_off(placement) else placement
    if held.is_symlink() or not held.is_dir():
        held.unlink()
    else:
        shutil.rmtree(held)
    if held != placement:
        _remove_if_empty(held.parent)
    return held


def _is_hidden(place: Path) -> bool:
    return is_off(place) and not os.path.lexists(place)


def _held_at(place: Path) -> Path:
    return parked_path(place) if _is_hidden(place) else place


def _move(src: Path, dst: Path) -> None:
    try:
        os.rename(src, dst)
    except OSError as e:
        cause = str(e)
        if e.errno == errno.EXDEV:
            cause = f"{src.parent} is on a different filesystem from {dst.parent}"
        raise PlacementError(f"Could not move {src} to {dst}", cause=cause) from e


def _remove_if_empty(parking: Path) -> None:
    """Remove a parking directory that holds nothing but its .gitignore."""
    try:
        if [path.name for path in parking.iterdir()] == [".gitignore"]:
            (parking / ".gitignore").unlink()
            parking.rmdir()
    except OSError:
        return

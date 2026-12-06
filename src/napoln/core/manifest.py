"""Manifest TOML read/write.

The manifest tracks installed skills, versions, and placements.
Located at ~/.napoln/manifest.toml (global) or .napoln/manifest.toml (project).
"""

from __future__ import annotations

import os
import tomllib
import uuid
from datetime import datetime, timezone
from pathlib import Path

import tomli_w
from pydantic import BaseModel, Field, ValidationError

from napoln.core.agents import check_placement_path
from napoln.core.home import NAPOLN_DIR
from napoln.core.safepath import check_hash, check_install_id, check_ref, relative_to_root
from napoln.errors import ManifestError


SCHEMA_VERSION = 1


class AgentPlacement(BaseModel):
    """A skill placement for a specific agent.

    In a project manifest, `path` is relative to the project root. In the
    global manifest it is absolute or starts with '~'.
    """

    path: str
    link_mode: str  # "clone" or "copy"
    scope: str  # "global" or "project"


class SkillEntry(BaseModel):
    """A skill entry in the manifest.

    The dict key in `Manifest.skills` is the *install id* — a unique,
    filesystem-safe string used for the placement directory and as the
    manifest's primary key. For non-colliding installs it equals `name`;
    for collisions it is namespaced (e.g. `obra.superpowers:writing-skills`).

    `name` is the upstream skill name from SKILL.md frontmatter. Two entries
    can share the same `name` if they came from different sources.

    The install id is the canonical installed identity; `name` is kept for
    traceability only. See "Skill Identity" in ARCHITECTURE.md.
    """

    source: str
    version: str
    store_hash: str
    installed: str  # ISO-8601
    updated: str  # ISO-8601
    name: str = ""  # upstream name; back-filled from dict key when absent
    agents: dict[str, AgentPlacement] = Field(default_factory=dict)


class Manifest(BaseModel):
    """The complete manifest structure."""

    # `schema` is reserved on pydantic's BaseModel; the TOML key remains
    # `schema` (constructed by hand in write_manifest), the attribute is renamed.
    schema_version: int = SCHEMA_VERSION
    skills: dict[str, SkillEntry] = Field(default_factory=dict)


def now_iso() -> str:
    """Return current UTC time as ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _table(value: object, path: Path, key: str) -> dict:
    """Return value if it is a TOML table, otherwise raise ManifestError."""
    if not isinstance(value, dict):
        raise ManifestError(
            f"Could not read manifest: {path}",
            cause=f"`{key}` must be a table, not {type(value).__name__}",
            fix="Check the file for syntax errors or run `napoln config doctor`.",
        )
    return value


def placement_record(path: Path, scope: str = "global", project_root: Path | None = None) -> str:
    """Return a placement path in the form the manifest stores it.

    Project placements are stored relative to the project root, so the
    manifest works wherever the project is checked out.
    """
    if scope == "project" and project_root is not None:
        return path.relative_to(project_root).as_posix()
    return str(path)


def source_record(source: str, scope: str = "global", project_root: Path | None = None) -> str:
    """Return a source in the form the manifest stores it.

    In a project manifest, a local source inside the project is stored
    relative to the project root, such as './skills/my-skill'. Other
    sources are returned unchanged.
    """
    if scope != "project" or project_root is None or not Path(source).is_absolute():
        return source
    relative = relative_to_root(Path(source), project_root)
    if relative is None:
        return source
    return "." if relative == Path(".") else f"./{relative.as_posix()}"


def _relative_to_project(path: str, project_root: Path) -> str:
    """Return an absolute placement path inside project_root as a relative one.

    Older project manifests stored absolute paths. Paths outside the project
    are returned unchanged so that checking them reports the problem.
    """
    absolute = Path(path)
    if not absolute.is_absolute():
        return path
    relative = relative_to_root(absolute, project_root)
    return path if relative is None else relative.as_posix()


def read_manifest(path: Path, project_root: Path | None = None) -> Manifest:
    """Read a manifest file.

    Args:
        path: Path to the manifest TOML file.
        project_root: For a project manifest, the project root. Absolute
            placement paths and local sources inside it are read as
            relative paths.

    Returns:
        Manifest object.

    Raises:
        ManifestError: If the file cannot be read or parsed.
    """
    if not path.exists():
        return Manifest()

    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        raise ManifestError(
            f"Could not read manifest: {path}",
            cause=str(e),
            fix="Check the file for syntax errors or run `napoln config doctor`.",
        ) from e

    manifest = Manifest()
    manifest.schema_version = _table(data.get("napoln", {}), path, "napoln").get(
        "schema", SCHEMA_VERSION
    )

    try:
        for name, raw_skill in _table(data.get("skills", {}), path, "skills").items():
            skill_data = _table(raw_skill, path, f"skills.{name}")
            agents = {}
            raw_agents = _table(skill_data.get("agents", {}), path, f"skills.{name}.agents")
            for agent_id, raw_agent in raw_agents.items():
                agent_data = _table(raw_agent, path, f"skills.{name}.agents.{agent_id}")
                placement = agent_data.get("path", "")
                if project_root is not None and isinstance(placement, str):
                    placement = _relative_to_project(placement, project_root)
                agents[agent_id] = AgentPlacement(
                    path=placement,
                    link_mode=agent_data.get("link_mode", "copy"),
                    scope=agent_data.get("scope", "global"),
                )

            source = skill_data.get("source", "")
            if project_root is not None and isinstance(source, str):
                source = source_record(source, "project", project_root)
            manifest.skills[name] = SkillEntry(
                source=source,
                version=skill_data.get("version", ""),
                store_hash=skill_data.get("store_hash", ""),
                installed=skill_data.get("installed", ""),
                updated=skill_data.get("updated", ""),
                # Back-fill upstream name from the dict key for manifests written
                # before the `name` field existed. Correct for non-collision case.
                name=skill_data.get("name", name),
                agents=agents,
            )
    except ValidationError as e:
        raise ManifestError(
            f"Could not read manifest: {path}",
            cause="; ".join(
                f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()
            ),
            fix="Check the file for syntax errors or run `napoln config doctor`.",
        ) from e

    return manifest


def write_manifest(manifest: Manifest, path: Path) -> None:
    """Write a manifest to a TOML file.

    Args:
        manifest: Manifest object to write.
        path: Path to write the manifest to.
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    data: dict = {
        "napoln": {"schema": manifest.schema_version},
        "skills": {},
    }

    for name, entry in sorted(manifest.skills.items()):
        skill_data: dict = {
            "source": entry.source,
            "version": entry.version,
            "store_hash": entry.store_hash,
            "installed": entry.installed,
            "updated": entry.updated,
        }
        # Only emit `name` when it diverges from the install id (i.e. for a
        # namespaced collision). Keeps non-colliding manifests free of noise.
        if entry.name and entry.name != name:
            skill_data["name"] = entry.name

        if entry.agents:
            agents_data: dict = {}
            for agent_id, placement in sorted(entry.agents.items()):
                agents_data[agent_id] = {
                    "path": placement.path,
                    "link_mode": placement.link_mode,
                    "scope": placement.scope,
                }
            skill_data["agents"] = agents_data

        data["skills"][name] = skill_data

    serialized = tomli_w.dumps(data)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp_path.write_text(serialized, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def add_skill_to_manifest(
    manifest: Manifest,
    install_id: str,
    source: str,
    version: str,
    store_hash: str,
    agents: dict[str, AgentPlacement],
    name: str | None = None,
) -> Manifest:
    """Add or update a skill in the manifest.

    Args:
        manifest: The current manifest.
        install_id: Unique key for this install (placement-safe; equals `name`
            unless a collision forced namespacing).
        source: Source identifier (git URL, local path).
        version: Version string.
        store_hash: Content hash prefix.
        agents: Dict of agent_id -> AgentPlacement.
        name: Upstream skill name from SKILL.md frontmatter. Defaults to
            `install_id` if omitted (back-compat for callers that don't yet
            distinguish the two).

    Returns:
        Updated manifest.
    """
    now = now_iso()
    upstream = name if name is not None else install_id

    if install_id in manifest.skills:
        entry = manifest.skills[install_id]
        entry.source = source
        entry.version = version
        entry.store_hash = store_hash
        entry.updated = now
        entry.agents.update(agents)
        # Don't overwrite an existing upstream name on update.
        if not entry.name:
            entry.name = upstream
    else:
        manifest.skills[install_id] = SkillEntry(
            source=source,
            version=version,
            store_hash=store_hash,
            installed=now,
            updated=now,
            name=upstream,
            agents=agents,
        )

    return manifest


def remove_skill_from_manifest(
    manifest: Manifest, skill_name: str, agent_ids: list[str] | None = None
) -> Manifest:
    """Remove a skill (or specific agent placements) from the manifest.

    Args:
        manifest: The current manifest.
        skill_name: Name of the skill to remove.
        agent_ids: If specified, only remove these agent placements.
                   If None, remove the entire skill entry.

    Returns:
        Updated manifest.
    """
    if skill_name not in manifest.skills:
        return manifest

    if agent_ids:
        entry = manifest.skills[skill_name]
        for aid in agent_ids:
            entry.agents.pop(aid, None)
        # If no agents left, remove the skill entirely
        if not entry.agents:
            del manifest.skills[skill_name]
    else:
        del manifest.skills[skill_name]

    return manifest


def check_entry(
    install_id: str,
    entry: SkillEntry,
    home: Path,
    scope: str = "global",
    project_root: Path | None = None,
) -> dict[str, Path]:
    """Check a manifest entry's values before any of them are used in a path.

    Returns:
        The entry's placement paths by agent id, with '~' expanded.

    Raises:
        UnsafePathError: If the install id, version, store hash, or a placement
            path is not safe. Placement paths must be inside an agent skills
            directory for the manifest's scope.
    """
    check_install_id(install_id)
    check_ref(entry.version, "version")
    check_hash(entry.store_hash)
    return {
        agent_id: check_placement_path(placement.path, install_id, home, scope, project_root)
        for agent_id, placement in entry.agents.items()
    }


def is_global_manifest(napoln_home: Path, project_root: Path) -> bool:
    """Return True if the project's manifest is napoln's global manifest.

    With the default napoln home, the home directory's project manifest is
    the global manifest. Existing files and directories are compared by
    identity, so different spellings of one path on a case-insensitive
    filesystem still match.

    Raises:
        ManifestError: If either path cannot be resolved.
    """
    project_manifest = get_manifest_path(napoln_home, "project", project_root)
    global_manifest = get_manifest_path(napoln_home)
    try:
        for a, b in (
            (project_manifest, global_manifest),
            (project_manifest.parent, global_manifest.parent),
        ):
            if a.exists() and b.exists():
                return a.samefile(b)
        return project_manifest.resolve() == global_manifest.resolve()
    except (OSError, RuntimeError) as e:
        raise ManifestError(
            f"Could not resolve the project manifest: {project_manifest}",
            cause=str(e),
            fix="Check .napoln/ in this directory for a broken or looping symlink.",
        ) from e


def check_project_root(napoln_home: Path, project_root: Path) -> None:
    """Check that a project's manifest is not napoln's global manifest.

    Raises:
        ManifestError: If both manifests are the same file, or a path
            cannot be resolved.
    """
    if is_global_manifest(napoln_home, project_root):
        raise ManifestError(
            "The project manifest here is napoln's global manifest: "
            f"{get_manifest_path(napoln_home, 'project', project_root)}",
            cause=f"{project_root} is the directory that holds napoln's home",
            fix="Run the command from a project directory, or without -p.",
        )


def get_manifest_path(
    napoln_home: Path, scope: str = "global", project_root: Path | None = None
) -> Path:
    """Get the manifest file path for a given scope.

    Args:
        napoln_home: Path to ~/.napoln/.
        scope: "global" or "project".
        project_root: Project root directory (required for project scope).

    Returns:
        Path to the manifest.toml file.
    """
    if scope == "project" and project_root:
        return project_root / NAPOLN_DIR / "manifest.toml"
    return napoln_home / "manifest.toml"

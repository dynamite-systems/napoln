"""Agent detection and path configuration.

Supports: Claude Code, Gemini CLI, pi, Codex, Cursor, Hermes.
"""

from __future__ import annotations

import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

from napoln.core.safepath import (
    check_child_path,
    check_install_id,
    ensure_within,
    relative_to_root,
)
from napoln.errors import UnsafePathError


@dataclass(frozen=True)
class AgentConfig:
    """Configuration for a supported agent."""

    id: str
    display_name: str
    global_skill_dir: str  # Relative to home, e.g. ".claude/skills"
    project_skill_dir: str  # Relative to project root, e.g. ".claude/skills"
    extra_global_dirs: tuple[str, ...] = ()  # Other global dirs the agent reads
    extra_project_dirs: tuple[str, ...] = ()  # Other project dirs the agent reads

    def global_path(self, home: Path) -> Path:
        return home / self.global_skill_dir

    def project_path(self, project_root: Path) -> Path:
        return project_root / self.project_skill_dir

    def read_dirs(self, scope: str) -> list[str]:
        """Return every skills directory the agent reads by default for a scope."""
        if scope == "project":
            return [self.project_skill_dir, *self.extra_project_dirs]
        return [self.global_skill_dir, *self.extra_global_dirs]

    def skills_dir(
        self, home: Path, scope: str = "global", project_root: Path | None = None
    ) -> Path:
        """Return the agent's skills directory for a scope.

        Raises:
            UnsafePathError: For project scope, if the directory resolves
                outside the project, for example through a committed symlink.
        """
        if scope == "project" and project_root:
            return ensure_within(
                project_root, self.project_path(project_root), "project skills directory"
            )
        return self.global_path(home)

    def skill_path(
        self, home: Path, skill_name: str, scope: str = "global", project_root: Path | None = None
    ) -> Path:
        """Return the placement directory for a skill.

        Raises:
            UnsafePathError: If skill_name is not a safe install id.
        """
        root = self.skills_dir(home, scope, project_root)
        path = root / check_install_id(skill_name)
        return check_child_path(path, [root], skill_name, "placement path")


# Agent configurations — hardcoded per spec
AGENTS: dict[str, AgentConfig] = {
    "claude-code": AgentConfig(
        id="claude-code",
        display_name="Claude Code",
        global_skill_dir=".claude/skills",
        project_skill_dir=".claude/skills",
    ),
    "gemini-cli": AgentConfig(
        id="gemini-cli",
        display_name="Gemini CLI",
        global_skill_dir=".agents/skills",
        project_skill_dir=".agents/skills",
        extra_global_dirs=(".gemini/skills",),
        extra_project_dirs=(".gemini/skills",),
    ),
    "pi": AgentConfig(
        id="pi",
        display_name="pi",
        global_skill_dir=".agents/skills",
        project_skill_dir=".agents/skills",
        extra_global_dirs=(".pi/agent/skills",),
        extra_project_dirs=(".pi/skills",),
    ),
    "codex": AgentConfig(
        id="codex",
        display_name="Codex",
        global_skill_dir=".agents/skills",
        project_skill_dir=".agents/skills",
        extra_global_dirs=(".codex/skills",),
        extra_project_dirs=(".codex/skills",),
    ),
    "cursor": AgentConfig(
        id="cursor",
        display_name="Cursor",
        global_skill_dir=".cursor/skills",
        project_skill_dir=".agents/skills",
        extra_global_dirs=(".agents/skills", ".claude/skills", ".codex/skills"),
        extra_project_dirs=(".cursor/skills", ".claude/skills", ".codex/skills"),
    ),
    "hermes": AgentConfig(
        id="hermes",
        display_name="Hermes",
        global_skill_dir=".hermes/skills",
        project_skill_dir=".hermes/skills",
        extra_project_dirs=(".agents/skills",),
    ),
}


def _check_dir_exists(path: Path) -> bool:
    """Check if a directory exists."""
    return path.is_dir()


def _check_on_path(command: str) -> bool:
    """Check if a command is on PATH."""
    return shutil.which(command) is not None


def _agent_top_dir(config: AgentConfig) -> str:
    """Extract the top-level directory name from an AgentConfig.

    E.g. ".claude/skills" -> ".claude", ".agents/skills" -> ".agents"
    """
    return config.global_skill_dir.split("/")[0]


def detect_agents(
    home: Path, project_root: Path | None = None, scope: str = "global"
) -> list[AgentConfig]:
    """Auto-detect installed agents.

    For global scope, checks:
        - Claude Code: ~/.claude/ exists
        - Gemini CLI: ~/.gemini/ exists
        - pi: ~/.pi/ exists OR `pi` on PATH
        - Codex: `codex` on PATH
        - Cursor: ~/.cursor/ exists
        - Hermes: ~/.hermes/ exists OR `hermes` on PATH

    For project scope, checks for agent directories in project root.

    Args:
        home: User home directory.
        project_root: Project root (for project-scope detection).
        scope: "global" or "project".

    Returns:
        List of detected AgentConfig objects.
    """
    detected: list[AgentConfig] = []

    if scope == "global":
        if _check_dir_exists(home / _agent_top_dir(AGENTS["claude-code"])):
            detected.append(AGENTS["claude-code"])

        if _check_dir_exists(home / ".gemini"):  # No config uses .gemini directly
            detected.append(AGENTS["gemini-cli"])

        # pi uses .pi/ as its config dir, but shares skill dir with others
        if _check_dir_exists(home / ".pi") or _check_on_path("pi"):
            detected.append(AGENTS["pi"])

        if _check_on_path("codex"):
            detected.append(AGENTS["codex"])

        if _check_dir_exists(home / _agent_top_dir(AGENTS["cursor"])):
            detected.append(AGENTS["cursor"])

        if _check_dir_exists(home / _agent_top_dir(AGENTS["hermes"])) or _check_on_path("hermes"):
            detected.append(AGENTS["hermes"])
    elif scope == "project" and project_root:
        if _check_dir_exists(project_root / _agent_top_dir(AGENTS["claude-code"])):
            detected.append(AGENTS["claude-code"])

        if _check_dir_exists(project_root / ".gemini"):  # No config uses .gemini directly
            detected.append(AGENTS["gemini-cli"])

        pi_top = _agent_top_dir(AGENTS["pi"])
        if (
            _check_dir_exists(project_root / ".pi")
            or _check_dir_exists(project_root / pi_top)
            or _check_dir_exists(project_root / ".agents")
        ):
            detected.append(AGENTS["pi"])

        # Codex and Cursor share .agents/ at project level
        if _check_dir_exists(project_root / ".agents"):
            if AGENTS["codex"] not in detected:
                detected.append(AGENTS["codex"])
            if AGENTS["cursor"] not in detected:
                detected.append(AGENTS["cursor"])

        if _check_dir_exists(project_root / _agent_top_dir(AGENTS["hermes"])):
            detected.append(AGENTS["hermes"])

    return detected


def load_default_agent_ids(napoln_home: Path) -> list[str]:
    """Read configured default_agents from napoln config.toml.

    Returns an empty list if the config does not exist or has no defaults set.
    Unknown agent IDs are silently dropped (the config command validates input,
    but a config file edited by hand may contain stale entries).
    """
    config_path = napoln_home / "config.toml"
    if not config_path.exists():
        return []
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    raw = data.get("napoln", {}).get("default_agents", [])
    if not isinstance(raw, list):
        return []
    return [aid for aid in raw if isinstance(aid, str) and aid in AGENTS]


def resolve_agents(
    agent_ids: list[str] | None,
    home: Path,
    project_root: Path | None = None,
    scope: str = "global",
    default_agent_ids: list[str] | None = None,
) -> list[AgentConfig]:
    """Resolve agent list from explicit IDs, configured defaults, or auto-detection.

    Resolution order:
        1. Explicit ``agent_ids`` (e.g., from ``--agents`` flag).
        2. ``default_agent_ids`` (e.g., from ``[napoln].default_agents`` in config.toml).
        3. Auto-detection of installed agents.

    Args:
        agent_ids: Explicit agent IDs, or None to fall through to defaults/auto-detect.
        home: User home directory.
        project_root: Project root (for project-scope).
        scope: "global" or "project".
        default_agent_ids: Configured defaults to prefer over auto-detection.

    Returns:
        List of AgentConfig objects.

    Raises:
        ValueError: If an unknown agent ID is specified in ``agent_ids``.
    """
    if agent_ids:
        configs = []
        for aid in agent_ids:
            if aid not in AGENTS:
                raise ValueError(f"Unknown agent: {aid}. Available: {', '.join(AGENTS.keys())}")
            configs.append(AGENTS[aid])
        return configs

    if default_agent_ids:
        return [AGENTS[aid] for aid in default_agent_ids if aid in AGENTS]

    return detect_agents(home, project_root, scope)


def check_placement_path(
    path: str,
    install_id: str,
    home: Path,
    scope: str = "global",
    project_root: Path | None = None,
    follow: bool = True,
) -> Path:
    """Return a manifest placement path after checking where it points.

    The path must be `<skills dir>/<install_id>`, where the skills dir belongs
    to a known agent for the manifest's scope. A project manifest is part of
    the project's repository, so its paths are not trusted. Relative paths in
    a project manifest are relative to the project root. With follow=False,
    a placement that is itself a symlink may point anywhere.

    Returns:
        The placement path, absolute for project scope.

    Raises:
        UnsafePathError: If install_id is unsafe or the path is anywhere else.
    """
    check_install_id(install_id)
    what = f"placement path for {install_id!r}"
    try:
        expanded = Path(path).expanduser()
    except (RuntimeError, ValueError) as e:
        raise UnsafePathError(f"Invalid {what} {path!r}", cause=str(e)) from e
    fix = "Fix or remove this skill's entry in the manifest."
    if scope == "project" and project_root is not None:
        relative = relative_to_root(expanded, project_root) if expanded.is_absolute() else expanded
        if relative is None:
            raise UnsafePathError(
                f"Invalid {what} {path!r}",
                cause=f"it is an absolute path outside the project at {project_root}",
                fix=_relative_placement_fix(expanded, install_id),
            )
        expanded = project_root / relative
    roots: list[Path] = []
    for agent in AGENTS.values():
        try:
            root = agent.skills_dir(home, scope, project_root)
        except UnsafePathError:
            continue
        if root not in roots:
            roots.append(root)
    return check_child_path(expanded, roots, install_id, what, fix, follow)


def _relative_placement_fix(path: Path, install_id: str) -> str:
    """Suggest the relative form of an absolute placement path from another checkout."""
    for agent in AGENTS.values():
        tail = Path(agent.project_skill_dir) / install_id
        if path.parts[-len(tail.parts) :] == tail.parts:
            suggestion = tail.as_posix()
            break
    else:
        suggestion = f"{AGENTS['claude-code'].project_skill_dir}/{install_id}"
    return (
        "Project manifests store placement paths relative to the project root. "
        f"Change this path to '{suggestion}' in the manifest, or delete the entry "
        "and add the skill again with `napoln add -p`."
    )


def deduplicate_placements(
    agents: list[AgentConfig],
    skill_name: str,
    home: Path,
    scope: str = "global",
    project_root: Path | None = None,
) -> dict[Path, list[AgentConfig]]:
    """Group agents by their target path to avoid duplicate placements.

    Multiple agents may share the same skill directory (e.g., gemini-cli, pi, codex
    all use ~/.agents/skills/ at the global level). This returns a mapping from
    target path to the agents served by that path.

    Returns:
        Dict mapping target skill path to list of agents sharing that path.

    Raises:
        UnsafePathError: If skill_name is not a safe install id.
    """
    path_to_agents: dict[Path, list[AgentConfig]] = {}
    for agent in agents:
        path = agent.skill_path(home, skill_name, scope, project_root)
        if path not in path_to_agents:
            path_to_agents[path] = []
        path_to_agents[path].append(agent)
    return path_to_agents

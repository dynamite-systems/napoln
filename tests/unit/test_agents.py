"""Tests for napoln.core.agents — agent detection and path configuration."""

import pytest

from napoln.core.agents import (
    AGENTS,
    check_placement_path,
    deduplicate_placements,
    detect_agents,
    resolve_agents,
)
from napoln.errors import UnsafePathError


class TestAgentConfig:
    """Agent configuration basics."""

    @pytest.mark.parametrize(
        "agent_id, global_dir",
        [
            ("claude-code", ".claude/skills"),
            ("gemini-cli", ".agents/skills"),
            ("pi", ".agents/skills"),
            ("codex", ".agents/skills"),
            ("cursor", ".cursor/skills"),
            ("hermes", ".hermes/skills"),
        ],
    )
    def test_global_paths(self, tmp_path, agent_id, global_dir):
        agent = AGENTS[agent_id]
        expected = tmp_path / global_dir
        assert agent.global_path(tmp_path) == expected

    @pytest.mark.parametrize(
        "agent_id, project_dir",
        [
            ("claude-code", ".claude/skills"),
            ("gemini-cli", ".agents/skills"),
            ("pi", ".agents/skills"),
            ("codex", ".agents/skills"),
            ("cursor", ".agents/skills"),
            ("hermes", ".hermes/skills"),
        ],
    )
    def test_project_paths(self, tmp_path, agent_id, project_dir):
        agent = AGENTS[agent_id]
        expected = tmp_path / project_dir
        assert agent.project_path(tmp_path) == expected

    def test_skill_path_global(self, tmp_path):
        agent = AGENTS["claude-code"]
        expected = tmp_path / ".claude" / "skills" / "my-skill"
        assert agent.skill_path(tmp_path, "my-skill") == expected

    def test_skill_path_project(self, tmp_path):
        agent = AGENTS["claude-code"]
        project = tmp_path / "project"
        expected = project / ".claude" / "skills" / "my-skill"
        assert agent.skill_path(tmp_path, "my-skill", "project", project) == expected

    @pytest.mark.parametrize("name", ["../escape", "a/b", "", ".", "..", "x\x00y", "/abs"])
    def test_skill_path_rejects_unsafe_names(self, tmp_path, name):
        with pytest.raises(UnsafePathError):
            AGENTS["claude-code"].skill_path(tmp_path, name)


class TestCheckPlacementPath:
    """Manifest placement paths must be `<agent skills dir for the scope>/<install id>`."""

    @pytest.mark.parametrize("rel", [".claude/skills/my-skill", ".agents/skills/my-skill"])
    def test_accepts_global_placements(self, tmp_path, rel):
        path = check_placement_path(str(tmp_path / rel), "my-skill", tmp_path, "global", None)
        assert path == tmp_path / rel

    def test_expands_user(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        path = check_placement_path("~/.claude/skills/my-skill", "my-skill", tmp_path, "global")
        assert path == tmp_path / ".claude" / "skills" / "my-skill"

    def test_accepts_project_placements(self, tmp_path):
        project = tmp_path / "project"
        rel = ".hermes/skills/my-skill"
        path = check_placement_path(str(project / rel), "my-skill", tmp_path, "project", project)
        assert path == project / rel

    def test_relative_project_placement_is_anchored_to_project_root(self, tmp_path):
        project = tmp_path / "project"
        path = check_placement_path(
            ".claude/skills/my-skill", "my-skill", tmp_path, "project", project
        )
        assert path == project / ".claude" / "skills" / "my-skill"

    def test_rejects_absolute_project_placement_from_another_checkout(self, tmp_path):
        project = tmp_path / "project"
        other = str(tmp_path / "other-checkout" / ".agents" / "skills" / "my-skill")

        with pytest.raises(UnsafePathError) as exc:
            check_placement_path(other, "my-skill", tmp_path, "project", project)

        assert "absolute path outside the project" in exc.value.cause
        assert "'.agents/skills/my-skill'" in exc.value.fix

    @pytest.mark.parametrize(
        "path", ["../outside/.claude/skills/my-skill", ".claude/skills/../../../x/my-skill"]
    )
    def test_rejects_relative_project_placement_that_escapes(self, tmp_path, path):
        project = tmp_path / "project"
        with pytest.raises(UnsafePathError):
            check_placement_path(path, "my-skill", tmp_path, "project", project)

    @pytest.mark.parametrize(
        "path, scope",
        [
            ("{home}/.claude/skills/other", "global"),
            ("{home}/.claude/my-skill", "global"),
            ("{home}/.claude/skills/x/../my-skill", "global"),
            ("{home}/elsewhere/my-skill", "global"),
            ("{home}/project/.claude/skills/my-skill", "global"),
            ("{home}/.claude/skills/my-skill", "project"),
            ("{home}/.claude/skills/my\x00skill", "global"),
            ("{home}/.claude/skills/my-skill\n", "global"),
        ],
        ids=[
            "other-name",
            "not-skills-dir",
            "traversal",
            "elsewhere",
            "project-path-in-global",
            "global-path-in-project",
            "nul",
            "newline",
        ],
    )
    def test_rejects(self, tmp_path, path, scope):
        project = tmp_path / "project"
        with pytest.raises(UnsafePathError):
            check_placement_path(path.format(home=tmp_path), "my-skill", tmp_path, scope, project)

    def test_rejects_project_skills_dir_linked_out_of_project(self, tmp_path):
        project = tmp_path / "project"
        project.mkdir()
        outside = tmp_path / "outside"
        (outside / "skills" / "my-skill").mkdir(parents=True)
        (project / ".claude").symlink_to(outside, target_is_directory=True)
        path = str(project / ".claude" / "skills" / "my-skill")

        with pytest.raises(UnsafePathError):
            check_placement_path(path, "my-skill", tmp_path, "project", project)
        with pytest.raises(UnsafePathError):
            AGENTS["claude-code"].skill_path(tmp_path, "my-skill", "project", project)

    def test_accepts_global_skills_dir_linked_elsewhere(self, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        dotfiles = tmp_path / "dotfiles" / "claude"
        (dotfiles / "skills").mkdir(parents=True)
        (home / ".claude").symlink_to(dotfiles, target_is_directory=True)
        path = str(home / ".claude" / "skills" / "my-skill")

        assert check_placement_path(path, "my-skill", home, "global")
        assert AGENTS["claude-code"].skill_path(home, "my-skill")

    def test_rejects_unsafe_install_id(self, tmp_path):
        with pytest.raises(UnsafePathError):
            check_placement_path(str(tmp_path / ".claude"), "..", tmp_path, "global")


class TestDetectAgents:
    """Agent auto-detection."""

    @pytest.mark.parametrize(
        "dot_dir, expected_agent_id",
        [
            (".claude", "claude-code"),
            (".gemini", "gemini-cli"),
            (".pi", "pi"),
            (".cursor", "cursor"),
            (".hermes", "hermes"),
        ],
    )
    def test_detects_agent_by_config_dir(self, tmp_path, dot_dir, expected_agent_id):
        (tmp_path / dot_dir).mkdir()
        agents = detect_agents(tmp_path)
        assert any(a.id == expected_agent_id for a in agents)

    def test_no_agents(self, tmp_path):
        agents = detect_agents(tmp_path)
        # May detect pi/codex if they're on PATH, so just check it returns a list
        assert isinstance(agents, list)

    def test_multiple_agents(self, tmp_path):
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".gemini").mkdir()
        agents = detect_agents(tmp_path)
        ids = [a.id for a in agents]
        assert "claude-code" in ids
        assert "gemini-cli" in ids


class TestResolveAgents:
    """Agent resolution from explicit IDs or auto-detect."""

    def test_explicit_agents(self, tmp_path):
        agents = resolve_agents(["claude-code", "pi"], tmp_path)
        assert len(agents) == 2
        assert agents[0].id == "claude-code"
        assert agents[1].id == "pi"

    def test_unknown_agent_raises(self, tmp_path):
        with pytest.raises(ValueError, match="Unknown agent"):
            resolve_agents(["nonexistent"], tmp_path)

    def test_auto_detect(self, tmp_path):
        (tmp_path / ".claude").mkdir()
        agents = resolve_agents(None, tmp_path)
        assert any(a.id == "claude-code" for a in agents)


class TestDeduplicatePlacements:
    """Grouping agents by shared placement paths."""

    def test_shared_agents_path(self, tmp_path):
        """Gemini, pi, and codex share ~/.agents/skills/ globally."""
        agents = [AGENTS["gemini-cli"], AGENTS["pi"], AGENTS["codex"]]
        placements = deduplicate_placements(agents, "my-skill", tmp_path)

        # All three should map to the same path
        assert len(placements) == 1
        path = list(placements.keys())[0]
        assert ".agents/skills/my-skill" in str(path)
        assert len(list(placements.values())[0]) == 3

    def test_claude_separate(self, tmp_path):
        """Claude Code has its own path, separate from agents/ agents."""
        agents = [AGENTS["claude-code"], AGENTS["pi"]]
        placements = deduplicate_placements(agents, "my-skill", tmp_path)

        assert len(placements) == 2
        paths = [str(p) for p in placements.keys()]
        assert any(".claude/skills/my-skill" in p for p in paths)
        assert any(".agents/skills/my-skill" in p for p in paths)

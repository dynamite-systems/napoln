"""Tests for turning installed skills off and back on."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from itertools import combinations
from pathlib import Path

import pytest
from click.testing import Result
from typer.testing import CliRunner

from napoln.cli import app
from napoln.core.agents import AGENTS

NAME = "my-skill"
PARKING = ".skills.napoln-off"
Snapshot = dict[str, tuple[int, bytes | str | None]]


def snapshot(root: Path) -> Snapshot:
    """Return the mode and content (or link target) of root and everything under it."""
    found: Snapshot = {}
    for path in [root, *sorted(root.rglob("*"))]:
        mode = stat.S_IMODE(path.lstat().st_mode)
        content: bytes | str | None = None
        if path.is_symlink():
            content = os.readlink(path)
        elif path.is_file():
            content = path.read_bytes()
        found[path.relative_to(root).as_posix()] = (mode, content)
    return found


def visible(home: Path, name: str = NAME) -> list[str]:
    """Return every folder named skills under home that leads to the named skill."""
    return sorted(
        str(path.relative_to(home))
        for path in home.glob(f".*/**/skills/**/{name}/SKILL.md")
        if ".napoln" not in path.relative_to(home).parts
    )


class Env:
    """An isolated home with one skill source."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.project = tmp_path / "project"
        self.project.mkdir()
        self.source = tmp_path / "source" / NAME
        self.write_source("1.0.0", "Original body.")
        self.env = {"HOME": str(self.home), "NAPOLN_HOME": str(self.home / ".napoln")}
        self.claude = self.home / ".claude" / "skills" / NAME
        self.shared = self.home / ".agents" / "skills" / NAME
        self.cursor = self.home / ".cursor" / "skills" / NAME

    def write_source(self, version: str, body: str, source: Path | None = None) -> None:
        source = source or self.source
        (source / "scripts").mkdir(parents=True, exist_ok=True)
        (source / "SKILL.md").write_text(
            f"---\nname: {source.name}\ndescription: A test skill.\n"
            f'metadata:\n  version: "{version}"\n---\n\n# Title\n\n{body}\n'
        )
        (source / "scripts" / "run.sh").write_text("#!/bin/sh\n")

    def run(self, *args: str) -> Result:
        return CliRunner().invoke(app, list(args), env=self.env)

    def ok(self, *args: str) -> str:
        result = self.run(*args)
        assert result.exit_code == 0, result.output
        return result.output

    def add(self, agents: str, *extra: str) -> None:
        self.ok("add", str(self.source), "--agents", agents, *extra)

    def manifest(self) -> str:
        return (self.home / ".napoln" / "manifest.toml").read_text()

    def off_agents(self, *flags: str, scope: str = "global") -> dict[str, bool]:
        data = json.loads(self.ok("list", "--json", *flags))
        return {aid: a["off"] for aid, a in data[scope][NAME]["agents"].items()}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    created = Env(tmp_path)
    monkeypatch.chdir(created.project)
    monkeypatch.setenv("HOME", str(created.home))
    monkeypatch.setattr("napoln.core.agents._check_on_path", lambda _cmd: False)
    return created


def parked(placement: Path) -> Path:
    return placement.parent.parent / PARKING / placement.name


class TestRoundTrip:
    def test_off_hides_the_skill_from_every_agent(self, env: Env) -> None:
        env.add("claude-code,pi,codex,cursor,hermes")
        assert len(visible(env.home)) == 4

        env.ok("off", NAME)

        assert visible(env.home) == []
        assert set(env.off_agents().values()) == {True}

    def test_on_restores_exactly_what_was_there(self, env: Env) -> None:
        env.add("claude-code,pi")
        (env.claude / "SKILL.md").write_text("claude edit")
        (env.shared / "notes.txt").write_text("new file")
        (env.claude / "scripts" / "run.sh").chmod(0o751)
        (env.claude / "empty").mkdir(mode=0o700)
        (env.claude / "link").symlink_to("scripts/run.sh")
        before = (snapshot(env.claude), snapshot(env.shared), env.manifest())
        shutil.rmtree(env.source)
        shutil.rmtree(env.home / ".napoln" / "store")

        env.ok("off", NAME)
        env.ok("on", NAME)

        assert (snapshot(env.claude), snapshot(env.shared), env.manifest()) == before
        assert set(env.off_agents().values()) == {False}
        assert not parked(env.claude).parent.exists()

    def test_repeating_either_command_changes_nothing(self, env: Env) -> None:
        env.add("claude-code")
        (env.claude / "SKILL.md").write_text("edit")
        env.ok("off", NAME)
        assert "already off" in env.ok("off", NAME)
        env.ok("on", NAME)
        assert "already on" in env.ok("on", NAME)
        assert (env.claude / "SKILL.md").read_text() == "edit"

    def test_project_scope_leaves_the_global_skill_alone(self, env: Env) -> None:
        env.add("claude-code,pi")
        env.add("claude-code,pi", "-p")
        placed = env.project / ".claude" / "skills" / NAME

        result = env.run("off", NAME, "-p")

        assert result.exit_code == 2
        assert "can still see" in result.output
        assert not placed.exists()
        assert env.claude.exists()
        assert (parked(placed).parent / ".gitignore").read_text() == "*\n"
        assert set(env.off_agents("-p", scope="project").values()) == {True}
        env.ok("on", NAME, "-p")
        assert placed.exists()

    def test_warning_names_every_agent_that_shares_the_visible_copy(self, env: Env) -> None:
        env.add("pi,codex")
        env.add("pi,codex", "-p")
        result = env.run("off", NAME)
        assert result.exit_code == 2
        assert "Codex, pi can still see" in result.output

    def test_several_names(self, env: Env, tmp_path: Path) -> None:
        env.add("claude-code")
        other = tmp_path / "source" / "other"
        env.write_source("1.0.0", "Other.", other)
        env.ok("add", str(other), "--agents", "claude-code")
        env.ok("off", NAME, "other")
        assert visible(env.home) + visible(env.home, "other") == []

    def test_dry_run_changes_nothing(self, env: Env) -> None:
        env.add("claude-code")
        assert "Would turn off" in env.ok("off", NAME, "--dry-run")
        assert env.claude.exists()
        env.ok("off", NAME)
        assert "Would turn on" in env.ok("on", NAME, "--dry-run")
        assert not env.claude.exists()

    @pytest.mark.parametrize("command", ["off", "on"])
    @pytest.mark.parametrize(
        ("args", "message"),
        [
            (["missing"], "is not installed"),
            ([NAME, "--agents", "nope"], "Unknown agent"),
            ([NAME, "--agents", "hermes"], "not installed for Hermes"),
        ],
    )
    def test_bad_arguments(self, env: Env, command: str, args: list[str], message: str) -> None:
        env.add("claude-code")
        result = env.run(command, *args)
        assert result.exit_code == 1
        assert message in result.output
        assert env.claude.exists()


class TestOneAgent:
    def test_agent_with_its_own_folder(self, env: Env) -> None:
        env.add("claude-code,pi")
        env.ok("off", NAME, "--agents", "claude-code")
        assert not env.claude.exists()
        assert env.shared.exists()
        assert env.off_agents() == {"claude-code": True, "pi": False}
        assert "off for Claude Code" in env.ok("list")
        env.ok("on", NAME, "--agents", "claude-code")
        assert env.claude.exists()

    def test_shared_folder_is_refused_unless_every_agent_is_named(self, env: Env) -> None:
        env.add("pi,codex")
        result = env.run("off", NAME, "--agents", "pi")
        assert result.exit_code == 1
        assert "Codex" in result.output
        assert "--agents pi,codex" in result.output
        assert env.shared.exists()

        env.ok("off", NAME, "--agents", "pi,codex")
        result = env.run("on", NAME, "--agents", "codex")
        assert result.exit_code == 1
        assert "pi" in result.output
        assert not env.shared.exists()
        env.ok("on", NAME, "--agents", "codex,pi")
        assert env.shared.exists()

    def test_names_untracked_agents_that_read_the_same_folder(self, env: Env) -> None:
        env.add("pi")
        output = env.ok("off", NAME, "--agents", "pi")
        assert "Gemini CLI, Codex, Cursor" in output

    def test_cursor_reads_other_agents_folders(self, env: Env) -> None:
        env.add("claude-code,cursor")
        result = env.run("off", NAME, "--agents", "cursor")
        assert result.exit_code == 1
        assert "Claude Code" in result.output
        assert "--agents cursor,claude-code" in result.output
        assert env.cursor.exists()

        env.ok("off", NAME, "--agents", "claude-code")
        assert env.cursor.exists()

    def test_unmanaged_copy_is_reported(self, env: Env) -> None:
        env.add("cursor")
        env.shared.mkdir(parents=True)
        (env.shared / "SKILL.md").write_text("by hand")
        result = env.run("off", NAME)
        assert result.exit_code == 2
        assert f"Cursor can still see '{NAME}' at {env.shared}" in result.output
        assert (env.shared / "SKILL.md").read_text() == "by hand"

    @pytest.mark.parametrize(
        ("named", "reader", "flags"),
        [("claude-code", "cursor", []), ("pi", "hermes", ["-p"])],
    )
    def test_on_does_not_show_it_to_an_agent_that_is_off(
        self, env: Env, named: str, reader: str, flags: list[str]
    ) -> None:
        env.add(f"{named},{reader}", *flags)
        scope = "project" if flags else "global"
        env.ok("off", NAME, *flags)

        result = env.run("on", NAME, "--agents", named, *flags)

        assert result.exit_code == 1
        assert f"--agents {named},{reader}" in result.output
        assert env.off_agents(*flags, scope=scope) == {named: True, reader: True}
        env.ok("on", NAME, "--agents", f"{named},{reader}", *flags)
        env.ok("off", NAME, "--agents", f"{named},{reader}", *flags)

    @pytest.mark.parametrize(
        ("installed", "flags"),
        [
            (["claude-code", "pi", "cursor"], []),
            (["claude-code", "cursor", "hermes"], ["-p"]),
        ],
    )
    def test_off_and_on_undo_each_other_for_any_agents(
        self, env: Env, installed: list[str], flags: list[str]
    ) -> None:
        env.add(",".join(installed), *flags)
        scope = "project" if flags else "global"
        base = env.project if flags else env.home
        groups = [
            list(group)
            for size in range(1, len(installed) + 1)
            for group in combinations(installed, size)
        ]

        def check_state() -> dict[str, bool]:
            off = env.off_agents(*flags, scope=scope)
            for agent_id, is_off in off.items():
                dirs = AGENTS[agent_id].read_dirs(scope)
                seen = any((base / d / NAME / "SKILL.md").exists() for d in dirs)
                assert seen is not is_off, (agent_id, off)
            return off

        for first in groups:
            before = check_state()
            result = env.run("off", NAME, *flags, "--agents", ",".join(first))
            if result.exit_code == 1:
                assert check_state() == before
                command = result.output.split("`napoln ")[1].split("`")[0]
                assert env.run(*command.split()).exit_code == 0, command
            hidden = check_state()
            assert all(hidden[a] for a in first)
            for second in groups:
                result = env.run("on", NAME, *flags, "--agents", ",".join(second))
                after = check_state()
                changed = [a for a in installed if after[a] != hidden[a]]
                assert set(changed) <= set(second)
                if result.exit_code == 1:
                    assert not changed
                    command = result.output.split("`napoln ")[1].split("`")[0]
                    assert env.run(*command.split()).exit_code == 0, command
                    changed = [a for a in installed if check_state()[a] != hidden[a]]
                if changed:
                    env.ok("off", NAME, *flags, "--agents", ",".join(changed))
                assert check_state() == hidden
            env.ok("on", NAME, *flags)


class TestSymlinks:
    def link_claude_skill(self, env: Env) -> None:
        """Replace Claude Code's copy with a link to the shared one."""
        shutil.rmtree(env.claude)
        env.claude.symlink_to(Path("../../.agents/skills") / NAME)

    def test_linked_skill_round_trip(self, env: Env) -> None:
        env.add("claude-code,pi")
        self.link_claude_skill(env)
        (env.shared / "SKILL.md").write_text("edit")
        env.ok("off", NAME)
        assert visible(env.home) == []
        assert not env.claude.is_symlink()
        env.ok("on", NAME)
        assert os.readlink(env.claude) == f"../../.agents/skills/{NAME}"
        assert (env.claude / "SKILL.md").read_text() == "edit"

    def test_link_can_be_turned_off_alone_but_not_its_target(self, env: Env) -> None:
        env.add("claude-code,pi")
        self.link_claude_skill(env)
        result = env.run("off", NAME, "--agents", "pi")
        assert result.exit_code == 1
        assert "Claude Code" in result.output
        assert env.shared.exists()
        env.ok("off", NAME, "--agents", "claude-code")
        assert env.shared.exists()
        assert not env.claude.is_symlink()

    def test_link_is_not_turned_on_without_its_target(self, env: Env) -> None:
        env.add("claude-code,pi")
        self.link_claude_skill(env)
        env.ok("off", NAME)
        result = env.run("on", NAME, "--agents", "claude-code")
        assert result.exit_code == 1
        assert "shares files with pi" in result.output
        assert not env.claude.is_symlink()

    @pytest.mark.parametrize("off", [True, False])
    def test_remove_keeps_the_target_of_another_agents_link(self, env: Env, off: bool) -> None:
        env.add("claude-code,pi")
        self.link_claude_skill(env)
        (env.shared / "SKILL.md").write_text("edit")
        if off:
            env.ok("off", NAME)

        result = env.run("remove", NAME, "--agents", "pi")

        assert result.exit_code == 1
        assert "Claude Code links to that copy" in result.output
        assert env.off_agents() == {"claude-code": off, "pi": off}
        if off:
            env.ok("on", NAME)
        assert (env.claude / "SKILL.md").read_text() == "edit"
        if off:
            env.ok("off", NAME)
        env.ok("remove", NAME, "--agents", "pi,claude-code")
        assert visible(env.home) == []
        assert not env.claude.is_symlink()
        assert not parked(env.shared).exists()

    def test_link_to_another_skill_that_is_off(self, env: Env, tmp_path: Path) -> None:
        other = tmp_path / "source" / "other"
        env.write_source("1.0.0", "Other.", other)
        env.add("claude-code")
        env.ok("add", str(other), "--agents", "pi")
        shutil.rmtree(env.claude)
        env.claude.symlink_to("../../.agents/skills/other")
        env.ok("off", NAME, "other")

        result = env.run("on", NAME)

        assert result.exit_code == 1
        assert f"link to {env.home.resolve()}/.agents/skills/other" in result.output
        assert "Turn that skill on first" in result.output
        env.ok("on", "other", NAME)
        assert "Other." in (env.claude / "SKILL.md").read_text()

    def test_linked_skills_folder(self, env: Env) -> None:
        (env.home / ".agents" / "skills").mkdir(parents=True)
        (env.home / ".claude").mkdir()
        (env.home / ".claude" / "skills").symlink_to("../.agents/skills")
        env.add("claude-code,pi")
        result = env.run("off", NAME, "--agents", "claude-code")
        assert result.exit_code == 1
        assert "pi" in result.output
        env.ok("off", NAME)
        assert not env.shared.exists()
        assert set(env.off_agents().values()) == {True}
        env.ok("on", NAME)
        assert (env.claude / "SKILL.md").exists()

    def test_planted_parking_link_is_refused(self, env: Env, tmp_path: Path) -> None:
        env.add("claude-code", "-p")
        outside = tmp_path / "outside"
        (outside / NAME).mkdir(parents=True)
        (outside / NAME / "keep").write_text("keep")
        (env.project / ".claude" / PARKING).symlink_to(outside)
        for args in (["off", NAME, "-p"], ["on", NAME, "-p"], ["remove", NAME, "-p"]):
            assert env.run(*args).exit_code == 1
        assert (outside / NAME / "keep").exists()
        assert (env.project / ".claude" / "skills" / NAME / "SKILL.md").exists()


class TestSafety:
    def test_on_never_overwrites_a_new_folder(self, env: Env) -> None:
        env.add("claude-code,pi")
        (env.claude / "SKILL.md").write_text("edit")
        env.ok("off", NAME)
        env.claude.mkdir()

        for command in ("on", "off", "remove"):
            result = env.run(command, NAME)
            assert result.exit_code == 1, command
            assert str(env.claude) in result.output
        assert list(env.claude.iterdir()) == []
        assert (parked(env.claude) / "SKILL.md").read_text() == "edit"
        assert parked(env.shared).exists()

    def test_interrupted_off_can_be_finished_or_undone(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env.add("claude-code,pi")
        real_rename = os.rename
        calls: list[str] = []

        def fail_second(src: Path, dst: Path) -> None:
            calls.append(str(src))
            if len(calls) == 2:
                raise PermissionError(errno.EACCES, "denied")
            real_rename(src, dst)

        with monkeypatch.context() as patch:
            patch.setattr("napoln.core.parking.os.rename", fail_second)
            result = env.run("off", NAME)
        assert result.exit_code == 1
        assert "denied" in result.output
        assert sorted(env.off_agents().values()) == [False, True]

        env.ok("off", NAME)
        assert set(env.off_agents().values()) == {True}
        env.ok("on", NAME)
        assert env.claude.exists() and env.shared.exists()

    def test_other_filesystem_is_refused(self, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
        env.add("claude-code")

        def cross_device(_src: Path, _dst: Path) -> None:
            raise OSError(errno.EXDEV, "Cross-device link")

        monkeypatch.setattr("napoln.core.parking.os.rename", cross_device)
        result = env.run("off", NAME)
        assert result.exit_code == 1
        assert "different filesystem" in result.output
        assert (env.claude / "SKILL.md").exists()

    @pytest.mark.parametrize("command", ["off", "on"])
    def test_missing_placement(self, env: Env, command: str) -> None:
        env.add("claude-code")
        shutil.rmtree(env.claude)
        result = env.run(command, NAME)
        assert result.exit_code == 1
        assert "napoln install" in result.output


class TestOtherCommands:
    def test_install_leaves_it_off(self, env: Env) -> None:
        env.add("claude-code,pi")
        env.add("claude-code", "-p")
        env.run("off", NAME, "-p")
        env.ok("off", NAME)
        shutil.rmtree(env.home / ".napoln" / "store")
        shutil.rmtree(env.source)
        assert "off" in env.ok("install")
        assert "place" not in env.ok("install", "--dry-run")
        assert visible(env.home) == []
        assert not (env.project / ".claude" / "skills" / NAME).exists()

    def test_install_restores_the_agents_that_are_on(self, env: Env) -> None:
        env.add("claude-code,pi")
        env.ok("off", NAME, "--agents", "claude-code")
        shutil.rmtree(env.shared)
        env.ok("install")
        assert env.shared.exists()
        assert not env.claude.exists()

    @pytest.mark.parametrize("agents", [None, "claude-code"])
    def test_upgrade_skips_it(self, env: Env, agents: str | None) -> None:
        env.add("claude-code,pi")
        env.ok("off", NAME, *(["--agents", agents] if agents else []))
        env.write_source("2.0.0", "New body.")
        before = env.manifest()

        assert "is off" in env.ok("upgrade")
        for extra in ([], ["--force"], ["--agents", "pi"]):
            result = env.run("upgrade", NAME, *extra)
            assert result.exit_code == 1
            assert f"napoln on {NAME}" in result.output
        assert env.manifest() == before
        assert not env.claude.exists()

        env.ok("on", NAME)
        env.ok("upgrade", NAME)
        assert "New body." in (env.claude / "SKILL.md").read_text()

    def test_add_does_not_replace_it(self, env: Env) -> None:
        env.add("claude-code,pi")
        env.ok("off", NAME, "--agents", "claude-code")
        assert "is off" in env.ok("add", str(env.source), "--agents", "claude-code")
        env.write_source("2.0.0", "New body.")
        before = env.manifest()
        for agent in ("claude-code", "pi"):
            result = env.run("add", str(env.source), "--agents", agent)
            assert result.exit_code == 1
            assert f"napoln on {NAME}" in result.output
        assert env.manifest() == before
        assert not env.claude.exists()

    def test_add_after_the_manifest_entry_is_gone(self, env: Env) -> None:
        env.add("claude-code")
        env.ok("off", NAME)
        (env.home / ".napoln" / "manifest.toml").unlink()
        result = env.run("add", str(env.source), "--agents", "claude-code")
        assert result.exit_code == 1
        assert str(parked(env.claude)) in result.output

    def test_enable_does_not_turn_it_on(self, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
        env.add("claude-code,pi")
        monkeypatch.setattr(
            "napoln.commands.enable.pick_skills",
            lambda choices: [c for c in choices if c.name == NAME],
        )
        env.ok("off", NAME, "--agents", "pi")
        result = env.run("enable", "codex")
        assert result.exit_code == 1
        assert "is off" in result.output
        assert not env.shared.exists()
        env.ok("enable", "hermes")

        env.ok("off", NAME)
        assert env.run("enable", "cursor").exit_code == 1
        assert visible(env.home) == []

    def test_enable_with_a_skill_name_points_to_on(self, env: Env) -> None:
        env.add("claude-code")
        result = env.run("enable", NAME)
        assert result.exit_code == 1
        assert f"napoln on {NAME}" in result.output

    def test_remove_deletes_the_parked_copy(self, env: Env) -> None:
        env.add("claude-code,pi")
        env.ok("off", NAME)
        env.ok("remove", NAME, "--dry-run")
        assert parked(env.claude).exists()
        env.ok("remove", NAME)
        assert not parked(env.claude).exists()
        assert not parked(env.shared).exists()
        assert f"[skills.{NAME}]" not in env.manifest()

    def test_remove_for_one_agent_keeps_a_shared_parked_copy(self, env: Env) -> None:
        env.add("pi,codex")
        env.ok("off", NAME)
        env.ok("remove", NAME, "--agents", "pi")
        assert parked(env.shared).exists()
        env.ok("install")
        assert not env.shared.exists()
        assert env.off_agents() == {"codex": True}

    def test_remove_for_one_agent_keeps_a_shared_copy(self, env: Env) -> None:
        env.add("pi,codex")
        (env.shared / "SKILL.md").write_text("edit")
        assert "Kept" in env.ok("remove", NAME, "--agents", "pi")
        assert (env.shared / "SKILL.md").read_text() == "edit"
        assert env.off_agents() == {"codex": False}
        env.ok("remove", NAME)
        assert not env.shared.exists()

    @pytest.mark.parametrize("off", [True, False])
    def test_remove_a_placement_that_is_a_file(self, env: Env, off: bool) -> None:
        env.add("claude-code")
        shutil.rmtree(env.claude)
        env.claude.write_text("not a folder")
        if off:
            env.ok("off", NAME)
        env.ok("remove", NAME)
        assert not env.claude.exists()
        assert not parked(env.claude).exists()

    def test_enable_does_not_show_it_to_an_agent_that_is_off(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env.add("hermes,cursor")
        env.ok("off", NAME, "--agents", "cursor")
        monkeypatch.setattr(
            "napoln.commands.enable.pick_skills",
            lambda choices: [c for c in choices if c.name == NAME],
        )
        result = env.run("enable", "claude-code")
        assert result.exit_code == 1
        assert "is off" in result.output
        assert not env.claude.exists()

    def test_doctor(self, env: Env) -> None:
        env.add("claude-code")
        env.ok("off", NAME)
        assert "1 skill(s) off" in env.ok("config", "doctor")
        env.claude.mkdir()
        result = env.run("config", "doctor")
        assert result.exit_code == 1
        assert str(parked(env.claude)) in result.output
        assert "✓ Placement validity" not in result.output

    def test_list_marks_it(self, env: Env) -> None:
        env.add("claude-code,pi")
        line = next(ln for ln in env.ok("list").splitlines() if NAME in ln)
        assert not line.endswith("  off")
        env.ok("off", NAME)
        line = next(ln for ln in env.ok("list").splitlines() if NAME in ln)
        assert line.endswith("  off")

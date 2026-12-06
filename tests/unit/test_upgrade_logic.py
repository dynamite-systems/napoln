"""Tests for napoln.commands.upgrade — which git ref an upgrade follows."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from napoln.commands.add import run_add
from napoln.commands.upgrade import run_upgrade
from napoln.core import manifest
from napoln.core.resolver import _fetch_sentinel, _is_remote_branch

SOURCE = "fixture-owner/fixture-repo"


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, check=True)


def _write_skill(repo: Path, body: str) -> None:
    skill = repo / "skills" / "alpha"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(f"---\nname: alpha\ndescription: test alpha\n---\n{body}\n")


@pytest.fixture
def upstream(tmp_path, monkeypatch, env_vars):
    """A local repo standing in for github.com/fixture-owner/fixture-repo.

    History: alpha v1 (tagged v1.0.0), then alpha v2 on main.
    """
    for key, value in env_vars.items():
        monkeypatch.setenv(key, value)

    work = tmp_path / "work"
    bare = tmp_path / "repo.git"
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(
        f'[url "file://{bare}"]\n'
        "\tinsteadOf = https://github.com/fixture-owner/fixture-repo.git\n"
        "[user]\n\tname = Test\n\temail = test@example.com\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _write_skill(work, "v1")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "v1")
    _git(work, "tag", "v1.0.0")
    _write_skill(work, "v2")
    _git(work, "commit", "-qam", "v2")
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    _git(work, "remote", "add", "origin", str(bare))
    return work


def _commit_and_push(repo: Path, body: str, tag: str | None = None) -> None:
    _write_skill(repo, body)
    _git(repo, "commit", "-qam", body)
    if tag:
        _git(repo, "tag", tag)
    _git(repo, "push", "-q", "origin", "main", "--tags")


def _expire_fetch_throttle(napoln_home: Path) -> None:
    _fetch_sentinel(napoln_home / "cache", "fixture-owner", "fixture-repo").unlink()


def _placed_body(home: Path) -> str:
    return (home / ".agents" / "skills" / "alpha" / "SKILL.md").read_text().rsplit("---\n", 1)[1]


def _entry(napoln_home: Path) -> manifest.SkillEntry:
    return manifest.read_manifest(napoln_home / "manifest.toml").skills["alpha"]


class TestUpgradeFollowsInstalledRef:
    def test_branch_pin_is_not_moved_to_older_tag(self, upstream, tmp_home, napoln_home):
        assert run_add(SOURCE, ["pi"], "main", skill_filter="alpha") == 0
        assert _placed_body(tmp_home).strip() == "v2"

        assert run_upgrade("alpha") == 0

        assert _placed_body(tmp_home).strip() == "v2"
        assert _entry(napoln_home).version == "main"

    def test_branch_pin_follows_branch_head(self, upstream, tmp_home, napoln_home):
        assert run_add(SOURCE, ["pi"], "main", skill_filter="alpha") == 0
        _commit_and_push(upstream, "v3")
        _expire_fetch_throttle(napoln_home)

        assert run_upgrade("alpha") == 0

        assert _placed_body(tmp_home).strip() == "v3"
        assert _entry(napoln_home).version == "main"

    def test_tag_install_moves_to_newest_tag(self, upstream, tmp_home, napoln_home):
        assert run_add(SOURCE, ["pi"], "v1.0.0", skill_filter="alpha") == 0
        _commit_and_push(upstream, "v3", tag="v1.1.0")
        _expire_fetch_throttle(napoln_home)

        assert run_upgrade("alpha") == 0

        assert _placed_body(tmp_home).strip() == "v3"
        assert _entry(napoln_home).version == "1.1.0"

    def test_explicit_version_overrides_branch_pin(self, upstream, tmp_home, napoln_home):
        assert run_add(SOURCE, ["pi"], "main", skill_filter="alpha") == 0

        assert run_upgrade("alpha", version_constraint="v1.0.0") == 0

        assert _placed_body(tmp_home).strip() == "v1"
        assert _entry(napoln_home).version == "1.0.0"

    def test_tag_wins_over_branch_with_same_name(self, upstream, tmp_home, napoln_home):
        assert run_add(SOURCE, ["pi"], "v1.0.0", skill_filter="alpha") == 0
        _commit_and_push(upstream, "v3", tag="v1.1.0")
        _git(upstream, "checkout", "-q", "-b", "v1.1.0")
        _write_skill(upstream, "unreleased")
        _git(upstream, "commit", "-qam", "unreleased")
        _git(upstream, "push", "-q", "origin", "refs/heads/v1.1.0:refs/heads/v1.1.0")
        _git(upstream, "checkout", "-q", "main")
        _expire_fetch_throttle(napoln_home)

        assert run_upgrade("alpha") == 0

        assert _placed_body(tmp_home).strip() == "v3"
        assert _entry(napoln_home).version == "1.1.0"

    def test_revision_expression_is_not_a_branch(self, upstream, tmp_home, napoln_home):
        assert run_add(SOURCE, ["pi"], "main", skill_filter="alpha") == 0
        clone = napoln_home / "cache" / "fixture-owner-fixture-repo"

        assert _is_remote_branch(clone, "main")
        assert not _is_remote_branch(clone, "main~1")

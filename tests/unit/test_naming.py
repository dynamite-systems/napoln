"""Tests for napoln.core.naming."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from napoln.core.manifest import Manifest, SkillEntry
from napoln.core.naming import namespace_for, resolve_install_id
from napoln.core.resolver import ParsedSource, ResolvedSource
from napoln.core.safepath import check_install_id
from napoln.errors import ResolverError


def _git_resolved(host: str, owner: str, repo: str, path: str = "") -> ResolvedSource:
    parsed = ParsedSource(
        source_type="git",
        host=host,
        owner=owner,
        repo=repo,
        path=path,
        version="",
        original=f"{host}/{owner}/{repo}" + (f"/{path}" if path else ""),
    )
    source_id = f"{host}/{owner}/{repo}" + (f"/{path}" if path else "")
    return ResolvedSource(
        source_type="git",
        source_id=source_id,
        skill_dir=Path("/tmp/unused"),
        version="1.0.0",
        parsed=parsed,
    )


def _local_resolved(path: str) -> ResolvedSource:
    return ResolvedSource(
        source_type="local",
        source_id=path,
        skill_dir=Path(path),
        version="1.0.0",
    )


@pytest.mark.parametrize(
    "resolved,skill_name,expected",
    [
        # git, single-skill repo
        (
            _git_resolved("github.com", "obra", "superpowers"),
            "writing-skills",
            "obra.superpowers:writing-skills",
        ),
        # git, multi-skill repo — owner/repo namespace, NOT including subpath
        (
            _git_resolved("github.com", "obra", "superpowers", "skills/writing"),
            "writing-skills",
            "obra.superpowers:writing-skills",
        ),
        # local path — namespace from parent directory of the skill dir
        (_local_resolved("/path/to/repo-b/shared-name"), "shared-name", "repo-b:shared-name"),
        # local path with single-segment parent
        (_local_resolved("/repo-b/shared-name"), "shared-name", "repo-b:shared-name"),
    ],
)
def test_namespace_for(resolved, skill_name, expected):
    assert namespace_for(resolved, skill_name) == expected


def test_namespace_for_local_root_skill_falls_back_to_dir_name():
    """A skill whose source_id has no parent (e.g. '/skill') uses the skill dir name itself."""
    resolved = _local_resolved("/shared-name")
    # No parent segment available; deterministic fallback uses the skill dir name.
    assert namespace_for(resolved, "shared-name") == "shared-name:shared-name"


@pytest.mark.parametrize(
    "resolved, expected",
    [
        (_local_resolved("/home/u/My Skills/shared-name"), "My-Skills:shared-name"),
        (_local_resolved("/home/u/.config/shared-name"), "config:shared-name"),
        (_local_resolved("/home/u/..\x01/shared-name"), "_:shared-name"),
        (_git_resolved("example.com", "own er", "re\\po"), "own-er.re-po:shared-name"),
    ],
    ids=["space", "leading-dot", "only-unsafe", "git-url-owner"],
)
def test_namespace_for_replaces_unsafe_characters(resolved, expected):
    install_id = namespace_for(resolved, "shared-name")
    assert install_id == expected
    assert check_install_id(install_id) == install_id


def test_namespaced_id_taken_by_another_source_gets_a_hash():
    first = _local_resolved("/a/My Skills/shared-name")
    second = _local_resolved("/b/My-Skills/shared-name")
    mf = Manifest()
    mf.skills["shared-name"] = _entry("/c/other/shared-name")
    mf.skills["My-Skills:shared-name"] = _entry(first.source_id)

    result = resolve_install_id(mf, second, "shared-name")

    assert result.install_id.startswith("My-Skills-")
    assert result.install_id.endswith(":shared-name")
    assert result.install_id not in mf.skills
    assert check_install_id(result.install_id) == result.install_id
    assert resolve_install_id(mf, second, "shared-name") == result


def test_hashed_id_is_extended_until_unused():
    first = _local_resolved("/a/My Skills/shared-name")
    second = _local_resolved("/b/My-Skills/shared-name")
    digest = hashlib.sha256(second.source_id.encode()).hexdigest()
    mf = Manifest()
    mf.skills["shared-name"] = _entry("/c/other/shared-name")
    mf.skills["My-Skills:shared-name"] = _entry(first.source_id)
    mf.skills[f"My-Skills-{digest[:7]}:shared-name"] = _entry("/d/third/shared-name")

    result = resolve_install_id(mf, second, "shared-name")

    assert result.install_id == f"My-Skills-{digest[:8]}:shared-name"


def test_exhausted_hashed_ids_raise():
    second = _local_resolved("/b/My-Skills/shared-name")
    digest = hashlib.sha256(second.source_id.encode()).hexdigest()
    mf = Manifest()
    mf.skills["shared-name"] = _entry("/c/other/shared-name")
    mf.skills["My-Skills:shared-name"] = _entry("/a/My Skills/shared-name")
    for size in range(7, 65):
        mf.skills[f"My-Skills-{digest[:size]}:shared-name"] = _entry(f"/d/{size}/shared-name")

    with pytest.raises(ResolverError, match="Cannot choose an install id"):
        resolve_install_id(mf, second, "shared-name")


def _entry(source: str, name: str = "", version: str = "1.0.0") -> SkillEntry:
    return SkillEntry(
        source=source,
        version=version,
        store_hash="abc1234",
        installed="2026-04-14T10:00:00Z",
        updated="2026-04-14T10:00:00Z",
        name=name or "",
    )


class TestResolveInstallId:
    def test_fresh_install_uses_upstream_name(self):
        mf = Manifest()
        resolved = _git_resolved("github.com", "obra", "superpowers")

        r = resolve_install_id(mf, resolved, "writing-skills")

        assert r.install_id == "writing-skills"
        assert r.existing is None
        assert r.collision_with is None

    def test_same_source_returns_existing_entry_for_idempotency(self):
        mf = Manifest()
        mf.skills["writing-skills"] = _entry(
            source="github.com/obra/superpowers", name="writing-skills"
        )
        resolved = _git_resolved("github.com", "obra", "superpowers")

        r = resolve_install_id(mf, resolved, "writing-skills")

        assert r.install_id == "writing-skills"
        assert r.existing is mf.skills["writing-skills"]
        assert r.collision_with is None

    def test_same_source_already_namespaced_is_found_by_walk(self):
        """Once a source is namespaced, re-installing it must reuse the namespaced id."""
        mf = Manifest()
        mf.skills["shared-name"] = _entry(source="/repo-a/shared-name", name="shared-name")
        mf.skills["repo-b:shared-name"] = _entry(source="/repo-b/shared-name", name="shared-name")
        resolved = _local_resolved("/repo-b/shared-name")

        r = resolve_install_id(mf, resolved, "shared-name")

        assert r.install_id == "repo-b:shared-name"
        assert r.existing is mf.skills["repo-b:shared-name"]
        assert r.collision_with is None

    def test_collision_with_different_source_namespaces_id(self):
        mf = Manifest()
        mf.skills["shared-name"] = _entry(source="/repo-a/shared-name", name="shared-name")
        resolved = _local_resolved("/repo-b/shared-name")

        r = resolve_install_id(mf, resolved, "shared-name")

        assert r.install_id == "repo-b:shared-name"
        assert r.existing is None
        assert r.collision_with == "/repo-a/shared-name"

    @staticmethod
    def _in_checkout(checkout: Path, path: str, *skill_paths: str) -> ResolvedSource:
        for skill_path in skill_paths:
            (checkout / skill_path).mkdir(parents=True)
            (checkout / skill_path / "SKILL.md").write_text("---\nname: beta\n---\n")
        return replace(_git_resolved("github.com", "o", "r", path), skill_dir=checkout / path)

    def test_same_name_from_same_repo_at_new_path_reuses_entry(self, tmp_path):
        """A skill that moved within its repo is the same skill, not a collision (#119)."""
        mf = Manifest()
        mf.skills["beta"] = _entry(source="github.com/o/r/skills/beta", name="beta")
        resolved = self._in_checkout(tmp_path, "bundle/skills/beta", "bundle/skills/beta")

        r = resolve_install_id(mf, resolved, "beta")

        assert r.install_id == "beta"
        assert r.existing is mf.skills["beta"]
        assert r.collision_with is None

    def test_recorded_path_outside_checkout_is_not_a_move(self, tmp_path):
        checkout = tmp_path / "checkout"
        mf = Manifest()
        mf.skills["beta"] = _entry(source="github.com/o/r/../../outside/beta", name="beta")
        resolved = self._in_checkout(checkout, "bundle/skills/beta", "bundle/skills/beta")

        r = resolve_install_id(mf, resolved, "beta")

        assert r.install_id == "o.r:beta"
        assert r.existing is None

    def test_same_name_from_same_repo_still_present_namespaces(self, tmp_path):
        """Two same-named skills that both exist in one repo are not a move."""
        mf = Manifest()
        mf.skills["beta"] = _entry(source="github.com/o/r/skills/beta", name="beta")
        resolved = self._in_checkout(
            tmp_path, "bundle/skills/beta", "skills/beta", "bundle/skills/beta"
        )

        r = resolve_install_id(mf, resolved, "beta")

        assert r.install_id == "o.r:beta"
        assert r.existing is None
        assert r.collision_with == "github.com/o/r/skills/beta"

    def test_same_name_still_present_at_path_with_at_sign_namespaces(self, tmp_path):
        mf = Manifest()
        mf.skills["beta"] = _entry(source="github.com/o/r/bundles@v2/beta", name="beta")
        resolved = self._in_checkout(
            tmp_path, "bundle/skills/beta", "bundles@v2/beta", "bundle/skills/beta"
        )

        r = resolve_install_id(mf, resolved, "beta")

        assert r.install_id == "o.r:beta"
        assert r.collision_with == "github.com/o/r/bundles@v2/beta"

    def test_same_name_from_different_repo_still_namespaces(self):
        mf = Manifest()
        mf.skills["beta"] = _entry(source="github.com/o/r/skills/beta", name="beta")
        resolved = _git_resolved("github.com", "o", "other", "skills/beta")

        r = resolve_install_id(mf, resolved, "beta")

        assert r.install_id == "o.other:beta"
        assert r.existing is None
        assert r.collision_with == "github.com/o/r/skills/beta"

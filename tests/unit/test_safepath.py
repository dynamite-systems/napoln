"""Tests for napoln.core.safepath — checks on untrusted values used in paths."""

from __future__ import annotations

from pathlib import Path

import pytest

from napoln.core.safepath import (
    check_child_path,
    check_component,
    check_hash,
    check_install_id,
    check_ref,
    check_tree,
    ensure_within,
    find_outside,
    relative_to_root,
)
from napoln.errors import UnsafePathError

BAD_COMMON = {
    "empty": ("", "empty"),
    "dot": (".", "'.' or '..'"),
    "dotdot": ("..", "'.' or '..'"),
    "parent-traversal": ("../../escape", "'.' or '..'"),
    "absolute": ("/tmp/escape", "absolute"),
    "backslash": ("a\\b", "path separator"),
    "windows-absolute": ("\\tmp\\escape", "absolute"),
    "nul": ("1.0\x00x", "control character"),
    "newline": ("1.0\nx", "control character"),
    "escape-char": ("1.0\x1b[31m", "control character"),
    "delete-char": ("1.0\x7f", "control character"),
    "leading-dot": (".hidden", "must start with"),
    "leading-dash": ("-rf", "must start with"),
    "space": ("a b", "not allowed"),
    "non-ascii": ("café", "not allowed"),
    "too-long": ("a" * 256, "longer than"),
}


class TestCheckComponent:
    @pytest.mark.parametrize(
        "value",
        ["1.0.0", "v1.2.3", "0.0.0+abc1234", "1.0.0-rc.1", "2024-01-01", "my-skill", "My_Skill"],
    )
    def test_accepts_safe_values(self, value):
        assert check_component(value, "version") == value

    @pytest.mark.parametrize("value, reason", BAD_COMMON.values(), ids=BAD_COMMON.keys())
    def test_rejects_unsafe_values(self, value, reason):
        with pytest.raises(UnsafePathError) as exc:
            check_component(value, "version")
        assert reason in exc.value.cause
        assert "version" in str(exc.value)

    @pytest.mark.parametrize("value", ["a/b", "feature/x"])
    def test_rejects_slash(self, value):
        with pytest.raises(UnsafePathError) as exc:
            check_component(value, "version")
        assert "path separator" in exc.value.cause

    def test_error_message_escapes_control_characters(self):
        with pytest.raises(UnsafePathError) as exc:
            check_component("x\x1b[2Jy", "version")
        assert "\x1b" not in str(exc.value)
        assert "\\x1b" in str(exc.value)


class TestCheckRef:
    @pytest.mark.parametrize(
        "value", ["main", "v1.2.3", "0.0.0+abc1234", "feature/x", "release/1.0/rc_1", "abc1234"]
    )
    def test_accepts_branch_tag_and_commit_names(self, value):
        assert check_ref(value) == value

    @pytest.mark.parametrize("value, reason", BAD_COMMON.values(), ids=BAD_COMMON.keys())
    def test_rejects_unsafe_values(self, value, reason):
        with pytest.raises(UnsafePathError) as exc:
            check_ref(value)
        assert reason in exc.value.cause

    @pytest.mark.parametrize(
        "value, reason",
        [
            ("a//b", "empty path segment"),
            ("a/", "empty path segment"),
            ("a/../b", "'.' or '..'"),
            ("a/./b", "'.' or '..'"),
            ("a/.b", "must start with"),
            ("a/-b", "must start with"),
            ("main~1", "not allowed"),
            ("HEAD^", "not allowed"),
        ],
    )
    def test_rejects_bad_segments(self, value, reason):
        with pytest.raises(UnsafePathError) as exc:
            check_ref(value)
        assert reason in exc.value.cause


class TestCheckInstallId:
    @pytest.mark.parametrize("value", ["my-skill", "owner.repo:my-skill", "repo-b:shared-name"])
    def test_accepts_names_and_namespaced_ids(self, value):
        assert check_install_id(value) == value

    @pytest.mark.parametrize("value, reason", BAD_COMMON.values(), ids=BAD_COMMON.keys())
    def test_rejects_unsafe_values(self, value, reason):
        with pytest.raises(UnsafePathError) as exc:
            check_install_id(value)
        assert reason in exc.value.cause

    @pytest.mark.parametrize("value", [":name", "ns:", "a:b:c", "ns:../x", "ns/x:y", ".ns:x"])
    def test_rejects_malformed_namespaces(self, value):
        with pytest.raises(UnsafePathError):
            check_install_id(value)


class TestCheckHash:
    @pytest.mark.parametrize("value", ["abc1234", "0" * 64])
    def test_accepts_hex(self, value):
        assert check_hash(value) == value

    @pytest.mark.parametrize("value", ["", "abc", "ABC1234", "../../x", "abc1234\x00", "0" * 65])
    def test_rejects_non_hex(self, value):
        with pytest.raises(UnsafePathError):
            check_hash(value)


class TestEnsureWithin:
    def test_accepts_path_inside_root(self, tmp_path):
        path = tmp_path / "store" / "skill" / "1.0.0-abc1234"
        assert ensure_within(tmp_path / "store", path, "store path") == path

    def test_rejects_traversal(self, tmp_path):
        with pytest.raises(UnsafePathError):
            ensure_within(tmp_path / "store", tmp_path / "store" / ".." / "escape", "store path")

    def test_rejects_root_itself_unless_allowed(self, tmp_path):
        with pytest.raises(UnsafePathError):
            ensure_within(tmp_path, tmp_path, "store path")
        assert ensure_within(tmp_path, tmp_path, "path", allow_root=True) == tmp_path

    def test_rejects_symlink_out_of_root(self, tmp_path):
        root = tmp_path / "store"
        root.mkdir()
        outside = tmp_path / "outside"
        outside.mkdir()
        (root / "skill").symlink_to(outside, target_is_directory=True)

        with pytest.raises(UnsafePathError) as exc:
            ensure_within(root, root / "skill" / "1.0.0-abc1234", "store path")
        assert "outside" in exc.value.cause

    def test_rejects_nul(self, tmp_path):
        with pytest.raises(UnsafePathError):
            ensure_within(tmp_path, tmp_path / "a\x00b", "store path")


class TestCheckChildPath:
    def test_accepts_direct_child_of_a_root(self, tmp_path):
        roots = [tmp_path / ".claude" / "skills", tmp_path / ".agents" / "skills"]
        path = tmp_path / ".agents" / "skills" / "my-skill"
        assert check_child_path(path, roots, "my-skill", "placement path") == path

    def test_accepts_symlinked_root(self, tmp_path):
        real = tmp_path / "dotfiles" / "skills"
        real.mkdir(parents=True)
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "skills").symlink_to(real, target_is_directory=True)
        root = tmp_path / ".claude" / "skills"
        assert check_child_path(root / "my-skill", [root], "my-skill", "placement path")

    @pytest.mark.parametrize(
        "rel",
        ["outside/my-skill", ".claude/skills/nested/my-skill", ".claude/my-skill"],
    )
    def test_rejects_paths_outside_roots(self, tmp_path, rel):
        roots = [tmp_path / ".claude" / "skills"]
        with pytest.raises(UnsafePathError):
            check_child_path(tmp_path / rel, roots, "my-skill", "placement path")

    def test_rejects_traversal_back_into_root(self, tmp_path):
        roots = [tmp_path / ".claude" / "skills"]
        path = tmp_path / ".claude" / "skills" / "x" / ".." / "my-skill"
        with pytest.raises(UnsafePathError):
            check_child_path(path, roots, "my-skill", "placement path")

    def test_rejects_name_mismatch(self, tmp_path):
        roots = [tmp_path / ".claude" / "skills"]
        with pytest.raises(UnsafePathError) as exc:
            check_child_path(roots[0] / "other", roots, "my-skill", "placement path")
        assert "my-skill" in exc.value.cause

    def test_rejects_placement_symlink_out_of_root(self, tmp_path):
        root = tmp_path / ".claude" / "skills"
        root.mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        (root / "my-skill").symlink_to(outside, target_is_directory=True)

        with pytest.raises(UnsafePathError) as exc:
            check_child_path(root / "my-skill", [root], "my-skill", "placement path")
        assert "symlink" in exc.value.cause

    def test_accepts_placement_symlink_within_root(self, tmp_path):
        root = tmp_path / ".claude" / "skills"
        (root / "real").mkdir(parents=True)
        (root / "my-skill").symlink_to(root / "real", target_is_directory=True)

        assert check_child_path(root / "my-skill", [root], "my-skill", "placement path")

    def test_rejects_nul_in_parent(self, tmp_path):
        roots = [tmp_path / ".claude" / "skills"]
        with pytest.raises(UnsafePathError):
            check_child_path(tmp_path / "a\x00b" / "my-skill", roots, "my-skill", "placement path")


class TestCheckTree:
    @pytest.fixture
    def repo(self, tmp_path):
        repo = tmp_path / "repo"
        skill = repo / "skills" / "alpha"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("x")
        (repo / "shared").mkdir()
        (repo / "shared" / "ref.md").write_text("shared")
        (tmp_path / "secret.txt").write_text("secret")
        return repo

    def test_accepts_file_links_inside_repo(self, repo):
        skill = repo / "skills" / "alpha"
        (skill / "ref.md").symlink_to(repo / "shared" / "ref.md")
        (skill / "sub").mkdir()
        (skill / "sub" / "ref.md").symlink_to(repo / "shared" / "ref.md")

        assert check_tree(repo, skill) == skill

    @pytest.mark.parametrize("target", ["shared", "skills/alpha"], ids=["sibling", "loop"])
    def test_rejects_directory_links_even_inside_repo(self, repo, target):
        skill = repo / "skills" / "alpha"
        (skill / "linked").symlink_to(repo / target, target_is_directory=True)

        with pytest.raises(UnsafePathError) as exc:
            check_tree(repo, skill)
        assert "not supported" in exc.value.cause

    def test_accepts_skill_directory_that_is_a_link_inside_repo(self, repo):
        (repo / "skills" / "beta").symlink_to(repo / "skills" / "alpha", target_is_directory=True)

        assert check_tree(repo, repo / "skills" / "beta")

    def test_rejects_file_link_outside_repo(self, repo, tmp_path):
        skill = repo / "skills" / "alpha"
        (skill / "key").symlink_to(tmp_path / "secret.txt")

        with pytest.raises(UnsafePathError, match="symlink in skill directory"):
            check_tree(repo, skill)

    def test_rejects_directory_link_outside_repo(self, repo, tmp_path):
        skill = repo / "skills" / "alpha"
        (skill / "keys").symlink_to(tmp_path, target_is_directory=True)

        with pytest.raises(UnsafePathError):
            check_tree(repo, skill)

    def test_rejects_link_reached_through_another_link(self, repo, tmp_path):
        skill = repo / "skills" / "alpha"
        (repo / "shared" / "key").symlink_to(tmp_path / "secret.txt")
        (skill / "shared").symlink_to(repo / "shared", target_is_directory=True)

        with pytest.raises(UnsafePathError):
            check_tree(repo, skill)

    def test_rejects_skill_directory_that_is_a_link_outside(self, repo, tmp_path):
        outside = tmp_path / "outside-skill"
        outside.mkdir()
        (outside / "SKILL.md").write_text("x")
        (repo / "skills" / "beta").symlink_to(outside, target_is_directory=True)

        with pytest.raises(UnsafePathError):
            check_tree(repo, repo / "skills" / "beta")


class TestRelativeToRoot:
    def test_path_inside_root(self, tmp_path):
        assert relative_to_root(tmp_path / "a" / "b", tmp_path) == Path("a/b")

    def test_path_outside_root(self, tmp_path):
        assert relative_to_root(tmp_path.parent / "other", tmp_path) is None

    def test_root_named_through_a_symlink(self, tmp_path):
        real = tmp_path / "real"
        real.mkdir()
        (tmp_path / "alias").symlink_to(real, target_is_directory=True)

        path = tmp_path / "alias" / ".claude" / "skills" / "x"

        assert relative_to_root(path, real) == Path(".claude/skills/x")
        assert relative_to_root(tmp_path / "alias", real) == Path(".")


class TestFindOutside:
    @pytest.fixture
    def root(self, tmp_path):
        root = tmp_path / "root"
        (root / "skill" / "sub").mkdir(parents=True)
        (root / "skill" / "SKILL.md").write_text("x")
        (tmp_path / "secret.txt").write_text("secret")
        return root

    def test_everything_inside(self, root):
        (root / "skill" / "link.md").symlink_to(root / "skill" / "SKILL.md")

        assert find_outside(root, root / "skill") is None

    def test_top_outside(self, root, tmp_path):
        assert find_outside(root, tmp_path) == tmp_path

    def test_file_link_outside(self, root, tmp_path):
        link = root / "skill" / "sub" / "key"
        link.symlink_to(tmp_path / "secret.txt")

        assert find_outside(root, root / "skill") == link

    def test_link_reached_through_a_linked_directory(self, root, tmp_path):
        (root / "other").mkdir()
        (root / "other" / "key").symlink_to(tmp_path / "secret.txt")
        (root / "skill" / "other").symlink_to(root / "other", target_is_directory=True)

        assert find_outside(root, root / "skill") == root / "skill" / "other" / "key"

    def test_symlink_cycle_ends(self, root):
        (root / "skill" / "sub" / "loop").symlink_to(root / "skill", target_is_directory=True)

        assert find_outside(root, root / "skill") is None

    def test_self_referencing_link_is_refused(self, root):
        loop = root / "skill" / "sub" / "loop"
        loop.symlink_to(loop)

        with pytest.raises(UnsafePathError, match="Cannot resolve local source") as exc:
            find_outside(root, root / "skill")
        assert str(loop) in str(exc.value)

    def test_dangling_link_inside_is_allowed(self, root):
        (root / "skill" / "gone").symlink_to(root / "missing")

        assert find_outside(root, root / "skill") is None

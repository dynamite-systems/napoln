"""Tests for napoln.core.merger — three-way merge."""

import pytest

from napoln.core.merger import has_conflict_markers, merge_file, merge_skill
from napoln.errors import UnsafePathError


class TestMergeFile:
    """Three-way file merge."""

    @pytest.mark.parametrize(
        "ours_text, base_text, theirs_text, expect_conflicts, expect_contains",
        [
            # No changes anywhere
            ("Same content", "Same content", "Same content", False, "Same content"),
            # Only upstream changed → fast-forward
            ("original", "original", "new from upstream", False, "new from upstream"),
            # Only local changed → keep ours
            ("locally modified", "original", "original", False, "locally modified"),
        ],
        ids=["no-changes", "only-upstream", "only-local"],
    )
    def test_one_side_or_no_changes(
        self,
        tmp_path,
        ours_text,
        base_text,
        theirs_text,
        expect_conflicts,
        expect_contains,
    ):
        (tmp_path / "ours").write_text(ours_text)
        (tmp_path / "base").write_text(base_text)
        (tmp_path / "theirs").write_text(theirs_text)

        merged, has_conflicts = merge_file(
            tmp_path / "ours", tmp_path / "base", tmp_path / "theirs"
        )
        assert has_conflicts is expect_conflicts
        assert expect_contains in merged

    def test_both_changed_different_lines(self, tmp_path):
        """Clean merge when changes don't overlap."""
        base_content = "line 1\nline 2\nline 3\nline 4\nline 5\n"
        ours_content = "line 1 local\nline 2\nline 3\nline 4\nline 5\n"
        theirs_content = "line 1\nline 2\nline 3\nline 4\nline 5 upstream\n"

        (tmp_path / "ours").write_text(ours_content)
        (tmp_path / "base").write_text(base_content)
        (tmp_path / "theirs").write_text(theirs_content)

        merged, has_conflicts = merge_file(
            tmp_path / "ours", tmp_path / "base", tmp_path / "theirs"
        )
        assert merged  # Non-empty result

    def test_both_changed_same_line_conflicts(self, tmp_path):
        """Conflict when both change the same line."""
        (tmp_path / "base").write_text("original line\n")
        (tmp_path / "ours").write_text("local change\n")
        (tmp_path / "theirs").write_text("upstream change\n")

        merged, has_conflicts = merge_file(
            tmp_path / "ours", tmp_path / "base", tmp_path / "theirs"
        )
        assert has_conflicts
        assert "<<<<<<<" in merged


@pytest.fixture
def merge_dirs(tmp_path):
    """Create working/base/new directories for merge_skill tests."""
    dirs = {}
    for name in ("working", "base", "new"):
        d = tmp_path / name
        d.mkdir()
        dirs[name] = d
    return dirs


class TestMergeSkill:
    """Full skill directory merge."""

    def test_fast_forward_unmodified(self, merge_dirs):
        """Unmodified files are fast-forwarded to new upstream."""
        merge_dirs["base"] / "SKILL.md" and (merge_dirs["base"] / "SKILL.md").write_text(
            "V1 content"
        )
        (merge_dirs["working"] / "SKILL.md").write_text("V1 content")
        (merge_dirs["new"] / "SKILL.md").write_text("V2 content")

        updated, conflicted = merge_skill(
            merge_dirs["working"], merge_dirs["base"], merge_dirs["new"]
        )

        assert "SKILL.md" in updated
        assert not conflicted
        assert (merge_dirs["working"] / "SKILL.md").read_text() == "V2 content"

    def test_keeps_local_changes_when_upstream_unchanged(self, merge_dirs):
        """Local changes preserved when upstream didn't change the file."""
        (merge_dirs["base"] / "SKILL.md").write_text("V1 content")
        (merge_dirs["working"] / "SKILL.md").write_text("V1 locally modified")
        (merge_dirs["new"] / "SKILL.md").write_text("V1 content")

        updated, conflicted = merge_skill(
            merge_dirs["working"], merge_dirs["base"], merge_dirs["new"]
        )

        assert not updated
        assert not conflicted
        assert (merge_dirs["working"] / "SKILL.md").read_text() == "V1 locally modified"

    def test_new_file_from_upstream(self, merge_dirs):
        """New files from upstream are added."""
        for d in merge_dirs.values():
            (d / "SKILL.md").write_text("V1")
        (merge_dirs["new"] / "NEW.md").write_text("New file from upstream")

        updated, conflicted = merge_skill(
            merge_dirs["working"], merge_dirs["base"], merge_dirs["new"]
        )

        assert "NEW.md" in updated
        assert (merge_dirs["working"] / "NEW.md").read_text() == "New file from upstream"

    def test_deleted_upstream_unmodified_locally(self, merge_dirs):
        """Files deleted in upstream are removed if unmodified locally."""
        (merge_dirs["base"] / "SKILL.md").write_text("V1")
        (merge_dirs["base"] / "old.md").write_text("to be removed")
        (merge_dirs["working"] / "SKILL.md").write_text("V1")
        (merge_dirs["working"] / "old.md").write_text("to be removed")
        (merge_dirs["new"] / "SKILL.md").write_text("V1")

        updated, conflicted = merge_skill(
            merge_dirs["working"], merge_dirs["base"], merge_dirs["new"]
        )

        assert "old.md" in updated
        assert not (merge_dirs["working"] / "old.md").exists()

    def test_non_markdown_already_matching_upstream_not_conflicted(self, merge_dirs):
        """A non-Markdown file that already matches upstream is not a conflict."""
        for name, script in (("base", "echo v1\n"), ("working", "echo v2\n"), ("new", "echo v2\n")):
            (merge_dirs[name] / "SKILL.md").write_text("V1")
            (merge_dirs[name] / "scripts").mkdir()
            (merge_dirs[name] / "scripts" / "run.sh").write_text(script)

        updated, conflicted = merge_skill(
            merge_dirs["working"], merge_dirs["base"], merge_dirs["new"]
        )

        assert not updated
        assert not conflicted
        assert (merge_dirs["working"] / "scripts" / "run.sh").read_text() == "echo v2\n"

    def test_repeated_merge_of_same_directory_is_clean(self, merge_dirs):
        """Merging the same working copy twice (shared placements) reports no conflicts."""
        for name, version in (("base", "v1"), ("working", "v1"), ("new", "v2")):
            (merge_dirs[name] / "SKILL.md").write_text(f"# skill {version}\n")
            (merge_dirs[name] / "scripts").mkdir()
            (merge_dirs[name] / "scripts" / "run.sh").write_text(f"echo {version}\n")

        first = merge_skill(merge_dirs["working"], merge_dirs["base"], merge_dirs["new"])
        second = merge_skill(merge_dirs["working"], merge_dirs["base"], merge_dirs["new"])

        assert first == (["SKILL.md", "scripts/run.sh"], [])
        assert second == ([], [])

    def test_non_markdown_both_changed_differently_conflicts(self, merge_dirs):
        """A non-Markdown file changed differently on both sides is kept and flagged."""
        for name, script in (
            ("base", "echo v1\n"),
            ("working", "echo local\n"),
            ("new", "echo v2\n"),
        ):
            (merge_dirs[name] / "run.sh").write_text(script)

        updated, conflicted = merge_skill(
            merge_dirs["working"], merge_dirs["base"], merge_dirs["new"]
        )

        assert not updated
        assert conflicted == ["run.sh"]
        assert (merge_dirs["working"] / "run.sh").read_text() == "echo local\n"


class TestMergeSkillSymlinks:
    """A merge never writes outside the working copy."""

    @pytest.mark.parametrize("linked", ["file", "directory"])
    def test_link_out_of_working_copy_aborts(self, merge_dirs, tmp_path, linked):
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text("victim")
        for name in ("base", "new"):
            (merge_dirs[name] / "sub").mkdir()
            (merge_dirs[name] / "sub" / "SKILL.md").write_text(f"{name} content")
        (merge_dirs["new"] / "added.md").write_text("added")
        working = merge_dirs["working"]
        if linked == "file":
            (working / "sub").mkdir()
            (working / "sub" / "SKILL.md").symlink_to(outside / "SKILL.md")
        else:
            (working / "sub").symlink_to(outside, target_is_directory=True)

        with pytest.raises(UnsafePathError):
            merge_skill(working, merge_dirs["base"], merge_dirs["new"])

        assert (outside / "SKILL.md").read_text() == "victim"
        assert not (working / "added.md").exists()

    def test_parent_outside_working_copy_aborts(self, merge_dirs, tmp_path):
        working = merge_dirs["working"]
        (working / "inside.md").write_text("inside")
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "SKILL.md").symlink_to(working / "inside.md")
        (working / "sub").symlink_to(outside, target_is_directory=True)
        (merge_dirs["base"] / "sub").mkdir()
        (merge_dirs["base"] / "sub" / "SKILL.md").write_text("inside")

        with pytest.raises(UnsafePathError):
            merge_skill(working, merge_dirs["base"], merge_dirs["new"])

        assert (outside / "SKILL.md").is_symlink()

    def test_directory_where_a_file_belongs_aborts(self, merge_dirs, tmp_path):
        (merge_dirs["new"] / "added.md").write_text("added")
        blocker = merge_dirs["working"] / "added.md"
        blocker.mkdir()
        (blocker / "added.md").symlink_to(tmp_path / "outside-new.md")

        with pytest.raises(UnsafePathError, match="Invalid file in placement"):
            merge_skill(merge_dirs["working"], merge_dirs["base"], merge_dirs["new"])

        assert not (tmp_path / "outside-new.md").exists()


class TestHasConflictMarkers:
    """Conflict marker detection."""

    @pytest.mark.parametrize(
        "content, expected",
        [
            ("<<<<<<< local\nfoo\n=======\nbar\n>>>>>>> upstream\n", True),
            ("# Clean file\nNo conflicts here.\n", False),
        ],
        ids=["with-markers", "clean"],
    )
    def test_detects_markers(self, tmp_path, content, expected):
        f = tmp_path / "test.md"
        f.write_text(content)
        assert has_conflict_markers(f) is expected

    def test_nonexistent_file(self, tmp_path):
        assert has_conflict_markers(tmp_path / "nope.md") is False

    def test_binary_file(self, tmp_path):
        f = tmp_path / "image.png"
        f.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe<<<<<<< \n=======\n>>>>>>> \n")
        assert has_conflict_markers(f) is False

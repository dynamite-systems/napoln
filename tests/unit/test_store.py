"""Tests for napoln.core.store — content-addressed store operations."""

import os
from pathlib import Path

import pytest

from napoln.core.store import (
    get_stored_skill,
    list_stored_versions,
    store_skill,
    verify_store_entry,
)
from napoln.errors import StoreError


@pytest.fixture
def store_home(tmp_path):
    """Napoln home with store and cache dirs."""
    nh = tmp_path / ".napoln"
    nh.mkdir()
    (nh / "store").mkdir()
    return nh


class TestStoreSkill:
    """Storing skills in the content-addressed store."""

    def test_stores_skill(self, skill_builder, store_home):
        """A skill is stored with version-hash directory name."""
        skill_dir = skill_builder("my-skill")
        store_path, content_hash = store_skill(skill_dir, "my-skill", "1.0.0", store_home)

        assert store_path.exists()
        assert store_path.name == f"1.0.0-{content_hash}"
        assert (store_path / "SKILL.md").exists()

    def test_idempotent(self, skill_builder, store_home):
        """Storing the same skill twice is a no-op."""
        skill_dir = skill_builder("my-skill")

        path1, hash1 = store_skill(skill_dir, "my-skill", "1.0.0", store_home)
        path2, hash2 = store_skill(skill_dir, "my-skill", "1.0.0", store_home)

        assert path1 == path2
        assert hash1 == hash2

    def test_different_versions(self, skill_builder, store_home):
        """Different content produces different store entries."""
        skill_v1 = skill_builder("my-skill", version="1.0.0", body="# V1")
        path1, hash1 = store_skill(skill_v1, "my-skill", "1.0.0", store_home)

        skill_v2 = skill_builder("my-skill", version="2.0.0", body="# V2")
        path2, hash2 = store_skill(skill_v2, "my-skill", "2.0.0", store_home)

        assert path1 != path2
        assert hash1 != hash2

    @pytest.mark.parametrize(
        "exc",
        [OSError("disk full"), KeyboardInterrupt()],
        ids=["os-error", "interrupted"],
    )
    def test_failed_store_leaves_no_temp_dir(self, skill_builder, store_home, monkeypatch, exc):
        """A failure after copying must not leave a partial temp entry behind."""
        skill_dir = skill_builder("my-skill")

        def failing_rename(self, target):
            raise exc

        monkeypatch.setattr(Path, "rename", failing_rename)

        with pytest.raises(type(exc)):
            store_skill(skill_dir, "my-skill", "1.0.0", store_home)

        assert list((store_home / "store" / "my-skill").iterdir()) == []

    @pytest.mark.parametrize(
        "recursive_step", ["napoln.core.store.hash_skill", "napoln.core.store.shutil.copytree"]
    )
    def test_too_deep_tree_raises_store_error(
        self, skill_builder, store_home, monkeypatch, recursive_step
    ):
        """Hashing and copying recurse per directory, so a deep enough tree exhausts the stack."""
        skill_dir = skill_builder("my-skill")
        (store_home / "store" / "my-skill").mkdir(parents=True)

        def too_deep(*_args, **_kwargs):
            raise RecursionError("maximum recursion depth exceeded")

        monkeypatch.setattr(recursive_step, too_deep)

        with pytest.raises(StoreError, match="too deeply nested"):
            store_skill(skill_dir, "my-skill", "1.0.0", store_home)

        assert list((store_home / "store" / "my-skill").iterdir()) == []

    def test_non_utf8_file_name_raises_store_error(self, skill_builder, store_home):
        skill_dir = skill_builder("my-skill")
        try:
            (skill_dir / os.fsdecode(b"bad\xff.txt")).write_text("x")
        except OSError:
            pytest.skip("filesystem rejects non-UTF-8 file names")

        with pytest.raises(StoreError, match="not valid UTF-8"):
            store_skill(skill_dir, "my-skill", "1.0.0", store_home)

        assert not (store_home / "store" / "my-skill").exists()

    def test_non_utf8_file_name_in_existing_entry_raises_store_error(
        self, skill_builder, store_home
    ):
        skill_dir = skill_builder("my-skill")
        store_path, _ = store_skill(skill_dir, "my-skill", "1.0.0", store_home)
        try:
            (store_path / os.fsdecode(b"bad\xff.txt")).write_text("x")
        except OSError:
            pytest.skip("filesystem rejects non-UTF-8 file names")

        with pytest.raises(StoreError, match="not valid UTF-8"):
            store_skill(skill_dir, "my-skill", "1.0.0", store_home)

    def test_excludes_napoln_file(self, skill_builder, store_home):
        """The .napoln provenance file is not stored."""
        skill_dir = skill_builder("my-skill")
        (skill_dir / ".napoln").write_text('version = "1.0.0"')

        store_path, _ = store_skill(skill_dir, "my-skill", "1.0.0", store_home)
        assert not (store_path / ".napoln").exists()


class TestGetStoredSkill:
    """Looking up stored skills."""

    def test_found(self, skill_builder, store_home):
        skill_dir = skill_builder("my-skill")
        _, content_hash = store_skill(skill_dir, "my-skill", "1.0.0", store_home)
        result = get_stored_skill("my-skill", "1.0.0", content_hash, store_home)

        assert result is not None
        assert result.exists()

    def test_not_found(self, store_home):
        result = get_stored_skill("nope", "1.0.0", "0000000", store_home)
        assert result is None


class TestListStoredVersions:
    """Listing stored versions of a skill."""

    def test_lists_versions(self, skill_builder, store_home):
        for ver, body in [("1.0.0", "# V1"), ("2.0.0", "# V2")]:
            skill = skill_builder("my-skill", version=ver, body=body)
            store_skill(skill, "my-skill", ver, store_home)

        versions = list_stored_versions("my-skill", store_home)
        assert len(versions) == 2
        ver_strings = [v[0] for v in versions]
        assert "1.0.0" in ver_strings
        assert "2.0.0" in ver_strings

    def test_empty(self, store_home):
        versions = list_stored_versions("nope", store_home)
        assert versions == []


class TestVerifyStoreEntry:
    """Store entry integrity verification."""

    def test_valid_entry(self, skill_builder, store_home):
        skill_dir = skill_builder("my-skill")
        store_path, _ = store_skill(skill_dir, "my-skill", "1.0.0", store_home)
        assert verify_store_entry(store_path) is True

    def test_corrupted_entry(self, skill_builder, store_home):
        skill_dir = skill_builder("my-skill")
        store_path, _ = store_skill(skill_dir, "my-skill", "1.0.0", store_home)

        (store_path / "SKILL.md").write_text("CORRUPTED")
        assert verify_store_entry(store_path) is False

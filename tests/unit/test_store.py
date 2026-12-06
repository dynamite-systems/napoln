"""Tests for napoln.core.store — content-addressed store operations."""

import os
from pathlib import Path

import pytest

from napoln.core.store import (
    get_stored_skill,
    iter_store_entries,
    list_stored_versions,
    store_skill,
    verify_store_entry,
)
from napoln.errors import StoreError, UnsafePathError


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


class TestUnsafeStorePaths:
    """Names, versions, and hashes are checked before they become store paths."""

    @pytest.mark.parametrize(
        "name, version",
        [
            ("my-skill", "../../escape"),
            ("my-skill", "{tmp}/escape"),
            ("my-skill", "1.0\x00x"),
            ("my-skill", ""),
            ("my-skill", "a/../../escape"),
            ("../escape", "1.0.0"),
            ("a/b", "1.0.0"),
            ("", "1.0.0"),
        ],
        ids=[
            "version-parent",
            "version-absolute",
            "version-nul",
            "version-empty",
            "version-inner-parent",
            "name-parent",
            "name-separator",
            "name-empty",
        ],
    )
    def test_store_skill_rejects(self, skill_builder, store_home, tmp_path, name, version):
        skill_dir = skill_builder("my-skill")
        before = sorted(tmp_path.rglob("*"))

        with pytest.raises(UnsafePathError):
            store_skill(skill_dir, name, version.format(tmp=tmp_path), store_home)

        assert sorted(tmp_path.rglob("*")) == before

    @pytest.mark.parametrize(
        "name, version, content_hash",
        [
            ("../escape", "1.0.0", "abc1234"),
            ("my-skill", "../../escape", "abc1234"),
            ("my-skill", "1.0.0", "../../escape"),
            ("my-skill", "1.0.0", ""),
        ],
        ids=["name", "version", "hash", "empty-hash"],
    )
    def test_get_stored_skill_rejects(self, store_home, name, version, content_hash):
        with pytest.raises(UnsafePathError):
            get_stored_skill(name, version, content_hash, store_home)

    def test_list_stored_versions_rejects_unsafe_name(self, store_home):
        with pytest.raises(UnsafePathError):
            list_stored_versions("../store", store_home)

    def test_symlinked_skill_dir_out_of_store_is_rejected(
        self, skill_builder, store_home, tmp_path
    ):
        outside = tmp_path / "outside"
        outside.mkdir()
        (store_home / "store" / "my-skill").symlink_to(outside, target_is_directory=True)

        with pytest.raises(UnsafePathError):
            store_skill(skill_builder("my-skill"), "my-skill", "1.0.0", store_home)

        assert list(outside.iterdir()) == []

    def test_branch_version_with_slash_is_one_entry(self, skill_builder, store_home):
        skill_dir = skill_builder("my-skill")

        store_path, content_hash = store_skill(skill_dir, "my-skill", "feature/x", store_home)

        skill_store = store_home / "store" / "my-skill"
        assert store_path == skill_store / f"feature%2Fx-{content_hash}"
        assert (store_path / "SKILL.md").is_file()
        assert [p.name for p in skill_store.iterdir()] == [store_path.name]
        assert get_stored_skill("my-skill", "feature/x", content_hash, store_home) == store_path
        assert [v[0] for v in list_stored_versions("my-skill", store_home)] == ["feature/x"]
        assert iter_store_entries(store_home) == [store_path]
        assert verify_store_entry(store_path)

    def test_branch_version_cannot_nest_inside_another_entry(self, skill_builder, store_home):
        first, content_hash = store_skill(
            skill_builder("my-skill"), "my-skill", "1.0.0", store_home
        )

        nested, _ = store_skill(
            skill_builder("my-skill", body="# other"),
            "my-skill",
            f"1.0.0-{content_hash}/x",
            store_home,
        )

        assert nested.parent == first.parent
        assert sorted(p.name for p in first.iterdir()) == ["SKILL.md"]

    def test_gc_keeps_referenced_entry_from_older_nested_layout(
        self, skill_builder, store_home, monkeypatch, tmp_path
    ):
        from napoln.commands.config import run_config_gc
        from napoln.core import manifest

        monkeypatch.setenv("NAPOLN_HOME", str(store_home))
        monkeypatch.chdir(tmp_path)
        legacy = store_home / "store" / "my-skill" / "1.0.0-abc1234" / "x-def5678"
        legacy.mkdir(parents=True)
        (legacy / "SKILL.md").write_text("old")
        mf = manifest.Manifest()
        manifest.add_skill_to_manifest(mf, "my-skill", "o/r", "1.0.0-abc1234/x", "def5678", {})
        manifest.write_manifest(mf, store_home / "manifest.toml")

        assert run_config_gc() == 0

        assert (legacy / "SKILL.md").is_file()

    def test_version_too_long_once_encoded_is_rejected(self, skill_builder, tmp_path):
        napoln_home = tmp_path / "fresh-home"
        version = "a/" * 69 + "a"

        with pytest.raises(UnsafePathError, match="Invalid version") as exc:
            store_skill(skill_builder("my-skill"), "my-skill", version, napoln_home)

        assert "longer than" in exc.value.cause
        assert not napoln_home.exists()

    def test_overlong_legacy_name_is_a_miss(self, store_home):
        (store_home / "store" / "my-skill" / "a").mkdir(parents=True)

        assert get_stored_skill("my-skill", "a/" + "b" * 198, "f" * 64, store_home) is None

    def test_long_version_from_older_nested_layout_is_still_found(self, store_home):
        version = "a/" * 61 + "a"
        legacy = store_home / "store" / "my-skill" / f"{version}-abc1234"
        legacy.mkdir(parents=True)

        assert get_stored_skill("my-skill", version, "abc1234", store_home) == legacy

    def test_finds_entry_from_older_nested_layout(self, skill_builder, store_home):
        skill_dir = skill_builder("my-skill")
        _, content_hash = store_skill(skill_dir, "my-skill", "1.0.0", store_home)
        legacy = store_home / "store" / "my-skill" / "feature" / f"x-{content_hash}"
        legacy.mkdir(parents=True)
        (legacy / "SKILL.md").write_text("old")

        assert get_stored_skill("my-skill", "feature/x", content_hash, store_home) == legacy

    def test_namespaced_install_id_is_accepted(self, skill_builder, store_home):
        store_path, _ = store_skill(
            skill_builder("my-skill"), "owner.repo:my-skill", "1.0.0", store_home
        )
        assert store_path.parent.name == "owner.repo:my-skill"


class TestIterStoreEntries:
    def test_skips_symlinks_and_non_entries(self, skill_builder, store_home, tmp_path):
        entry, _ = store_skill(skill_builder("my-skill"), "my-skill", "1.0.0", store_home)
        store = store_home / "store"
        outside = tmp_path / "outside"
        (outside / "1.0.0-abc1234").mkdir(parents=True)
        (store / "linked").symlink_to(outside, target_is_directory=True)
        (store / "my-skill" / "1.0.0-fffffff").symlink_to(outside, target_is_directory=True)
        (store / "my-skill" / "feature").mkdir()
        (store / "my-skill" / ".1.0.0-abc1234.tmp").mkdir()

        assert iter_store_entries(store_home) == [entry]

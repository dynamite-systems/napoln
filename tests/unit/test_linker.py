"""Tests for napoln.core.linker — reflink/copy placement."""

from __future__ import annotations

import importlib.metadata
import os
import tomllib
from pathlib import Path

import pytest
from reflink.error import ReflinkImpossibleError

from napoln.core.linker import clone_file, place_skill, restore_placement, write_provenance
from napoln.errors import PlacementError


@pytest.fixture
def store_skill(tmp_path):
    """Create a store skill with SKILL.md and a script."""
    store = tmp_path / "store" / "my-skill"
    store.mkdir(parents=True)
    (store / "SKILL.md").write_text("# Hello")
    (store / "scripts").mkdir()
    (store / "scripts" / "run.sh").write_text("#!/bin/bash")
    return store


class TestPlaceSkill:
    """Skill placement via reflink with copy fallback."""

    def test_places_all_files(self, tmp_path, store_skill):
        """All files from store are placed in target directory."""
        target = tmp_path / "target" / "my-skill"
        place_skill(store_skill, target)

        assert (target / "SKILL.md").read_text() == "# Hello"
        assert (target / "scripts" / "run.sh").read_text() == "#!/bin/bash"

    def test_returns_link_mode(self, tmp_path, store_skill):
        """Returns 'clone' or 'copy' depending on filesystem support."""
        target = tmp_path / "target" / "my-skill"
        mode = place_skill(store_skill, target)
        assert mode in ("clone", "copy")

    def test_creates_parent_directories(self, tmp_path, store_skill):
        """Target parent directories are created if they don't exist."""
        target = tmp_path / "deep" / "nested" / "path" / "my-skill"
        place_skill(store_skill, target)
        assert (target / "SKILL.md").exists()

    @pytest.mark.parametrize(
        "existing_content",
        [None, "# Old"],
        ids=["fresh", "overwrite"],
    )
    def test_overwrite_behavior(self, tmp_path, store_skill, existing_content):
        target = tmp_path / "target" / "my-skill"
        target.mkdir(parents=True)
        if existing_content:
            (target / "SKILL.md").write_text(existing_content)

        place_skill(store_skill, target)
        assert (target / "SKILL.md").read_text() == "# Hello"

    def test_preserves_subdirectory_structure(self, tmp_path):
        """Nested directories are preserved during placement."""
        store = tmp_path / "store" / "my-skill"
        store.mkdir(parents=True)
        (store / "SKILL.md").write_text("# Root")
        refs = store / "references"
        refs.mkdir()
        (refs / "guide.md").write_text("# Guide")
        deep = refs / "deep"
        deep.mkdir()
        (deep / "nested.md").write_text("# Nested")

        target = tmp_path / "target" / "my-skill"
        place_skill(store, target)

        assert (target / "references" / "guide.md").read_text() == "# Guide"
        assert (target / "references" / "deep" / "nested.md").read_text() == "# Nested"

    @pytest.mark.parametrize(
        "error",
        [
            Exception("BUG: errno ENOTSUP not implemented"),
            ReflinkImpossibleError("EXDEV"),
            NotImplementedError(),
            OSError("EINVAL"),
        ],
        ids=["unmapped-errno", "impossible", "not-implemented", "oserror"],
    )
    def test_falls_back_to_copy_when_reflink_fails(self, tmp_path, store_skill, monkeypatch, error):
        """Any reflink failure, including its bare Exception for unmapped errnos, copies."""

        def failing_reflink(src: str, dst: str) -> None:
            raise error

        monkeypatch.setattr("reflink.reflink", failing_reflink)
        target = tmp_path / "target" / "my-skill"

        assert place_skill(store_skill, target) == "copy"
        assert (target / "SKILL.md").read_text() == "# Hello"
        assert (target / "scripts" / "run.sh").read_text() == "#!/bin/bash"

    def test_unencodable_path_places_nothing(self, tmp_path, store_skill, monkeypatch):
        """A path reflink cannot encode fails before any file is copied."""

        def unencodable(src: str, dst: str) -> None:
            raise UnicodeEncodeError("utf-8", "bad\udcff", 3, 4, "surrogates not allowed")

        monkeypatch.setattr("reflink.reflink", unencodable)
        target = tmp_path / "target" / "my-skill"

        with pytest.raises(PlacementError, match="not valid UTF-8"):
            place_skill(store_skill, target)

        assert not any(p.is_file() for p in target.rglob("*"))


class TestCloneFile:
    """File-level clone with copy fallback."""

    @pytest.fixture
    def src_file(self, tmp_path):
        src = tmp_path / "src.txt"
        src.write_text("hello")
        return src

    def test_content_matches(self, tmp_path, src_file):
        dst = tmp_path / "dst.txt"
        clone_file(src_file, dst)
        assert dst.read_text() == "hello"

    def test_independence(self, tmp_path, src_file):
        """Modifying the clone does not affect the original."""
        dst = tmp_path / "dst.txt"
        clone_file(src_file, dst)
        dst.write_text("modified")
        assert src_file.read_text() == "hello"

    def test_returns_mode(self, tmp_path, src_file):
        """Returns 'clone' or 'copy'."""
        dst = tmp_path / "dst.txt"
        mode = clone_file(src_file, dst)
        assert mode in ("clone", "copy")

    def test_programming_errors_propagate(self, tmp_path, src_file, monkeypatch):
        """Exception subclasses outside reflink's failure modes are not masked by the fallback."""

        def broken_reflink(src: str, dst: str) -> None:
            raise TypeError("bad argument")

        monkeypatch.setattr("reflink.reflink", broken_reflink)

        with pytest.raises(TypeError):
            clone_file(src_file, tmp_path / "dst.txt")


class TestRestorePlacement:
    """restore_placement — idempotent placement from store."""

    def test_places_when_missing(self, tmp_path, skill_builder):
        skill_path = skill_builder(name="restore-test")
        from napoln.core import store as store_mod

        napoln_home = tmp_path / ".napoln"
        napoln_home.mkdir()
        (napoln_home / "store").mkdir()
        store_path, content_hash = store_mod.store_skill(
            skill_path, "restore-test", "1.0.0", napoln_home
        )

        placement = tmp_path / "agents" / "skills" / "restore-test"
        result = restore_placement(store_path, placement, "owner/repo", "1.0.0", content_hash)

        assert result is not None
        assert (placement / "SKILL.md").exists()
        assert (placement / ".napoln").exists()

    def test_skips_when_already_exists(self, tmp_path, skill_builder):
        skill_path = skill_builder(name="exists-test")
        from napoln.core import store as store_mod

        napoln_home = tmp_path / ".napoln"
        napoln_home.mkdir()
        (napoln_home / "store").mkdir()
        store_path, content_hash = store_mod.store_skill(
            skill_path, "exists-test", "1.0.0", napoln_home
        )

        placement = tmp_path / "agents" / "skills" / "exists-test"
        placement.mkdir(parents=True)
        (placement / "SKILL.md").write_text("already here")

        result = restore_placement(store_path, placement, "owner/repo", "1.0.0", content_hash)

        assert result is None
        assert (placement / "SKILL.md").read_text() == "already here"


class TestWriteProvenance:
    """write_provenance — .napoln tracking metadata."""

    def test_records_installed_napoln_version(self, tmp_path: Path) -> None:
        """Provenance records the installed napoln package version."""
        target = tmp_path / "placement"
        target.mkdir()

        write_provenance(target, "owner/repo", "1.0.0", "abc123", "copy")

        data = tomllib.loads((target / ".napoln").read_text())
        assert data["napoln_version"] == importlib.metadata.version("napoln")

    def test_unencodable_source_raises_placement_error(self, tmp_path: Path) -> None:
        """A source path with non-UTF-8 bytes is reported as a placement failure."""
        target = tmp_path / "placement"
        target.mkdir()

        with pytest.raises(PlacementError, match="provenance"):
            write_provenance(target, os.fsdecode(b"/skills/bad\xff/my-skill"), "1.0.0", "a", "copy")

    def test_replaces_provenance_symlink_instead_of_following_it(self, tmp_path: Path) -> None:
        target = tmp_path / "placement"
        target.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("victim")
        (target / ".napoln").symlink_to(outside)

        write_provenance(target, "owner/repo", "1.0.0", "abc1234", "copy")

        assert outside.read_text() == "victim"
        assert not (target / ".napoln").is_symlink()
        assert 'version = "1.0.0"' in (target / ".napoln").read_text()

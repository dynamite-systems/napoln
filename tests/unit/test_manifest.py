"""Tests for napoln.core.manifest — manifest TOML read/write."""

import os

import pytest
import tomli_w

from napoln.core.manifest import (
    AgentPlacement,
    Manifest,
    SkillEntry,
    add_skill_to_manifest,
    check_project_root,
    is_global_manifest,
    placement_record,
    read_manifest,
    remove_skill_from_manifest,
    source_record,
    write_manifest,
)
from napoln.errors import ManifestError


class TestReadWriteManifest:
    """Manifest serialization round-trips correctly."""

    def test_empty_manifest(self, tmp_path):
        """Reading a non-existent manifest returns empty Manifest."""
        mf = read_manifest(tmp_path / "manifest.toml")
        assert mf.schema_version == 1
        assert mf.skills == {}

    def test_round_trip(self, tmp_path):
        """Writing then reading produces identical data."""
        path = tmp_path / "manifest.toml"

        mf = Manifest()
        mf.skills["my-skill"] = SkillEntry(
            source="github.com/owner/repo",
            version="1.0.0",
            store_hash="abc1234",
            installed="2026-04-14T10:00:00Z",
            updated="2026-04-14T10:00:00Z",
            agents={
                "claude-code": AgentPlacement(
                    path="~/.claude/skills/my-skill",
                    link_mode="clone",
                    scope="global",
                ),
            },
        )

        write_manifest(mf, path)
        loaded = read_manifest(path)

        assert loaded.schema_version == 1
        assert "my-skill" in loaded.skills
        entry = loaded.skills["my-skill"]
        assert entry.source == "github.com/owner/repo"
        assert entry.version == "1.0.0"
        assert entry.store_hash == "abc1234"
        assert "claude-code" in entry.agents
        assert entry.agents["claude-code"].link_mode == "clone"

    def test_multiple_skills(self, tmp_path):
        """Multiple skills serialize correctly."""
        path = tmp_path / "manifest.toml"

        mf = Manifest()
        for name in ["alpha", "beta", "gamma"]:
            mf.skills[name] = SkillEntry(
                source=f"local/{name}",
                version="1.0.0",
                store_hash="abc1234",
                installed="2026-04-14T10:00:00Z",
                updated="2026-04-14T10:00:00Z",
            )

        write_manifest(mf, path)
        loaded = read_manifest(path)

        assert set(loaded.skills.keys()) == {"alpha", "beta", "gamma"}

    def test_creates_parent_dirs(self, tmp_path):
        """Writing creates parent directories if needed."""
        path = tmp_path / "deep" / "nested" / "manifest.toml"
        write_manifest(Manifest(), path)
        assert path.exists()

    def test_atomic_write_preserves_prior_contents_on_failure(self, tmp_path, monkeypatch):
        """If the write is interrupted mid-stream, the original manifest must survive."""
        from pathlib import Path as _Path

        path = tmp_path / "manifest.toml"

        # Seed a known-good manifest.
        original = Manifest()
        original.skills["alpha"] = SkillEntry(
            source="local/alpha",
            version="1.0.0",
            store_hash="abc1234",
            installed="2026-04-14T10:00:00Z",
            updated="2026-04-14T10:00:00Z",
        )
        write_manifest(original, path)
        original_bytes = path.read_bytes()

        # Simulate an interruption: the bytes have started to land on disk,
        # but the write does not complete. A non-atomic writer clobbers the
        # target; an atomic writer must leave the target untouched.
        real_write_text = _Path.write_text

        def failing_write_text(self, data, *args, **kwargs):
            # Write a truncated prefix, then raise to mimic a killed process.
            real_write_text(self, data[: len(data) // 2], *args, **kwargs)
            raise RuntimeError("simulated interruption")

        monkeypatch.setattr(_Path, "write_text", failing_write_text)

        replacement = Manifest()
        replacement.skills["beta"] = SkillEntry(
            source="local/beta",
            version="2.0.0",
            store_hash="def5678",
            installed="2026-04-14T11:00:00Z",
            updated="2026-04-14T11:00:00Z",
        )
        with pytest.raises(RuntimeError, match="simulated interruption"):
            write_manifest(replacement, path)

        # Target must still contain the original contents and no stray temp file.
        assert path.read_bytes() == original_bytes
        leftovers = sorted(p.name for p in tmp_path.iterdir() if p.name != "manifest.toml")
        assert leftovers == [], f"unexpected files: {leftovers}"

    @pytest.mark.parametrize(
        "content",
        [
            b"[invalid toml",
            b'[napoln]\nschema = "\xff"\n',
            b"x = " + b"1" * 5000 + b"\n",
            b"napoln = 1\n",
            b"skills = []\n",
            b"[skills]\nalpha = 1\n",
            b"[skills.alpha]\nagents = []\n",
            b'[skills.alpha.agents]\nclaude-code = "x"\n',
            b"[skills.alpha]\nsource = []\n",
            b"[skills.alpha.agents.claude-code]\npath = []\n",
            b"x = " + b"[" * 5000 + b"]" * 5000 + b"\n",
        ],
        ids=[
            "invalid-toml",
            "invalid-utf8",
            "oversized-int",
            "napoln-not-table",
            "skills-not-table",
            "skill-not-table",
            "agents-not-table",
            "agent-not-table",
            "skill-field-wrong-type",
            "agent-field-wrong-type",
            "deeply-nested",
        ],
    )
    @pytest.mark.usefixtures("default_int_digit_limit")
    def test_unreadable_manifest_raises_manifest_error(self, tmp_path, content):
        """Corrupt manifests surface as ManifestError, not a raw parser exception."""
        path = tmp_path / "manifest.toml"
        path.write_bytes(content)

        with pytest.raises(ManifestError, match="Could not read manifest"):
            read_manifest(path)

    def test_overlapping_writes_do_not_share_a_temp_file(self, tmp_path, monkeypatch):
        """A second writer that runs mid-write must not consume or clobber the first's temp file."""
        path = tmp_path / "manifest.toml"
        first, second = Manifest(), Manifest()
        for mf, name in ((first, "alpha"), (second, "beta")):
            mf.skills[name] = SkillEntry(
                source=f"local/{name}",
                version="1.0.0",
                store_hash="abc1234",
                installed="2026-04-14T10:00:00Z",
                updated="2026-04-14T10:00:00Z",
            )
        real_replace = os.replace
        interleaved = []

        def replace_with_overlapping_writer(src, dst):
            if not interleaved:
                interleaved.append(src)
                write_manifest(second, path)
            real_replace(src, dst)

        monkeypatch.setattr(os, "replace", replace_with_overlapping_writer)

        write_manifest(first, path)

        assert set(read_manifest(path).skills) == {"alpha"}
        assert [p.name for p in tmp_path.iterdir()] == ["manifest.toml"]


def _write_project_manifest(path, placement):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        tomli_w.dumps(
            {
                "napoln": {"schema": 1},
                "skills": {
                    "my-skill": {
                        "source": "github.com/owner/repo",
                        "version": "1.0.0",
                        "store_hash": "abc1234",
                        "installed": "",
                        "updated": "",
                        "agents": {
                            "claude-code": {
                                "path": placement,
                                "link_mode": "copy",
                                "scope": "project",
                            }
                        },
                    }
                },
            }
        )
    )


class TestProjectPlacementPaths:
    """Project placement paths are stored relative to the project root."""

    def test_placement_record_is_relative_for_project_scope(self, tmp_path):
        path = tmp_path / ".claude" / "skills" / "my-skill"

        assert placement_record(path, "project", tmp_path) == ".claude/skills/my-skill"
        assert placement_record(path, "global") == str(path)

    def test_relative_placement_round_trip(self, tmp_path):
        path = tmp_path / ".napoln" / "manifest.toml"
        _write_project_manifest(path, ".claude/skills/my-skill")

        mf = read_manifest(path, tmp_path)
        write_manifest(mf, path)

        assert read_manifest(path, tmp_path).skills["my-skill"].agents["claude-code"].path == (
            ".claude/skills/my-skill"
        )
        assert '"/' not in path.read_text()

    def test_absolute_path_inside_project_is_read_as_relative(self, tmp_path):
        path = tmp_path / ".napoln" / "manifest.toml"
        _write_project_manifest(path, str(tmp_path / ".claude" / "skills" / "my-skill"))

        mf = read_manifest(path, tmp_path)

        assert mf.skills["my-skill"].agents["claude-code"].path == ".claude/skills/my-skill"

    def test_absolute_path_outside_project_is_kept(self, tmp_path):
        path = tmp_path / "project" / ".napoln" / "manifest.toml"
        elsewhere = str(tmp_path / "elsewhere" / ".claude" / "skills" / "my-skill")
        _write_project_manifest(path, elsewhere)

        mf = read_manifest(path, tmp_path / "project")

        assert mf.skills["my-skill"].agents["claude-code"].path == elsewhere

    @pytest.mark.parametrize(
        "source, scope, expected",
        [
            ("{root}/skills/my-skill", "project", "./skills/my-skill"),
            ("{root}", "project", "."),
            ("{other}/my-skill", "project", "{other}/my-skill"),
            ("github.com/owner/repo", "project", "github.com/owner/repo"),
            ("bundled", "project", "bundled"),
            ("{root}/skills/my-skill", "global", "{root}/skills/my-skill"),
        ],
        ids=["inside", "root", "outside", "git", "bundled", "global"],
    )
    def test_source_record(self, tmp_path, source, scope, expected):
        root = tmp_path / "project"
        other = tmp_path / "other"

        result = source_record(source.format(root=root, other=other), scope, root)

        assert result == expected.format(root=root, other=other)

    def test_absolute_local_source_inside_project_is_read_as_relative(self, tmp_path):
        path = tmp_path / ".napoln" / "manifest.toml"
        _write_project_manifest(path, ".claude/skills/my-skill")
        text = path.read_text().replace(
            '"github.com/owner/repo"', f'"{tmp_path / "skills" / "my-skill"}"'
        )
        path.write_text(text)

        assert read_manifest(path, tmp_path).skills["my-skill"].source == "./skills/my-skill"

    def test_without_project_root_paths_are_unchanged(self, tmp_path):
        path = tmp_path / ".napoln" / "manifest.toml"
        absolute = str(tmp_path / ".claude" / "skills" / "my-skill")
        _write_project_manifest(path, absolute)

        assert read_manifest(path).skills["my-skill"].agents["claude-code"].path == absolute


class TestIsGlobalManifest:
    """A project command must not treat the global manifest as a project manifest."""

    def test_home_directory_with_default_napoln_home(self, tmp_path):
        napoln_home = tmp_path / ".napoln"
        napoln_home.mkdir()

        assert is_global_manifest(napoln_home, tmp_path)
        with pytest.raises(ManifestError, match="global manifest"):
            check_project_root(napoln_home, tmp_path)

    def test_other_project(self, tmp_path):
        napoln_home = tmp_path / "home" / ".napoln"
        (tmp_path / "project" / ".napoln").mkdir(parents=True)
        napoln_home.mkdir(parents=True)

        assert not is_global_manifest(napoln_home, tmp_path / "project")
        check_project_root(napoln_home, tmp_path / "project")

    def test_manifest_linked_to_the_global_manifest(self, tmp_path):
        napoln_home = tmp_path / "home" / ".napoln"
        napoln_home.mkdir(parents=True)
        (napoln_home / "manifest.toml").write_text("")
        (tmp_path / "project" / ".napoln").mkdir(parents=True)
        (tmp_path / "project" / ".napoln" / "manifest.toml").symlink_to(
            napoln_home / "manifest.toml"
        )

        assert is_global_manifest(napoln_home, tmp_path / "project")

    def test_differently_cased_napoln_home(self, tmp_path):
        (tmp_path / ".napoln").mkdir()
        if not (tmp_path / ".NAPOLN").exists():
            pytest.skip("filesystem is case-sensitive")

        assert is_global_manifest(tmp_path / ".NAPOLN", tmp_path)

    def test_symlink_loop_is_not_the_global_manifest(self, tmp_path):
        napoln_home = tmp_path / "home" / ".napoln"
        napoln_home.mkdir(parents=True)
        project = tmp_path / "project"
        project.mkdir()
        (project / ".napoln").symlink_to(project / ".napoln")

        try:
            assert not is_global_manifest(napoln_home, project)
        except ManifestError as e:
            assert "Could not resolve" in str(e)


class TestAddSkillToManifest:
    """Adding skills to the manifest."""

    def test_add_new_skill(self):
        mf = Manifest()
        mf = add_skill_to_manifest(
            mf,
            "my-skill",
            "github.com/owner/repo",
            "1.0.0",
            "abc1234",
            {
                "claude-code": AgentPlacement(
                    path="~/.claude/skills/my-skill", link_mode="clone", scope="global"
                )
            },
        )

        assert "my-skill" in mf.skills
        assert mf.skills["my-skill"].version == "1.0.0"

    def test_round_trips_namespaced_skill_name(self, tmp_path):
        """Namespaced install ids round-trip and preserve the upstream name.

        TOML treats '.' as a key separator unless quoted; this test also guards
        against a regression where tomli_w (or a future replacement) stops
        quoting. The `name` field carries the upstream identity separately
        from the install id used as the dict key.
        """
        install_id = "obra.superpowers:writing-skills"
        mf = Manifest()
        mf = add_skill_to_manifest(
            mf,
            install_id,
            "github.com/obra/superpowers",
            "1.0.0",
            "abc123",
            {},
            name="writing-skills",
        )

        path = tmp_path / "manifest.toml"
        write_manifest(mf, path)

        reloaded = read_manifest(path)
        assert install_id in reloaded.skills
        entry = reloaded.skills[install_id]
        assert entry.source == "github.com/obra/superpowers"
        assert entry.version == "1.0.0"
        assert entry.name == "writing-skills"

    def test_back_fills_name_from_dict_key_for_legacy_manifests(self, tmp_path):
        """A manifest written before the `name` field existed must still read
        cleanly: the upstream name is back-filled from the dict key."""
        path = tmp_path / "manifest.toml"
        path.write_text(
            "[napoln]\nschema = 1\n\n"
            "[skills.my-skill]\n"
            'source = "github.com/owner/repo"\n'
            'version = "1.0.0"\n'
            'store_hash = "abc1234"\n'
            'installed = "2026-04-14T10:00:00Z"\n'
            'updated = "2026-04-14T10:00:00Z"\n',
            encoding="utf-8",
        )
        mf = read_manifest(path)
        assert mf.skills["my-skill"].name == "my-skill"

    def test_does_not_emit_name_field_when_it_matches_install_id(self, tmp_path):
        """For non-colliding installs, omit the redundant `name` field from TOML."""
        path = tmp_path / "manifest.toml"
        mf = Manifest()
        mf = add_skill_to_manifest(
            mf,
            "my-skill",
            "github.com/owner/repo",
            "1.0.0",
            "abc1234",
            {},
            name="my-skill",
        )
        write_manifest(mf, path)
        assert "\nname = " not in path.read_text(encoding="utf-8")

    def test_update_existing_skill(self):
        mf = Manifest()
        mf = add_skill_to_manifest(mf, "my-skill", "local/path", "1.0.0", "abc1234", {})
        mf = add_skill_to_manifest(mf, "my-skill", "local/path", "2.0.0", "def5678", {})

        assert mf.skills["my-skill"].version == "2.0.0"
        assert mf.skills["my-skill"].store_hash == "def5678"


class TestRemoveSkillFromManifest:
    """Removing skills from the manifest."""

    def test_remove_entire_skill(self):
        mf = Manifest()
        mf.skills["my-skill"] = SkillEntry(
            source="local",
            version="1.0.0",
            store_hash="abc",
            installed="",
            updated="",
        )

        mf = remove_skill_from_manifest(mf, "my-skill")
        assert "my-skill" not in mf.skills

    def test_remove_specific_agents(self):
        mf = Manifest()
        mf.skills["my-skill"] = SkillEntry(
            source="local",
            version="1.0.0",
            store_hash="abc",
            installed="",
            updated="",
            agents={
                "claude-code": AgentPlacement(path="path1", link_mode="clone", scope="global"),
                "pi": AgentPlacement(path="path2", link_mode="clone", scope="global"),
            },
        )

        mf = remove_skill_from_manifest(mf, "my-skill", ["claude-code"])
        assert "my-skill" in mf.skills
        assert "claude-code" not in mf.skills["my-skill"].agents
        assert "pi" in mf.skills["my-skill"].agents

    def test_remove_all_agents_removes_skill(self):
        mf = Manifest()
        mf.skills["my-skill"] = SkillEntry(
            source="local",
            version="1.0.0",
            store_hash="abc",
            installed="",
            updated="",
            agents={"claude-code": AgentPlacement(path="path1", link_mode="clone", scope="global")},
        )

        mf = remove_skill_from_manifest(mf, "my-skill", ["claude-code"])
        assert "my-skill" not in mf.skills

    def test_remove_nonexistent_noop(self):
        mf = Manifest()
        mf = remove_skill_from_manifest(mf, "does-not-exist")
        assert mf.skills == {}

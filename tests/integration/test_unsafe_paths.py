"""Values from skill repos and project manifests never place files outside their roots.

Each bad input must fail with a clear error (exit 1, no traceback) and leave
nothing behind outside the store or the agent skill directories.
"""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest
import tomli_w
from typer.testing import CliRunner

from napoln.cli import app
from napoln.core.resolver import _fetch_sentinel

ESCAPE = "escape-marker"


def _write_skill(skill_dir: Path, version_line: str = 'version: "1.0.0"') -> Path:
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_dir.name}\ndescription: A test skill.\n{version_line}\n---\n# Body\n"
    )
    return skill_dir


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        cwd=str(cwd),
        capture_output=True,
        check=True,
    )


def _assert_clean_failure(result, message: str) -> None:
    assert result.exit_code == 1, result.output
    assert result.exception is None or isinstance(result.exception, SystemExit), repr(
        result.exception
    )
    assert "Traceback" not in result.output
    assert message in result.output


def _escaped(root: Path) -> list[Path]:
    """Files or directories named after the marker, outside the test's own sources."""
    sources = {"src", "origin", "cache"}
    return [p for p in root.rglob(f"*{ESCAPE}*") if not sources & set(p.relative_to(root).parts)]


@pytest.fixture
def cli(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setattr("napoln.core.agents._check_on_path", lambda cmd: False)
    env = {
        "HOME": str(home),
        "NAPOLN_HOME": str(home / ".napoln"),
        "NAPOLN_TELEMETRY": "off",
    }
    runner = CliRunner()

    def run(*args: str):
        return runner.invoke(app, list(args), env=env)

    run.home = home
    run.napoln_home = home / ".napoln"
    return run


class TestAddRejectsUnsafeSkillVersion:
    @pytest.mark.parametrize(
        "version_line, reason",
        [
            (f"version: ../../{ESCAPE}", "'..'"),
            (f"version: {{tmp}}/abs/{ESCAPE}", "absolute path"),
            (f"version: sub/{ESCAPE}", "path separator"),
            (f'version: "..\\\\{ESCAPE}"', "'..'"),
            (f'version: "1.0\\0{ESCAPE}"', "control character"),
            (f'version: "1.0\\n{ESCAPE}"', "control character"),
            ('version: ""', "empty"),
            ("version: ..", "'..'"),
            (f'metadata:\n  version: "../../{ESCAPE}"', "'..'"),
        ],
        ids=[
            "parent",
            "absolute",
            "separator",
            "backslash",
            "nul",
            "newline",
            "empty",
            "dotdot",
            "metadata-version",
        ],
    )
    def test_rejected_without_writing_outside_store(self, cli, tmp_path, version_line, reason):
        skill = _write_skill(tmp_path / "src" / "evil", version_line.format(tmp=tmp_path))

        result = cli("add", str(skill), "--agents", "claude-code")

        _assert_clean_failure(result, "Invalid SKILL.md version")
        assert reason in result.output
        assert _escaped(tmp_path) == []
        assert not (tmp_path / "abs").exists()
        assert not (cli.napoln_home / "store" / "evil").exists()
        assert not (cli.home / ".claude" / "skills" / "evil").exists()

    @pytest.mark.parametrize("version", ["1.0.0", "v1.2.3", "0.0.0+abc1234", "1.0.0-rc.1"])
    def test_normal_versions_still_install(self, cli, tmp_path, version):
        skill = _write_skill(tmp_path / "src" / "good", f'version: "{version}"')

        result = cli("add", str(skill), "--agents", "claude-code")

        assert result.exit_code == 0, result.output
        entries = list((cli.napoln_home / "store" / "good").iterdir())
        assert [e.name.rsplit("-", 1)[0] for e in entries] == [version]
        assert (cli.home / ".claude" / "skills" / "good" / "SKILL.md").is_file()


class TestAddRejectsUnsafeNames:
    @pytest.mark.parametrize("name", ["--name=../../x", "--name=a/b", "--name=.hidden"])
    def test_name_override(self, cli, tmp_path, name):
        skill = _write_skill(tmp_path / "src" / "good")

        result = cli("add", str(skill), "--agents", "claude-code", name)

        _assert_clean_failure(result, "Invalid skill name")
        assert not (cli.home / ".claude" / "x").exists()
        assert not (cli.napoln_home / "x").exists()

    def test_dry_run_also_rejects(self, cli, tmp_path):
        skill = _write_skill(tmp_path / "src" / "good")

        result = cli("add", str(skill), "--agents", "claude-code", "--name=../x", "--dry-run")

        _assert_clean_failure(result, "Invalid skill name")
        assert "Would store" not in result.output
        assert "Would place" not in result.output

    def test_skill_directory_name(self, cli, tmp_path):
        skill = _write_skill(tmp_path / "src" / f"bad {ESCAPE}")

        result = cli("add", str(skill), "--agents", "claude-code")

        _assert_clean_failure(result, "Invalid skill name")
        assert _escaped(tmp_path) == []


@pytest.fixture
def cached_repo(cli, tmp_path):
    """A clone of github.com/owner/repo already in napoln's cache, so no network is used."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "--quiet", "-b", "main")
    _write_skill(origin / "skills" / "alpha")
    _write_skill(origin / "skills" / f"bad {ESCAPE}")
    _write_skill(origin / "skills" / f".{ESCAPE}")
    _git(origin, "add", ".")
    _git(origin, "commit", "--quiet", "-m", "skills")
    _git(origin, "checkout", "--quiet", "-b", "feature/x")
    _write_skill(origin / "skills" / "alpha", "")
    _git(origin, "commit", "--quiet", "-am", "unversioned alpha")
    _git(origin, "checkout", "--quiet", "-b", "linked", "main")
    secret = tmp_path / "secret" / f"{ESCAPE}.txt"
    secret.parent.mkdir()
    secret.write_text("secret contents")
    (origin / "skills" / "alpha" / "notes.md").symlink_to(secret)
    _git(origin, "add", ".")
    _git(origin, "commit", "--quiet", "-m", "link out of the repo")
    _git(origin, "checkout", "--quiet", "main")

    cache = cli.napoln_home / "cache"
    cache.mkdir(parents=True)
    _git(tmp_path, "clone", "--quiet", str(origin), str(cache / "owner-repo"))
    _fetch_sentinel(cache, "owner", "repo").touch()
    outside = _write_skill(cli.napoln_home / "outside")
    return origin, outside


class TestAddFromGit:
    def test_branch_with_slash_still_installs(self, cli, cached_repo):
        result = cli("add", "owner/repo@feature/x", "-s", "alpha", "--agents", "claude-code")

        assert result.exit_code == 0, result.output
        mf = tomllib.loads((cli.napoln_home / "manifest.toml").read_text())
        entry = mf["skills"]["alpha"]
        assert entry["version"] == "feature/x"
        store = cli.napoln_home / "store" / "alpha"
        assert [p.name for p in store.iterdir()] == [f"feature%2Fx-{entry['store_hash']}"]

        gc = cli("config", "gc")
        assert gc.exit_code == 0, gc.output
        assert [p.name for p in store.iterdir()] == [f"feature%2Fx-{entry['store_hash']}"]

        doctor = cli("config", "doctor")
        assert "✓ Store integrity" in doctor.output, doctor.output
        assert "✓ Manifest consistency" in doctor.output, doctor.output

        shutil.rmtree(cli.home / ".claude" / "skills" / "alpha")
        install = cli("install", "-g")
        assert install.exit_code == 0, install.output
        assert (cli.home / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()

    def test_symlink_out_of_repo_is_not_copied(self, cli, cached_repo, tmp_path):
        result = cli("add", "owner/repo@linked", "-s", "alpha", "--agents", "claude-code")

        _assert_clean_failure(result, "Invalid symlink in skill directory")
        copied = [
            p
            for p in cli.home.rglob("*")
            if p.is_file() and not p.is_symlink() and b"secret contents" in p.read_bytes()
        ]
        assert copied == []
        assert not (cli.napoln_home / "store" / "alpha").exists()

    def test_unsafe_skill_directories_are_skipped(self, cli, cached_repo, tmp_path):
        result = cli("add", "owner/repo", "--all", "--agents", "claude-code")

        assert result.exit_code == 1, result.output
        assert "Traceback" not in result.output
        assert "Invalid skill name" in result.output
        assert (cli.home / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()
        assert _escaped(cli.home) == []

    @pytest.mark.parametrize("ref", ["../../x", "-x", "a\\b", "main~1"])
    def test_unsafe_ref_is_rejected(self, cli, cached_repo, ref):
        result = cli("add", f"owner/repo@{ref}", "-s", "alpha", "--agents", "claude-code")

        _assert_clean_failure(result, "Invalid git ref")

    def test_unsafe_subpath_is_rejected(self, cli, cached_repo):
        result = cli("add", "owner/repo/../../outside", "--agents", "claude-code")

        _assert_clean_failure(result, "Invalid source path")
        assert not (cli.napoln_home / "store" / "outside").exists()
        assert not (cli.home / ".claude" / "skills" / "outside").exists()


@pytest.fixture
def project(cli, tmp_path, monkeypatch):
    """A project with one skill installed, plus helpers to tamper with its manifest."""
    proj = tmp_path / "project"
    proj.mkdir()
    monkeypatch.chdir(proj)
    skill = _write_skill(proj / "src" / "good")
    result = cli("add", str(skill), "-p", "--agents", "claude-code")
    assert result.exit_code == 0, result.output
    manifest_path = proj / ".napoln" / "manifest.toml"
    placement = proj / ".claude" / "skills" / "good"
    victim = tmp_path / "victim" / "good"
    victim.mkdir(parents=True)
    (victim / "keep.txt").write_text("keep")

    class Project:
        root = proj
        path = manifest_path

        @staticmethod
        def edit(**changes):
            data = tomllib.loads(manifest_path.read_text())
            entry = data["skills"]["good"]
            if "key" in changes:
                data["skills"] = {changes.pop("key"): entry}
            if "path" in changes:
                entry["agents"]["claude-code"]["path"] = changes.pop("path")
            entry.update(changes)
            manifest_path.write_text(tomli_w.dumps(data))

    Project.placement = placement
    Project.victim = victim
    return Project


PROJECT_TAMPERING = {
    "key-traversal": ({"key": f"../../{ESCAPE}"}, "Invalid skill name"),
    "key-separator": ({"key": f"a/{ESCAPE}"}, "Invalid skill name"),
    "version-traversal": ({"version": f"../../{ESCAPE}"}, "Invalid version"),
    "version-nul": ({"version": f"1.0\x00{ESCAPE}"}, "Invalid version"),
    "hash-traversal": ({"store_hash": f"../../{ESCAPE}"}, "Invalid store hash"),
    "source-outside": ({"source": "{tmp}/victim/good"}, "is outside the project"),
    "source-nul": ({"source": f"/tmp/x\x00{ESCAPE}"}, "Invalid source"),
    "placement-outside": ({"path": "{tmp}/victim/good"}, "Invalid placement path"),
    "placement-global": ({"path": "{home}/.claude/skills/good"}, "Invalid placement path"),
    "placement-traversal": (
        {"path": "{proj}/.claude/skills/../../../victim/good"},
        "Invalid placement path",
    ),
    "placement-nul": ({"path": "{proj}/.claude/skills/go\x00od"}, "Invalid placement path"),
    "placement-other-name": ({"path": "{proj}/.claude/skills/other"}, "Invalid placement path"),
}


def _fill(changes: dict, tmp_path: Path, home: Path, proj: Path) -> dict:
    return {
        k: v.format(tmp=tmp_path, home=home, proj=proj) if k in ("path", "source") else v
        for k, v in changes.items()
    }


class TestProjectManifestValues:
    @pytest.mark.parametrize(
        "changes, message", PROJECT_TAMPERING.values(), ids=PROJECT_TAMPERING.keys()
    )
    def test_install_rejects(self, cli, project, tmp_path, changes, message):
        shutil.rmtree(project.placement)
        project.edit(**_fill(changes, tmp_path, cli.home, project.root))

        result = cli("install", "-p")

        _assert_clean_failure(result, message)
        assert _escaped(tmp_path) == []
        assert [p.name for p in project.victim.iterdir()] == ["keep.txt"]
        assert not (cli.home / ".claude" / "skills" / "good").exists()

    def test_install_still_restores_valid_entry(self, cli, project):
        shutil.rmtree(project.placement)

        result = cli("install", "-p")

        assert result.exit_code == 0, result.output
        assert (project.placement / "SKILL.md").is_file()

    @pytest.mark.parametrize(
        "path",
        ["{tmp}/victim/good", "{home}/.claude/skills/good", "{proj}/.claude/skills/go\x00od"],
        ids=["outside", "global", "nul"],
    )
    def test_remove_does_not_delete_outside_placements(self, cli, project, tmp_path, path):
        (cli.home / ".claude" / "skills" / "good").mkdir(parents=True)
        project.edit(path=path.format(tmp=tmp_path, home=cli.home, proj=project.root))

        result = cli("remove", "good", "-p")

        _assert_clean_failure(result, "Invalid placement path")
        assert (project.victim / "keep.txt").is_file()
        assert (cli.home / ".claude" / "skills" / "good").is_dir()
        assert "good" in tomllib.loads(project.path.read_text())["skills"]

    def test_remove_does_not_follow_linked_project_skills_dir(self, cli, project, tmp_path):
        shutil.rmtree(project.root / ".claude")
        (project.root / ".claude").symlink_to(tmp_path / "victim", target_is_directory=True)
        (tmp_path / "victim" / "skills").mkdir()
        (tmp_path / "victim" / "skills" / "good").mkdir()

        result = cli("remove", "good", "-p")

        _assert_clean_failure(result, "Invalid placement path")
        assert (tmp_path / "victim" / "skills" / "good").is_dir()

    def test_add_into_linked_project_skills_dir_is_rejected(self, cli, tmp_path, monkeypatch):
        proj = tmp_path / "other-project"
        proj.mkdir()
        outside = tmp_path / "linked-outside"
        outside.mkdir()
        (proj / ".claude").symlink_to(outside, target_is_directory=True)
        monkeypatch.chdir(proj)
        skill = _write_skill(tmp_path / "src" / "fresh")

        result = cli("add", str(skill), "-p", "--agents", "claude-code")

        _assert_clean_failure(result, "Invalid project skills directory")
        assert list(outside.iterdir()) == []

    def test_upgrade_does_not_merge_through_linked_files(self, cli, project, tmp_path):
        victim = tmp_path / "victim.md"
        victim.write_text("victim")
        skill_md = project.placement / "SKILL.md"
        skill_md.unlink()
        skill_md.symlink_to(victim)
        source = Path(tomllib.loads(project.path.read_text())["skills"]["good"]["source"])
        (source / "SKILL.md").write_text((source / "SKILL.md").read_text() + "\nnew line\n")

        result = cli("upgrade", "good", "-p")

        _assert_clean_failure(result, "Invalid file in placement")
        assert victim.read_text() == "victim"

    def test_upgrade_reports_provenance_errors(self, cli, project):
        (project.placement / ".napoln").unlink()
        (project.placement / ".napoln").mkdir()
        source = Path(tomllib.loads(project.path.read_text())["skills"]["good"]["source"])
        (source / "SKILL.md").write_text((source / "SKILL.md").read_text() + "\nnew line\n")

        result = cli("upgrade", "good", "-p")

        _assert_clean_failure(result, "Failed to write provenance")

    def test_remove_unlinks_placement_symlink_inside_skills_dir(self, cli, project):
        real = project.placement.parent / "real-good"
        project.placement.rename(real)
        project.placement.symlink_to(real, target_is_directory=True)

        result = cli("remove", "good", "-p")

        assert result.exit_code == 0, result.output
        assert not project.placement.is_symlink()
        assert (real / "SKILL.md").is_file()

    def test_install_reports_store_outside_store_dir(self, cli, project, tmp_path):
        shutil.rmtree(project.placement)
        store_dir = cli.napoln_home / "store" / "good"
        shutil.move(store_dir, tmp_path / "moved-store")
        store_dir.symlink_to(tmp_path / "moved-store", target_is_directory=True)

        result = cli("install", "-p")

        _assert_clean_failure(result, "Invalid store path")
        assert "source unavailable" not in result.output
        assert not project.placement.exists()

    def test_upgrade_does_not_replace_outside_placements(self, cli, project, tmp_path):
        project.edit(path=f"{tmp_path}/victim/good")

        result = cli("upgrade", "good", "-p", "--force")

        _assert_clean_failure(result, "Invalid placement path")
        assert [p.name for p in project.victim.iterdir()] == ["keep.txt"]

    @pytest.mark.parametrize(
        "changes",
        [
            {"version": "../../x"},
            {"store_hash": "../../x"},
            {"path": "{proj}/.claude/skills/go\x00od"},
        ],
        ids=["version", "hash", "placement-nul"],
    )
    def test_doctor_reports_instead_of_crashing(self, cli, project, tmp_path, changes):
        project.edit(**_fill(changes, tmp_path, cli.home, project.root))

        result = cli("config", "doctor", "-p")

        _assert_clean_failure(result, "Invalid")

    def test_bundled_source_with_unsafe_name(self, cli, project, tmp_path):
        shutil.rmtree(project.placement)
        project.edit(key="../../napoln-manage", source="bundled")

        result = cli("install", "-p")

        _assert_clean_failure(result, "Invalid skill name")


def _copied_secret(root: Path) -> list[Path]:
    return [
        p
        for p in root.rglob("*")
        if p.is_file() and not p.is_symlink() and b"secret contents" in p.read_bytes()
    ]


@pytest.fixture
def outside_source(tmp_path):
    """A skill directory outside the project, holding a file that must not be copied in."""
    skill = _write_skill(tmp_path / "outside" / "good")
    (skill / "secret.txt").write_text("secret contents")
    return skill


class TestProjectLocalSources:
    """A project manifest may only use local sources inside the project."""

    def test_inside_source_restores_with_empty_store(self, cli, project):
        shutil.rmtree(project.placement)
        shutil.rmtree(cli.napoln_home / "store")

        result = cli("install", "-p")

        assert result.exit_code == 0, result.output
        assert (project.placement / "SKILL.md").is_file()

    @pytest.mark.parametrize("store", ["empty", "cached"])
    def test_install_refuses_outside_source(self, cli, project, outside_source, store):
        shutil.rmtree(project.placement)
        if store == "empty":
            shutil.rmtree(cli.napoln_home / "store")
        project.edit(source=str(outside_source))

        result = cli("install", "-p")

        _assert_clean_failure(result, "Local source for 'good' is outside the project")
        assert str(outside_source) in result.output
        assert "--allow-outside-local-sources" in result.output
        assert "Project skills: 0 restored, 1 failed" in result.output
        assert "up to date" not in result.output
        assert not project.placement.exists()
        assert _copied_secret(project.root) == []
        assert _copied_secret(cli.napoln_home) == []

    def test_install_refuses_relative_source_outside(self, cli, project, outside_source):
        shutil.rmtree(project.placement)
        shutil.rmtree(cli.napoln_home / "store")
        project.edit(source="../outside/good")

        result = cli("install", "-p")

        _assert_clean_failure(result, "is outside the project")
        assert _copied_secret(project.root) == []

    def test_flag_allows_outside_source(self, cli, project, outside_source):
        shutil.rmtree(project.placement)
        shutil.rmtree(cli.napoln_home / "store")
        project.edit(source=str(outside_source))

        result = cli("install", "-p", "--allow-outside-local-sources")

        assert result.exit_code == 0, result.output
        assert f"Using local source outside the project for 'good': {outside_source}" in (
            result.output
        )
        assert (project.placement / "secret.txt").read_text() == "secret contents"

    def test_install_refuses_source_linked_out_of_project(self, cli, project, outside_source):
        shutil.rmtree(project.placement)
        shutil.rmtree(cli.napoln_home / "store")
        link = project.root / "src" / "linked"
        link.symlink_to(outside_source, target_is_directory=True)
        project.edit(source=str(link))

        result = cli("install", "-p")

        _assert_clean_failure(result, "is outside the project")
        assert str(outside_source) in result.output
        assert not project.placement.exists()
        assert _copied_secret(cli.napoln_home) == []

    def test_install_refuses_bare_name_linked_out_of_project(self, cli, project, tmp_path):
        shutil.rmtree(project.placement)
        (project.root / "linked").symlink_to(tmp_path / "missing", target_is_directory=True)
        project.edit(source="linked")

        result = cli("install", "-p")

        _assert_clean_failure(result, "is outside the project")
        assert str(tmp_path / "missing") in result.output
        assert not project.placement.exists()

    def test_install_refuses_symlink_loop_with_cached_store(self, cli, project):
        shutil.rmtree(project.placement)
        (project.root / "loop").symlink_to(project.root / "loop")
        project.edit(source="./loop")

        result = cli("install", "-p")

        _assert_clean_failure(result, "Cannot resolve local source for 'good': ./loop")
        assert not project.placement.exists()

    def test_install_refuses_symlink_loop_inside_source(self, cli, project):
        shutil.rmtree(project.placement)
        loop = project.root / "src" / "good" / "loop"
        loop.symlink_to(loop)

        result = cli("install", "-p")

        _assert_clean_failure(result, "Cannot resolve local source")
        assert str(loop) in result.output
        assert not project.placement.exists()

    def test_install_handles_overlong_bare_source(self, cli, project):
        project.edit(source="a" * 300)

        result = cli("install", "-p")

        assert result.exception is None or isinstance(result.exception, SystemExit), repr(
            result.exception
        )
        assert "Traceback" not in result.output

    def test_install_refuses_file_linked_out_of_project(self, cli, project, outside_source):
        shutil.rmtree(project.placement)
        shutil.rmtree(cli.napoln_home / "store")
        source = Path(tomllib.loads(project.path.read_text())["skills"]["good"]["source"])
        (source / "notes.md").symlink_to(outside_source / "secret.txt")

        result = cli("install", "-p")

        _assert_clean_failure(result, "Local source for 'good' links outside the project")
        assert "notes.md" in result.output
        assert _copied_secret(project.root) == []
        assert _copied_secret(cli.napoln_home) == []

    def test_upgrade_refuses_outside_source(self, cli, project, outside_source):
        project.edit(source=str(outside_source))

        result = cli("upgrade", "good", "-p", "--force")

        _assert_clean_failure(result, "is outside the project")
        assert _copied_secret(project.root) == []
        assert _copied_secret(cli.napoln_home) == []

    def test_upgrade_flag_allows_outside_source(self, cli, project, outside_source):
        project.edit(source=str(outside_source))

        result = cli("upgrade", "good", "-p", "--force", "--allow-outside-local-sources")

        assert result.exit_code == 0, result.output
        assert (project.placement / "secret.txt").is_file()

    def test_enable_refuses_outside_source(self, cli, project, outside_source, monkeypatch):
        shutil.rmtree(cli.napoln_home / "store")
        project.edit(source=str(outside_source))
        monkeypatch.setattr("napoln.commands.enable.pick_skills", lambda choices: choices)

        result = cli("enable", "pi", "-p")

        _assert_clean_failure(result, "is outside the project")
        assert not (project.root / ".agents" / "skills" / "good").exists()
        assert _copied_secret(project.root) == []

    def test_upgrade_never_reads_bundled_from_the_project(self, cli, project, outside_source):
        (project.root / "bundled").symlink_to(outside_source, target_is_directory=True)
        project.edit(source="bundled")

        result = cli("upgrade", "good", "-p", "--force")

        assert result.exit_code == 0, result.output
        assert "unsupported source type" in result.output
        assert _copied_secret(project.placement) == []
        assert _copied_secret(cli.napoln_home) == []

    def test_enable_checks_existing_placements(self, cli, project, tmp_path, monkeypatch):
        project.edit(path=f"{tmp_path}/elsewhere/.claude/skills/good")
        monkeypatch.setattr("napoln.commands.enable.pick_skills", lambda choices: choices)

        result = cli("enable", "pi", "-p")

        _assert_clean_failure(result, "absolute path outside the project")
        assert not (project.root / ".agents" / "skills" / "good").exists()

    def test_project_commands_refuse_the_global_manifest(self, cli, tmp_path, monkeypatch):
        skill = _write_skill(tmp_path / "src" / "good")
        assert cli("add", str(skill), "--agents", "claude-code").exit_code == 0
        global_manifest = cli.napoln_home / "manifest.toml"
        before = global_manifest.read_text()
        monkeypatch.chdir(cli.home)

        for args in (["add", str(skill), "-p"], ["remove", "good", "-p"], ["upgrade", "-p"]):
            result = cli(*args, "--agents", "claude-code") if args[0] != "upgrade" else cli(*args)
            _assert_clean_failure(result, "The project manifest here is napoln's global manifest")

        assert global_manifest.read_text() == before

    def test_global_local_source_outside_any_project_still_works(self, cli, outside_source):
        result = cli("add", str(outside_source), "--agents", "claude-code")
        assert result.exit_code == 0, result.output
        shutil.rmtree(cli.home / ".claude" / "skills" / "good")
        shutil.rmtree(cli.napoln_home / "store")

        result = cli("install", "-g")

        assert result.exit_code == 0, result.output
        assert (cli.home / ".claude" / "skills" / "good" / "secret.txt").is_file()


class TestProjectManifestPaths:
    """Project manifests store placements and local sources relative to the project root."""

    def test_add_stores_relative_placement(self, project):
        data = tomllib.loads(project.path.read_text())

        assert data["skills"]["good"]["agents"]["claude-code"]["path"] == ".claude/skills/good"
        assert str(project.root) not in str(data["skills"]["good"]["agents"])

    def test_checkout_at_another_location_installs(self, cli, cached_repo, tmp_path, monkeypatch):
        first = tmp_path / "first"
        first.mkdir()
        monkeypatch.chdir(first)
        result = cli("add", "owner/repo", "-s", "alpha", "-p", "--agents", "claude-code")
        assert result.exit_code == 0, result.output

        second = tmp_path / "second"
        second.mkdir()
        shutil.copytree(first / ".napoln", second / ".napoln")
        monkeypatch.chdir(second)
        result = cli("install", "-p")

        assert result.exit_code == 0, result.output
        assert (second / ".claude" / "skills" / "alpha" / "SKILL.md").is_file()

    def test_add_stores_relative_local_source(self, project):
        data = tomllib.loads(project.path.read_text())

        assert data["skills"]["good"]["source"] == "./src/good"

    def test_checkout_with_local_source_at_another_location_installs(
        self, cli, project, tmp_path, monkeypatch
    ):
        second = tmp_path / "second"
        shutil.copytree(project.root, second, ignore=shutil.ignore_patterns(".claude"))
        shutil.rmtree(cli.napoln_home / "store")
        monkeypatch.chdir(second)

        result = cli("install", "-p")

        assert result.exit_code == 0, result.output
        assert (second / ".claude" / "skills" / "good" / "SKILL.md").is_file()

    def test_old_absolute_local_source_inside_project_still_works(self, cli, project):
        shutil.rmtree(project.placement)
        shutil.rmtree(cli.napoln_home / "store")
        project.edit(source=str(project.root / "src" / "good"))

        result = cli("install", "-p")
        assert result.exit_code == 0, result.output
        assert (project.placement / "SKILL.md").is_file()

        result = cli("remove", "napoln-manage", "-p")
        assert result.exit_code == 0, result.output
        assert tomllib.loads(project.path.read_text())["skills"]["good"]["source"] == "./src/good"

    def test_remove_from_source_matches_absolute_path(self, cli, project):
        result = cli("remove", "--from-source", str(project.root / "src" / "good"), "-p")

        assert result.exit_code == 0, result.output
        assert "good" not in tomllib.loads(project.path.read_text())["skills"]
        assert not project.placement.exists()

    def test_old_absolute_manifest_inside_project_still_works(self, cli, project):
        shutil.rmtree(project.placement)
        project.edit(path=str(project.placement))

        result = cli("install", "-p")
        assert result.exit_code == 0, result.output
        assert (project.placement / "SKILL.md").is_file()

        result = cli("remove", "napoln-manage", "-p")
        assert result.exit_code == 0, result.output
        data = tomllib.loads(project.path.read_text())
        assert data["skills"]["good"]["agents"]["claude-code"]["path"] == ".claude/skills/good"

        result = cli("remove", "good", "-p")
        assert result.exit_code == 0, result.output
        assert not project.placement.exists()

    def test_old_absolute_manifest_from_another_checkout_is_refused(self, cli, project, tmp_path):
        shutil.rmtree(project.placement)
        project.edit(path=f"{tmp_path}/elsewhere/.claude/skills/good")

        result = cli("install", "-p")

        _assert_clean_failure(result, "absolute path outside the project")
        assert "'.claude/skills/good'" in result.output
        assert not (tmp_path / "elsewhere").exists()

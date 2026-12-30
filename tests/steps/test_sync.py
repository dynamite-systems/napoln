"""Step definitions for sync.feature (napoln install)."""

from __future__ import annotations

import shutil
import subprocess
import tomllib

import tomli_w
from pytest import MonkeyPatch
from pytest_bdd import given, parsers, scenario, then, when
from typer.testing import CliRunner

from napoln.cli import app
from tests.steps.conftest import NapolnTestEnv


@scenario("../features/sync.feature", "Install when everything is in sync")
def test_install_in_sync():
    pass


@scenario("../features/sync.feature", "Install with no manifests")
def test_install_no_manifests():
    pass


@scenario("../features/sync.feature", "Install with dry run")
def test_install_dry_run():
    pass


@scenario("../features/sync.feature", "Install restores skills from project manifest")
def test_install_restore_from_manifest():
    pass


@scenario("../features/sync.feature", "Restore the selected skill after the upstream has changed")
def test_restore_git_version() -> None:
    pass


@scenario("../features/sync.feature", "Reject a changed tag or a conflicting literal ref")
def test_restore_moved_tag() -> None:
    pass


@scenario("../features/sync.feature", "Reject a remote branch that shadows a saved commit")
def test_restore_shadowed_commit() -> None:
    pass


@scenario("../features/sync.feature", "Install refuses a local source outside the project")
def test_install_refuses_outside_source():
    pass


@scenario(
    "../features/sync.feature", "Install uses a local source outside the project when allowed"
)
def test_install_allows_outside_source():
    pass


# ─── Given ────────────────────────────────────────────────────────────────────
# "Claude Code is installed" and 'a skill "{name}" is installed' are in conftest.


@given("napoln home exists but has no manifest")
def napoln_home_no_manifest(env: NapolnTestEnv):
    env.napoln_home.mkdir(parents=True, exist_ok=True)


@given(
    parsers.parse('a project manifest references "{name}" from a local source {where}'),
)
def project_manifest_with_skill(
    env: NapolnTestEnv,
    name: str,
    where: str,
    monkeypatch,
):
    from napoln.core.hasher import hash_skill

    project = env.tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)

    skill_path = env.create_local_skill(name)
    source = str(skill_path)
    if where == "inside the project":
        (project / "skills").mkdir()
        skill_path = skill_path.rename(project / "skills" / name)
        source = f"./skills/{name}"
    content_hash = hash_skill(skill_path)
    env._local_source = skill_path

    skill_placement = project / ".claude" / "skills" / name
    manifest_dir = project / ".napoln"
    manifest_dir.mkdir(parents=True, exist_ok=True)

    manifest_data = {
        "napoln": {"schema": 1},
        "skills": {
            name: {
                "source": source,
                "version": "1.0.0",
                "store_hash": content_hash,
                "installed": "2026-01-01T00:00:00Z",
                "updated": "2026-01-01T00:00:00Z",
                "agents": {
                    "claude-code": {
                        "path": f".claude/skills/{name}",
                        "link_mode": "copy",
                        "scope": "project",
                    }
                },
            }
        },
    }
    (manifest_dir / "manifest.toml").write_text(tomli_w.dumps(manifest_data))
    env._project_skill_placement = skill_placement


@given(parsers.parse('I added a project skill before the next commit after "{tag}"'))
def add_git_skill(
    env: NapolnTestEnv, tag: str, cli_runner: CliRunner, monkeypatch: MonkeyPatch
) -> None:
    project = env.tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    cache = env.napoln_home / "cache"
    repo = cache / "owner-repo"

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=repo,
            env=env.env_vars,
            check=True,
            capture_output=True,
        )

    for name in ("alpha", "beta"):
        folder = repo / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Demo\n---\nOriginal\n")
    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "original")
    git("commit", "--allow-empty", "-qm", "same skills in a distinct commit")
    git("tag", tag)
    (cache / ".owner-repo.last-fetch").touch()
    args = ["add", "owner/repo/skills", "--skill", "alpha", "--project", "--agents", "claude-code"]
    result = cli_runner.invoke(app, args, env=env.env_vars)
    assert result.exit_code == 0, result.output
    env._project_skill_placement = project / ".claude" / "skills" / "alpha"
    shutil.rmtree(env._project_skill_placement)
    (repo / "skills" / "alpha" / "SKILL.md").write_text("Newer\n")
    git("commit", "-qam", "newer")


@given(parsers.parse('the upstream tag "{tag}" now points to the new commit'))
def move_tag(env: NapolnTestEnv, tag: str) -> None:
    subprocess.run(
        ["git", "tag", "-f", tag],
        cwd=env.napoln_home / "cache" / "owner-repo",
        env=env.env_vars,
        check=True,
        capture_output=True,
    )


@given("a remote branch named after the recorded commit points to another revision")
def shadow_commit(env: NapolnTestEnv) -> None:
    manifest = env.tmp_path / "project" / ".napoln/manifest.toml"
    version = tomllib.loads(manifest.read_text())["skills"]["alpha"]["version"]
    assert version.startswith("0.0.0+")
    short = version.removeprefix("0.0.0+")
    # HEAD~2 has identical skill contents, so checking the skill hash alone cannot tell.
    subprocess.run(
        ["git", "update-ref", f"refs/remotes/origin/{short}", "HEAD~2"],
        cwd=env.napoln_home / "cache" / "owner-repo",
        env=env.env_vars,
        check=True,
        capture_output=True,
    )


@given("the store is empty")
def store_is_empty(env: NapolnTestEnv):
    store = env.napoln_home / "store"
    if store.exists():
        shutil.rmtree(store)


@given("no placements exist")
def no_placements(env: NapolnTestEnv):
    skills_dir = env.home / ".claude" / "skills"
    if skills_dir.exists():
        shutil.rmtree(skills_dir)


# ─── When ────────────────────────────────────────────────────────────────────


@when(parsers.parse("I run napoln install {args}"), target_fixture="result_env")
def run_install(env: NapolnTestEnv, args: str, cli_runner: CliRunner):
    env.result = cli_runner.invoke(app, ["install", *args.split()], env=env.env_vars)
    return env


# ─── Then ────────────────────────────────────────────────────────────────────
# "the exit code is" and "the output contains" are in conftest.


@then("the output names the local source path")
def output_names_source(result_env: NapolnTestEnv):
    assert str(result_env._local_source) in result_env.result.output, result_env.result.output


@then("the skill is not placed in the project")
def skill_not_placed(result_env: NapolnTestEnv):
    assert result_env._project_skill_placement is not None
    assert not result_env._project_skill_placement.exists()


@then("the skill is placed in the Claude Code skills directory")
def skill_placed(result_env: NapolnTestEnv):
    if result_env._project_skill_placement:
        placement = result_env._project_skill_placement
        assert placement.exists(), f"Expected placement at {placement}"
        assert (placement / "SKILL.md").exists()
    else:
        skills_dir = result_env.home / ".claude" / "skills"
        assert skills_dir.exists()
        skill_dirs = [d for d in skills_dir.iterdir() if d.is_dir()]
        assert len(skill_dirs) >= 1


@then("the original skill is restored under the manifest version")
def original_skill(result_env: NapolnTestEnv) -> None:
    project = result_env.tmp_path / "project"
    entry = tomllib.loads((project / ".napoln/manifest.toml").read_text())["skills"]["alpha"]
    assert entry["source"] == "github.com/owner/repo/skills/alpha"
    key = f"{entry['version']}-{entry['store_hash']}"
    stored = result_env.napoln_home / "store" / "alpha" / key
    installed = project / ".claude/skills/alpha/SKILL.md"
    assert installed.read_text().endswith("Original\n")
    assert installed.read_bytes() == (stored / "SKILL.md").read_bytes()

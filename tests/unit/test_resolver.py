"""Tests for napoln.core.resolver — source parsing and resolution."""

import subprocess
from pathlib import Path

import pytest

from napoln.core import resolver
from napoln.core.resolver import (
    DEFAULT_VERSION,
    ParsedSource,
    _extract_version,
    _fetch_sentinel,
    _should_fetch,
    check_project_source,
    extract_description,
    parse_source,
    resolve_local,
)
from napoln.errors import ResolverError, UnsafePathError


def _local_parsed(path, original=None):
    """Build a ParsedSource for a local path."""
    return ParsedSource(
        source_type="local",
        host="",
        owner="",
        repo="",
        path="",
        version="",
        original=original or str(path),
        local_path=path,
    )


class TestParseSource:
    """Source identifier parsing."""

    def test_symlink_loop_in_local_path_raises_resolver_error(self, monkeypatch):
        """Python 3.11 and 3.12 raise RuntimeError from Path.resolve() on a symlink loop."""

        def symlink_loop(self, strict=False):
            raise RuntimeError(f"Symlink loop from {str(self)!r}")

        monkeypatch.setattr(Path, "resolve", symlink_loop)

        with pytest.raises(ResolverError, match="Could not resolve local path"):
            parse_source("./looped")

    @pytest.mark.parametrize(
        "source, expected_type, expected_host, expected_owner, expected_repo",
        [
            ("owner/repo", "git", "github.com", "owner", "repo"),
            ("owner/repo/skills/my-skill", "git", "github.com", "owner", "repo"),
            ("github.com/owner/repo", "git", "github.com", "owner", "repo"),
            ("gitlab.com/owner/repo", "git", "gitlab.com", "owner", "repo"),
        ],
        ids=["shorthand", "shorthand-path", "github-full", "gitlab-full"],
    )
    def test_git_sources(self, source, expected_type, expected_host, expected_owner, expected_repo):
        parsed = parse_source(source)
        assert parsed.source_type == expected_type
        assert parsed.host == expected_host
        assert parsed.owner == expected_owner
        assert parsed.repo == expected_repo

    @pytest.mark.parametrize(
        "source, expected_version",
        [
            ("owner/repo@v1.2.0", "v1.2.0"),
            ("owner/repo@main", "main"),
            ("owner/repo@abc1234", "abc1234"),
            ("github.com/owner/repo@v1.2.0", "v1.2.0"),
        ],
        ids=["semver-tag", "branch", "commit", "full-with-version"],
    )
    def test_version_parsing(self, source, expected_version):
        parsed = parse_source(source)
        assert parsed.version == expected_version

    @pytest.mark.parametrize(
        "source",
        ["./path/to/skill", "../relative", "/absolute/path/to/skill"],
        ids=["dot-relative", "parent-relative", "absolute"],
    )
    def test_local_paths(self, source):
        """Paths starting with ./, ../, or / are parsed as local sources."""
        parsed = parse_source(source)
        assert parsed.source_type == "local"

    def test_local_path_existing_dir(self, tmp_path):
        """Existing directories are detected as local sources."""
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("---\nname: my-skill\n---\n# Hello")

        parsed = parse_source(str(skill_dir))
        assert parsed.source_type == "local"

    def test_path_extraction(self):
        """Subdirectory paths within repos are extracted."""
        parsed = parse_source("owner/repo/skills/my-skill")
        assert parsed.path == "skills/my-skill"

    def test_github_url(self):
        """Full HTTPS GitHub URLs are parsed."""
        parsed = parse_source("https://github.com/owner/repo.git")
        assert parsed.source_type == "git"
        assert parsed.host == "github.com"
        assert parsed.owner == "owner"
        assert parsed.repo == "repo"


class TestParseSourceBase:
    def test_relative_local_path_uses_base(self, tmp_path):
        (tmp_path / "skills" / "x").mkdir(parents=True)

        assert parse_source("./skills/x", tmp_path).local_path == tmp_path / "skills" / "x"
        assert parse_source("skills/x", tmp_path).local_path == tmp_path / "skills" / "x"

    def test_absolute_local_path_ignores_base(self, tmp_path):
        assert parse_source(str(tmp_path), tmp_path / "elsewhere").local_path == tmp_path


class TestNormalizeSourceForMatch:
    """Source normalization for --from-source matching."""

    def test_full_github_url(self):
        """Full URLs are normalized by stripping scheme."""
        from napoln.core.resolver import normalize_source_for_match

        assert (
            normalize_source_for_match("https://github.com/raiderrobert/flow")
            == "github.com/raiderrobert/flow"
        )

    def test_github_url_with_git_suffix(self):
        """URLs with .git suffix are normalized."""
        from napoln.core.resolver import normalize_source_for_match

        assert (
            normalize_source_for_match("https://github.com/raiderrobert/flow.git")
            == "github.com/raiderrobert/flow"
        )

    def test_git_shorthand(self):
        """GitHub shorthand is normalized to full host/path form."""
        from napoln.core.resolver import normalize_source_for_match

        assert normalize_source_for_match("raiderrobert/flow") == "github.com/raiderrobert/flow"

    def test_already_normalized(self):
        """Already normalized sources pass through unchanged."""
        from napoln.core.resolver import normalize_source_for_match

        assert (
            normalize_source_for_match("github.com/raiderrobert/flow")
            == "github.com/raiderrobert/flow"
        )

    def test_local_path_unchanged(self):
        """Local paths are not normalized."""
        from napoln.core.resolver import normalize_source_for_match

        assert normalize_source_for_match("/path/to/skill") == "/path/to/skill"

    def test_http_url_stripped(self):
        """HTTP URLs are normalized."""
        from napoln.core.resolver import normalize_source_for_match

        assert normalize_source_for_match("http://github.com/owner/repo") == "github.com/owner/repo"

    def test_git_ssh_url(self):
        """Git SSH URLs (git@host:owner/repo) are normalized."""
        from napoln.core.resolver import normalize_source_for_match

        assert (
            normalize_source_for_match("git@github.com:owner/repo.git") == "github.com/owner/repo"
        )


class TestResolveLocal:
    """Local source resolution."""

    def test_resolve_valid_skill(self, tmp_path):
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            '---\nname: my-skill\ndescription: Test\nmetadata:\n  version: "1.0.0"\n---\n# Hello'
        )

        resolved = resolve_local(_local_parsed(skill_dir))

        assert resolved.source_type == "local"
        assert resolved.version == "1.0.0"
        assert resolved.skill_dir == skill_dir

    @pytest.mark.parametrize(
        "setup, match",
        [
            ("nonexistent", "does not exist"),
            ("file", "Not a directory"),
        ],
        ids=["nonexistent", "not-a-dir"],
    )
    def test_resolve_invalid_raises(self, tmp_path, setup, match):
        if setup == "nonexistent":
            path = tmp_path / "nope"
        else:
            path = tmp_path / "not-a-dir"
            path.write_text("hi")

        with pytest.raises(ResolverError, match=match):
            resolve_local(_local_parsed(path))

    def test_resolve_no_version_defaults(self, tmp_path):
        """Skills without version metadata default to 0.0.0."""
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("---\nname: my-skill\ndescription: x\n---\n# Hello")

        resolved = resolve_local(_local_parsed(skill_dir))
        assert resolved.version == "0.0.0"


class TestCheckProjectSource:
    """Local sources in a project manifest must stay inside the project."""

    @pytest.fixture
    def project(self, tmp_path, monkeypatch):
        project = tmp_path / "project"
        (project / "skills" / "good").mkdir(parents=True)
        (project / "skills" / "good" / "SKILL.md").write_text("x")
        (tmp_path / "outside").mkdir()
        (tmp_path / "outside" / "secret.txt").write_text("secret")
        monkeypatch.chdir(project)
        return project

    @pytest.mark.parametrize(
        "source",
        ["{project}/skills/good", "./skills/good", "github.com/owner/repo", "bundled"],
        ids=["absolute-inside", "relative-inside", "git", "bundled"],
    )
    def test_accepts(self, project, source):
        assert check_project_source("good", source.format(project=project), project) is None

    @pytest.mark.parametrize(
        "source", ["{tmp}/outside", "../outside"], ids=["absolute", "relative"]
    )
    def test_rejects_outside(self, project, tmp_path, source):
        with pytest.raises(UnsafePathError, match="outside the project") as exc:
            check_project_source("good", source.format(tmp=tmp_path), project)
        assert str(tmp_path / "outside") in str(exc.value)
        assert "--allow-outside-local-sources" in exc.value.fix

    def test_relative_source_is_relative_to_project_root(self, project, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path / "outside")

        assert check_project_source("good", "./skills/good", project) is None
        with pytest.raises(UnsafePathError, match="outside the project"):
            check_project_source("good", "../outside", project)

    def test_allow_outside_returns_the_path(self, project, tmp_path):
        outside = check_project_source("good", str(tmp_path / "outside"), project, True)

        assert outside == tmp_path / "outside"

    def test_rejects_source_linked_out_of_project(self, project, tmp_path):
        (project / "skills" / "linked").symlink_to(tmp_path / "outside", target_is_directory=True)

        with pytest.raises(UnsafePathError, match="is outside the project"):
            check_project_source("linked", "./skills/linked", project)

    def test_rejects_file_linked_out_of_project(self, project, tmp_path):
        (project / "skills" / "good" / "notes.md").symlink_to(tmp_path / "outside" / "secret.txt")

        with pytest.raises(UnsafePathError, match="links outside the project") as exc:
            check_project_source("good", "./skills/good", project)
        assert "notes.md" in str(exc.value)

    def test_rejects_bare_name_linked_out_of_project(self, project, tmp_path):
        (project / "linked").symlink_to(tmp_path / "missing", target_is_directory=True)

        with pytest.raises(UnsafePathError, match="is outside the project") as exc:
            check_project_source("good", "linked", project)
        assert str(tmp_path / "missing") in str(exc.value)

    @pytest.mark.parametrize("source", ["./loop", "loop"], ids=["explicit", "bare"])
    def test_rejects_symlink_loop(self, project, source):
        (project / "loop").symlink_to(project / "loop")

        with pytest.raises(UnsafePathError, match="Cannot resolve local source"):
            check_project_source("good", source, project)

    def test_accepts_missing_source_inside_project(self, project):
        assert check_project_source("good", "./skills/missing", project) is None


class TestSkillVersionIsChecked:
    """A SKILL.md version is a single safe path component or resolution fails."""

    @staticmethod
    def _skill(tmp_path, frontmatter_version: str):
        skill_dir = tmp_path / "my-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: my-skill\ndescription: x\n{frontmatter_version}\n---\n# Hello"
        )
        return skill_dir

    @pytest.mark.parametrize(
        "frontmatter_version",
        [
            "version: ../../escape",
            "version: /abs/escape",
            "version: a/b",
            'version: "a\\\\b"',
            'version: "1.0\\0"',
            'version: "1.0\\t"',
            'version: ""',
            "version: .hidden",
            "version: [1, 2]",
            'metadata:\n  version: "../x"',
        ],
        ids=[
            "parent",
            "absolute",
            "separator",
            "backslash",
            "nul",
            "tab",
            "empty",
            "leading-dot",
            "list",
            "metadata",
        ],
    )
    def test_unsafe_version_raises(self, tmp_path, frontmatter_version):
        skill_dir = self._skill(tmp_path, frontmatter_version)

        with pytest.raises(UnsafePathError, match="Invalid SKILL.md version"):
            resolve_local(_local_parsed(skill_dir))

    @pytest.mark.parametrize(
        "frontmatter_version, expected",
        [
            ('version: "1.0.0"', "1.0.0"),
            ("version: v1.2.3", "v1.2.3"),
            ('version: "0.0.0+abc1234"', "0.0.0+abc1234"),
            ("version: 1.5", "1.5"),
            ("version: 2024-01-01", "2024-01-01"),
            ('metadata:\n  version: "2.0.0-rc.1"', "2.0.0-rc.1"),
        ],
    )
    def test_normal_versions(self, tmp_path, frontmatter_version, expected):
        skill_dir = self._skill(tmp_path, frontmatter_version)
        assert resolve_local(_local_parsed(skill_dir)).version == expected


class TestRepoIdentityIsChecked:
    @pytest.mark.parametrize(
        "owner, repo", [("a\\b", "repo"), ("owner", "re\x00po"), ("-x", "repo"), ("", "")]
    )
    def test_unsafe_owner_or_repo_raises_before_touching_cache(self, tmp_path, owner, repo):
        parsed = ParsedSource(
            source_type="git",
            host="github.com",
            owner=owner,
            repo=repo,
            path="",
            version="",
            original="x",
        )

        with pytest.raises(UnsafePathError, match="repository owner and name"):
            resolver.resolve_git(parsed, tmp_path / "cache")

        assert not (tmp_path / "cache").exists()


class TestSkillsDirIsContained:
    def test_linked_skills_dir_outside_clone_raises(self, tmp_path):
        clone = tmp_path / "clone"
        clone.mkdir()
        outside = tmp_path / "outside"
        (outside / "a").mkdir(parents=True)
        (outside / "a" / "SKILL.md").write_text("---\nname: a\ndescription: x\n---\n")
        (clone / "skills").symlink_to(outside, target_is_directory=True)

        with pytest.raises(UnsafePathError, match="Invalid skills directory"):
            resolver._find_skill_in_repo(clone, "")


class TestRepoSubpathIsContained:
    @pytest.mark.parametrize("subpath", ["../outside", "skills/../../outside", "/abs"])
    def test_subpath_outside_clone_raises(self, tmp_path, subpath):
        clone = tmp_path / "clone"
        (clone / "skills" / "a").mkdir(parents=True)
        (clone / "skills" / "a" / "SKILL.md").write_text("---\nname: a\ndescription: x\n---\n")
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text("---\nname: outside\ndescription: x\n---\n")

        with pytest.raises(UnsafePathError, match="Invalid source path"):
            resolver._find_skill_in_repo(clone, subpath)


class TestShouldFetch:
    """Throttle decision for cached git fetches."""

    def test_missing_sentinel_triggers_fetch(self, tmp_path):
        assert _should_fetch(tmp_path / ".missing") is True

    def test_recent_sentinel_skips_fetch(self, tmp_path):
        sentinel = tmp_path / ".last-fetch"
        sentinel.touch()
        assert _should_fetch(sentinel, now=sentinel.stat().st_mtime + 10) is False

    def test_stale_sentinel_triggers_fetch(self, tmp_path):
        sentinel = tmp_path / ".last-fetch"
        sentinel.touch()
        assert _should_fetch(sentinel, now=sentinel.stat().st_mtime + 3600) is True


class TestResolveGitFetch:
    """resolve_git fetch scope and throttling."""

    @pytest.fixture
    def git_parsed(self):
        return ParsedSource(
            source_type="git",
            host="github.com",
            owner="owner",
            repo="repo",
            path="",
            version="main",
            original="owner/repo@main",
        )

    @pytest.fixture
    def populated_cache(self, tmp_path, git_parsed):
        """A cache dir with an already-cloned repo containing a SKILL.md."""
        cache_dir = tmp_path / "cache"
        clone_dir = cache_dir / f"{git_parsed.owner}-{git_parsed.repo}"
        clone_dir.mkdir(parents=True)
        (clone_dir / "SKILL.md").write_text("---\nname: repo\ndescription: x\n---\n# Hi")
        return cache_dir, clone_dir

    def _install_fake_git(self, monkeypatch, calls):
        monkeypatch.setattr(resolver.shutil, "which", lambda _: "/usr/bin/git")

        def fake_run(cmd, *_args, **_kwargs):
            calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

        monkeypatch.setattr(resolver.subprocess, "run", fake_run)

    def test_fetch_uses_origin_not_all_and_writes_sentinel(
        self, monkeypatch, git_parsed, populated_cache
    ):
        cache_dir, _ = populated_cache
        calls: list[list[str]] = []
        self._install_fake_git(monkeypatch, calls)

        resolver.resolve_git(git_parsed, cache_dir)

        fetch_calls = [c for c in calls if c[:2] == ["git", "fetch"]]
        assert fetch_calls == [["git", "fetch", "origin", "--tags"]]
        assert _fetch_sentinel(cache_dir, git_parsed.owner, git_parsed.repo).exists()

    def test_second_resolve_within_throttle_skips_fetch(
        self, monkeypatch, git_parsed, populated_cache
    ):
        cache_dir, _ = populated_cache
        calls: list[list[str]] = []
        self._install_fake_git(monkeypatch, calls)

        resolver.resolve_git(git_parsed, cache_dir)
        fetch_count_after_first = sum(1 for c in calls if c[:2] == ["git", "fetch"])
        resolver.resolve_git(git_parsed, cache_dir)
        fetch_count_after_second = sum(1 for c in calls if c[:2] == ["git", "fetch"])

        assert fetch_count_after_first == 1
        assert fetch_count_after_second == 1  # second call reused the cache

    def test_stale_sentinel_re_fetches(self, monkeypatch, git_parsed, populated_cache):
        cache_dir, _ = populated_cache
        calls: list[list[str]] = []
        self._install_fake_git(monkeypatch, calls)

        resolver.resolve_git(git_parsed, cache_dir)

        sentinel = _fetch_sentinel(cache_dir, git_parsed.owner, git_parsed.repo)
        import os as _os

        old = sentinel.stat().st_mtime - (resolver._FETCH_THROTTLE_SECONDS + 60)
        _os.utime(sentinel, (old, old))

        resolver.resolve_git(git_parsed, cache_dir)

        fetch_calls = [c for c in calls if c[:2] == ["git", "fetch"]]
        assert len(fetch_calls) == 2


class TestResolveGitSubdirectory:
    """resolve_git scoped to a subdirectory of a multi-bundle repo."""

    @pytest.fixture
    def bundle_cache(self, tmp_path, monkeypatch):
        cache_dir = tmp_path / "cache"
        clone_dir = cache_dir / "owner-repo"
        for rel in ("bundle-a/skills/alpha", "bundle-a/skills/beta", "bundle-b/skills/gamma"):
            d = clone_dir / rel
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: x\n---\n# Hi")
        (clone_dir / "bundle-a" / "README.md").write_text("not a skill")
        (clone_dir / "empty").mkdir()
        cache_dir.mkdir(exist_ok=True)
        _fetch_sentinel(cache_dir, "owner", "repo").touch()
        monkeypatch.setattr(resolver.shutil, "which", lambda _: "/usr/bin/git")
        monkeypatch.setattr(
            resolver.subprocess,
            "run",
            lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
        )
        return cache_dir

    @staticmethod
    def _parsed(path: str) -> ParsedSource:
        return ParsedSource(
            source_type="git",
            host="github.com",
            owner="owner",
            repo="repo",
            path=path,
            version="main",
            original=f"owner/repo/{path}@main",
        )

    @pytest.mark.parametrize(
        "path, skill_filter, expected_names",
        [
            ("bundle-a/skills", "*", ["alpha", "beta"]),
            ("bundle-a", "*", ["alpha", "beta"]),
            ("bundle-b/skills", "*", ["gamma"]),
            ("bundle-a/skills", "beta", ["beta"]),
            ("bundle-a/skills/alpha", "*", ["alpha"]),
            ("bundle-a/skills/alpha", None, ["alpha"]),
        ],
        ids=[
            "all-in-skills-dir",
            "all-in-bundle-root",
            "all-single-skill-bundle",
            "named-in-subdir",
            "all-on-direct-skill-path",
            "direct-skill-path",
        ],
    )
    def test_scopes_discovery_to_subdirectory(
        self, bundle_cache, path, skill_filter, expected_names
    ):
        result = resolver.resolve_git(self._parsed(path), bundle_cache, skill_filter=skill_filter)
        resolved = result if isinstance(result, list) else [result]

        assert [r.skill_name for r in resolved] == expected_names
        for r in resolved:
            rel = r.skill_dir.relative_to(bundle_cache / "owner-repo")
            assert r.source_id == f"github.com/owner/repo/{rel}"

    def test_picker_receives_only_subdirectory_skills(self, bundle_cache):
        from napoln.errors import MultipleSkillsError

        with pytest.raises(MultipleSkillsError) as exc:
            resolver.resolve_git(self._parsed("bundle-a/skills"), bundle_cache)

        assert sorted(d.name for d in exc.value.skill_dirs) == ["alpha", "beta"]
        assert exc.value.repo_dir == bundle_cache / "owner-repo"

    @pytest.mark.parametrize(
        "path, skill_filter, message",
        [
            ("missing", "*", "does not exist"),
            ("missing", None, "does not exist"),
            ("empty", "*", "No SKILL.md found"),
            ("empty", None, "No SKILL.md found"),
            ("bundle-a/skills", "gamma", "not found"),
        ],
        ids=["missing-all", "missing-single", "empty-all", "empty-single", "wrong-name"],
    )
    def test_subdirectory_errors(self, bundle_cache, path, skill_filter, message):
        with pytest.raises(ResolverError, match=message):
            resolver.resolve_git(self._parsed(path), bundle_cache, skill_filter=skill_filter)

    def test_wrong_name_lists_available_skills(self, bundle_cache):
        with pytest.raises(ResolverError) as exc:
            resolver.resolve_git(self._parsed("bundle-a/skills"), bundle_cache, skill_filter="nope")

        assert exc.value.fix == "Available skills: alpha, beta."
        assert "napoln list" not in str(exc.value.fix)


class TestResolveGitLatestTagFallback:
    """resolve_git falls back to the default branch when the latest tag has no skills."""

    @staticmethod
    def _git(cwd, *args):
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

    @pytest.fixture
    def product_repo_cache(self, tmp_path):
        """A cached clone whose only semver tag predates the skills/ directory."""
        origin = tmp_path / "origin"
        origin.mkdir()
        self._git(origin, "init", "--quiet", "-b", "main")
        (origin / "README.md").write_text("a product")
        self._git(origin, "add", ".")
        self._git(origin, "commit", "--quiet", "-m", "product")
        self._git(origin, "tag", "v0.180.0")
        self._git(origin, "branch", "pre-skills")
        for name in ("alpha", "beta"):
            d = origin / "skills" / name
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: x\n---\n# Hi")
        self._git(origin, "add", ".")
        self._git(origin, "commit", "--quiet", "-m", "add skills")

        cache_dir = tmp_path / "cache"
        cache_dir.mkdir()
        self._git(tmp_path, "clone", "--quiet", str(origin), str(cache_dir / "owner-repo"))
        _fetch_sentinel(cache_dir, "owner", "repo").touch()
        return cache_dir

    @staticmethod
    def _parsed(version: str = "") -> ParsedSource:
        return ParsedSource(
            source_type="git",
            host="github.com",
            owner="owner",
            repo="repo",
            path="",
            version=version,
            original="owner/repo",
        )

    @pytest.mark.parametrize("skill_filter", ["*", "beta"])
    def test_falls_back_to_default_branch(self, product_repo_cache, skill_filter):
        result = resolver.resolve_git(self._parsed(), product_repo_cache, skill_filter)
        resolved = result if isinstance(result, list) else [result]

        expected = ["alpha", "beta"] if skill_filter == "*" else ["beta"]
        assert [r.skill_name for r in resolved] == expected
        for r in resolved:
            assert r.version.startswith("0.0.0+")
            assert r.notice.startswith("Latest tag v0.180.0 has no matching skills; using main @ ")

    def test_picker_offered_from_default_branch(self, product_repo_cache):
        from napoln.errors import MultipleSkillsError

        with pytest.raises(MultipleSkillsError) as exc:
            resolver.resolve_git(self._parsed(), product_repo_cache)

        assert sorted(d.name for d in exc.value.skill_dirs) == ["alpha", "beta"]
        assert exc.value.notice.startswith(
            "Latest tag v0.180.0 has no matching skills; using main @ "
        )

    def test_explicit_version_does_not_fall_back(self, product_repo_cache):
        with pytest.raises(ResolverError, match="No SKILL.md found"):
            resolver.resolve_git(self._parsed("v0.180.0"), product_repo_cache, "*")

    def test_followed_branch_does_not_fall_back(self, product_repo_cache):
        with pytest.raises(ResolverError, match="No SKILL.md found"):
            resolver.resolve_git(
                self._parsed(), product_repo_cache, "*", installed_ref="pre-skills"
            )


class TestFrontmatterExtractionFallbacks:
    """Unparseable SKILL.md frontmatter falls back to defaults instead of crashing."""

    @pytest.mark.parametrize(
        "content",
        [
            b"---\n[invalid yaml\n---\n# Hi",
            b"---\nversion: 2024-13-01\ndescription: x\n---\n# Hi",
            b"---\nversion: !!int abc\ndescription: x\n---\n# Hi",
            b"---\nversion: 1.0.0\ndescription: \xff\xfe\n---\n# Hi",
            b"---\nversion: !!bool maybe\ndescription: x\n---\n# Hi",
            b"---\nversion: !!float\ndescription: x\n---\n# Hi",
            b"---\nversion: !!timestamp abc\ndescription: x\n---\n# Hi",
            b"---\nversion: " + b"[" * 5000 + b"\n---\n# Hi",
            b"---\nversion: 0x" + b"f" * 4000 + b"\ndescription: 0x" + b"f" * 4000 + b"\n---\n",
            b"---\nversion: 1" + b":59" * 300 + b".5\ndescription: x\n---\n",
            b"---\nversion: !!timestamp {=: 2024-01-01}\ndescription: x\n---\n",
        ],
        ids=[
            "yaml-syntax",
            "invalid-date",
            "invalid-tagged-int",
            "invalid-utf8",
            "invalid-tagged-bool",
            "empty-tagged-float",
            "invalid-tagged-timestamp",
            "deeply-nested",
            "oversized-hex-int",
            "base60-float-overflow",
            "tagged-timestamp-mapping",
        ],
    )
    @pytest.mark.usefixtures("default_int_digit_limit")
    def test_malformed_frontmatter(self, tmp_path, content):
        (tmp_path / "SKILL.md").write_bytes(content)

        assert _extract_version(tmp_path) == DEFAULT_VERSION
        assert extract_description(tmp_path) == ""

    def test_unprintable_frontmatter_values_fall_back(self, tmp_path, monkeypatch):
        """Values str() cannot convert, such as deeply nested aliases, use the defaults."""

        class Unprintable:
            def __str__(self) -> str:
                raise RecursionError("maximum recursion depth exceeded")

        (tmp_path / "SKILL.md").write_text("---\nversion: x\ndescription: x\n---\n# Hi")
        monkeypatch.setattr(
            "napoln.core.resolver.yaml.safe_load",
            lambda _text: {"version": Unprintable(), "description": Unprintable()},
        )

        assert _extract_version(tmp_path) == DEFAULT_VERSION
        assert extract_description(tmp_path) == ""

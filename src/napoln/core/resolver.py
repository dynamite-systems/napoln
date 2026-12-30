"""Source resolution — parse source identifiers and resolve skills.

Handles git repos, local paths, and (future) registry sources.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import yaml

from napoln.core.hasher import hash_skill
from napoln.core.safepath import (
    MAX_VERSION_LENGTH,
    check_component,
    check_install_id,
    check_ref,
    check_tree,
    ensure_within,
    find_outside,
)
from napoln.core.store import get_stored_skill, store_skill
from napoln.errors import (
    MultipleSkillsError,
    ResolverError,
    SourcePathNotFoundError,
    UnsafePathError,
)


class SourceType(StrEnum):
    """How a skill was identified — controls how it's resolved.

    StrEnum so existing `== "git"` comparisons keep working for any caller we
    haven't migrated yet, but type checkers see the closed set.
    """

    LOCAL = "local"
    GIT = "git"
    REGISTRY = "registry"


@dataclass
class ResolvedSource:
    """A resolved skill source."""

    source_type: SourceType
    source_id: str  # Original source identifier
    skill_dir: Path  # Path to the skill directory (possibly in cache/temp)
    version: str  # Resolved version
    cleanup: bool = False  # Whether to clean up skill_dir after use
    skill_name: str = ""  # Resolved skill name (from SKILL.md or directory name)
    parsed: ParsedSource | None = None  # Typed source metadata for git sources
    notice: str = ""  # Informational message for the user (e.g. ref fallback)


# Git shorthand patterns
_GITHUB_SHORT = re.compile(r"^([a-zA-Z0-9._-]+)/([a-zA-Z0-9._-]+)(?:/(.+?))?(?:@(.+))?$")
_GIT_URL = re.compile(r"^(?:https?://|git@)([^/]+)[/:](.+?)(?:\.git)?$")
_DOMAIN_PATH = re.compile(
    r"^([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})/([a-zA-Z0-9._-]+)/([a-zA-Z0-9._-]+)(?:/(.+?))?(?:@(.+))?$"
)

DEFAULT_VERSION = "0.0.0"
_SEMVER_TAG = re.compile(r"^v?(\d+\.\d+\.\d+(?:-.+)?)$")

# Cached git fetches are considered fresh within this many seconds.
_FETCH_THROTTLE_SECONDS = 300


def _fetch_sentinel(cache_dir: Path, owner: str, repo: str) -> Path:
    """Return the path to the last-fetch marker for a cached clone."""
    return cache_dir / f".{owner}-{repo}.last-fetch"


def _should_fetch(sentinel: Path, now: float | None = None) -> bool:
    """Return True if the cached clone's fetch marker is missing or stale."""
    if not sentinel.exists():
        return True
    try:
        mtime = sentinel.stat().st_mtime
    except OSError:
        return True
    current = time.time() if now is None else now
    return (current - mtime) >= _FETCH_THROTTLE_SECONDS


@dataclass
class ParsedSource:
    """Parsed source identifier."""

    source_type: SourceType
    host: str  # e.g. "github.com"
    owner: str  # e.g. "owner"
    repo: str  # e.g. "repo"
    path: str  # subdirectory path within repo
    version: str  # tag, branch, commit, or ""
    original: str  # original input string
    local_path: Path | None = None  # for local sources


def parse_source(source: str, base: Path | None = None) -> ParsedSource:
    """Parse a source identifier into its components.

    Handles:
        - Local paths: ./path, /absolute/path
        - GitHub shorthand: owner/repo, owner/repo@v1.0
        - Full domain: github.com/owner/repo/path@version
        - Git URLs: https://github.com/owner/repo.git
        - Registry names (future): my-skill, @owner/my-skill

    Args:
        source: Source identifier string.
        base: Directory that relative local paths are relative to. Defaults
            to the current directory.

    Returns:
        ParsedSource with parsed components.
    """
    # Local path
    if source.startswith(("./", "../", "/")):
        try:
            local_path = (base / source if base else Path(source)).resolve()
        except RuntimeError as e:
            raise ResolverError(
                f"Could not resolve local path: {source}",
                cause=str(e),
                fix="Check the path for a symlink loop.",
            ) from e
        return ParsedSource(
            source_type=SourceType.LOCAL,
            host="",
            owner="",
            repo="",
            path="",
            version="",
            original=source,
            local_path=local_path,
        )

    # Check if it looks like a Windows path or just a directory name
    local_path = base / source if base else Path(source)
    if local_path.exists() and local_path.is_dir():
        return ParsedSource(
            source_type=SourceType.LOCAL,
            host="",
            owner="",
            repo="",
            path="",
            version="",
            original=source,
            local_path=local_path.resolve(),
        )

    # Full domain form: github.com/owner/repo/path@version
    m = _DOMAIN_PATH.match(source)
    if m:
        host, owner, repo, path, version = m.groups()
        return ParsedSource(
            source_type=SourceType.GIT,
            host=host,
            owner=owner,
            repo=repo,
            path=path or "",
            version=version or "",
            original=source,
        )

    # Git URL: https://github.com/owner/repo.git
    m = _GIT_URL.match(source)
    if m:
        host, path = m.groups()
        parts = path.split("/")
        owner = parts[0] if len(parts) > 0 else ""
        repo = parts[1] if len(parts) > 1 else ""
        return ParsedSource(
            source_type=SourceType.GIT,
            host=host,
            owner=owner,
            repo=repo,
            path="",
            version="",
            original=source,
        )

    # GitHub shorthand: owner/repo, owner/repo/path, owner/repo@version
    m = _GITHUB_SHORT.match(source)
    if m:
        owner, repo, path, version = m.groups()
        return ParsedSource(
            source_type=SourceType.GIT,
            host="github.com",
            owner=owner,
            repo=repo,
            path=path or "",
            version=version or "",
            original=source,
        )

    # Registry name (future)
    if re.match(r"^@?[a-z0-9-]+(/[a-z0-9-]+)?$", source):
        return ParsedSource(
            source_type=SourceType.REGISTRY,
            host="",
            owner="",
            repo="",
            path="",
            version="",
            original=source,
        )

    raise ResolverError(
        f"Could not parse source: {source}",
        fix=(
            "Use one of these formats:\n"
            "  napoln add ./path/to/skill        (local)\n"
            "  napoln add owner/repo              (GitHub)\n"
            "  napoln add github.com/owner/repo   (full URL)"
        ),
    )


def resolve_local(parsed: ParsedSource) -> ResolvedSource:
    """Resolve a local source to a skill directory.

    Args:
        parsed: Parsed source identifier with local_path set.

    Returns:
        ResolvedSource pointing to the skill directory.
    """
    if parsed.local_path is None:
        raise ResolverError(f"No local path in source: {parsed.original}")

    skill_dir = parsed.local_path
    if not skill_dir.exists():
        raise ResolverError(
            f"Path does not exist: {skill_dir}",
            fix="Check the path and try again.",
        )

    if not skill_dir.is_dir():
        raise ResolverError(
            f"Not a directory: {skill_dir}",
            fix="Provide a path to a skill directory containing SKILL.md.",
        )

    # Determine version from metadata
    version = _extract_version(skill_dir)

    return ResolvedSource(
        source_type=SourceType.LOCAL,
        source_id=str(skill_dir),
        skill_dir=skill_dir,
        version=version,
    )


def _unresolvable_source(install_id: str, source: str, cause: str) -> UnsafePathError:
    """Return the error for a local source that cannot be resolved."""
    return UnsafePathError(
        f"Cannot resolve local source for {install_id!r}: {source}",
        cause=cause,
        fix="Fix or remove this skill's entry in the manifest.",
    )


def check_project_source(
    install_id: str, source: str, project_root: Path, allow_outside: bool = False
) -> Path | None:
    """Check that a local source from a project manifest stays inside the project.

    A project manifest is committed to the project's repository, so a local
    source in it could name any directory on the machine. The source, and
    everything under it, must resolve inside project_root after following
    symlinks. Relative paths are relative to project_root, and a bare name
    that is a symlink in project_root is checked as a local path. Other
    source types are left to their own checks.

    Returns:
        None if the source is not a local path or stays inside the project.
        With allow_outside, the path that leads outside, if any.

    Raises:
        UnsafePathError: If the source leads outside the project and
            allow_outside is false, or a local path cannot be resolved.
    """
    if source == "bundled":
        return None
    explicit = source.startswith(("./", "../", "/"))
    try:
        if not explicit and (project_root / source).is_symlink():
            source, explicit = f"./{source}", True
        parsed = parse_source(source, project_root)
    except ResolverError as e:
        if not explicit:
            return None
        raise _unresolvable_source(install_id, source, e.cause or str(e)) from e
    except (OSError, ValueError) as e:
        raise UnsafePathError(f"Invalid source for {install_id!r} {source!r}", cause=str(e)) from e
    if parsed.source_type != SourceType.LOCAL or parsed.local_path is None:
        return None
    local = parsed.local_path
    try:
        local.resolve(strict=True)
    except FileNotFoundError:
        pass
    except (OSError, RuntimeError) as e:
        raise _unresolvable_source(install_id, source, str(e)) from e
    outside = find_outside(project_root, local)
    if outside is None or allow_outside:
        return outside
    fix = (
        "Use a local source inside the project, or rerun with "
        "--allow-outside-local-sources if you trust this path."
    )
    if outside == local:
        resolves = f"{source} resolves to it; " if source != str(local) else ""
        raise UnsafePathError(
            f"Local source for {install_id!r} is outside the project: {local}",
            cause=f"{resolves}project manifests may only use local sources inside {project_root}",
            fix=fix,
        )
    raise UnsafePathError(
        f"Local source for {install_id!r} links outside the project: {outside}",
        cause=f"it resolves to {outside.resolve()}, outside {project_root}",
        fix=fix,
    )


def resolve_git(
    parsed: ParsedSource,
    cache_dir: Path,
    skill_filter: str | None = None,
    installed_ref: str = "",
    *,
    restore_hash: str | None = None,
) -> ResolvedSource | list[ResolvedSource]:
    """Resolve a git source by cloning the repo.

    Args:
        parsed: Parsed source with git details.
        cache_dir: Directory to use for cloning.
        skill_filter: If '*', return all skills. If a name, return that one.
                      If None, error on multi-skill repos.
        installed_ref: Version the skill is currently installed at. When
                       parsed.version is empty and this names a branch, the
                       branch is followed instead of the latest tag.
        restore_hash: Verify a normalized manifest version against this saved hash.

    Returns:
        ResolvedSource or list of ResolvedSource for multi-skill repos.

    Raises:
        UnsafePathError: If the requested or resolved ref, a SKILL.md version,
            or the subpath is not safe to use in a path.
    """
    if parsed.version:
        check_ref(parsed.version)
    check_component(f"{parsed.owner}-{parsed.repo}", "repository owner and name")
    if not shutil.which("git"):
        raise ResolverError(
            "git is not installed",
            fix="Install git and try again.",
        )

    repo_url = f"https://{parsed.host}/{parsed.owner}/{parsed.repo}.git"
    clone_dir = cache_dir / f"{parsed.owner}-{parsed.repo}"
    sentinel = _fetch_sentinel(cache_dir, parsed.owner, parsed.repo)

    try:
        if clone_dir.exists():
            # Refresh the existing clone, but throttle to avoid a fetch per
            # add/upgrade on large repos.
            if _should_fetch(sentinel):
                subprocess.run(
                    ["git", "fetch", "origin", "--tags"],
                    cwd=str(clone_dir),
                    capture_output=True,
                    check=True,
                )
                sentinel.touch()
        else:
            # Fresh clone
            clone_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "clone", "--quiet", repo_url, str(clone_dir)],
                capture_output=True,
                check=True,
            )
            sentinel.touch()
    except subprocess.CalledProcessError as e:
        raise ResolverError(
            f"Failed to clone {repo_url}",
            cause=e.stderr.decode("utf-8", errors="replace").strip(),
            fix="Check the URL and your network connection.",
        )

    # Checkout the right version
    ref = parsed.version
    if not ref and installed_ref and _is_remote_branch(clone_dir, installed_ref):
        ref = installed_ref
    latest_tag = ""
    if not ref:
        ref = latest_tag = _resolve_latest_version(clone_dir)
    # Keep the manifest version for the store key. Only the checkout needs the Git ref.
    restore_ref = _restore_ref(clone_dir, ref) if parsed.version and restore_hash else None
    if ref:
        _checkout(clone_dir, restore_ref or ref, repo_url)
    if restore_ref and ref == f"{DEFAULT_VERSION}+{restore_ref}":
        # A branch with the same name as the short hash can win Git's ref lookup.
        if not _get_head_short_hash(clone_dir, len(restore_ref)).startswith(restore_ref):
            raise ResolverError(f"Restored Git commit does not match {ref}")

    source_id = f"{parsed.host}/{parsed.owner}/{parsed.repo}"
    try:
        result = _resolve_checkout(clone_dir, parsed, ref, source_id, skill_filter)
        if restore_ref and (
            isinstance(result, list) or hash_skill(result.skill_dir) != restore_hash
        ):
            raise ResolverError(f"Restored Git source does not match the manifest for {source_id}")
        return result
    except MultipleSkillsError:
        raise
    except ResolverError:
        # The latest semver tag may predate the skills (e.g. a product repo
        # that added skills/ later). Only an auto-picked tag falls back;
        # an explicit @version or a followed branch is honoured as-is.
        if not latest_tag:
            raise
        branch = _default_branch(clone_dir)
        if not branch:
            raise
        _checkout(clone_dir, f"origin/{branch}", repo_url)
        notice = (
            f"Latest tag {ref} has no matching skills; "
            f"using {branch} @ {_get_head_short_hash(clone_dir)}"
        )
        try:
            return _resolve_checkout(clone_dir, parsed, "", source_id, skill_filter, notice)
        except MultipleSkillsError as e:
            e.notice = notice
            raise


def _restore_ref(repo_dir: Path, version: str) -> str | None:
    """Choose a ref for normalized versions. Leave other Git versions alone."""
    commit = re.fullmatch(r"0\.0\.0\+([0-9a-f]{7,64})", version)
    if not commit and (version.startswith("v") or not _SEMVER_TAG.fullmatch(version)):
        return None
    for prefix in ("refs/tags/", "refs/heads/", "refs/remotes/origin/"):
        if _has_ref(repo_dir, prefix + version):
            return version
    if commit:
        return commit.group(1)
    tag = f"refs/tags/v{version}"
    if _has_ref(repo_dir, tag):
        return tag
    raise ResolverError(f"Could not find the Git ref for {version}")


def _checkout(clone_dir: Path, ref: str, repo_url: str) -> None:
    """Check out a tag, branch, or commit in a cached clone.

    Raises:
        UnsafePathError: If ref is not a safe git ref.
    """
    check_ref(ref)
    # Check out branches from the remote-tracking ref so a fetch is picked
    # up; the local branch in the cached clone is never fast-forwarded.
    checkout = f"origin/{ref}" if _is_remote_branch(clone_dir, ref) else ref
    try:
        subprocess.run(
            ["git", "checkout", "--quiet", checkout],
            cwd=str(clone_dir),
            capture_output=True,
            check=True,
        )
    except subprocess.CalledProcessError as e:
        raise ResolverError(
            f"Could not checkout '{ref}' in {repo_url}",
            cause=e.stderr.decode("utf-8", errors="replace").strip(),
            fix=f"Check that the tag/branch/commit '{ref}' exists.",
        )


def _default_branch(repo_dir: Path) -> str:
    """Return the remote's default branch name (e.g. 'main'), or '' if unknown."""
    try:
        result = subprocess.run(
            ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError:
        return ""
    return result.stdout.strip().removeprefix("origin/")


def _resolve_checkout(
    clone_dir: Path,
    parsed: ParsedSource,
    ref: str,
    source_id: str,
    skill_filter: str | None,
    notice: str = "",
) -> ResolvedSource | list[ResolvedSource]:
    """Discover skills in the currently checked-out tree of a clone."""
    discovery_root = _discovery_root(clone_dir, parsed.path)

    # Handle multi-skill repos (or multi-skill subdirectories)
    if skill_filter and not (discovery_root / "SKILL.md").exists():
        skill_dirs = _find_all_skills_in_repo(discovery_root)
        if not skill_dirs:
            raise ResolverError(
                _no_skill_message(parsed.path),
                fix="Make sure the path contains at least one directory with a SKILL.md file.",
            )
        if skill_filter != "*":
            # Filter to a specific skill
            available = sorted({d.name for d in skill_dirs})
            skill_dirs = [d for d in skill_dirs if d.name == skill_filter]
            if not skill_dirs:
                raise ResolverError(
                    f"Skill '{skill_filter}' not found in the repository",
                    fix=f"Available skills: {', '.join(available)}.",
                )

        results = []
        for sd in skill_dirs:
            check_tree(clone_dir, sd)
            version = resolve_version(sd, ref, clone_dir)
            rel = sd.relative_to(clone_dir)
            sid = f"{source_id}/{rel}" if str(rel) != "." else source_id
            results.append(
                ResolvedSource(
                    source_type=SourceType.GIT,
                    source_id=sid,
                    skill_dir=sd,
                    version=version,
                    cleanup=False,
                    skill_name=sd.name,
                    parsed=parsed,
                    notice=notice,
                )
            )
        if len(results) == 1:
            return results[0]
        return results

    # Single skill resolution
    skill_dir = check_tree(clone_dir, _find_skill_in_repo(clone_dir, parsed.path))
    version = resolve_version(skill_dir, ref, clone_dir)

    rel = skill_dir.relative_to(clone_dir)
    if str(rel) != ".":
        source_id += f"/{rel}"

    return ResolvedSource(
        source_type=SourceType.GIT,
        source_id=source_id,
        skill_dir=skill_dir,
        version=version,
        cleanup=False,
        skill_name=skill_dir.name,
        parsed=parsed,
        notice=notice,
    )


def _is_remote_branch(repo_dir: Path, ref: str) -> bool:
    """Return True if ref names a branch on origin and no tag has the same name."""
    return _has_ref(repo_dir, f"refs/remotes/origin/{ref}") and not _has_ref(
        repo_dir, f"refs/tags/{ref}"
    )


def _has_ref(repo_dir: Path, refname: str) -> bool:
    """Return True if the full refname exists in the repo."""
    result = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", refname],
        cwd=str(repo_dir),
        capture_output=True,
    )
    return result.returncode == 0


def _get_head_short_hash(repo_dir: Path, length: int = 7) -> str:
    """Get the short commit hash of HEAD."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", f"--short={length}", "HEAD"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        return ""


def resolve_version(skill_dir: Path, ref: str, repo_dir: Path) -> str:
    """Resolve a skill's version from metadata, git ref, or HEAD hash.

    Priority:
    1. metadata.version from SKILL.md frontmatter
    2. The git ref (tag/branch) if it looks like a semver
    3. The git ref as-is (branch name, commit)
    4. HEAD short commit hash (e.g. '0.1.0+a3f7c4d' if no semver, or just the hash)

    Raises:
        UnsafePathError: If the SKILL.md version or the ref is not safe to use in a path.
    """
    # 1. Check SKILL.md metadata
    meta_version = _extract_version(skill_dir)
    if meta_version != DEFAULT_VERSION:
        return meta_version

    # 2/3. Use the ref if one was resolved (tag or branch)
    if ref:
        v = ref
        if v.startswith("v") and _SEMVER_TAG.match(v):
            v = v[1:]
        return check_ref(v)

    # 4. Fall back to HEAD commit hash
    short_hash = _get_head_short_hash(repo_dir)
    if short_hash:
        return f"{DEFAULT_VERSION}+{short_hash}"

    return DEFAULT_VERSION


def _resolve_latest_version(repo_dir: Path) -> str:
    """Find the latest semver tag, or HEAD if no tags."""
    try:
        result = subprocess.run(
            ["git", "tag", "-l"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        tags = result.stdout.strip().split("\n")
        semver_tags = []
        for tag in tags:
            tag = tag.strip()
            if tag and _SEMVER_TAG.match(tag):
                semver_tags.append(tag)

        if semver_tags:
            # Sort by semver (simple string sort works for most cases)
            semver_tags.sort(key=_semver_sort_key, reverse=True)
            return semver_tags[0]
    except subprocess.CalledProcessError:
        pass

    return ""  # Use default branch HEAD


def _semver_sort_key(tag: str) -> tuple[int, ...]:
    """Create a sort key from a semver tag."""
    version = tag.lstrip("v").split("-")[0]
    parts = version.split(".")
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return (0, 0, 0)


def _find_all_skills_in_repo(repo_dir: Path) -> list[Path]:
    """Find all skill directories in a repo (for --skill '*')."""
    results: list[Path] = []

    # Root-level skill
    if (repo_dir / "SKILL.md").exists():
        results.append(repo_dir)
        return results

    # Scan for SKILL.md files everywhere
    for skill_md in sorted(repo_dir.rglob("SKILL.md")):
        if ".git" not in skill_md.parts:
            results.append(skill_md.parent)

    return results


def _discovery_root(repo_dir: Path, subpath: str) -> Path:
    """Return the directory to search for skills, validating any subpath.

    Raises:
        UnsafePathError: If the subpath resolves outside the repository.
    """
    if not subpath:
        return repo_dir
    root = ensure_within(repo_dir, repo_dir / subpath, "source path", allow_root=True)
    if not root.is_dir():
        raise SourcePathNotFoundError(
            f"Path '{subpath}' does not exist in the repository",
            fix="Check the path within the repository.",
        )
    return root


def _no_skill_message(subpath: str) -> str:
    if subpath:
        return f"No SKILL.md found at {subpath} in the repository"
    return "No SKILL.md found in the repository"


def _find_skill_in_repo(repo_dir: Path, subpath: str) -> Path:
    """Find a single skill directory in a cloned repo.

    The search root is repo_dir, or repo_dir/subpath when a subpath is given.
    Checks, in order:
    1. If the root has SKILL.md, use it
    2. If the root has a skills/ directory, look there
    3. Scan for any SKILL.md files under the root

    Raises MultipleSkillsError (with repo_dir, not the subpath) when more than
    one skill is found so callers can offer a picker.
    """
    root = _discovery_root(repo_dir, subpath)

    # Root-level skill
    if (root / "SKILL.md").exists():
        return root

    # Convention: skills/ directory
    skills_dir = root / "skills"
    if skills_dir.is_dir():
        ensure_within(repo_dir, skills_dir, "skills directory")
        skill_dirs = [d for d in skills_dir.iterdir() if d.is_dir() and (d / "SKILL.md").exists()]
        if len(skill_dirs) == 1:
            return skill_dirs[0]
        if len(skill_dirs) > 1:
            raise MultipleSkillsError(repo_dir, skill_dirs)

    # Scan for any SKILL.md
    skill_files = list(root.rglob("SKILL.md"))
    # Filter out git internals
    skill_files = [f for f in skill_files if ".git" not in f.parts]
    if len(skill_files) == 1:
        return skill_files[0].parent
    if len(skill_files) > 1:
        raise MultipleSkillsError(repo_dir, [f.parent for f in skill_files])

    raise ResolverError(
        _no_skill_message(subpath),
        fix="Make sure the path contains a valid skill with a SKILL.md file.",
    )


def _read_frontmatter(skill_dir: Path) -> dict | None:
    """Return the parsed SKILL.md frontmatter, or None if it is missing or malformed.

    For malformed input, ``yaml.safe_load`` raises ``ValueError``, ``KeyError``,
    ``IndexError``, ``AttributeError``, ``TypeError``, ``OverflowError`` or
    ``RecursionError`` as well as ``yaml.YAMLError``, for example on invalid
    dates, oversized base-60 floats or tagged scalars such as ``!!bool maybe``.
    """
    try:
        content = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    if not content.startswith("---"):
        return None
    end = content.find("---", 3)
    if end == -1:
        return None
    try:
        frontmatter = yaml.safe_load(content[3:end])
    except (
        yaml.YAMLError,
        ValueError,
        LookupError,
        AttributeError,
        TypeError,
        OverflowError,
        RecursionError,
    ):
        return None
    return frontmatter if isinstance(frontmatter, dict) else None


def _frontmatter_str(value: object, default: str) -> str:
    """Return str(value), or default if it cannot be converted.

    str() raises ValueError for integers past Python's digit limit, which a
    hexadecimal YAML scalar can reach, and RecursionError for lists nested
    deeply through YAML aliases.
    """
    try:
        return str(value)
    except (ValueError, RecursionError):
        return default


def _extract_version(skill_dir: Path) -> str:
    """Extract version from SKILL.md frontmatter metadata.

    Raises:
        UnsafePathError: If the version is not a single safe path component.
    """
    frontmatter = _read_frontmatter(skill_dir)
    if frontmatter is None:
        return DEFAULT_VERSION
    # Check metadata.version first, then version
    metadata = frontmatter.get("metadata", {})
    if isinstance(metadata, dict) and "version" in metadata:
        raw = metadata["version"]
    elif "version" in frontmatter:
        raw = frontmatter["version"]
    else:
        return DEFAULT_VERSION
    version = _frontmatter_str(raw, DEFAULT_VERSION)
    return check_component(version, "SKILL.md version", max_length=MAX_VERSION_LENGTH)


def extract_description(skill_dir: Path) -> str:
    """Extract description from SKILL.md frontmatter."""
    frontmatter = _read_frontmatter(skill_dir)
    if frontmatter is None:
        return ""
    return _frontmatter_str(frontmatter.get("description", ""), "")


def discover_skills_in_repo(repo_dir: Path) -> list[Path]:
    """Discover all skill directories in a repository.

    Returns:
        List of paths to directories containing SKILL.md.
    """
    skill_dirs = []

    # Root-level skill
    if (repo_dir / "SKILL.md").exists():
        skill_dirs.append(repo_dir)
        return skill_dirs

    # Scan for SKILL.md files
    for skill_md in sorted(repo_dir.rglob("SKILL.md")):
        if ".git" not in skill_md.parts:
            skill_dirs.append(skill_md.parent)

    return skill_dirs


def discover_skill_choices(repo_dir: Path) -> list[tuple[str, str, Path]]:
    """Discover skills with names and descriptions.

    Returns:
        List of (name, description, path) tuples.
    """
    results = []
    for skill_dir in discover_skills_in_repo(repo_dir):
        name = skill_dir.name
        desc = extract_description(skill_dir)
        results.append((name, desc, skill_dir))
    return results


def normalize_source_for_match(source: str) -> str:
    """Normalize a source identifier for matching against manifest entries.

    - Strips https://github.com/ prefix and .git suffix from full URLs
    - Converts GitHub shorthand (owner/repo) to normalized form
    - Returns local paths unchanged

    Args:
        source: Source identifier (URL, shorthand, or local path).

    Returns:
        Normalized source identifier for matching.
    """
    # Strip .git suffix
    if source.endswith(".git"):
        source = source[:-4]

    # Strip URL scheme
    if source.startswith("https://"):
        source = source[8:]
    elif source.startswith("http://"):
        source = source[7:]
    elif source.startswith("git@"):
        # git@github.com:owner/repo -> github.com/owner/repo
        source = source[4:].replace(":", "/")

    # Check if already normalized (has host with domain, e.g. github.com/owner/repo)
    # vs shorthand (owner/repo) which needs normalization
    if "/" in source:
        first_segment = source.split("/")[0]
        # If first segment has a dot, it's likely a host (already normalized)
        if "." in first_segment:
            return source

    # GitHub shorthand: owner/repo -> github.com/owner/repo
    parsed = parse_source(source)
    if parsed.source_type == SourceType.GIT and parsed.host:
        return f"{parsed.host}/{parsed.owner}/{parsed.repo}"

    return source


def resolve_and_store(
    source: str,
    skill_name: str,
    napoln_home: Path,
    version_constraint: str | None = None,
    base: Path | None = None,
    *,
    restore_hash: str | None = None,
) -> tuple[Path, str]:
    """Resolve a source and store the skill. Returns (store_path, content_hash).

    Handles local paths, git sources, and the special "bundled" source.
    For Git restores, check normalized versions against the manifest hash.
    Relative local paths are relative to base, or the current directory.
    Raises ResolverError, StoreError, or UnsafePathError on failure.
    """
    check_install_id(skill_name)
    if source == "bundled":
        skill_dir = Path(__file__).parent.parent / "skills" / skill_name
        if not (skill_dir.exists() and (skill_dir / "SKILL.md").exists()):
            raise ResolverError(f"Bundled skill '{skill_name}' not found")
        return store_skill(skill_dir, skill_name, version_constraint or "0.1.0", napoln_home)

    parsed = parse_source(source, base)

    resolved: ResolvedSource
    if parsed.source_type == SourceType.LOCAL:
        resolved = resolve_local(parsed)
    elif parsed.source_type == SourceType.GIT:
        if version_constraint:
            parsed.version = version_constraint
        cache_dir = napoln_home / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        git_result = resolve_git(parsed, cache_dir, restore_hash=restore_hash)
        if isinstance(git_result, ResolvedSource):
            resolved = git_result
        else:
            matched = next((r for r in git_result if r.skill_name == skill_name), None)
            if matched is None:
                raise ResolverError(f"Skill '{skill_name}' not found in multi-skill repo")
            resolved = matched
    else:
        raise ResolverError(f"Unsupported source type: {parsed.source_type}")

    return store_skill(resolved.skill_dir, skill_name, resolved.version, napoln_home)


def ensure_stored(
    skill_name: str,
    version: str,
    store_hash: str,
    source: str,
    napoln_home: Path,
    base: Path | None = None,
) -> Path:
    """Return the store path for a skill, re-fetching from source if missing.

    Relative local sources are relative to base, or the current directory.

    Raises ResolverError or StoreError if the skill can't be found or fetched,
    or UnsafePathError if the name, version, or hash is not safe to use in a path.
    """
    store_path = get_stored_skill(skill_name, version, store_hash, napoln_home)
    if store_path is not None:
        return store_path

    store_path, _ = resolve_and_store(
        source,
        skill_name,
        napoln_home,
        version_constraint=version,
        base=base,
        restore_hash=store_hash,
    )
    return store_path

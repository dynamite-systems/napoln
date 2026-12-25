"""Checks for untrusted values before they become parts of file paths.

Skill names, versions, git refs, store hashes, and placement paths can come
from a skill repository or a committed project manifest. Each one is checked
against a small set of allowed characters before napoln joins it onto a path,
and joined paths are checked to stay inside their root after resolving.
"""

from __future__ import annotations

import re
from pathlib import Path

from napoln.errors import UnsafePathError

MAX_NAME_LENGTH = 255
MAX_VERSION_LENGTH = 200

_FIRST = "A-Za-z0-9_"
_SEGMENT = rf"[{_FIRST}][A-Za-z0-9._+-]*"
_COMPONENT_RE = re.compile(_SEGMENT)
_INSTALL_ID_RE = re.compile(rf"{_SEGMENT}(?::{_SEGMENT})?")
_REF_RE = re.compile(rf"{_SEGMENT}(?:/{_SEGMENT})*")
_HASH_RE = re.compile(r"[0-9a-f]{7,64}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SEPARATOR_RE = re.compile(r"[/\\]")
_FIRST_RE = re.compile(rf"[{_FIRST}]")

_ALLOWED = "letters, digits, '.', '_', '+' and '-', starting with a letter, digit or '_'"


def _reason(value: str, allow_slash: bool, max_length: int) -> str:
    """Describe why a value failed its check, in the order a reader would look."""
    if not value:
        return "it is empty"
    if _CONTROL_RE.search(value):
        return "it contains a NUL or other control character"
    if value.startswith(("/", "\\")):
        return "it is an absolute path"
    parts = _SEPARATOR_RE.split(value)
    if any(part in (".", "..") for part in parts):
        return "it contains a '.' or '..' path segment"
    if "\\" in value or (not allow_slash and "/" in value):
        return "it contains a path separator"
    if "" in parts:
        return "it contains an empty path segment"
    if len(value) > max_length:
        return f"it is longer than {max_length} characters"
    if any(not _FIRST_RE.match(part) for part in parts if part):
        return "it must start with a letter, digit or '_'"
    return "it contains a character that is not allowed"


def _check(
    value: str,
    pattern: re.Pattern[str],
    what: str,
    *,
    allow_slash: bool = False,
    max_length: int = MAX_NAME_LENGTH,
    allowed: str = _ALLOWED,
) -> str:
    if len(value) <= max_length and pattern.fullmatch(value):
        return value
    raise UnsafePathError(
        f"Invalid {what} {value!r}",
        cause=_reason(value, allow_slash, max_length),
        fix=f"A {what} may only contain {allowed}.",
    )


def check_component(value: str, what: str, max_length: int = MAX_NAME_LENGTH) -> str:
    """Return value if it is safe to use as a single path component.

    Raises:
        UnsafePathError: If value is empty, contains a path separator, a '.' or
            '..' segment, a control character, or any character outside the
            allowed set.
    """
    return _check(value, _COMPONENT_RE, what, max_length=max_length)


def check_install_id(value: str, what: str = "skill name") -> str:
    """Return value if it is a safe install id: a name, or `<namespace>:<name>`.

    Raises:
        UnsafePathError: If either part is not a safe path component.
    """
    return _check(
        value,
        _INSTALL_ID_RE,
        what,
        allowed=f"{_ALLOWED}, with one optional ':' after a namespace",
    )


def check_ref(value: str, what: str = "git ref") -> str:
    """Return value if it is a safe git ref or version.

    Branch names may contain '/', so a ref is one or more safe components
    joined by '/'. It can never be absolute or contain a '..' segment.

    Raises:
        UnsafePathError: If any segment is not a safe path component.
    """
    return _check(
        value,
        _REF_RE,
        what,
        allow_slash=True,
        max_length=MAX_VERSION_LENGTH,
        allowed=f"{_ALLOWED}, with '/' between parts",
    )


def check_hash(value: str, what: str = "store hash") -> str:
    """Return value if it is a lowercase hex content hash.

    Raises:
        UnsafePathError: If value is not 7 to 64 lowercase hex digits.
    """
    if _HASH_RE.fullmatch(value):
        return value
    raise UnsafePathError(
        f"Invalid {what} {value!r}",
        cause="it is not a lowercase hex hash",
        fix=f"A {what} may only contain 7 to 64 lowercase hex digits.",
    )


def _resolve(path: Path, what: str) -> Path:
    if _CONTROL_RE.search(str(path)):
        raise UnsafePathError(
            f"Invalid {what} {str(path)!r}",
            cause="it contains a NUL or other control character",
        )
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError) as e:
        raise UnsafePathError(f"Cannot resolve {what} {str(path)!r}", cause=str(e)) from e


def ensure_within(root: Path, path: Path, what: str, *, allow_root: bool = False) -> Path:
    """Return path if, after resolving symlinks and '..', it is inside root.

    Raises:
        UnsafePathError: If path resolves to root itself (unless allow_root)
            or to anywhere outside root.
    """
    resolved_root = _resolve(root, "root directory")
    resolved = _resolve(path, what)
    if resolved == resolved_root and allow_root:
        return path
    if resolved == resolved_root or not resolved.is_relative_to(resolved_root):
        raise UnsafePathError(
            f"Invalid {what} {str(path)!r}",
            cause=f"it resolves outside {root}",
        )
    return path


def check_child_path(
    path: Path, roots: list[Path], name: str, what: str, fix: str = "", follow: bool = True
) -> Path:
    """Return path if it is `<root>/<name>` for one of roots.

    The parent must resolve to one of roots, and if path is a symlink it must
    resolve inside that same root. With follow=False, the last check is
    skipped; use it only when path itself is moved and never read through.

    Raises:
        UnsafePathError: If the last component is not name, the parent does not
            resolve to one of roots, or path resolves outside its root.
    """
    if path.name != name or ".." in path.parts:
        raise UnsafePathError(
            f"Invalid {what} {str(path)!r}",
            cause=f"it must be a directory named {name!r} directly inside a skills directory",
            fix=fix,
        )
    parent = _resolve(path.parent, what)
    if parent not in {_resolve(root, "skills directory") for root in roots}:
        raise UnsafePathError(
            f"Invalid {what} {str(path)!r}",
            cause="it is not inside a known agent skills directory for this scope",
            fix=fix,
        )
    if not follow:
        return path
    resolved = _resolve(path, what)
    if resolved == parent or not resolved.is_relative_to(parent):
        raise UnsafePathError(
            f"Invalid {what} {str(path)!r}",
            cause=f"it is a symlink that resolves outside {path.parent}",
            fix=fix,
        )
    return path


def relative_to_root(path: Path, root: Path) -> Path | None:
    """Return path relative to root, or None if path is not under root.

    The leading part of path may name root through a symlink, such as /tmp
    for /private/tmp on macOS. The rest of path is kept as written.
    """
    if path.is_relative_to(root):
        return path.relative_to(root)
    try:
        resolved_root = root.resolve()
        for ancestor in [path, *path.parents]:
            if ancestor.resolve() == resolved_root:
                return path.relative_to(ancestor)
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def find_outside(root: Path, top: Path, what: str = "local source") -> Path | None:
    """Return top, or the first path under it, that resolves outside root.

    Symlinks are followed, because copying a directory follows them. Each
    resolved directory is visited once, so symlink cycles end. A path that
    does not exist is resolved as far as it can be.

    Returns:
        None if top and everything reachable under it resolves inside root.

    Raises:
        UnsafePathError: If a path cannot be resolved, such as a symlink that
            points to itself, or a directory cannot be read.
    """
    resolved_root = _resolve(root, "root directory")
    seen: set[Path] = set()
    pending = [top]
    while pending:
        path = pending.pop()
        resolved = _resolve(path, what)
        try:
            path.resolve(strict=True)
        except FileNotFoundError:
            pass
        except (OSError, RuntimeError) as e:
            raise UnsafePathError(f"Cannot resolve {what} {str(path)!r}", cause=str(e)) from e
        if not resolved.is_relative_to(resolved_root):
            return path
        if resolved in seen or not resolved.is_dir():
            continue
        seen.add(resolved)
        try:
            pending.extend(sorted(path.iterdir(), reverse=True))
        except OSError as e:
            raise UnsafePathError(f"Cannot read {what} {str(path)!r}", cause=str(e)) from e
    return None


def check_tree(root: Path, top: Path, what: str = "skill directory") -> Path:
    """Return top if it, and every symlink under it, resolves inside root.

    Files outside root can then never be read, hashed, or copied as part of
    top. Symlinked directories under top are rejected: hashing does not
    follow them but copying does, so the stored hash would not match.

    Raises:
        UnsafePathError: If top or any symlink under it resolves outside root,
            or a directory under top is a symlink.
    """
    pending = [ensure_within(root, top, what, allow_root=True)]
    while pending:
        directory = pending.pop()
        for entry in directory.iterdir():
            if entry.is_symlink():
                ensure_within(root, entry, f"symlink in {what}", allow_root=True)
                if entry.is_dir():
                    raise UnsafePathError(
                        f"Invalid symlink in {what} {str(entry)!r}",
                        cause="symlinked directories inside a skill are not supported",
                    )
            elif entry.is_dir():
                pending.append(entry)
    return top

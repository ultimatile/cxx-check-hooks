# Ported from tcapi-backend-cytnx: die, run and run_checked from
# scripts/system_includes.py, and env_without_git_locals, the git helpers, the
# untracked-file listing, find_executable and the editor and Finder file
# patterns from scripts/iwyu-check.py, at
# https://github.com/r-ccs-cms/tcapi-backend-cytnx/tree/ca92a33350e408ec4118183818de9fb49949f1e3/scripts
# Copyright 2025 ultimatile. Licensed under the Apache License, Version 2.0.
# Changes from upstream: every command takes its working directory explicitly
# instead of defaulting to the script's repository, and run can also return
# the output as bytes and keep stderr out of it; git keeps stderr out of what
# it returns, where upstream merges it; the untracked-file listing finds the
# submodule holding a directory itself and lists the lines git prints on
# stderr as entries of their own; run_checked also stops, naming the command,
# when the command cannot be started; project_root, submodule_dir, is_tracked
# and the filter that takes git's repository variables out of an environment
# are new; find_executable returns None for its caller to report instead of
# stopping; refresh_database replaces the removal of the compile database
# before configuring with a check that the configure rewrote it.
"""Helpers shared by the include-what-you-use and clang-tidy baseline hooks."""

from __future__ import annotations

import errno
import fnmatch
import os
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NoReturn

# Files an editor or Finder leaves beside the ones a project tracks. No build
# reads them, so the untracked-file checks and the NOLINT scan skip them.
EDITOR_AND_FINDER_FILES = ("*~", "*.swp", "*.swo", "#*#", ".#*", ".DS_Store")

# The errors with which stat says that a path leads to nothing.
ABSENT = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)

# The variables that tell git which repository, and where in it, to work in,
# some of which git sets for its hooks.
REPOSITORY_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


def die(message: str, *details: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    for line in details:
        print(f"  {line}", file=sys.stderr)
    sys.exit(1)


def run(
    args: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    binary: bool = False,
    stderr: int | None = subprocess.STDOUT,
) -> subprocess.CompletedProcess:
    """args run to completion in cwd, with stderr in stdout unless stderr, as
    subprocess.run takes it, says otherwise. The output, and a stderr piped
    apart, are bytes with binary, and otherwise decoded as file names are, not
    as text, which would turn a carriage return in a file name git prints into
    a newline."""
    result = subprocess.run(
        list(args),
        check=False,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=stderr,
    )
    if not binary:
        result.stdout = os.fsdecode(result.stdout)
        if result.stderr is not None:
            result.stderr = os.fsdecode(result.stderr)
    return result


def run_started(
    args: Sequence[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    binary: bool = False,
    stderr: int | None = subprocess.STDOUT,
    shown: str | None = None,
) -> subprocess.CompletedProcess:
    """run(args), stopping when the command cannot be started; shown is the
    command as the message names it, its first word by default."""
    try:
        return run(args, cwd, env, binary, stderr)
    except OSError as e:
        reason, details = e.strerror, []
        if e.filename is not None and os.fspath(e.filename) != args[0]:
            # The directory to run in, which subprocess names instead.
            reason += f": {e.filename}"
        elif e.errno == errno.ENOENT and shutil.which(args[0]):
            # The system reports a missing interpreter as it does a missing
            # file.
            details.append(
                f"{args[0]} is there, so the interpreter its first line names may be missing"
            )
        die(f"{shown or args[0]} could not be started: {reason}", *details)


def run_checked(
    args: Sequence[str],
    cwd: Path,
    shown: str | None = None,
    ok: tuple[int, ...] = (0,),
    env: dict[str, str] | None = None,
    stderr: int | None = subprocess.STDOUT,
) -> subprocess.CompletedProcess:
    """run(args), stopping with its output when it exits with a code not in
    ok; shown is the command as the message names it, args joined by
    default."""
    if shown is None:
        shown = " ".join(args)
    result = run_started(args, cwd, env, stderr=stderr, shown=shown)
    if result.returncode not in ok:
        die(f"{shown} failed:", *(result.stdout + (result.stderr or "")).splitlines())
    return result


def env_without_git_locals(root: Path) -> dict[str, str]:
    """The environment without the variables `git rev-parse
    --local-env-vars` lists, which belong to the repository at root; git sets
    some of them, such as GIT_INDEX_FILE, for its hooks. A git run in a
    submodule, and the iwyu hook's configure commands, which can run git in
    another repository, get this."""
    local = set(git(root, "rev-parse", "--local-env-vars").split())
    return {k: v for k, v in os.environ.items() if k not in local}


def without_repository(environ: Mapping[str, str]) -> dict[str, str]:
    """environ without the variables that name a repository, for a command
    that can run git in another one. Git settings passed by the environment,
    as `git -c` does, stay."""
    return {k: v for k, v in environ.items() if k not in REPOSITORY_VARIABLES}


def git(root: Path, *args: str, cwd: Path | None = None) -> str:
    """What git args, run in cwd (default: root), where root is the project's
    repository, prints on stdout; a run in another directory gets an
    environment without the project's git variables. Its stderr goes to this
    process's, so that a warning is not read as a file name."""
    return _git(root, args, cwd, None).stdout


def _git(
    root: Path, args: Sequence[str], cwd: Path | None, stderr: int | None
) -> subprocess.CompletedProcess:
    where = root if cwd is None else cwd
    env = env_without_git_locals(root) if where != root else None
    return run_checked(["git", *args], where, env=env, stderr=stderr)


def git_paths(
    root: Path, command: str, *args: str, cwd: Path | None = None
) -> list[str]:
    return [p for p in git(root, command, "-z", *args, cwd=cwd).split("\0") if p]


def project_root() -> Path:
    """The git top level of the working directory, or the working directory
    itself when git names none or is not on PATH."""
    cwd = Path.cwd()
    if find_executable("git") is None:
        return cwd
    result = run_started(
        ["git", "rev-parse", "--show-toplevel"], cwd, stderr=subprocess.DEVNULL
    )
    # git ends the path with one newline; whitespace before it is the path's.
    top = result.stdout.removesuffix("\n")
    return Path(top) if result.returncode == 0 and top else cwd


def is_editor_file(path: str) -> bool:
    name = os.path.basename(path)
    return any(fnmatch.fnmatchcase(name, pat) for pat in EDITOR_AND_FINDER_FILES)


def gitlinks(root: Path, cwd: Path | None = None) -> list[str]:
    """The paths the index of the repository of cwd (default: root) records as
    submodules (mode 160000), relative to cwd."""
    links = []
    for entry in git_paths(root, "ls-files", "-s", cwd=cwd):
        meta, _, path = entry.partition("\t")
        if meta.split(" ", 1)[0] == "160000":
            links.append(path)
    return links


def containing_submodule(root: Path, path: str) -> str | None:
    """The submodule of root whose directory holds path, both relative to
    root, or None."""
    for link in gitlinks(root):
        if path == link or path.startswith(link + "/"):
            return link
    return None


def split_submodule(root: Path, path: str) -> tuple[str | None, str]:
    """The submodule of root whose directory holds path, or None, and path as
    git, run in that submodule or else in root, is given it."""
    sub = containing_submodule(root, path)
    return sub, path if sub is None else os.path.relpath(path, sub)


def submodule_dir(root: Path, sub: str | None) -> Path | None:
    """The working directory of a git run in sub, a submodule of root, as git
    and git_paths take it: None, for root, when sub is None."""
    return None if sub is None else root / sub


def is_tracked(root: Path, path: str) -> bool:
    """Whether git tracks path, relative to root, in the project or in the
    submodule that holds it. The names are compared whole, as a pathspec
    would also select others. On macOS git lists a name that is decomposed on
    disk in its composed form, so they are compared composed there."""
    sub, inner = split_submodule(root, path)

    def form(name: str) -> str:
        if sys.platform != "darwin":
            return name
        return unicodedata.normalize("NFC", name)

    listed = git_paths(root, "ls-files", cwd=submodule_dir(root, sub))
    return form(inner) in map(form, listed)


def untracked(root: Path, directory: str) -> list[str]:
    """Files under directory, relative to root, that git does not track,
    ignored ones included, editor and Finder files aside. A directory inside
    a submodule is listed by a git run in that submodule. The lines git prints
    on stderr, as for a directory it cannot read, come first: the files listed
    are then not known to be all."""
    sub, inner = split_submodule(root, directory)
    result = _git(
        root,
        ["ls-files", "-z", "--others", "--", inner],
        submodule_dir(root, sub),
        subprocess.PIPE,
    )
    prefix = "" if sub is None else f"{sub}/"
    found = [prefix + p for p in result.stdout.split("\0") if p]
    return [line for line in result.stderr.split("\n") if line] + [
        p for p in found if not is_editor_file(p)
    ]


def find_executable(name: str) -> str | None:
    """The absolute path of name, a path or a command on PATH, or None. The
    tools run in other directories, where a relative path means something
    else."""
    found = shutil.which(name)
    return os.path.abspath(found) if found else None


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return st.st_ino, st.st_mtime_ns


def refresh_database(
    database: Path,
    commands: Sequence[Sequence[str]],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> None:
    """Runs the configure commands in cwd and stops unless they wrote
    database afresh: afterwards it must be a regular file, or a symbolic link
    to one, whose inode or modification time differs from before. CMake rewrites the database on
    every configure that exports it, even with unchanged content, and leaves
    it untouched on one that does not, so a stale database is not read as
    current. The function itself removes and renames no file."""
    before = _identity(database)
    for command in commands:
        run_checked(command, cwd, shown=" ".join(command), env=env)
    shown = " && ".join(" ".join(c) for c in commands)
    if not database.is_file():
        die(
            f"{database} was not written",
            f"the configure ({shown}) must write the compile database of {database.parent}",
        )
    if before is not None and _identity(database) == before:
        die(
            f"{database} was not rewritten by the configure, so it may be stale",
            f"the configure ({shown}) must export the compile commands, as with -DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        )

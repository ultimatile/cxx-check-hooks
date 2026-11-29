# Ported from tcapi-backend-cytnx: die, run and run_checked from
# scripts/system_includes.py, and env_without_git_locals, the git helpers, the
# untracked-file listing, find_executable and the editor and Finder file
# patterns from scripts/iwyu-check.py, at
# https://github.com/r-ccs-cms/tcapi-backend-cytnx/tree/ca92a33350e408ec4118183818de9fb49949f1e3/scripts
# Copyright 2025 ultimatile. Licensed under the Apache License, Version 2.0.
# Changes from upstream: every command takes its working directory explicitly
# instead of defaulting to the script's repository, and run can also return
# the output as bytes and keep stderr out of it; git keeps stderr out of what
# it returns, where upstream merges it; the untracked-file listing finds the submodule holding a directory itself; run_checked also stops, naming the command, when the
# command cannot be started; find_executable returns None for its caller to
# report instead of stopping; refresh_database replaces the removal of the
# compile database before configuring with a check that the configure
# rewrote it.
"""Helpers shared by the include-what-you-use and clang-tidy baseline hooks."""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

# Files an editor or Finder leaves beside the ones a project tracks. No build
# reads them, so the untracked-file checks and the NOLINT scan skip them.
EDITOR_AND_FINDER_FILES = ("*~", "*.swp", "*.swo", "#*#", ".#*", ".DS_Store")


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
    subprocess.run takes it, says otherwise. The output is bytes with binary,
    and otherwise decoded as file names are, not as text, which would turn a
    carriage return in a file name git prints into a newline."""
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
    return result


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
    try:
        result = run(args, cwd, env, stderr=stderr)
    except OSError as e:
        die(f"{shown} could not run: {e}")
    if result.returncode not in ok:
        die(f"{shown} failed:", *result.stdout.splitlines())
    return result


def env_without_git_locals(root: Path) -> dict[str, str]:
    """The environment without the variables `git rev-parse
    --local-env-vars` lists, which belong to the repository at root; git sets
    some of them, such as GIT_INDEX_FILE, for its hooks. A git run for
    another repository, as in a submodule or by a CMake download, must not
    inherit them."""
    local = set(git(root, "rev-parse", "--local-env-vars").split())
    return {k: v for k, v in os.environ.items() if k not in local}


def git(root: Path, *args: str, cwd: Path | None = None) -> str:
    """What git args, run in cwd (default: root), where root is the project's
    repository, prints on stdout; a run in another directory gets an
    environment without the project's git variables. Its stderr goes to this
    process's, so that a warning is not read as a file name."""
    where = root if cwd is None else cwd
    env = env_without_git_locals(root) if where != root else None
    return run_checked(["git", *args], where, env=env, stderr=None).stdout


def git_paths(
    root: Path, command: str, *args: str, cwd: Path | None = None
) -> list[str]:
    return [p for p in git(root, command, "-z", *args, cwd=cwd).split("\0") if p]


def project_root() -> Path:
    """The git top level of the working directory, or the working directory
    itself when git names none."""
    cwd = Path.cwd()
    result = run(
        ["git", "rev-parse", "--show-toplevel"], cwd, stderr=subprocess.DEVNULL
    )
    if result.returncode == 0 and result.stdout.strip():
        return Path(result.stdout.strip())
    return cwd


def is_editor_file(path: str) -> bool:
    name = os.path.basename(path)
    return any(fnmatch.fnmatchcase(name, pat) for pat in EDITOR_AND_FINDER_FILES)


def gitlinks(root: Path) -> list[str]:
    """The paths the index records as submodules (mode 160000)."""
    links = []
    for entry in git_paths(root, "ls-files", "-s"):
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


def untracked(root: Path, directory: str) -> list[str]:
    """Files under directory, relative to root, that git does not track,
    ignored ones included, editor and Finder files aside. A directory inside
    a submodule is listed by a git run in that submodule."""
    sub = containing_submodule(root, directory)
    if sub is None:
        found = git_paths(root, "ls-files", "--others", "--", directory)
    else:
        inner = os.path.relpath(directory, sub)
        found = [
            f"{sub}/{p}"
            for p in git_paths(
                root, "ls-files", "--others", "--", inner, cwd=root / sub
            )
        ]
    return [p for p in found if not is_editor_file(p)]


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

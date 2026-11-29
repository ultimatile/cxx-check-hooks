# Ported from tcapi-backend-cytnx, scripts/system_includes.py at
# https://github.com/r-ccs-cms/tcapi-backend-cytnx/blob/ca92a33350e408ec4118183818de9fb49949f1e3/scripts/system_includes.py
# Copyright 2025 ultimatile. Licensed under the Apache License, Version 2.0.
# Changes from upstream: a module, not a script; the sources are those under
# configured directories with configured suffixes, not those under source/;
# die and run_checked come from common; tool_flags returns what the script's main
# printed.
"""Find the system include directories a build's compiler searches, for a
clang-based tool that reads the build's compile commands.

Every selected source in a compile database must compile with one compiler,
in one directory, with one set of options once the source itself, -c, -o
with its output, and the warning options (-W..., but for -Wp, -Wl and -Wa)
are left out. The compiler is asked for its include search list under those
options, and the result is the options that make a clang-based tool search
the same system directories: -nostdinc++ -nostdlibinc, then each directory
as -isystem, -idirafter or -iframework. A tool built apart from the system,
such as the clang-tidy wheel from PyPI or include-what-you-use from nixpkgs,
does not otherwise find the standard library the build uses on macOS. The
compiler's builtin-header directory stays the tool's own, and the
directories the options name with -I, -F, -iquote, -idirafter and
-iframework are left out; tool_flags, for a tool that runs the compile
commands itself, leaves out their -isystem directories too, which that tool
reads from the commands.
"""

import json
import os
import shlex
from collections.abc import Iterable, Sequence
from pathlib import Path

from .common import die, run_checked

# Options that name an include directory as their next argument, and the two
# whose joined form, as in -I/path, is read too, the form CMake writes them in.
# Matching only these keeps an option such as -iframeworkwithsysroot from being
# read as -iframework.
INCLUDE_DIR_OPTIONS = ("-I", "-isystem", "-iquote", "-idirafter", "-iframework", "-F")
JOINED_INCLUDE_DIR_OPTIONS = ("-I", "-F")


def resolve(directory: str, path: str) -> str:
    """path, read from directory as a compile command reads it, made canonical."""
    return os.path.realpath(os.path.join(directory, path))


def _dropped(arg: str, directory: str, source: str) -> bool:
    """Whether a compile option is left out: the source itself, -c, and the
    warning options, which -w replaces (-Wp, -Wl and -Wa pass options on)."""
    if arg == "-c" or resolve(directory, arg) == source:
        return True
    return arg.startswith("-W") and not arg.startswith(("-Wp,", "-Wl,", "-Wa,"))


def selected(
    name: str,
    file: str,
    root: Path,
    source_dirs: Iterable[str],
    suffixes: Sequence[str],
) -> bool:
    """Whether name, a database entry's file as it is spelled there, ends with
    one of suffixes, and file, its canonical path, lies under one of
    source_dirs of root."""
    if not name.endswith(tuple(suffixes)):
        return False
    return any(
        file.startswith(os.path.realpath(Path(root) / d) + os.sep) for d in source_dirs
    )


def compile_options(
    database: Path, root: Path, source_dirs: Sequence[str], suffixes: Sequence[str]
) -> tuple[str, str, tuple[str, ...]]:
    """The compiler of the selected sources in database, the directory they
    compile in, and the options they all compile with."""
    where = ", ".join(str(Path(root) / d) for d in source_dirs)
    # One (source, options) pair per entry, so that a source compiled twice
    # with different options shows as different.
    options = []
    for entry in json.loads(Path(database).read_text()):
        directory = entry["directory"]
        file = resolve(directory, entry["file"])
        if not selected(entry["file"], file, root, source_dirs, suffixes):
            continue
        args = (
            entry["arguments"]
            if "arguments" in entry
            else shlex.split(entry["command"])
        )
        kept = []
        rest = iter(args[1:])
        for arg in rest:
            if arg == "-o":
                next(rest, None)
            elif not _dropped(arg, directory, file):
                kept.append(arg)
        options.append((os.path.relpath(file, root), (args[0], directory, tuple(kept))))
    if not options:
        die(
            f"{database} lists no source under {where} with a suffix of {', '.join(suffixes)}",
            "the configure is expected to export the compile commands of those sources",
        )
    distinct = {value for _, value in options}
    if len(distinct) > 1:
        details = []
        for value in distinct:
            sources = sorted({s for s, v in options if v == value})
            details.append(
                f"{', '.join(sources)}: {value[0]} {' '.join(value[2])} (in {value[1]})"
            )
        die(
            "the selected sources compile with different options, so no one set fits them all:",
            *details,
        )
    return distinct.pop()


def named_dirs(
    options: Sequence[str],
    directory: str,
    separate: Sequence[str] = INCLUDE_DIR_OPTIONS,
    joined: Sequence[str] = JOINED_INCLUDE_DIR_OPTIONS,
) -> set[str]:
    """The directories the options themselves name for the include search:
    the argument after an option in separate, and the rest of an argument
    that starts with an option in joined, as -I/path does, an argument equal
    to an option in separate excepted."""
    dirs = set()
    rest = iter(options)
    for arg in rest:
        if arg in separate:
            value = next(rest, "")
        else:
            value = next((arg[len(f) :] for f in joined if arg.startswith(f)), "")
        if value:
            dirs.add(resolve(directory, value))
    return dirs


def without_isystem(options: Sequence[str]) -> list[str]:
    """The options without their -isystem directories, which system_includes
    gives again in the order the build's compiler searches them."""
    kept = []
    rest = iter(options)
    for arg in rest:
        if arg == "-isystem":
            next(rest, None)
        else:
            kept.append(arg)
    return kept


def system_includes(compiler: str, directory: str, options: Sequence[str]) -> list[str]:
    """Options that, after without_isystem(options), make a clang-based tool
    search the system include directories the build's compiler searches for
    these options, those other than framework directories in the same order.
    The -isystem directories of the options are among them, since the compiler
    can search one of its own, such as /usr/local/include, before those. The
    builtin headers stay the tool's own; framework directories go to
    -iframework, which the tool's clang searches before its builtin headers,
    where the build's compiler searches them after the system directories."""
    builtin = run_checked(
        [compiler, "-print-file-name=include"], Path(directory)
    ).stdout.strip()
    builtin = resolve(directory, builtin) if builtin else ""
    output = run_checked(
        [compiler, *options, "-x", "c++", "-E", "-v", os.devnull], Path(directory)
    ).stdout.splitlines()
    try:
        start = output.index("#include <...> search starts here:") + 1
        end = output.index("End of search list.", start)
    except ValueError:
        die(f"{compiler} -E -v reported no include search list")
    named = named_dirs(without_isystem(options), directory)
    flags = ["-nostdinc++", "-nostdlibinc"]
    after_builtin = False
    for line in output[start:end]:
        entry = line.strip()
        framework = entry.endswith(" (framework directory)")
        path = entry[: -len(" (framework directory)")] if framework else entry
        real = resolve(directory, path)
        if real == builtin:
            after_builtin = True
        elif real not in named:
            if framework:
                flags += ["-iframework", path]
            else:
                flags += ["-idirafter" if after_builtin else "-isystem", path]
    if not after_builtin:
        die(
            f"{compiler} -E -v did not list its builtin headers' directory, {builtin or '(none)'},",
            "so the tool cannot be given the directories around it in the same order",
        )
    return flags


def tool_flags(
    database: Path, root: Path, source_dirs: Sequence[str], suffixes: Sequence[str]
) -> list[str]:
    """The flags for a tool that runs the compile commands itself, such as
    clang-tidy: system_includes without the `-isystem <dir>` directories the
    compile commands already pass."""
    compiler, directory, options = compile_options(
        database, root, source_dirs, suffixes
    )
    flags = system_includes(compiler, directory, options)
    passed = named_dirs(options, directory, ("-isystem",), ())
    out = flags[:2]
    pairs = iter(flags[2:])
    for option in pairs:
        path = next(pairs)
        if resolve(directory, path) not in passed:
            out += [option, path]
    return out

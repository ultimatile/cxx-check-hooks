"""Check a project's headers with include-what-you-use (IWYU).

Usage: cxx-check-iwyu [--config FILE]

Runs IWYU on every file git tracks under the configured `headers`
directories that the working tree holds, each as its own main file, and
exits nonzero when IWYU asks any of them to add or remove an include, cannot
parse one, or reports an error on a mapping it is given. The configuration is
the [iwyu] table of .cxx-check-hooks.toml at the project's git top level, or
the file --config names.

The compile options come from a build the configure commands write, on
every run. The selected sources must all compile with one set of options,
which the headers are analyzed with. IWYU is also given the system include
directories the build's compiler reports for those options, so that it reads
the standard library the build uses rather than one of its own.

IWYU reads the working tree, which pre-commit has reduced to what is staged,
except for files git does not track and for submodules. So the check first
stops when a file under an `untracked` directory is not tracked, editor and
Finder files (*~, *.swp, *.swo, #*#, .#*, .DS_Store) aside, when git warns
while listing one, as of a directory it cannot read, when a
configured submodule is checked out at a commit other than the one the index
records or has edited files, when a sparse checkout leaves out a header, when
git does not track a mapping file of `mapping-files` or, where there is a
header to check, one it refers to.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import (
    die,
    env_without_git_locals,
    find_executable,
    git,
    git_paths,
    project_root,
    refresh_database,
    run,
    run_checked,
    run_started,
    same_file,
    split_submodule,
    submodule_dir,
    untracked,
)
from .config import (
    IwyuConfig,
    MapHeaders,
    check_iwyu_paths,
    check_mapping_file,
    load_iwyu,
)
from .system_includes import compile_options, system_includes, without_isystem


def check_tree(config: IwyuConfig, root: Path) -> None:
    for sub in config.submodules:
        # The working tree against the index: a staged change of the pin
        # passes, while a checkout at another commit and an edited file
        # differ. Untracked files in the submodule are checked below, under
        # the `untracked` directories.
        spec = ["--ignore-submodules=untracked", "--", sub]
        # --quiet exits with 1 for a difference; any other nonzero code is a failure.
        if run_checked(["git", "diff", "--quiet", *spec], root, ok=(0, 1)).returncode:
            die(
                f"{sub} differs from the commit the index records:",
                *git(root, "diff", "--submodule=short", *spec).splitlines(),
            )
    for directory in config.untracked:
        files = untracked(root, directory)
        if files:
            die(
                f"files under {directory}/ are not tracked, and IWYU would read them:",
                *files,
                "add them or move them out of the tree first",
            )
    # -t tags with S each file a sparse checkout leaves out of the working tree.
    excluded = [
        t[2:]
        for t in git_paths(root, "ls-files", "-t", "--", *config.headers)
        if t.startswith("S ")
    ]
    if excluded:
        die("the sparse checkout leaves out headers IWYU cannot read:", *excluded)


def checked_compile_options(config: IwyuConfig, root: Path, database: Path):
    """The compiler of the selected sources, the directory they compile in,
    and the options they all compile with, which must name a standard."""
    compiler, directory, kept = compile_options(
        database, root, config.sources, config.source_suffixes
    )
    if not any(arg.startswith("-std=") for arg in kept):
        die(
            f"the sources under {', '.join(config.sources)} in {database} compile with no -std option,",
            f"so IWYU would parse the headers with its own default standard rather than {compiler}'s;",
            "CMake leaves it out when the compiler's default meets the requirement, so make the",
            "build pass one, or configure with a compiler whose default does not meet it",
        )
    return compiler, directory, kept


def iwyu_version(iwyu: str) -> str:
    words = run_started([iwyu, "--version"], Path.cwd()).stdout.split()
    return words[1] if len(words) > 1 else "unknown"


def mapped_headers(
    config: IwyuConfig, root: Path
) -> list[tuple[MapHeaders, list[str]]]:
    """Each map-headers table with the paths under its dir of the tracked
    files there that have its suffix, the file `to` names itself excepted. A
    table whose dir holds that file alone is left out; one whose dir holds
    none stops the hook. A dir inside a submodule is listed by a git run in
    that submodule."""
    mapped = []
    for m in config.map_headers:
        sub, under = split_submodule(root, m.dir)
        listed = git_paths(root, "ls-files", "--", under, cwd=submodule_dir(root, sub))
        paths = [os.path.relpath(p, under) for p in listed]
        headers = [p for p in paths if p.endswith(m.suffix)]
        if not headers:
            die(
                f"the map-headers dir {m.dir} lists no tracked header ending in {m.suffix}",
                "check the entry, and that a submodule holding it is checked out",
            )
        own = m.to.strip('<>"')
        others = [h for h in headers if h != own]
        if others:
            mapped.append((m, others))
    return mapped


def mapping_entries(
    mapped: Sequence[tuple[MapHeaders, Sequence[str]]],
    root: Path,
    searched: Sequence[tuple[str, bool]],
) -> list[dict[str, list[str]]]:
    """The mapping of each header of mapped to the `to` of its table, for each
    name IWYU gives the header where it finds it by dir itself, not by a
    directory above or below: <its path under dir> where it searches dir as a
    system directory, "its path under dir" where it searches it as another one,
    and both where it does both, as it can through two spellings of dir.
    searched is what search_dirs returns; a dir it does not hold is taken as no
    system directory. A name IWYU does not give is left out, since it aborts
    where its own mappings call that one public, as they do <vector>."""
    entries = []
    for m, headers in mapped:
        kinds = {system for d, system in searched if same_file(root / m.dir, d)}
        for header in headers:
            for system in sorted(kinds) or [False]:
                name = f"<{header}>" if system else f'"{header}"'
                entries.append({"include": [name, "private", m.to, "public"]})
    return entries


def listing_output(command: Sequence[str], directory: Path) -> str:
    """What command prints, a run of IWYU with --verbose=6, which says which
    directories it searches and which mapping files it reads. PWD is kept from
    it: where it names the directory, IWYU would name the files by its
    spelling, which can be another than the disk's."""
    env = {k: v for k, v in os.environ.items() if k != "PWD"}
    return run(command, directory, env).stdout


def mapping_files_read(output: str) -> list[str]:
    """The mapping files the run that printed output read, each once."""
    found = re.findall(r"^Adding mappings from file '(.*)'\.$", output, re.MULTILINE)
    return list(dict.fromkeys(found))


def search_dirs(output: str) -> list[tuple[str, bool]]:
    """The directories the run that printed output searched, each with whether
    it searched it as a system one."""
    found = re.findall(r"^Search path: (.*) \((system|user)\)$", output, re.MULTILINE)
    if not found:
        die(
            "include-what-you-use did not say which directories it searches,"
            " which decides how it names the headers of `map-headers`; it printed:",
            *output.splitlines(),
        )
    return [(path, kind == "system") for path, kind in found]


# How the line begins that IWYU prints for a mapping file it cannot open, and for
# one whose content it cannot use, which names the file, line and column, or
# <unknown>:0. It then goes on, and its exit status is that of the header.
MAPPING_ERROR = re.compile(r"Cannot open mapping file '|.+:[0-9]+: error: ")


def mapping_errors(output: str) -> list[str]:
    """The lines of the output of an IWYU run that exits 0 which report an
    error on a mapping, printable where they hold bytes that are not text."""
    return [
        line.encode(errors="backslashreplace").decode()
        for line in output.split("\n")
        if MAPPING_ERROR.match(line)
    ]


def report(output: str) -> str:
    """IWYU's output without the full include-list, which repeats what is kept."""
    lines = []
    skip = False
    for line in output.splitlines():
        if line.startswith("The full include-list for "):
            skip = True
        elif line == "---":
            skip = False
        elif not skip:
            lines.append(line)
    return "\n".join(lines).strip()


def _parse(argv: list[str]) -> str | None:
    config = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            print(__doc__.strip())
            sys.exit(0)
        if arg == "--config":
            if i + 1 >= len(argv) or not argv[i + 1]:
                die("--config needs a path")
            config = argv[i + 1]
            i += 2
            continue
        die(f"unexpected argument {arg}", "run with --help for usage")
    return config


def main(argv: list[str] | None = None) -> int:
    config_path = _parse(sys.argv[1:] if argv is None else argv)
    root = project_root()
    config = load_iwyu(root, config_path)
    if not config.headers:
        print("include-what-you-use: no headers configured")
        return 0
    check_iwyu_paths(config, root)
    check_tree(config, root)
    iwyu = find_executable("include-what-you-use")
    if iwyu is None:
        die("include-what-you-use not found on PATH")
    mapped = mapped_headers(config, root)
    database = root / config.build_dir / "compile_commands.json"
    refresh_database(database, config.configure, root, env_without_git_locals(root))
    compiler, directory, options = checked_compile_options(config, root, database)
    system = system_includes(compiler, directory, options)
    # Run by hand, the check reads the working tree, which lacks a header
    # deleted but not staged; under pre-commit the header is still there. A
    # symbolic link whose target is missing is kept, so that IWYU fails on it.
    headers = [
        h
        for h in git_paths(root, "ls-files", "--", *config.headers)
        if os.path.lexists(root / h)
    ]
    version = iwyu_version(iwyu)
    with tempfile.TemporaryDirectory() as tmp:
        mappings = []
        for f in config.mapping_files:
            mappings += ["-Xiwyu", f"--mapping_file={(root / f).resolve()}"]

        def command(args: Sequence[str], file: Path) -> list[str]:
            # -x c++-header, not c++: under -x c++, clang ignores #pragma once
            # in the main file, so an include cycle would parse it twice.
            return [
                iwyu,
                *without_isystem(options),
                *system,
                "-w",
                "-x",
                "c++-header",
                "-fsyntax-only",
                *mappings,
                *(x for arg in args for x in ("-Xiwyu", arg)),
                str(file),
            ]

        if headers and (mapped or config.mapping_files):
            empty = Path(tmp) / "empty.h"
            empty.write_text("")
            # -n leaves out IWYU's own mappings, a conflict with which would
            # end this run before it has read every file.
            output = listing_output(
                command(["-n", "--verbose=6"], empty), Path(directory)
            )
            for f in mapping_files_read(output):
                check_mapping_file(
                    config, root, f, f"the mapping file {f}, which IWYU reads,"
                )
            if mapped:
                entries = mapping_entries(mapped, root, search_dirs(output))
                mapping = Path(tmp) / "mapping.imp"
                mapping.write_text(json.dumps(entries, indent=1))
                mappings = ["-Xiwyu", f"--mapping_file={mapping}", *mappings]

        def check(header: str):
            args = [*config.iwyu_args, "--error"]
            return header, run(command(args, root / header), Path(directory))

        with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
            results = list(pool.map(check, headers))

    mismatch = (
        f"the headers were checked with include-what-you-use {config.version}, not {version}"
        if config.version is not None and version != config.version
        else None
    )
    failed = [(h, r) for h, r in results if r.returncode != 0]
    for header, result in failed:
        print(f"== {header}\n{report(result.stdout)}")
        if result.returncode < 0:
            print(
                f"signal {-result.returncode} ended IWYU; a mapping can be the cause, as a file that refers"
                " back to itself, or mappings that give one header two visibilities"
            )
        print()
    errors = [
        e for _, r in results if r.returncode == 0 for e in mapping_errors(r.stdout)
    ]
    if not failed and not errors:
        print(f"include-what-you-use: {len(headers)} headers checked")
        if mismatch:
            print(f"warning: {mismatch}")
        return 0
    if errors:
        print(
            "IWYU reports errors on the mappings, and went on without what it could not use:"
        )
        for e in dict.fromkeys(errors):
            print(f"  {e}")
    if failed:
        print(
            f"include-what-you-use {version}: {len(failed)} of {len(headers)} headers failed,"
            f" with the options and standard library of {compiler}"
        )
    if mismatch:
        print(mismatch)
    return 1


if __name__ == "__main__":
    sys.exit(main())

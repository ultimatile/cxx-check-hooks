"""The project's .cxx-check-hooks.toml: one table per hook.

A key the schema does not define, or a value of another type, stops the
hook with a message naming it. Paths are relative to the tree they apply to:
the project root for [iwyu], and for [clang-tidy] the analyzed tree, but for
`baseline`, which is relative to the project; the analyzed tree is the
project unless `--root DIR` names another one.

The entries that name something in the tree, those of `headers`, `sources`,
`untracked`, `submodules`, `mapping-files`, `read`, `template-dirs` and a
`map-headers` `dir`, are read without their `.` components and extra slashes,
and must be spelled as the disk spells them, so far as the directories that
hold them can be listed.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .common import (
    ABSENT,
    containing_submodule,
    die,
    git_paths,
    gitlinks,
    is_tracked,
    split_submodule,
    submodule_dir,
)

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

CONFIG_NAME = ".cxx-check-hooks.toml"
DEFAULT_SOURCE_SUFFIXES = (".cpp", ".cc", ".cxx")


@dataclass(frozen=True)
class MapHeaders:
    dir: str
    suffix: str
    to: str


@dataclass(frozen=True)
class IwyuConfig:
    configure: tuple[tuple[str, ...], ...]
    build_dir: str
    headers: tuple[str, ...]
    sources: tuple[str, ...]
    source_suffixes: tuple[str, ...] = DEFAULT_SOURCE_SUFFIXES
    untracked: tuple[str, ...] = ()
    submodules: tuple[str, ...] = ()
    mapping_files: tuple[str, ...] = ()
    iwyu_args: tuple[str, ...] = ()
    version: str | None = None
    map_headers: tuple[MapHeaders, ...] = ()


@dataclass(frozen=True)
class TidyConfig:
    sources: tuple[str, ...]
    build_dir: str = "build-tidy"
    configure_hint: str | None = None
    source_suffixes: tuple[str, ...] = DEFAULT_SOURCE_SUFFIXES
    read: tuple[str, ...] = ()
    template_dirs: tuple[str, ...] = ()
    baseline: str = ".clang-tidy-baseline"
    # Set by load_tidy: where the file was read from, for messages.
    path: str = field(default="", compare=False)


class _Reader:
    """Reads one table, naming the file and the table in every error."""

    def __init__(self, path: Path, table: str, data: dict[str, Any]):
        self.path, self.table, self.data = path, table, data

    def fail(self, message: str) -> None:
        die(f"{self.path}: [{self.table}] {message}")

    def check_keys(self, allowed: list[str]) -> None:
        for key in self.data:
            if key not in allowed:
                self.fail(f"has unknown key `{key}`; the keys are {', '.join(allowed)}")

    def string(self, key: str, required: bool = False) -> str | None:
        if key not in self.data:
            if required:
                self.fail(f"needs `{key}`, a string")
            return None
        value = self.data[key]
        if not isinstance(value, str):
            self.fail(f"`{key}` must be a string, not {type(value).__name__}")
        return value

    def strings(self, key: str, required: bool = False) -> tuple[str, ...] | None:
        if key not in self.data:
            if required:
                self.fail(f"needs `{key}`, an array of strings")
            return None
        value = self.data[key]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            self.fail(f"`{key}` must be an array of strings")
        return tuple(value)

    def nonempty(self, key: str, default: str) -> str:
        value = self.string(key)
        if value == "":
            self.fail(f"`{key}` must not be empty")
        return default if value is None else value

    def tree_path(self, key: str, entry: str) -> str:
        """entry, which names something in the tree, without `.` components
        and extra slashes. One ending in `/.` is refused rather than read
        without it, since a directory link with `/.` after it is walked as a
        directory and one without it is not."""
        if not entry:
            self.fail(f"`{key}` holds an empty entry")
        if (
            entry.startswith("/")
            or ".." in entry.split("/")
            or entry.rstrip("/").endswith("/.")
        ):
            self.fail(
                f"`{key}` entry {entry} must be relative, hold no `..` and not end in `/.`"
            )
        return str(PurePosixPath(entry))

    def tree_paths(
        self, key: str, required: bool = False, top: bool = True
    ) -> tuple[str, ...] | None:
        """The entries of key, each a tree_path; without top, none may be the
        tree itself."""
        entries = self.strings(key, required)
        if entries is None:
            return None
        out = tuple(self.tree_path(key, e) for e in entries)
        if not top and "." in out:
            self.fail(
                f"`{key}` must not hold `.`, under which the build directory and .git lie; name directories"
            )
        return out

    def commands(self, key: str) -> tuple[tuple[str, ...], ...]:
        if key not in self.data:
            self.fail(f"needs `{key}`, an array of commands, each an array of strings")
        value = self.data[key]
        ok = (
            isinstance(value, list)
            and value
            and all(
                isinstance(c, list) and c and all(isinstance(a, str) for a in c)
                for c in value
            )
        )
        if not ok:
            self.fail(
                f"`{key}` must be a non-empty array of commands, each a non-empty array of strings,"
                ' as in [["cmake", "-B", "build"]]'
            )
        return tuple(tuple(c) for c in value)

    def map_headers(self, key: str) -> tuple[MapHeaders, ...]:
        if key not in self.data:
            return ()
        value = self.data[key]
        if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
            self.fail(f"`{key}` must be an array of tables ([[{self.table}.{key}]])")
        out = []
        for entry in value:
            sub = _Reader(self.path, f"{self.table}.{key}", entry)
            sub.check_keys(["dir", "suffix", "to"])
            m = MapHeaders(
                dir=sub.tree_path("dir", sub.string("dir", required=True)),
                suffix=sub.string("suffix", required=True),
                to=sub.string("to", required=True),
            )
            if not re.fullmatch(r'<[^<>"]+>|"[^<>"]+"', m.to):
                sub.fail(f'`to` is {m.to}; write it as an include, <x> or "x"')
            out.append(m)
        return tuple(out)


def _read_file(root: Path, path: str | None) -> tuple[Path, dict[str, Any]]:
    file = Path(path) if path is not None else root / CONFIG_NAME
    try:
        with open(file, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        if path is None:
            die(
                f"{file} not found",
                "write the hook's configuration there, or name another file with --config",
            )
        die(f"configuration {file} not found")
    except OSError as e:
        die(f"configuration {file} could not be read: {e.strerror}")
    except UnicodeDecodeError as e:
        die(f"configuration {file} is not UTF-8: {e}")
    except tomllib.TOMLDecodeError as e:
        die(f"{file} is not valid TOML: {e}")
    for table in data:
        if table not in ("iwyu", "clang-tidy"):
            die(
                f"{file}: unknown table [{table}]; the tables are [iwyu] and [clang-tidy]"
            )
    return file, data


def _table(file: Path, data: dict[str, Any], table: str) -> _Reader:
    if table not in data:
        die(f"{file} has no [{table}] table")
    if not isinstance(data[table], dict):
        die(f"{file}: `{table}` must be a table")
    return _Reader(file, table, data[table])


def _or_default(value, default):
    return default if value is None else value


def load_iwyu(root: Path, path: str | None = None) -> IwyuConfig:
    file, data = _read_file(root, path)
    r = _table(file, data, "iwyu")
    r.check_keys(
        [
            "configure",
            "build-dir",
            "headers",
            "sources",
            "source-suffixes",
            "untracked",
            "submodules",
            "mapping-files",
            "iwyu-args",
            "version",
            "map-headers",
        ]
    )
    headers = r.tree_paths("headers", required=True)
    untracked = r.tree_paths("untracked")
    return IwyuConfig(
        configure=r.commands("configure"),
        build_dir=r.string("build-dir", required=True),
        headers=headers,
        sources=r.tree_paths("sources", required=True),
        source_suffixes=_or_default(
            r.strings("source-suffixes"), DEFAULT_SOURCE_SUFFIXES
        ),
        untracked=headers if untracked is None else untracked,
        submodules=r.tree_paths("submodules") or (),
        mapping_files=r.tree_paths("mapping-files") or (),
        iwyu_args=r.strings("iwyu-args") or (),
        version=r.string("version"),
        map_headers=r.map_headers("map-headers"),
    )


def load_tidy(root: Path, path: str | None = None) -> TidyConfig:
    file, data = _read_file(root, path)
    r = _table(file, data, "clang-tidy")
    r.check_keys(
        [
            "build-dir",
            "configure-hint",
            "sources",
            "source-suffixes",
            "read",
            "template-dirs",
            "baseline",
        ]
    )
    return TidyConfig(
        sources=r.tree_paths("sources", required=True, top=False),
        build_dir=r.nonempty("build-dir", TidyConfig.build_dir),
        configure_hint=r.string("configure-hint"),
        source_suffixes=_or_default(
            r.strings("source-suffixes"), DEFAULT_SOURCE_SUFFIXES
        ),
        read=r.tree_paths("read", top=False) or (),
        template_dirs=r.tree_paths("template-dirs", top=False) or (),
        baseline=r.nonempty("baseline", TidyConfig.baseline),
        path=str(file),
    )


def _folded(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _must_spell(root: Path, key: str, entry: str) -> None:
    """Stops on a component of entry that its directory holds only in another
    letter case or Unicode form. A directory that cannot be listed is passed
    over, and so is a component the directory does not hold at all."""
    at = root
    for part in PurePosixPath(entry).parts:
        try:
            names = os.listdir(at)
        except OSError:
            names = [part]
        if part not in names:
            others = [n for n in names if _folded(n) == _folded(part)]
            if others:
                die(
                    f"`{key}` entry {entry} spells {part} ({part!a}) otherwise than the disk does",
                    *(f"{at} holds {n} ({n!a})" for n in others),
                )
        at = at / part


def _must_exist(root: Path, key: str, entry: str) -> None:
    _must_spell(root, key, entry)
    if not os.path.lexists(root / entry):
        die(f"`{key}` entry {entry} does not exist under {root}")


def _must_select_tracked(root: Path, key: str, entry: str) -> list[tuple[str, str]]:
    """The index entries under entry, as (mode, path) pairs, which must not
    be empty."""
    found = []
    for line in git_paths(root, "ls-files", "-s", "--", entry):
        meta, _, path = line.partition("\t")
        found.append((meta.split(" ", 1)[0], path))
    if not found:
        die(f"`{key}` entry {entry} holds no file git tracks")
    return found


def _must_list_untracked(root: Path, entry: str) -> None:
    """Stops on an `untracked` entry whose untracked files git, run in the
    repository that holds it (root or one of its submodules), would list only
    in part: one that is, holds or lies in a submodule of that repository."""
    sub, inner = split_submodule(root, entry)
    for link in gitlinks(root, submodule_dir(root, sub)):
        # git run in a submodule that is not checked out lists that submodule
        # itself, from the repository above, as ./
        if link == "./":
            continue
        if (
            inner == "."
            or f"{inner}/".startswith(f"{link}/")
            or link.startswith(f"{inner}/")
        ):
            held = link if sub is None else f"{sub}/{link}"
            die(
                f"`untracked` entry {entry} holds or lies in the submodule {held}, whose untracked files git does not list",
                "name directories that hold no submodule",
            )


def _must_be_listed(config: IwyuConfig, root: Path, path: str, what: str) -> None:
    """Stops, naming what, when path, relative to root, is or lies in a
    submodule of root that `submodules` does not list."""
    sub = containing_submodule(root, path)
    if sub is not None and sub not in config.submodules:
        die(
            f"{what} lies in the submodule {sub}, which `submodules` does not list",
            "list it there, so that the check stops on one at another commit than the index records",
        )


def _links_and_target(path: Path) -> Iterator[tuple[str, bool]]:
    """Each symbolic link the system passes to open path, which exists, then
    what it opens, each in a directory spelled without links, and whether it
    is a link."""
    at = "/"
    parts = list(path.parts)
    while parts:
        # A .. is kept: at holds no link, so dropping it later is safe.
        step = os.path.join(at, parts.pop(0))
        if os.path.islink(step):
            yield step, True
            parts = [*Path(os.readlink(step)).parts, *parts]
        else:
            at = step
    yield at, False


def check_mapping_file(config: IwyuConfig, root: Path, path: str, what: str) -> None:
    """Stops, naming what, unless path, a mapping file relative to root or
    absolute, lies in root, and git tracks it and each symbolic link in root
    that leads to it, in the project or in a submodule `submodules` lists."""
    top = os.path.realpath(root)
    for step, is_link in _links_and_target(Path(top, path)):
        inside = os.path.relpath(step, top)
        if inside.split("/")[0] == "..":
            if is_link:
                continue
            die(f"{what} is {step}, outside the project", "copy it into the project")
        _must_be_listed(config, root, inside, what)
        if not is_tracked(root, inside):
            die(
                f"{what} needs {inside}, which git does not track",
                "the project, or a submodule `submodules` lists, has to track it; a submodule of a submodule cannot",
            )


def check_iwyu_paths(config: IwyuConfig, root: Path) -> None:
    """Every path the `headers`, `sources`, `untracked`, `submodules`,
    `mapping-files` and `map-headers` entries of the [iwyu] table name must
    exist (`build-dir` is the configure's to make), a `mapping-files` entry
    being a file that check_mapping_file accepts and a `map-headers` `dir`
    lying in no submodule that `submodules` does not list; `headers` and
    `submodules` entries must select tracked files, a `submodules` entry being
    a submodule and a `headers` entry holding none; an `untracked` entry must
    be one whose untracked files git lists in full. An empty array is no
    error."""
    links = set(gitlinks(root))
    for entry in config.headers:
        _must_exist(root, "headers", entry)
        for mode, path in _must_select_tracked(root, "headers", entry):
            if mode == "160000":
                die(
                    f"`headers` entry {entry} holds the submodule {path}",
                    "a submodule's headers are listed only inside it; name a directory of tracked headers",
                )
    for key, entries in (
        ("sources", config.sources),
        ("untracked", config.untracked),
    ):
        for entry in entries:
            _must_exist(root, key, entry)
    for entry in config.untracked:
        _must_list_untracked(root, entry)
    for entry in config.submodules:
        _must_exist(root, "submodules", entry)
        if entry not in links:
            die(f"`submodules` entry {entry} is not a submodule of {root}")
    for entry in config.mapping_files:
        what = f"`mapping-files` entry {entry}"
        try:
            os.stat(root / entry)
        except (OSError, ValueError) as e:
            # A NUL in the entry is a ValueError.
            if getattr(e, "errno", None) not in ABSENT:
                die(
                    f"{what}: cannot read {root / entry}: {getattr(e, 'strerror', None) or e}"
                )
        _must_exist(root, "mapping-files", entry)
        # A link to nothing exists itself; IWYU would go on without a mapping.
        if not os.path.exists(root / entry):
            die(f"{what} does not exist under {root}")
        if not os.path.isfile(root / entry):
            die(f"{what} is not a file")
        check_mapping_file(config, root, entry, what)
    for m in config.map_headers:
        _must_exist(root, "map-headers dir", m.dir)
        _must_be_listed(config, root, m.dir, f"`map-headers dir` entry {m.dir}")


def tidy_dirs(
    config: TidyConfig, tree: Path, is_project: bool
) -> dict[str, tuple[str, ...]]:
    """The [clang-tidy] directories that exist under tree, by key. Under the
    project root a missing one stops the hook; under another tree, such as a
    base worktree that predates a directory the change adds, it reads as
    empty, unless the tree holds it in another spelling or the permission to
    look is missing."""
    out = {}
    for key, entries in (
        ("sources", config.sources),
        ("read", config.read),
        ("template-dirs", config.template_dirs),
    ):
        kept = []
        for entry in entries:
            _must_spell(tree, key, entry)
            try:
                is_dir = stat.S_ISDIR(os.stat(tree / entry).st_mode)
            except OSError as e:
                if e.errno not in ABSENT:
                    die(
                        f"`{key}` entry {entry}: cannot read {tree / entry}: {e.strerror}"
                    )
                is_dir = False
            if is_dir:
                kept.append(entry)
            elif is_project:
                die(
                    f"`{key}` entry {entry} is not a directory under {tree}",
                    f"(in {config.path})",
                )
        out[key] = tuple(kept)
    return out

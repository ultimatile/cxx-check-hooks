"""The project's .cxx-check-hooks.toml: one table per hook.

A key the schema does not define, or a value of another type, stops the
hook with a message naming it. Paths are relative to the tree they apply to:
the project root for [iwyu], and for [clang-tidy] the analyzed tree, but for
`baseline`, which is relative to the project; the analyzed tree is the
project unless `--root DIR` names another one.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import die, git_paths, gitlinks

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
            out.append(
                MapHeaders(
                    dir=sub.string("dir", required=True),
                    suffix=sub.string("suffix", required=True),
                    to=sub.string("to", required=True),
                )
            )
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
    headers = r.strings("headers", required=True)
    untracked = r.strings("untracked")
    return IwyuConfig(
        configure=r.commands("configure"),
        build_dir=r.string("build-dir", required=True),
        headers=headers,
        sources=r.strings("sources", required=True),
        source_suffixes=_or_default(
            r.strings("source-suffixes"), DEFAULT_SOURCE_SUFFIXES
        ),
        untracked=headers if untracked is None else untracked,
        submodules=r.strings("submodules") or (),
        mapping_files=r.strings("mapping-files") or (),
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
        sources=r.strings("sources", required=True),
        build_dir=r.string("build-dir") or "build-tidy",
        configure_hint=r.string("configure-hint"),
        source_suffixes=_or_default(
            r.strings("source-suffixes"), DEFAULT_SOURCE_SUFFIXES
        ),
        read=r.strings("read") or (),
        template_dirs=r.strings("template-dirs") or (),
        baseline=r.string("baseline") or ".clang-tidy-baseline",
        path=str(file),
    )


def _norm(entry: str) -> str:
    return entry.rstrip("/") or entry


def _must_exist(root: Path, key: str, entry: str) -> None:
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


def check_iwyu_paths(config: IwyuConfig, root: Path) -> None:
    """Every path the `headers`, `sources`, `untracked`, `submodules`,
    `mapping-files` and `map-headers` entries of the [iwyu] table name must
    exist (`build-dir` is the configure's to make); `headers` and
    `submodules` entries must select tracked files, a `submodules` entry
    being a submodule and a `headers` entry holding none. An empty array is
    no error."""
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
    # IWYU reads a mapping file, and passes a header whose mapping file it
    # cannot open, so a symbolic link must reach one.
    for entry in config.mapping_files:
        if not os.path.exists(root / entry):
            die(f"`mapping-files` entry {entry} does not exist under {root}")
    for entry in config.submodules:
        _must_exist(root, "submodules", entry)
        if _norm(entry) not in links:
            die(f"`submodules` entry {entry} is not a submodule of {root}")
    for m in config.map_headers:
        _must_exist(root, "map-headers dir", m.dir)


def tidy_dirs(
    config: TidyConfig, tree: Path, is_project: bool
) -> dict[str, tuple[str, ...]]:
    """The [clang-tidy] directories that exist under tree, by key. Under the
    project root a missing one stops the hook; under another tree, such as a
    base worktree that predates a directory the change adds, it reads as
    empty."""
    out = {}
    for key, entries in (
        ("sources", config.sources),
        ("read", config.read),
        ("template-dirs", config.template_dirs),
    ):
        kept = []
        for entry in entries:
            if os.path.isdir(tree / entry):
                kept.append(_norm(entry))
            elif is_project:
                die(
                    f"`{key}` entry {entry} is not a directory under {tree}",
                    f"(in {config.path})",
                )
        out[key] = tuple(kept)
    return out

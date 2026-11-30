"""Reading .cxx-check-hooks.toml."""

from __future__ import annotations

import re

import pytest
from conftest import REPO, stops

from cxx_check_hooks import config as c

MINIMAL = """
[iwyu]
configure = [["cmake", "-B", "build"]]
build-dir = "build"
headers = ["include"]
sources = ["source"]

[clang-tidy]
sources = ["source"]
"""


def write(tmp_path, text):
    (tmp_path / c.CONFIG_NAME).write_text(text)
    return tmp_path


def test_minimal(tmp_path):
    root = write(tmp_path, MINIMAL)
    i = c.load_iwyu(root)
    assert i.configure == (("cmake", "-B", "build"),)
    assert i.untracked == ("include",)
    assert i.source_suffixes == (".cpp", ".cc", ".cxx")
    t = c.load_tidy(root)
    assert (t.build_dir, t.baseline, t.read) == (
        "build-tidy",
        ".clang-tidy-baseline",
        (),
    )


def test_empty_arrays_are_kept(tmp_path):
    root = write(
        tmp_path,
        MINIMAL.replace('headers = ["include"]', "headers = []\nuntracked = []"),
    )
    i = c.load_iwyu(root)
    assert i.headers == () and i.untracked == ()


def test_readme_example_loads(tmp_path):
    readme = (REPO / "README.md").read_text()
    blocks = re.findall(r"```toml\n(.*?)```", readme, re.DOTALL)
    assert blocks, "the README holds no TOML example"
    for block in blocks:
        root = write(tmp_path, block)
        if "[iwyu]" in block:
            i = c.load_iwyu(root)
            assert i.build_dir == "build-iwyu" and i.headers == ("include/mylib",)
            assert len(i.configure) == 2 and i.iwyu_args == ("--no_fwd_decls",)
            assert i.map_headers == (
                c.MapHeaders("external/dep/include", ".hpp", "<dep.hpp>"),
            )
        if "[clang-tidy]" in block:
            t = c.load_tidy(root)
            assert (t.build_dir, t.sources, t.read, t.template_dirs) == (
                "build-tidy",
                ("source",),
                ("include",),
                ("include",),
            )
            assert t.configure_hint == "cmake --preset dev-tidy"


@pytest.mark.parametrize(
    "text, says",
    [
        (MINIMAL.replace("build-dir", "build_dir"), "unknown key `build_dir`"),
        (MINIMAL + "\n[other]\n", "unknown table [other]"),
        (
            MINIMAL.replace('headers = ["include"]', 'headers = "include"'),
            "`headers` must be an array of strings",
        ),
        (
            MINIMAL.replace(
                'configure = [["cmake", "-B", "build"]]',
                'configure = ["cmake", "-B", "build"]',
            ),
            "`configure` must be a non-empty array of commands",
        ),
        (
            MINIMAL.replace('configure = [["cmake", "-B", "build"]]', "configure = []"),
            "`configure` must be a non-empty array of commands",
        ),
        (
            MINIMAL.replace('build-dir = "build"', "build-dir = true"),
            "`build-dir` must be a string, not bool",
        ),
        (
            MINIMAL.replace('sources = ["source"]\n\n[clang-tidy]', "\n[clang-tidy]"),
            "needs `sources`",
        ),
        (MINIMAL + '\n[[iwyu.map-headers]]\ndir = "x"\nsuffix = ".h"\n', "needs `to`"),
        ("[iwyu\n", "is not valid TOML"),
        ("iwyu = 1\n", "`iwyu` must be a table"),
        (
            MINIMAL.replace(
                'sources = ["source"]\n\n[clang-tidy]',
                'sources = ["source"]\nmap-headers = 1\n\n[clang-tidy]',
            ),
            "must be an array of tables",
        ),
    ],
)
def test_errors_name_the_key(tmp_path, capsys, text, says):
    root = write(tmp_path, text)
    err = stops(capsys, c.load_iwyu, root)
    assert says in err, err


@pytest.mark.parametrize("to", ["cytnx.hpp", "", "<>", '""', '<x"', "<x", "x>", "<x>y"])
def test_map_headers_to_must_be_an_include(tmp_path, capsys, to):
    entry = f"[[iwyu.map-headers]]\ndir = 'x'\nsuffix = '.h'\nto = '{to}'\n"
    err = stops(capsys, c.load_iwyu, write(tmp_path, MINIMAL + entry))
    assert f"`to` is {to}; write it as an include" in err, err


@pytest.mark.parametrize("to", ["<x>", '"x"', "<a/x.hpp>"])
def test_map_headers_to(tmp_path, to):
    entry = f"[[iwyu.map-headers]]\ndir = 'x'\nsuffix = '.h'\nto = '{to}'\n"
    assert c.load_iwyu(write(tmp_path, MINIMAL + entry)).map_headers[0].to == to


def test_missing_file(tmp_path, capsys):
    err = stops(capsys, c.load_tidy, tmp_path)
    assert f"{tmp_path / c.CONFIG_NAME} not found" in err and "--config" in err
    err = stops(capsys, c.load_tidy, tmp_path, str(tmp_path / "other.toml"))
    assert "other.toml not found" in err


def test_missing_table(tmp_path, capsys):
    root = write(tmp_path, "[clang-tidy]\nsources = []\n")
    assert "has no [iwyu] table" in stops(capsys, c.load_iwyu, root)


# Every key whose entries name something in the tree, as (table, key).
TREE_KEYS = [
    ("iwyu", "headers"),
    ("iwyu", "sources"),
    ("iwyu", "untracked"),
    ("iwyu", "submodules"),
    ("iwyu", "mapping-files"),
    ("iwyu", "dir"),
    ("clang-tidy", "sources"),
    ("clang-tidy", "read"),
    ("clang-tidy", "template-dirs"),
]


def with_entry(table, key, entry):
    """MINIMAL with entry as the only one of key of table."""
    if key == "dir":
        return (
            MINIMAL
            + f'\n[[iwyu.map-headers]]\ndir = "{entry}"\nsuffix = ".h"\nto = "<h>"\n'
        )
    head, tail = MINIMAL.split("[clang-tidy]\n")
    tables = {"iwyu": head, "clang-tidy": tail}
    lines = [x for x in tables[table].split("\n") if not x.startswith(f"{key} =")]
    tables[table] = "\n".join([*lines[:-1], f'{key} = ["{entry}"]', ""])
    return f"{tables['iwyu']}\n[clang-tidy]\n{tables['clang-tidy']}"


def loaded(tmp_path, table, key, entry):
    root = write(tmp_path, with_entry(table, key, entry))
    if key == "dir":
        return c.load_iwyu(root).map_headers[0].dir
    cfg = c.load_iwyu(root) if table == "iwyu" else c.load_tidy(root)
    return getattr(cfg, key.replace("-", "_"))[0]


def load_either(tmp_path, table, key, entry):
    return lambda: loaded(tmp_path, table, key, entry)


@pytest.mark.parametrize("table, key", TREE_KEYS)
@pytest.mark.parametrize(
    "entry, read",
    [("a/b", "a/b"), ("./a/b", "a/b"), ("a//b", "a/b"), ("a/./b", "a/b"), ("a/", "a")],
)
def test_spellings_of_a_tree_key(tmp_path, table, key, entry, read):
    assert loaded(tmp_path, table, key, entry) == read


@pytest.mark.parametrize("table, key", TREE_KEYS)
@pytest.mark.parametrize(
    "entry",
    ["/a", "//a", "..", "../a", "a/../b", "a/..", "a/.", "a/./", "a/.//", "./."],
)
def test_refused_spellings_of_a_tree_key(tmp_path, capsys, table, key, entry):
    err = stops(capsys, load_either(tmp_path, table, key, entry))
    assert f"`{key}` entry {entry} must be relative" in err, err


@pytest.mark.parametrize("table, key", TREE_KEYS)
def test_empty_tree_key(tmp_path, capsys, table, key):
    err = stops(capsys, load_either(tmp_path, table, key, ""))
    assert f"`{key}` holds an empty entry" in err, err


@pytest.mark.parametrize("entry", [".", "./"])
@pytest.mark.parametrize("table, key", TREE_KEYS)
def test_the_tree_itself(tmp_path, capsys, table, key, entry):
    if table == "iwyu":
        assert loaded(tmp_path, table, key, entry) == "."
    else:
        err = stops(capsys, load_either(tmp_path, table, key, entry))
        assert f"`{key}` must not hold `.`" in err, err


@pytest.mark.parametrize("key", ["build-dir", "baseline"])
def test_empty_tidy_path(tmp_path, capsys, key):
    root = write(tmp_path, MINIMAL + f'{key} = ""\n')
    assert f"`{key}` must not be empty" in stops(capsys, c.load_tidy, root)


def test_build_dir_and_baseline_keep_their_spelling(tmp_path):
    root = write(tmp_path, MINIMAL + 'build-dir = "../b/."\nbaseline = "./x//y"\n')
    t = c.load_tidy(root)
    assert (t.build_dir, t.baseline) == ("../b/.", "./x//y")


@pytest.mark.parametrize(
    "text, says",
    [
        (MINIMAL + "bogus = 1\n", "[clang-tidy] has unknown key `bogus`"),
        (
            MINIMAL + '\n[[iwyu.map-headers]]\ndirs = "x"\n',
            "[iwyu.map-headers] has unknown key `dirs`",
        ),
        (
            MINIMAL.replace('headers = ["include"]', 'headers = ["include", 1]'),
            "`headers` must be an array of strings",
        ),
    ],
)
def test_errors_in_each_table(tmp_path, capsys, text, says):
    root = write(tmp_path, text)
    load = c.load_tidy if "[clang-tidy]" in says else c.load_iwyu
    assert says in stops(capsys, load, root)


def test_configuration_that_is_no_file(tmp_path, capsys):
    (tmp_path / c.CONFIG_NAME).mkdir()
    err = stops(capsys, c.load_tidy, tmp_path)
    assert f"{tmp_path / c.CONFIG_NAME} could not be read: Is a directory" in err
    err = stops(capsys, c.load_iwyu, tmp_path, str(tmp_path))
    assert f"configuration {tmp_path} could not be read: Is a directory" in err


def test_configuration_that_is_not_utf_8(tmp_path, capsys):
    (tmp_path / c.CONFIG_NAME).write_bytes(MINIMAL.encode() + b"# caf\xe9\n")
    err = stops(capsys, c.load_tidy, tmp_path)
    assert f"configuration {tmp_path / c.CONFIG_NAME} is not UTF-8" in err

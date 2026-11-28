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


def test_missing_file(tmp_path, capsys):
    err = stops(capsys, c.load_tidy, tmp_path)
    assert f"{tmp_path / c.CONFIG_NAME} not found" in err and "--config" in err
    err = stops(capsys, c.load_tidy, tmp_path, str(tmp_path / "other.toml"))
    assert "other.toml not found" in err


def test_missing_table(tmp_path, capsys):
    root = write(tmp_path, "[clang-tidy]\nsources = []\n")
    assert "has no [iwyu] table" in stops(capsys, c.load_iwyu, root)

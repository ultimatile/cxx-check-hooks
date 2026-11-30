"""The IWYU port against the original iwyu-check.py on a tree shaped like
tcapi-backend-cytnx, and the port's own guards."""

from __future__ import annotations

import json
import os
import shutil
import sys

import pytest
from conftest import (
    ORACLE,
    commit_more,
    fake_git,
    git_init,
    need,
    needs_permissions,
    permissions,
    sh,
    skip_unless_required,
    write_script,
)

from cxx_check_hooks import config, iwyu


@pytest.fixture
def tree(project):
    need("cmake", "ninja", "include-what-you-use")
    p = project("iwyu/tcapi-shaped")
    cytnx = p.tmp / "cytnx-repo"
    shutil.move(str(p.root / "cytnx"), cytnx)
    git_init(cytnx, p.env)
    sh(["git", "init", "-q"], p.root, p.env)
    (p.root / ".gitignore").write_text("build*/\nscripts/\n")
    sh(["git", "add", "-A"], p.root, p.env)
    sh(["git", "submodule", "add", "-q", cytnx, "external/Cytnx"], p.root, p.env)
    sh(["git", "commit", "-q", "-m", "fixture"], p.root, p.env)
    # The original finds its project as its own parent directory.
    (p.root / "scripts").mkdir()
    for f in ("iwyu-check.py", "system_includes.py"):
        shutil.copy2(ORACLE / f, p.root / "scripts" / f)
    p.cytnx = cytnx
    return p


def oracle(p):
    return sh(
        [sys.executable, p.root / "scripts" / "iwyu-check.py"],
        p.root,
        p.env,
        check=False,
    )


def verdict(result):
    """The exit status and the headers reported with IWYU's requests."""
    lines = result.stdout.decode().splitlines()
    return result.returncode, [
        x for x in lines if x.startswith(("== ", "include-what-you-use"))
    ]


def commit(p, files, message="change"):
    p.write(files)
    sh(["git", "add", "-A"], p.root, p.env)
    sh(["git", "commit", "-q", "-m", message], p.root, p.env)


def test_clean_tree(tree):
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 0, o.stdout.decode() + o.stderr.decode()
    assert verdict(q) == verdict(o)
    assert b"3 headers checked" in q.stdout  # clean.h, uses_cytnx.h and version.h.in


def test_port_alone_reads_no_git_warning_as_a_header(tree):
    warn = 'case "$*" in *--others*) ;; *) echo "warning: from git" >&2;; esac'
    q = tree.port_iwyu(env=fake_git(tree, warn))
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()
    assert b"3 headers checked" in q.stdout


@pytest.mark.parametrize("where", ["include", "external/Cytnx/include"])
def test_git_warning_while_listing_untracked_files(tree, where):
    # The warning git prints in one of the two repositories listed, ending as
    # an editor's file name does.
    inside = "/fx" if where == "include" else "external/Cytnx"
    warn = f'case "$PWD" in *"{inside}") echo "warning: x.swp" >&2;; esac'
    q = tree.port_iwyu(env=fake_git(tree, f'case "$*" in *--others*) {warn};; esac'))
    assert q.returncode == 1, q.stdout.decode()
    assert b"are not tracked, and IWYU would read them" in q.stderr
    assert b"warning: x.swp" in q.stderr


def test_failing_git_while_listing_untracked_files(tree):
    env = fake_git(
        tree, 'case "$*" in *--others*) echo "fatal: no listing" >&2; exit 3;; esac'
    )
    q = tree.port_iwyu(env=env)
    assert q.returncode == 1 and b"fatal: no listing" in q.stderr


def test_rejected_header(tree):
    commit(
        tree,
        {
            "include/tcapi/bad.h": "#pragma once\n#include <vector>\n\ninline int bad() { return 1; }\n"
        },
    )
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 1
    assert verdict(q) == verdict(o)
    assert any("bad.h" in x for x in verdict(q)[1])


def test_generated_mapping_decides_the_verdict(tree):
    commit(
        tree,
        {
            "include/tcapi/internal.h": '#pragma once\n#include "Tensor.hpp"\n\ninline int x(const Tensor& t) { return t.x; }\n'
        },
    )
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 1 and verdict(q) == verdict(o)
    cfg = tree.root / ".cxx-check-hooks.toml"
    text = cfg.read_text()
    (tree.tmp / "nomap.toml").write_text(text[: text.index("[[iwyu.map-headers]]")])
    # Without the mapping the verdicts swap: the direct include of the
    # internal header passes, and the header using it through <cytnx.hpp> fails.
    with_map = [x for x in verdict(q)[1] if x.startswith("== ")]
    without = [
        x
        for x in verdict(tree.port_iwyu("--config", str(tree.tmp / "nomap.toml")))[1]
        if x.startswith("== ")
    ]
    assert with_map == ["== include/tcapi/internal.h"]
    assert without == ["== include/tcapi/uses_cytnx.h"]


def test_mapping_file_decides_the_verdict(tree):
    commit(
        tree,
        {
            "include/tcapi/thing.h": '#pragma once\n#include "dep/private.hpp"\n\ninline int y(const Thing& t) { return t.y; }\n'
        },
    )
    assert tree.port_iwyu().returncode == 0
    q = with_config(
        tree, 'mapping-files = ["iwyu.imp"]', 'mapping-files = ["iwyu.imp", "dep.imp"]'
    )
    assert q.returncode == 1 and b"dep/public.hpp" in q.stdout


def test_no_std_option(tree):
    commit(
        tree,
        {
            "CMakeLists.txt": (tree.root / "CMakeLists.txt")
            .read_text()
            .replace("set(CMAKE_CXX_STANDARD 17)\n", "")
            .replace("set(CMAKE_CXX_EXTENSIONS OFF)\n", "")
        },
    )
    o, q = oracle(tree), tree.port_iwyu()
    db = (tree.root / "build-iwyu" / "compile_commands.json").read_text()
    if "-std=" in db:
        skip_unless_required(
            "this compiler's build passes -std without CMAKE_CXX_STANDARD"
        )
    assert o.returncode == 1 and b"compile with no -std option" in o.stderr
    assert q.returncode == 1 and b"compile with no -std option" in q.stderr


def both_stop(p, says):
    o, q = oracle(p), p.port_iwyu()
    assert o.returncode == 1 and says in o.stderr, o.stderr.decode()
    assert q.returncode == 1 and says in q.stderr, q.stderr.decode()


def test_untracked_header(tree):
    tree.write({"include/tcapi/new.h": "#pragma once\n", "include/tcapi/new.h~": ""})
    both_stop(tree, b"are not tracked, and IWYU would read them")


def test_untracked_in_submodule(tree):
    (tree.root / "external/Cytnx/include/stray.hpp").write_text("#pragma once\n")
    both_stop(tree, b"external/Cytnx/include/stray.hpp")


def test_submodule_at_another_commit(tree):
    sub = tree.root / "external/Cytnx"
    commit_more(sub, tree.env)
    both_stop(tree, b"differs from the commit the index records")


def test_staged_submodule_pin_passes(tree):
    sub = tree.root / "external/Cytnx"
    commit_more(sub, tree.env)
    sh(["git", "add", "external/Cytnx"], tree.root, tree.env)
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 0 and verdict(q) == verdict(o)


def test_edited_submodule_file(tree):
    (tree.root / "external/Cytnx/include/Tensor.hpp").write_text(
        "#pragma once\nstruct Tensor { long x; };\n"
    )
    both_stop(tree, b"differs from the commit the index records")


def test_sparse_checkout(tree):
    sh(
        ["git", "sparse-checkout", "set", "--no-cone", "/*", "!/include/tcapi/clean.h"],
        tree.root,
        tree.env,
    )
    both_stop(tree, b"leaves out")


def with_config(tree, old: str, new: str):
    """Runs the port with the fixture's configuration, old replaced by new."""
    text = (tree.root / ".cxx-check-hooks.toml").read_text()
    assert old in text, old
    variant = tree.tmp / "variant.toml"
    variant.write_text(text.replace(old, new))
    return tree.port_iwyu("--config", str(variant))


def test_map_headers_dir_without_headers(tree):
    q = with_config(tree, 'suffix = ".hpp"', 'suffix = ".hh"')
    assert q.returncode == 1 and b"lists no tracked header ending in .hh" in q.stderr


def test_configure_writing_no_database(tree):
    assert tree.port_iwyu().returncode == 0
    q = with_config(
        tree,
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        "-DCMAKE_EXPORT_COMPILE_COMMANDS=OFF",
    )
    assert q.returncode == 1 and b"was not rewritten by the configure" in q.stderr


def test_version_warning(tree):
    q = with_config(tree, 'version = "0.27"', 'version = "0.0"')
    assert q.returncode == 0
    assert (
        b"warning: the headers were checked with include-what-you-use 0.0, not "
        in q.stdout
    )


def test_no_headers_configured(tree):
    q = with_config(tree, 'headers = ["include/tcapi"]', "headers = []")
    assert q.returncode == 0 and b"no headers configured" in q.stdout


def test_help(tree):
    assert b"Usage: cxx-check-iwyu" in tree.port_iwyu("--help").stdout


@pytest.mark.parametrize(
    "old, new",
    [
        ('headers = ["include/tcapi"]', 'headers = ["./include//tcapi/"]'),
        ('sources = ["source"]', 'sources = ["./source"]'),
        ('"external/Cytnx/include"]', '"./external//Cytnx/include/"]'),
        ('submodules = ["external/Cytnx"]', 'submodules = ["./external//Cytnx"]'),
        ('dir = "external/Cytnx/include"', 'dir = "./external/./Cytnx//include"'),
    ],
)
def test_spellings_through_the_hook(tree, old, new):
    q = with_config(tree, old, new)
    assert verdict(q) == verdict(tree.port_iwyu())
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()
    # The entry still guards what it names.
    (tree.root / "external/Cytnx/include/stray.hpp").write_text("#pragma once\n")
    q = with_config(tree, old, new)
    assert q.returncode == 1 and b"external/Cytnx/include/stray.hpp" in q.stderr
    (tree.root / "external/Cytnx/include/stray.hpp").unlink()
    commit_more(tree.root / "external/Cytnx", tree.env)
    q = with_config(tree, old, new)
    assert q.returncode == 1 and b"differs from the commit" in q.stderr


def test_paths_are_checked_before_the_configure(tree):
    q = with_config(tree, 'sources = ["source"]', 'sources = ["sorce"]')
    assert q.returncode == 1 and b"`sources` entry sorce does not exist" in q.stderr
    assert not (tree.root / "build-iwyu").exists()


def test_untracked_over_a_submodule(tree):
    (tree.root / "external/Cytnx/include/stray.hpp").write_text("#pragma once\n")
    q = with_config(tree, '"external/Cytnx/include"]', '"external"]')
    assert q.returncode == 1
    assert b"`untracked` entry external holds or lies in the submodule" in q.stderr


@needs_permissions
@pytest.mark.parametrize("mode", [0o000, 0o311])
@pytest.mark.parametrize("where", ["include/tcapi", "external/Cytnx/include"])
def test_unreadable_directory(tree, where, mode):
    locked = tree.root / where / "locked"
    locked.mkdir()
    (locked / "x.h").write_text("#pragma once\n")
    with permissions(locked, mode):
        both_stop(tree, b"could not open directory")
        # The original passes when an editor's file is listed before it.
        (tree.root / where / "a.swp").write_text("")
        q = tree.port_iwyu()
        assert q.returncode == 1 and b"could not open directory" in q.stderr


def test_header_deleted_in_the_working_tree(tree):
    (tree.root / "include/tcapi/clean.h").unlink()
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 0 and verdict(q) == verdict(o)
    assert b"2 headers checked" in q.stdout


def test_tracked_link_to_nothing(tree):
    os.symlink("gone.h", tree.root / "include/tcapi/link.h")
    sh(["git", "add", "-A"], tree.root, tree.env)
    sh(["git", "commit", "-q", "-m", "link"], tree.root, tree.env)
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 1 and verdict(q) == verdict(o)
    assert any("link.h" in x for x in verdict(q)[1])


def test_version_line_on_a_failing_run(tree):
    commit(tree, {"include/tcapi/bad.h": "#pragma once\n#include <vector>\n"})
    q = with_config(tree, 'version = "0.27"', 'version = "0.0"')
    assert q.returncode == 1
    assert b"the headers were checked with include-what-you-use 0.0, not" in q.stdout


def logged_iwyu(tree):
    """An environment whose include-what-you-use and cmake log their
    arguments, and their git variables, before the real ones."""
    d = tree.tmp / "logged"
    for tool in ("include-what-you-use", "cmake"):
        write_script(
            d / tool,
            f'#!/bin/sh\necho "$*" >> {d}/{tool}.log\n'
            f'env | grep "^GIT_" >> {d}/{tool}.env\n'
            f'exec {shutil.which(tool)} "$@"\n',
        )
    return d, dict(tree.env, PATH=f"{d}{os.pathsep}{tree.env['PATH']}")


def test_iwyu_arguments(tree):
    d, env = logged_iwyu(tree)
    assert tree.port_iwyu(env=env).returncode == 0
    runs = [
        x
        for x in (d / "include-what-you-use.log").read_text().splitlines()
        if "--version" not in x
    ]
    assert len(runs) == 3
    for run in runs:
        assert " -w -x c++-header -fsyntax-only " in run
        assert "-Xiwyu --no_fwd_decls -Xiwyu --error" in run


def test_configure_gets_none_of_gits_variables(tree):
    d, env = logged_iwyu(tree)
    env["GIT_DIR"] = str(tree.root / ".git")
    assert tree.port_iwyu(env=env).returncode == 0
    assert "GIT_DIR=" not in (d / "cmake.env").read_text()


def test_mapping_entries(tree, monkeypatch):
    for k, v in tree.env.items():
        if k.startswith("GIT_"):
            monkeypatch.setenv(k, v)
    cfg = config.load_iwyu(tree.root)
    entries = iwyu.mapping_entries(cfg, tree.root)
    spelled = [e["include"][0] for e in entries]
    assert '"Tensor.hpp"' in spelled and '"cytnx.hpp"' not in spelled
    # A dir outside any submodule is listed in the project.
    outside = config.IwyuConfig(
        configure=(),
        build_dir="b",
        headers=(),
        sources=(),
        map_headers=(config.MapHeaders("dep", ".hpp", "<dep/public.hpp>"),),
    )
    assert json.dumps(iwyu.mapping_entries(outside, tree.root)) == json.dumps(
        [
            {"include": ['"private.hpp"', "private", "<dep/public.hpp>", "public"]},
            {"include": ['"public.hpp"', "private", "<dep/public.hpp>", "public"]},
        ]
    )


@pytest.mark.parametrize(
    "content, cause",
    [
        (b"#!/no/such/interpreter\n", b"No such file or directory"),
        (b"\x7fELF" + b"\0" * 60, b"Exec format error"),
    ],
)
def test_iwyu_that_cannot_be_started(tree, content, cause):
    d = tree.tmp / "broken"
    write_script(d / "include-what-you-use", "")
    (d / "include-what-you-use").write_bytes(content)
    env = dict(tree.env, PATH=f"{d}{os.pathsep}{tree.env['PATH']}")
    q = tree.port_iwyu(env=env)
    assert q.returncode == 1 and b"Traceback" not in q.stderr, q.stderr.decode()
    assert b"include-what-you-use could not be started: " + cause in q.stderr
    assert (b"the interpreter its first line names may be missing" in q.stderr) == (
        content.startswith(b"#!")
    )


def test_top_level_ending_in_a_space(tree):
    # With a configured sibling of the trimmed name, the hook must check the
    # project it is run in.
    commit(tree, {"include/tcapi/bad.h": "#pragma once\n#include <vector>\n"})
    spaced = tree.tmp / "fx "
    shutil.copytree(tree.root, tree.tmp / "copy", symlinks=True)
    tree.root.rename(spaced)
    (tree.tmp / "copy").rename(tree.root)
    (tree.root / "include/tcapi/bad.h").write_text("#pragma once\n")
    q = tree.port_iwyu(cwd=spaced)
    assert q.returncode == 1 and b"== include/tcapi/bad.h" in q.stdout, (
        q.stdout.decode() + q.stderr.decode()
    )
    assert (spaced / "build-iwyu").is_dir() and not (tree.root / "build-iwyu").exists()


def test_no_git_for_iwyu(tree):
    d, env = logged_iwyu(tree)
    env["PATH"] = str(d)
    q = tree.port_iwyu(env=env)
    assert q.returncode == 1 and b"Traceback" not in q.stderr
    assert b"git " in q.stderr and b"could not be started" in q.stderr

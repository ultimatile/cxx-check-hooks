"""The IWYU port against the original iwyu-check.py on a tree shaped like
tcapi-backend-cytnx, and the port's own guards."""

from __future__ import annotations

import shutil
import sys

import pytest
from conftest import ORACLE, git_init, need, sh, skip_unless_required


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
    cfg = tree.root / ".cxx-check-hooks.toml"
    (tree.tmp / "dep.toml").write_text(
        cfg.read_text().replace(
            'mapping-files = ["iwyu.imp"]', 'mapping-files = ["iwyu.imp", "dep.imp"]'
        )
    )
    q = tree.port_iwyu("--config", str(tree.tmp / "dep.toml"))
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
    env = dict(tree.env)
    (sub / "include/more.hpp").write_text("#pragma once\n")
    sh(["git", "add", "-A"], sub, env)
    sh(["git", "commit", "-q", "-m", "more"], sub, env)
    both_stop(tree, b"differs from the commit the index records")


def test_staged_submodule_pin_passes(tree):
    sub = tree.root / "external/Cytnx"
    (sub / "include/more.hpp").write_text("#pragma once\n")
    sh(["git", "add", "-A"], sub, tree.env)
    sh(["git", "commit", "-q", "-m", "more"], sub, tree.env)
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


def test_map_headers_dir_without_headers(tree):
    cfg = tree.root / ".cxx-check-hooks.toml"
    (tree.tmp / "c.toml").write_text(
        cfg.read_text().replace('suffix = ".hpp"', 'suffix = ".hh"')
    )
    q = tree.port_iwyu("--config", str(tree.tmp / "c.toml"))
    assert q.returncode == 1 and b"lists no tracked header ending in .hh" in q.stderr


def test_configure_writing_no_database(tree):
    cfg = tree.root / ".cxx-check-hooks.toml"
    assert tree.port_iwyu().returncode == 0
    (tree.tmp / "c.toml").write_text(
        cfg.read_text().replace(
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON", "-DCMAKE_EXPORT_COMPILE_COMMANDS=OFF"
        )
    )
    q = tree.port_iwyu("--config", str(tree.tmp / "c.toml"))
    assert q.returncode == 1 and b"was not rewritten by the configure" in q.stderr


def test_version_warning(tree):
    cfg = tree.root / ".cxx-check-hooks.toml"
    (tree.tmp / "c.toml").write_text(
        cfg.read_text().replace('version = "0.27"', 'version = "0.0"')
    )
    q = tree.port_iwyu("--config", str(tree.tmp / "c.toml"))
    assert q.returncode == 0
    assert (
        b"warning: the headers were checked with include-what-you-use 0.0, not "
        in q.stdout
    )


def test_no_headers_configured(tree):
    cfg = tree.root / ".cxx-check-hooks.toml"
    (tree.tmp / "c.toml").write_text(
        cfg.read_text().replace('headers = ["include/tcapi"]', "headers = []")
    )
    q = tree.port_iwyu("--config", str(tree.tmp / "c.toml"))
    assert q.returncode == 0 and b"no headers configured" in q.stdout


def test_help(tree):
    assert b"Usage: cxx-check-iwyu" in tree.port_iwyu("--help").stdout

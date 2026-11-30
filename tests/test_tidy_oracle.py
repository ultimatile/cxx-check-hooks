"""The port against the original tidy-count.sh, vendored in tests/oracle.

Most cases run both on the same tree and build, in the fallback comparison
(an explicit --baseline, --root and BUILD_DIR), and require the baselines
they write to be equal apart from the header line, their --check verdicts
and diagnostics to agree, or both to stop. The cases named port_alone run
the port only, where it deliberately departs from the original.
"""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import sys

import pytest
from conftest import (
    body,
    diagnostics,
    fake_git,
    git_init,
    need,
    needs_permissions,
    permissions,
    sh,
    skip_unless_required,
    write_files,
    write_script,
)

pytestmark = pytest.mark.usefixtures("tools")


@pytest.fixture
def committed(project):
    """The tidy/basic fixture, committed and then configured."""
    p = project("tidy/basic")
    git_init(p.root, p.env)
    p.configure()
    return p


@pytest.fixture
def tools():
    need("cmake", "ninja", "clang-tidy-wheel")


def update_both(p, build=None, root=None, cwd=None, env=None):
    build = build or p.root / "build"
    root = root or p.root
    o = p.oracle_tidy(
        "--update", "--baseline", p.tmp / "oracle.txt", "--root", root, build, env=env
    )
    q = p.port_tidy(
        "--update",
        "--baseline",
        p.tmp / "port.txt",
        "--root",
        root,
        build,
        cwd=cwd,
        env=env,
    )
    return o, q


def assert_same_update(p, **kw):
    o, q = update_both(p, **kw)
    assert o.returncode == 0, o.stderr.decode()
    assert q.returncode == 0, q.stderr.decode()
    assert body(p.tmp / "port.txt") == body(p.tmp / "oracle.txt")
    return (p.tmp / "port.txt").read_bytes()


def check_both(p, build=None):
    build = build or p.root / "build"
    o = p.oracle_tidy(
        "--check", "--baseline", p.tmp / "oracle.txt", "--root", p.root, build
    )
    q = p.port_tidy(
        "--check", "--baseline", p.tmp / "oracle.txt", "--root", p.root, build
    )
    return o, q


def assert_both_stop(p, oracle_says: bytes, port_says: bytes, build=None):
    o, q = update_both(p, build=build)
    assert o.returncode != 0 and oracle_says in o.stderr, o.stderr.decode()
    assert q.returncode != 0 and port_says in q.stderr, q.stderr.decode()


def test_basic(built):
    p = built
    out = assert_same_update(p)
    # The keys the fixture is built to reach.
    assert b"<build>/include/fixture/config.hpp\treadability-magic-numbers" in out
    assert b"#912182092-1403681713" in out  # the non-ASCII NOLINTBEGIN block
    assert b"\tsource/a.cpp\t// NOLINTNEXTLINE(readability-magic-numbers)" in out


def test_each_checks_the_others_baseline(built):
    p = built
    assert_same_update(p)
    build = p.root / "build"
    q = p.port_tidy(
        "--check", "--baseline", p.tmp / "oracle.txt", "--root", p.root, build
    )
    o = p.oracle_tidy(
        "--check", "--baseline", p.tmp / "port.txt", "--root", p.root, build
    )
    assert q.returncode == 0, q.stderr.decode()
    assert o.returncode == 0, o.stderr.decode()


MUTATIONS = {
    "add-warning": {
        "source/b.cpp": '#include "fixture/util.hpp"\nint b_value() { return util_answer() + 99; }\nint* b_null2() { return 0; }\n'
    },
    "move-line": {
        "source/b.cpp": '\n\n#include "fixture/util.hpp"\n\nint b_value() { return util_answer() + 99; }\n\n// NOLINTBEGIN(readability-magic-numbers): fixture block with non-ASCII text\n// café → résumé\nint b_block() { return 31337; }\n// NOLINTEND(readability-magic-numbers)\n'
    },
    "edit-block": {
        "source/b.cpp": '#include "fixture/util.hpp"\n\nint b_value() { return util_answer() + 99; }\n\n// NOLINTBEGIN(readability-magic-numbers): fixture block with non-ASCII text\n// café → résumé, edited\nint b_block() { return 31337; }\n// NOLINTEND(readability-magic-numbers)\n'
    },
    "add-source": {"source/c.cpp": "int* c_null() { return 0; }\n"},
    "remove-source": {"source/b.cpp": None},
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_check_after_mutation(built, name):
    p = built
    assert_same_update(p)
    p.write(MUTATIONS[name])
    o, q = check_both(p)
    assert q.returncode == o.returncode, (o.stderr.decode(), q.stderr.decode())
    assert diagnostics(q.stderr) == diagnostics(o.stderr)
    if name == "move-line":
        assert q.returncode == 0
    else:
        assert q.returncode == 1


def test_check_after_option_change(built):
    p = built
    assert_same_update(p)
    p.configure("-DCMAKE_CXX_FLAGS=-DEXTRA_FLAG=2")
    o, q = check_both(p)
    assert o.returncode == q.returncode == 1
    assert b"compile options differ from the baseline; nothing was compared" in o.stderr
    assert diagnostics(q.stderr) == diagnostics(o.stderr)


def test_update_refuses_untracked_source(committed):
    p = committed
    p.write({"source/stray.cpp": "int stray() { return 0; }\n"})
    assert_both_stop(
        p,
        b"--update would record files git does not track",
        b"--update would record files git does not track",
    )


VARIANTS = {
    "dotdot": {
        "include/fixture/dd.hpp": "#pragma once\ninline int dd() { return 2024; }\n",
        "source/c.cpp": '#include "../include/fixture/dd.hpp"\nint c() { return dd(); }\n',
        "source/d.cpp": '#include "fixture/dd.hpp"\nint d() { return dd(); }\n',
    },
    "multiline-message": {
        ".clang-tidy": "Checks: '-*,clang-diagnostic-deprecated-declarations,readability-magic-numbers'\nHeaderFilterRegex: '.*/include/.*'\n",
        "source/c.cpp": '[[deprecated("first line\\nsecond [not-checks] line")]] int old();\nint c() { return old(); }\n',
    },
    "duplicate-line": {
        "source/c.cpp": "int* c1() {\n  return 0;\n}\nint* c2() {\n  return 0;\n}\n",
    },
    "template-nolint": {
        "include/fixture/tmpl.hpp.in": "#pragma once\ninline int tmpl() { return @FIXTURE_VALUE@; }  // NOLINT(readability-magic-numbers): filled in by CMake\n",
        "source/c.cpp": '#include "fixture/tmpl.hpp"\nint c() { return tmpl(); }\n',
    },
    "options-naming-dirs": {
        "extra.cmake": (
            'target_compile_definitions(fixture PRIVATE "SRC_DIR=${CMAKE_SOURCE_DIR}/x" "BIN_DIR=\\"${CMAKE_BINARY_DIR}/y\\"")\n'
            'target_compile_options(fixture PRIVATE "SHELL:-include ${CMAKE_SOURCE_DIR}/include/fixture/pre.hpp")\n'
        ),
        "include/fixture/pre.hpp": "#pragma once\n",
    },
    "include-symlink": {
        "extra/linked.hpp": "#pragma once\ninline int linked() {\n  return 5;  // NOLINT(readability-magic-numbers): reached through a link\n}\n",
        "include/fixture/linked": b"",  # replaced by a symbolic link below
    },
    "source-symlink": {
        "more/x.cpp": "int x_unbuilt() { return 0; }\n",
        "source/linked": b"",
    },
    "nextline-at-eof": {
        "include/fixture/eof.hpp": "#pragma once\ninline int eof() { return 1; }\n// NOLINTNEXTLINE(readability-magic-numbers): nothing follows",
    },
    "nolint-after-block-comment": {
        "source/c.cpp": "/* lead */ int* c() { return 0; }  // NOLINT(modernize-use-nullptr): after a block comment\n",
    },
    "non-ascii-line": {
        "source/c.cpp": "int* c() { return 0; }  // café\n",
    },
    "option-forms": {
        "extra.cmake": (
            'target_compile_options(fixture PRIVATE "SHELL:-imacros ${CMAKE_SOURCE_DIR}/include/fixture/m1.h"'
            ' "-imacros${CMAKE_SOURCE_DIR}/include/fixture/m2.h" -UJOINED "SHELL:-U SEPARATE"'
            ' "SHELL:-D ZETA=1" "SHELL:-D ALPHA=2")\n'
        ),
        "include/fixture/m1.h": "#define M1 1\n",
        "include/fixture/m2.h": "#define M2 2\n",
    },
    "json-escape": {
        "extra.cmake": 'target_compile_definitions(fixture PRIVATE "TABBED=\\"a\tb\\"")\n',
    },
}


def _variant(project, name):
    p = project("tidy/basic")
    p.write(VARIANTS[name])
    if name == "include-symlink":
        (p.root / "include/fixture/linked").unlink()
        os.symlink("../../extra", p.root / "include/fixture/linked")
        p.write(
            {
                "source/c.cpp": '#include "fixture/linked/linked.hpp"\nint c() { return linked(); }\n'
            }
        )
    if name == "source-symlink":
        (p.root / "source/linked").unlink()
        os.symlink("../more", p.root / "source/linked")
    return p


@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_variant(project, name):
    p = _variant(project, name)
    p.configure()
    out = assert_same_update(p)
    if name == "duplicate-line":
        assert (
            b"2\twarning\tsource/c.cpp\tmodernize-use-nullptr\tuse nullptr\treturn 0;"
            in out
        )
    if name == "options-naming-dirs":
        assert (
            b"<root>/x" in out
            and b"<build>/y" in out
            and b"-include <root>/include/fixture/pre.hpp" in out
        )
    if name == "include-symlink":
        assert b"nolint\tinclude/fixture/linked/linked.hpp" in out
    if name == "template-nolint":
        assert (
            b"nolint\t<build>/include/fixture/tmpl.hpp\tinline int tmpl() { return 7; }"
            in out
        )
        assert (
            b"nolint\tinclude/fixture/tmpl.hpp.in\tinline int tmpl() { return @FIXTURE_VALUE@; }"
            in out
        )
    if name == "option-forms":
        assert (
            b"-imacros <root>/include/fixture/m1.h" in out
            and b"-UJOINED -U SEPARATE" in out
        )
        assert b"-D ZETA=1 -D ALPHA=2" in out


def test_precompiled_header(project):
    """CMake's -Xclang -include-pch and -Xclang -include forms. clang-tidy
    cannot read a PCH another clang built, so the build is compiled for the
    compiler's own -E run and the analysis is a fake runner's."""
    p = project("tidy/basic")
    p.write(
        {
            "extra.cmake": "target_precompile_headers(fixture PRIVATE include/fixture/util.hpp)\n"
        }
    )
    build = p.configure()
    sh(["cmake", "--build", build], p.root, p.env)
    db = (build / "compile_commands.json").read_bytes()
    if b"-include-pch" not in db:
        skip_unless_required("this compiler's precompiled headers use no -include-pch")
    env = fake(p, RAW_CASES["llvm21"](p))
    out = assert_same_update(p, env=env)
    assert b"-include-pch <build>/" in out and b"-include <build>/" in out


def test_no_recorded_options(project):
    p = project("tidy/basic")
    p.write(
        {
            "CMakeLists.txt": (
                "cmake_minimum_required(VERSION 3.20)\nproject(fixture CXX)\n"
                "file(GLOB sources CONFIGURE_DEPENDS ${CMAKE_SOURCE_DIR}/source/*.cpp)\n"
                "add_library(fixture ${sources})\ntarget_include_directories(fixture PRIVATE include)\n"
            ),
            "source/a.cpp": "int* a() { return 0; }\n",
            "source/b.cpp": "int b() { return 9; }\n",
            "include/fixture/config.hpp.in": None,
        }
    )
    p.configure()
    out = assert_same_update(p)
    assert b"config\tsource/a.cpp\t-\n" in out


def test_root_through_symlink(project, tmp_path):
    p = project("tidy/basic")
    link = tmp_path / "fx-link"
    os.symlink(p.root, link)
    p.configure(source=link)
    assert_same_update(p, build=link / "build", root=p.root)


def test_dotdot_across_symlink_stops(project):
    p = project("tidy/basic")
    p.write(
        {
            "other/deep/.keep": "",
            "other/w.hpp": "#pragma once\ninline int w() { return 31; }\n",
            "source/c.cpp": '#include "fixture/lnk/../w.hpp"\nint c() { return w(); }\n',
        }
    )
    os.symlink("../../other/deep", p.root / "include/fixture/lnk")
    p.configure()
    o, q = update_both(p)
    assert o.returncode != 0 and q.returncode != 0
    assert (
        b"which this script reads as" in o.stderr or b"which is not a file" in o.stderr
    ), o.stderr.decode()
    assert diagnostics(q.stderr) == diagnostics(o.stderr)


@pytest.mark.parametrize("in_git", [False, True])
def test_unfilled_template_stops(project, in_git):
    # In a git checkout the untracked-file check reads the templates first,
    # and must leave the stop to the NOLINT scan, as the original does.
    p = project("tidy/basic")
    p.write({"include/fixture/nofill.h.in": "#pragma once\n"})
    if in_git:
        (p.root / ".gitignore").write_text("build/\n")
        git_init(p.root, p.env)
    p.configure()
    assert_both_stop(p, b"has no filled-in header", b"has no filled-in header")


def test_response_file_stops(project):
    p = project("tidy/basic")
    p.write(
        {
            "flags.rsp": "-DFROM_RSP=1\n",
            "extra.cmake": 'target_compile_options(fixture PRIVATE "@${CMAKE_SOURCE_DIR}/flags.rsp")\n',
        }
    )
    p.configure()
    assert_both_stop(
        p,
        b"the compile command above reads a response file",
        b"a compile command reads a response file",
    )


@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the original's reading of a NUL byte is macOS awk's",
)
def test_nul_byte(project):
    p = project("tidy/basic")
    p.write(
        {
            "source/c.cpp": b"// NOLINTBEGIN(readability-magic-numbers): a NUL byte follows\n// a\0b\nint c() { return 8080; }\n// NOLINTEND(readability-magic-numbers)\n",
        }
    )
    p.configure()
    assert_same_update(p)


@pytest.mark.skipif(
    sys.platform != "darwin",
    reason="the port follows a link loop as macOS's find -L does",
)
def test_symlink_loop(project):
    # Links back to the directory they are in and to its parent: macOS's
    # find -L passes over both, so each directive is keyed once.
    p = project("tidy/basic")
    os.symlink(".", p.root / "include/fixture/self")
    os.symlink("..", p.root / "include/fixture/up")
    p.configure()
    out = assert_same_update(p)
    assert b"nolint\tinclude/fixture/self/" not in out
    assert b"nolint\tinclude/fixture/up/" not in out


def test_base_tree_without_configuration(project, tmp_path):
    base = project("tidy/basic", name="base")
    base.write(
        {
            ".cxx-check-hooks.toml": None,
            "source/c.cpp": "int* c() { return 0; }  // NOLINT(modernize-use-nullptr): base only\n",
        }
    )
    cur = project("tidy/basic", name="current")
    cur.write({"source/b.cpp": "int b() { return 77; }\n"})
    base.configure()
    o = base.oracle_tidy(
        "--update",
        "--baseline",
        tmp_path / "oracle.txt",
        "--root",
        base.root,
        base.root / "build",
    )
    q = cur.port_tidy(
        "--update",
        "--baseline",
        tmp_path / "port.txt",
        "--root",
        base.root,
        base.root / "build",
    )
    assert o.returncode == 0, o.stderr.decode()
    assert q.returncode == 0, q.stderr.decode()
    assert body(tmp_path / "port.txt") == body(tmp_path / "oracle.txt")
    assert b"base only" in (tmp_path / "port.txt").read_bytes()


# --- A fake runner, so that both read the same crafted output ----------------

FAKE_TIDY = (
    "#!/bin/sh\necho 'LLVM (http://llvm.org/):'\necho '  LLVM version {version}'\n"
)
FAKE_RUNNER = "#!/bin/sh\ncat {raw}\nexit {status}\n"


def fake(p, raw: str, status: int = 0, version: str = "23.1.4"):
    d = p.tmp / "fakebin"
    (p.tmp / "raw.txt").write_bytes(raw.replace("{root}", str(p.root)).encode())
    write_script(d / "clang-tidy", FAKE_TIDY.format(version=version))
    write_script(
        d / "run-clang-tidy", FAKE_RUNNER.format(raw=p.tmp / "raw.txt", status=status)
    )
    env = dict(p.env)
    env["CLANG_TIDY"] = str(d / "clang-tidy")
    return env


def header(p, name, llvm23=False):
    path = f"{p.root}/source/{name}"
    # LLVM 23 quotes the source as shlex.quote does, which leaves a path of
    # safe characters as it is.
    return (
        f"[1/2][0.1s] {sys.executable} clang-tidy -p=x {path}"
        if llvm23
        else f"[1/2] clang-tidy -p=x {path}"
    )


RAW_CASES = {
    "llvm21": lambda p: (
        "Running clang-tidy for 2 files out of 2 in compilation database ...\n"
        f"{header(p, 'a.cpp')}\n"
        f"{p.root}/source/a.cpp:5:14: warning: statement should be inside braces [readability-braces-around-statements]\n"
        "    5 |   if (x > 0) return util_answer();\n      |              ^\n"
        f"{p.root}/source/a.cpp:3:1: warning: a message that\nspans [lines] here [readability-magic-numbers,cppcoreguidelines-avoid-magic-numbers]\n"
        f"{p.root}/source/a.cpp:3:1: note: this fix will not be applied\n"
        f"{p.root}/source/a.cpp:2:1: warning: empty line below [readability-magic-numbers]\n"
        "Suppressed 12 warnings (10 in non-user code, 2 NOLINT).\n"
        f"{header(p, 'b.cpp')}\n"
        f"{p.root}/source/b.cpp:3:30: warning: 99 is a magic number [readability-magic-numbers]\n"
        "Suppressed 1 warnings (1 NOLINT).\n"
    ),
    "llvm23": lambda p: (
        "Running clang-tidy in 4 threads for 2 files out of 2 in compilation database ...\n"
        f"{header(p, 'a.cpp', True)}\n"
        "[1/1] (1/2) Processing file " + f"{p.root}/source/a.cpp.\n"
        "Suppressed 3 warnings (3 NOLINT).\n"
        "[1/1] (2/2) Processing file " + f"{p.root}/source/a.cpp.\n"
        "Suppressed 5 warnings (5 NOLINT).\n"
        f"{header(p, 'b.cpp', True)}\n"
        f"../source/../include/fixture/util.hpp:4:35: warning: 42 is a magic number [readability-magic-numbers]\n"
    ),
}


@pytest.mark.parametrize("name", sorted(RAW_CASES))
def test_crafted_output(project, name):
    p = project("tidy/basic")
    p.write(
        {
            "source/a.cpp": "int a();\n\nint a() { return 1; }\nint x;\nint y() { if (1) return 2; return 3; }\n"
        }
    )
    p.configure()
    env = fake(p, RAW_CASES[name](p))
    assert_same_update(p, env=env)


STOP_CASES = {
    "no-check-list": (
        "Running clang-tidy for 2 files out of 2\n[1/2] x {a}\n{root}/source/a.cpp:1:1: warning: no list here\n",
        b"has no [checks] list",
    ),
    "count-mismatch": (
        "Running clang-tidy for 1 files out of 2\n[1/2] x {a}\n[2/2] x {b}\n",
        b"analyzed 1 files, but 2 sources",
    ),
    "unknown-header": (
        "Running clang-tidy for 2 files out of 2\n[1/2] x {root}/source/zzz.cpp\n",
        b"could not attribute",
    ),
    "missing-header": (
        "Running clang-tidy for 2 files out of 2\n[1/2] x {a}\n",
        b"could not attribute",
    ),
}


@pytest.mark.parametrize("name", sorted(STOP_CASES))
def test_crafted_output_stops(built, name):
    p = built
    raw, says = STOP_CASES[name]
    raw = raw.replace("{a}", f"{p.root}/source/a.cpp").replace(
        "{b}", f"{p.root}/source/b.cpp"
    )
    env = fake(p, raw)
    o, q = update_both(p, env=env)
    assert o.returncode != 0 and says in o.stderr, o.stderr.decode()
    assert q.returncode != 0 and says in q.stderr, q.stderr.decode()


@pytest.mark.skipif(
    not os.environ.get("CXX_CHECK_HOOKS_TEST_CLANG_TIDY"),
    reason="CXX_CHECK_HOOKS_TEST_CLANG_TIDY names no other clang-tidy",
)
def test_other_clang_tidy(built):
    other = os.environ["CXX_CHECK_HOOKS_TEST_CLANG_TIDY"]
    here = os.path.dirname(other)
    assert any(
        os.access(os.path.join(here, r), os.X_OK)
        for r in ("run-clang-tidy", "run-clang-tidy.py")
    )
    p = built
    env = dict(p.env)
    env["CLANG_TIDY"] = other
    out = assert_same_update(p, env=env)
    major = (
        sh([other, "--version"], p.root, env)
        .stdout.split(b"LLVM version ", 1)[1]
        .split(b".")[0]
    )
    assert out.split(b"\n")[1].startswith(b"version\tLLVM version " + major + b".")


def test_port_alone_refuses_untracked_behind_symlink(project):
    p = project("tidy/basic")
    p.write({"real/tracked.hpp": "#pragma once\n"})
    os.symlink("../../real", p.root / "include/fixture/link")
    git_init(p.root, p.env)
    p.write({"real/untracked.hpp": "#pragma once\n"})
    p.configure()
    q = p.port_tidy(
        "--update", "--baseline", p.tmp / "port.txt", "--root", p.root, p.root / "build"
    )
    assert q.returncode != 0
    assert b"--update would record files git does not track" in q.stderr
    assert b"include/fixture/link/untracked.hpp" in q.stderr
    assert b"tracked.hpp\n" not in q.stderr.replace(b"untracked.hpp", b"")


def test_port_alone_counts_unbuilt_cc(project):
    p = project("tidy/basic")
    p.write({"source/unbuilt.cc": "int unbuilt() { return 0; }\n"})
    p.configure()
    q = p.port_tidy(
        "--update", "--baseline", p.tmp / "port.txt", "--root", p.root, p.root / "build"
    )
    assert (
        q.returncode != 0
        and b"so they would not be analyzed" in q.stderr
        and b"unbuilt.cc" in q.stderr
    )


def test_no_fixture_is_ignored():
    """No fixture file falls under the repository's .gitignore."""
    from conftest import REPO

    ignored = sh(
        [
            "git",
            "ls-files",
            "--others",
            "--ignored",
            "--exclude-standard",
            "tests/fixtures",
        ],
        REPO,
        dict(os.environ),
    ).stdout
    assert ignored == b"", ignored.decode()
    assert shutil.which("git")


TEXT_VARIANTS = {
    "nested-blocks": (
        b"// NOLINTBEGIN(readability-magic-numbers): outer\n"
        b"int n1() { return 11; }\n"
        b"// NOLINTBEGIN(modernize-use-nullptr): inner\n"
        b"int* n2() { return 0; }\n"
        b"// NOLINTEND(modernize-use-nullptr)\n"
        b"int n3() { return 33; }\n"
        b"// NOLINTEND(readability-magic-numbers)\n"
    ),
    "crlf": b"// NOLINTBEGIN(readability-magic-numbers): crlf\r\nint r1() { return 21; }\r\n// NOLINTEND(readability-magic-numbers)\r\nint* r2() { return 0; }  // NOLINT(modernize-use-nullptr): crlf line\r\n",
    "lone-cr": b"// NOLINTBEGIN(readability-magic-numbers): a lone CR inside a line\nint l1() { return 41; } /* a\rb */\n// NOLINTEND(readability-magic-numbers)\n",
}


@pytest.mark.parametrize("name", sorted(TEXT_VARIANTS))
def test_text_variant(project, name):
    p = project("tidy/basic")
    p.write({"source/c.cpp": TEXT_VARIANTS[name]})
    p.configure()
    assert_same_update(p)


MALFORMED = (
    "int a1() { return 1; }  // NOLINT(readability-magic-numbers) NOLINT(x-y): twice\n"
    "int a2() { return 2; }  // NOLINT: no checks\n"
    "int a3() { return 3; }  /// NOLINT(readability-magic-numbers): three slashes\n"
    "// NOLINT(readability-magic-numbers): no code before\n"
    "int a4(); // NOLINTNEXTLINE(readability-magic-numbers): not alone\n"
    "// NOLINTEND(readability-magic-numbers)\n"
    "// NOLINTBEGIN(readability-magic-numbers): opened\n"
    "// NOLINTEND(modernize-use-nullptr)\n"
    "// NOLINTEND(readability-magic-numbers): with a reason\n"
    "int a5() { return 5; }  // NOLINT(readability-magic-numbers)\n"
    "int a6() { return 6; }  // NOLINT(readability-magic-numbers): 1 starts with a digit\n"
    "/* open */ // NOLINT(readability-magic-numbers): only comments before\n"
    "// NOLINTBEGIN(modernize-use-nullptr): never closed\n"
)


def test_malformed_directives(project):
    p = project("tidy/basic")
    p.write({"source/c.cpp": MALFORMED})
    p.configure()
    o, q = update_both(p)
    assert o.returncode != 0 and b"malformed NOLINT directives" in o.stderr, (
        o.stderr.decode()
    )
    assert q.returncode != 0

    # The pointer to the accepted forms names each script's own document.
    def entries(stderr):
        return [x for x in diagnostics(stderr) if not x.startswith(b"  see ")]

    assert entries(q.stderr) == entries(o.stderr)
    assert len(entries(o.stderr)) >= 12


def test_preset_written_after_configure_stops(project):
    p = project("tidy/basic")
    build = p.configure()
    stamp = build / "CMakeFiles" / "cmake.check_cache"
    p.write({"CMakePresets.json": '{"version": 5, "configurePresets": []}\n'})
    later = stamp.stat().st_mtime + 5
    os.utime(p.root / "CMakePresets.json", (later, later))
    assert_both_stop(p, b"was written after", b"was written after")


def test_build_from_another_tree_stops(project, tmp_path):
    p = project("tidy/basic")
    other = project("tidy/basic", name="other")
    build = other.configure()
    o, q = update_both(p, build=build)
    assert o.returncode != 0 and b"was configured from" in o.stderr, o.stderr.decode()
    assert q.returncode != 0 and b"was configured from" in q.stderr, q.stderr.decode()


def test_update_drops_a_quoted_editor_file(committed):
    p = committed
    p.write({"include/fixture/ü.h~": "", "source/é.swp": ""})
    assert_same_update(p)


def test_editor_named_filled_in_header_is_not_scanned(project):
    p = project("tidy/basic")
    nolint = "inline int s() { return 6; }  // NOLINT(readability-magic-numbers): s\n"
    p.write(
        {
            "include/fixture/s.swp.in": nolint,
            "extra.cmake": "configure_file(include/fixture/s.swp.in ${CMAKE_BINARY_DIR}/include/fixture/s.swp)\n",
        }
    )
    p.configure()
    assert b"fixture/s.swp\t" not in assert_same_update(p)


def test_source_directory_that_is_a_link(project):
    # The source count does not descend through the link, so an unbuilt file
    # behind it stops neither.
    p = project("tidy/basic")
    (p.root / "source").rename(p.root / "real")
    os.symlink("real", p.root / "source")
    p.write({"real/sub/unbuilt.cpp": "int unbuilt() { return 0; }\n"})
    p.configure()
    assert_same_update(p)


def test_git_warning_on_stderr_is_not_a_file(committed):
    p = committed
    assert_same_update(p, env=fake_git(p, "echo 'warning: from git' >&2"))


def test_failing_untracked_listing_stops_update(committed):
    p = committed
    env = fake_git(p, 'case "$*" in *"ls-files --others"*) exit 3;; esac')
    o, q = update_both(p, env=env)
    assert o.returncode != 0 and not (p.tmp / "oracle.txt").exists()
    assert q.returncode != 0 and not (p.tmp / "port.txt").exists()


@needs_permissions
@pytest.mark.parametrize("in_git", [False, True])
@pytest.mark.parametrize("mode", [0o000, 0o311])
@pytest.mark.parametrize("where", ["include/fixture", "source"])
def test_unreadable_directory_stops(project, where, mode, in_git):
    p = project("tidy/basic")
    p.write({f"{where}/locked/x.hpp": "#pragma once\n"})
    if in_git:
        (p.root / ".gitignore").write_text("build/\n")
        git_init(p.root, p.env)
    p.configure()
    locked = p.root / where / "locked"
    with permissions(locked, mode):
        assert_both_stop(p, b"Permission denied", b"cannot read")
        assert str(locked).encode() in p.port_tidy("build").stderr
        assert not (p.tmp / "port.txt").exists()


@needs_permissions
def test_unreadable_file_stops(project):
    p = project("tidy/basic")
    p.write({"include/fixture/locked.hpp": "#pragma once\n"})
    p.configure()
    with permissions(p.root / "include/fixture/locked.hpp", 0):
        assert_both_stop(p, b"locked.hpp", b"cannot read ")
        assert b"Traceback" not in p.port_tidy("build").stderr


def test_links_to_nothing_are_passed_over(project):
    p = project("tidy/basic")
    for d in ("include/fixture", "source"):
        os.symlink("gone", p.root / d / "dangling")
    p.configure()
    assert_same_update(p)


@needs_permissions
@pytest.mark.parametrize("link", ["l.hpp", "dir"])
def test_port_alone_stops_on_a_link_it_may_not_follow(project, link):
    p = project("tidy/basic")
    p.write({"locked/sub/x.hpp": "#pragma once\n"})
    target = "../../locked/sub/x.hpp" if link == "l.hpp" else "../../locked/sub"
    os.symlink(target, p.root / "include/fixture" / link)
    p.configure()
    with permissions(p.root / "locked", 0):
        q = p.port_tidy("build")
        assert q.returncode == 1 and b"cannot read" in q.stderr, q.stderr.decode()
        assert f"include/fixture/{link}: Permission denied".encode() in q.stderr


def path_without(p, *names) -> str:
    """A PATH holding every tool of p's, but for those of names."""
    d = p.tmp / "farm"
    d.mkdir()
    for entry in p.env["PATH"].split(os.pathsep):
        if os.path.isdir(entry):
            for tool in os.listdir(entry):
                if tool not in names and not os.path.lexists(d / tool):
                    (d / tool).symlink_to(os.path.join(entry, tool))
    return str(d)


@pytest.mark.parametrize("in_git", [False, True])
def test_no_git_by_hand(project, in_git):
    p = project("tidy/basic")
    (p.root / ".gitignore").write_text("build/\n")
    if in_git:
        git_init(p.root, p.env)
    p.configure()
    env = dict(p.env, PATH=path_without(p, "git"))
    assert_same_update(p, env=env)
    for mode in ([], ["--check", "--baseline", p.tmp / "oracle.txt"]):
        q = p.port_tidy(*mode, "build", env=env)
        assert q.returncode == 0, q.stderr.decode()
    q = p.port_tidy("build", env=dict(env, PRE_COMMIT="1"))
    o = p.oracle_tidy("--root", p.root, "build", env=dict(env, PRE_COMMIT="1"))
    assert diagnostics(q.stderr) == diagnostics(o.stderr)
    assert q.returncode == o.returncode == 1
    assert b"git status failed, so whether the working tree is HEAD" in q.stderr


def test_port_alone_stops_on_a_git_that_cannot_be_started(committed):
    p = committed
    d = p.tmp / "broken"
    write_script(d / "git", "#!/no/such/interpreter\n")
    # A shell, and so the hook, passes such a file over for a later git.
    env = dict(p.env, PATH=f"{d}{os.pathsep}{path_without(p, 'git')}")
    for mode in ([], ["--update", "--baseline", p.tmp / "port.txt"]):
        q = p.port_tidy(*mode, "build", env=env)
        assert q.returncode == 1 and b"git could not be started" in q.stderr, q
        assert b"the interpreter its first line names may be missing" in q.stderr
    assert not (p.tmp / "port.txt").exists()


def test_another_environments_py_runner(built):
    # A run-clang-tidy.py beside another clang-tidy runs as its first line
    # says, as the original runs it; under this Python this one is no Python.
    p = built
    home = importlib.metadata.distribution("clang-tidy").locate_file(
        "clang_tidy/data/bin"
    )
    d = p.tmp / "other"
    write_script(d / "clang-tidy", f'#!/bin/sh\nexec {home}/clang-tidy "$@"\n')
    write_script(
        d / "run-clang-tidy.py",
        f'#!/bin/sh\nexec {sys.executable} {home}/run-clang-tidy.py "$@"\n',
    )
    assert_same_update(p, env=dict(p.env, CLANG_TIDY=str(d / "clang-tidy")))
    first = dict(p.env, PATH=f"{d}{os.pathsep}{p.env['PATH']}")
    assert_same_update(p, env=first)


def submodule_of(p, name, files):
    """A repository of files, to be a submodule of p."""
    sub = p.tmp / name
    write_files(sub, files)
    git_init(sub, p.env)
    return sub


def update_and_hook(p, root=None):
    """--update, and then the hook's check of the clean tree, with the port."""
    build = p.root / "build"
    root = root or p.root
    base = p.tmp / "port.txt"
    u = p.port_tidy("--update", "--baseline", base, "--root", root, build)
    h = p.port_tidy(
        "--baseline", base, "--root", root, build, env=dict(p.env, PRE_COMMIT="1")
    )
    return u, h


def accept(p, root=None):
    for r in update_and_hook(p, root):
        assert r.returncode == 0, r.stderr.decode()


def flags(p, name, root=None):
    for r in update_and_hook(p, root):
        assert r.returncode == 1, r.stdout.decode()
        assert name in r.stderr.decode(), r.stderr.decode()


@pytest.mark.parametrize("git_is_a_directory", [False, True])
@pytest.mark.parametrize("depth", [1, 2])
def test_port_alone_submodule_under_a_read_directory(
    project, depth, git_is_a_directory
):
    p = project("tidy/basic")
    inner = submodule_of(p, "inner", {"include/i.hpp": "#pragma once\n"})
    dep = submodule_of(p, "dep", {"include/d.hpp": "#pragma once\n"})
    (p.root / ".gitignore").write_text("build/\n*.ign\n")
    git_init(p.root, p.env)
    if depth == 2:
        sh(["git", "submodule", "add", "-q", inner, "sub"], dep, p.env)
        sh(["git", "commit", "-q", "-m", "sub"], dep, p.env)
    if git_is_a_directory:
        sh(["git", "clone", "-q", dep, "include/dep"], p.root, p.env)
    sh(["git", "submodule", "add", "-q", dep, "include/dep"], p.root, p.env)
    update = ["git", "submodule", "update", "-q", "--init", "--recursive"]
    sh(update, p.root, p.env)
    sh(["git", "commit", "-q", "-m", "dep"], p.root, p.env)
    assert (p.root / "include/dep/.git").is_dir() == git_is_a_directory
    # A directive in git's own files is none of the analysis's.
    if git_is_a_directory:
        (p.root / "include/dep/.git/description").write_text("Add NOLINT\n")
    p.configure()
    accept(p)
    nested = "include/dep/sub/include" if depth == 2 else "include/dep/include"
    for name in ("stray.hpp", "stray.ign"):
        p.write({f"{nested}/{name}": "#pragma once\n"})
        flags(p, f"{nested}/{name}")
        (p.root / nested / name).unlink()


def test_port_alone_filled_in_header_behind_a_tracked_link(project):
    p = project("tidy/basic")
    os.symlink("../build/include", p.root / "include/gen")
    (p.root / ".gitignore").write_text("build/\n")
    git_init(p.root, p.env)
    p.configure()
    accept(p)


def test_port_alone_root_below_its_repository_with_a_link_out_of_it(project):
    p = project("tidy/basic")
    shared = p.tmp / "shared"
    shared.mkdir()
    (shared / "s.hpp").write_text("#pragma once\n")
    os.symlink("../../shared", p.root / "include/shared")
    (p.tmp / ".gitignore").write_text("build/\noracle-repo/\ngitconfig\n*.txt\n")
    # The project is the git top level, which holds the configuration.
    (p.root / ".cxx-check-hooks.toml").rename(p.tmp / ".cxx-check-hooks.toml")
    git_init(p.tmp, p.env)
    p.configure()
    accept(p)
    (shared / "stray.hpp").write_text("#pragma once\n")
    u, _ = update_and_hook(p)
    assert u.returncode == 1 and b"include/shared/stray.hpp" in u.stderr


@pytest.mark.parametrize("ext", ["hpp", "ign"])
@pytest.mark.parametrize("where", ["read", "link", "link-out"])
def test_port_alone_untracked_and_ignored_files_are_flagged(project, where, ext):
    p = project("tidy/basic")
    target = {
        "read": p.root / "include/fixture",
        "link": p.root / "real",
        "link-out": p.tmp / "outside",
    }[where]
    target.mkdir(exist_ok=True)
    (p.root / "real").mkdir(exist_ok=True)
    (p.root / "real/t.hpp").write_text("#pragma once\n")
    if where != "read":
        os.symlink(target, p.root / "include/fixture/link")
    (p.root / ".gitignore").write_text("build/\n*.ign\n")
    git_init(p.root, p.env)
    p.configure()
    (target / f"stray.{ext}").write_text("#pragma once\n")
    name = f"stray.{ext}" if where == "read" else f"link/stray.{ext}"
    flags(p, f"include/fixture/{name}")


@pytest.mark.parametrize("target", ["real/u.hpp", "real/i.ign"])
def test_port_alone_tracked_file_link_does_not_vouch_for_its_target(project, target):
    p = project("tidy/basic")
    os.symlink(f"../../{target}", p.root / "include/fixture/l.hpp")
    (p.root / ".gitignore").write_text("build/\n*.ign\n")
    git_init(p.root, p.env)
    p.write({target: "#pragma once\n"})
    p.configure()
    u, _ = update_and_hook(p)
    assert u.returncode == 1 and b"include/fixture/l.hpp" in u.stderr


def test_port_alone_untracked_hard_link_behind_a_directory_link(project):
    p = project("tidy/basic")
    p.write({"real/t.hpp": "#pragma once\n"})
    os.symlink("../../real", p.root / "include/fixture/link")
    (p.root / ".gitignore").write_text("build/\n")
    git_init(p.root, p.env)
    p.configure()
    os.link(p.root / "real/t.hpp", p.root / "real/hard.hpp")
    flags(p, "include/fixture/link/hard.hpp")


@pytest.mark.skipif(sys.platform != "darwin", reason="needs names in any letter case")
def test_port_alone_root_in_another_letter_case(committed):
    p = committed
    (p.root / ".gitignore").write_text("build/\n")
    sh(["git", "add", "-A"], p.root, p.env)
    sh(["git", "commit", "-q", "-m", "ignore"], p.root, p.env)
    accept(p, root=p.tmp / "FX")


def test_port_alone_template_directory_outside_read(project):
    p = project("tidy/basic")
    p.write(
        {
            "tmpl/t.hpp.in": "#pragma once\ninline int t() { return 3; }  // NOLINT(readability-magic-numbers): t\n",
            "extra.cmake": "configure_file(tmpl/t.hpp.in ${CMAKE_BINARY_DIR}/tmpl/t.hpp)\n",
        }
    )
    toml = p.root / ".cxx-check-hooks.toml"
    toml.write_text(
        toml.read_text().replace(
            'template-dirs = ["include"]', 'template-dirs = ["include", "tmpl"]'
        )
    )
    p.configure()
    q = p.port_tidy(
        "--update", "--baseline", p.tmp / "port.txt", "--root", p.root, "build"
    )
    assert q.returncode == 0, q.stderr.decode()
    out = (p.tmp / "port.txt").read_bytes()
    assert b"<build>/tmpl/t.hpp" in out and b"\ttmpl/t.hpp.in\t" in out


def test_user_preset_written_after_configure_stops(project):
    p = project("tidy/basic")
    build = p.configure()
    stamp = build / "CMakeFiles" / "cmake.check_cache"
    name = "CMakeUserPresets.json"
    p.write({name: '{"version": 5, "configurePresets": []}\n'})
    later = stamp.stat().st_mtime + 5
    os.utime(p.root / name, (later, later))
    assert_both_stop(p, b"CMakeUserPresets.json was written", b"was written after")


def test_database_entry_that_spells_the_root_through_a_link(project):
    # The baseline's selection reads the entry as spelled, the search for the
    # compiler's directories by its resolved path.
    p = project("tidy/basic")
    p.configure()
    os.symlink(p.root, p.tmp / "alias")
    db = p.root / "build/compile_commands.json"
    cmake = write_script(
        p.tmp / "cmake",
        f'#!/bin/sh\n{shutil.which("cmake")} "$@" || exit\n'
        f"{sys.executable} - <<'EOF'\n"
        "import json\n"
        f"p={str(db)!r}; e=json.load(open(p))\n"
        f"x=dict(e[0], file={str(p.tmp / 'alias/source/a.cpp')!r}, command=e[0]['command']+' -DOTHER')\n"
        "json.dump(e+[x], open(p,'w'), indent=0)\n"
        "EOF\n",
    )
    cache = p.root / "build/CMakeCache.txt"
    for run in (p.oracle_tidy, p.port_tidy):
        # CMake writes its own path back on every run.
        lines = [
            f"CMAKE_COMMAND:INTERNAL={cmake}" if x.startswith("CMAKE_COMMAND:") else x
            for x in cache.read_text().splitlines()
        ]
        cache.write_text("\n".join(lines) + "\n")
        r = run("--root", p.root, "build")
        assert r.returncode == 1 and b"with different options" in r.stderr, r

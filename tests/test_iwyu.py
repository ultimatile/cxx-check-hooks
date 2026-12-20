"""The iwyu hook against the original iwyu-check.py, on a tree of the shape
that script reads, and the hook's own guards."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys

import pytest
from conftest import (
    ORACLE,
    commit_more,
    fake_git,
    first_on_path,
    git_init,
    need,
    needs_permissions,
    permissions,
    sh,
    skip_unless_required,
    stops,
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


# A header that passes but for dep.imp, which maps what it includes.
THING = {
    "include/tcapi/thing.h": '#pragma once\n#include "dep/private.hpp"\n\ninline int y(const Thing& t) { return t.y; }\n'
}
DEP = '[{"include": ["\\"dep/private.hpp\\"", "private", "<dep/public.hpp>", "public"]}]\n'


def ref(name):
    return json.dumps([{"ref": name}])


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


# A header that includes a private header the map-headers table maps.
INTERNAL = {
    "include/tcapi/internal.h": '#pragma once\n#include "Tensor.hpp"\n\ninline int x(const Tensor& t) { return t.x; }\n'
}


def failing(q):
    """The headers that fail, as the hook heads their reports."""
    return [x for x in verdict(q)[1] if x.startswith("== ")]


def without_table(text):
    """The text of the fixture's configuration without its map-headers table."""
    return text[: text.index("[[iwyu.map-headers]]")]


def test_generated_mapping_decides_the_verdict(tree):
    commit(tree, INTERNAL)
    o, q = oracle(tree), tree.port_iwyu()
    assert o.returncode == 1 and verdict(q) == verdict(o)
    cfg = tree.root / ".cxx-check-hooks.toml"
    text = cfg.read_text()
    (tree.tmp / "nomap.toml").write_text(without_table(text))
    # Without the mapping the verdicts swap: the direct include of the
    # internal header passes, and the header using it through <cytnx.hpp> fails.
    without = tree.port_iwyu("--config", str(tree.tmp / "nomap.toml"))
    assert failing(q) == ["== include/tcapi/internal.h"]
    assert failing(without) == ["== include/tcapi/uses_cytnx.h"]


def give_cytnx(tree, lines):
    """Commits INTERNAL and a CMakeLists.txt in which lines give the target
    the directory of the map-headers table, CYTNX."""
    text = (tree.root / "CMakeLists.txt").read_text()
    assert text.count(" external/Cytnx/include ") == 1
    text = text.replace(" external/Cytnx/include ", " ") + lines
    commit(tree, {**INTERNAL, "CMakeLists.txt": text})


CYTNX = "${CMAKE_SOURCE_DIR}/external/Cytnx/include"
UPPER = "${CMAKE_SOURCE_DIR}/external/CYTNX/include"
LINK = "${CMAKE_SOURCE_DIR}/link"


def options(*args):
    given = " ".join(f'"SHELL:{a}"' for a in args)
    return f"target_compile_options(tcapi PRIVATE {given})\n"


# Ways a build can give the directory, each with the lines of its CMakeLists.txt,
# the options its compile commands then hold, and whether CPLUS_INCLUDE_PATH, which
# makes it a system directory, names it too.
WAYS = {
    "-I": (options(f"-I{CYTNX}"), ["-I"], False),
    "SYSTEM": (
        "target_include_directories(tcapi SYSTEM PRIVATE external/Cytnx/include)\n",
        ["-isystem "],
        False,
    ),
    "-idirafter": (options(f"-idirafter {CYTNX}"), ["-idirafter "], False),
    "-I and -isystem": (
        options(f"-I{CYTNX}", f"-isystem {CYTNX}"),
        ["-I", "-isystem "],
        False,
    ),
    "-I and joined -isystem": (
        options(f"-I{CYTNX}", f"-isystem{CYTNX}"),
        ["-I", "-isystem"],
        False,
    ),
    "-isystem of a link": (options(f"-isystem {LINK}"), ["-isystem "], False),
    "-iquote of a link and joined -isystem": (
        options(f"-iquote {LINK}", f"-isystem{CYTNX}"),
        ["-iquote ", "-isystem"],
        False,
    ),
    "-isystem in another letter case": (
        options(f"-isystem {UPPER}"),
        ["-isystem "],
        False,
    ),
    "-I and CPLUS_INCLUDE_PATH": (options(f"-I{CYTNX}"), ["-I"], True),
}


@pytest.mark.parametrize("lines, passed, variable", WAYS.values(), ids=WAYS)
def test_generated_mapping_however_the_directory_is_given(
    tree, lines, passed, variable
):
    # The original is not run: it maps "Tensor.hpp" alone, so its verdicts differ
    # where IWYU searches the directory as a system one.
    if UPPER in lines and not (tree.root / "external/CYTNX").exists():
        pytest.skip("the file system tells letter cases apart")
    os.symlink("external/Cytnx/include", tree.root / "link")
    give_cytnx(tree, lines)
    env = dict(tree.env)
    if variable:
        env["CPLUS_INCLUDE_PATH"] = str(tree.root / "external/Cytnx/include")
    q = tree.port_iwyu(env=env)
    out = q.stdout.decode() + q.stderr.decode()
    command = json.loads((tree.root / "build-iwyu/compile_commands.json").read_text())[
        0
    ]["command"]
    found = re.findall(
        r" (-I|-iquote |-isystem ?|-idirafter )/\S*(?:/external/Cytnx/include|/link)(?= )",
        command,
        re.IGNORECASE,
    )
    assert found == passed, command
    assert failing(q) == ["== include/tcapi/internal.h"], out
    assert "#include <cytnx.hpp>" in out


def test_mapped_header_named_as_a_standard_one(tree):
    # IWYU's own mappings call <vector> public, so mapping that name as private
    # would end it; "vector" is another name.
    sub = tree.root / "external/Cytnx"
    (sub / "include/vector").write_text("#pragma once\n")
    commit_more(sub, tree.env)
    edit_config(tree, ('suffix = ".hpp"', 'suffix = ""'))
    give_cytnx(tree, options(f"-I{CYTNX}"))
    q = tree.port_iwyu()
    assert failing(q) == ["== include/tcapi/internal.h"], q.stdout.decode()


def test_iwyu_that_names_no_search_path(tree):
    d = tree.tmp / "silent"
    real = shutil.which("include-what-you-use")
    write_script(
        d / "include-what-you-use",
        f'#!/bin/sh\necho "$*" >> {d}/log\n{real} "$@" 2>&1 | grep -v "^Search path: "\n',
    )
    q = tree.port_iwyu(env=first_on_path(tree.env, d))
    assert q.returncode == 1, q.stdout.decode()
    assert b"did not say which directories it searches" in q.stderr
    assert "Adding mappings from file" in q.stderr.decode()  # what it printed
    assert "include/tcapi" not in (d / "log").read_text()


def test_mapping_file_decides_the_verdict(tree):
    commit(tree, THING)
    assert tree.port_iwyu().returncode == 0
    decided(with_mappings(tree, "iwyu.imp", "dep.imp"))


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


def with_mappings(tree, *files, args=("--no_fwd_decls",), env=None):
    """Runs the port with these mapping-files and iwyu-args."""
    text = (tree.root / ".cxx-check-hooks.toml").read_text()
    for old, values in (
        ('mapping-files = ["iwyu.imp"]', files),
        ('iwyu-args = ["--no_fwd_decls"]', args),
    ):
        assert old in text
        key = old.split(" =")[0]
        text = text.replace(old, f"{key} = {json.dumps(list(values))}")
    variant = tree.tmp / "variant.toml"
    variant.write_text(text)
    return tree.port_iwyu("--config", str(variant), env=env)


def edit_config(tree, *changes):
    """Replaces, in the fixture's configuration, each old text by its new one."""
    cfg = tree.root / ".cxx-check-hooks.toml"
    text = cfg.read_text()
    for old, new in changes:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    cfg.write_text(text)


def in_submodule(tree, text):
    """Commits sub.imp, holding text, in the submodule."""
    (tree.root / "external/Cytnx/sub.imp").write_text(text)
    commit_more(tree.root / "external/Cytnx", tree.env)


def decided(q):
    """thing.h fails, as it does when dep.imp is read."""
    assert q.returncode == 1 and b"dep/public.hpp" in q.stdout, (
        q.stdout.decode() + q.stderr.decode()
    )
    assert b"IWYU reports errors on the mappings" not in q.stdout


BROKEN = {
    "empty": ("", b"Root element must be an array."),
    "directive": (DEP.replace("include", "inclde", 1), b"Unknown directive 'inclde'."),
    "ref to nothing": (ref("nope.imp"), b"Cannot open mapping file 'nope.imp'"),
    "ref to an empty file": (ref("sub.imp"), b"Root element must be an array."),
    "not text": (
        DEP.replace('", "private"', '", "priv\udce9"'),
        b"Unknown visibility 'priv",
    ),
}


@pytest.mark.parametrize("text, says", BROKEN.values(), ids=BROKEN)
def test_broken_mapping_file(tree, text, says):
    (tree.root / "dep.imp").write_bytes(text.encode(errors="surrogateescape"))
    commit(tree, {**THING, "sub.imp": ""})
    q = with_mappings(tree, "dep.imp")
    out = q.stdout.decode()
    assert q.returncode == 1 and b"Traceback" not in q.stderr, out + q.stderr.decode()
    assert b"IWYU reports errors on the mappings" in q.stdout, out
    # Each of the four headers' runs prints it.
    assert q.stdout.count(says) == 1, out
    assert "== " not in out and "headers failed" not in out
    assert "headers checked" not in out


def test_mapping_error_beside_a_failing_header(tree):
    # With the bracket open IWYU uses what it has read.
    commit(tree, {**THING, "dep.imp": DEP.replace("}]", "}")})
    q = with_mappings(tree, "dep.imp")
    out = q.stdout.decode()
    assert q.returncode == 1 and "== include/tcapi/thing.h" in out
    assert "1 of 4 headers failed" in out
    assert "Could not find closing ]!" in out


def test_mapping_error_lines():
    # IWYU 0.27 gives no position for a file that starts with a line %FOO.
    errors = [
        "<unknown>:0: error: Root element must be an array.",
        "/p/dep.imp:1:2: error: Unknown directive 'x'.",
        "Cannot open mapping file 'x.imp': No such file or directory.",
    ]
    others = [
        "(/p/a.h has correct #includes/fwd-decls)",
        "Warning: No public header found to replace the private header x.h",
        "#include <error.h>  // for error",
    ]
    assert iwyu.mapping_errors("\n".join(others + errors)) == errors


def test_header_that_does_not_parse(tree):
    commit(tree, {"include/tcapi/bad.h": "int x = ;\n"})
    q = tree.port_iwyu()
    assert q.returncode == 1 and b"bad.h:1:9: error: " in q.stdout, q.stdout.decode()
    assert b"IWYU reports errors on the mappings" not in q.stdout


def test_version_mismatch_with_a_mapping_error(tree):
    commit(tree, {"iwyu.imp": ""})
    q = with_config(tree, 'version = "0.27"', 'version = "0.0"')
    assert q.returncode == 1 and b"headers were checked with" in q.stdout
    assert b"IWYU reports errors on the mappings" in q.stdout


@needs_permissions
def test_mapping_file_that_cannot_be_read(tree):
    commit(tree, THING)
    with permissions(tree.root / "dep.imp", 0):
        q = with_mappings(tree, "dep.imp")
    assert q.returncode == 1 and b"IWYU reports errors on the mappings" in q.stdout
    assert b"Cannot open mapping file" in q.stdout and b"dep.imp" in q.stdout


def test_refs(tree):
    in_submodule(tree, DEP)
    (tree.root / "maps").mkdir()
    (tree.root / "maps/beside.imp").write_text(DEP)
    (tree.root / "maps/main.imp").write_text(ref("beside.imp"))
    os.symlink("maps/main.imp", tree.root / "link.imp")
    commit(
        tree,
        {
            **THING,
            "main.imp": ref("dep.imp"),
            "in_sub.imp": ref("external/Cytnx/sub.imp"),
            # Leads to dep.imp only from the directory the sources compile in.
            "from_build.imp": ref("../dep.imp"),
        },
    )
    for f in (
        "main.imp",
        "in_sub.imp",
        "external/Cytnx/sub.imp",
        "from_build.imp",
        "link.imp",
    ):
        decided(with_mappings(tree, f))


def before_the_headers(tree, *files, says, args=("--no_fwd_decls",)):
    """The hook stops, saying so, after one run of IWYU on an empty file."""
    d, env = logged_iwyu(tree)
    q = with_mappings(tree, *files, args=args, env=env)
    err = q.stderr.decode()
    assert q.returncode == 1 and says in err, q.stdout.decode() + err
    log = d / "include-what-you-use.log"
    runs = [x for x in log.read_text().splitlines() if "--version" not in x]
    assert len(runs) == 1 and runs[0].endswith("/empty.h")
    log.unlink()


def test_untracked_refs(tree):
    (tree.tmp / "outside.imp").write_text(DEP)
    in_submodule(tree, DEP)
    os.symlink("u.imp", tree.root / "to_untracked.imp")
    commit(
        tree,
        {
            **THING,
            "main.imp": ref("u.imp"),
            "over.imp": ref("main.imp"),
            "by_link.imp": ref("to_untracked.imp"),
            "by_untracked_link.imp": ref("ul.imp"),
            "out.imp": ref(str(tree.tmp / "outside.imp")),
            "in_sub.imp": ref("external/Cytnx/sub.imp"),
            # IWYU's own mappings make <vector> public, which ends a run that
            # has them before it has read the ref.
            "vector.imp": '[{"include": ["<vector>", "private", "<v.h>", "public"]}, {"ref": "u.imp"}]',
        },
    )
    (tree.root / "u.imp").write_text(DEP)
    os.symlink("dep.imp", tree.root / "ul.imp")
    untracked = "needs u.imp, which git does not track"
    for f in ("main.imp", "over.imp", "by_link.imp"):
        before_the_headers(tree, f, says=untracked)
    before_the_headers(
        tree, "vector.imp", says=untracked, args=("--no_internal_mappings",)
    )
    before_the_headers(
        tree, "by_untracked_link.imp", says="needs ul.imp, which git does not track"
    )
    before_the_headers(tree, "out.imp", says="outside.imp, outside the project")
    edit_config(
        tree,
        ('submodules = ["external/Cytnx"]', "submodules = []"),
        ('dir = "external/Cytnx/include"', 'dir = "dep"'),
        ('to = "<cytnx.hpp>"', 'to = "<dep/public.hpp>"'),
    )
    before_the_headers(
        tree,
        "in_sub.imp",
        says="lies in the submodule external/Cytnx, which `submodules` does not list",
    )


def test_untracked_ref_without_a_table(tree):
    commit(tree, {"main.imp": ref("u.imp")})
    (tree.root / "u.imp").write_text("[]")
    cfg = tree.root / ".cxx-check-hooks.toml"
    cfg.write_text(without_table(cfg.read_text()))
    before_the_headers(tree, "main.imp", says="needs u.imp, which git does not track")


def test_untracked_ref_with_no_header_left(tree):
    commit(tree, {"main.imp": ref("u.imp")})
    (tree.root / "u.imp").write_text("[]")
    for h in (tree.root / "include/tcapi").iterdir():
        h.unlink()
    q = with_mappings(tree, "main.imp")
    assert q.returncode == 0 and b"0 headers checked" in q.stdout, q.stderr.decode()


def test_listing_run_with_a_mapping_to_read_or_write(tree):
    d, env = logged_iwyu(tree)
    log = d / "include-what-you-use.log"
    q = with_mappings(tree, env=env)
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()
    assert log.read_text().count("empty.h") == 1
    # There is nothing to map for a table that lists only the header `to` names,
    # nor without a table.
    cfg = tree.root / ".cxx-check-hooks.toml"
    text = cfg.read_text()
    for left in (text.replace('".hpp"', '"cytnx.hpp"'), without_table(text)):
        log.unlink()
        cfg.write_text(left)
        q = with_mappings(tree, env=env)
        assert failing(q) == ["== include/tcapi/uses_cytnx.h"], q.stderr.decode()
        assert "empty.h" not in log.read_text()


def test_no_listing_run_with_no_header_to_check(tree):
    for h in (tree.root / "include/tcapi").iterdir():
        h.unlink()
    d, env = logged_iwyu(tree)
    q = with_mappings(tree, env=env)
    assert q.returncode == 0 and b"0 headers checked" in q.stdout, q.stderr.decode()
    assert "empty.h" not in (d / "include-what-you-use.log").read_text()


def test_mapping_file_in_iwyu_args(tree):
    commit(tree, THING)
    # IWYU takes the path from the directory the sources compile in.
    for args in (["--mapping_file=dep.imp"], ["-m", "dep.imp"]):
        q = with_mappings(tree, "iwyu.imp", args=args)
        assert q.returncode == 1, q.stdout.decode()
        assert b"Cannot open mapping file 'dep.imp'" in q.stdout
        assert b"IWYU reports errors on the mappings" in q.stdout
    decided(with_mappings(tree, "iwyu.imp", args=["--mapping_file=../dep.imp"]))
    q = with_mappings(tree, "iwyu.imp", args=["--keep", "-my_header.hpp"])
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()


def test_generated_mapping_file_in_iwyu_args(tree):
    commit(tree, THING)
    copy = '  ["cmake", "-E", "copy", "dep.imp", "build-iwyu/gen.imp"],\n'
    edit_config(tree, ("]\nbuild-dir", copy + "]\nbuild-dir"))
    decided(with_mappings(tree, "iwyu.imp", args=["--mapping_file=gen.imp"]))


SIGNALLED = {
    "itself": {"main.imp": ref("main.imp")},
    "each other": {"main.imp": ref("b.imp"), "b.imp": ref("main.imp")},
    "disagree": {
        "main.imp": json.dumps(
            [
                {"include": ['"dep/private.hpp"', v, "<dep/public.hpp>", "public"]}
                for v in ("private", "public")
            ]
        )
    },
    "a pattern": {
        "main.imp": json.dumps(
            [
                {"include": [f, v, "<dep/public.hpp>", "public"]}
                for f, v in (
                    ('@"dep/priv.*"', "private"),
                    ('"dep/private.hpp"', "public"),
                )
            ]
        )
    },
}


@pytest.mark.parametrize("files", SIGNALLED.values(), ids=SIGNALLED)
def test_iwyu_ended_by_a_signal(tree, files):
    commit(tree, {**THING, **files})
    q = with_mappings(tree, "main.imp")
    out = q.stdout.decode()
    assert q.returncode == 1 and "== include/tcapi/thing.h" in out, out
    assert "ended IWYU; a mapping can be the cause," in out, out


def test_no_signal_where_iwyu_exits(tree):
    commit(tree, {"include/tcapi/bad.h": "#pragma once\n#include <vector>\n"})
    for args in (["--no_fwd_decls"], ["--error_always=137"]):
        q = with_mappings(tree, "iwyu.imp", args=args)
        assert q.returncode == 1 and b"ended IWYU" not in q.stdout, q.stdout.decode()


def test_two_public_headers_for_one(tree):
    two = DEP.replace("dep/public.hpp", "dep/other.hpp")
    commit(tree, {**THING, "two.imp": two})
    q = with_mappings(tree, "dep.imp", "two.imp")
    assert q.returncode == 1 and b"ended IWYU" not in q.stdout, q.stdout.decode()


def test_mapping_against_iwyus_own(tree):
    text = '[{"include": ["<vector>", "private", "<v.h>", "public"]}]'
    commit(tree, {"vector.imp": text})
    without = ["--no_internal_mappings"]
    q = with_mappings(tree, "vector.imp", args=without)
    assert b"ended IWYU" not in q.stdout and not q.stderr, q.stdout.decode()
    assert verdict(q) == verdict(with_mappings(tree, args=without))
    q = with_mappings(tree, "vector.imp")
    assert q.returncode == 1 and b"ended IWYU" in q.stdout, q.stdout.decode()


@pytest.mark.parametrize("spelled", ["link", "FX"])
def test_mapping_file_read_by_another_spelling_of_the_checkout(tree, spelled):
    # Built in the root, where IWYU names a ref by PWD's spelling of the root.
    if spelled == "link":
        os.symlink(tree.root, tree.tmp / "link")
    elif not (tree.tmp / "FX").exists():
        pytest.skip("the file system tells letter cases apart")
    commit(tree, {"main.imp": ref("dep.imp")})
    edit_config(
        tree,
        ('"-B", "build-iwyu"', '"-B", "."'),
        ('build-dir = "build-iwyu"', 'build-dir = "."'),
    )
    env = dict(tree.env, PWD=str(tree.tmp / spelled))
    q = with_mappings(tree, "main.imp", env=env)
    assert b"does not track" not in q.stderr and b"outside" not in q.stderr
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()


def test_mapping_files_of_another_index(tree):
    in_submodule(tree, "[]")
    commit(tree, {})
    (tree.root / "main.imp").write_text(ref("external/Cytnx/sub.imp"))
    own, other = tree.root / ".git/index", tree.tmp / "other-index"
    shutil.copy(own, other)
    env = dict(tree.env, GIT_INDEX_FILE=str(other))
    sh(["git", "add", "main.imp"], tree.root, env)
    says = b"needs main.imp, which git does not track"
    q = with_mappings(tree, "main.imp", env=env)
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()
    q = with_mappings(tree, "main.imp")
    assert q.returncode == 1 and says in q.stderr
    without = tree.tmp / "without"
    shutil.copy(own, without)
    sh(["git", "add", "main.imp"], tree.root, tree.env)
    q = with_mappings(tree, "main.imp")
    assert q.returncode == 0, q.stdout.decode() + q.stderr.decode()
    q = with_mappings(tree, "main.imp", env=dict(env, GIT_INDEX_FILE=str(without)))
    assert q.returncode == 1 and says in q.stderr


def test_unquoted_map_headers_to(tree):
    q = with_config(tree, 'to = "<cytnx.hpp>"', 'to = "cytnx.hpp"')
    assert q.returncode == 1 and b"`to` is cytnx.hpp" in q.stderr


def test_map_headers_dir_without_headers(tree):
    q = with_config(tree, 'suffix = ".hpp"', 'suffix = ".hh"')
    assert q.returncode == 1 and b"lists no tracked header ending in .hh" in q.stderr
    assert not (tree.root / "build-iwyu").exists()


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
        ('mapping-files = ["iwyu.imp"]', 'mapping-files = [".//iwyu.imp"]'),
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
    commit(tree, {})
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
    return d, first_on_path(tree.env, d)


def test_iwyu_arguments(tree):
    d, env = logged_iwyu(tree)
    assert tree.port_iwyu(env=env).returncode == 0
    runs = [
        x
        for x in (d / "include-what-you-use.log").read_text().splitlines()
        if "--version" not in x
    ]
    # One run says which directories it searches and which mapping files it
    # reads, before the headers.
    listing, *runs = runs
    assert listing.endswith("/empty.h") and "/iwyu.imp -Xiwyu -n" in listing
    assert "-Xiwyu -n -Xiwyu --verbose=6 /" in listing
    assert "/mapping.imp" not in listing
    assert len(runs) == 3
    for run in runs:
        assert run.index("/mapping.imp ") < run.index("/iwyu.imp ")
        assert "--verbose" not in run and " -n " not in run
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
    [(table, headers)] = iwyu.mapped_headers(cfg, tree.root)
    assert table == cfg.map_headers[0]
    assert "Tensor.hpp" in headers and "cytnx.hpp" not in headers

    def mapped(suffix, to):
        # A dir outside any submodule is listed in the project.
        table = config.MapHeaders("dep", suffix, to)
        outside = config.IwyuConfig(
            configure=(), build_dir="b", headers=(), sources=(), map_headers=(table,)
        )
        return iwyu.mapped_headers(outside, tree.root)

    both = mapped(".hpp", "<dep/public.hpp>")
    dep = str(tree.root / "dep")
    os.symlink("dep", tree.root / "link")
    quoted, angled = (dep + "/", False), (str(tree.root / "link"), True)
    above, gone = (str(tree.root), True), (dep + "/gone", True)
    for searched, names in (
        ([], ['"private.hpp"', '"public.hpp"']),
        ([above, gone], ['"private.hpp"', '"public.hpp"']),
        ([above, quoted], ['"private.hpp"', '"public.hpp"']),
        ([above, angled], ["<private.hpp>", "<public.hpp>"]),
        (
            [angled, quoted],
            ['"private.hpp"', "<private.hpp>", '"public.hpp"', "<public.hpp>"],
        ),
    ):
        assert iwyu.mapping_entries(both, tree.root, searched) == [
            {"include": [name, "private", "<dep/public.hpp>", "public"]}
            for name in names
        ]
    # Each table is spelled by its own dir, not by a directory below it.
    tables = [
        (config.MapHeaders(d, ".hpp", "<x.hpp>"), ["sub/a.hpp"])
        for d in ("dep", "source", "include")
    ]
    searched = [(dep, True), (str(tree.root / "include/tcapi"), True)]
    entries = iwyu.mapping_entries(tables, tree.root, searched)
    assert [e["include"][0] for e in entries] == [
        "<sub/a.hpp>",
        '"sub/a.hpp"',
        '"sub/a.hpp"',
    ]
    # A table that lists only the header `to` names is left out.
    assert mapped("public.hpp", "<public.hpp>") == []


def test_search_dirs(capsys):
    output = (
        "Search path: /a (b)/ (system)\nSearch path: /user/ (user)\n"
        "Search path: /c/ (system)\nAdding mappings from file '/m.imp'.\n"
    )
    assert iwyu.search_dirs(output) == [
        ("/a (b)/", True),
        ("/user/", False),
        ("/c/", True),
    ]
    err = stops(capsys, iwyu.search_dirs, "error: unknown argument\n")
    assert "error: unknown argument" in err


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
    env = first_on_path(tree.env, d)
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

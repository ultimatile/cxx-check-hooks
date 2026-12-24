"""compile_options and the include flags, on synthetic databases and a fake
compiler, compared with the vendored system_includes.py where it applies."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import ORACLE, stops, write_script

from cxx_check_hooks import system_includes as si
from cxx_check_hooks import tidy

SEARCH = """clang -cc1 ...
#include "..." search starts here:
#include <...> search starts here:
 /usr/local/include
 {named}
 {builtin}
 /usr/include
 /System/Library/Frameworks (framework directory)
End of search list.
"""


def fake_compiler(tmp: Path) -> Path:
    builtin = tmp / "builtin"
    named = tmp / "named"
    builtin.mkdir()
    named.mkdir()
    return write_script(
        tmp / "cc",
        "#!/bin/sh\n"
        f'case "$1" in -print-file-name=include) echo {builtin}; exit 0;; esac\n'
        f"cat <<'EOF'\n{SEARCH.format(named=named, builtin=builtin)}EOF\n",
    )


def database(tmp: Path, entries) -> Path:
    db = tmp / "compile_commands.json"
    db.write_text(json.dumps(entries))
    return db


def entry(tmp, file, command):
    return {"directory": str(tmp), "file": str(tmp / file), "command": command}


def test_one_option_set(tmp_path):
    (tmp_path / "source").mkdir()
    db = database(
        tmp_path,
        [
            entry(
                tmp_path,
                "source/a.cpp",
                f"c++ -DA -Wall -c {tmp_path}/source/a.cpp -o a.o",
            ),
            entry(
                tmp_path,
                "source/b.cpp",
                f"c++ -DA -Wextra -c {tmp_path}/source/b.cpp -o b.o",
            ),
            entry(tmp_path, "test/t.cpp", "c++ -DOTHER -c test/t.cpp"),
            entry(tmp_path, "source/k.cu", "nvcc -DCUDA -c source/k.cu"),
        ],
    )
    assert si.compile_options(db, tmp_path, ["source"], [".cpp"]) == (
        "c++",
        str(tmp_path),
        ("-DA",),
    )


def test_two_option_sets_stop(tmp_path, capsys):
    db = database(
        tmp_path,
        [
            entry(tmp_path, "source/a.cpp", "c++ -DA -c source/a.cpp"),
            entry(tmp_path, "lib/b.cpp", "c++ -DB -c lib/b.cpp"),
        ],
    )
    assert "compile with different options" in stops(
        capsys, si.compile_options, db, tmp_path, ["source", "lib"], [".cpp"]
    )


def test_no_selected_source_stops(tmp_path, capsys):
    db = database(tmp_path, [entry(tmp_path, "source/k.cu", "nvcc -c source/k.cu")])
    assert "lists no source under" in stops(
        capsys, si.compile_options, db, tmp_path, ["source"], [".cpp", ".cc"]
    )


def test_named_dirs_and_without_isystem():
    opts = [
        "-I/a",
        "-I",
        "/b",
        "-isystem",
        "/c",
        "-iquote",
        "/d",
        "-F/e",
        "-iframeworkwithsysroot",
        "/f",
    ]
    assert si.named_dirs(opts, "/") == {"/a", "/b", "/c", "/d", "/e"}
    assert si.without_isystem(opts) == [
        "-I/a",
        "-I",
        "/b",
        "-iquote",
        "/d",
        "-F/e",
        "-iframeworkwithsysroot",
        "/f",
    ]


def test_spelled_dirs_keeps_spellings():
    every = si.INCLUDE_DIR_OPTIONS
    for option in every:
        assert si.spelled_dirs([option, "../a/./b/"]) == ["../a/./b/"]
        assert si.spelled_dirs([option + "/c"], joined=every) == ["/c"]
    # By default only -I and -F are read joined, and the tidy hook leaves out one.
    assert si.spelled_dirs(["-iframeworkwithsysroot", "/f"], joined=every) != []
    joined = tidy._JOINED_DIR_OPTIONS
    assert si.spelled_dirs(["-iframeworkwithsysroot", "/f"], joined=joined) == []
    assert si.spelled_dirs(["-isystem/c", "-I/a", "-F/b"]) == ["/a", "/b"]
    assert si.spelled_dirs(["-I", "/a", "-I/a", "-I"]) == ["/a", "/a"]


def test_dirs_through_a_link(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")
    opts = ["-I", f"{tmp_path}/link", "-Ilink"]
    assert si.spelled_dirs(opts) == [f"{tmp_path}/link", "link"]
    assert si.named_dirs(opts, str(tmp_path)) == {os.path.realpath(tmp_path / "real")}


def test_flag_sequences_match_the_original(tmp_path):
    cc = fake_compiler(tmp_path)
    named = tmp_path / "named"
    db = database(
        tmp_path,
        [
            {
                "directory": str(tmp_path),
                "file": str(tmp_path / "source/a.cpp"),
                "arguments": [
                    str(cc),
                    "-isystem",
                    str(named),
                    "-I/usr/local/include",
                    "-c",
                    "source/a.cpp",
                ],
            },
        ],
    )
    (tmp_path / "source").mkdir()
    flags = si.system_includes(
        str(cc), str(tmp_path), ["-isystem", str(named), "-I/usr/local/include"]
    )
    assert flags == [
        "-nostdinc++",
        "-nostdlibinc",
        "-isystem",
        str(named),
        "-idirafter",
        "/usr/include",
        "-iframework",
        "/System/Library/Frameworks",
    ]
    tool = si.tool_flags(db, tmp_path, ["source"], [".cpp"])
    original = subprocess.run(
        [
            sys.executable,
            str(ORACLE / "system_includes.py"),
            "--root",
            str(tmp_path),
            str(db),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\n")
    assert tool == [x for x in original if x]
    assert os.path.realpath(str(named)) not in [os.path.realpath(x) for x in tool[2:]]


def test_suffix_is_the_entrys_not_its_link_targets(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "source/impl.inc").write_text("")
    (tmp_path / "source/a.cpp").symlink_to("impl.inc")
    db = database(tmp_path, [entry(tmp_path, "source/a.cpp", "c++ -DA -c x.cpp")])
    assert si.compile_options(db, tmp_path, ["source"], [".cpp"])[2] == ("-DA", "x.cpp")

"""The text functions of the baseline check, against the awk programs they
reproduce. Expected values are written out by hand from the awk's rules."""

from __future__ import annotations

import pytest

from cxx_check_hooks import tidy_text as tt

B, R = b"/b/build/", b"/r/root/"


def test_lines_of_splits_at_lf_only():
    assert tt.lines_of(b"") == []
    assert tt.lines_of(b"a\nb\n") == [b"a", b"b"]
    assert tt.lines_of(b"a\nb") == [b"a", b"b"]
    assert tt.lines_of(b"a\rb\x0cc\n") == [b"a\rb\x0cc"]
    assert tt.lines_of(b"a\r\n") == [b"a\r"]
    assert tt.lines_of(b"a\0b\nc\n") == [b"a", b"c"]


def test_norm():
    assert tt.norm(B + b"include/x.h", B, R) == b"<build>/include/x.h"
    assert tt.norm(R + b"source/a.cpp", B, R) == b"source/a.cpp"
    assert tt.norm(b"/elsewhere/x.h", B, R) == b"/elsewhere/x.h"


@pytest.mark.parametrize(
    "s, expected",
    [
        (b"/r/root/inc", b"<root>/inc"),
        (b"-DP=/r/root", b"-DP=<root>"),
        (b'-DP="/r/root/x"', b'-DP="<root>/x"'),
        (b"-DP=/r/root:/r/root/b", b"-DP=<root>:<root>/b"),
        (b"/r/root2", b"/r/root2"),
        (b"/c/r/root", b"/c/r/root"),
        (b"/b/build/gen", b"<build>/gen"),
    ],
)
def test_rel_boundaries(s, expected):
    assert tt.rel(s, B, R) == expected


def test_trim():
    assert tt.trim(b"\t  x\ty  \r") == b"x y"
    assert tt.trim(b"x\r\r") == b"x\r"


def test_shell_words():
    assert tt.shell_words(b"a 'b c' \"d \\\"e\" f\\ g ''") == [
        b"a",
        b"b c",
        b'd "e',
        b"f g",
        b"",
    ]
    assert tt.shell_words(b"'a\\b'") == [b"a\\b"]
    assert tt.shell_words(b"  x\t y ") == [b"x", b"y"]


@pytest.mark.parametrize(
    "command, options",
    [
        (b"c++ -DA=1 -c x.cpp", b"-DA=1"),
        (b"c++ -D A=1 -U B -std=c++20", b"-D A=1 -U B -std=c++20"),
        (b"c++ -Xclang -include -Xclang /b/build/pch.hxx", b"-include <build>/pch.hxx"),
        (
            b"c++ -Xclang -include-pch -Xclang /b/build/p.pch",
            b"-include-pch <build>/p.pch",
        ),
        (b"c++ -include-pch /b/build/p.pch", b"-include-pch <build>/p.pch"),
        (
            b"c++ -include/r/root/h.h -imacros /r/root/m.h -imacros/r/root/n.h",
            b"-include <root>/h.h -imacros <root>/m.h -imacros <root>/n.h",
        ),
        (b"c++ '-DS=a b'", b'"-DS=a b"'),
        (b"c++ -O2 -c x.cpp", b"-"),
        (b"c++ -include", b"-"),
    ],
)
def test_config_line(command, options):
    assert (
        tt.config_line(R + b"source/x.cpp", command, B, R)
        == b"config\tsource/x.cpp\t" + options
    )


def test_config_line_refuses_response_file():
    with pytest.raises(tt.ResponseFile):
        tt.config_line(R + b"source/x.cpp", b"c++ @flags.rsp -c x.cpp", B, R)


def test_database_entries_unescape_only_quote_and_backslash():
    data = (
        b'[\n{\n  "directory": "/b/build",\n  "command": "c++ -DQ=\\"a\\tb\\\\\\" -c x.cpp",\n'
        b'  "file": "/r/root/source/x.cpp",\n  "output": "x.o"\n}\n]\n'
    )
    assert tt.database_entries(data) == [
        (b"/r/root/source/x.cpp", b'c++ -DQ="a\\tb\\" -c x.cpp', b"/b/build")
    ]


def test_config_mismatch_by_source():
    base = [b"config\ta.cpp\t-DA", b"config\tb.cpp\t-DB", b"config\tgone.cpp\t-DG"]
    cur = [b"config\ta.cpp\t-DA", b"config\tb.cpp\t-DX", b"config\tnew.cpp\t-DN"]
    assert tt.config_mismatch(base, cur) == [
        b"  b.cpp\n    baseline:\n      -DB\n    current:\n      -DX"
    ]


def test_config_mismatch_of_a_line_without_its_fields():
    # As awk does, it reads the missing source as an empty one, which no
    # current source is.
    assert tt.config_mismatch([b"config", b"config\ta.cpp"], []) == []
    assert tt.config_mismatch([b"config\ta.cpp"], [b"config\ta.cpp\t-DA"]) == [
        b"  a.cpp\n    baseline:\n      \n    current:\n      -DA"
    ]


def scan(text: bytes, name: bytes = R + b"source/a.cpp"):
    s = tt.NolintScan(B, R)
    s.scan(name, text)
    return s


def test_nolint_forms():
    s = scan(
        b"int* a() { return 0; }  // NOLINT(modernize-use-nullptr): same line\n"
        b"// NOLINTNEXTLINE(readability-magic-numbers,modernize-use-nullptr): next\n"
        b"  int b() { return 2; }\n"
        b"// NOLINTNEXTLINE(readability-magic-numbers): at the end"
    )
    assert s.errors == []
    assert s.keys == [
        b"nolint\tsource/a.cpp\tint* a() { return 0; }  // NOLINT(modernize-use-nullptr): same line\t-",
        b"nolint\tsource/a.cpp\t// NOLINTNEXTLINE(readability-magic-numbers,modernize-use-nullptr): next\tint b() { return 2; }",
        b"nolint\tsource/a.cpp\t// NOLINTNEXTLINE(readability-magic-numbers): at the end\t-",
    ]
    assert s.checks == [
        b"modernize-use-nullptr",
        b"readability-magic-numbers",
        b"modernize-use-nullptr",
        b"readability-magic-numbers",
    ]


def _hash(lines):
    h = g = 0
    for line in lines:
        for c in line + b"\n":
            h = (h * 257 + c) % 2147483647
            g = (g * 65599 + c) % 2147483629
    return b"#%d-%d" % (h, g)


def test_block_hash_covers_the_lines_between_and_nested_directives():
    inner = [b"// NOLINTBEGIN(b-c): inner", b"x", b"// NOLINTEND(b-c)"]
    s = scan(
        b"\n".join([b"// NOLINTBEGIN(a-b): outer", *inner, b"y", b"// NOLINTEND(a-b)"])
        + b"\n"
    )
    assert s.errors == []
    assert s.keys == [
        b"nolint\tsource/a.cpp\t// NOLINTBEGIN(b-c): inner\t" + _hash([b"x"]),
        b"nolint\tsource/a.cpp\t// NOLINTBEGIN(a-b): outer\t" + _hash([*inner, b"y"]),
    ]


def test_block_hash_drops_one_cr_and_cuts_at_nul():
    crlf = scan(b"// NOLINTBEGIN(a-b): r\r\nx\r\n// NOLINTEND(a-b)\r\n")
    nul = scan(b"// NOLINTBEGIN(a-b): r\nx\0junk\n// NOLINTEND(a-b)\n")
    assert crlf.keys[0].endswith(_hash([b"x"]))
    assert nul.keys[0].endswith(_hash([b"x"]))


def test_generated_header_is_keyed_under_build():
    s = scan(
        b"int* g() { return 0; }  // NOLINT(modernize-use-nullptr): gen\n",
        B + b"include/g.hpp",
    )
    assert s.keys[0].startswith(b"nolint\t<build>/include/g.hpp\t")


@pytest.mark.parametrize(
    "line, error",
    [
        (b"x();  // NOLINT(a-b) NOLINT(c-d): r", b"more than one NOLINT on the line"),
        (b"x();  // NOLINT: r", b"not a directive of the form"),
        (b"x();  /// NOLINT(a-b): r", b"must follow // exactly, not ///"),
        (b"// NOLINT(a-b): r", b"NOLINT must follow code on its line"),
        (b"/* c */ // NOLINT(a-b): r", b"NOLINT must follow code on its line"),
        (b"x(); // NOLINTNEXTLINE(a-b): r", b"must stand alone on their line"),
        (b"// NOLINTEND(a-b)", b"closes no NOLINTBEGIN"),
        (b"x();  // NOLINT(a-b)", b"the directive needs a reason"),
        (b"x();  // NOLINT(a-b): 1x", b"the directive needs a reason"),
    ],
)
def test_malformed(line, error):
    s = scan(line + b"\n")
    assert len(s.errors) == 1 and error in s.errors[0], s.errors
    assert s.errors[0].startswith(b"source/a.cpp:1: ")


def test_end_errors():
    s = scan(b"// NOLINTBEGIN(a-b): r\n// NOLINTEND(c-d)\n// NOLINTEND(a-b): r\n")
    assert s.errors == [
        b"source/a.cpp:2: NOLINTEND(c-d) closes NOLINTBEGIN(a-b) from line 1",
        b"source/a.cpp:3: NOLINTEND takes no reason",
        b"source/a.cpp:1: NOLINTBEGIN(a-b) is never closed",
    ]


def test_block_comment_then_code():
    s = scan(
        b"/* a */ /* b */ x();  // NOLINT(a-b): r\nend */ y();  // NOLINT(a-b): r\n"
    )
    assert s.errors == []


def test_canon():
    assert tt.canon(b"/r/source/../include/./x.h") == b"/r/include/x.h"
    assert tt.canon(b"/../x") == b"/x"
    assert tt.canon(b"../a/../../b") == b"../../b"
    assert tt.canon(b"a//b/") == b"a/b"
    assert tt.canon(b"/") == b"/"
    assert tt.canon(b".") == b"."


def test_parse_warnings():
    raw = (
        b"/r/a.cpp:3:5: warning: first part\n"
        b"see [not-it] and more [a-b,c-d]\n"
        b"/r/a.cpp:3:5: note: a note [x-y]\n"
        b"/r/a.cpp:1:1: warning: tab\there [e-f]\n"
        b"    1 | code [g-h]\n"
        b"      | ^\n"
        b"inc/x.h:2:3: warning: relative [i-j]\n"
        b"[2/2] next header\n"
        b"/r/a.cpp:1:1: warning: tab\there [e-f]\n"
    )
    warnings, paths = tt.parse_warnings(raw, b"/b")
    assert warnings == [
        (b"/b/inc/x.h", b"2", b"3", b"i-j", b"relative"),
        (b"/r/a.cpp", b"1", b"1", b"e-f", b"tab here"),
        (b"/r/a.cpp", b"3", b"5", b"a-b,c-d", b"first part see [not-it] and more"),
    ]
    assert paths == {(b"/r/a.cpp", b"/r/a.cpp"), (b"inc/x.h", b"/b/inc/x.h")}


def test_parse_warnings_without_check_list():
    with pytest.raises(tt.NoCheckList):
        tt.parse_warnings(b"/r/a.cpp:1:1: warning: no list\n    1 | x\n", b"/b")


def test_analyzed_count():
    assert (
        tt.analyzed_count(
            b"Running clang-tidy for 3 files out of 9 in compilation database ...\n"
        )
        == b"3"
    )
    assert (
        tt.analyzed_count(
            b"Running clang-tidy in 8 threads for 2 files out of 2 in compilation database ...\n"
        )
        == b"2"
    )
    assert tt.analyzed_count(b"nothing\n") is None


def test_shell_quote():
    assert tt.shell_quote(b"/a/b.cpp") == b"/a/b.cpp"
    assert tt.shell_quote(b"/a b/it's.cpp") == b"'/a b/it'\"'\"'s.cpp'"
    assert tt.shell_quote(b"") == b""


def test_parse_suppressed():
    a, q = R + b"source/a.cpp", R + b"source/my file.cpp"
    raw = (
        b"[1/2] clang-tidy " + a + b"\n"
        b"Suppressed 12 warnings (10 in non-user code, 2 NOLINT).\n"
        b"[1/1] (1/2) Processing file " + a + b".\n"
        b"Suppressed 4 warnings (4 NOLINT).\n"
        b"[ 2/2][0.3s] clang-tidy " + tt.shell_quote(q) + b"\n"
    )
    assert tt.parse_suppressed(raw, [a, q], B, R) == [
        b"suppressed\tsource/a.cpp\t4",
        b"suppressed\tsource/my file.cpp\t0",
    ]
    with pytest.raises(tt.Unattributed):
        tt.parse_suppressed(b"[1/1] clang-tidy /elsewhere.cpp\n", [a], B, R)
    with pytest.raises(tt.Unattributed):
        tt.parse_suppressed(b"", [a], B, R)


def test_warning_key():
    w = (R + b"source/a.cpp", b"3", b"1", b"a-b", b"msg")
    assert (
        tt.warning_key(w, b"  code\r", B, R) == b"warning\tsource/a.cpp\ta-b\tmsg\tcode"
    )
    assert tt.warning_key(w, b"   ", B, R) == b"warning\tsource/a.cpp\ta-b\tmsg\t-"
    assert tt.warning_key(w, None, B, R) == b"warning\tsource/a.cpp\ta-b\tmsg\t-"


def test_count_keys_and_diff():
    current = tt.count_keys([b"k\tb", b"k\ta", b"k\tb"])
    assert current == [b"1\tk\ta", b"2\tk\tb"]
    base = tt.baseline_counts(
        [
            b"# header",
            b"version\tLLVM version 1.2.3",
            b"config\ta\t-",
            b"3\tk\ta",
            b"+7\tk\tz",
            b"1\tk\tc",
        ]
    )
    assert base == {b"k\ta": 3, b"k\tc": 1}
    assert tt.count_diff(base, tt.baseline_counts(current)) == [
        b"-2\tk\ta",
        b"+2\tk\tb",
        b"-1\tk\tc",
    ]


def test_drop_editor_files():
    lines = [
        b"?? a.swp",
        b"!! b~",
        b'?? "c/#d#"',
        b" M e.swp",
        b"?? f.cpp",
        b"?? .DS_Store",
    ]
    assert tt.drop_editor_files(lines, status=True) == [b" M e.swp", b"?? f.cpp"]
    assert tt.drop_editor_files([b"x/.#y", b"x/y"]) == [b"x/y"]

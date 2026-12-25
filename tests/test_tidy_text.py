"""The text functions of the baseline check, against the awk programs they
reproduce. Expected values are written out by hand from the awk's rules, but
for the paths of `warning` keys, which the awk writes otherwise: KeyPaths,
distinct_warnings and warning_key follow the README's "The baseline"."""

from __future__ import annotations

import itertools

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


def test_absolute():
    assert tt.absolute(b"../rel/./x.h", b"/b/build") == b"/b/rel/x.h"
    assert tt.absolute(b"/r//a/../x.h", b"/b/build") == b"/r/x.h"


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


DEP = b"/opt/dep-1.0/include"


def key_paths(*includes, build=B, root=R):
    return tt.KeyPaths(build, root, includes)


FILE = R + b"include/t.h"


def warned(msg, path=FILE, line=b"7"):
    return (path, line, b"5", b"a-b", msg)


@pytest.mark.parametrize(
    "includes, p, expected",
    [
        ([], R + b"source/../include/x.h", b"include/x.h"),
        ([], b"include/x.h", b"<build>/include/x.h"),
        # The tree and the build directory come before an include directory in them.
        ([R + b"include", B + b"include"], R + b"include/x.h", b"include/x.h"),
        ([R + b"include", B + b"include"], B + b"include/x.h", b"<build>/include/x.h"),
        ([DEP], DEP + b"/sub/x.h", b"<include>/sub/x.h"),
        # The deepest directory that holds the file.
        ([DEP, DEP + b"/sub"], DEP + b"/sub/x.h", b"<include>/x.h"),
        # One that holds it comes before a deeper one that does not.
        ([DEP, DEP + b"/a/b"], DEP + b"/a/x.h", b"<include>/a/x.h"),
        # Spellings of the directory, a relative one read from the build directory.
        ([b"/opt/x/..//dep-1.0/./include/"], DEP + b"/x.h", b"<include>/x.h"),
        ([b"../../rel/"], b"../../rel/x.h", b"<include>/x.h"),
        # No directory holds the file: the one that shares the deepest parent.
        ([DEP], b"/opt/dep-1.0/src/x.h", b"<include>/../src/x.h"),
        ([DEP, b"/opt/include"], b"/opt/dep-1.0/src/x.h", b"<include>/../src/x.h"),
        ([DEP], b"/opt/dep-1.0/include2/x.h", b"<include>/../include2/x.h"),
        # Of several that share it, the nearest.
        (
            [b"/opt/dep-1.0/a/b", DEP, b"/opt/dep-1.0/a"],
            b"/opt/dep-1.0/src/x.h",
            b"<include>/../src/x.h",
        ),
        # One of the tree's own can be that one.
        ([R + b"include"], b"/r/sibling/x.h", b"<include>/../../sibling/x.h"),
        ([DEP], b"/opt/other/x.h", b"<include>/../../other/x.h"),
        # Only / is shared.
        ([DEP], b"/abs/x.h", b"/abs/x.h"),
        ([], b"/abs/x.h", b"/abs/x.h"),
        ([b"/"], b"/abs/x.h", b"/abs/x.h"),
        ([DEP, b"/"], b"/opt/dep-1.0/src/x.h", b"<include>/../src/x.h"),
        # clang's own headers, wherever clang-tidy is installed.
        ([], b"/env/data/lib/clang/23/include/stddef.h", b"<include>/stddef.h"),
        ([b"/env"], b"/env/lib64/clang/21/include/a/b.h", b"<include>/a/b.h"),
        ([], b"/env/lib/clang/21.1.6/include/x.h", b"<include>/x.h"),
        ([], R + b".venv/lib/clang/23/include/x.h", b"<include>/x.h"),
        (
            [],
            b"/opt/library/clang/21/include/x.h",
            b"/opt/library/clang/21/include/x.h",
        ),
        ([], b"/opt/lib/clang/foo/include/x.h", b"/opt/lib/clang/foo/include/x.h"),
        ([], R + b"lib/clang/1../include/x.h", b"lib/clang/1../include/x.h"),
        # A directory itself.
        ([DEP], R[:-1], b"<root>"),
        ([DEP], B[:-1], b"<build>"),
        ([DEP], DEP, b"<include>"),
        ([R + b"include"], R + b"include", b"include"),
    ],
)
def test_key_path(includes, p, expected):
    for order in itertools.permutations(includes):
        assert key_paths(*order).path(p) == expected


def test_key_paths_reads_directories_without_a_final_slash():
    k = key_paths(build=B[:-1], root=R[:-1])
    assert k.path(R + b"a.cpp") == b"a.cpp"
    assert k.path(R[:-1] + b"2/a.cpp") == R[:-1] + b"2/a.cpp"
    assert k.path(b"x.h") == b"<build>/x.h"


def test_key_paths_with_the_build_directory_in_the_tree():
    k = key_paths(R + b"build/include", build=R + b"build/")
    assert k.path(R + b"build/include/x.h") == b"<build>/include/x.h"
    assert k.path(b"../include/x.h") == b"include/x.h"
    in_message = b"in /r/root/build, /r/root/build/x.h:3 and /r/root/build2/x.h"
    assert k.message(in_message, FILE) == b"in <build>, <build>/x.h and build2/x.h"


def test_every_spelling_of_a_file_has_one_name():
    k = key_paths(DEP, DEP + b"/sub", b"/opt/z")
    file = b"/opt/dep-1.0/src/x.h"
    for p in (
        file,
        DEP + b"/../src/x.h",
        DEP + b"/sub/../../src/x.h",
        b"/opt/z/../dep-1.0/src/x.h",
    ):
        assert k.path(p) == b"<include>/../src/x.h"
        located = b"(unnamed at " + p + b":3:4)"
        assert k.message(located, FILE) == b"(unnamed at <include>/../src/x.h)"
        assert k.identity(located, FILE) == b"(unnamed at \0" + file + b"\0:3:4\0)"


def test_key_path_does_not_name_the_prefix():
    def names(prefix):
        k = key_paths(prefix + b"/include", b"/usr/include")
        return [k.path(prefix + p) for p in (b"/include/a/x.h", b"/src/y.h")]

    expected = [b"<include>/a/x.h", b"<include>/../src/y.h"]
    assert names(b"/opt/dep-1.0") == names(b"/home/u/dep-1.1") == expected


@pytest.mark.parametrize(
    "msg, expected",
    [
        (b"no path here", b"no path here"),
        # The names LLVM 21 and 23 give, and a lambda's.
        (
            b"to '(unnamed struct at /r/root/source/a.cpp:4:3)'",
            b"to '(unnamed struct at source/a.cpp)'",
        ),
        (
            b"to 'struct (unnamed at /r/root/source/a.cpp:4:3)'",
            b"to 'struct (unnamed at source/a.cpp)'",
        ),
        (
            b"'(anonymous union at /b/build/x.h:1:2)'",
            b"'(anonymous union at <build>/x.h)'",
        ),
        (
            b"f<(lambda at /opt/dep-1.0/include/x.h:1:2), (lambda at ../../rel dir/y (1).h:3:4)>",
            b"f<(lambda at <include>/x.h), (lambda at /rel dir/y (1).h)>",
        ),
        (
            b"(unnamed at /opt/dep-1.0/src/x.h:1:2)",
            b"(unnamed at <include>/../src/x.h)",
        ),
        (b"(unnamed at /abs/x.h:1:2)", b"(unnamed at /abs/x.h)"),
        (b"(unnamed at /abs/my dir/x.h:1:2)", b"(unnamed at /abs/my dir/x.h)"),
        # Text that looks like the start of one is kept, whatever follows it.
        (
            b"(lambda at first) differs (/r/root/a.cpp:1:2)",
            b"(lambda at first) differs (a.cpp)",
        ),
        (
            b"(lambda at first) (lambda at /r/root/a.cpp:1:2)",
            b"(lambda at first) (lambda at a.cpp)",
        ),
        (
            b"(unnamed at /env/lib/clang/23/include/x.h:1:2)",
            b"(unnamed at <include>/x.h)",
        ),
        # Paths that are no type's location, spelled from a known directory.
        (b"/r/root/source/../include/x.h", b"include/x.h"),
        (b"/opt/dep-1.0/include/../src/x.h", b"<include>/../src/x.h"),
        (b"/env/lib/clang/23/include/x.h", b"<include>/x.h"),
        (b"see /r/root/a.cpp:12: note", b"see a.cpp: note"),
        (b"see '/r/root/a.cpp:12:3', /b/build/x.h", b"see 'a.cpp', <build>/x.h"),
        (b"in '/r/root' and /b/build", b"in '<root>' and <build>"),
        (b"in '/opt/dep-1.0/include'", b"in '<include>'"),
        (b"[/r/root] {/r/root/a.cpp:3} </b/build>", b"[<root>] {a.cpp} <<build>>"),
        # As the option spells the directory, or without its . and dir/.. steps.
        (b"/opt/x/../dep-2.0/include/x.h", b"<include>/x.h"),
        (b"/opt/dep-2.0/include/x.h", b"<include>/x.h"),
        # A directory whose name holds what ends a path elsewhere.
        (b"/opt/my deps/c++ (1)/x.h:3", b"<include>/x.h"),
        (b"/opt/my deps/x.h", b"<include>/x.h"),
        # A directory or a file at the end of a sentence.
        (b"in /r/root.", b"in <root>."),
        (b"in `/r/root`, /b/build?!", b"in `<root>`, <build>?!"),
        (b"see /r/root/a.cpp.", b"see a.cpp."),
        (b"see /r/root/a.cpp:3.", b"see a.cpp."),
        (b"in /r/root/... or /r/root/.x", b"in <root>... or .x"),
        (b"-DX=/r/root/a.cpp|/r/root", b"-DX=a.cpp|<root>"),
        # A number is a line only where no word goes on.
        (b"/r/root/a:12ms", b"a:12ms"),
        (b"/r/root/a:12\xc2\xb5s", b"a:12\xc2\xb5s"),
        # Read up to a space past the directory's name.
        (b"'/r/root/my dir/x.h:3:4'", b"'my dir/x.h:3:4'"),
        # What the hook does not read: a relative path, one after a letter, and
        # one from no known directory, whatever name path() has for it.
        (b"../../rel/x.h:3", b"../../rel/x.h:3"),
        (b"-I/r/root/include", b"-I/r/root/include"),
        (b"/opt/dep-1.0/src/x.h:3:4", b"/opt/dep-1.0/src/x.h:3:4"),
        (b"use /opt/dep-1.0/bin/foo", b"use /opt/dep-1.0/bin/foo"),
        (b"/r/root2/x.h:1:2", b"/r/root2/x.h:1:2"),
        (b"/r/root.old/x.h", b"/r/root.old/x.h"),
        (b"docs/foo@/r/root/a.h", b"docs/foo@/r/root/a.h"),
        (b"a\r/r/root/a.h:3", b"a\r/r/root/a.h:3"),
        (b"/c/r/root/x.h", b"/c/r/root/x.h"),
        (b"a / b // c /tmp/../x 1/2:3", b"a / b // c /tmp/../x 1/2:3"),
        (b"\xff\xfe '/r/root/\xff.h'", b"\xff\xfe '\xff.h'"),
    ],
)
def test_key_message(msg, expected):
    k = key_paths(
        DEP, b"/opt/my deps/c++ (1)", b"/opt/x/../dep-2.0/include", b"/opt/my deps"
    )
    assert k.message(msg, FILE) == expected


def test_key_message_names_the_file_the_warning_is_in():
    """As __FILE__ does; the same path in another file's warning stays."""
    file = b"/opt/my dep/src/x (1).h"
    k = key_paths(b"/opt/my dep/include")
    assert k.message(file + b":3:4", file) == b"<include>/../src/x (1).h"
    assert k.message(b"in " + file + b".", file) == b"in <include>/../src/x (1).h."
    assert k.message(file, FILE) == file
    assert k.message(file + b"pp", file) == file + b"pp"


def test_key_message_with_another_spelling_of_that_file():
    k = key_paths(DEP)
    file = b"/opt/dep-1.0/src/x.h"
    assert k.message(b"/opt/dep-1.0/a/../src/x.h:3", file) == b"<include>/../src/x.h"


def test_key_message_reads_the_longest_name():
    k = key_paths(b"/opt/my", b"/opt/my inc")
    assert k.message(b"/opt/my inc/x.h:1:2", FILE) == b"<include>/x.h"
    k = key_paths(b"/opt/my inc 2")
    assert k.message(b"/opt/my inc 2/x.h:1:2", b"/opt/my inc") == b"<include>/x.h"


def test_key_message_names_a_file_ending_like_a_line():
    k, file = key_paths(), R + b"x:123"
    assert k.message(file, file) == b"x:123"
    assert k.message(file + b":4:5", file) == b"x:123"


def test_key_message_in_a_tree_with_special_characters():
    k = key_paths(build=b"/w/my c++ (1)/build/", root=b"/w/my c++ (1)/")
    assert k.message(b"'/w/my c++ (1)/a.cpp'", FILE) == b"'a.cpp'"
    assert k.message(b"/w/my c++ (1)/build is here", FILE) == b"<build> is here"
    assert k.message(b"/w/my c++ (1)2/a.cpp", FILE) == b"/w/my c++ (1)2/a.cpp"


def test_distinct_warnings():
    k = key_paths(DEP, b"/opt/other/include")
    two_routes = [
        warned(b"(unnamed at /r/root/include/x.h:3:4)"),
        warned(b"(unnamed at /r/root/source/../include/x.h:3:4)"),
    ]
    bare = [
        warned(b"/r/root/include/x.h", line=b"8"),
        warned(b"/r/root/source/../include/x.h", line=b"8"),
    ]
    # Two positions in one file, and two files whose names in keys are equal.
    apart = [
        warned(b"(lambda at /r/root/source/a.cpp:3:4)"),
        warned(b"(lambda at /r/root/source/a.cpp:9:4)"),
        warned(b"(lambda at " + DEP + b"/x.h:3:4)"),
        warned(b"(lambda at /opt/other/include/x.h:3:4)"),
        warned(b"(lambda at " + DEP + b"/x.h:3:4)", path=R + b"include/u.h"),
    ]
    # One file, whose path only one of the messages spells from a known directory.
    keys_differ = [
        warned(b"see " + DEP + b"/../src/x.h", line=b"9"),
        warned(b"see /opt/dep-1.0/src/x.h", line=b"9"),
    ]
    # A file before a !, and a directory whose name ends in one.
    apart += [*keys_differ, warned(b"/r/root/a!"), warned(b"/r/root/a!/")]
    # A file whose name ends like a line number, and that line of another.
    numbered = R + b"x:12"
    apart += [warned(numbered, numbered), warned(R + b"./x:12", numbered)]
    warnings = [*two_routes, *bare, *apart]
    assert tt.distinct_warnings(warnings, k) == [two_routes[0], bare[0], *apart]


# Where the tree, the build directory and a dependency lie.
LAYOUTS = [
    {"@R": b"/w/proj", "@B": b"/w/proj/build", "@D": b"/opt/dep-1.0"},
    {"@R": b"/home/u/my src (2)", "@B": b"/tmp/b x", "@D": b"/srv/a, b/dep 2"},
    {"@R": b"/p.q+r", "@B": b"/p.q+r/out", "@D": b"/usr/local/Cellar/dep/1.1"},
]
SPELLED = ["@R", "@R/s/a.cpp", "@R/s/../include/x.h", "@B", "@B/gen/y.h"]
SPELLED += ["@D/include", "@D/include/d.h", "@D/include/../src/e.h"]


def placed(text, layout):
    data = text.encode()
    for name, directory in layout.items():
        data = data.replace(name.encode(), directory)
    return data


def test_keys_do_not_depend_on_where_things_lie():
    """Every spelling of a path, between everything a path can follow and end
    at, and in a type's location, gives one key in each layout."""
    around = ["f<(lambda at %s:1:2)>", "'struct (unnamed at %s:4:5)'"]
    befores = ["", *" '`([<{=:;,|"]
    afters = ["", *" '`)]>},:;|.!?", ":3", ":3:4", ":3.", "...", " and"]
    around += [f"{b}%s{a}" for b in befores for a in afters]
    names = {
        "@R/s/a.cpp": b"s/a.cpp",
        "@D/src/e.h": b"<include>/../src/e.h",
    }
    for text in (a % s for a in around for s in SPELLED):
        for file, name in names.items():
            keys = set()
            for layout in LAYOUTS:
                k = tt.KeyPaths(
                    layout["@B"],
                    layout["@R"],
                    [placed(d, layout) for d in ("@D/include", "@R/include", "@B/gen")],
                )
                w = warned(placed(text, layout), path=placed(file, layout))
                keys.add(tt.warning_key(w, b"code", k))
            assert len(keys) == 1, (text, keys)
            assert keys.pop().startswith(b"warning\t" + name + b"\t")


def test_warnings_taken_as_one_have_one_key():
    k = key_paths(b"/o/i", b"/o/i:1", b"/o/i j", build=b"/r/b", root=b"/r")
    parts = [b"/r", b"/o/i", b"/o/i:1", b"/o/i j", b"/x", b"/..", b"/.", b"/", b":1"]
    parts += [b" ", b"!", b"(", b")", b"(lambda at ", b"/lib/clang/1/include"]
    for file in (b"/r/x", b"/r/x:1", b"/o/a b"):
        key_of = {}
        for some in itertools.product([*parts, file], repeat=3):
            w = warned(b"".join(some), path=file)
            key = tt.warning_key(w, b"code", k)
            assert key_of.setdefault(k.identity(w[4], file), key) == key, w[4]


def test_moving_lines_changes_no_key():
    k = key_paths()

    def keys(shift):
        raw = b"".join(
            b"/r/root/include/t.h:%d:5: warning: bad (lambda at /r/root/source/%s:%d:%d) [a-b]\n"
            % (7 + shift, route + b"a.cpp", line + shift, column)
            for line, column in ((3, 4), (9, 4), (9, 30))
            for route in (b"", b"../source/")
        )
        warnings, _ = tt.parse_warnings(raw, B[:-1])
        return tt.count_keys(
            tt.warning_key(w, b"code", k) for w in tt.distinct_warnings(warnings, k)
        )

    assert keys(0) == [
        b"3\twarning\tinclude/t.h\ta-b\tbad (lambda at source/a.cpp)\tcode"
    ]
    assert keys(5) == keys(0)


def test_warning_key():
    w = (DEP + b"/x.h", b"3", b"1", b"a-b", b"in /r/root/a.h:3")
    k = key_paths(DEP)
    key = b"warning\t<include>/x.h\ta-b\tin a.h\t"
    assert tt.warning_key(w, b"  code\r", k) == key + b"code"
    assert tt.warning_key(w, b"   ", k) == key + b"-"
    assert tt.warning_key(w, None, k) == key + b"-"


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

"""The text functions of the baseline check, against the awk programs they
reproduce, KeyPaths and distinct_warnings aside, which have none. Expected
values are written out by hand from the awk's rules."""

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


def warned(msg, path=R + b"include/t.h", line=b"7"):
    return (path, line, b"5", b"a-b", msg)


def key_message(k, msg):
    return k.message(msg, k.names([warned(msg)], ()))


@pytest.mark.parametrize(
    "includes, p, expected",
    [
        ([], R + b"source/../include/x.h", b"include/x.h"),
        ([], b"include/x.h", b"<build>/include/x.h"),
        # The tree and the build directory come before an include directory in them.
        ([R + b"include", B + b"include"], R + b"include/x.h", b"include/x.h"),
        ([R + b"include", B + b"include"], B + b"include/x.h", b"<build>/include/x.h"),
        ([DEP], DEP + b"/sub/x.h", b"<include>/sub/x.h"),
        ([DEP], b"/opt/dep-1.0/include2/x.h", b"/opt/dep-1.0/include2/x.h"),
        # The deepest directory, in either order.
        ([DEP, DEP + b"/sub"], DEP + b"/sub/x.h", b"<include>/x.h"),
        ([DEP + b"/sub", DEP], DEP + b"/sub/x.h", b"<include>/x.h"),
        # Spellings of the directory, a relative one read from the build directory.
        ([b"/opt/x/..//dep-1.0/./include/"], DEP + b"/x.h", b"<include>/x.h"),
        ([b"../../rel/"], b"../../rel/x.h", b"<include>/x.h"),
        ([b"/"], b"/opt/x.h", b"<include>/opt/x.h"),
        # Outside every include directory, but reached from one.
        ([DEP], DEP + b"/../src/x.h", b"<include>/../src/x.h"),
        ([DEP], DEP + b"/sub/../../src/x.h", b"<include>/../src/x.h"),
        ([b"../../rel"], b"../../rel/../src/x.h", b"<include>/../src/x.h"),
        ([DEP], b"/abs/x.h", b"/abs/x.h"),
        # clang's own headers, wherever clang-tidy is installed.
        ([], b"/env/data/lib/clang/23/include/stddef.h", b"<include>/stddef.h"),
        ([b"/env"], b"/env/lib64/clang/21/include/a/b.h", b"<include>/a/b.h"),
    ],
)
def test_key_path(includes, p, expected):
    assert key_paths(*includes).path(p) == expected


def test_key_paths_reads_directories_without_a_final_slash():
    k = key_paths(build=B[:-1], root=R[:-1])
    assert k.path(R + b"a.cpp") == b"a.cpp"
    assert k.path(R[:-1] + b"2/a.cpp") == R[:-1] + b"2/a.cpp"
    assert k.path(b"x.h") == b"<build>/x.h"


def test_key_path_does_not_name_the_prefix():
    def name(prefix):
        k = key_paths(prefix + b"/include", b"/usr/include")
        return [k.path(prefix + b"/include" + p) for p in (b"/a/x.h", b"/../src/y.h")]

    assert name(b"/opt/dep-1.0") == name(b"/home/u/dep-1.1")


@pytest.mark.parametrize(
    "reported, expected",
    [
        # Fewest .. steps, whatever the order of the bytes.
        ([DEP + b"/../src/x.h", DEP + b"/sub/../../src/x.h"], b"<include>/../src/x.h"),
        # Of as many .. steps, the first in byte order.
        (
            [
                DEP + b"/../src/x.h",
                b"/opt/z/../dep-1.0/src/x.h",
                b"/opt/a/b/../../dep-1.0/src/x.h",
            ],
            b"<include>/../dep-1.0/src/x.h",
        ),
        # A name that is not absolute goes first.
        ([b"/opt/dep-1.0/src/x.h", DEP + b"/../src/x.h"], b"<include>/../src/x.h"),
    ],
)
def test_one_name_for_a_file_of_several_spellings(reported, expected):
    k = key_paths(DEP, DEP + b"/sub", b"/opt/z", b"/opt/a/b")
    for order in (reported, reported[::-1]):
        names = {b"/opt/dep-1.0/src/x.h": expected}
        assert k.names([], [(p, tt.canon(p)) for p in order]) == names
        in_messages = [warned(b"(unnamed at " + p + b":3:4)") for p in order]
        assert k.names(in_messages, []) == names
        # Whichever spelling a message has, it writes that name.
        for w in in_messages:
            assert k.message(w[4], names) == b"(unnamed at " + expected + b")"
        assert len(tt.distinct_warnings(in_messages, k, names)) == 1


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
        (b"(unnamed at /abs/x.h:1:2)", b"(unnamed at /abs/x.h)"),
        (
            b"(unnamed at /env/lib/clang/23/include/x.h:1:2)",
            b"(unnamed at <include>/x.h)",
        ),
        # Paths that are no type's location.
        (b"/r/root/source/../include/x.h", b"include/x.h"),
        (b"see /r/root/a.cpp:12: note", b"see a.cpp: note"),
        (b"see '/r/root/a.cpp:12:3', /b/build/x.h", b"see 'a.cpp', <build>/x.h"),
        (b"/opt/./dep-1.0/include/x.h", b"<include>/x.h"),
        (b"in '/r/root' and /b/build", b"in '<root>' and <build>"),
        (b"in '/opt/dep-1.0/include'", b"in '<include>'"),
        (b"[/r/root] {/r/root/a.cpp:3} </b/build>", b"[<root>] {a.cpp} <<build>>"),
        # Read up to a space past the directory's name.
        (b"'/r/root/my dir/x.h:3:4'", b"'my dir/x.h:3:4'"),
        # Only a type's location is read when relative.
        (b"../../rel/x.h", b"../../rel/x.h"),
        (b"/opt/my deps/c++ (1)/x.h:3", b"<include>/x.h"),
        # What is no path of a known directory stays.
        (b"/r/root2/x.h:1:2", b"/r/root2/x.h:1:2"),
        (b"/c/r/root/x.h", b"/c/r/root/x.h"),
        (b"a / b // c /tmp/../x 1/2:3", b"a / b // c /tmp/../x 1/2:3"),
        (b"\xff\xfe '/r/root/\xff.h'", b"\xff\xfe '\xff.h'"),
    ],
)
def test_key_message(msg, expected):
    k = key_paths(DEP, b"/opt/my deps/c++ (1)")
    assert key_message(k, msg) == expected


def test_key_message_in_a_tree_with_special_characters():
    k = key_paths(build=b"/w/my c++ (1)/build/", root=b"/w/my c++ (1)/")
    assert key_message(k, b"'/w/my c++ (1)/a.cpp'") == b"'a.cpp'"
    assert key_message(k, b"/w/my c++ (1)/build is here") == b"<build> is here"
    assert key_message(k, b"/w/my c++ (1)2/a.cpp") == b"/w/my c++ (1)2/a.cpp"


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
    warnings = [*two_routes, *bare, *apart]
    assert tt.distinct_warnings(warnings, k, k.names(warnings, ())) == [
        two_routes[0],
        bare[0],
        *apart,
    ]


def test_moving_lines_changes_no_key():
    k = key_paths()

    def keys(shift):
        raw = b"".join(
            b"/r/root/include/t.h:%d:5: warning: bad (lambda at /r/root/source/%s:%d:%d) [a-b]\n"
            % (7 + shift, route + b"a.cpp", line + shift, column)
            for line, column in ((3, 4), (9, 4), (9, 30))
            for route in (b"", b"../source/")
        )
        warnings, paths = tt.parse_warnings(raw, B[:-1])
        names = k.names(warnings, paths)
        return tt.count_keys(
            tt.warning_key(w, b"code", k, names)
            for w in tt.distinct_warnings(warnings, k, names)
        )

    assert keys(0) == [
        b"3\twarning\tinclude/t.h\ta-b\tbad (lambda at source/a.cpp)\tcode"
    ]
    assert keys(5) == keys(0)


def test_warning_key():
    w = (DEP + b"/x.h", b"3", b"1", b"a-b", b"in /r/root/a.h:3")
    k = key_paths(DEP)
    names = k.names([w], [(w[0], w[0])])
    key = b"warning\t<include>/x.h\ta-b\tin a.h\t"
    assert tt.warning_key(w, b"  code\r", k, names) == key + b"code"
    assert tt.warning_key(w, b"   ", k, names) == key + b"-"
    assert tt.warning_key(w, None, k, names) == key + b"-"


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

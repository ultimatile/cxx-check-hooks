"""Text processing of the clang-tidy baseline check, with no I/O.

The functions work on bytes, so that the text of a source file reaches the
baseline unchanged, whatever its encoding.
"""

from __future__ import annotations

import itertools
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence

from .common import is_editor_file

# Characters that replace_dir takes as bounding a directory: before it, the
# start of the text or one of = : ; , " '; after it, the end of the text, a /
# or one of those.
_BEFORE = b"=:;,\"'"
_AFTER = b"/=:;,\"'"


def lines_of(data: bytes) -> list[bytes]:
    """The lines of data: split at LF only, a final LF ending the last line
    rather than starting another, and each line cut at its first NUL byte."""
    if not data:
        return []
    parts = data.split(b"\n")
    if parts[-1] == b"":
        parts.pop()
    return [p.split(b"\0", 1)[0] for p in parts]


def norm(p: bytes, build: bytes, root: bytes) -> bytes:
    """p with BUILD_DIR's prefix written as <build>/ and DIR's dropped;
    build and root end with /."""
    if p.startswith(build):
        return b"<build>/" + p[len(build) :]
    if p.startswith(root):
        return p[len(root) :]
    return p


def or_dash(s: bytes) -> bytes:
    """s, or - for an empty key field, so that no baseline line ends in a tab
    an editor or a patch tool could strip."""
    return b"-" if s == b"" else s


def replace_dir(s: bytes, directory: bytes, to: bytes) -> bytes:
    """s with the directory, given with or without its trailing /, replaced
    by to where it stands as a path of its own: at the start of s or after
    one of = : ; , or a quote, and followed by /, the end of s or one of
    those."""
    if directory.endswith(b"/"):
        directory = directory[:-1]
    if directory == b"":
        return s
    out = b""
    while True:
        i = s.find(directory)
        if i < 0:
            break
        before = s[i - 1 : i] if i > 0 else out[-1:]
        after = s[i + len(directory) : i + len(directory) + 1]
        if (before == b"" or before in _BEFORE) and (after == b"" or after in _AFTER):
            out += s[:i] + to
        else:
            out += s[:i] + directory
        s = s[i + len(directory) :]
    return out + s


def rel(s: bytes, build: bytes, root: bytes) -> bytes:
    """BUILD_DIR and DIR in the option or file s written as <build> and
    <root>, where each stands as a path of its own."""
    return replace_dir(replace_dir(s, build, b"<build>"), root, b"<root>")


def trim(s: bytes) -> bytes:
    """s without one trailing CR and leading and trailing spaces, tabs read
    as spaces."""
    if s.endswith(b"\r"):
        s = s[:-1]
    s = s.replace(b"\t", b" ")
    return s.strip(b" ")


_PROGRESS = re.compile(rb"^\[ *[0-9]+/[0-9]+\]")


def is_progress(s: bytes) -> bool:
    """Whether s is a progress line: a run-clang-tidy header such as
    "[1/9] ..." or "[ 1/10][0.3s] ...", or clang-tidy's
    "[1/1] (1/2) Processing file ..."."""
    return _PROGRESS.match(s) is not None


def is_editor_name(name: bytes) -> bool:
    """Whether the last path component of name is an editor or Finder file,
    by the patterns common.EDITOR_AND_FINDER_FILES lists."""
    return is_editor_file(os.fsdecode(name))


def drop_editor_files(lines: Iterable[bytes], status: bool = False) -> list[bytes]:
    """lines without those naming an untracked or ignored editor or Finder
    file. With status, the lines are `git status --porcelain` lines, and only
    `?? ` and `!! ` lines can be dropped; otherwise each line is a path."""
    kept = []
    for line in lines:
        p = line
        if status:
            if not (p.startswith((b"?? ", b"!! "))):
                kept.append(line)
                continue
            p = p[3:]
        # git quotes a path holding special characters as a whole.
        if len(p) >= 2 and p.startswith(b'"') and p.endswith(b'"'):
            p = p[1:-1]
        if not is_editor_name(p):
            kept.append(line)
    return kept


def count_keys(lines: Iterable[bytes]) -> list[bytes]:
    """`<count>\\t<line>` for each distinct line, in byte order."""
    counts = Counter(lines)
    return [str(counts[k]).encode() + b"\t" + k for k in sorted(counts)]


# --- The compile database -----------------------------------------------------


def _db_value(line: bytes) -> bytes:
    line = re.sub(rb'^[ \t]*"[a-z]+": "', b"", line, count=1)
    line = re.sub(rb'",?[ \t]*$', b"", line, count=1)
    return line.replace(b'\\"', b'"').replace(b"\\\\", b"\\")


def database_entries(data: bytes) -> list[tuple[bytes, bytes, bytes]]:
    """(file, command, directory) for each entry of compile_commands.json,
    read line by line as CMake writes the file: the directory and command
    lines before each file line, with only \\" and \\\\ unescaped."""
    entries = []
    directory = command = b""
    for line in lines_of(data):
        if re.match(rb'^[ \t]*"directory": "', line):
            directory = _db_value(line)
        elif re.match(rb'^[ \t]*"command": "', line):
            command = _db_value(line)
        elif re.match(rb'^[ \t]*"file": "', line):
            entries.append((_db_value(line), command, directory))
    return entries


def shell_words(s: bytes) -> list[bytes]:
    """The shell command line s split into words: quotes group, and a
    backslash takes the next character literally outside single quotes, inside
    double quotes too, whatever that character is, where sh would keep the
    backslash before most."""
    words = []
    cur = b""
    q = b""
    started = False
    i = 0
    n = len(s)
    while i < n:
        c = s[i : i + 1]
        if q == b"":
            if c == b" " or c == b"\t":
                if started:
                    words.append(cur)
                    cur = b""
                    started = False
                i += 1
                continue
            started = True
            if c == b'"' or c == b"'":
                q = c
                i += 1
                continue
            if c == b"\\" and i + 1 < n:
                i += 1
                c = s[i : i + 1]
            cur += c
        elif c == q:
            q = b""
        else:
            if q == b'"' and c == b"\\" and i + 1 < n:
                i += 1
                c = s[i : i + 1]
            cur += c
        i += 1
    if started:
        words.append(cur)
    return words


def _word(s: bytes) -> bytes:
    """s, quoted when it holds a space or a tab, so that the words stay apart."""
    return b'"' + s + b'"' if (b" " in s or b"\t" in s) else s


class ResponseFile(Exception):
    """A compile command reads a response file, whose options the
    configuration check cannot see."""


_JOINED_INCLUDE = re.compile(rb"^-(include|imacros).")
_DEFINE = re.compile(rb"^-[DU].")


def config_line(file: bytes, command: bytes, build: bytes, root: bytes) -> bytes:
    """The baseline's `config\\t<source>\\t<options>` line for one entry: the
    -D, -U, -std, -include, -include-pch and -imacros options, the -Xclang
    forms of -include and -include-pch included, in their order."""
    t = shell_words(command)
    n = len(t)
    opts = b""
    i = 0
    while i < n:
        w = t[i]
        if w.startswith(b"@"):
            raise ResponseFile(file + b": " + w)
        # -Xclang hands the next word to the compiler itself, as CMake's
        # target_precompile_headers() does with -Xclang -include -Xclang <header>
        # and -Xclang -include-pch -Xclang <pch>.
        if (
            w == b"-Xclang"
            and i + 3 < n
            and t[i + 2] == b"-Xclang"
            and t[i + 1] in (b"-include", b"-include-pch")
        ):
            opts += b" " + t[i + 1] + b" " + _word(rel(t[i + 3], build, root))
            i += 3
        elif w == b"-include-pch" and i + 1 < n:
            opts += b" " + w + b" " + _word(rel(t[i + 1], build, root))
            i += 1
        elif not w.startswith(b"-include-pch") and _JOINED_INCLUDE.match(w):
            m = _JOINED_INCLUDE.match(w)
            head = w[: m.end() - 1]
            opts += b" " + head + b" " + _word(rel(w[m.end() - 1 :], build, root))
        elif _DEFINE.match(w) or w.startswith(b"-std="):
            opts += b" " + _word(rel(w, build, root))
        elif w in (b"-D", b"-U", b"-include", b"-imacros") and i + 1 < n:
            opts += b" " + w + b" " + _word(rel(t[i + 1], build, root))
            i += 1
        i += 1
    if opts.startswith(b" "):
        opts = opts[1:]
    return b"config\t" + norm(file, build, root) + b"\t" + or_dash(opts)


def config_mismatch(base: Sequence[bytes], cur: Sequence[bytes]) -> list[bytes]:
    """For each source present in both sorted sets of config lines whose
    option sets differ, a report of both sets, by source."""

    def sets(lines: Sequence[bytes]) -> dict[bytes, bytes]:
        out: dict[bytes, bytes] = {}
        for line in lines:
            # A field a line lacks is read as empty.
            source, options = (*line.split(b"\t")[1:3], b"", b"")[:2]
            out[source] = out.get(source, b"") + b"\n      " + options
        return out

    b, c = sets(base), sets(cur)
    return [
        b"  " + s + b"\n    baseline:" + b[s] + b"\n    current:" + c[s]
        for s in sorted(c)
        if s in b and b[s] != c[s]
    ]


# --- NOLINT directives --------------------------------------------------------

_DIRECTIVE = re.compile(
    rb"// NOLINT(NEXTLINE|BEGIN|END)?\([A-Za-z0-9_.+#-]+(,[A-Za-z0-9_.+#-]+)*\)"
)
_LEADING_BLOCK_COMMENT = re.compile(rb"^[ \t]*/\*(?:[^*]|\*+[^*/])*\*+/")
_P = 2147483647
_Q = 2147483629


class NolintScan:
    """The NOLINT scan over the files of one run: its keys, the checks the
    directives name, and the violations."""

    def __init__(self, build: bytes, root: bytes):
        self.build, self.root = build, root
        self.keys: list[bytes] = []
        self.checks: list[bytes] = []
        self.errors: list[bytes] = []

    def scan(self, filename: bytes, data: bytes) -> None:
        """Scans one file, filename being its path as find prints it."""
        file = norm(filename, self.build, self.root)
        pending: bytes | None = None
        depth = 0
        open_checks: dict[int, bytes] = {}
        open_line: dict[int, int] = {}
        open_key: dict[int, bytes] = {}
        h: dict[int, int] = {}
        g: dict[int, int] = {}

        def hash_line(s: bytes) -> None:
            for d in range(1, depth + 1):
                hd, gd = h[d], g[d]
                for c in s:
                    hd = (hd * 257 + c) % _P
                    gd = (gd * 65599 + c) % _Q
                h[d] = (hd * 257 + 10) % _P
                g[d] = (gd * 65599 + 10) % _Q

        def bad(fnr: int, msg: bytes) -> None:
            self.errors.append(file + b":" + str(fnr).encode() + b": " + msg)

        for fnr, line in enumerate(lines_of(data), start=1):
            # A CRLF line ending would read as text after the directive.
            if line.endswith(b"\r"):
                line = line[:-1]
            if pending is not None:
                self.keys.append(pending + b"\t" + or_dash(trim(line)))
                pending = None
            if b"NOLINT" not in line:
                hash_line(line)
                continue
            if line.count(b"NOLINT") != 1:
                bad(fnr, b"more than one NOLINT on the line")
                continue
            m = _DIRECTIVE.search(line)
            if m is None:
                bad(
                    fnr,
                    b"not a directive of the form // NOLINT[NEXTLINE|BEGIN|END](<checks>): <reason>",
                )
                continue
            text = m.group(0)
            before = line[: m.start()]
            rest = line[m.end() :]
            if before.endswith(b"/"):
                bad(fnr, b"the directive must follow // exactly, not ///")
                continue
            if text.startswith(b"// NOLINT("):
                # Code is what remains once leading block comments are set
                # aside, unless a line comment starts there, which makes the
                # rest comment too.
                code = before
                # A line commented out with // holds no code, though a */ in it
                # would read as closing a comment. On any other line, a */
                # before any /* closes a comment begun on an earlier line, a //
                # inside it, as in a URL, included.
                if re.match(rb"^[ \t]*//", code):
                    code = b""
                else:
                    c = code.find(b"*/")
                    o = code.find(b"/*")
                    if c >= 0 and (o < 0 or o > c):
                        code = code[c + 2 :]
                while True:
                    stripped = _LEADING_BLOCK_COMMENT.sub(b"", code, count=1)
                    if stripped == code:
                        break
                    code = stripped
                # A /* still left there is unclosed, so the directive sits inside it.
                if re.match(rb"^[ \t]*$", code) or re.match(rb"^[ \t]*/[/*]", code):
                    bad(
                        fnr,
                        b"NOLINT must follow code on its line; put NOLINTNEXTLINE above the code instead",
                    )
                    continue
            elif not re.match(rb"^[ \t]*$", before):
                bad(
                    fnr,
                    b"NOLINTNEXTLINE, NOLINTBEGIN and NOLINTEND must stand alone on their line",
                )
                continue
            rest = rest.rstrip(b" \t")
            kind = text[len(b"// NOLINT") :].split(b"(", 1)[0]
            lst = text.split(b"(", 1)[1][:-1]
            if kind == b"END":
                if rest != b"":
                    bad(fnr, b"NOLINTEND takes no reason")
                    continue
                if depth == 0:
                    bad(fnr, b"NOLINTEND(" + lst + b") closes no NOLINTBEGIN")
                    continue
                if open_checks[depth] != lst:
                    bad(
                        fnr,
                        b"NOLINTEND("
                        + lst
                        + b") closes NOLINTBEGIN("
                        + open_checks[depth]
                        + b") from line "
                        + str(open_line[depth]).encode(),
                    )
                    continue
                self.keys.append(
                    open_key[depth]
                    + b"\t#"
                    + str(h[depth]).encode()
                    + b"-"
                    + str(g[depth]).encode()
                )
                depth -= 1
                hash_line(line)
                continue
            if not re.match(rb"^: [A-Za-z]", rest):
                bad(
                    fnr,
                    b'the directive needs a reason: ": <reason>" starting with a letter',
                )
                continue
            self.checks.extend(lst.split(b","))
            key = b"nolint\t" + file + b"\t" + trim(line)
            if kind == b"":
                self.keys.append(key + b"\t-")
                hash_line(line)
            elif kind == b"NEXTLINE":
                pending = key
                hash_line(line)
            else:
                hash_line(line)
                depth += 1
                open_checks[depth] = lst
                open_line[depth] = fnr
                open_key[depth] = key
                h[depth] = g[depth] = 0
        if pending is not None:
            self.keys.append(pending + b"\t-")
        for d in range(depth, 0, -1):
            self.errors.append(
                file
                + b":"
                + str(open_line[d]).encode()
                + b": NOLINTBEGIN("
                + open_checks[d]
                + b") is never closed"
            )


# --- clang-tidy's output ------------------------------------------------------

_AT = rb":[0-9]+:[0-9]+: "
_WARNING = re.compile(_AT + rb"warning: ")
_DIAGNOSTIC = re.compile(_AT + rb"(warning|error|fatal error|note|remark): ")
_EXCERPT = re.compile(rb"^ *[0-9]* \| ")
# A check name is <module>-<name>, so it holds a `-`, and no space, `,` or `]`;
# clang-diagnostic ones can hold `+` and `#`, as in
# [clang-diagnostic-c++98-compat].
_CHECKS = re.compile(rb" \[[^] ,]*-[^] ,]*(,[^] ,]*-[^] ,]*)*\]$")


class NoCheckList(Exception):
    """A warning whose lines hold no [checks] list, so its checks cannot be
    told."""


def canon(p: bytes) -> bytes:
    """The path p without its `.` and `dir/..` steps, so that a header
    reached as include/x.h and as source/../include/x.h is one location, as
    clang can spell it both ways."""
    parts = p.split(b"/")
    stack: list[bytes] = []
    for i, part in enumerate(parts):
        if part == b"." or (part == b"" and i > 0):
            continue
        if part == b"..":
            if stack and stack[-1] != b".." and stack[-1] != b"":
                stack.pop()
                continue
            if len(stack) == 1 and stack[0] == b"":
                continue
        stack.append(part)
    if not stack:
        return b"."
    if len(stack) == 1 and stack[0] == b"":
        return b"/"
    return b"/".join(stack)


def absolute(p: bytes, cwd: bytes) -> bytes:
    """The path p, a relative one read from cwd, without the steps canon
    drops."""
    return canon(p if p.startswith(b"/") else cwd + b"/" + p)


def _emit(line: bytes, cwd: bytes) -> tuple[tuple[bytes, bytes], tuple[bytes, ...]]:
    m = _WARNING.search(line)
    orig = line[: m.start()]
    path = absolute(orig, cwd)
    pos = line[m.start() + 1 : m.end()][: -len(b": warning: ")]
    lc = pos.split(b":")
    rest = line[m.end() :]
    c = _CHECKS.search(rest)
    checks = rest[c.start() + 2 : c.end() - 1]
    msg = rest[: c.start()].replace(b"\t", b" ")
    return (orig, path), (path, lc[0], lc[1], checks, msg)


def parse_warnings(
    raw: bytes, cwd: bytes
) -> tuple[list[tuple[bytes, ...]], set[tuple[bytes, bytes]]]:
    """The warnings in run-clang-tidy's output, each once as (path, line,
    column, checks, message), sorted, and the (reported, canonical) path
    pairs. A relative path is read from cwd.

    A message can span lines, as a [[deprecated("...\\n...")]] text does. A
    warning's lines run until its source excerpt, the next diagnostic at a
    location, a progress line, or the output's end; the last of those lines
    that ends with what reads as the [checks] list ends the message."""
    warnings: set[tuple[bytes, ...]] = set()
    paths: set[tuple[bytes, bytes]] = set()
    pending: bytes | None = None
    best = b""

    def finish() -> None:
        nonlocal pending, best
        if pending is None:
            return
        if best == b"":
            raise NoCheckList(pending)
        pair, warning = _emit(best, cwd)
        paths.add(pair)
        warnings.add(warning)
        pending = None
        best = b""

    for line in lines_of(raw):
        if _EXCERPT.match(line):
            finish()
            continue
        if _DIAGNOSTIC.search(line) or is_progress(line):
            finish()
        if pending is not None:
            pending = pending + b" " + line
            if _CHECKS.search(line):
                best = pending
            continue
        if _WARNING.search(line):
            pending = line
            best = line if _CHECKS.search(line) else b""
    finish()
    return sorted(warnings, key=lambda w: b"\t".join(w)), paths


# The location in the name of an unnamed type or a lambda: `(lambda at P:L:C)`,
# and `(unnamed struct at P:L:C)` in LLVM 21, `struct (unnamed at P:L:C)` in
# LLVM 23. P is spelled as clang opened the file, so it can be relative. Only a
# P whose parentheses pair up, with none inside others, is read, so that P does
# not run on into the text after a parenthesis that closes something else.
_DECLARED = (
    rb"(?P<declared>\((?:lambda|(?:unnamed|anonymous)(?: [a-z_]+)?) at )"
    rb"(?P<file>(?:[^()]|\([^()]*\))+?)(?P<at>(?::[0-9]+){2})(?=\))"
)
# The characters that end any other path in a message, and, with =, those it
# can follow.
_ENDS = rb" '\"`()<>\[\]{},;:|"


def _message_path(names: Iterable[bytes]) -> re.Pattern[bytes]:
    """What can be a path in a message: P of _DECLARED, and what starts with /
    at the start of the message or after one of _ENDS or =, up to one of _ENDS,
    without the . ! or ? before that. One of names, which can hold those
    characters itself, is matched whole, the longest first."""
    whole = b"|".join(map(re.escape, sorted(names, key=len, reverse=True)))
    start = rb"(?<![^" + _ENDS + rb"=])"
    end = rb"(?=[.!?]*(?:[" + _ENDS + rb"]|$))"
    absolute_path = rb"/(?:[^" + _ENDS + rb"]*[^" + _ENDS + rb".!?])?"
    named = b"(?:" + whole + b")(?:" + absolute_path + b"|" + end + b")"
    path = b"(?P<path>" + named + b"|" + absolute_path + b")"
    line = rb"(?P<line>(?::[0-9]+){0,2}(?![\w\x80-\xff]))"
    return re.compile(_DECLARED + b"|" + start + path + line)


# clang's builtin headers, which each clang-tidy brings, wherever it is.
_BUILTIN_DIR = re.compile(
    rb"(.*/lib(?:32|64)?/clang/[0-9]+(?:\.[0-9]+)*/include)(?:/|$)"
)


class KeyPaths:
    """Writes the paths of `warning` keys from the tree, the build directory or
    an include directory in place of from /, where one is near enough.

    A file under the build directory or the tree is written as norm writes
    it. Any other is written <include>/<path>, by its path from one include
    directory: the deepest that holds it, else, of those that share the
    deepest parent directory with it, the one the fewest .. steps away, as in
    <include>/../src/x.h. A file that shares only / with each of them keeps
    its absolute path. The tree and the build directory themselves are written
    <root> and <build>, and an include directory outside them <include>.

    The include directories are those given, as the options spell them, a
    relative one read from build. clang's own headers are written from its
    lib/clang/<version>/include, wherever that lies."""

    def __init__(self, build: bytes, root: bytes, includes: Iterable[bytes]):
        self.build = build.rstrip(b"/") + b"/"
        self.root = root.rstrip(b"/") + b"/"
        spelled = [d for d in includes if d != b""]
        # / would hold every file and name none better than its absolute path.
        self.includes = {absolute(d, build).rstrip(b"/") for d in spelled} - {b""}
        # The directories as a message can spell them.
        known = {d.rstrip(b"/") for d in (build, root, *self.includes, *spelled)}
        self.known = {d for d in known if d.startswith(b"/")}
        self._message_path = _message_path(self.known)

    def path(self, p: bytes) -> bytes:
        """The name in keys of the file or directory p, the same for each
        spelling of it that absolute() reads as one path."""
        full = absolute(p, self.build)
        builtin = _BUILTIN_DIR.match(full)
        if builtin:
            return b"<include>" + full[builtin.end(1) :]
        if full + b"/" == self.build:
            return b"<build>"
        if full + b"/" == self.root:
            return b"<root>"
        named = norm(full, self.build, self.root)
        if named != full:
            return named
        parts = full.rstrip(b"/").split(b"/")

        def from_dir(d: bytes) -> tuple[bool, int, int]:
            """Whether d holds the file, how many leading parts the two paths
            share, the empty one before the first / included, and minus the ..
            steps from d."""
            steps = d.split(b"/")
            pairs = zip(parts, steps)
            shared = len(list(itertools.takewhile(lambda ab: ab[0] == ab[1], pairs)))
            return shared == len(steps), shared, shared - len(steps)

        _, shared, up = max(map(from_dir, self.includes), default=(False, 0, 0))
        if shared < 2:
            return full
        return b"/".join([b"<include>", *[b".."] * -up, *parts[shared:]])

    def message(self, msg: bytes, file: bytes) -> bytes:
        """The message msg of a warning in file, a path from parse_warnings, as
        its key writes it. The location of an unnamed type or a lambda, and an
        absolute path spelled from a known directory or naming file, as far as
        _message_path reads them, are written by path() and lose the line and
        column after them. Other text stays."""
        return self._rewrite(msg, file, lambda full, at: self.path(full))

    def identity(self, msg: bytes, file: bytes) -> bytes:
        """msg with the paths message() rewrites, as far as _message_path reads
        them, made canonical and the lines and columns after them kept, each
        between NULs, which no message holds. So it is equal for two messages
        that differ only in the . and .. steps of paths read to their end, and
        message() gives one text for two with an equal one."""
        return self._rewrite(
            msg, file, lambda full, at: b"\0" + full + b"\0" + at + b"\0"
        )

    def _rewrite(
        self, msg: bytes, file: bytes, written: Callable[[bytes, bytes], bytes]
    ) -> bytes:
        def replacement(m: re.Match[bytes]) -> bytes:
            full = absolute(m["file"] or m["path"], self.build)
            if m["declared"] is not None:
                return m["declared"] + written(full, m["at"])
            if full == file or self._from_known(m["path"]):
                return written(full, m["line"])
            return m[0]

        pattern = self._message_path
        if file in msg:
            # Where the pattern does not read its name to the end, that is
            # matched whole too.
            m = pattern.match(file)
            if m is None or m["path"] != file:
                pattern = _message_path({file, *self.known})
        return pattern.sub(replacement, msg)

    def _from_known(self, p: bytes) -> bool:
        """Whether p, as spelled, is a known directory, clang's own of the
        builtin headers included, or a path from one."""
        return _BUILTIN_DIR.match(p) is not None or any(
            (p + b"/").startswith(d + b"/") for d in self.known
        )


def distinct_warnings(
    warnings: Iterable[tuple[bytes, ...]], paths: KeyPaths
) -> list[tuple[bytes, ...]]:
    """The warnings, in their order, without those that differ from an earlier
    one only in the message, and there only as paths.identity() leaves out."""
    first: dict[tuple[bytes, ...], tuple[bytes, ...]] = {}
    for w in warnings:
        first.setdefault((*w[:4], paths.identity(w[4], w[0])), w)
    return list(first.values())


def analyzed_count(raw: bytes) -> bytes | None:
    """M from `Running clang-tidy for M files out of N ...` (LLVM 21) or
    `Running clang-tidy in T threads for M files out of N ...` (LLVM 23)."""
    for line in lines_of(raw):
        if re.match(rb"^Running clang-tidy .*for [0-9]+ files out of", line):
            fields = line.split()
            for i, f in enumerate(fields):
                if f == b"for" and i + 1 < len(fields):
                    return fields[i + 1]
    return None


_SAFE = re.compile(rb"[^A-Za-z0-9_@%+=:,./-]")


def shell_quote(s: bytes) -> bytes:
    """s as Python's shlex.quote writes it, but for the empty string, which
    stays empty."""
    if not _SAFE.search(s):
        return s
    return b"'" + s.replace(b"'", b"'\"'\"'") + b"'"


class Unattributed(Exception):
    """run-clang-tidy's output names no known source in a header, or has no
    header for a source."""


_PROCESSING = re.compile(rb"^[^ ]+ \([0-9]+/[0-9]+\) Processing file ")
_SUPPRESSED = re.compile(rb"^Suppressed [0-9]+ warnings \(")
_NOLINT_COUNT = re.compile(rb"[0-9]+ NOLINT[,)]")


def parse_suppressed(
    raw: bytes, sources: Sequence[bytes], build: bytes, root: bytes
) -> list[bytes]:
    """`suppressed\\t<source>\\t<count>` for each source, the count of
    diagnostics NOLINT suppressed in its translation unit, attributed by the
    run-clang-tidy header before it."""
    count = {s: 0 for s in sources}
    seen = set()
    current = b""
    for line in lines_of(raw):
        # LLVM 23 clang-tidy prints a line like "[1/1] (1/2) Processing file
        # <source>." for each compile command of a source the database lists
        # more than once; it is not a run-clang-tidy header.
        if is_progress(line) and _PROCESSING.match(line):
            continue
        if is_progress(line):
            # The header ends with the source: as it is in LLVM 21, and quoted
            # as shlex.quote does in LLVM 23.
            current = b""
            for s in sources:
                if line.endswith((s, shell_quote(s))):
                    current = s
            if current == b"":
                raise Unattributed(b"unmatched run-clang-tidy header: " + line)
            seen.add(current)
            continue
        if current != b"" and _SUPPRESSED.match(line):
            m = _NOLINT_COUNT.search(line)
            if m:
                count[current] = int(m.group(0)[: -len(b" NOLINT,")])
    for s in sources:
        if s not in seen:
            raise Unattributed(b"no run-clang-tidy output for " + s)
    return [
        b"suppressed\t" + norm(s, build, root) + b"\t" + str(count[s]).encode()
        for s in sources
    ]


def warning_key(
    warning: tuple[bytes, ...], line_text: bytes | None, paths: KeyPaths
) -> bytes:
    """The baseline key of one warning: file, checks, message and the text
    of the flagged line."""
    path, _, _, checks, msg = warning
    return (
        b"warning\t"
        + paths.path(path)
        + b"\t"
        + checks
        + b"\t"
        + paths.message(msg, path)
        + b"\t"
        + or_dash(trim(line_text if line_text is not None else b""))
    )


def baseline_counts(lines: Iterable[bytes]) -> dict[bytes, int]:
    """The counted keys of a baseline: the lines whose first tab-separated
    field is all digits, by the rest of the line, a later line for the same
    key replacing an earlier one."""
    out: dict[bytes, int] = {}
    for line in lines:
        head = line.split(b"\t", 1)[0]
        if re.fullmatch(rb"[0-9]+", head):
            out[line[len(head) + 1 :]] = int(head)
    return out


def count_diff(base: dict[bytes, int], cur: dict[bytes, int]) -> list[bytes]:
    """`<signed change>\\t<key>` for each key whose count changed, sorted by
    key."""
    out = []
    for k in set(base) | set(cur):
        d = cur.get(k, 0) - base.get(k, 0)
        if d != 0:
            out.append((b"%+d" % d) + b"\t" + k)
    return sorted(out, key=lambda line: (line.split(b"\t", 1)[1], line))

# cxx-check-hooks

[pre-commit](https://pre-commit.com/) hooks that check C++ code against a compile database: [include-what-you-use](https://github.com/include-what-you-use/include-what-you-use) (IWYU) on each header, and clang-tidy warnings against a committed baseline.

## The hooks

- **`iwyu`** runs IWYU on every header git tracks under the directories the configuration names, each as its own main file, with the options the project's sources compile with. It fails when IWYU asks a header to add or remove an include, cannot parse one, or reports an error on a mapping. It runs before each commit and each merge commit, whatever files the commit changes, since a change outside the headers, such as to the build or a submodule, can change the results.
- **`clang-tidy-baseline`** runs clang-tidy on every selected source in a compile database, normalizes the warnings, and compares them with a baseline file the project commits. It fails on any difference. It runs before a push ([what that covers](#running-by-hand)).

Both give their tool the system include directories the build's compiler searches for the sources' options, so that a tool built apart from the system, such as the clang-tidy wheel from PyPI, reads the standard library the build uses.

## Using the hooks

Add the repository to the project's `.pre-commit-config.yaml`, with `rev` set to one of this repository's release tags:

```yaml
default_install_hook_types: [pre-commit, pre-merge-commit, pre-push]
repos:
  - repo: https://github.com/ultimatile/cxx-check-hooks
    rev: <a release tag>
    hooks:
      - id: iwyu
      - id: clang-tidy-baseline
```

Then run `pre-commit install`, which installs the hook types `default_install_hook_types` lists; run it again whenever that list changes. The hooks need pre-commit 3.2.0 or later running on Python 3.9 or later, which pre-commit 3.6.0 or later guarantees. `SKIP=iwyu git commit` and `SKIP=clang-tidy-baseline git push` skip one hook.

The `iwyu` hook takes `cmake` and `include-what-you-use` from `PATH`. The `clang-tidy-baseline` hook installs clang-tidy itself, as the next section describes.

### The clang-tidy version

The `clang-tidy-baseline` hook pins clang-tidy by installing a [PyPI `clang-tidy` wheel](https://pypi.org/project/clang-tidy/) into its environment; this repository's `.pre-commit-hooks.yaml` names the default in `additional_dependencies`. The hook takes the pin from the wheel it finds installed beside it, and the baseline records the version line that clang-tidy prints. To pin another version, give the hook your own list:

```yaml
      - id: clang-tidy-baseline
        additional_dependencies: ["clang-tidy==23.1.3"]
```

pre-commit replaces the hook's list with yours, so the list must name the `clang-tidy` wheel. Some wheels ship no `run-clang-tidy.py`, 21.1.6 and 22.1.7 among them; with one of those, the hook takes `run-clang-tidy` from `PATH`.

## Configuration

Each hook reads its table of `.cxx-check-hooks.toml` at the project's git top level; `--config FILE` names another file. A key the tables do not define, a value of another type, and a path in `headers`, `sources`, `untracked`, `submodules`, `mapping-files`, `map-headers`, `read` or `template-dirs` that does not exist each stop the hook with a message naming it, as does a `mapping-files` entry that is not a file, a `map-headers` `to` that is not written `<x>` or `"x"`, and an empty `build-dir` or `baseline` of `[clang-tidy]`. An empty `headers` array is no error: the `iwyu` hook then checks no header, and of the table's paths only how they are written.

The entries of `headers`, `sources`, `untracked`, `submodules`, `mapping-files`, `read` and `template-dirs` and the `dir` of `map-headers` name something in the tree. `./x`, `a//b` and `a/./b` are read as `x` and `a/b`. An entry stops the hook when it is empty or absolute, holds `..`, ends in `/.`, or is spelled otherwise than on disk, in letter case or in Unicode form, where the directory that holds it can be listed; `[clang-tidy]` also refuses `.`. An `untracked` directory must hold no submodule, nor lie in a submodule of a submodule, since git would not list the files there; name directories inside a submodule instead.

A mapping file of `mapping-files`, and each file it refers to by `ref`, must be one git tracks, in the project or in a submodule that `submodules` lists; a symbolic link in the project that leads to one must be tracked too. The `dir` of `map-headers` must lie in no submodule that `submodules` does not list. The `iwyu` hook fails when IWYU reports an error on a mapping, which IWYU itself does not count as a failure. It cannot tell what IWYU leaves out of a mapping file without reporting it: what follows the closing bracket of the file's array, as a second array, and an `@` pattern that is no regular expression.

```toml
[iwyu]
# The configure commands, run in order in the project root, each an argument
# list; together they must rewrite <build-dir>/compile_commands.json.
configure = [
  ["cmake", "-E", "rm", "-rf", "build-iwyu/include"],
  ["cmake", "--fresh", "--preset", "dev", "-B", "build-iwyu", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"],
]
build-dir = "build-iwyu"
# Every file git tracks under these directories is checked as a main file.
headers = ["include/mylib"]
# The compile-database entries under these directories, with these
# suffixes, give the options; they must all compile with one set.
sources = ["source"]
source-suffixes = [".cpp", ".cc", ".cxx"]
# Directories where an untracked file, or a directory git cannot read, stops
# the check (default: headers).
untracked = ["include", "external/dep/include"]
# Submodules that must be checked out at the commit the index records, without edits;
# those that hold a mapping file or a map-headers dir must be listed.
submodules = ["external/dep"]
# IWYU mapping files the project commits.
mapping-files = ["iwyu.imp"]
# Options passed to IWYU with -Xiwyu, after the mappings. A mapping file named here
# need not be tracked; IWYU takes its path from the directory the sources compile in.
iwyu-args = ["--no_fwd_decls"]
# The IWYU version the headers were made clean with; another one warns, which
# pre-commit shows only when the hook fails or with --verbose.
version = "0.27"

# Every tracked header under dir with the suffix maps to `to`, except the one whose path
# under dir is the one `to` holds. A header is spelled by that path: <path> if IWYU
# searches dir as a system directory, as for -isystem, which CMake passes for SYSTEM
# directories, "path" if not, and both ways if it searches dir both ways. IWYU names a
# header by its path under the deepest directory it searches that holds it, so for the
# mapping to apply, that directory should be dir. A dir inside a submodule is listed in
# that submodule.
[[iwyu.map-headers]]
dir = "external/dep/include"
suffix = ".hpp"
to = "<dep.hpp>"

[clang-tidy]
# The build directory to analyze; clang-tidy-baseline re-runs CMake on it.
build-dir = "build-tidy"
# Shown where the build needs configuring.
configure-hint = "cmake --preset dev-tidy"
# The sources analyzed: the compile-database entries under these directories
# with these suffixes; as for [iwyu], they must all compile with one set of options.
sources = ["source"]
source-suffixes = [".cpp", ".cc", ".cxx"]
# Directories the analysis also reads: the NOLINT check and the untracked and
# ignored file checks cover these, `sources` and `template-dirs`.
read = ["include"]
# Templates <dir>/<path>.in that CMake fills in at <build-dir>/<dir>/<path>;
# the NOLINT check reads the filled-in header too.
template-dirs = ["include"]
baseline = ".clang-tidy-baseline"
```

The `iwyu` table needs `configure`, `build-dir`, `headers` and `sources`; the `clang-tidy` table needs `sources`. `build-dir`, `sources`, `read` and `template-dirs` of `[clang-tidy]` are relative to the tree analyzed, which `--root` can make another one; `baseline` is relative to the project.

The `iwyu` hook checks the configure's output by its inode and modification time: a configure that leaves an existing `compile_commands.json` in place, as one that does not export compile commands does, stops the hook. The hook removes no file of the project itself, so a project whose configure generates headers lists their removal as one of the `configure` commands, as the first command above does.

## Running by hand

`cxx-check-iwyu` checks the working tree with the `iwyu` table. `cxx-check-tidy-baseline` runs in one of three modes:

```bash
cxx-check-tidy-baseline            # count the warnings per check and per file
cxx-check-tidy-baseline --check    # compare them with the baseline
cxx-check-tidy-baseline --update   # rewrite the baseline
```

`pre-commit run clang-tidy-baseline --hook-stage manual` runs `--check` as the pre-push hook does. With the configured baseline, `--check` and `--update` need the clang-tidy wheel installed beside the package, whose version is the pin, and stop unless the clang-tidy they run, the wheel's own unless `CLANG_TIDY` names another, prints the version line `LLVM version X.Y.Z`, X.Y.Z being the first three parts of the pin. Run them with the version the project's hook installs, for example with [uv](https://docs.astral.sh/uv/):

```bash
env -u CLANG_TIDY uv run --no-project --with clang-tidy==<version> \
  --with "cxx-check-hooks @ git+https://github.com/ultimatile/cxx-check-hooks@<rev>" \
  cxx-check-tidy-baseline --update
```

`<version>` is the pin, and `<rev>` the `rev` of the project's `.pre-commit-config.yaml`. When `CLANG_TIDY` is set, it names the clang-tidy to run, and `run-clang-tidy` is taken from beside it, else from `PATH`. A `run-clang-tidy.py` other than that of the installed wheel runs as its first line says, so it needs the `python3` it names. An explicit `--baseline` that reaches the configured baseline, through a symbolic link or in another letter case too, counts as the configured one. With `--check` and `--update` the directory of the baseline must exist.

pre-commit gives the pre-push hook one of the refs a push sends, so a push of several refs is checked for one of them only; push one branch at a time. It runs no pre-push hook for a new ref whose commits the remote already has.

The pre-push hook and the manual stage analyze the working tree, so they stop unless the pushed commit is `HEAD`, and on a staged change, an untracked file, a submodule with changes to its tracked files or commits, an ignored file under the directories the analysis reads, or a file reached there through a symbolic link that git does not track; untracked or ignored editor and Finder files (`*~`, `*.swp`, `*.swo`, `#*#`, `.#*`, `.DS_Store`) do not count. `--update` likewise refuses, in a git checkout, while a file the analysis reads is not tracked, the headers CMake fills in aside. Where no git is on `PATH`, the working directory is the project and a run by hand makes none of these checks. A directory or file the analysis reads that it may not read, or the target of a link there, stops it. A push that reaches a root commit, such as the first push of a new repository, names no pushed commit to pre-commit, and the hook stops; check it with the manual stage and push with `SKIP=clang-tidy-baseline`.

### Comparing in another environment

The baseline belongs to the clang-tidy version and the build configuration it records. Without that environment, compare the change with its base commit in your own one, with the same clang-tidy for both runs:

```bash
git worktree add ../base <base commit>
git -C ../base submodule update --init --recursive
# Configure ../base and your tree the same way, with -DCMAKE_EXPORT_COMPILE_COMMANDS=ON.
cxx-check-tidy-baseline --update --baseline <file> --root ../base <build directory of ../base>
cxx-check-tidy-baseline --check --baseline <file> <build directory of your tree>
```

The configuration comes from the tree you run in, also for the base worktree. A `sources`, `read` or `template-dirs` directory that the base tree lacks reads as empty there, unless it holds the directory in another spelling, which stops the hook. `cxx-check-tidy-baseline` is here the script as installed; the commands the hook prints name the one that ran.

## The baseline

`--update` writes, after a header line, clang-tidy's version line, `config` lines holding each source's `-D`, `-U`, `-std`, `-include`, `-include-pch` and `-imacros` options (CMake's `-Xclang` forms of `-include` and `-include-pch` included), and counts of these keys:

- `warning`: the file, the checks, the message and the text of the flagged line, without its line number or the line and column after a path the hook rewrites in the message, so moving code changes no key but one whose message holds another line number;
- `nolint`: the file, the directive's line, and the line it covers, or for a `NOLINTBEGIN` block a checksum of the lines up to its `NOLINTEND`;
- `suppressed`: each source's count of diagnostics NOLINT directives suppress in its translation unit.

Paths are relative to the analyzed tree, and the build directory is written `<build>`; in the `config` lines' options, and where a message names the directory itself, the analyzed tree is written `<root>`. A warning in a header counts once, however many sources include it and whatever `.` and `..` steps lead to it, but for the paths the [Limits](#limits) name. `--check` compares nothing when the version differs, or when a source present on both sides has different options, because the counts would then differ for reasons other than the code; otherwise it prints each key whose count changed, with the change.

In a `warning` key, a file outside the analyzed tree and the build directory is written by its path from one of the directories clang-tidy searches for includes, as in `<include>/dep.hpp`, so that the key does not say where a dependency is installed, but for a file the [Limits](#limits) name. That directory is the deepest one that holds the file. Where none does, as for a header that a dependency includes with `#include "../src/x.hpp"`, it is the one that shares the deepest parent directory with the file, and of several such the nearest: `<include>/../src/x.hpp`. The headers clang itself brings are written from their own directory, wherever clang-tidy is installed. In the message, the hook rewrites two kinds of path the same way, as far as it [reads them](#limits): the location of an unnamed type or a lambda, and an absolute path that starts with the analyzed tree, the build directory or an include directory, or that names the file the warning is in.

### NOLINT directives

clang-tidy honors the text `NOLINT` anywhere on a line and in many spellings, some of which suppress every check. So every line containing `NOLINT`, in any file under the directories the analysis reads, editor and Finder files and what is named `.git` aside, and in the headers CMake fills in from templates, must be one directive in one of these forms, or the check fails:

```cpp
code; // NOLINT(<checks>): <reason>
// NOLINTNEXTLINE(<checks>): <reason>
// NOLINTBEGIN(<checks>): <reason>
// NOLINTEND(<checks>)
```

`NOLINT` follows the code it applies to; the other three stand alone on their line. `<checks>` is one or more check names, made of letters, digits, `.`, `_`, `-`, `+` and `#`, separated by commas without spaces or `*`. `<reason>` starts with a letter. Each `NOLINTEND` closes the innermost open `NOLINTBEGIN`, which must name the same checks.

### Limits

The check does not see a warning that replaces a fixed one with the same file, check, message and line text, nor one suppressed diagnostic replacing another under the same directives with every count unchanged, nor, in the rare case that the block's checksum collides, an edit inside a `NOLINTBEGIN` block. It records only the options named above, not, for example, `-O` or `-f` options, nor the versions of dependencies or of the standard library; a change in those can change the warnings.

In a `warning` key, two files with one path from their include directories, such as a `config.hpp` of each of two dependencies, are one file, so a warning that replaces one in the other goes unseen as above. The key of a file that lies near no include directory still depends on where files sit: it names each directory below the one they share, as in `<include>/../../dep-1.0/gen/x.h`, or is the absolute path when they share only `/`. This can happen to a file included by its absolute path, whose key can then change when only the checkout moves, and to one found through a directory the hook does not read from the compile commands, such as one that `ExtraArgs` in `.clang-tidy` or an option passed on by `-Xclang` adds. A change of the include directories can also change the one a file is named from, and so the keys of warnings in unchanged code.

In a message, the hook rewrites the location of an unnamed type or a lambda wherever its file lies, unless the file's path holds an unpaired parenthesis or one inside others. It reads any other path only where it is absolute and stands at the start of the message or after a space, a quote, a backtick, a bracket or one of `, ; : | =`. Such a path ends before the next of these characters but `=`, and before a full stop, `!` or `?` in front of that character or the end of the message; the name of a directory above, clang's own aside, or of the file the warning is in, where the message spells it without `.` and `..` steps, can hold all of them. The hook rewrites the path when it starts with one of those directories, clang's own included, or names that file. All else stays as clang-tidy prints it, line numbers included, such as a relative path, `-I/path`, or a path elsewhere. A `dir/..` step in a path is dropped even where `dir` is a symbolic link, so two warnings whose messages differ only in such a path can count as one. A file reached both through a symbolic link and by its real path counts as two.

The parsing assumes a build whose selected compile commands run in the build directory and use no response file, and the `run-clang-tidy` output of LLVM 21 or 23. It also assumes that source text does not imitate clang-tidy's own output: a diagnostic message that spans lines can be misread if one of its lines looks like a `file:L:C: warning:` line, a source excerpt line such as `   12 | `, or a check list such as `[module-check]`. A line holding a NUL byte is read up to that byte. Outside these bounds the hook stops where it can tell, and may otherwise miss a change.

## License

[Apache-2.0](LICENSE).

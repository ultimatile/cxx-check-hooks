"""The hooks run by pre-commit itself, from a commit of this repository, in
a project whose layout differs from tcapi-backend-cytnx's.

Slow: pre-commit builds each hook's environment and installs the clang-tidy
wheel from PyPI. Run with `-m slow`; they are deselected otherwise.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys

import pytest
from conftest import REPO, base_env, commit_more, git_init, need, sh, write_files

pytestmark = pytest.mark.slow

LAYOUT = {
    "CMakeLists.txt": (
        "cmake_minimum_required(VERSION 3.24)\nproject(other CXX)\nset(CMAKE_CXX_STANDARD 17)\nset(CMAKE_CXX_EXTENSIONS OFF)\n"
        "add_library(other impl/one.cpp impl/two.cpp)\n"
        "target_include_directories(other PRIVATE inc third_party/dep/include)\n"
    ),
    "inc/other/api.h": "#pragma once\n#include <cstddef>\n\ninline std::size_t api_size() { return sizeof(long); }\n",
    "inc/other/uses_dep.h": "#pragma once\n#include <dep.hpp>\n\ninline int dep_value(const Dep& d) { return d.v; }\n",
    "impl/one.cpp": '#include "other/api.h"\nint* one() { return 0; }\n',
    "impl/two.cpp": '#include "other/api.h"\nstd::size_t two() { return api_size(); }\n',
    ".clang-tidy": "Checks: '-*,modernize-use-nullptr'\nHeaderFilterRegex: '.*/inc/.*'\n",
    ".gitignore": "out-*/\n",
    ".cxx-check-hooks.toml": (
        "[iwyu]\n"
        'configure = [["cmake", "--fresh", "-S", ".", "-B", "out-iwyu", "-G", "Ninja", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]]\n'
        'build-dir = "out-iwyu"\nheaders = ["inc/other"]\nsources = ["impl"]\n'
        'untracked = ["inc", "third_party/dep/include"]\nsubmodules = ["third_party/dep"]\n\n'
        "[[iwyu.map-headers]]\n"
        'dir = "third_party/dep/include"\nsuffix = ".hpp"\nto = "<dep.hpp>"\n\n'
        "[clang-tidy]\n"
        'build-dir = "out-tidy"\nsources = ["impl"]\nread = ["inc"]\nbaseline = "tidy-baseline.txt"\n'
    ),
}
DEP = {
    "include/dep.hpp": '#pragma once\n#include "dep_impl.hpp"\n',
    "include/dep_impl.hpp": "#pragma once\nstruct Dep { int v; };\n",
}


def config(sha: str, hookrepo, extra_deps: str | None = None) -> str:
    deps = f"\n        additional_dependencies: {extra_deps}" if extra_deps else ""
    return (
        "default_install_hook_types: [pre-commit, pre-push]\n"
        f"repos:\n  - repo: {hookrepo}\n    rev: {sha}\n    hooks:\n"
        f"      - id: iwyu\n      - id: clang-tidy-baseline{deps}\n"
    )


@pytest.fixture(scope="module")
def hookrepo(tmp_path_factory):
    need("pre-commit", "cmake", "ninja", "include-what-you-use", "clang-tidy-wheel")
    tmp = tmp_path_factory.mktemp("hooks")
    env = base_env(tmp)
    dst = tmp / "cxx-check-hooks"
    files = sh(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        REPO,
        env,
    ).stdout.split(b"\0")
    for f in filter(None, files):
        src = REPO / os.fsdecode(f)
        if src.is_file():
            (dst / os.fsdecode(f)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst / os.fsdecode(f))
    git_init(dst, env)
    sha = sh(["git", "rev-parse", "HEAD"], dst, env).stdout.decode().strip()
    return dst, sha, tmp / "pre-commit-home"


@pytest.fixture
def consumer(tmp_path, hookrepo):
    dst, sha, home = hookrepo
    env = base_env(tmp_path)
    env["PRE_COMMIT_HOME"] = str(home)
    root = tmp_path / "consumer"
    root.mkdir()
    dep = tmp_path / "dep"
    dep.mkdir()
    write_files(dep, DEP)
    git_init(dep, env)
    write_files(root, LAYOUT)
    (root / ".pre-commit-config.yaml").write_text(config(sha, dst))
    sh(["git", "init", "-q"], root, env)
    sh(["git", "submodule", "add", "-q", dep, "third_party/dep"], root, env)
    sh(["git", "add", "-A"], root, env)
    sh(["git", "commit", "-q", "-m", "consumer"], root, env)
    sh(
        [
            "cmake",
            "-S",
            root,
            "-B",
            root / "out-tidy",
            "-G",
            "Ninja",
            "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
        ],
        root,
        env,
    )
    # The baseline, written with the clang-tidy the hook pins.
    sh([sys.executable, "-m", "cxx_check_hooks.tidy", "--update"], root, env)
    sh(["git", "add", "tidy-baseline.txt"], root, env)
    sh(["git", "commit", "-q", "-m", "baseline"], root, env)
    return root, env, dst, sha


def pre_commit(root, env, *args, exe=("pre-commit",)):
    return subprocess.run(
        [*exe, *args],
        check=False,
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def test_manual_run_of_both_hooks(consumer):
    root, env, _, _ = consumer
    r = pre_commit(root, env, "run", "--all-files", "--hook-stage", "manual")
    out = r.stdout.decode()
    assert r.returncode == 0, out
    assert (
        "include-what-you-use" in out
        and "clang-tidy baseline" in out
        and "Passed" in out
    )


def test_override_replaces_the_pin(consumer):
    root, env, dst, sha = consumer
    (root / ".pre-commit-config.yaml").write_text(
        config(sha, dst, '["clang-tidy==22.1.8"]')
    )
    sh(["git", "commit", "-q", "-am", "override"], root, env)
    r = pre_commit(root, env, "run", "clang-tidy-baseline", "--hook-stage", "manual")
    out = r.stdout.decode()
    assert r.returncode == 1, out
    assert (
        "clang-tidy version differs from the baseline" in out
        and "running:  LLVM version 22.1.8" in out
    )


def test_commit_checks_the_staged_tree(consumer):
    root, env, _, _ = consumer
    assert pre_commit(root, env, "install").returncode == 0
    sub = root / "third_party/dep"
    commit_more(sub, env)
    sh(["git", "add", "third_party/dep"], root, env)
    # An unstaged edit IWYU would reject; pre-commit sets it aside.
    with open(root / "inc/other/api.h", "a") as f:
        f.write("#include <vector>\n")
    r = sh(["git", "commit", "-m", "bump dep"], root, env, check=False)
    out = r.stdout.decode() + r.stderr.decode()
    assert r.returncode == 0, out
    assert "include-what-you-use" in out and "Passed" in out
    assert (root / "inc/other/api.h").read_text().endswith("#include <vector>\n")


def test_commit_checks_the_staged_mapping(consumer):
    root, env, _, _ = consumer
    cfg = root / ".cxx-check-hooks.toml"
    text = cfg.read_text()
    table = "\n[[iwyu.map-headers]]"
    assert text.count(table) == 1
    cfg.write_text(text.replace(table, f'mapping-files = ["map.imp"]\n{table}'))
    mapping = root / "map.imp"
    assert pre_commit(root, env, "install").returncode == 0

    def commits(staged, left):
        mapping.write_text(staged)
        sh(["git", "add", "-A"], root, env)
        mapping.write_text(left)
        r = sh(["git", "commit", "-m", "mapping"], root, env, check=False)
        assert mapping.read_text() == left
        return r.returncode, r.stdout.decode() + r.stderr.decode()

    # pre-commit sets an unstaged edit aside, whichever of the two is broken.
    code, out = commits("[]", "[")
    assert code == 0 and "Passed" in out, out
    code, out = commits("[", "[]")
    assert code == 1 and "IWYU reports errors on the mappings" in out, out
    # A new mapping file that refers to one of a listed submodule.
    sub = root / "third_party/dep"
    (sub / "dep.imp").write_text("[]")
    commit_more(sub, env)
    mapping.unlink()
    mapping = root / "new.imp"
    cfg.write_text(cfg.read_text().replace('"map.imp"', '"new.imp"'))
    new = '[{"ref": "third_party/dep/dep.imp"}]'
    code, out = commits(new, new)
    assert code == 0 and "Passed" in out, out


def test_push(consumer, tmp_path):
    root, env, _, _ = consumer
    assert pre_commit(root, env, "install").returncode == 0
    remote = tmp_path / "remote.git"
    sh(["git", "init", "-q", "--bare", remote], tmp_path, env)
    sh(["git", "remote", "add", "origin", remote], root, env)
    # The first push reaches a root commit, for which pre-commit names no commit.
    first = sh(["git", "push", "-q", "origin", "HEAD:main"], root, env, check=False)
    out = first.stdout.decode() + first.stderr.decode()
    assert (
        first.returncode != 0 and "pre-commit did not say which commit is pushed" in out
    ), out
    skip = dict(env, SKIP="clang-tidy-baseline")
    sh(["git", "push", "-q", "origin", "HEAD:main"], root, skip)
    sh(["git", "commit", "-q", "--allow-empty", "-m", "next"], root, env)
    second = sh(["git", "push", "origin", "HEAD:main"], root, env, check=False)
    out = second.stdout.decode() + second.stderr.decode()
    assert second.returncode == 0, out
    assert "clang-tidy baseline" in out and "Passed" in out


def test_pre_commit_3_6_on_python_3_9(consumer, tmp_path):
    need("uv")
    root, env, _, _ = consumer
    env = dict(env, PRE_COMMIT_HOME=str(tmp_path / "home39"))
    exe = (
        "uv",
        "tool",
        "run",
        "--python",
        "3.9",
        "--from",
        "pre-commit==3.6.0",
        "pre-commit",
    )
    r = pre_commit(root, env, "run", "--all-files", "--hook-stage", "manual", exe=exe)
    out = r.stdout.decode()
    assert r.returncode == 0, out
    assert "Passed" in out


OTHER_REPOSITORY = """
find_package(Git REQUIRED)
foreach(args "init;-q;@HERE@/new" "-C;@HERE@;checkout;-q;v1" "-C;@HERE@;reset;-q;--hard;v1")
  execute_process(COMMAND ${GIT_EXECUTABLE} ${args} COMMAND_ERROR_IS_FATAL ANY)
endforeach()
"""


def state(root, env):
    """What a git run in the wrong repository would change of root's."""
    return [
        sh(["git", *args], root, env).stdout
        for args in (
            ["rev-parse", "HEAD"],
            ["symbolic-ref", "HEAD"],
            ["for-each-ref", "refs/heads", "refs/tags"],
            ["config", "--local", "--list"],
            ["status", "--porcelain"],
        )
    ]


def test_push_from_a_worktree_leaves_the_project_alone(consumer, tmp_path):
    root, env, _, _ = consumer
    other = tmp_path / "other"
    other.mkdir()
    write_files(other, {"f": "1"})
    git_init(other, env)
    sh(["git", "tag", "v1"], other, env)
    sh(["git", "commit", "-q", "--allow-empty", "-m", "2"], other, env)
    # The project has a tag of the same name, on a commit before the one pushed.
    sh(["git", "tag", "v1", "HEAD~1"], root, env)
    with open(root / "CMakeLists.txt", "a") as f:
        f.write(OTHER_REPOSITORY.replace("@HERE@", str(other)))
    sh(["git", "commit", "-q", "-am", "configure"], root, env)
    remote = tmp_path / "remote.git"
    sh(["git", "init", "-q", "--bare", remote], tmp_path, env)
    sh(["git", "remote", "add", "origin", remote], root, env)
    sh(["git", "push", "-q", "origin", "HEAD:main"], root, env)
    assert pre_commit(root, env, "install").returncode == 0
    tree = tmp_path / "wt"
    sh(["git", "worktree", "add", "-q", "-b", "side", tree], root, env)
    sh(["git", "submodule", "update", "-q", "--init"], tree, env)
    sh(["cmake", "-S", tree, "-B", tree / "out-tidy", "-G", "Ninja"], tree, env)
    sh(["git", "-C", other, "checkout", "-q", "main"], other, env)
    sh(["git", "commit", "-q", "--allow-empty", "-m", "next"], tree, env)
    before = state(root, env), state(tree, env)
    r = sh(["git", "push", "origin", "side"], tree, env, check=False)
    out = r.stdout.decode() + r.stderr.decode()
    assert r.returncode == 0 and "clang-tidy baseline" in out, out
    assert (state(root, env), state(tree, env)) == before
    # The configure reached the other repository.
    heads = [
        sh(["git", "rev-parse", ref], other, env).stdout for ref in ("HEAD", "v1^{}")
    ]
    assert heads[0] == heads[1] and (other / "new" / ".git").is_dir()


def test_advice_of_a_push_runs_where_the_user_is(consumer, tmp_path):
    root, env, _, _ = consumer
    assert pre_commit(root, env, "install").returncode == 0
    remote = tmp_path / "remote.git"
    sh(["git", "init", "-q", "--bare", remote], tmp_path, env)
    sh(["git", "remote", "add", "origin", remote], root, env)
    skip = dict(env, SKIP="clang-tidy-baseline")
    sh(["git", "push", "-q", "origin", "HEAD:main"], root, skip)
    base = tmp_path / "base"
    sh(["git", "worktree", "add", "-q", base], root, env)
    with open(root / "CMakeLists.txt", "a") as f:
        f.write("target_compile_definitions(other PRIVATE CHANGED=1)\n")
    sh(["git", "commit", "-q", "-am", "options"], root, env)
    r = sh(["git", "push", "origin", "HEAD:main"], root, env, check=False)
    out = (r.stdout + r.stderr).decode()
    assert r.returncode != 0 and "compile options differ from the baseline" in out, out
    sh(["git", "submodule", "update", "-q", "--init"], base, env)
    configure = ["-G", "Ninja", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]
    sh(["cmake", "-S", base, "-B", base / "b", *configure], base, env)
    fill = {
        "<dir's build directory>": base / "b",
        "<this tree's build directory>": root / "out-tidy",
        "<file>": tmp_path / "file.txt",
        "<dir>": base,
    }
    # A shell whose PATH holds neither the hook's environment nor this one.
    plain = os.pathsep.join(
        x for x in env["PATH"].split(os.pathsep) if x != os.path.dirname(sys.executable)
    )
    for marker, code in (("--update --baseline <file>", 0), ("--check --baseline", 1)):
        line = re.search(rf"(?m)^  (.*{marker}.*)$", out).group(1)
        for k, v in fill.items():
            line = line.replace(k, shlex.quote(str(v)))
        r = sh(["sh", "-c", line], root / "inc", dict(env, PATH=plain), check=False)
        said = r.stdout.decode() + r.stderr.decode()
        assert r.returncode == code, (line, said)
    # The tree it names is compared: its options differ from the base's.
    assert "compile options differ from the baseline" in said

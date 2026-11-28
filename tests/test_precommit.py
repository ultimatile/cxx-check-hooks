"""The hooks run by pre-commit itself, from a commit of this repository, in
a project whose layout differs from tcapi-backend-cytnx's.

Slow: pre-commit builds each hook's environment and installs the clang-tidy
wheel from PyPI. Run with `-m slow`; they are deselected otherwise.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest
from conftest import REPO, base_env, git_init, need, sh, write_files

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
    (sub / "include/more.hpp").write_text("#pragma once\n")
    sh(["git", "add", "-A"], sub, env)
    sh(["git", "commit", "-q", "-m", "more"], sub, env)
    sh(["git", "add", "third_party/dep"], root, env)
    # An unstaged edit IWYU would reject; pre-commit sets it aside.
    with open(root / "inc/other/api.h", "a") as f:
        f.write("#include <vector>\n")
    r = sh(["git", "commit", "-m", "bump dep"], root, env, check=False)
    out = r.stdout.decode() + r.stderr.decode()
    assert r.returncode == 0, out
    assert "include-what-you-use" in out and "Passed" in out
    assert (root / "inc/other/api.h").read_text().endswith("#include <vector>\n")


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

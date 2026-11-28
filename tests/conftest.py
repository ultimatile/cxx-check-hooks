"""Shared fixtures: scratch projects, the vendored oracle, and runs of both."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "fixtures"
ORACLE = REPO / "tests" / "oracle"
BIN = Path(sys.executable).parent


def wheel_version() -> str | None:
    try:
        return importlib.metadata.version("clang-tidy")
    except importlib.metadata.PackageNotFoundError:
        return None


def skip_unless_required(reason: str) -> None:
    """Skips the test, or, where CXX_CHECK_HOOKS_REQUIRE_TOOLS=1 says every
    test must run, as in CI, fails it naming the reason."""
    if os.environ.get("CXX_CHECK_HOOKS_REQUIRE_TOOLS") == "1":
        pytest.fail(
            f"CXX_CHECK_HOOKS_REQUIRE_TOOLS=1, and this test cannot run: {reason}"
        )
    pytest.skip(reason)


def need(*tools: str) -> None:
    """Skips the test unless every tool is on PATH; `clang-tidy-wheel` stands
    for the clang-tidy distribution in this environment."""
    for tool in tools:
        if tool == "clang-tidy-wheel":
            if wheel_version() is None:
                skip_unless_required(
                    "the clang-tidy wheel is not installed (install the dev dependency group)"
                )
        elif shutil.which(tool) is None:
            skip_unless_required(f"{tool} is not on PATH")


# The awk program tidy-count.sh passes to `find -exec awk ... {} +` holds an
# empty block `{}`, which GNU findutils rejects as a second `{}` in that
# -exec, so the original cannot run under it. The staged copy writes the block
# `{ }`, which awk reads alike; the vendored file stays as upstream wrote it.
GNU_FIND_SUBSTITUTION = (', "", code)) {}', ', "", code)) { }')


def stage_tidy_count(src: Path, dst: Path) -> None:
    text = src.read_text()
    old, new = GNU_FIND_SUBSTITUTION
    if text.count(old) != 1:
        raise AssertionError(
            f"{src} holds {old!r} {text.count(old)} times, not once, so the staged copy cannot be "
            "made to run under GNU findutils; adjust GNU_FIND_SUBSTITUTION, or drop it if the "
            "script no longer needs it"
        )
    dst.write_text(text.replace(old, new))
    dst.chmod(0o755)


def base_env(tmp: Path) -> dict:
    """An environment whose git ignores the user's configuration, whose PATH
    starts with this environment's bin, and with no pre-commit or CLANG_TIDY
    variables."""
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("PRE_COMMIT", "GIT_"))
    }
    env.pop("CLANG_TIDY", None)
    gitconfig = tmp / "gitconfig"
    if not gitconfig.exists():
        gitconfig.write_text(
            "[user]\n\tname = test\n\temail = test@example.com\n"
            '[init]\n\tdefaultBranch = main\n[protocol "file"]\n\tallow = always\n'
        )
    env["GIT_CONFIG_GLOBAL"] = str(gitconfig)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["PATH"] = f"{BIN}{os.pathsep}{env.get('PATH', '')}"
    return env


def sh(args, cwd: Path, env: dict, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        [str(a) for a in args], check=False, cwd=cwd, env=env, capture_output=True
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"{args} failed ({result.returncode}):\n{result.stdout.decode(errors='replace')}\n"
            f"{result.stderr.decode(errors='replace')}"
        )
    return result


def git_init(path: Path, env: dict) -> None:
    sh(["git", "init", "-q"], path, env)
    sh(["git", "add", "-A"], path, env)
    sh(["git", "commit", "-q", "-m", "fixture"], path, env)


def write_files(root: Path, files: dict) -> None:
    for name, content in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            p.unlink()
        elif isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)


class Project:
    """A scratch copy of a fixture project, with helpers to run the oracle
    and the port on it."""

    def __init__(self, tmp: Path, fixture: str, name: str = "fx"):
        self.tmp = tmp
        self.root = tmp / name
        shutil.copytree(FIXTURES / fixture, self.root, symlinks=True)
        self.env = base_env(tmp)
        self.oracle = tmp / "oracle-repo"
        if not self.oracle.exists():
            (self.oracle / "scripts").mkdir(parents=True)
            stage_tidy_count(
                ORACLE / "tidy-count.sh", self.oracle / "scripts" / "tidy-count.sh"
            )
            for f in ("system_includes.py", "iwyu-check.py"):
                shutil.copy2(ORACLE / f, self.oracle / "scripts" / f)
            # The oracle reads the pin from its repository's configuration.
            (self.oracle / ".pre-commit-config.yaml").write_text(
                "repos:\n  - repo: local\n    hooks:\n      - id: clang-tidy-baseline\n"
                f'        additional_dependencies: ["clang-tidy=={wheel_version() or "23.1.4"}"]\n'
            )

    def write(self, files: dict) -> None:
        write_files(self.root, files)

    def configure(
        self, *extra: str, build: str = "build", source: Path | None = None
    ) -> Path:
        src = source or self.root
        sh(
            [
                "cmake",
                "-S",
                src,
                "-B",
                src / build,
                "-G",
                "Ninja",
                "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                *extra,
            ],
            src,
            self.env,
        )
        return src / build

    def oracle_tidy(self, *args, env: dict | None = None, cwd: Path | None = None):
        return sh(
            ["bash", self.oracle / "scripts" / "tidy-count.sh", *args],
            cwd or self.root,
            env or self.env,
            check=False,
        )

    def port_tidy(self, *args, env: dict | None = None, cwd: Path | None = None):
        return sh(
            [sys.executable, "-m", "cxx_check_hooks.tidy", *args],
            cwd or self.root,
            env or self.env,
            check=False,
        )

    def port_iwyu(self, *args, env: dict | None = None, cwd: Path | None = None):
        return sh(
            [sys.executable, "-m", "cxx_check_hooks.iwyu", *args],
            cwd or self.root,
            env or self.env,
            check=False,
        )


@pytest.fixture
def project(tmp_path):
    return lambda fixture, name="fx": Project(tmp_path, fixture, name)


def body(baseline: Path) -> bytes:
    """A baseline without its header line, the one intended difference."""
    return baseline.read_bytes().split(b"\n", 1)[1]


def diagnostics(stderr: bytes) -> list:
    """The error lines and the entries they list, sorted: the part of a
    stop's message both scripts share. The recovery advice after it, which
    the port rewrites, is left out."""
    keep = []
    listing = False
    for line in stderr.split(b"\n"):
        if line.startswith(b"error:"):
            listing = True
            keep.append(line)
        elif listing and (
            line.startswith(b"  ") or (line[:1] in (b"+", b"-") and b"\t" in line)
        ):
            keep.append(line)
        else:
            listing = False
    return sorted(keep)

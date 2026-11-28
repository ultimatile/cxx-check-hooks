"""The hook manifest, and the pin it shares with the package and the tests."""

from __future__ import annotations

import re
import sys

from conftest import REPO

from cxx_check_hooks import DEFAULT_CLANG_TIDY_PIN

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


def hooks():
    """The manifest's hooks, read without a YAML parser: each `- id:` item and
    its `key: value` lines."""
    out, cur = {}, None
    for line in (REPO / ".pre-commit-hooks.yaml").read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        m = re.match(r"^- id: (\S+)$", line)
        if m:
            cur = out.setdefault(m.group(1), {})
            continue
        k, _, v = line.strip().partition(": ")
        cur[k] = v
    return out


def test_hook_ids_and_entries():
    h = hooks()
    assert set(h) == {"iwyu", "clang-tidy-baseline"}
    assert h["iwyu"]["entry"] == "cxx-check-iwyu"
    assert (
        h["clang-tidy-baseline"]["entry"]
        == "env -u CLANG_TIDY cxx-check-tidy-baseline --check"
    )
    assert h["iwyu"]["stages"] == "[pre-commit, pre-merge-commit, manual]"
    assert h["clang-tidy-baseline"]["stages"] == "[pre-push, manual]"
    for hook in h.values():
        assert hook["language"] == "python"
        assert hook["pass_filenames"] == "false"
        assert hook["always_run"] == "true"


def test_entries_are_console_scripts():
    scripts = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts == {
        "cxx-check-iwyu": "cxx_check_hooks.iwyu:main",
        "cxx-check-tidy-baseline": "cxx_check_hooks.tidy:main",
    }


def test_pin_is_one_value():
    manifest = hooks()["clang-tidy-baseline"]["additional_dependencies"]
    assert manifest == f'["clang-tidy=={DEFAULT_CLANG_TIDY_PIN}"]'
    dev = tomllib.loads((REPO / "pyproject.toml").read_text())["dependency-groups"][
        "dev"
    ]
    assert f"clang-tidy=={DEFAULT_CLANG_TIDY_PIN}" in dev

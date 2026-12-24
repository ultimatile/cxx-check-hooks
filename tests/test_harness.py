"""The test harness's own guards: the staged oracle copy, skips that CI turns
into failures, and hook runs that must succeed."""

from __future__ import annotations

import pytest
from conftest import GNU_FIND_SUBSTITUTION, ORACLE, need, stage_tidy_count


def test_staged_copy_differs_only_by_the_substitution(tmp_path):
    out = tmp_path / "tidy-count.sh"
    stage_tidy_count(ORACLE / "tidy-count.sh", out)
    old, new = GNU_FIND_SUBSTITUTION
    original = (ORACLE / "tidy-count.sh").read_text()
    assert out.read_text() == original.replace(old, new)
    assert out.read_text().count(new) == 1 and old not in out.read_text()


@pytest.mark.parametrize("times", [0, 2])
def test_substitution_must_apply_once(tmp_path, times):
    old, _ = GNU_FIND_SUBSTITUTION
    src = tmp_path / "src.sh"
    src.write_text("echo\n" + (old + "\n") * times)
    with pytest.raises(
        AssertionError, match="cannot be made to run under GNU findutils"
    ):
        stage_tidy_count(src, tmp_path / "out.sh")


def test_missing_tool_skips(monkeypatch):
    monkeypatch.delenv("CXX_CHECK_HOOKS_REQUIRE_TOOLS", raising=False)
    with pytest.raises(pytest.skip.Exception, match="no-such-tool-xyz is not on PATH"):
        need("no-such-tool-xyz")


def test_missing_tool_fails_when_required(monkeypatch):
    monkeypatch.setenv("CXX_CHECK_HOOKS_REQUIRE_TOOLS", "1")
    with pytest.raises(pytest.fail.Exception, match="no-such-tool-xyz is not on PATH"):
        need("no-such-tool-xyz")


def test_run_that_must_succeed(project):
    p = project("tidy/basic")
    assert b"Usage: cxx-check-tidy-baseline" in p.port_tidy_ok("--help").stdout
    # Without the helper's message, pytest prints the result, which holds a
    # stderr as short as this one too, but does not start with it.
    with pytest.raises(AssertionError, match="^error: unknown option: --bogus"):
        p.port_tidy_ok("--bogus")
    # In this encoding the hook writes the letter as one byte, not as UTF-8.
    env = dict(p.env, PYTHONIOENCODING="latin-1")
    with pytest.raises(AssertionError, match="^error: source tree /no/\ufffd not"):
        p.port_tidy_ok("--root", "/no/\xe9", env=env)

"""The compile database must be rewritten by the configure, and the hook
itself removes and renames nothing."""

from __future__ import annotations

import os
import sys

import pytest

from cxx_check_hooks.common import refresh_database

PY = sys.executable


def write_cmd(path, text="new", mode="w"):
    return [PY, "-c", f"open({str(path)!r}, {mode!r}).write({text!r})"]


def replace_cmd(path, text="same"):
    # A write to a new file moved over the old one, as CMake does.
    tmp = f"{path}.tmp"
    return [
        PY,
        "-c",
        f"import os; open({tmp!r}, 'w').write({text!r}); os.replace({tmp!r}, {str(path)!r})",
    ]


def test_rewritten_with_same_content_passes(tmp_path):
    db = tmp_path / "compile_commands.json"
    db.write_text("same")
    refresh_database(db, [replace_cmd(db, "same")], tmp_path)
    assert db.read_text() == "same"


def test_rewritten_in_place_passes(tmp_path):
    db = tmp_path / "compile_commands.json"
    db.write_text("old")
    os.utime(db, ns=(0, 0))
    inode = os.stat(db).st_ino
    refresh_database(db, [write_cmd(db, "new")], tmp_path)
    assert os.stat(db).st_ino == inode and db.read_text() == "new"


def test_created_passes(tmp_path):
    db = tmp_path / "compile_commands.json"
    refresh_database(db, [write_cmd(db)], tmp_path)


@pytest.mark.parametrize("content", ["tracked or hand-edited", ""])
def test_left_in_place_stops_and_keeps_the_file(tmp_path, capsys, content):
    db = tmp_path / "compile_commands.json"
    db.write_text(content)
    before = os.stat(db)
    with pytest.raises(SystemExit):
        refresh_database(db, [[PY, "-c", "pass"]], tmp_path)
    assert "was not rewritten" in capsys.readouterr().err
    after = os.stat(db)
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert db.read_text() == content
    assert sorted(os.listdir(tmp_path)) == ["compile_commands.json"]


def test_missing_stops(tmp_path, capsys):
    with pytest.raises(SystemExit):
        refresh_database(
            tmp_path / "compile_commands.json", [[PY, "-c", "pass"]], tmp_path
        )
    assert "was not written" in capsys.readouterr().err


def test_directory_stops(tmp_path, capsys):
    (tmp_path / "compile_commands.json").mkdir()
    with pytest.raises(SystemExit):
        refresh_database(
            tmp_path / "compile_commands.json", [[PY, "-c", "pass"]], tmp_path
        )
    assert "was not written" in capsys.readouterr().err


def test_failing_configure_stops_and_keeps_the_file(tmp_path, capsys):
    db = tmp_path / "compile_commands.json"
    db.write_text("keep")
    with pytest.raises(SystemExit):
        refresh_database(db, [[PY, "-c", "import sys; sys.exit(3)"]], tmp_path)
    assert "failed" in capsys.readouterr().err
    assert db.read_text() == "keep"

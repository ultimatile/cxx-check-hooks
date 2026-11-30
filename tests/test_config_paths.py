"""Paths the configuration names must exist and select what they claim to."""

from __future__ import annotations

import os
import sys

import pytest
from conftest import (
    base_env,
    git_init,
    needs_permissions,
    permissions,
    sh,
    stops,
    write_files,
)

from cxx_check_hooks import config as c


@pytest.fixture
def repo(tmp_path, monkeypatch):
    env = base_env(tmp_path)
    for k in list(os.environ):
        if k.startswith("GIT_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", env["GIT_CONFIG_GLOBAL"])
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "p"
    root.mkdir()
    write_files(
        root,
        {
            "include/a.h": "",
            "source/a.cpp": "",
            "map.imp": "[]",
            "dep/include/d.hpp": "",
        },
    )
    git_init(root / "dep", env)
    sh(["git", "init", "-q"], root, env)
    sh(["git", "add", "include", "source", "map.imp"], root, env)
    sh(["git", "submodule", "add", "-q", str(root / "dep"), "external/dep"], root, env)
    sh(["git", "commit", "-q", "-m", "x"], root, env)
    return root


def iwyu(**kw):
    base = {
        "configure": (("true",),),
        "build_dir": "build",
        "headers": ("include",),
        "sources": ("source",),
        "untracked": ("include",),
        "submodules": ("external/dep",),
        "mapping_files": ("map.imp",),
    }
    base.update(kw)
    return c.IwyuConfig(**base)


def test_valid(repo):
    c.check_iwyu_paths(
        iwyu(map_headers=(c.MapHeaders("external/dep/include", ".hpp", "<d.hpp>"),)),
        repo,
    )


def test_empty_arrays_pass(repo):
    c.check_iwyu_paths(
        iwyu(headers=(), sources=(), untracked=(), submodules=(), mapping_files=()),
        repo,
    )


@pytest.mark.parametrize(
    "kw, says",
    [
        (
            {"headers": ("include/tcapii",)},
            "`headers` entry include/tcapii does not exist",
        ),
        ({"sources": ("sorce",)}, "`sources` entry sorce does not exist"),
        (
            {"mapping_files": ("nope.imp",)},
            "`mapping-files` entry nope.imp does not exist",
        ),
        ({"untracked": ("inc",)}, "`untracked` entry inc does not exist"),
        ({"submodules": ("include",)}, "`submodules` entry include is not a submodule"),
        ({"headers": ("external",)}, "holds the submodule external/dep"),
        (
            {"map_headers": (c.MapHeaders("external/nope", ".hpp", "<d.hpp>"),)},
            "`map-headers dir` entry external/nope does not exist",
        ),
    ],
)
def test_errors(repo, capsys, kw, says):
    assert says in stops(capsys, c.check_iwyu_paths, iwyu(**kw), repo)


def test_mapping_file_link_to_nothing(repo, capsys):
    os.symlink("gone.imp", repo / "dangling.imp")
    assert "`mapping-files` entry dangling.imp does not exist" in stops(
        capsys, c.check_iwyu_paths, iwyu(mapping_files=("dangling.imp",)), repo
    )


def test_headers_with_no_tracked_file(repo, capsys):
    (repo / "include/untracked_only").mkdir()
    (repo / "include/untracked_only/x.h").write_text("")
    assert "holds no file git tracks" in stops(
        capsys, c.check_iwyu_paths, iwyu(headers=("include/untracked_only",)), repo
    )


def test_tidy_dirs(tmp_path, capsys):
    (tmp_path / "source").mkdir()
    cfg = c.TidyConfig(
        sources=("source", "lib"), read=("include",), template_dirs=("include",)
    )
    assert c.tidy_dirs(cfg, tmp_path, is_project=False) == {
        "sources": ("source",),
        "read": (),
        "template-dirs": (),
    }
    assert "`sources` entry lib is not a directory" in stops(
        capsys, c.tidy_dirs, cfg, tmp_path, is_project=True
    )


@pytest.fixture
def nested(repo):
    """repo, its submodule external/dep holding a submodule third, and tracked
    files at other/ beside it."""
    env = dict(os.environ)
    inner = repo.parent / "inner"
    write_files(inner, {"include/i.hpp": ""})
    git_init(inner, env)
    dep = repo / "external/dep"
    sh(["git", "submodule", "add", "-q", str(inner), "third"], dep, env)
    sh(["git", "commit", "-q", "-m", "third"], dep, env)
    sh(["git", "add", "external/dep"], repo, env)
    sh(["git", "commit", "-q", "-m", "pin"], repo, env)
    return repo


@pytest.mark.parametrize(
    "entry, held",
    [
        (".", "external/dep"),
        ("external", "external/dep"),
        ("external/dep", "external/dep/third"),
        ("external/dep/third", "external/dep/third"),
        ("external/dep/third/include", "external/dep/third"),
    ],
)
def test_untracked_entry_git_lists_in_part(nested, capsys, entry, held):
    err = stops(capsys, c.check_iwyu_paths, iwyu(untracked=(entry,)), nested)
    assert f"`untracked` entry {entry} holds or lies in the submodule {held}," in err


def test_untracked_entries_git_lists_in_full(nested):
    c.check_iwyu_paths(iwyu(untracked=("include", "external/dep/include")), nested)
    c.check_iwyu_paths(iwyu(untracked=()), nested)


def test_untracked_entry_that_is_a_submodule_without_one(repo):
    c.check_iwyu_paths(iwyu(untracked=("external/dep",)), repo)


def test_untracked_entry_that_is_not_checked_out(repo):
    env = dict(os.environ)
    sh(["git", "submodule", "deinit", "-q", "-f", "external/dep"], repo, env)
    c.check_iwyu_paths(iwyu(untracked=("external/dep",)), repo)


def test_mapping_files_entry_that_is_a_directory(repo, capsys):
    err = stops(
        capsys, c.check_iwyu_paths, iwyu(mapping_files=("map.imp", "include")), repo
    )
    assert "`mapping-files` entry include is not a file" in err


def test_mistyped_submodule(repo, capsys):
    err = stops(capsys, c.check_iwyu_paths, iwyu(submodules=("external/depp",)), repo)
    assert "`submodules` entry external/depp does not exist" in err


MISSPELLED = [
    ("headers", {"headers": ("Include",)}, "include"),
    ("sources", {"sources": ("sourcE",)}, "source"),
    ("untracked", {"untracked": ("external/DEP/include",)}, "dep"),
    ("submodules", {"submodules": ("External/dep",)}, "external"),
    (
        "map-headers dir",
        {"map_headers": (c.MapHeaders("external/dep/Include", ".hpp", "<d.hpp>"),)},
        "include",
    ),
]


@pytest.mark.parametrize("key, kw, spelled", MISSPELLED)
def test_entry_in_another_letter_case(repo, capsys, key, kw, spelled):
    err = stops(capsys, c.check_iwyu_paths, iwyu(**kw), repo)
    assert f"`{key}` entry " in err and "otherwise than the disk does" in err
    assert f"holds {spelled} (" in err


NFC, NFD = "dép", "dép"


@pytest.mark.parametrize("disk, entry", [(NFC, NFD), (NFD, NFC)])
def test_entry_in_another_unicode_form(repo, capsys, disk, entry):
    (repo / "include" / disk).mkdir()
    (repo / "include" / disk / "x.h").write_text("")
    assert os.listdir(repo / "include").count(disk) == 1
    err = stops(capsys, c.check_iwyu_paths, iwyu(untracked=(f"include/{entry}",)), repo)
    assert "otherwise than the disk does" in err and ascii(disk) in err


@pytest.mark.skipif(sys.platform != "darwin", reason="APFS keeps either form of a name")
def test_submodule_the_index_spells_otherwise(repo, capsys):
    # git diff selects nothing for such an entry, so accepting it would pass a
    # submodule at another commit.
    env = dict(os.environ)
    sh(["git", "mv", "external/dep", f"external/{NFC}"], repo, env)
    sh(["git", "commit", "-q", "-m", "mv"], repo, env)
    os.rename(repo / "external" / NFC, repo / "external" / "t")
    os.rename(repo / "external" / "t", repo / "external" / NFD)
    assert os.listdir(repo / "external") == [NFD]
    for change in (lambda: None, lambda: edit(repo / "external" / NFD)):
        change()
        err = stops(
            capsys, c.check_iwyu_paths, iwyu(submodules=(f"external/{NFD}",)), repo
        )
        assert "is not a submodule" in err


def edit(sub):
    (sub / "include/d.hpp").write_text("// edited\n")


@needs_permissions
def test_directory_that_cannot_be_listed_is_passed_over(repo):
    with permissions(repo / "external", 0o311):
        c._must_spell(repo, "untracked", "external/DEP/include")


def test_tidy_dirs_of_another_tree(tmp_path, capsys):
    (tmp_path / "Include").mkdir()
    cfg = c.TidyConfig(sources=("source",), read=("include",))
    for is_project in (False, True):
        err = stops(capsys, c.tidy_dirs, cfg, tmp_path, is_project=is_project)
        # Under the project the missing source directory stops it first.
        assert ("holds Include (" in err) != is_project
    (tmp_path / "Include").rename(tmp_path / "x")
    (tmp_path / "x").rename(tmp_path / "include")
    assert c.tidy_dirs(cfg, tmp_path, is_project=False) == {
        "sources": (),
        "read": ("include",),
        "template-dirs": (),
    }


def test_tidy_dirs_of_the_project_in_another_case(tmp_path, capsys):
    (tmp_path / "Source").mkdir()
    cfg = c.TidyConfig(sources=("source",))
    err = stops(capsys, c.tidy_dirs, cfg, tmp_path, is_project=True)
    assert "`sources` entry source spells source" in err and "holds Source (" in err


@needs_permissions
def test_tidy_dirs_that_cannot_be_reached(tmp_path, capsys):
    (tmp_path / "locked/read").mkdir(parents=True)
    cfg = c.TidyConfig(sources=(), read=("locked/read",))
    with permissions(tmp_path / "locked", 0):
        for is_project in (False, True):
            err = stops(capsys, c.tidy_dirs, cfg, tmp_path, is_project=is_project)
            assert "`read` entry locked/read: cannot read" in err


def test_missing_template_directory(tmp_path, capsys):
    (tmp_path / "source").mkdir()
    cfg = c.TidyConfig(sources=("source",), template_dirs=("tmpl",))
    err = stops(capsys, c.tidy_dirs, cfg, tmp_path, is_project=True)
    assert "`template-dirs` entry tmpl is not a directory" in err

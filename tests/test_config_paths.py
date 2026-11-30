"""Paths the configuration names must exist and select what they claim to."""

from __future__ import annotations

import os
import shutil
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

from cxx_check_hooks import common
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


def track(repo, *files):
    sh(["git", "add", *files], repo, dict(os.environ))


def check_mappings(repo, *entries, **kw):
    c.check_iwyu_paths(iwyu(mapping_files=entries, **kw), repo)


def stops_on(capsys, repo, *entries, **kw):
    return stops(capsys, check_mappings, repo, *entries, **kw)


def test_untracked_mapping_file(repo, capsys):
    (repo / "u.imp").write_text("[]")
    err = stops_on(capsys, repo, "map.imp", "u.imp")
    assert "`mapping-files` entry u.imp needs u.imp, which git does not track" in err


def test_mapping_file_compared_by_its_whole_name(repo, capsys):
    (repo / "m1.imp").write_text("[]")
    track(repo, "m1.imp")
    (repo / "m[1].imp").write_text("[]")
    check_mappings(repo, "m1.imp")
    assert "needs m[1].imp, which git does not track" in stops_on(
        capsys, repo, "m[1].imp"
    )


def test_mapping_file_in_place_of_a_tracked_directory(repo, capsys):
    shutil.rmtree(repo / "source")
    (repo / "source").write_text("[]")
    err = stops_on(capsys, repo, "source", sources=())
    assert "needs source, which git does not track" in err


def test_mapping_file_through_links(repo, capsys):
    os.symlink("map.imp", repo / "one.imp")
    os.symlink("one.imp", repo / "two.imp")
    track(repo, "two.imp")
    assert "needs one.imp, which git does not track" in stops_on(
        capsys, repo, "two.imp"
    )
    track(repo, "one.imp")
    check_mappings(repo, "two.imp")


def test_mapping_file_through_directory_links(repo, capsys):
    write_files(repo, {"real/d2/m.imp": "[]"})
    os.symlink("d2", repo / "real/l2")
    os.symlink("real", repo / "l1")
    track(repo, "real/d2", "l1")
    assert "needs real/l2, which git does not track" in stops_on(
        capsys, repo, "l1/l2/m.imp"
    )
    track(repo, "real/l2")
    check_mappings(repo, "l1/l2/m.imp")


def test_mapping_file_by_a_link_to_the_project(repo):
    os.symlink(repo, repo.parent / "co")
    path = str(repo.parent / "co/include/../map.imp")
    c.check_mapping_file(iwyu(), repo, path, "x")


def test_mapping_file_outside_the_project(repo, capsys):
    (repo.parent / "o.imp").write_text("[]")
    os.symlink(repo.parent / "o.imp", repo / "o.imp")
    track(repo, "o.imp")
    err = stops_on(capsys, repo, "o.imp")
    assert "o.imp, outside the project" in err


def test_mapping_file_in_a_submodule(repo, capsys):
    write_files(repo / "external/dep", {"t.imp": "[]", "u.imp": "[]"})
    track(repo / "external/dep", "t.imp")
    check_mappings(repo, "external/dep/t.imp")
    assert "needs external/dep/u.imp, which git does not track" in stops_on(
        capsys, repo, "external/dep/u.imp"
    )
    err = stops_on(capsys, repo, "external/dep/t.imp", submodules=())
    assert (
        "external/dep/t.imp lies in the submodule external/dep, which `submodules` does not list"
        in err
    )


def test_mapping_file_in_a_submodule_of_a_submodule(nested, capsys):
    third = nested / "external/dep/third"
    (third / "t.imp").write_text("[]")
    track(third, "t.imp")
    err = stops_on(capsys, nested, "external/dep/third/t.imp")
    assert "a submodule of a submodule cannot" in err


@needs_permissions
def test_mapping_file_below_a_directory_that_cannot_be_searched(repo, capsys):
    write_files(repo, {"closed/m.imp": "[]"})
    track(repo, "closed")
    with permissions(repo / "closed", 0):
        err = stops_on(capsys, repo, "closed/m.imp")
    assert "`mapping-files` entry closed/m.imp: cannot read" in err
    assert "Permission denied" in err


@pytest.mark.parametrize("entry", ["a\0.imp", "a\0/m.imp"])
def test_mapping_file_entry_with_a_nul(repo, capsys, entry):
    err = stops_on(capsys, repo, entry)
    assert "`mapping-files` entry a" in err and "cannot read" in err


@pytest.mark.skipif(sys.platform != "darwin", reason="git composes names on macOS")
def test_mapping_file_decomposed_on_disk(repo):
    (repo / f"{NFD}.imp").write_text("[]")
    track(repo, f"{NFD}.imp")
    assert f"{NFD}.imp" in os.listdir(repo)
    check_mappings(repo, f"{NFD}.imp")


def test_mapping_files_after_the_submodules(repo, capsys):
    # A mistyped submodule is reported as such, not as one to be listed.
    write_files(repo / "external/dep", {"t.imp": "[]"})
    track(repo / "external/dep", "t.imp")
    err = stops_on(capsys, repo, "external/dep/t.imp", submodules=("external/de",))
    assert "`submodules` entry external/de does not exist" in err


def test_map_headers_dir_in_a_submodule_not_listed(repo, capsys):
    m = (c.MapHeaders("external/dep/include", ".hpp", "<d.hpp>"),)
    check_mappings(repo, map_headers=m)
    err = stops_on(capsys, repo, map_headers=m, submodules=())
    assert (
        "`map-headers dir` entry external/dep/include lies in the submodule external/dep, which `submodules` does not list"
        in err
    )
    check_mappings(
        repo, map_headers=(c.MapHeaders("include", ".h", "<d>"),), submodules=()
    )


def test_is_tracked(nested):
    os.symlink("gone", nested / "link")
    track(nested, "link")
    (nested / "u").write_text("")
    for path, tracked in (
        ("map.imp", True),
        ("link", True),
        ("u", False),
        ("include", False),
        ("external/dep/include/d.hpp", True),
        ("external/dep", False),
        ("external/dep/third/include/i.hpp", False),
    ):
        assert common.is_tracked(nested, path) == tracked, path
    env = dict(os.environ)
    sh(["git", "submodule", "deinit", "-q", "-f", "external/dep"], nested, env)
    assert not common.is_tracked(nested, "external/dep/include/d.hpp")


def test_mistyped_submodule(repo, capsys):
    err = stops(capsys, c.check_iwyu_paths, iwyu(submodules=("external/depp",)), repo)
    assert "`submodules` entry external/depp does not exist" in err


MISSPELLED = [
    ("headers", {"headers": ("Include",)}, "include"),
    ("sources", {"sources": ("sourcE",)}, "source"),
    ("untracked", {"untracked": ("external/DEP/include",)}, "dep"),
    ("submodules", {"submodules": ("External/dep",)}, "external"),
    ("mapping-files", {"mapping_files": ("Map.imp",)}, "map.imp"),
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

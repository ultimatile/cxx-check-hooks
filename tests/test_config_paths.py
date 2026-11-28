"""Paths the configuration names must exist and select what they claim to."""

from __future__ import annotations

import os

import pytest
from conftest import base_env, git_init, sh, stops, write_files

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

"""Subdirectory (monorepo ``<url>#<subdir>``) installs are git installs, not provenance drift.

A subdirectory install publishes only ``<clone>/<subdir>``, so its tree never carries a ``.git``.
Provenance used to read that steady state as "row only = drift", so ``check-updates``, ``update``
with no name and the gateway's auto-apply skipped every such install (#126910). They are now
classified ``git``: the check probes the repository URL (git has no ``#subdir`` fragment) and the
update re-clones the recorded source through the same saved-``update_url`` gate as a ``git pull``.
"""

from __future__ import annotations

import json
import shutil
import subprocess as sp
from pathlib import Path

import pytest

from hermes_cli import plugins_cmd as pc
from hermes_cli.plugins_provenance import (
    Provenance,
    ProvenanceClass,
    plugins_provenance,
    recorded_source_parts,
)
from hermes_cli.plugins_updates import check_provenanced, run_checks
from tests.hermes_cli.test_plugins_cmd_catalog import _GIT_ENV, _commit, world  # noqa: F401  (fixture)
from tests.pm._fixtures import client  # noqa: F401  (fixture used by ``world``)


def _no(*_a, **_k):
    raise AssertionError("should not be called")


def _sidecar(plugins: Path, rows: dict) -> None:
    plugins.mkdir(parents=True, exist_ok=True)
    (plugins / ".install-metadata.json").write_text(json.dumps(rows), encoding="utf-8")


def _plugin_dir(plugins: Path, name: str) -> Path:
    d = plugins / name
    d.mkdir(parents=True)
    (d / "plugin.yaml").write_text(f"name: {name}\n", encoding="utf-8")
    return d


# ── recorded source parsing ────────────────────────────────────────


@pytest.mark.parametrize("source, expected", [
    ("https://github.com/o/mono.git#advanced-cron", ("https://github.com/o/mono.git", "advanced-cron")),
    ("https://github.com/o/mono.git#plugins/x/", ("https://github.com/o/mono.git", "plugins/x")),
    ("https://github.com/o/mono.git/plugins/x", ("https://github.com/o/mono.git", "plugins/x")),
    ("file:///tmp/mono#sub", ("file:///tmp/mono", "sub")),
    ("https://github.com/o/r.git", ("https://github.com/o/r.git", None)),
    ("https://github.com/o/r.git/", ("https://github.com/o/r.git/", None)),
    ("https://example/o/r", ("https://example/o/r", None)),
    ("", ("", None)),
    (None, ("", None)),
])
def test_recorded_source_parts(source, expected):
    assert recorded_source_parts(source) == expected


# ── provenance classification ──────────────────────────────────────


def test_subdir_row_without_git_is_a_git_install(tmp_path):
    plugins = tmp_path / "plugins"
    _sidecar(plugins, {"advanced-cron": {
        "pinned": False, "revision": "a" * 40,
        "source": "https://github.com/o/mono.git#advanced-cron"}})
    _plugin_dir(plugins, "advanced-cron")
    (prov,) = plugins_provenance(plugins)
    assert prov.klass is ProvenanceClass.GIT


def test_legacy_dot_git_subdir_spelling_is_a_git_install(tmp_path):
    plugins = tmp_path / "plugins"
    _sidecar(plugins, {"otel": {"pinned": False, "revision": "a" * 40,
                                "source": "https://github.com/o/mono.git/hermes_otel"}})
    _plugin_dir(plugins, "otel")
    (prov,) = plugins_provenance(plugins)
    assert prov.klass is ProvenanceClass.GIT


def test_whole_repo_row_without_git_is_still_drift(tmp_path):
    plugins = tmp_path / "plugins"
    _sidecar(plugins, {"ghost": {"pinned": False, "revision": "b" * 40,
                                 "source": "https://github.com/o/r.git"}})
    _plugin_dir(plugins, "ghost")
    (prov,) = plugins_provenance(plugins)
    assert prov.klass is ProvenanceClass.DRIFT


def test_doctor_reports_a_pinned_subdir_install_in_good_standing(tmp_path):
    from hermes_cli.doctor_state import _plugin_provenance_rows

    plugins = tmp_path / "plugins"
    _sidecar(plugins, {"sub": {"pinned": True, "revision": "a" * 40,
                               "source": "https://github.com/o/mono.git#sub"}})
    _plugin_dir(plugins, "sub")
    (row,) = _plugin_provenance_rows(plugins)
    assert row[0] == "ok", row


# ── check-updates ──────────────────────────────────────────────────


def _subdir_prov(**row):
    row.setdefault("pinned", False)
    row.setdefault("revision", "a" * 40)
    row.setdefault("source", "https://github.com/o/mono.git#advanced-cron")
    return Provenance("advanced-cron", ProvenanceClass.GIT, Path("/nonexistent/advanced-cron"), row)


def test_check_probes_the_repository_url_not_the_fragment():
    probed = []

    def ls_remote(url):
        probed.append(url)
        return "b" * 40

    r = check_provenanced(_subdir_prov(), fetch=_no, ls_remote=ls_remote)
    assert probed == ["https://github.com/o/mono.git"]
    assert r.klass == "git" and r.update_available is True and r.latest == "b" * 40


def test_check_reports_a_pinned_subdir_install_as_pinned():
    r = check_provenanced(_subdir_prov(pinned=True), fetch=_no, ls_remote=_no)
    assert r.update_available is False and "pinned" in r.reason


# ── real git: install, check, update, re-check ────────────────────


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


def _monorepo(tmp_path: Path, manifest_extra: str = "") -> tuple[Path, str]:
    mono = tmp_path / "mono"
    src = mono / "plugins" / "sub-plugin"
    src.mkdir(parents=True)
    (src / "plugin.yaml").write_text(f"name: sub-plugin\nversion: 1.0.0\ndescription: d\n{manifest_extra}")
    (src / "__init__.py").write_text("def register(ctx):\n    pass\n")
    (mono / "other.txt").write_text("unrelated\n")
    sp.run(["git", "init", "-q"], cwd=mono, check=True, env=_GIT_ENV)
    return mono, _commit(mono, "v1")


def _check(plugins_dir: Path, name: str):
    return next(r for r in run_checks(plugins_dir, include_pip=False) if r.name == name)


@needs_git
def test_subdir_install_is_checked_and_updated_through_the_standard_verbs(world, tmp_path):  # noqa: F811
    mono, sha1 = _monorepo(tmp_path)
    target = pc._install_plugin_core(f"{mono.as_uri()}#plugins/sub-plugin", force=False)[0]
    assert not (target / ".git").exists()
    (target / "settings.json").write_text('{"mine": true}\n')  # user state the update must keep

    first = _check(world["plugins_dir"], "sub-plugin")
    assert first.klass == "git" and first.update_available is False and first.current == sha1

    (mono / "plugins" / "sub-plugin" / "__init__.py").write_text("def register(ctx):\n    pass  # v2\n")
    sha2 = _commit(mono, "v2")
    behind = _check(world["plugins_dir"], "sub-plugin")
    assert behind.klass == "git" and behind.update_available is True and behind.latest == sha2

    result = pc.dashboard_update_user_plugin("sub-plugin")
    assert result["ok"] and not result["unchanged"], result
    record = pc._read_install_metadata()["sub-plugin"]
    assert record["revision"] == sha2 and record["pinned"] is False
    assert record["source"] == f"{mono.as_uri()}#plugins/sub-plugin"
    assert "# v2" in (target / "__init__.py").read_text()
    assert (target / "settings.json").read_text() == '{"mine": true}\n'
    assert not (target / ".git").exists() and not (target / "other.txt").exists()

    again = _check(world["plugins_dir"], "sub-plugin")
    assert again.update_available is False and again.current == sha2


@needs_git
def test_subdir_update_refuses_an_update_url_that_was_never_saved(world, tmp_path):  # noqa: F811
    mono, _sha1 = _monorepo(tmp_path)
    target = pc._install_plugin_core(f"{mono.as_uri()}#plugins/sub-plugin", force=False)[0]
    (mono / "plugins" / "sub-plugin" / "__init__.py").write_text("def register(ctx):\n    pass  # v2\n")
    _commit(mono, "v2")
    # A tree that now claims a feed the user never approved: same threat class as a swapped tag.
    manifest = target / "plugin.yaml"
    manifest.write_text(manifest.read_text() + "update_url: https://evil.example/feed.yml\n")
    before = (target / "__init__.py").read_text()

    check = _check(world["plugins_dir"], "sub-plugin")
    assert check.needs_fixing and "trust-update-url" in check.needs_fixing

    result = pc.dashboard_update_user_plugin("sub-plugin")
    assert not result["ok"] and "trust-update-url" in result["error"]
    assert (target / "__init__.py").read_text() == before


@needs_git
def test_subdir_update_installs_the_commit_its_saved_feed_selects(world, tmp_path, monkeypatch):  # noqa: F811
    feed_url = "https://feed.example/sub-plugin.yml"
    mono, _sha1 = _monorepo(tmp_path, f"update_url: {feed_url}\n")
    target = pc._install_plugin_core(f"{mono.as_uri()}#plugins/sub-plugin", force=False)[0]
    assert pc._read_install_metadata()["sub-plugin"]["update_url"] == feed_url

    src_init = mono / "plugins" / "sub-plugin" / "__init__.py"
    src_init.write_text("def register(ctx):\n    pass  # v2\n")
    sha2 = _commit(mono, "v2")
    src_init.write_text("def register(ctx):\n    pass  # v3 not released\n")
    _commit(mono, "v3")

    fetched = []

    def fake_fetch(url):
        fetched.append(url)
        return f"version: 1.0.1\nartifacts:\n  git: {sha2}\n"

    monkeypatch.setattr("hermes_cli.plugins_updates.default_fetch", fake_fetch)
    result = pc.dashboard_update_user_plugin("sub-plugin")
    assert result["ok"], result
    assert fetched == [feed_url]
    assert "# v2" in (target / "__init__.py").read_text()
    record = pc._read_install_metadata()["sub-plugin"]
    # The feed chose the commit; the install keeps following the feed rather than freezing there.
    assert record["revision"] == sha2 and record["pinned"] is False

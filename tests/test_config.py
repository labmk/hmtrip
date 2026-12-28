"""One owner per setting, and a moved variable refuses startup by name (hmtrip#82).

The twin check reads what the code DECLARES: every environment variable any
module reads, found by walking the syntax tree, against `config.STORED`. A name
check alone is a naming convention, and hmedia's twin that escaped one was
called something else (hmkit blocks/settings.md, "One owner per setting").
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from app import config

APP = Path(__file__).resolve().parent.parent / "app"


def _env_reads(tree: ast.AST) -> set[str]:
    """Every literal name passed to os.environ.get / os.getenv / os.environ[...]."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args:
            f = node.func
            text = ast.unparse(f)
            if text in ("os.environ.get", "os.getenv", "environ.get", "getenv"):
                a = node.args[0]
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    names.add(a.value)
        if isinstance(node, ast.Subscript) and ast.unparse(node.value) in ("os.environ", "environ"):
            if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                names.add(node.slice.value)
    return names


def _modules():
    for p in sorted(APP.rglob("*.py")):
        rel = p.relative_to(APP.parent).with_suffix("")
        yield ".".join(rel.parts), p.read_text()


ENV_BY_MODULE = {m: _env_reads(ast.parse(src)) for m, src in _modules()}
ALL_ENV = set().union(*ENV_BY_MODULE.values())


def test_the_scan_sees_the_environment():
    """Without this the checks below pass against a scanner that finds nothing."""
    assert {"HMTRIP_DB", "HMTRIP_SECRET", "HMTRIP_LLM"} <= ALL_ENV


@pytest.mark.parametrize("key", sorted(config.STORED))
def test_no_stored_setting_has_an_environment_twin(key):
    """By name, then by the declaration: the owning module reads nothing from
    the environment beyond what STORED says it may, so a twin under ANY name
    inside the owner fails here."""
    owner, where, allowed = config.STORED[key]
    for twin in (key.upper(), f"HMTRIP_{key.upper()}"):
        assert twin not in ALL_ENV, f"{key} is a stored row AND ${twin}"
    extra = ENV_BY_MODULE[owner] - set(allowed)
    assert not extra, f"{owner} owns {key} but also reads {sorted(extra)}"
    assert where.startswith(("Administration ->", "Settings ->", "HMC -> Settings ->")), where


def test_every_writer_of_the_settings_table_is_a_declared_owner():
    """A second writer is the same bug whether it lives in a manifest or a
    route: hmedia found one assigning onto its settings object, called by no
    control. Restoring a backup replaces the table wholesale and is not a writer
    of any one setting."""
    owners = {o for o, _, _ in config.STORED.values()}
    writers = {m for m, src in _modules()
               if "INSERT INTO settings" in src or "UPDATE settings" in src}
    assert writers <= owners, f"undeclared writers: {sorted(writers - owners)}"


def test_a_moved_variable_is_not_also_read():
    for name in config.MOVED:
        assert name not in ALL_ENV, f"{name} moved but is still read"


# --- the refusal ------------------------------------------------------------

@pytest.fixture
def moved(monkeypatch):
    """MOVED is empty until #85 moves the first credential; the mechanism is
    tested on a stand-in so it is proven before anything depends on it."""
    monkeypatch.setattr(config, "MOVED",
                        {"HMTRIP_GONE": "Administration -> Plugins -> Example"})


def test_a_moved_variable_still_set_refuses_by_name_and_destination(moved):
    with pytest.raises(SystemExit) as e:
        config.refuse_moved({"HMTRIP_GONE": "1", "PATH": "/bin"})
    msg = str(e.value.code)
    assert "HMTRIP_GONE" in msg and "Administration -> Plugins -> Example" in msg


def test_an_empty_or_absent_moved_variable_is_not_a_value(moved):
    config.refuse_moved({"HMTRIP_GONE": ""})
    config.refuse_moved({"PATH": "/bin"})


def test_the_web_process_refuses_at_import(moved, monkeypatch, tmp_path):
    """At START, not at the first press of the control the variable used to own."""
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "w.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_GONE", "1")
    # The import goes INSIDE: on a cold run (this file first) the first import is
    # the one that refuses, and outside the block that is an error, not a pass.
    with pytest.raises(SystemExit):
        from app import web
        importlib.reload(web)

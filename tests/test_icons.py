"""The shared glyphs come from hmkit's set, and nothing local shadows them.

hmtrip renders in Python, so it vendors hmkit `ui/icons.json` (generated from
`icons.js`) rather than importing the module (hmtrip#73). Before 1.8.0 its map,
warning and archive glyphs were hand-copied `d` strings, and the map was still
the solid disc the set had dropped. These tests keep that from coming back:
a local glyph under a name the set owns is the same drift, now sitting next to
a vendored file that makes the app look adopted.
"""
import ast
from pathlib import Path

from app import ui

APP = Path(__file__).resolve().parent.parent / "app"


def test_no_local_glyph_shadows_the_set():
    assert not set(ui.ICONS) & set(ui.KIT_ICONS), set(ui.ICONS) & set(ui.KIT_ICONS)


def test_a_shared_concept_renders_the_kit_body():
    for name in ("map", "warning", "archive", "unarchive"):
        svg = ui.icon(name)
        assert ui.KIT_ICONS[name] in svg, name
        assert 'fill="currentColor"' in svg and 'aria-hidden="true"' in svg


def test_every_literal_icon_name_resolves():
    """A name that resolves nowhere renders as an empty string: a hole in a
    row of buttons that errors nowhere. Every literal `icon("x")` must hit."""
    names = set()
    for f in APP.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "icon"
                    and node.args and isinstance(node.args[0], ast.Constant)):
                names.add(node.args[0].value)
    assert names, "no icon() calls found - the scan is broken"
    missing = [n for n in names if not ui.icon(n)]
    assert not missing, missing


def test_the_kind_glyphs_resolve():
    """Names reached through a variable: the kinds, the transport modes."""
    from app.model import KINDS
    for kind in KINDS:
        if kind != "transport":
            assert ui.icon(kind), kind
    assert ui.icon("transfer")

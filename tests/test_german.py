"""Every label a phone shows has German (hmtrip#233)."""
from app import views
from app.german import german


def missing(node):
    if isinstance(node, dict):
        if isinstance(node.get("en"), str) and "ru" in node and not node.get("de"):
            yield node["en"]
        for v in node.values():
            yield from missing(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from missing(v)


def test_every_label_has_german():
    assert sorted(set(missing(german(views.VIEWS)))) == []

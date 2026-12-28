"""Settings and administration fold, and a save comes back where it left.

The pattern is hmkit `blocks/settings.md` → "The fold": a section is a
`<details class="foldsec">`, a row that needs more than a line is a
`<details class="folditem">` inside it, and **every closed summary states how
much is inside or what the setting currently is**. That last part is the only
thing that makes folding an improvement rather than a game of hide and seek, so
it is what these tests defend.
"""
from __future__ import annotations

import os
import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from tests import hmc


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HMTRIP_DB", str(tmp_path / "w.sqlite"))
    monkeypatch.setenv("HMTRIP_STORAGE", str(tmp_path / "store"))
    monkeypatch.setenv("HMTRIP_SECRET", "test-secret")
    monkeypatch.setenv("HMTRIP_LLM", "")
    import importlib
    from app import web
    importlib.reload(web)
    c = TestClient(web.app, base_url="https://testserver")
    hmc.sign_in(c)
    # A trip is started, not conjured: an account with none gets the start
    # screen now, and these tests are about the trip page.
    c.post("/trips/new", follow_redirects=False)
    return c


VOID = {"input", "br", "hr", "img", "meta", "link", "source", "col"}


class _Balance(HTMLParser):
    """Enough of a parser to catch an unclosed <details>.

    Worth having: the admin page used to close </main> in the middle of itself,
    so four sections rendered OUTSIDE the element that lays the page out — and
    nothing failed, because a browser cheerfully renders it.
    """

    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack:
            self.errors.append(f"stray </{tag}>")
        elif self.stack[-1] != tag:
            self.errors.append(f"</{tag}> closes <{self.stack[-1]}>")
        else:
            self.stack.pop()


def _wellformed(html):
    p = _Balance()
    p.feed(html)
    return p.stack, p.errors


def _summaries(html):
    return re.findall(r"<summary>(.*?)</summary>", html, re.S)


# --- the shape ------------------------------------------------------------

@pytest.mark.parametrize("path", ["/settings"])
def test_the_page_is_a_stack_of_folds(client, path):
    page = client.get(path)
    assert page.status_code == 200
    assert page.text.count('class="foldsec"') >= 4, "sections should fold"
    unclosed, errors = _wellformed(page.text)
    assert not unclosed and not errors, (unclosed, errors)


@pytest.mark.parametrize("path", ["/settings"])
def test_exactly_one_section_starts_open(client, path):
    """Only what can be waiting on you. Two open sections and the fold has
    bought nothing; none, and the page opens looking empty."""
    assert len(re.findall(r'<details class="foldsec" open>', client.get(path).text)) == 1


@pytest.mark.parametrize("path", ["/settings"])
def test_every_closed_summary_says_what_is_inside(client, path):
    """A count or the current value — otherwise you open every fold to find
    the one that matters, which is worse than the flat list it replaced.

    Read by TEXT, not by element: an empty `<span class="fold-n">` satisfies
    every structural assertion and tells a reader nothing, and this test used to
    check for the span."""
    for f in _folds(client.get(path).text):
        assert f.said.strip(), f"{f.title!r} says nothing while shut"


def test_saving_reopens_the_section_it_was_saved_from(client):
    """The 303 is what makes this necessary: without `open` the page comes back
    collapsed and every save costs the scroll and two taps."""
    r = client.post("/settings/profile",
                    data={"travel_name": "MATTIAS NOVAKOVYANTS", "social": ""},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "open=profile" in r.headers["location"]
    opened = client.get(r.headers["location"].replace("/settings", "/settings"))
    assert any(x.startswith("Profile") for x in _open_sections(opened.text))


def _open_sections(page: str) -> list[str]:
    """The TITLE of every section that comes back open.

    NOT a regex over `<details open>` then `<summary>Title`, which is what this file
    used and what broke the day a state dot was put in front of the title: the
    assertion was about which section opened and it was written as a statement
    about markup adjacency, so a change that added an element in between failed
    a test of behaviour that had not changed. Read the sections and their names.
    """
    out = []
    for block in re.findall(r'<details class="foldsec" open>(.*?)</summary>', page, re.S):
        text = re.sub(r"<[^>]+>", "", block).strip()
        if text:
            out.append(text.split("\n")[0].strip())
    return out


def test_asking_for_a_section_opens_that_one_and_not_the_default(client):
    titles = _open_sections(client.get("/settings?open=trips").text)
    assert any(x.startswith("My trips") for x in titles), titles
    assert not any(x.startswith("Profile") for x in titles), titles


def test_an_unknown_section_falls_back_to_the_default(client):
    """A stale bookmark or a renamed section must not open a page with every
    fold shut — that reads as an empty page, with nothing to say why."""
    page = client.get("/settings?open=nonsense").text
    assert any(x.startswith("Profile") for x in _open_sections(page))
    unclosed, errors = _wellformed(page)
    assert not unclosed and not errors


# --- search replaced ask on the trip page ---------------------------------

def test_the_trip_page_offers_search_not_the_model(client):
    """Looking something up and asking a model are different acts. The first is
    a lookup that says where every hit came from; the second is a round trip to
    a third party that can be fluently wrong. Only one of them belongs above the
    timeline."""
    page = client.get("/").text
    assert 'action="/search"' in page
    assert 'action="/ask"' not in page, "asking the model is not on the trip page"


def test_asking_the_model_is_in_settings(client):
    """Kept, not killed — it moved to where you go on purpose."""
    page = client.get("/settings").text
    assert 'action="/ask"' in page and "AI support" in page


def test_search_reaches_inside_a_document(client, tmp_path):
    """The half a timeline cannot answer. `documents.text_cache` already holds
    the extracted text, so this needs no index and no embeddings."""
    from app import db
    con = db.connect(os.environ["HMTRIP_DB"])
    con.execute("INSERT INTO trips(id, name) VALUES(1, 'Spain') "
                "ON CONFLICT(id) DO NOTHING")
    con.execute("INSERT INTO documents(trip_id, filename, sha256, byte_size, "
                "stored_path, text_cache) VALUES(1, 'booking.pdf', 'abc', 10, '/x', ?)",
                ("Reservation for Hotel Larios, Malaga. Door code 4417.",))
    con.commit()
    from app import ask
    hits = ask.search(con, 1, "door code")
    assert any(h.kind == "document" and "4417" in h.snippet for h in hits), hits
    # A loose document has no record to land on, so the hit leads to the file
    # itself. A hit that leads nowhere is a quotation, not a result.
    doc = next(h for h in hits if h.kind == "document")
    assert doc.item_id is None and doc.doc_id


# --- two levels (hmkit blocks/settings.md, hmtrip#83) -----------------------

class _Fold:
    def __init__(self, kind, parent):
        self.kind, self.parent = kind, parent
        self.title = self.said = ""
        self.dot = False            # a state light in its OWN summary
        self.subfolds = 0
        self.dividers = []          # headings straight inside its fold-body


class _Tree(HTMLParser):
    """Every fold, its own summary, its parent, and what sits directly in its body.

    Structure is read, not matched: `closest()`-style questions change meaning
    the moment a section grows a subfold, and a regex over adjacency broke the
    day a dot was put in front of a title (see _open_sections)."""

    HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__()
        self.folds, self.stack = [], []   # stack of (tag, fold-or-None, role)

    def _fold(self):
        return next((f for _, f, _ in reversed(self.stack) if f), None)

    def _role(self, role):
        return any(r == role for _, _, r in self.stack)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").split()
        if tag in VOID:
            return
        fold, role = None, None
        if tag == "details" and ({"foldsec", "folditem"} & set(cls)):
            fold = _Fold("sec" if "foldsec" in cls else "item", self._fold())
            if fold.parent:
                fold.parent.subfolds += 1
            self.folds.append(fold)
        elif tag == "summary" and self.stack and self.stack[-1][1]:
            role = "summary"
        elif tag == "div" and "fold-body" in cls and self.stack and self.stack[-1][1]:
            role = "body"
        elif tag == "span" and "statedot" in cls and self._role("summary"):
            self._fold().dot = True
        elif tag in ("span",) and self._role("summary") and (
                {"fold-n", "fold-sub"} & set(cls)):
            role = "said"
        if tag in self.HEADINGS and self.stack and self.stack[-1][2] == "body":
            self._fold().dividers.append(tag)
        self.stack.append((tag, fold, role))

    def handle_endtag(self, tag):
        while self.stack:
            t, _, _ = self.stack.pop()
            if t == tag:
                break

    def handle_data(self, data):
        if not self._role("summary"):
            return
        f = self._fold()
        if self._role("said"):
            f.said += data
        elif not f.title.strip():
            f.title += data


def _folds(page):
    p = _Tree()
    p.feed(page)
    for f in p.folds:
        f.title, f.said = f.title.strip(), " ".join(f.said.split())
    return p.folds


# A section that genuinely has one job stays flat, and is NAMED here rather than
# skipped, so removing an exemption fails instead of passing. (The Administration
# page and its sections left for HMC's menu in 2.45.0, HMC#557.)
FLAT = {"/settings": {"Profile", "Language", "AI support", "My trips"}}


@pytest.mark.parametrize("path", ["/settings"])
def test_no_section_uses_a_heading_as_a_divider(client, path):
    """A heading straight inside a section body is the flat list the folds
    replaced, one level down. One inside a subfold titles part of one thing and
    is fine - which is why this reads DIRECT children only."""
    for f in _folds(client.get(path).text):
        if f.kind == "sec":
            assert not f.dividers, f"{f.title!r} is divided by {f.dividers}"



@pytest.mark.parametrize("path", ["/settings"])
def test_a_light_does_not_climb(client, path):
    """SUPERSEDES "a parent shows the worst of its children", and inverts its
    assertion rather than deleting it: pointed the old way it passes vacuously
    once no parent has a dot. Stated directly - no fold with a dot has an
    ancestor that also has one."""
    folds = _folds(client.get(path).text)
    assert any(f.dot for f in folds), "no lights at all - the check would pass vacuously"
    for f in folds:
        up = f.parent
        while up:
            assert not (f.dot and up.dot), f"{up.title!r} repeats {f.title!r}'s light"
            up = up.parent


@pytest.mark.parametrize("path", ["/settings"])
def test_a_flat_section_is_a_named_exception(client, path):
    page = client.get(path)
    sections = {f.title: f for f in _folds(page.text) if f.kind == "sec"}
    for title, f in sections.items():
        if not f.subfolds:
            assert title in FLAT[path], f"{title!r} is flat and not a named exception"
    for title in FLAT[path]:
        assert title in sections, f"exemption {title!r} names no section"
        assert not sections[title].subfolds, f"{title!r} is exempt but has subfolds"

"""The interface strings, measured rather than reviewed.

`app/i18n/*.json` is where every word on the screen lives, and prose drifts
in a direction nobody decides: each string is written when its screen is
built, reads fine alone, and the page ends up with three different-length
explanations of the same idea.
"""
# ------------------------------------- one short sentence (hmkit blocks/ui.md)

def test_descriptions_are_one_short_sentence():
    """Operator, 2026-09-12, across all three apps at once.

    These screens had 15 of their descriptions over the line, worst case 33
    words across two sentences - and every long one had grown the same way, by
    justifying a DECISION on screen. That argument belongs in the code, where
    the next developer reads it; the person needs to know what the control
    does.

    A rule about prose that is not counted goes back within a release, so this
    counts. One sentence in every language - that is about the screen, and it
    is the same screen in every language - and 14 words in the ones this
    project authors, because word counts are not comparable across languages.
    """
    import glob
    import json
    import os
    import re

    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    descriptive = re.compile(r"(Hint|Note|Help|hint|note)$")
    placeholder = re.compile(r"Ph$")
    over = []
    for path in sorted(glob.glob(os.path.join(here, "app", "i18n", "*.json"))):
        with open(path, encoding="utf-8") as fh:
            strings = json.load(fh).get("strings", {})
        code = os.path.basename(path)[:-5]
        for key, value in strings.items():
            if not isinstance(value, str) or "<" in value:
                continue
            words = len(value.split())
            if placeholder.search(key):
                if words > 6:
                    over.append(f"{code}/{key} ({words}w, placeholder)")
                continue
            if not descriptive.search(key):
                continue
            sentences = len([s for s in re.split(r"(?<=[.!?])\s+", value.strip()) if s])
            if sentences > 1:
                over.append(f"{code}/{key} ({sentences} sentences)")
            elif words > 14:
                over.append(f"{code}/{key} ({words}w)")
    assert not over, ("longer than one short sentence - the reason belongs in "
                      "the code, not under the control: " + ", ".join(over))

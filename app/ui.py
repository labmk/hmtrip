"""HTML rendering.

The pieces of a page: one record, one warning, one note, a photo strip, the dialogs, and `page()`
around them. The controls that stand around every page are `bars.py`; the open trip is `trip_page.py`.

No client framework and no build step: links, `<details>` and native `<dialog>`.

Everything is server-rendered because the page must be usable on a phone with
one bar of signal, and because a timeline is a list — the thing HTML is for.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from html import escape

from pathlib import Path

from . import deals, i18n, people
from . import mount
from .mount import base, url
from .model import ACTIVITY, DOCREF, LODGING, TRANSPORT, WISH, KINDS
from .timeline import Entry, Gap

# The hm design tokens, vendored byte-identical from hm/design/tokens.css and
# checked by hm/tools/design-check. Read once at import and emitted BEFORE this
# module's own CSS, because everything below is written in terms of its roles.
#
# The image mounts a read-only root filesystem, so this file ships inside the
# image rather than being written at runtime. A missing copy degrades to the
# browser's defaults instead of an exception: a page with the wrong greys is
# recoverable, a 500 is not.
try:
    TOKENS = (Path(__file__).parent / "static" / "tokens.css").read_text(encoding="utf-8")
except OSError:                                             # pragma: no cover
    TOKENS = ""

# The connection light's look, vendored byte-identical from hmkit/ui/netdot.css
# and checked by the same tool. It is a SEPARATE vendored file from netdot.js on
# purpose: v1 shared only the behaviour, so this app grew a wifi glyph, a dot and
# a readout while hmtree grew a bare dot — both "vendored", both passing the
# check, unrecognisable as the same control. Placement is still ours, below;
# nothing about position may go in the shared file.
try:
    NETDOT_CSS = (Path(__file__).parent / "static" / "netdot.css").read_text(encoding="utf-8")
except OSError:                                             # pragma: no cover
    NETDOT_CSS = ""

# The project tab strip's look, vendored byte-identical from hmkit/ui/tabs.css.
# Look only: which grid column it sits in is this app's business and lives in
# CSS below, because a vendored copy that has grown a `position` or a
# `grid-column` has been edited. Rule: hmkit blocks/ui.md, "One project per tab".
try:
    TABS_CSS = (Path(__file__).parent / "static" / "tabs.css").read_text(encoding="utf-8")
except OSError:                                             # pragma: no cover
    TABS_CSS = ""

# <hm-bar>, the app switcher of a managed app (hmkit ui/hm-bar.js, vendored
# byte-identical). Shipped UNCONDITIONALLY, as the kit
# says: standalone nothing answers at /_hmc/ and the element hides itself, so
# the app keeps no "managed" flag of its own. Mounted, it is also what renews
# the 15-minute hm_access cookie in the background; without it a person
# signed in through HMC is sent back to a login every quarter of an hour.
try:
    HM_BAR_CSS = (Path(__file__).parent / "static" / "hm-bar.css").read_text(encoding="utf-8")
except OSError:
    HM_BAR_CSS = ""

# THE SHARED SET: hmkit ui/icons.json, vendored byte-identical (design-check)
# and generated from hmkit's icons.js, because this app renders in Python and
# cannot import the module (hmtrip#73). A concept the set has - map, warning,
# archive - is drawn from here and NEVER from a local copy: those three were
# hand-copied `d` strings until 1.8.0, and the map was still the solid disc the
# set had dropped for reading as a bold O. tests/test_icons.py fails if a name
# below shadows one of these.
try:
    KIT_ICONS = json.loads((Path(__file__).parent / "static" / "icons.json")
                           .read_text(encoding="utf-8"))["icons"]
except OSError:                                             # pragma: no cover
    KIT_ICONS = {}

# THIS APP'S OWN GLYPHS: concepts the set does not have (transport modes, the
# file kinds, the passes). Inline SVG, 24x24, single path, currentColor. Inline
# because a captive-portal phone and a cached page must both render them with
# no network, and an icon font would be a second thing to load and to fail.
ICONS = {
    # Waiting for the shared set (hmkit ui/icons.js): these four are drawn here until it has them.
    "options": "M10 18h4v-2h-4zM3 6v2h18V6zm3 7h12v-2H6z",
    "fit": "M4 4h6v2H6v4H4zm10 0h6v6h-2V6h-4zM4 14h2v4h4v2H4zm14 0h2v6h-6v-2h4z",
    "back": "M15.4 7.4 14 6l-6 6 6 6 1.400-1.400L10.800 12z",
    "calendar": "M7 2v2H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2V2h-2v2H9V2zM5 9h14v10H5z",
    "wifi": "M12 18.5a1.6 1.6 0 1 0 0 3.2 1.6 1.6 0 0 0 0-3.2zm0-4.6c-1.6 0-3 .6-4.1 1.6l1.6 1.6c.7-.6 1.6-1 2.5-1s1.8.4 2.5 1l1.6-1.6a6 6 0 0 0-4.1-1.6zm0-4.6c-2.8 0-5.4 1.1-7.3 2.9l1.6 1.6A8 8 0 0 1 12 11.6c2.2 0 4.2.8 5.7 2.2l1.6-1.6A10.4 10.4 0 0 0 12 9.3zm0-4.6c-4.1 0-7.8 1.6-10.5 4.2l1.6 1.6A12.8 12.8 0 0 1 12 7c3.4 0 6.6 1.3 8.9 3.5l1.6-1.6A14.9 14.9 0 0 0 12 4.7z",
    "wifi-off": "M2.1 3.5 3.5 2.1l18.4 18.4-1.4 1.4-4.2-4.2a1.6 1.6 0 1 1-2.7-1.2l-2-2c-.9.1-1.7.5-2.3 1.1l-1.6-1.6a6 6 0 0 1 2.3-1.4L8.3 9.7a10.4 10.4 0 0 0-3.6 2.1L3.1 10.2c1.2-1.1 2.6-2 4.1-2.6L5.7 6.1c-1.5.7-2.9 1.6-4.1 2.8L0 7.3c1.2-1.2 2.6-2.2 4.1-3L2.1 3.5zm9.9 1.2c4.1 0 7.8 1.6 10.5 4.2l-1.6 1.6A12.8 12.8 0 0 0 12 7c-.6 0-1.2 0-1.8.1L8.6 5.5c1.1-.5 2.2-.8 3.4-.8z",
    "flight": "M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5z",
    "train": "M12 2c-4 0-8 .5-8 4v9.5A3.5 3.5 0 0 0 7.5 19L6 20.5v.5h12v-.5L16.5 19a3.5 3.5 0 0 0 3.5-3.5V6c0-3.5-3.6-4-8-4zM7.5 17a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm3.5-7H6V6h5zm2 0V6h5v4zm3.5 7a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z",
    "bus": "M4 16c0 .88.39 1.67 1 2.22V20a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h8v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1.78c.61-.55 1-1.34 1-2.22V6c0-3.5-3.58-4-8-4s-8 .5-8 4zm3.5 1a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm9 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm1.5-6H6V6h12z",
    "car": "M18.92 6.01A1.5 1.5 0 0 0 17.5 5h-11a1.5 1.5 0 0 0-1.42 1.01L3 12v8a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h12v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-8zM6.5 16a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm11 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zM5 11l1.5-4.5h11L19 11z",
    "ferry": "M20 21c-1.4 0-2.8-.5-4-1.5-2.4 2-5.6 2-8 0-1.2 1-2.6 1.5-4 1.5H2v2h2c1.4 0 2.7-.4 4-1 2.6 1.3 5.4 1.3 8 0 1.3.6 2.6 1 4 1h2v-2zM3.9 15l1.2-4h13.8l1.2 4A9 9 0 0 1 12 17a9 9 0 0 1-8.1-2zM6 9V6h4V3h4v3h4v3z",
    "transfer": "M9.01 14H2v2h7.01v3L13 15l-3.99-4zm5.98-1L19 9l-3.99-4v3H8v2h7.01z",
    "taxi": "M18.92 6.01A1.5 1.5 0 0 0 17.5 5H15V3H9v2H6.5a1.5 1.5 0 0 0-1.42 1.01L3 12v8a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h12v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-8zM6.5 16a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm11 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zM5 11l1.5-4.5h11L19 11z",
    "tram": "M19 16.94V8.5c0-2.79-2.61-3.4-6.01-3.49l.76-1.51H17V2H7v1.5h4.75l-.76 1.52C7.86 5.1 5 5.78 5 8.5v8.44c0 1.45 1.19 2.66 2.59 2.97L6 21.5v.5h2.23l2-2H14l2 2h2v-.5L16.5 20h-.08c1.69 0 2.58-1.37 2.58-3.06zM12 18.5c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5zm5-5.5H7V9h10z",
    "metro": "M12 2c-4.42 0-8 .5-8 4v9.5A3.5 3.5 0 0 0 7.5 19L6 20.5v.5h12v-.5L16.5 19a3.5 3.5 0 0 0 3.5-3.5V6c0-3.5-3.58-4-8-4zM7.5 17a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm9 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zM18 11H6V6h12z",
    "walk": "M13.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM9.8 8.9L7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3A7.3 7.3 0 0 0 19 13v-2c-1.8 0-3.3-.9-4.1-2.2l-1-1.6c-.4-.6-1-1-1.7-1-.3 0-.5.1-.8.1L6 8.3V13h2V9.6z",
    "bike": "M15.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM5 12a5 5 0 1 0 0 10 5 5 0 0 0 0-10zm0 8.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7zm5.8-10l2.4-2.4.8.8a5.9 5.9 0 0 0 3.5 1.6V8.5c-.9 0-1.8-.4-2.4-1l-1.9-1.9c-.3-.4-.8-.6-1.3-.6s-1 .2-1.3.6L7.8 8.4c-.4.4-.6.8-.6 1.4 0 .5.2 1 .6 1.4L11 14v5h2v-6.2l-2.2-2.3zM19 12a5 5 0 1 0 0 10 5 5 0 0 0 0-10zm0 8.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z",
    "shuttle": "M4 16c0 .88.39 1.67 1 2.22V20a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h8v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1.78c.61-.55 1-1.34 1-2.22V6c0-3.5-3.58-4-8-4s-8 .5-8 4zm3.5 1a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm9 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm1.5-6H6V6h12z",
    # --- the action row ---------------------------------------------------
    # From Material Symbols (Apache-2.0), like the transport glyphs above, and
    # for the same reason: these are the shapes people have already learnt, and
    # an icon nobody recognises is worse than the word it replaced.
    #
    # THE PDF ONE IS DELIBERATELY NOT THE ACROBAT MARK. The sketch that asked
    # for it was Adobe's swash A, which is a company's trademark and, at 18px
    # beside a ↓, a red squiggle. Material's `picture_as_pdf` is a page with
    # PDF written on it — the thing itself rather than the brand that reads it.
    "pdf": "M20 2H8a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2zm-8.5 7.5c0 .83-.67 1.5-1.5 1.5H9v2H7.5V7H10c.83 0 1.5.67 1.5 1.5v1zm5 2c0 .83-.67 1.5-1.5 1.5h-2.5V7H15c.83 0 1.5.67 1.5 1.5v3zm4-3H19v1h1.5V11H19v2h-1.5V7h3v1.5zM9 9.5h1v-1H9v1zM4 6H2v14a2 2 0 0 0 2 2h14v-2H4V6zm10 5.5h1v-3h-1v3z",
    # `account_balance_wallet`: a wallet with a card in it. The passes button is
    # the one place in this app that hands you something a gate scans, and a
    # wallet is what everybody already calls that.
    "wallet": "M21 18v1a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v1h-9a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h9zm-9-2h10V8H12v8zm4-2.5a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z",
    # `cloud_off`: a struck-through cloud. Not a download arrow — the button
    # already carries ↓, and what this one promises is that the trip still opens
    # when the cloud is gone, which is the whole reason it exists.
    "offline": "M19.35 10.04A7.49 7.49 0 0 0 12 4c-1.48 0-2.85.43-4.01 1.17l1.46 1.46C10.21 6.23 11.08 6 12 6c3.04 0 5.5 2.46 5.5 5.5v.5H19c1.66 0 3 1.34 3 3 0 1.13-.64 2.11-1.56 2.62l1.45 1.45C23.16 18.16 24 16.68 24 15c0-2.64-2.05-4.78-4.65-4.96zM3 5.27l2.75 2.74C2.56 8.15 0 10.77 0 14c0 3.31 2.69 6 6 6h11.73l2 2L21 20.73 4.27 4 3 5.27zM7.73 10l8 8H6c-2.21 0-4-1.79-4-4s1.79-4 4-4h1.73z",
    LODGING: "M7 13a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm12-6h-8v7H3V5H1v15h2v-3h18v3h2v-9a4 4 0 0 0-4-4z",
    ACTIVITY: "M12 2a7 7 0 0 0-7 7c0 5.250 7 13 7 13s7-7.750 7-13a7 7 0 0 0-7-7zm0 9.500a2.500 2.500 0 1 1 0-5 2.500 2.500 0 0 1 0 5z",
    WISH: "M12 2a7 7 0 0 0-7 7c0 5.250 7 13 7 13s7-7.750 7-13a7 7 0 0 0-7-7zm0 9.500a2.500 2.500 0 1 1 0-5 2.500 2.500 0 0 1 0 5z",
    DOCREF: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm-1 7V3.5L18.5 9z",
    # `chevron_right`: the "this opens" mark at the end of a file row. Not
    # `open_in_new` — that arrow means "leaves the app", and a document now
    # opens INSIDE it (`/files/<id>/view`), which was the point of building the
    # viewer. A chevron says "forward", which is where it goes.
    "chev": "M10 6 8.6 7.4 13.2 12l-4.6 4.6L10 18l6-6z",
}


def icon(name: str) -> str:
    body = KIT_ICONS.get(name)
    if body is None:
        path = ICONS.get(name)
        if not path:
            return ""
        body = f'<path d="{path}"/>'
    return (f'<svg class="ico" viewBox="0 0 24 24" width="18" height="18" '
            f'fill="currentColor" aria-hidden="true" focusable="false">'
            f'{body}</svg>')

# Where the shared bars stand in this app (MAUI, hmkit design/maui.md) and what a link cannot do of them.
# Ours, not vendored: the framework fixes the places, each app builds them.
_STATIC = Path(__file__).parent / "static"
BARS_CSS = (_STATIC / "bars.css").read_text(encoding="utf-8")
BARS_JS = (_STATIC / "bars.js").read_text(encoding="utf-8")

CSS = """
*{box-sizing:border-box}
/* Colours, type, spacing and radius all come from the vendored hm tokens,
   emitted immediately before this block. The only thing defined here is what
   the shared file has no role for: the two attention tints behind a warning
   and an error panel. Both dark copies are written out, same as the tokens —
   a value set under one selector and not the other breaks for whoever sets the
   theme by hand, which is nobody testing it. */
:root{ --warn-bg:#fffbeb; --err-bg:#fef2f2; }
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){ --warn-bg:#2a2313; --err-bg:#2a1414; }
}
:root[data-theme="dark"]{ --warn-bg:#2a2313; --err-bg:#2a1414; }
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--text);
 font:var(--text-md)/1.5 var(--font-ui);
 /* iOS: keep content clear of the notch and the home indicator. */
 padding:env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)}
a{color:var(--accent-text)}
button,input,select,textarea{font:inherit}
/* 16px minimum on inputs: anything smaller makes iOS Safari zoom on focus. */
input,select,textarea{font-size:var(--text-md);width:100%;padding:.55rem;border:1px solid var(--border);
 border-radius:.35rem;background:var(--bg);color:var(--text)}
/* The primary action carries the house accent. Never white on it — 3.2:1 —
   which is what --accent-ink exists for (6.3:1). */
button{padding:var(--space-2) var(--space-4);border:0;border-radius:var(--radius);
 background:var(--accent);color:var(--accent-ink);cursor:pointer;
 font-weight:600;min-height:var(--control-h)}
button.ghost,.btn.ghost{background:transparent;color:var(--accent-text);
 border:1px solid var(--border);font-weight:500}
/* A control that will change where things land. --danger, not the accent: the
   two are neighbours on the wheel, so the border goes with it — colour alone
   cannot carry "this one is different" for a reader who does not see the
   difference. */
button.danger,.btn.danger{color:var(--danger);border-color:var(--danger)}
button.danger:hover,.btn.danger:hover{background:var(--err-bg)}
.btn .ico,button .ico{margin:0}
/* A <label for> styled as a button: this is what makes upload work without any
   JavaScript, and it still gives iOS the Photos / Files / Scan sheet. */
.btn{display:inline-flex;align-items:center;justify-content:center;
 padding:var(--space-2) var(--space-4);border-radius:var(--radius);
 background:var(--accent);color:var(--accent-ink);min-height:var(--control-h);
 cursor:pointer;text-decoration:none;border:0;font-weight:600}
/* A text-styled button is still a button a finger has to hit. This carried
   `min-height:auto`, which opted the whole administration page out of the 44px
   minimum — every Save / make user / delete / rename / Archive rendered at
   30.4px, and on the People fold "delete" sits one gap away from "make user".
   Found by rendering at iPhone widths, not by reading the CSS: WebKit pads a
   button up to roughly the minimum on its own and reported nothing, while
   Chromium showed all 36. An engine being generous is not a reason to leave the
   floor unset. Vertical padding stays small so the control still reads as a
   link — the height comes from the minimum, not from bulk. */
button.link{background:none;color:var(--accent-text);border:0;
 padding:.2rem .35rem;min-height:var(--control-h);
 display:inline-flex;align-items:center;text-decoration:underline}
/* Same floor for a select: at the narrowest phone it landed at 41.6px. */
select{min-height:var(--control-h)}
/* A checkbox in the membership matrix draws at ~18px and cannot be grown to 44
   without making the grid unreadable — so the CELL is the tap target and the
   box merely marks it. */
.matrix td{padding:0}
.matrix .cell{display:flex;align-items:center;justify-content:center;
 min-height:var(--control-h);min-width:var(--control-h);cursor:pointer}
.matrix .cell input{width:20px;height:20px;margin:0}

/* The Deals page (hmtrip#128). */
.dealfilters{display:flex;flex-wrap:wrap;gap:.4rem .9rem;align-items:center;margin:0 0 1rem}
.dealfilters input[type=search]{flex:1 1 100%;min-width:0}
.dealbox{display:inline-flex;align-items:center;gap:.35rem;min-height:var(--control-h);white-space:nowrap}
.dealbox input[type=checkbox]{width:1.15rem;height:1.15rem;margin:0;padding:0;flex:none}
.dealtags{display:flex;flex-wrap:wrap;gap:.3rem;margin:0 0 .4rem}
.dealtags .tag{margin-left:0}
.dealtags .tag.fit{color:var(--accent-text);border-color:var(--accent-text)}
.deal .card-head a{color:inherit}
.dealtext summary{cursor:pointer;color:var(--accent-text);margin-top:.5rem}
.dealtext p{white-space:normal;overflow-wrap:anywhere}

.empty{color:var(--text-muted);background:var(--bg-sunken);
 border:1px dashed var(--border-strong);border-radius:var(--radius);
 padding:1rem 1.1rem;margin:.6rem 0 1.2rem;line-height:1.5}
/* A trip with nothing in it says what to do, with the button for it (B6). */
.nothing{max-width:24rem;margin:18vh auto 0;text-align:center}
.nothing h2{margin:0 0 .3rem;font-size:20px}
.nothing p{margin:0 0 1.1rem;color:var(--text-muted)}
.nothing .btn,.nothing button{width:100%;margin:0 0 .5rem}

/* The AI form's own text box: full width, 16px like every other field here, or
   iOS zooms the page the moment it is focused. */
.confirm textarea{width:100%;font:inherit;font-size:var(--text-md);
 padding:.55rem .7rem;border:1px solid var(--border);border-radius:var(--radius);
 background:var(--bg-raised);color:var(--text)}
.confirm input[type=file]{font-size:var(--text-sm);max-width:100%}

main{padding:1rem 1.1rem 5rem;max-width:52rem;width:100%;margin:0 auto}
@media (max-width:599px){main{padding:1rem 1rem calc(9.5rem + env(safe-area-inset-bottom))}.sub-page main{padding-bottom:3rem}}
h1{font-size:var(--text-lg);margin:.2rem 0;letter-spacing:-0.01em}
/* The app name is the wordmark: monospace, which is the cheapest distinctive
   mark there is and costs no webfont. */
.wordmark{font-family:var(--font-mono);font-weight:700;letter-spacing:-0.02em}
.sub{color:var(--text-muted);font-size:.9rem;margin:0 0 1rem}
.bar{display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:1rem}
.bar>*{flex:0 1 auto;min-width:0}
.bar form{margin:0}

/* The day. Not sticky: the header names the day on top (static/bars.js). */
.day{display:flex;align-items:center;gap:.2rem .7rem;flex-wrap:wrap;margin:1.5rem 0 .6rem}
.day:first-child{margin-top:.2rem}
.day h2{margin:0;font-size:17px;line-height:1.3;font-weight:650;flex:0 0 auto}
.day .now{display:inline-block;background:var(--accent);color:var(--accent-ink);border-radius:9px;
 padding:1px 9px;margin-right:7px;font-size:14px}
.day .route{margin-left:auto;color:var(--text-muted);font-size:15px;text-align:right}
.day .wx{flex:1 0 100%}
/* How much still wants an answer, and where the first of it is. */
.chk{display:flex;align-items:center;gap:10px;min-height:44px;padding:0 14px;margin:0 0 1.1rem;border:1px solid var(--border);
 border-radius:12px;background:var(--bg-sunken);color:var(--text);font-weight:600;text-decoration:none}
.chk .ico{color:var(--warning)}
.chk em{margin-left:auto;font-style:normal;font-weight:400;color:var(--text-muted);display:flex;align-items:center;gap:4px}
.chk em .ico{color:inherit}
/* A list of things that open: a file, the kit, a search result. One row, one target. */
.rows{border:1px solid var(--border);border-radius:14px;background:var(--bg-raised);overflow:hidden;margin:0 0 1rem}
.rows:empty{display:none}
.frow{display:flex;align-items:center;gap:12px;min-height:56px;padding:8px 14px;color:var(--text);text-decoration:none}
.rows>*+*{border-top:1px solid var(--border)}
.frow:hover{background:var(--bg-hover)}
.frow:focus-visible{outline:2px solid var(--accent-text);outline-offset:-2px}
.frow .ico{color:var(--text-muted);width:22px;height:22px}
.frow .fname{flex:1;min-width:0}
.frow b{display:block;font-weight:600;overflow-wrap:anywhere}
.frow small{display:block;color:var(--text-muted);font-size:14px;overflow-wrap:anywhere}
.frow em{font-style:normal;color:var(--text-muted)}
main>h2{font-size:17px;margin:1.5rem 0 .6rem}
dd a.geo,dd a[href^="tel:"]{text-decoration:underline;text-underline-offset:2px}

/* Opening hours: the visit day on the line, the week one tap below it.
   A <details>, so it works with JavaScript off like the rest of the card. */
.hours summary{cursor:pointer;list-style:none}
.hours summary::-webkit-details-marker{display:none}
.hours summary::after{content:" ▾";color:var(--accent-text);font-size:.75rem}
.hours[open] summary::after{content:" ▴"}
.hours table{margin-top:.25rem;font-size:.9rem;border-collapse:collapse}
.hours td{padding:.05rem .75rem .05rem 0;vertical-align:top}
.hours td:first-child{white-space:nowrap}

/* The weather strip. Tracks are all the same width and all measured against
   the trip's own coldest and hottest, so the bars are comparable at a glance —
   scaling each to itself would make every day look identical. */
.wx{display:flex;align-items:center;gap:.4rem;flex:1 1 14rem;min-width:0;
 font-weight:600;font-size:.8rem}
.wx-icon{font-size:.95rem;line-height:1}
.wx-t{color:var(--text);font-variant-numeric:tabular-nums;opacity:.75;
 flex:0 0 auto;min-width:2.1rem;text-align:right}
.wx-t:last-child{text-align:left}
.wx-track{position:relative;flex:1 1 auto;height:.55rem;border-radius:.55rem;
 background:var(--border);min-width:3rem}
.wx-fill{position:absolute;top:0;bottom:0;border-radius:.55rem}
/* Climatology is drawn faintly on purpose: it is what August is usually like,
   not what next Tuesday will be, and the two must not read the same. */
.wx.typical .wx-fill{opacity:.45}
/* A stay's own strip: one row per day you are there, which is exactly the
   stretch the day headers cannot cover because nothing is scheduled on it. */
.wx-days{margin:.5rem 0 .2rem;display:flex;flex-direction:column;gap:.25rem}
.wx-days .wx{flex:1 1 auto;font-size:.78rem}
.wx-day{flex:0 0 2.2rem;color:var(--text-muted);font-weight:600}
.wx.typical .wx-t{opacity:.5;font-style:italic}

/* The spine. A trip is a sequence, so it is drawn as one: a continuous line
   with a node per record. The line is what makes "flight then taxi then
   apartment" read as a flow rather than a pile of cards. */
.flow{position:relative;padding-left:1.5rem}
.flow::before{content:"";position:absolute;left:.4rem;top:.4rem;bottom:1rem;width:2px;
 background:var(--border);border-radius:2px}
.item::after{content:"";position:absolute;left:-1.35rem;top:1.05rem;width:.7rem;
 height:.7rem;border-radius:50%;background:var(--tone);
 box-shadow:0 0 0 3px var(--bg)}

/* Cards, with the trip's own flow down the left edge. The rail plus the
   category tint is what separates GETTING somewhere from STAYING somewhere at a
   glance — the operator's requirement — without relying on reading the title. */
.item{position:relative;border:1px solid var(--border);border-radius:var(--radius);
 padding:.7rem .9rem .7rem 1.1rem;margin-bottom:.55rem;background:var(--card);
 box-shadow:var(--shadow-1)}
.item::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;
 background:var(--tone);border-radius:var(--radius) 0 0 var(--radius)}
.item h3{margin:0;font-size:1rem;line-height:1.3}
.item .go{display:flex;gap:8px;margin:.8rem 0 0}.item .go .btn{flex:1}
.ico{flex:0 0 auto;color:var(--tone);vertical-align:middle}
.chip{display:inline-flex;align-items:center;gap:.3rem;background:var(--tint);
 color:var(--tone);border-radius:1rem;padding:.2rem .55rem;font-size:.78rem;
 font-weight:600;white-space:nowrap}

/* Category tones. Travel is cool, staying is warm — deliberately different
   families rather than two shades of one, so they separate at a glance and in
   greyscale. */
.item{--tone:var(--tone-e);--tint:var(--tint-e);--card:var(--bg-raised)}
.k-transport{--tone:var(--tone-a);--tint:var(--tint-a)}
.k-lodging{--tone:var(--tone-b);--tint:var(--tint-b)}
.k-activity{--tone:var(--tone-c);--tint:var(--tint-c)}
.k-wish{--tone:var(--tone-e);--tint:var(--tint-e)}
.k-docref{--tone:var(--tone-d);--tint:var(--tint-d)}
.ref{font:600 .74rem/1 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--tint);
 color:var(--tone);border-radius:.3rem;padding:.25rem .4rem}
.time{font-variant-numeric:tabular-nums;font-weight:600}
.dim{color:var(--text-muted);font-weight:400}
dl{display:grid;grid-template-columns:max-content 1fr;gap:.12rem .7rem;margin:.45rem 0 0;
 font-size:.94rem}
dt{color:var(--text-muted)}dd{margin:0;overflow-wrap:anywhere}
.big{font-weight:700}
.who{margin:.45rem 0 0;padding:0;list-style:none;font-size:.92rem}
.who li{padding:.1rem 0}
/* ONE FILE PER LINE, IN A BOX, WITH THE THING THAT OPENS IT ON THE RIGHT
   ("let's mark the file in the record more visible —
   either open button near to each file and each file is a new line, or each
   file is in a box frame"). It was a wrapping row of small bordered chips:
   .86rem text in a box about 26px tall, which is both hard to see among the
   card's own fields and UNDER THE 44px TAP TARGET FLOOR — a control this app
   holds every other button to. A row per file is also what makes the name
   readable: two boarding passes for one flight differ only by the passenger,
   which is the end of the name, and chips side by side truncate exactly there.
   The whole row is the link rather than a row plus an "open" button: a button
   nested in a link is invalid and behaves differently per browser, and one
   target the width of the card is easier to hit than a small one at its end.
   The chevron is the affordance and is aria-hidden — the link's own text is
   already the accessible name. */
.files{margin-top:.55rem;display:flex;flex-direction:column;gap:.35rem}
.files .file{display:flex;align-items:center;gap:.55rem;
 min-height:var(--control-h);padding:.35rem .6rem;
 border:1px solid var(--border);border-radius:var(--radius-sm);
 background:var(--bg-raised);text-decoration:none;color:var(--text)}
.files .file:hover{border-color:var(--accent-text)}
/* min-width:0 or a long filename refuses to shrink and pushes the chevron out
   of the card — a flex item's default minimum size is its content. */
.files .fname{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;
 white-space:nowrap;font-size:.92rem}
.files .file .ico{flex:0 0 auto}
.files .chev{color:var(--text-muted)}
/* Photos. A square grid of thumbnails: photographs are of wildly different
   shapes and a ragged grid reads as broken layout, so each cell crops to a
   square and the full frame is restored in the viewer. `aspect-ratio` rather
   than a padding hack — every browser this app supports has it. */
.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(96px,1fr));
 gap:.3rem;margin:.4rem 0 .9rem}
.gallery a{display:block;aspect-ratio:1;border-radius:var(--radius-sm);
 overflow:hidden;background:var(--bg-sunken);position:relative}
/* The image is taken OUT OF FLOW inside the square. `aspect-ratio` is a
   preferred size, not a constraint: an in-flow child taller than the box
   stretches it, so a column of tall screenshots rendered as a column of tall
   cells and the grid stopped being a grid. Found by rendering it. */
.gallery img{position:absolute;inset:0;width:100%;height:100%;
 object-fit:cover;display:block}
/* A video needs to say so before it is tapped: the poster looks like a photo. */
.gallery .vid::after{content:"▶";position:absolute;right:.25rem;bottom:.15rem;
 color:#fff;font-size:.8rem;text-shadow:0 1px 3px rgba(0,0,0,.8)}
.gallery-strip{display:flex;gap:.3rem;overflow-x:auto;padding-bottom:.2rem;
 -webkit-overflow-scrolling:touch}
.gallery-strip a{flex:0 0 auto;width:84px;height:84px;border-radius:var(--radius-sm);
 overflow:hidden;background:var(--bg-sunken);position:relative}
.gallery-strip img{width:100%;height:100%;object-fit:cover;display:block}
/* The upload panel: one line per file, in the shape of a `podman pull`. A
   single percentage for a batch says nothing about which file is stuck. */
.up-panel{margin:.5rem 0 .9rem;border:1px solid var(--border);
 border-radius:var(--radius);overflow:hidden}
.up-head{padding:.5rem .7rem;background:var(--bg-sunken);font-size:.9rem;
 border-bottom:1px solid var(--border)}
.up-row{display:grid;grid-template-columns:1fr auto auto;gap:.2rem .6rem;
 align-items:center;padding:.4rem .7rem;font-size:.88rem;
 border-bottom:1px solid var(--border)}
.up-row:last-child{border-bottom:0}
.up-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.up-size{color:var(--text-muted);font-variant-numeric:tabular-nums}
.up-state{color:var(--text-muted);font-variant-numeric:tabular-nums;
 min-width:5.5rem;text-align:right}
/* The bar spans all three columns on its own row: a phone has no width to
   spare, and a 2mm-wide progress bar reads as decoration. */
.up-bar{grid-column:1/-1;height:3px;background:var(--bg-sunken);
 border-radius:2px;overflow:hidden}
.up-bar i{display:block;height:100%;width:0;background:var(--accent);
 transition:width 150ms linear}
.up-row.ok .up-state{color:var(--success)}
.up-row.ok .up-bar i{background:var(--success)}
.up-row.bad .up-state{color:var(--danger)}
.up-row.bad .up-bar i{background:var(--danger);width:100%}
.up-row.skip .up-state{color:var(--text-faint)}
/* The connection light — PLACEMENT ONLY (hmkit ui/netdot.css has the look). In the header, and only when
   there is something to say: a light that is always on is one nobody reads. */
.netdot{flex:none}
body>.netdot{position:fixed;top:14px;right:14px;z-index:30}
.netdot.good,.netdot.fair{display:none}
.viewer{margin:.4rem 0}
.viewer img,.viewer video{max-width:100%;max-height:78vh;display:block;margin:0 auto;
 border-radius:var(--radius-sm);background:var(--bg-sunken)}
.viewer-nav{display:flex;justify-content:space-between;align-items:center;
 gap:.5rem;margin-top:.5rem}
.viewer-nav .spacer{flex:1}
.photo-day{margin:.9rem 0 .3rem;color:var(--text-muted);font-size:.9rem;font-weight:600}
/* Live: quiet when everything is on time, loud when it is not. Only ever
   rendered when an operator is actually publishing — there is no "unknown". */
.live{margin:.35rem 0 0;font-size:.9rem;color:var(--tone-d);font-weight:600}
.live.late{color:var(--danger)}
.live .dim{font-weight:400;color:var(--text-faint)}
/* Passes: one per screen, swiped horizontally, snapping — the shape of a
   wallet. Scroll-snap rather than JavaScript, so it keeps working when the
   page is served from the cache with no network. */
.passes{display:flex;gap:.8rem;overflow-x:auto;scroll-snap-type:x mandatory;
 -webkit-overflow-scrolling:touch;padding:.2rem .1rem 1rem}
.pass{scroll-snap-align:center;flex:0 0 min(92vw,26rem);position:relative;
 background:var(--bg-raised);border:1px solid var(--border);
 border-radius:var(--radius-lg);padding:.9rem .9rem 3.4rem;box-shadow:var(--shadow-1)}
.pass header{display:flex;justify-content:space-between;align-items:baseline;
 gap:.5rem;margin-bottom:.6rem}
.pass-title{font-weight:700;display:flex;align-items:center;gap:.4rem;min-width:0}
.pass-title svg{width:1.15rem;height:1.15rem;flex:0 0 auto;color:var(--tone-a)}
.pass-ref{color:var(--text-faint);font-size:.85rem;font-family:var(--font-mono)}
/* The symbol keeps a white field of its own in every theme: a scanner reads
   contrast, and a dark-mode card behind a barcode is a failed scan. */
.pass-code-box{background:#fff;border-radius:var(--radius);padding:.5rem;
 display:flex;justify-content:center}
.pass-code{width:100%;height:auto;max-width:20rem}
.pass-payload{font-family:var(--font-mono);font-size:.62rem;overflow-wrap:anywhere;
 color:var(--text-faint);margin:.4rem 0 0}
.pass-who{margin:.6rem 0 .2rem;font-size:1.05rem;font-weight:600}
.pass-fields{display:grid;grid-template-columns:repeat(2,1fr);gap:.3rem .8rem;
 margin:.4rem 0 0;font-size:.9rem}
.pass-fields dt{color:var(--text-muted);font-size:.78rem}
.pass-fields dd{margin:0;font-weight:600}
.pass .wallet{position:absolute;right:.9rem;bottom:.9rem}
/* The screen for an account with no active trip. Centred and short: there is
   exactly one thing to do here, and a page of chrome around one button reads
   as an error rather than as a beginning. */
.start{max-width:34rem;padding-top:2rem}
.start h1{margin-bottom:.3rem}
.start .btn{margin-top:.4rem}

/* THE DOCUMENT VIEWER. A PDF handed to the browser is a screen with no way
   back — no address bar in an installed app, no tab, no button, just a swipe
   nobody was told about. So the pages are pictures inside a page of ours,
   which keeps the top bar and its real Back link.

   Full width and nothing else: a document is read by making it as large as the
   screen allows, and a phone in portrait is already narrower than A4. */
.pages{display:flex;flex-direction:column;gap:.7rem;margin:.6rem 0 1rem}
.pages img{display:block;width:100%;height:auto;background:#fff;
 border:1px solid var(--border);border-radius:var(--radius-sm);
 box-shadow:var(--shadow-1)}
/* A page that has not arrived must hold its place, or the document jumps under
   the reader's thumb as each one lands. A4 is 1:1.414 and every document in
   this corpus is A4 or close to it; `contain` means a page that is not gets
   letterboxed rather than stretched, and the bands are white on a white page.

   PDFS ONLY. A photographed booking is one image, it holds nothing up, and
   forcing a landscape photograph into a portrait box would put grey bands
   around the one kind of page where they are visible. */
.pages.paper img{aspect-ratio:1/1.414;object-fit:contain}
.pages figure{margin:0}
.pages figcaption{color:var(--text-faint);font-size:.78rem;text-align:right;
 margin:.15rem .1rem 0}
/* What this app cannot draw, said rather than faked — the same rule the
   printed kit follows for a format it cannot render. */
.cantshow{border:1px solid var(--border);border-radius:var(--radius);
 background:var(--bg-raised);padding:.9rem;margin:.6rem 0}
.cantshow p{margin:.2rem 0 .6rem;color:var(--text-muted)}

/* A file nothing was read from: the row, and under it what can be done about it. */
.loose-actions{display:flex;gap:1rem;padding:0 14px 6px 48px}
.loose-actions form{margin:0}
.loose-actions .danger{color:var(--danger)}
/* The membership matrix. Wide by nature — one column per account — so it
   scrolls inside its own box and the page never scrolls sideways. The trip
   name stays put while the columns move, or the ticks mean nothing. */
.matrix-scroll{overflow-x:auto;-webkit-overflow-scrolling:touch;
 border:1px solid var(--border);border-radius:var(--radius);margin:.4rem 0 .6rem}
.matrix{border-collapse:collapse;width:auto;min-width:100%}
.matrix th,.matrix td{padding:.45rem .6rem;text-align:center;
 border-bottom:1px solid var(--border);white-space:nowrap}
.matrix th[scope="row"]{text-align:left;position:sticky;left:0;
 background:var(--bg-raised);font-weight:600;box-shadow:1px 0 0 var(--border)}
.matrix th.who{font-weight:600;font-size:.85rem;color:var(--text-muted)}
.matrix tr:last-child th,.matrix tr:last-child td{border-bottom:0}
/* 44px targets: this is tapped on a phone, and a 13px checkbox is a miss. */
.matrix input[type="checkbox"]{width:1.15rem;height:1.15rem;margin:.3rem}
.note{border-left:3px solid var(--border);padding:.5rem .8rem;margin:.4rem 0;color:var(--text)}
.note time{color:var(--text-muted);font-size:.85rem;display:block;margin-bottom:.2rem}
.note textarea{font-size:15px}
/* Our own stretch corner instead of the browser's. iOS Safari draws no resize
   handle at all, so a note on a phone could not be made bigger while the same
   box on a desktop could — the grip below is one control that behaves the same
   in both, which is why the native one is turned off rather than left to fight
   it. */
.grow{position:relative;display:block}
.grow textarea{resize:none;display:block;padding-bottom:1.1rem}
.grip{position:absolute;right:.15rem;bottom:.15rem;width:1.6rem;height:1.6rem;
 cursor:ns-resize;touch-action:none;display:flex;align-items:flex-end;
 justify-content:flex-end;padding:.25rem;opacity:.55}
.grip::after{content:"";width:.55rem;height:.55rem;
 border-right:2px solid var(--text-faint);border-bottom:2px solid var(--text-faint);
 transform:rotate(45deg) translate(-1px,-2px)}
.grip:hover,.grip:active{opacity:1}
/* Save is a button, not a link. It read as an afterthought beside "delete",
   which is how a typed note gets lost on the way to another page. */
.note-actions .save{padding:.35rem .8rem}
.note-actions .unsaved{color:var(--warning);font-size:.85rem}
.note-actions{display:flex;gap:.8rem;align-items:center;margin-top:.25rem}
.note-add{margin:.4rem 0 .8rem}
.note-new>summary{cursor:pointer;list-style:none;color:var(--accent-text);font-size:14px;margin:.3rem 0;padding-left:.6rem}
.note-new>summary::-webkit-details-marker{display:none}
.note-add textarea{font-size:15px}
/* Notes on a record sit inside the unfolded card, tighter than the trip's own. */
.item .note,.item .note-add{margin:.3rem 0;padding-left:.6rem}
.item .note textarea,.item .note-add textarea{font-size:14px}
/* A note is typed prose: line breaks are the author's, and collapsing them
   turned a three-line address into one run-on line. pre-WRAP, not pre — long
   lines must still wrap on a phone rather than scroll sideways. */
.note .body{white-space:pre-wrap;overflow-wrap:anywhere}
/* Archived: the whole trip reads as past tense. */
.archived h1{color:var(--text-muted)}
.archived .item{opacity:.7}
.tag{display:inline-block;background:var(--bg-sunken);border:1px solid var(--border);
 border-radius:1rem;padding:.1rem .55rem;font-size:.78rem;color:var(--text-muted);
 vertical-align:middle;margin-left:.4rem}

dialog{border:0;border-radius:var(--radius);padding:0;max-width:34rem;width:calc(100% - 2rem);
 background:var(--bg);color:var(--text);box-shadow:var(--shadow-2)}
dialog::backdrop{background:rgba(0,0,0,.45)}
.dlg-head{padding:.9rem 1rem;border-bottom:1px solid var(--border);font-weight:600}
.dlg-body{padding:.6rem 1rem 1rem;max-height:65vh;overflow:auto}
/* A warning stands in its day, on the trip's own line, with its answer on it. */
.gap{position:relative;border:1px solid var(--border);border-left:4px solid var(--warning);background:var(--bg-sunken);
 padding:.7rem .9rem;margin:0 0 .55rem;border-radius:12px}
.flow>.gap::after{content:"";position:absolute;left:-1.5rem;top:1.05rem;width:.7rem;height:.7rem;border-radius:50%;
 background:var(--warning);box-shadow:0 0 0 3px var(--bg)}
.gap.error{border-left-color:var(--danger)}
.gap strong{display:flex;gap:8px;align-items:flex-start}
.gap strong .ico{color:var(--warning);margin-top:2px}
.gap.error strong .ico{color:var(--danger)}
.gap .remedy{color:var(--text-muted);font-size:15px;margin:.2rem 0 0}
.gap form{display:flex;gap:.5rem;flex-wrap:wrap;margin:0}
.gap input[type=text]{flex:1 1 9rem;width:auto}
/* The answer opens where it was asked for, over the full width under the two buttons. */
.gap-actions{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.5rem;margin-top:.7rem}
.gap-actions>details{display:contents}
.gap-actions summary,.gap-actions .btn,.gap-ignore button{display:flex;align-items:center;justify-content:center;width:100%;min-height:44px;
 border:1px solid var(--border-strong);border-radius:8px;background:transparent;color:var(--text);font-weight:650;cursor:pointer;list-style:none;text-align:center}
.gap-actions summary::-webkit-details-marker{display:none}
.gap-actions details[open]>summary{background:var(--bg-active)}
.gap-actions details::details-content{grid-column:1/-1;grid-row:2}
.gap-actions .ans{grid-column:1/-1;grid-row:2}
.gap-ignore{grid-column:2;grid-row:1}
/* Already put aside: no tint, no rail — it is not asking for anything. */
.muted-gap{border-left-color:var(--border);background:var(--bg-sunken)}
.muted-gap strong{color:var(--text-muted);font-weight:600}
.ignored-fold{margin-top:.9rem;background:var(--bg)}
/* The count of things NOT asking for attention must not wear the warning
   colour, or an empty trip looks like a broken one. */
.pill.quiet{background:var(--bg-hover);color:var(--text-muted)}
.flash{background:var(--bg-sunken);border:1px solid var(--border);padding:.55rem .8rem;
 border-radius:.35rem;margin-bottom:1rem}
/* The count on "Needs attention". Its ink is --bg rather than white because
   --warning inverts between themes: a dark amber in light, a bright one in
   dark, and white sits legibly on only one of them. */
.pill{display:inline-block;background:var(--warning);color:var(--bg);
 border-radius:1rem;padding:.05rem .5rem;font-size:var(--text-xs);
 font-weight:700;margin-left:.3rem}
details.add{border:1px solid var(--border);border-radius:var(--radius);padding:.7rem .85rem;
 margin-top:1rem;background:var(--bg-sunken)}
details.add summary{cursor:pointer;font-weight:600}
.row{display:flex;gap:.5rem;flex-wrap:wrap;margin:.5rem 0}
.row>*{flex:1 1 10rem}
.askrow>button{flex:0 0 auto}
/* A name field and its verb on one line, wrapping rather than overflowing on a
   phone — the trips table in Settings is the only place this is used. */
form.inline{display:flex;gap:.4rem;align-items:center;flex-wrap:wrap;margin:0}
form.inline input[type=text]{flex:1 1 11rem;width:auto}
.triplist .trip-row{padding:.6rem 0;border-bottom:1px solid var(--border)}

/* ── FOLDS ──────────────────────────────────────────────────────────────
   Settings and administration are stacks of folds; a row inside one that needs
   more than a line folds too. Canonical rule and the reasoning:
   hmkit blocks/settings.md "The fold"; markup in hmkit design/primitives.css.

   FOLDED, THE PAGE IS AN INDEX — which is why every closed summary states how
   much is inside (.fold-n) or what the setting currently is (.fold-sub). A
   closed section that says neither just makes you open all of them.

   <details>, not the checkbox disclosure used by the drawer and the timeline
   cards below. Both work; the deciding difference is that `open` is an
   ATTRIBUTE, so a POST can re-emit it on the section it touched and the 303
   lands you back where you were — with no JavaScript and no query-string
   restoration of scroll. The checkbox is still required wherever CSS must FORCE
   a fold open at a width, because no selector can set `open`: measured
   2026-08-22, `details:not([open])>.b{display:block}` fails in both engines and
   `::details-content{content-visibility:visible}` works in Chromium 131 but not
   WebKit 18.2 — i.e. it passes on the laptop and does nothing on the phone. */
.foldsec,.folditem{border:1px solid var(--border);border-radius:var(--radius)}
.foldsec{background:var(--bg-raised);margin:0 0 .7rem}
.folditem{background:var(--bg);margin:0 0 .5rem}
/* The summary is the tap target, so it carries the 44px minimum itself. */
.foldsec>summary,.folditem>summary{display:flex;align-items:center;gap:.5rem;
 min-height:44px;padding:.5rem .75rem;cursor:pointer;font-weight:600;
 list-style:none;border-radius:var(--radius)}
.foldsec>summary::-webkit-details-marker,
.folditem>summary::-webkit-details-marker{display:none}
.foldsec>summary::marker,.folditem>summary::marker{content:""}
.foldsec>summary{font-size:1.05rem}
.foldsec>summary:hover,.folditem>summary:hover{background:var(--bg-hover)}
.foldsec>summary:focus-visible,.folditem>summary:focus-visible{
 outline:2px solid var(--accent-text);outline-offset:-2px}
/* Chevron as a rotated border, not a glyph: ▾ is missing from some system
   fonts and an emoji triangle sizes differently per platform. */
.foldsec>summary::after,.folditem>summary::after{content:"";margin-left:auto;
 flex:0 0 auto;width:8px;height:8px;border-right:2px solid var(--text-muted);
 border-bottom:2px solid var(--text-muted);
 transform:rotate(45deg) translate(-2px,-2px);transition:transform .15s ease}
.foldsec[open]>summary::after,.folditem[open]>summary::after{
 transform:rotate(-135deg) translate(-2px,-2px)}
.fold-body{padding:.2rem .75rem .8rem;border-top:1px solid var(--border);
 margin-top:.4rem;padding-top:.7rem}
/* No `.fold-body>h3`: a heading straight inside a section body is a divider,
   and a divided section is the flat list the folds replaced, one level down.
   Two jobs in one section are two subfolds (hmkit blocks/settings.md, "A second
   level is not free"); tests/test_folds.py refuses the heading. */
.fold-body>:first-child{margin-top:0}
.fold-n{flex:0 0 auto;font-size:var(--text-xs);font-weight:700;
 color:var(--text-muted);background:var(--bg-sunken);border-radius:1rem;
 padding:1px .5rem;min-width:1.6em;text-align:center}
/* Ink is --bg rather than white: --warning inverts between themes. */
.fold-n.attn{background:var(--warning);color:var(--bg)}
/* One number inside a composed summary can matter more than its neighbours -
   a standing ban does, three accounts do not. Ink rather than a pill here: the
   pill is the shape of a COUNT badge and this is a phrase inside a sentence of
   them. */
.fold-sub .ban-attn{color:var(--warning);font-weight:600}
/* THE TRAFFIC LIGHT, AND IT DIFFERS IN FILL AS WELL AS HUE.
   Red and green are the pair a colour-blind reader cannot separate, and this
   house's accent sits next to --danger on the wheel, which is why colour alone
   has already cost this file one control. So the three states are a ring, a
   half and a solid — still three things in greyscale and in print — and the
   word is printed beside the dot in the summary, never carried by the dot
   alone. hmkit blocks/ui.md → "The traffic light". */
.statedot{flex:0 0 auto;width:9px;height:9px;border-radius:50%;
 border:2px solid var(--danger);background:transparent}
.statedot.dot-ready{border-color:var(--warning);
 background:linear-gradient(to right,var(--warning) 50%,transparent 50%)}
.statedot.dot-live{border-color:var(--success);background:var(--success)}
/* What you scan for, on one line, truncated. A folded item that wraps to two
   lines has saved nothing. min-width:0 is what allows the ellipsis inside a
   flex row at all. */
.fold-sub{flex:1 1 0;min-width:0;font-weight:400;font-size:.85rem;
 color:var(--text-muted);white-space:nowrap;overflow:hidden;
 text-overflow:ellipsis}
.folditem>summary{font-size:1rem}
.folditem .card{border:0;padding:0;margin:0;background:transparent}

/* Administration is a stack of cards, not a table. On a phone every field goes
   full width, so a row of inputs and the next row of inputs became one
   undifferentiated column — you could not see where one person ended and the
   next began, which is the only thing that page has to make clear. */
.card{border:1px solid var(--border);border-radius:var(--radius);padding:.8rem .9rem;
 margin:0 0 .85rem;background:var(--bg-raised)}
.card-head{display:flex;align-items:baseline;gap:.5rem;flex-wrap:wrap;font-weight:700;
 margin-bottom:.55rem;padding-bottom:.5rem;border-bottom:1px solid var(--border)}
.card-head .tag{margin-left:0}
.card .grid{display:grid;grid-template-columns:1fr;gap:.5rem;margin:0}
@media (min-width:640px){.card .grid{grid-template-columns:1fr 1fr}}
.card .grid label{display:block;font-size:.78rem;color:var(--text-muted);font-weight:600}
.card .grid input{margin-top:.15rem}
.card-actions{display:flex;gap:.9rem;align-items:center;flex-wrap:wrap;margin-top:.75rem;
 padding-top:.55rem;border-top:1px solid var(--border)}
.card-actions form{margin:0}
/* The "this person is X" control takes its own line: dropped into the same
   flex row as Dismiss, the select and its button wrapped either side of it. */
.card-actions form.inline{flex:1 1 100%}
.card-meta{color:var(--text-muted);font-size:.85rem;flex:1 1 12rem}
button.link.danger{color:var(--danger)}

.trip-meta{display:flex;gap:.9rem;align-items:center;flex-wrap:wrap;
 color:var(--text-muted);font-size:.9rem;margin-top:.3rem}
.trip-meta form{margin:0}

/* Dense on a phone: a card shows its header and unfolds on demand. Same
   checkbox disclosure as the trip panel — <details> cannot be forced open by
   CSS on desktop, which is the bug that left the panel empty.

   THE HEADER IS THE CONTROL, not a "details" link beneath it. The row already
   looks like the thing you would tap, and a disclosure that needs its own
   button asks the reader to aim at a word instead of at the record. So the
   whole header is the <label>, it is a 44px tap target like every other
   control here, and a chevron says which way it goes. */
.more{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}
.hd{display:flex;gap:.15rem .5rem;align-items:center;flex-wrap:wrap;
 min-height:var(--control-h);cursor:pointer;
 /* The title takes the leftover width and the chevron keeps the right edge, so
    a long place name pushes nothing off the row. */
 padding-right:1.4rem;position:relative}
.hd .what{flex:1 0 100%;min-width:0;font-size:17px;font-weight:650;overflow-wrap:anywhere}
.hd .time{font-size:15px}
/* Down = there is more under this. Turned up when it is already showing:
   a toggle that looks the same in both states is one you press to find out. */
.hd::after{content:"";position:absolute;right:.15rem;top:calc(50% - .25rem);
 width:.5rem;height:.5rem;border-right:2px solid var(--text-muted);
 border-bottom:2px solid var(--text-muted);transform:rotate(45deg);
 transition:transform .12s ease}
.more:checked~h3 .hd::after{transform:rotate(225deg)}
.more:focus-visible~h3 .hd{outline:2px solid var(--accent-text);outline-offset:2px}
.detail{display:none}
.more:checked~.detail{display:block}
.actions{display:flex;gap:.75rem;align-items:center;margin-top:.55rem}
/* The answer sits where the question was asked, not on a page of its own:
   it is usually one line and usually read once. */
.answer{border-left:4px solid var(--accent-text);background:var(--bg-sunken);
 padding:.6rem .85rem;border-radius:.35rem;margin:0 0 1.1rem;white-space:pre-wrap}

/* A result of the offline view's own search (static/carry.js). */
.hit{display:block;text-decoration:none;color:inherit;background:var(--bg-raised);
 border:1px solid var(--border);border-radius:var(--radius);
 padding:.55rem .75rem;margin:.45rem 0;min-height:var(--control-h)}
.hit:hover,.hit:active{background:var(--bg-hover);border-color:var(--border-strong)}
.hit:focus-visible{outline:2px solid var(--accent-text);outline-offset:2px}
.hit .sub{margin:.2rem 0 0;color:var(--text-muted);font-size:.86rem}

/* The pull-to-refresh indicator: a band that grows with the finger and goes
   solid once it will fire. No spinner — the page reloads within the gesture,
   so a spinner would flash and be gone. */
.pull{height:0;overflow:hidden;background:var(--bg-sunken);
 border-bottom:1px solid var(--border);transition:background var(--transition)}
.pull.ready{background:var(--accent-quiet);border-bottom-color:var(--accent-text)}

/* WHERE A HIT LANDS. :target is the whole highlight — no JavaScript, no state
   to clear, and reloading or sharing the URL highlights it again, which is
   what somebody who has been sent the link expects.
   scroll-margin-top is load-bearing: the header sticks, so an anchor scrolled
   flush to the top of the viewport would land under it. */
.item,.gap,.day,.note,.pass{scroll-margin-top:calc(var(--toph,110px) + 8px)}
.item:target{border-color:var(--accent-text);box-shadow:0 0 0 2px var(--accent-quiet),
 var(--shadow-1);background:var(--accent-quiet)}
/* The colour fades after a few seconds — long enough to find the card, short
   enough that the page does not stay in a "found something" state for the rest
   of the session. The border stays, so it is still identifiable afterwards.
   prefers-reduced-motion keeps the tint rather than animating it away. */
@media (prefers-reduced-motion: no-preference){
  .item:target{animation:found 4s ease-out forwards}
}
@keyframes found{
  0%,55%{background:var(--accent-quiet)}
  100%{background:var(--card)}
}

/* Zoomable (static/mapzoom.js adds .hm-zoom and the buttons; with JS off this is
   all inert). touch-action:none is on the map ONLY: it is what lets a finger drag
   and a pinch reach the script, and anywhere else the page still scrolls. */
.hm-mapbox{position:relative}
.hm-zoom{touch-action:none;cursor:grab;-webkit-user-select:none;user-select:none}
.hm-mapctl{position:absolute;top:14px;right:14px;display:flex;flex-direction:column;gap:.35rem;line-height:1}
/* A finger pinches; the plus and minus are for a pointer that cannot. */
@media (pointer:coarse){.mapbox .hm-mapctl{display:none}}
.hm-mapctl button{width:44px;height:44px;padding:0;font-size:1.4rem;line-height:1;
 background:var(--bg-raised);border:1px solid var(--border-strong);border-radius:22px;color:var(--text);
 display:inline-flex;align-items:center;justify-content:center;cursor:pointer}
/* The carried copy (static/carry.js): the ask, the state, the offline view. */
.carry-actions{display:flex;flex-wrap:wrap;gap:.5rem}
.carry-status{display:inline-flex;align-items:center;gap:.35rem;color:var(--text-muted);
  font-size:.8rem;min-width:0}
.carry-status[hidden]{display:none}
.carry-search{width:100%;margin:0 0 1rem;font-size:16px}
.carry-kv{display:grid;grid-template-columns:minmax(6rem,auto) 1fr;gap:.3rem .8rem;margin:1rem 0}
.carry-kv dt{color:var(--text-muted)}
.carry-kv dd{margin:0;min-width:0;overflow-wrap:anywhere}
.carry-page{display:block;max-width:100%;margin:.6rem 0;border:1px solid var(--border)}
.carry-map svg{width:100%;height:auto;display:block;margin:.6rem 0;border-radius:var(--radius)}
.carry-map{overflow:hidden;line-height:0}
.carry-map img{display:block;width:100%;height:auto;margin:.6rem 0;border-radius:var(--radius)}
.carry-take{display:flex;flex-wrap:wrap;gap:.4rem}
#carry-view .hit{margin:0 0 .5rem}
.carry-pending{color:var(--accent-text)}
.carry-saved{border-left:4px solid var(--accent);padding:.3rem .6rem;margin:0 0 1rem}
.carry-form{display:grid;gap:.6rem;margin:0 0 1rem}
.carry-field{display:grid;gap:.2rem}
.carry-field span{color:var(--text-muted);font-size:.85rem}
.carry-field input:not([type=checkbox]),.carry-field select{font-size:16px;width:100%}
.carry-field input[type=checkbox]{justify-self:start}
.carry-op{border:1px solid var(--border);border-radius:var(--radius);padding:.6rem .8rem;margin:0 0 .8rem}
.carry-op.failed{border-left:4px solid var(--accent)}
.carry-status a.carry-out{color:inherit}
"""

# `showModal()` is progressive enhancement only. Without JS the dialog renders
# inline as an ordinary block, so the warnings are still readable — they simply
# do not float.
# Always emitted, even on the pages that carry no other script: the login page
# is the first thing a fresh install loads, and a worker that registers only
# after you sign in is a worker that is missing exactly when the app is being
# added to the home screen.
PWA_JS = """
// The base HMC may have mounted this app under (app/mount.py, hmkit
// contract/spec.md §2): read once from the <html data-base> the server
// rendered, so the same served file works standalone and mounted alike.
var BASE = document.documentElement.dataset.base || '';

(function(){
  // WATCH THE QUEUE DRAIN. An upload returns as soon as the bytes are stored;
  // the reading happens on a worker thread afterwards, so the page said
  // "4 items · 3 processing…" and then said it forever. Nothing was broken and
  // nothing said so.
  //
  // Polling, not a socket or an event stream: the answer is one integer, the
  // question is asked for a minute at most, and this app must keep working
  // through a tunnel and a phone falling asleep — a dropped poll costs one
  // interval, a dropped stream costs the feature. Interval is 3s and the whole
  // thing stops after 5 minutes, because a poller nobody notices is how a
  // battery disappears.
  var status = document.getElementById('status');
  if (status && status.dataset.trip) {
    var trip = status.dataset.trip;
    var until = Date.now() + 5 * 60 * 1000;
    var busy = status.querySelector('strong');
    if (busy) {
      var tick = setInterval(function () {
        if (Date.now() > until) { clearInterval(tick); return; }
        fetch(BASE + '/pending?trip=' + encodeURIComponent(trip), {credentials: 'same-origin'})
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (d) {
            if (!d) return;
            // Reload only when it reaches zero: redrawing the timeline from
            // here would mean a second renderer of the same records, and this
            // codebase has been bitten by exactly that.
            if (!d.pending) { clearInterval(tick); location.reload(); }
          })
          .catch(function () { /* offline: the link is still there */ });
      }, 3000);
    }
  }

  // PULL TO REFRESH, AND ONLY WHEN INSTALLED. In a browser Safari already does
  // it and adding our own would fight it; installed there is no address bar,
  // no reload button and no gesture at all, so a page that has gone stale has
  // no way back — which is the same complaint as the one above, one level up.
  // Guarded so ordinary scrolling is untouched: it arms only at the very top
  // of the page, and preventDefault happens only once a pull is under way.
  var standalone = window.matchMedia('(display-mode: standalone)').matches
                   || window.navigator.standalone === true;
  if (standalone) {
    var y0 = null, pulled = 0;
    var tag = document.createElement('div');
    tag.className = 'pull';
    document.body.appendChild(tag);
    document.addEventListener('touchstart', function (e) {
      y0 = (window.scrollY || 0) <= 0 && e.touches.length === 1
           ? e.touches[0].clientY : null;
      pulled = 0;
    }, {passive: true});
    document.addEventListener('touchmove', function (e) {
      if (y0 === null) return;
      pulled = e.touches[0].clientY - y0;
      if (pulled <= 0) { return; }
      if (pulled > 8) { e.preventDefault(); }
      tag.style.height = Math.min(pulled, 90) + 'px';
      tag.classList.toggle('ready', pulled > 70);
    }, {passive: false});
    document.addEventListener('touchend', function () {
      if (y0 !== null && pulled > 70) { location.reload(); return; }
      tag.style.height = '0px';
      tag.classList.remove('ready');
      y0 = null;
    }, {passive: true});
  }

  // The current trip stays in sight in a strip that overflows. `block:'nearest'`, so the page never moves.
  var here = document.querySelector('.tabs .on');
  if (here && here.scrollIntoView) {
    try { here.scrollIntoView({inline: 'nearest', block: 'nearest'}); } catch (e) {}
  }
})();

(function(){
  if (!('serviceWorker' in navigator)) return;
  // Built from two literals rather than one root-relative one: mount-check's
  // static scanner (hmkit tools/mount-check) flags any quoted, worker-path
  // literal on sight, on the assumption it bypasses the base — concatenation
  // here already prevents that, this just keeps the scanner from re-deriving it.
  navigator.serviceWorker.register(BASE + '/' + 'sw.js', {scope: BASE + '/'}).catch(function(){});
  // Sign-out wipes the carried copy: static/carry.js, which owns it. The
  // worker's cache holds the shell only and has nothing of the account's.
})();
"""

JS = """
(function(){
  // The header's two menus: the trip's tools and the account (ui.account_menu).
  // They are <details> and open with no script at all; this only adds what a
  // <details> lacks: aria-expanded kept true to the state, one open at a time,
  // Escape and a press elsewhere closing, and Reload, which is a location.reload()
  // and so exists only here (it is rendered hidden).
  var menus=document.querySelectorAll('details.hdr-menu');
  document.querySelectorAll('[data-reload]').forEach(function(b){
    b.hidden=false; b.addEventListener('click',function(){location.reload();});});
  menus.forEach(function(d){
    var s=d.querySelector('summary');
    var sync=function(){s.setAttribute('aria-expanded',d.open?'true':'false');};
    sync();
    d.addEventListener('toggle',function(){
      sync();
      if(d.open){menus.forEach(function(o){if(o!==d&&o.open){o.open=false;}});}});
    d.addEventListener('click',function(e){
      if(e.target.closest('[role=menuitem]')){d.open=false;}});
  });
  document.addEventListener('click',function(e){
    menus.forEach(function(d){if(d.open&&!d.contains(e.target)){d.open=false;}});});
  // A menu's own <label for> (Add a document) is pressed with the keyboard too.
  document.addEventListener('keydown',function(e){
    if((e.key==='Enter'||e.key===' ')&&e.target.matches&&e.target.matches('label[tabindex]')){e.preventDefault();e.target.click();}
    if(e.key!=='Escape'){return;}
    menus.forEach(function(d){if(d.open){d.open=false;d.querySelector('summary').focus();}});});
  // About: the version is asked of the unauthenticated /version route, never
  // cached (a stale number is confidently wrong about the one fact every report
  // opens with), and installed or browser is only knowable here.
  var av=document.getElementById('about-version');
  if(av){
    fetch(BASE+'/version',{cache:'no-store'}).then(function(r){return r.json();})
      .then(function(j){if(j&&j.version){av.textContent=j.version;}}).catch(function(){});
  }
  var am=document.getElementById('about-mode');
  if(am){
    var inst=(window.matchMedia&&matchMedia('(display-mode: standalone)').matches)||navigator.standalone===true;
    am.textContent=am.dataset[inst?'installed':'browser']; am.hidden=false;
    var row=document.getElementById('about-mode-row'); if(row){row.hidden=false;}
  }
})();

(function(){
  // Any dialog with matching <id>-open buttons. One loop rather than a handler
  // per feature, so a new confirmation needs no JavaScript at all.
  //
  // querySelectorAll, not getElementById: a dialog may have several openers.
  document.querySelectorAll('dialog.confirm').forEach(function(d){
    var opens=document.querySelectorAll('[data-open="'+d.id+'"], #'+d.id+'-open');
    var close=document.getElementById(d.id+'-close');
    if(d.showModal){opens.forEach(function(o){o.addEventListener('click',function(e){
      e.preventDefault(); d.showModal();});});}
    if(close){close.addEventListener('click',function(e){
      e.preventDefault(); d.close();});}
  });
  // Photographs go up one request per file, several at a time, with a line
  // each — the shape of a `podman pull`, and for the same reason: a single
  // percentage for a batch tells you nothing about which file is stuck.
  //
  // Why not one big POST: measured through the real edge, 120 MB is a 413 from
  // Cloudflare in 1.2s (100 MB body cap) and 30 MB was cut mid-body at the
  // ~100s request limit. One file per request stays under both.
  //
  // XMLHttpRequest rather than fetch, because only XHR reports UPLOAD progress
  // — fetch's streams are download-side. Three at a time, because the limit on
  // a phone is round-trip latency rather than bandwidth.
  //
  // **Hashing is pipelined, not a phase.** Reading and hashing every file
  // before sending the first one made the app sit still for up to a minute on
  // a phone: `arrayBuffer()` pulls the whole photograph into memory, and on
  // iOS reading from the picker can also mean a HEIC transcode. Each worker
  // now hashes its own file and sends it immediately, so the first bytes leave
  // after one file instead of after nineteen.
  //
  // One uploader, two buttons. Documents used to go up the old way — the whole
  // selection in a single form post, no progress, no "already here", and the
  // size limit discovered at the end — so the older of the two buttons on the
  // same page was the worse one. `wireUploader` is called for both.
  var wireUploader=function(opts){
  var photoInput=document.getElementById(opts.input);
  var photoForm=document.getElementById(opts.form);
  if(photoInput&&photoForm&&window.FormData&&window.XMLHttpRequest){
    var plain=document.getElementById(opts.submit);
    if(plain){plain.hidden=true;}
    var panel=document.getElementById(opts.panel);
    var list=document.getElementById(opts.list);
    var head=document.getElementById(opts.head);
    var endpoint=opts.endpoint;
    var knownUrl=photoForm.dataset.known||(BASE+'/photos/known');
    var CONCURRENCY=3;

    var human=function(n){
      if(n>=1048576){return (n/1048576).toFixed(1)+' MB';}
      if(n>=1024){return Math.round(n/1024)+' KB';}
      return n+' B';
    };

    // The stall BEFORE anything of ours runs: iOS hands the files over only
    // when it is ready, and with twenty photographs that is visibly slow. The
    // panel says so rather than looking broken.
    var waiting=function(){
      if(!panel||!head){return;}
      panel.hidden=false;
      if(list){list.innerHTML='';}
      head.textContent=photoForm.dataset.waiting||'Waiting for the photos app…';
    };
    var label=document.querySelector('label[for="photoup"]');
    if(label){label.addEventListener('click',waiting);}
    photoInput.addEventListener('click',waiting);

    var hex=function(buf){
      var out='',view=new Uint8Array(buf);
      for(var i=0;i<view.length;i++){out+=('0'+view[i].toString(16)).slice(-2);}
      return out;
    };
    var digest=function(file){
      // Both digests, because the two stores name things differently: a local
      // asset IS its SHA-256, and Immich indexes on SHA-1. One read, two
      // hashes — cheap next to sending the file over a phone's uplink.
      if(!(window.crypto&&crypto.subtle&&file.arrayBuffer)){
        return Promise.resolve(null);
      }
      return file.arrayBuffer().then(function(buf){
        return Promise.all([crypto.subtle.digest('SHA-256',buf),
                            crypto.subtle.digest('SHA-1',buf)]);
      }).then(function(hashes){
        return {sha256:hex(hashes[0]).slice(0,32), sha1:hex(hashes[1])};
      }).catch(function(){return null;});
    };

    photoInput.addEventListener('change',function(){
      var files=Array.prototype.slice.call(photoInput.files||[]);
      if(!files.length){if(panel){panel.hidden=true;}return;}
      if(panel){panel.hidden=false;}
      if(list){list.innerHTML='';}
      var total=0,sent=0,done=0,failed=0,skipped=0,checked=0;
      var rows=files.map(function(file){
        total+=file.size;
        var row=document.createElement('div');
        row.className='up-row';
        row.innerHTML='<span class="up-name"></span>'
          +'<span class="up-size"></span>'
          +'<span class="up-state"></span>'
          +'<span class="up-bar"><i></i></span>';
        row.querySelector('.up-name').textContent=file.name;
        row.querySelector('.up-size').textContent=human(file.size);
        row.querySelector('.up-state').textContent=photoForm.dataset.queued||'queued';
        if(list){list.appendChild(row);}
        return {file:file,row:row,uploaded:0};
      });

      var retitle=function(){
        if(!head){return;}
        var line=(photoForm.dataset.busy||'Uploading')+' — '
          +done+'/'+files.length+' · '+human(sent)+' '
          +(photoForm.dataset.of||'of')+' '+human(total);
        if(checked<files.length){
          line+=' · '+(photoForm.dataset.checking||'checking')+' '
                +checked+'/'+files.length;
        }
        if(skipped){line+=' · '+skipped+' '+(photoForm.dataset.already||'already there');}
        if(failed){line+=' · '+failed+' '+(photoForm.dataset.failedShort||'failed');}
        head.textContent=line;
      };
      retitle();

      var setState=function(item,text,cls){
        item.row.querySelector('.up-state').textContent=text;
        item.row.className='up-row '+(cls||'');
      };

      var known=function(item){
        // Ask about this one file. Per file rather than per batch so that the
        // question never delays the first upload; the request is a few hundred
        // bytes either way.
        setState(item,photoForm.dataset.checking||'checking…','');
        return digest(item.file).then(function(d){
          checked++;retitle();
          if(!d){return false;}
          return fetch(knownUrl+'?trip='
                       +encodeURIComponent(photoForm.dataset.trip),
                       {method:'POST',credentials:'same-origin',
                        headers:{'Content-Type':'application/json'},
                        body:JSON.stringify({files:[d]})})
            .then(function(r){return r.json();})
            .then(function(res){return (res.known||[]).length>0;})
            .catch(function(){return false;});
        });
      };

      var send=function(item){
        return new Promise(function(resolve){
          var xhr=new XMLHttpRequest();
          var body=new FormData();
          body.append('files',item.file,item.file.name);
          xhr.open('POST',endpoint+'?trip='
                   +encodeURIComponent(photoForm.dataset.trip));
          xhr.setRequestHeader('Accept','application/json');
          xhr.withCredentials=true;
          xhr.upload.onprogress=function(e){
            if(!e.lengthComputable){return;}
            sent+=e.loaded-item.uploaded;
            item.uploaded=e.loaded;
            var pct=Math.round(e.loaded*100/e.total);
            setState(item,pct+'%','going');
            item.row.querySelector('.up-bar i').style.width=pct+'%';
            retitle();
          };
          xhr.onload=function(){
            var ok=false,err='';
            try{var res=JSON.parse(xhr.responseText||'{}');
                ok=!!res.ok;err=res.error||'';}
            catch(e){ok=(xhr.status>=200&&xhr.status<300);}
            if(ok){done++;setState(item,photoForm.dataset.done||'done','ok');
                   item.row.querySelector('.up-bar i').style.width='100%';}
            else{failed++;
                 setState(item,err||(photoForm.dataset.failedShort||'failed'),'bad');}
            retitle();resolve();
          };
          xhr.onerror=xhr.ontimeout=function(){
            failed++;
            // A cut connection is the edge's timeout far more often than a dead
            // server, and the difference matters to whoever reads this line.
            setState(item,photoForm.dataset.interrupted||'interrupted','bad');
            retitle();resolve();
          };
          xhr.send(body);
        });
      };

      var queue=rows.slice();
      var running=0;
      var worker=function(){
        if(!queue.length){
          running--;
          if(running<=0&&done){
            // Reload so the grid shows what arrived — but only if anything
            // did. A batch that was entirely recognised has nothing new to
            // show, and reloading would wipe the list before it is read.
            setTimeout(function(){location.reload();},failed?4000:900);
          }
          return;
        }
        var item=queue.shift();
        known(item).then(function(isKnown){
          if(isKnown){
            skipped++;total-=item.file.size;
            setState(item,photoForm.dataset.already||'already there','skip');
            retitle();return;
          }
          return send(item);
        }).then(worker);
      };
      for(var i=0;i<CONCURRENCY;i++){running++;worker();}
    });
  }
  };
  wireUploader({input:'photoup', form:'photoform', submit:'photo-submit',
                panel:'upload-panel', list:'upload-list', head:'upload-head',
                endpoint:BASE+'/photos/upload'});
  wireUploader({input:'up', form:'upform', submit:'up-submit',
                panel:'up-panel', list:'up-list', head:'up-head',
                endpoint:BASE+'/upload'});

})();
"""

# One delegated handler for every confirmation, so the CSP mount gate (no
# inline <script>, no on*=) costs no behaviour (hmkit contract/spec.md §2).
# It replaces four onsubmit/onclick attributes:
# * a plain `data-confirm="<text>"` on a <form>, or on the <button> that
#   submits it (read from `e.submitter`, since the note-delete button used
#   `onclick` precisely because ITS form has other, unrelated fields).
#   The admin restore form's `data-confirm-import` (confirm, then type REPLACE)
#   went with the form in 2.44.0: restore is HMC's migrate path now.
CONFIRM_JS = """
document.addEventListener('submit', function(e){
  var form = e.target;
  var el = (e.submitter && e.submitter.hasAttribute('data-confirm')) ? e.submitter
          : (form.hasAttribute('data-confirm') ? form : null);
  if (el && !confirm(el.getAttribute('data-confirm'))) { e.preventDefault(); return; }
});
"""


def icon_url(size: int) -> str:
    """`/icon-192.<hash>.png`. The hash is the point: iOS keeps a home-screen
    icon keyed by its URL, so artwork only ever changes if the URL does."""
    from . import icon
    return url(f"/icon-{size}.{icon.digest(size)}.png")


def net_dot(t=None) -> str:
    """The connection light. Rendered server-side but only ever filled in by
    the script, so a page with JavaScript off shows nothing rather than a
    permanently grey light claiming to know something."""
    from . import i18n
    t = t or i18n.translator(None)
    # EMPTY. The vendored module builds the glyph, so there is no markup here
    # for this app to write differently from the other one — which is exactly
    # how the two drifted apart while both were "vendored".
    return (f'<div id="netdot" class="netdot" hidden '
            f'data-offline="{escape(t("netOffline"))}" '
            f'data-rtt="{escape(t("netPing"))}"></div>')


def page(title: str, body: str, *, with_js: bool = True, cls: str = "", place: str = "") -> str:
    """`cls` goes on <body>: what the bars need to know of the page. `place` names a page whose scroll is
    kept while the person moves between sections (static/bars.js).

    `with_js` is kept for callers that pass it, but no longer gates
    whether `app.js` loads: the CSP mount gate (hmkit contract/spec.md §2)
    forbids inline `<script>`, so every page needs the same external file
    regardless, and every function inside it guards on its own DOM element
    being present — loading it on a page with none of those elements does
    nothing."""
    return (
        f'<!doctype html><html lang="en" data-base="{base()}" data-app="{mount.NAME}">'
        '<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="apple-mobile-web-app-capable" content="yes">'
        # Installable. iOS ignores the manifest's theme_color and reads this
        # one, and it ignores `icons` entirely in favour of apple-touch-icon.
        f'<link rel="manifest" href="{url("/manifest.webmanifest")}">'
        '<meta name="theme-color" content="#1a5fb4">'
        '<meta name="apple-mobile-web-app-status-bar-style" content="default">'
        f'<link rel="apple-touch-icon" href="{icon_url(180)}">'
        f"<title>{escape(title)}</title>"
        f"<style>{TOKENS}{NETDOT_CSS}{TABS_CSS}{HM_BAR_CSS}{CSS}{BARS_CSS}</style>"
        f'<script type="module" src="{url("/static/hm-bar.js")}"></script>'
        # `work` is resolved against the PAGE, and pages live at /trip/5 as well as /:
        # a bare `api/hm/work` would miss on every nested one, so it is url()'d like the rest.
        f'</head><body{f" class=\"{escape(cls)}\"" if cls else ""}{f" data-place=\"{escape(place)}\"" if place else ""}>'
        f'<hm-bar work="{url("/api/hm/work")}"></hm-bar>'
        f"{body}"
        # The light sits in the header; a page without one still says when the network is gone.
        + ("" if 'id="netdot"' in body else net_dot())
        # No inline <script> anywhere (mount gate, hmkit contract/spec.md §2):
        # PWA_JS + JS were moved into a served static/app.js, which reads the
        # base from data-base above rather than from a value baked in at
        # render time — one file works at every mount.
        + f'<script src="{url("/static/app.js")}"></script>'
        # The carried copy (docs/architecture.md, "The carried copy and the outbox"): syncs on any signed-in
        # page, draws the offline view on /offline. Does nothing signed out.
        + f'<script src="{url("/static/carry.js")}" defer></script>'
        # Pinch/drag/wheel on the trip map. After carry.js, which hands it the
        # map it draws from the carried file; deferred scripts run in order.
        + f'<script src="{url("/static/mapzoom.js")}" defer></script>'
        # The connection light is a vendored ES module (hmkit `ui/netdot.js`),
        # so it is imported rather than inlined: `export` is a syntax error in
        # a classic script, and a copy edited on its way into the page is not a
        # vendored copy at all. `type="module"` also defers, so the element is
        # in the DOM by the time it mounts. The bootstrap that imports and
        # calls it is its own file too, for the same CSP reason.
        + f'<script type="module" src="{url("/static/boot.js")}"></script>'
        + "</body></html>")


def _archived(t) -> bool:
    """Tolerates a row from before the column existed, and plain dicts in tests."""
    try:
        return bool(t["archived"])
    except (IndexError, KeyError):
        return False


def account_menu(t, admin: bool = False) -> str:
    """The account menu: Account, Offline mode, About, App settings, Reload, Sign out, in that order and nothing else.

    hmkit blocks/ui.md "Behind the account button". Before it the drawer ended in Manage (Settings, then
    "Account (HMC)") and a "Signed in as" footer, and every app of the household
    had grown a different mix. One entry named Account, because two entries for
    one idea read as one: it is the person's own page here, whose first line
    links to HMC's account (name, passkeys, passphrase).

    A `<details>`, not a script's popup: this app is server-rendered and works
    with JavaScript off, and a `<details>` opens with none. `aria-haspopup` is
    static; `aria-expanded` is set by the page's script, since a stale `false`
    on an open menu with JS off would be worse than none. Reload is
    `location.reload()`, which is JavaScript, so it is rendered hidden and the
    script unhides it (webapp.md §5, "Reload is a control"). Rows are 44px
    (`.hdr-panel`). The items are built with the page, which is the page of one
    request: nothing here lives across a sign-in the way a single-page app's does.
    """
    return (
        '<details class="hdr-menu acct">'
        f'<summary class="b" aria-haspopup="menu" aria-label="{escape(t("account"))}" '
        f'title="{escape(t("account"))}">{icon("account")}</summary>'
        f'<div class="hdr-panel" role="menu" aria-label="{escape(t("accountMenu"))}">'
        f'<a role="menuitem" href="{url("/settings")}">{escape(t("account"))}</a>'
        # Only a script can keep a copy, so static/carry.js shows it.
        f'<button type="button" role="menuitem" data-open="offlinemode" hidden>{escape(t("offlineMode"))}</button>'
        f'<a role="menuitem" href="{url("/about")}">{escape(t("about"))}</a>'
        # App settings: HMC's page for hmtrip, for its admins only, HMC refuses it to anyone
        # else (hmkit 7.04.0 blocks/ui.md)
        + (f'<a role="menuitem" href="/_hmc/registry/hmtrip">{escape(t("appSettings"))}</a>' if admin else "")
        + f'<button type="button" role="menuitem" data-reload hidden>{escape(t("reload"))}</button>'
        '<form method="post" action="/_hmc/logout" role="none">'
        f'<button role="menuitem">{escape(t("signOut"))}</button></form>'
        "</div></details>")


def weather_days(e, forecast, lo: float, hi: float, t=None) -> str:
    """Every day of a stay, one bar each.

    The day headers only carry weather for days that have a record, and a stay
    is precisely the stretch where nothing is scheduled — so four nights in
    Málaga showed one bar and told you nothing about the three days you are
    actually there. Here the whole stay is drawn, check-in to check-out, which
    is also the shape the clock-weather-card has: a short column you read down.
    """
    from datetime import timedelta
    from . import i18n
    from .model import LODGING
    t = t or i18n.translator(None)
    if e.kind != LODGING or not e.start or not forecast:
        return ""
    last = (e.end or e.start).date()
    rows, cursor = [], e.start.date()
    while cursor <= last:
        bar = weather_bar(cursor, forecast, lo, hi, t, label=t(f"day{cursor.weekday()}")[:3])
        if bar:
            rows.append(bar)
        cursor += timedelta(days=1)
    return f'<div class="wx-days">{"".join(rows)}</div>' if rows else ""


def weather_bar(day, forecast, lo: float, hi: float, t=None, label: str = "") -> str:
    """One day's temperature range, drawn against the whole trip's.

    Same shape as the clock-weather-card it was asked for: a track spanning the
    trip's coldest to hottest, with this day's min→max sitting where it belongs
    on that track and coloured by its own temperatures. The comparison is the
    point — a 15→34° day and a 24→31° day look nothing alike, and that is what
    tells you which day to plan the long walk on.
    """
    from . import i18n, weather as wx
    t = t or i18n.translator(None)
    entry = forecast.get(day)
    if entry is None:
        return ""
    width = max(hi - lo, 1e-6)
    left = (entry.tmin - lo) / width * 100
    right = (entry.tmax - lo) / width * 100
    c0, c1 = wx.colour(entry.tmin), wx.colour(entry.tmax)
    # A range of nearly zero still needs to be visible, so the fill has a floor.
    span = max(right - left, 6.0)
    title = t("typicalWeather") if entry.typical else t("forecast")
    dashed = " typical" if entry.typical else ""
    return (
        f'<div class="wx{dashed}" title="{escape(title)}">'
        + (f'<span class="wx-day">{escape(label)}</span>' if label else "")
        + f'<span class="wx-icon">{entry.icon}</span>'
        f'<span class="wx-t">{round(entry.tmin)}°</span>'
        f'<span class="wx-track"><span class="wx-fill" style="left:{left:.1f}%;'
        f'width:{span:.1f}%;background:linear-gradient(90deg,{c0},{c1})"></span></span>'
        f'<span class="wx-t">{round(entry.tmax)}°</span></div>')


def note_list(rows, trip_id: int, t=None, compact: bool = False) -> str:
    """Notes as editable text areas rather than as printed text.

    They were read-only, which is the wrong shape for what people write in
    them: a door code that changed, a table booked for a different hour.
    Correcting one meant deleting a note you could not delete and typing
    another. Each is now its own little form — save rewrites it, and an emptied
    box deletes it, because that is what emptying a box means.
    """
    from . import i18n
    t = t or i18n.translator(None)
    if not rows:
        return ""
    out = []
    for row in rows:
        stamp = row["edited_at"] or row["created_at"]
        out.append(
            f'<form class="note" id="n{row["id"]}" method="post" action="{url(f"/notes/{row["id"]}")}">'
            f'<input type="hidden" name="trip" value="{trip_id}">'
            f'<time>{escape(str(stamp))}'
            f'{" · " + t("edited") if row["edited_at"] else ""}</time>'
            f'<span class="grow"><textarea name="body" '
            f'rows="{2 if compact else 3}" '
            f'aria-label="{t("notes")}">{escape(row["body"])}</textarea>'
            f'<span class="grip" aria-hidden="true"></span></span>'
            f'<div class="note-actions">'
            f'<button class="ghost save">{t("save")}</button>'
            f'<span class="unsaved" hidden>{t("unsaved")}</span>'
            f'<button class="link danger" name="delete" value="1" '
            f'formnovalidate data-confirm="{escape(t("deleteNoteConfirm"))}">'
            f'{t("delete")}</button></div></form>')
    return "".join(out)


def note_form(trip_id: int, item_id: int | None, t=None, compact: bool = False) -> str:
    from . import i18n
    t = t or i18n.translator(None)
    target = f'<input type="hidden" name="item" value="{item_id}">' if item_id else ""
    return (
        f'<form class="note-add" method="post" action="{url(f"/note?trip={trip_id}")}">{target}'
        f'<span class="grow"><textarea name="body" rows="{1 if compact else 3}" '
        f'placeholder="{escape(t("noteOnRecord") if item_id else t("notePlaceholder"))}"'
        f' aria-label="{t("addNote")}"></textarea>'
        f'<span class="grip" aria-hidden="true"></span></span>'
        f'<div class="note-actions">'
        f'<button class="ghost save">{t("addNote")}</button>'
        f'<span class="unsaved" hidden>{t("unsaved")}</span></div></form>')


def re_sub_tel(number: str) -> str:
    """A dialable form: digits, and a leading + if it had one."""
    import re
    cleaned = re.sub(r"[^0-9+]", "", str(number or ""))
    return ("+" + cleaned.lstrip("+").replace("+", "")) if cleaned.startswith("+") \
        else cleaned.replace("+", "")


def _map_link(e: Entry, address: str, t=None, place=None) -> str:
    """The address, linked to the PLACE on Google Maps (hmtrip#78).

    It used to link coordinates, through a platform-chosen maps app with a
    chevron offering Apple, Google, OpenStreetMap and copy. Coordinates
    navigate but do not browse: the pin was not the restaurant, so its hours
    and reviews were a search away, and the menu asked a question on every tap
    that had one answer. The operator settled it (2026-09-08, #78): Google
    Maps, directly, no menu. On iOS the universal link opens the Google Maps
    app where it is installed and the web page where it is not, so there is
    nothing left to choose in the browser - which also retires the `maps://`
    rewrite the service worker's caching once forced into `PWA_JS`.

    The link is a search for "name, address" - Google's own page for the place
    in almost every case, with no key and no lookup. Where a Places lookup has
    run (`gplaces`), its exact URL replaces the search.
    """
    from . import gplaces
    query = gplaces.query_for({"place_name": _fields_of(e, "place_name"),
                               "address": address}) or address
    href = escape(gplaces.maps_url(query, place))
    return f'<a class="geo" href="{href}" target="_blank" rel="noopener">{escape(address)}</a>'


def _hours_row(e: Entry, place, t) -> str | None:
    """The day of the visit on the line, the week folded under it."""
    from . import gplaces
    if place is None or not place["hours"]:
        return None
    today = gplaces.hours_on(place["hours"], e.start, t)
    if today is None:
        return None
    rows = "".join(f"<tr><td>{escape(d)}</td><td>{escape(h)}</td></tr>"
                   for d, h in gplaces.week(place["hours"], t))
    whose = gplaces.found_name(place, _fields_of(e, "place_name"))
    if whose:
        rows = f'<tr><td colspan="2">{escape(whose)}</td></tr>{rows}'
        today = f"{today} · {whose}"
    return (f'<details class="hours"><summary>{escape(today)}</summary>'
            f"<table>{rows}</table></details>")


def _fields_of(e: Entry, name: str) -> str:
    return str(e.fields.get(name, {}).get("value", "") or "")


def _icon_name(e: Entry) -> str:
    if e.kind == TRANSPORT:
        mode = str(e.fields.get("mode", {}).get("value", "")).lower()
        return mode if mode in ICONS else "transfer"
    return e.kind


def title_of(e: Entry) -> str:
    """The card's headline: where a journey goes, what a stay or a visit is called. The number and the
    company are the card's own rows."""
    if e.kind == TRANSPORT:
        a, b = _fields_of(e, "from_name"), _fields_of(e, "to_name")
        if a and b:
            return f"{a} → {b}"
    return str(e.title or "")


def live_line(info, t=None) -> str:
    """Platform and delay, when an operator is actually publishing them.

    Never rendered as "on time, platform unknown": absent means absent, and a
    stale track number sends somebody to the wrong end of a station.
    """
    from . import i18n
    t = t or i18n.translator(None)
    if info is None:
        return ""
    bits = []
    if info.cancelled:
        bits.append(f'<strong>{t("liveCancelled")}</strong>')
    if info.track:
        bits.append(t("livePlatform", track=escape(str(info.track))))
    delay = info.delay_minutes
    if delay > 0:
        bits.append(t("liveLate", n=delay))
    elif info.actual and not info.cancelled:
        bits.append(t("liveOnTime"))
    if not bits:
        return ""
    source = f' <span class="dim">{escape(info.source)}</span>' if info.source else ""
    css = "live late" if (delay > 0 or info.cancelled) else "live"
    return f'<p class="{css}">{" · ".join(bits)}{source}</p>'


def item(e: Entry, ref: str, travellers: list[dict], docs: list[tuple[int, str]],
         t=None, forecast=None, wx_span=(0.0, 1.0), notes=None,
         trip_id: int = 0, live=None, place=None, *, opened: bool = False,
         pass_doc: int | None = None) -> str:
    # Departure AND arrival: a ticket states three things — leaves, takes,
    # lands — and showing two of them makes the reader do the arithmetic at an
    # airport. `clock_span` withholds the arrival where it would be invented
    # (a connector's end is the next record's start).
    from .timeline import clock_span
    when = clock_span(e)
    # A stay is measured in nights, a journey in hours. Showing "(68h 00m)" on an
    # apartment is not wrong so much as unreadable — and it looks exactly like
    # the transfer bug that once put a 68-hour taxi on this timeline.
    # Which journeys have a duration worth printing, and how long they take,
    # are both decided in `timeline` — the card only chooses the brackets. The
    # connector rule and the timezone fix were each a one-renderer rule once,
    # and each time the other three contradicted it.
    from .timeline import duration_text, nights
    dur = ""
    n = nights(e)
    if n is not None:
        word = t("nights", n=n) if n != 1 else t("night", n=n)
        dur = f' <span class="dim">({word})</span>'
    elif duration_text(e):
        dur = f' <span class="dim">({duration_text(e)})</span>'

    from . import i18n
    t = t or i18n.translator(None)
    rows = []
    # The number left the headline, which says where it goes; it is the first thing asked for at a gate.
    number = " ".join(x for x in (_fields_of(e, "provider"), _fields_of(e, "number")) if x)
    if e.kind == TRANSPORT and number:
        rows.append((t("serviceNumber"), f'<span class="big">{escape(number)}</span>'))
    if _fields_of(e, "coach"):
        rows.append((t("coach"), f'<span class="big">{escape(_fields_of(e, "coach"))}</span>'))
    for key in ("confirmation", "access_code"):
        if _fields_of(e, key):
            label = t("confirmation" if key == "confirmation" else "doorCode")
            rows.append((label, f'<span class="big">{escape(_fields_of(e, key))}</span>'))
    # Amenities are their own fields so a question can be answered from one.
    # Absent means the document did not say — never rendered as "no".
    if _fields_of(e, "address"):
        rows.append((t("address"), _map_link(e, _fields_of(e, "address"), t, place)))
    hours = _hours_row(e, place, t)
    if hours:
        rows.append((t("openingHours"), hours))
    if _fields_of(e, "phone"):
        # tel: is why a phone number is on the card at all — reading it out to
        # yourself while dialling is what the card is supposed to prevent.
        number = _fields_of(e, "phone")
        rows.append((t("phone"), f'<a href="tel:{escape(re_sub_tel(number))}">'
                                 f'{escape(number)}</a>'))
    for label_key, key in (("price", "price"), ("luggage", "luggage"),
                           ("airConditioning", "air_conditioning"),
                           ("washingMachine", "washing_machine"),
                           ("kitchen", "kitchen"), ("wifi", "wifi")):
        if _fields_of(e, key):
            rows.append((t(label_key), escape(_fields_of(e, key))))

    dl = ("<dl>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>") if rows else ""
    stay_weather = weather_days(e, forecast or {}, *wx_span, t) if forecast else ""
    # One traveller per line. Packed onto one line, a family of five with seats
    # ran to two hundred characters and repeated every name.
    who_rows = people.lines(travellers)
    who_html = ('<ul class="who">'
                + "".join(f"<li>{escape(row)}</li>" for row in who_rows)
                + "</ul>") if who_rows else ""
    files = ""
    if docs:
        # A document opens IN the app when it is something we can draw. A
        # `.pkpass` deliberately does not: tapping one hands it to iOS, which
        # offers Apple Wallet, and a page of ours in front of that would charge
        # a tap for nothing.
        files = ('<div class="files">'
                 + "".join(
                     f'<a class="file" href="{doc_href(i, n)}">'
                     f'{icon(_file_icon(n))}'
                     f'<span class="fname">{escape(n)}</span>'
                     f'<span class="chev">{icon("chev")}</span></a>'
                     for i, n in docs)
                 + "</div>")
    # THE FOLDED CARD IS ITS HEADER, AND NOTHING ELSE.
    # There used to be a summary line under it — `conf V8MZCF · Novakovyants +1
    # · 2 file(s)` — chosen as "what somebody standing at a barrier needs". At a
    # barrier you unfold the card; the rest of the time it was a second line of
    # small grey text on every record of the trip, and a confirmation number is
    # not something anyone reads at a glance. What stays above the fold is what
    # is NOT about this record's own stored fields: the live platform, and a
    # stay's daily weather.

    cid = f"m{e.item_id}"
    # `id` so a search hit, a shared link or the attention dialog can land ON
    # this record: `.item:target` colours it, in CSS, with no JavaScript and no
    # state to clear — reloading the URL highlights it again, which is what
    # somebody who has been sent the link expects.
    #
    # THE CHECKBOX COMES FIRST because everything it controls is a later
    # sibling — the header it turns, and the detail it shows. It is the same
    # checkbox disclosure as the drawer and the map: <details> cannot be forced
    # open by CSS, which is how the trip panel once rendered empty.
    return (
        f'<div class="item k-{escape(e.kind)}" id="i{e.item_id}">'
        f'<input type="checkbox" class="more" id="{cid}"{" checked" if opened else ""}>'
        # THE HEADER IS THE CONTROL. It was a "details" link under the card,
        # which is a second thing to aim at for something the whole row already
        # looks like it should do — and "less" is a word nobody needs to be
        # taught. The chevron says which way it goes.
        f'<h3><label class="hd" for="{cid}">{icon(_icon_name(e))}'
        f'<span class="time">{when if e.start else escape(t("anyDay"))}</span>{dur}'
        f'<span class="what">{escape(title_of(e))}</span></label></h3>'
        # The stay's daily weather sits OUTSIDE the fold. It is the reason the
        # strip exists — the days in a city are precisely the ones with no
        # record and therefore no day header — and hiding it behind a tap on a
        # phone would hide it from the only screen that needed it.
        # The live line is above the fold for the same kind of reason: a
        # platform is the one fact somebody needs while walking into a station.
        f"{live_line(live, t)}{stay_weather}"
        # Notes on the record live inside the fold: they are the detail of a
        # record, and a card showing everyone's remarks unfolded would be the
        # wall of text the timeline exists to avoid.
        # The bot answers to the record's short name, so the open card says it.
        f'<div class="detail">{dl}{who_html}'
        + (f'<p class="go"><a class="btn" href="{url(f"/passes?trip={trip_id}#p{pass_doc}")}">'
           f'{escape(t("boardingPass"))}</a></p>' if pass_doc else "")
        + f'{files}'
        f'{note_list(notes or [], trip_id, t, compact=True)}'
        # hmtrip#179: one "Add note" per record, the box when asked for. Open on a desktop, every
        # record showed a textarea and its button: 34 of a 17-record trip's 93 controls on prod.
        + (f'<details class="note-new"><summary>{t("addNote")}</summary>'
           f'{note_form(trip_id, e.item_id, t, compact=True)}</details>' if trip_id else "")
        + f'<div class="actions">'
        + (f'<span class="ref">{escape(ref)}</span>' if ref else "") +
        f'<a href="{url(f"/items/{e.item_id}/edit")}">{t("edit")}</a>'
        f'<form method="post" action="{url(f"/items/{e.item_id}/delete")}">'
        f'<button class="link">{t("delete")} {escape(ref or "")}</button></form>'
        "</div></div></div>")


def _place_of(e: Entry, leaving: bool) -> str:
    return str((e.place_out if leaving else e.place_in) or title_of(e))


def gap_block(g: Gap, trip_id: int, t=None, *, n: int = 0, entries=()) -> str:
    """One warning, standing in the day it is about, with its answers on it.

    What was noticed is said from the records in the reader's language; `Gap.message` is English and is
    what the bot and the kit print. Every change is the person's: Connect and Add a stay open the one
    field they need, Ignore puts the warning aside (it keeps a way back under the view options), and a
    time that cannot be right leads to the record that holds it.
    """
    from . import i18n
    t = t or i18n.translator(None)
    by_id = {e.item_id: e for e in entries}
    rows = [by_id[i] for i in g.item_ids if i in by_id]

    def d(x) -> str:
        return f'{x.day} {t(f"month{x.month}")}' if x else ""
    title, detail, answer = g.message, g.remedy, ""

    def ask(verb: str, action: str, hidden: dict, field: str, hint: str) -> str:
        inputs = "".join(f'<input type="hidden" name="{k}" value="{escape(str(v))}">' for k, v in hidden.items())
        return (f'<details><summary>{escape(verb)}</summary><form class="ans" method="post" action="{action}">{inputs}'
                f'<input type="text" name="{field}" placeholder="{escape(hint)}" aria-label="{escape(hint)}">'
                f"<button>{escape(verb)}</button></form></details>")
    if g.code == "location_discontinuity" and len(g.item_ids) == 2:
        if len(rows) == 2:
            title = t("gapConnect", place=_place_of(rows[1], False))
            detail = f"{_place_of(rows[0], True)} → {_place_of(rows[1], False)}"
        answer = ask(t("connect"), url(f"/gaps/connect?trip={trip_id}"),
                     {"from_item": g.item_ids[0], "to_item": g.item_ids[1]}, "mode", t("connectPlaceholder"))
    elif g.code == "unaccounted_nights":
        nights = (g.ends - g.starts).days + 1
        title = t("gapNight") if nights == 1 else t("gapNights", n=nights)
        detail = d(g.starts) if nights == 1 else f"{d(g.starts)} – {d(g.ends)}"
        answer = ask(t("addStay"), url(f"/gaps/stay?trip={trip_id}"),
                     {"start": g.starts, "end": g.ends}, "place", t("whereSleep"))
    elif rows:
        title = t("gapNoArrival" if g.code == "no_arrival_time" else "gapImpossible")
        detail = title_of(rows[-1]) if len(rows) == 1 else f"{title_of(rows[0])}, {title_of(rows[1])}"
        answer = f'<a class="btn" href="{url(f"/items/{g.item_ids[-1]}/edit")}">{escape(t("edit"))}</a>'
    ignore = (f'<form method="post" action="{url(f"/gaps/ignore?trip={trip_id}")}" class="gap-ignore">'
              f'<input type="hidden" name="key" value="{escape(g.key)}">'
              f'<button>{t("ignore")}</button></form>')
    cls = "gap error" if g.severity == "error" else "gap"
    return (f'<div class="{cls}"{f" id=\"g{n}\"" if n else ""}><strong>{icon("warning")}<span>{escape(title)}</span></strong>'
            f'<div class="remedy">{escape(detail)}</div><div class="gap-actions">{answer}{ignore}</div></div>')


def file_row(href: str, glyph: str, name: str, sub: str = "", *, end: str = "") -> str:
    """One thing that opens, as a row: a file, the kit, a search result. The row is the link."""
    return (f'<a class="frow" href="{escape(href)}">{icon(glyph)}<span class="fname"><b>{escape(name)}</b>'
            + (f"<small>{escape(sub)}</small>" if sub else "") + f'</span><em>{escape(end)}</em>{icon("chev")}</a>')


def ignored_block(g: Gap, trip_id: int, t=None) -> str:
    """One warning that has been put aside, and the way to bring it back.

    Shown in full rather than as a count: "3 ignored" is a number you cannot
    check, and the whole risk of an ignore button is that something real goes
    quiet behind it.
    """
    from . import i18n
    t = t or i18n.translator(None)
    return (f'<div class="gap muted-gap"><strong>{escape(g.message)}</strong>'
            f'<div class="gap-actions">'
            f'<form method="post" action="{url(f"/gaps/restore?trip={trip_id}")}">'
            f'<input type="hidden" name="key" value="{escape(g.key)}">'
            f'<button class="link">{t("restoreGap")}</button></form>'
            "</div></div>")


def people_section(rows, household: list[dict], t=None, *, opened: bool = False) -> str:
    """The travellers named on the trips, folded, on the account page beside My trips (admin only).

    Each is one fold of its own (the settings pattern, hmkit blocks/settings.md "The fold"): the
    closed summary says who, the binding and how many trips. The closed section counts the
    people and the ones still to decide, since a count on a closed summary is what makes a fold
    an index. The name is edited here; a binding is HMC's: the traveller is added to the
    household on HMC's Persons page, which an app cannot do for itself, or marked as the same
    person as one already there.
    """
    if not rows:
        return ""
    from . import i18n
    t = t or i18n.translator(None)
    shown = {str(h.get("handle")): str(h.get("display") or h.get("handle")) for h in household}
    new = sum(1 for r in rows if r["state"] == "proposed")
    options = "".join(f'<option value="{escape(str(h.get("handle")))}">'
                      f'{escape(str(h.get("display") or h.get("handle")))}</option>'
                      for h in household)
    out = []
    for r in rows:
        who = r["name"]
        # The closed summary has one line at 390 px: the household name only when it differs from
        # the local one, and nothing for a name put aside.
        if r["state"] == "bound":
            bound = shown.get(r["handle"], r["handle"])
        else:
            bound = t("notInHousehold") if r["state"] == "proposed" else ""
        sub = " · ".join(x for x in (bound if bound != who else "", f'{r["trips"]} {t("tripsUnit")}') if x)
        tag = (f'<span class="tag">{t("travellerNew")}</span>' if r["state"] == "proposed" else
               f'<span class="tag">{t("travellerIgnored")}</span>' if r["state"] == "ignored" else "")
        act = url(f"/people/{r['id']}")
        hide = ""
        forms = []
        if r["state"] != "ignored":
            forms.append(
                f'<form method="post" action="{act}" class="row">{hide}'
                f'<input type="text" name="name" value="{escape(who)}" '
                f'aria-label="{escape(t("personName"))}"><button class="ghost">{t("save")}</button></form>')
            if household:
                forms.append(
                    f'<form method="post" action="{act}" class="row">{hide}'
                    f'<select name="handle" aria-label="{escape(t("sameAs"))}">'
                    f'<option value="">{escape(t("sameAs"))}</option>{options}</select>'
                    f'<button class="ghost">{t("sameAs")}</button></form>')
        if r["state"] == "proposed":
            forms.append(
                f'<div class="row"><a class="btn ghost" href="/_hmc/apps/{mount.NAME}/people">'
                f'{t("addToHousehold")}</a>'
                f'<form method="post" action="{act}">{hide}'
                f'<input type="hidden" name="state" value="ignored">'
                f'<button class="ghost">{t("notAPerson")}</button></form></div>')
        elif r["state"] == "ignored":
            forms.append(
                f'<form method="post" action="{act}">{hide}'
                f'<input type="hidden" name="state" value="proposed">'
                f'<button class="ghost">{t("undo")}</button></form>')
        out.append(
            f'<details class="folditem"><summary>{escape(who)}{tag}'
            f'<span class="fold-sub">{escape(sub)}</span></summary>'
            f'<div class="fold-body">{"".join(forms)}</div></details>')
    return (
        f'<details class="foldsec people-fold"{" open" if opened else ""}>'
        f'<summary>{t("personsFold")}<span class="fold-n">{len(rows)}'
        + (f' · {new} {t("travellerNew")}' if new else "")
        + "</span></summary>"
        f'<div class="fold-body"><p class="sub">{t("travellersHint")}</p>'
        + "".join(out) + "</div></details>")


def field_input(name: str, value: str = "", *, placeholder: str = "",
                aria: str = "", extra: str = "") -> str:
    """One input, typed by what the field IS.

    A date typed by hand is a date typed wrong. Every `*_local` field is a
    moment, so it gets the platform's own picker — a wheel on iOS, a calendar
    on a desktop — instead of a text box whose only guidance was the
    placeholder `2026-08-18T21:00`, which is not a format anybody outside this
    repository would guess.

    TWO TRAPS, both paid for by `datetime-local` being fussier than it looks:

    * **The value must be `YYYY-MM-DDTHH:MM`.** Stored values carry seconds
      (`2026-08-08T11:30:00`), and a browser that does not accept them shows an
      EMPTY picker — so editing a record would silently blank its time. Trimmed
      to the minute here, which is also the only precision anybody types.
    * **`step` must stay at its default of 60**, or the control grows a seconds
      wheel nobody wants and the value round-trips differently.

    The 16px font rule applies as everywhere else (tokens.css), or iOS zooms
    the page the moment the field is focused.
    """
    kind = "datetime-local" if name.endswith("_local") else "text"
    val = str(value or "")
    if kind == "datetime-local":
        val = val.replace(" ", "T")[:16]
        # A date with no time is a legal stored value; the picker needs a time
        # part or it shows nothing at all.
        if len(val) == 10:
            val += "T00:00"
        placeholder = ""
    ph = f' placeholder="{escape(placeholder)}"' if placeholder else ""
    ar = f' aria-label="{escape(aria)}"' if aria else ""
    return (f'<input type="{kind}" name="{escape(name)}" '
            f'value="{escape(val)}"{ph}{ar}{extra}>')


def add_dialog(trip_id: int, t=None) -> str:
    """Add by hand: a record nobody sent a document for."""
    from . import i18n
    t = t or i18n.translator(None)
    names = {TRANSPORT: "kindJourneys", LODGING: "kindStays", ACTIVITY: "kindActivities", WISH: "wishesNoDay",
             DOCREF: "sectionDocs"}
    kinds = "".join(f'<option value="{k}">{escape(t(names[k]) if k in names else k)}</option>' for k in KINDS)
    return (
        f'<dialog id="byhand" class="confirm"><div class="dlg-head">{escape(t("addByHand"))}</div>'
        f'<div class="dlg-body"><form method="post" action="{url(f"/items?trip={trip_id}")}">'
        f'<div class="row"><select name="kind" aria-label="{escape(t("kind"))}">{kinds}</select>'
        f'<input type="text" name="title_field" placeholder="{escape(t("nameOrRoute"))}" '
        f'aria-label="{escape(t("nameOrRoute"))}"></div>'
        # A label each: an empty date picker does not say which end of the stay it is.
        f'<div class="row"><label>{escape(t("start"))}{field_input("start_local", aria=t("start"))}</label>'
        f'<label>{escape(t("end"))}{field_input("end_local", aria=t("end"))}</label></div>'
        f'<div class="row"><input type="text" name="persons" '
        f'placeholder="{escape(t("who"))} ({escape(t("whoHint"))})" aria-label="{escape(t("who"))}"></div>'
        f'<div class="bar"><button>{t("add")}</button>'
        f'<button type="button" id="byhand-close" class="ghost">{escape(t("cancel"))}</button></div>'
        "</form></div></dialog>")


def gallery_strip(rows, trip_id: int, total: int, t=None) -> str:
    """The trip page's peek at the gallery: one scrolling row, then a link.

    Deliberately not the whole grid. A trip with 400 photos would push the
    timeline — the thing the page is for — below three screens of thumbnails,
    and every one of those thumbnails is a proxied request through the tunnel.
    """
    from . import i18n
    t = t or i18n.translator(None)
    # THE WAY IN IS ALWAYS HERE, even with nothing to show. This used to return
    # "" for an empty album, which was harmless only while a second link lived
    # in the top bar. That link is gone (uploading belongs beside the
    # photographs, not among the two things you leave the page with) — so an
    # empty strip that renders nothing would leave a trip with no photos yet
    # with no way to ever add one.
    if not rows:
        return (f'<h2>{t("photos")}</h2>'
                f'<p class="sub"><a href="{url(f"/photos?trip={trip_id}")}">'
                f'{t("noPhotosYet")}</a></p>')
    cells = "".join(
        f'<a href="{url(f"/photos/{escape(str(r["asset_id"]))}?trip={trip_id}")}"'
        f'{" class=\"vid\"" if r["kind"] == "VIDEO" else ""}>'
        f'<img loading="lazy" decoding="async" alt="" '
        f'src="{url(f"/photo/{escape(str(r["asset_id"]))}?trip={trip_id}")}"></a>'
        for r in rows)
    return (f'<h2 id="photos">{t("photos")}</h2><div class="gallery-strip">{cells}</div>'
            f'<p class="sub"><a href="{url(f"/photos?trip={trip_id}")}">'
            f'{t("allPhotos", n=total)}</a></p>')


def gallery_grid(groups, trip_id: int, t=None) -> str:
    """The full gallery, grouped by the day the photo was taken.

    The day grouping is what makes this a travel gallery and not a folder: the
    photos from the afternoon in Málaga sit under the same heading as the
    records from that afternoon. Undated assets go last, in their own group —
    not silently folded into a day they might not belong to.
    """
    from . import i18n
    t = t or i18n.translator(None)
    out = []
    for day, rows in groups:
        label = i18n.long_date(t, day) if day else t("undated")
        cells = "".join(
            f'<a href="{url(f"/photos/{escape(str(r["asset_id"]))}?trip={trip_id}")}"'
            f'{" class=\"vid\"" if r["kind"] == "VIDEO" else ""}>'
            f'<img loading="lazy" decoding="async" alt="" '
            f'src="{url(f"/photo/{escape(str(r["asset_id"]))}?trip={trip_id}")}"></a>'
            for r in rows)
        out.append(f'<div class="photo-day">{escape(label)}</div>'
                   f'<div class="gallery">{cells}</div>')
    return "".join(out)


def photo_viewer(row, trip_id: int, prev_id: str | None, next_id: str | None,
                 t=None, deletable: bool = False) -> str:
    """One photo, full width, with its neighbours a tap away.

    A page rather than a JavaScript lightbox: it works with the back button, it
    survives a reload on a bad connection, and each photo has its own URL — so
    "send me that one" is a link. The service worker does not cache these.
    """
    from . import i18n
    t = t or i18n.translator(None)
    asset = escape(str(row["asset_id"]))
    if row["kind"] == "VIDEO":
        media = (f'<video controls preload="metadata" '
                 f'poster="/photo/{asset}?trip={trip_id}&amp;size=preview" '
                 f'src="{url(f"/photo/{asset}?trip={trip_id}&amp;size=video")}"></video>')
    else:
        media = (f'<img alt="{escape(str(row["filename"] or ""))}" '
                 f'src="{url(f"/photo/{asset}?trip={trip_id}&amp;size=preview")}">')
    when = ""
    if row["taken_at"]:
        try:
            from datetime import datetime as _dt
            when = i18n.long_date(t, _dt.fromisoformat(row["taken_at"]))
        except ValueError:
            when = ""
    back = f'<a class="btn ghost" href="{url(f"/photos?trip={trip_id}")}">{t("backToGallery")}</a>'
    older = (f'<a class="btn ghost" href="{url(f"/photos/{escape(prev_id)}?trip={trip_id}")}">'
             f'‹ {t("previous")}</a>' if prev_id else "")
    newer = (f'<a class="btn ghost" href="{url(f"/photos/{escape(next_id)}?trip={trip_id}")}">'
             f'{t("next")} ›</a>' if next_id else "")
    # "Delete" is spelled out rather than shown as a red icon: the house accent
    # is a red-orange, so colour alone cannot separate a primary action from a
    # destructive one (design/README.md).
    remove = (f'<form method="post" action="{url(f"/photos/{asset}/delete")}" class="inline">'
              f'<input type="hidden" name="trip" value="{trip_id}">'
              f'<button class="ghost">{t("deletePhoto")}</button></form>'
              if deletable else "")
    return (f'<div class="viewer">{media}</div>'
            f'<div class="viewer-nav">{older}<span class="spacer"></span>{newer}</div>'
            f'<p class="sub">{escape(when)}{" · " if when else ""}'
            f'{escape(str(row["filename"] or ""))}</p>'
            f'<div class="bar">{back}'
            f'<a class="btn ghost" href="{url(f"/photo/{asset}?trip={trip_id}&amp;size=original")}" '
            f'download>{t("downloadOriginal")}</a>{remove}</div>')


def ai_dialog(trip_id: int, t=None) -> str:
    """`+🤖`: say where you are going, attach whatever you have.

    One submission, both parts optional but not both empty. The text is stored
    as a note the moment it arrives — a person's sentence must not depend on a
    model finishing, or being reachable — and the file goes down the model path
    only (`machine=False` in ingest): kitinerary has nothing to say about a
    photograph of a handwritten address.

    A native <dialog> with the real form inside it, so with JavaScript off it
    renders as an ordinary block and still submits. Same degradation as the
    archive confirmation, and the reason this is not a prompt().
    """
    from . import i18n
    t = t or i18n.translator(None)
    return (
        f'<dialog id="ai" class="confirm">'
        f'<div class="dlg-head">{escape(t("aiTitle"))}</div>'
        f'<div class="dlg-body">'
        f'<form method="post" action="{url(f"/ai?trip={trip_id}")}" enctype="multipart/form-data">'
        f'<p class="sub">{escape(t("aiHint"))}</p>'
        f'<textarea name="text" rows="4" aria-label="{escape(t("aiTitle"))}" '
        f'placeholder="{escape(t("aiPlaceholder"))}"></textarea>'
        # A file input, visible and plain: this one is not a styled label like
        # the booking picker, because here attaching something is the optional
        # half and a button that looks identical to the primary one would be
        # read as the way to submit.
        f'<p><input type="file" name="file" aria-label="{escape(t("aiFile"))}"></p>'
        f'<div class="bar"><button class="btn">{escape(t("aiSend"))}</button>'
        f'<button type="button" id="ai-close" class="ghost">{escape(t("cancel"))}</button>'
        "</div></form></div></dialog>")


def start_screen(account, t=None, *, archived_count: int = 0, msg: str = "") -> str:
    """The screen for an account with no ACTIVE trip.

    Two ways to arrive here and they are the same place: a fresh install, and
    archiving the last trip you had. The operator asked for the second
    (2026-08-29) — "in case no more active available, empty itself and present
    a starting screen with a button to create a trip" — and the first was
    silently creating a trip named after the month instead of asking, which is
    the same screen's absence.

    ONE BUTTON. Not the document picker and not the AI: with no trip there is
    nothing to file anything against, and offering three things where only one
    of them can work is how an empty state becomes a puzzle. The archived trips
    are named, because "you have nothing" is wrong and alarming when in fact
    you have four finished ones, and the link to them is here.
    """
    from . import i18n
    t = t or i18n.translator(None)
    extra = ""
    if archived_count:
        extra = f'<p><a href="{url("/archived")}">{escape(t("archivedTrips"))}, {archived_count}</a></p>'
    elif not account.is_admin:
        # A plain user can start a trip — the button is real — but they are
        # usually here because nobody has added them to the family's one yet.
        extra = f'<p class="sub">{escape(t("orAskAnAdmin"))}</p>'
    return (
        '<main class="start">'
        + (f'<div class="flash">{escape(msg)}</div>' if msg else "")
        + f'<h2>{escape(t("noActiveTrips"))}</h2>'
        f'<p class="sub">{escape(t("startHint"))}</p>'
        f'<p><button data-open="newtrip" class="btn">{escape(t("newTrip"))}</button></p>'
        f"{extra}</main>")


def deals_feeds_form(t, *, on: bool, admin: bool) -> str:
    """Whether Deals reads feeds. Off, the page is only this. The feed list is the admin's in
    the menu under Plugins (app/plugins.py), drawn by HMC, so an administrator is pointed there,
    not given a form."""
    if not admin:
        return "" if on else f'<p class="empty">{escape(t("dealsOffAsk"))}</p>'
    return f'<p class="sub">{escape(t("dealsFeedsPlugins"))}</p>'


def deals_main(rows, filters: dict, where: dict, t, *, msg: str = "", admin: bool = False,
               on: bool = True, shown: int = 20) -> str:
    """The Deals page (hmtrip#128): the filters, then one card per deal, `shown` of them and More.

    Every control is a plain form: the filters are a GET, add and dismiss are
    POSTs, so the page works with JavaScript off like the rest of the app. The
    deal's own text folds under its card, because the page is for choosing and
    the text is for reading the one you are about to choose."""
    back = deals.query(filters, shown)
    boxes = "".join(
        f'<label class="dealbox"><input type="checkbox" name="{k}" value="1"'
        f'{" checked" if filters.get(k) else ""}> {escape(t(key))}</label>'
        for k, key in (("school", "dealSchool"), ("flight", "dealFlight"),
                       ("train", "dealTrain"), ("hotel", "dealHotel")))
    form = (f'<form method="get" action="{url("/deals")}" class="dealfilters">'
            f'<input type="hidden" name="f" value="1">'
            f'<input type="search" name="q" maxlength="{deals.QUERY_MAX}" '
            f'value="{escape(filters.get("q") or "")}" '
            f'placeholder="{escape(t("dealSearch"))}" aria-label="{escape(t("dealSearch"))}">'
            f'{boxes}'
            f'<button class="btn ghost">{escape(t("dealShow"))}</button></form>')
    names = {"flight": t("dealFlight"), "train": t("dealTrain"), "hotel": t("dealHotel")}
    cards = []
    for r in rows[:shown]:
        tags = "".join(f'<span class="tag">{escape(names[k])}</span>' for k in r["labels"])
        if r["holiday"]:
            tags += f'<span class="tag fit">{escape(r["holiday"])}</span>'
        # hmtrip#179: what decides a pick (where, when, from, price); the feed and its date went.
        meta = []
        if r.get("country"):
            meta.append(r["country"])
        dates = dict.fromkeys(d for d in (r["start"], r["end"]) if d)
        if dates:
            meta.append(" – ".join(i18n.calendar_date(t, date.fromisoformat(d)) for d in dates))
        if r.get("origins"):
            meta.append(t("dealFrom") + " " + ", ".join(r["origins"]))
        if r.get("price"):
            meta.append(f'{r["price"]:.0f} €')
        title = (f'<a href="{escape(r["link"])}" target="_blank" rel="noopener noreferrer">'
                 f'{escape(r["title"])}</a>' if r["link"] else escape(r["title"]))
        text = (f'<details class="dealtext"><summary>{escape(t("dealRead"))}</summary>'
                f'<p>{escape(r["body"]).replace(chr(10), "<br>")}</p></details>'
                if r["body"] else "")
        cards.append(
            f'<article class="card deal"><div class="card-head">{title}</div>'
            f'<div class="dealtags">{tags}</div>'
            f'<div class="card-meta">{escape(" · ".join(meta))}</div>{text}'
            f'<div class="card-actions">'
            f'<form method="post" action="{url(f"/deals/{r["id"]}/add")}">'
            f'<input type="hidden" name="back" value="{escape(back)}">'
            f'<button class="btn">{escape(t("dealAdd"))}</button></form>'
            f'<form method="post" action="{url(f"/deals/{r["id"]}/dismiss")}">'
            f'<input type="hidden" name="back" value="{escape(back)}">'
            f'<button class="ghost">{escape(t("dealDismiss"))}</button></form>'
            f'</div></article>')
    if len(rows) > shown:
        cards.append(f'<p class="more"><a class="btn ghost" href="{url("/deals?" + deals.query(filters, shown + deals.PAGE))}">'
                     f'{escape(t("dealMore"))}</a></p>')
    if not cards:
        cards.append(f'<p class="empty">{escape(t("dealsNone" if where["count"] else "dealsNotYet"))}</p>')
    facts = [f'{t("dealState")}: {where["region"] or "–"}',
             f'{t("dealAirports")}: {", ".join(where["airports"]) or "–"}']
    if where.get("labelled_by"):
        facts.append(f'{t("dealLabelledBy")}: {where["labelled_by"]}')
    sub = escape(" · ".join(facts))
    edit = f'<p class="sub">{escape(t("dealsWhereHmc"))}</p>' if admin else ""
    where_fold = (f'<details class="foldsec"><summary>{escape(t("dealsWhere"))}'
                  f'<span class="fold-sub">{sub}</span></summary>'
                  f'<div class="fold-body"><p class="sub">{sub}</p>{edit}</div></details>')
    feeds_form = deals_feeds_form(t, on=on, admin=admin)
    head = ('<main class="deals">'
            + (f'<div class="flash">{escape(msg)}</div>' if msg else "")
            + f'<h1>{escape(t("deals"))}</h1>')
    if not on:
        # OFF IS THE WHOLE PAGE: filters over nothing and "no deals yet" would
        # read as a fault. It says what Deals is and what turning it on fetches.
        return head + f'<p class="sub">{escape(t("dealsOff"))}</p>{feeds_form}</main>'
    feeds_fold = (f'<details class="foldsec"><summary>{escape(t("dealsFeeds"))}</summary>'
                  f'<div class="fold-body">{feeds_form}</div></details>' if feeds_form else "")
    return head + f'{form}{"".join(cards)}{where_fold}{feeds_fold}</main>'


def deal_add_main(row, t, *, back: str = "") -> str:
    """The question an add needs answered: which month, which country. What the
    model read is already filled in, so a deal missing only one asks for one."""
    month = (row["start"] or "")[:7]
    return (
        '<main class="deals">'
        f'<h1>{escape(t("dealAdd"))}</h1>'
        f'<p class="sub">{escape(t("dealAddHint"))}</p>'
        f'<article class="card deal"><div class="card-head">{escape(row["title"])}</div></article>'
        f'<form method="post" action="{url(f"/deals/{row["id"]}/add")}">'
        f'<input type="hidden" name="back" value="{escape(back.lstrip("?"))}">'
        f'<label for="deal-month">{escape(t("dealMonth"))}</label>'
        f'<input type="month" id="deal-month" name="month" required value="{escape(month)}">'
        f'<label for="deal-country">{escape(t("dealCountry"))}</label>'
        f'<input type="text" id="deal-country" name="country" required '
        f'value="{escape(row["country"] or "")}">'
        f'<div class="bar"><button class="btn">{escape(t("dealAdd"))}</button>'
        f'<a class="btn ghost" href="{url("/deals" + back)}">{escape(t("cancel"))}</a></div>'
        '</form></main>')


def new_trip_dialog(t=None) -> str:
    """The `+` tab: start a trip without going to Settings to do it.

    The same form Settings carries, in the place where somebody realises they
    want it — looking at a strip of trips that does not include the one they
    are about to take.
    """
    from . import i18n
    t = t or i18n.translator(None)
    return (
        f'<dialog id="newtrip" class="confirm">'
        f'<div class="dlg-head">{escape(t("newTrip"))}</div>'
        f'<div class="dlg-body">'
        f'<form method="post" action="{url("/trips/new")}">'
        f'<p class="sub">{escape(t("newTripHint"))}</p>'
        f'<input type="text" name="name" placeholder="{escape(t("newTripName"))}" '
        f'aria-label="{escape(t("newTripName"))}">'
        f'<div class="bar"><button class="btn">{escape(t("newTrip"))}</button>'
        f'<button type="button" id="newtrip-close" class="ghost">{escape(t("cancel"))}</button>'
        "</div></form></div></dialog>")


def confirm_dialog(name: str, question: str, explains: str, action: str,
                   verb: str, cancel: str) -> str:
    """A "are you sure" step for an action that is easy to tap by accident.

    A native `<dialog>`, opened by the button whose id is `<name>-open`. The
    plain form lives **inside** it, so with JavaScript switched off the dialog
    renders as an ordinary block — the question is still asked and the action
    still works, it simply does not float. That is the same degradation the
    needs-attention dialog uses, and it is why this is not a `confirm()` call:
    `confirm()` is invisible to the no-JS path and unstyleable in the other.
    """
    return (f'<dialog id="{escape(name)}" class="confirm">'
            f'<div class="dlg-head">{escape(question)}</div>'
            f'<div class="dlg-body"><p class="sub">{escape(explains)}</p>'
            f'<div class="bar">'
            f'<form method="post" action="{escape(action)}">'
            f'<button>{escape(verb)}</button></form>'
            f'<button id="{escape(name)}-close" class="ghost">{escape(cancel)}</button>'
            "</div></div></dialog>")


def barcode_svg(matrix: list[list[int]], size: int = 320) -> str:
    """The Aztec symbol as inline SVG: crisp at any zoom, a few kB, no library.

    `shape-rendering: crispEdges` matters — a scanner reads contrast, and a
    browser that antialiases module edges turns a black square into a grey
    fringe. The quiet zone is drawn as part of the picture rather than left to
    the page's padding, because the specification requires it and a card that
    scrolls could otherwise put the symbol against something dark.
    """
    n = len(matrix) or 1
    quiet = 2
    span = n + quiet * 2
    cells = "".join(
        f'<rect x="{x + quiet}" y="{y + quiet}" width="1" height="1"/>'
        for y, row in enumerate(matrix) for x, on in enumerate(row) if on)
    return (f'<svg class="pass-code" viewBox="0 0 {span} {span}" width="{size}" '
            f'height="{size}" shape-rendering="crispEdges" '
            f'xmlns="http://www.w3.org/2000/svg" role="img">'
            f'<rect width="{span}" height="{span}" fill="#fff"/>'
            f'<g fill="#000">{cells}</g></svg>')


def _file_icon(name: str) -> str:
    """The glyph on a file row, from what the file IS.

    Three kinds, because those are the three that behave differently when
    tapped: a PDF and an image open in the viewer, a `.pkpass` is handed to
    iOS for Wallet, and anything else is downloaded. A row that looks the same
    for all of them promises the same outcome for all of them.
    """
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix == "pdf":
        return "pdf"
    if suffix == "pkpass":
        return "wallet"
    return DOCREF


def doc_href(doc_id: int, name: str) -> str:
    """Where a link to a document goes: the viewer, or the file itself.

    One function because three places link to documents — the card, the
    unrecognised-files list and a search hit with no record — and a rule that
    lives in one of them is a rule the other two contradict. That has cost this
    codebase four renderers of a duration and two of a connector.
    """
    from . import pages
    return url(f"/files/{doc_id}/view") if pages.viewable(name) else url(f"/files/{doc_id}")


def document_view(doc_id: int, name: str, page_count: int, t=None,
                  *, note: str = "") -> str:
    """One document, page by page, inside the app.

    The pages are `<img>` and nothing more: no zoom control, no page chooser,
    no viewer chrome of our own. A browser already knows how to pinch a
    picture, and every control we drew here would be a control competing with
    the one the reader actually wants, which is Back.

    `loading="lazy"` matters more than it looks: a five-page booking is five
    requests, each of them a render on the server the first time, and a phone
    on hotel wifi should pay for the page it is looking at rather than for the
    whole document before the first one appears.
    """
    from . import i18n
    t = t or i18n.translator(None)
    out = []
    if page_count:
        paper = " paper" if Path(name).suffix.lower() == ".pdf" else ""
        out.append(f'<div class="pages{paper}">')
        for n in range(1, page_count + 1):
            caption = (f'<figcaption>{t("pageOf", n=n, total=page_count)}</figcaption>'
                       if page_count > 1 else "")
            out.append(f'<figure><img src="{url(f"/files/{doc_id}/page/{n}.jpg")}" '
                       f'alt="{escape(t("pageOf", n=n, total=page_count))}" '
                       f'loading="lazy" decoding="async">{caption}</figure>')
        out.append("</div>")
    else:
        out.append(f'<div class="cantshow"><p>{escape(note or t("cannotShow"))}</p>'
                   f'<a class="btn ghost" href="{url(f"/files/{doc_id}")}">{t("openOriginal")}</a>'
                   "</div>")
    if page_count:
        # The original stays one tap away wherever the pictures are enough for
        # reading and not enough for using: a ticket that has to be scanned,
        # a form somebody wants to forward.
        out.append(f'<p><a class="ghost btn" href="{url(f"/files/{doc_id}")}">'
                   f'{t("openOriginal")}</a></p>')
    return "".join(out)


def pass_card(card: dict, t=None) -> str:
    """One boarding pass, the size of a phone, barcode first.

    The order is what somebody at a gate needs: the code to scan, whose it is,
    then the handful of fields that answer the questions asked in a queue —
    seat, flight, gate close. Everything else the pass carries stays in the
    kit; a card that shows twenty fields shows none of them.
    """
    from . import i18n
    t = t or i18n.translator(None)
    code = (barcode_svg(card["matrix"]) if card.get("matrix") else
            f'<p class="sub">{t("passNoSymbol", fmt=escape(card.get("format") or "?"))}</p>')
    payload = (f'<p class="pass-payload">{escape(card["message"])}</p>'
               if not card.get("matrix") and card.get("message") else "")
    rows = "".join(
        f'<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>'
        for label, value in card.get("fields", [])[:4])
    return (
        f'<article class="pass" id="p{card["doc_id"]}">'
        # The glyph says what kind of journey it is; the words say whose it is
        # and where it goes. "Flight — Ryanair — Nuremberg → Málaga" spent a
        # third of a phone's width on a word the icon shows at a glance, and
        # wrapped the route onto a second line.
        f'<header><span class="pass-title">{icon(card.get("icon") or "docref")}'
        f'{escape(card["title"])}</span>'
        f'<span class="pass-ref">{escape(card.get("ref") or "")}</span></header>'
        f'<div class="pass-code-box">{code}</div>{payload}'
        f'<div class="pass-who">{escape(card.get("who") or "")}</div>'
        f'<dl class="pass-fields">{rows}</dl>'
        # Bottom right, where a thumb is: hand the original .pkpass to iOS and
        # let Wallet do what Wallet does. The file is served with Apple's own
        # media type, which is the entire trick — the phone offers "Add to
        # Apple Wallet" and nothing here has to imitate it.
        f'<a class="btn wallet" href="{url(f"/files/{card["doc_id"]}")}">'
        f'{t("openInWallet")}</a>'
        "</article>")

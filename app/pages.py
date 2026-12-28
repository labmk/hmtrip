"""Documents as pictures, so a document can be read INSIDE the app.

The report this exists for: *"there is no back button when opening a PDF from
the app. One can swipe back, but it's not very intuitive."* That is not a
styling problem and no page of ours can fix it, because the moment a link hands
a PDF to the browser the browser's own viewer takes the whole screen — and an
installed PWA has no address bar, no tab strip and no back button to take it
away with. The way back is a swipe nobody is told about.

So the document is rendered to images and shown in a page of ours, which keeps
the top bar, the drawer and a real `href` Back link. `pdftoppm` and `pdfinfo`
are already in the image for the OCR path; nothing new is installed for this.

**Copies carry a version in their name** (`<doc>-p3-v1.jpg`), the lesson from
`thumbs.VERSION`: a cached copy is never regenerated, so a change to how the
pixels are made must invalidate the old ones by itself or the app shows two
different renderings of one file and looks broken in a way nobody can explain.

**150 dpi, quality 78.** A4 at 150 dpi is ~1240px, which is what a phone at 3x
actually paints, and it is the point where a boarding pass's small print
survives a pinch. Higher costs bytes in the offline copy for detail no screen
shows; lower turns a confirmation number into porridge.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

VERSION = 1
QUALITY = 78
# A phone's scan declares one point per camera pixel: HMFin was killed rendering a 2720 x 3627 pt
# page at 150 dpi, 5667 x 7556 px and 358 MB (2026-11-28). pdftoppm fits the long side to this
# instead of a fixed dpi; it is an A4 page at 150 dpi, so a usual booking looks the same.
SIDE = 1754

# Beyond this the viewer stops and says so. A trip's documents are one to five
# pages; a hundred-page contract is not a thing to hand to a phone one JPEG at
# a time, and rendering it would be minutes of CPU nobody asked for.
MAX_PAGES = 40

PDF = ".pdf"
IMAGE = (".jpg", ".jpeg", ".png")


def viewable(name: str) -> bool:
    """Whether the in-app viewer can show this at all.

    A `.pkpass` is deliberately NOT viewable: tapping one hands it to iOS,
    which offers "Add to Apple Wallet", and putting a page of ours in front of
    that would be an interstitial charging a tap for nothing. The passes have
    their own screen anyway.
    """
    suffix = Path(name).suffix.lower()
    return suffix == PDF or suffix in IMAGE


def available() -> bool:
    """Whether this box can render at all. False on a developer machine with no
    poppler, where the viewer degrades to naming the file and offering it."""
    return bool(shutil.which("pdftoppm") and shutil.which("pdfinfo"))


def count(source: Path) -> int:
    """Pages in the document. Images are one page; anything unreadable is 0.

    Zero is a real answer and the viewer prints it as one — a PDF poppler
    cannot parse gets the same honest panel as a `.docx`, never a page of grey
    boxes.
    """
    suffix = source.suffix.lower()
    if suffix in IMAGE:
        return 1
    if suffix != PDF or not available() or not source.exists():
        return 0
    try:
        out = subprocess.run(["pdfinfo", str(source)], capture_output=True,
                             text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return 0
    for line in out.stdout.splitlines():
        if line.startswith("Pages:"):
            try:
                return max(0, min(int(line.split(":", 1)[1].strip()), MAX_PAGES))
            except ValueError:
                return 0
    return 0


def cache_path(source: Path, doc_id: int, page: int) -> Path:
    return source.parent / ".cache" / f"doc{doc_id}-p{page}-v{VERSION}.jpg"


def render(source: Path, doc_id: int, page: int) -> Path | None:
    """The JPEG for one page, made once and kept. None if it cannot be made."""
    if page < 1 or page > MAX_PAGES or not source.exists():
        return None
    dest = cache_path(source, doc_id, page)
    if dest.exists():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    if suffix in IMAGE:
        if page != 1:
            return None
        # A photographed booking is a document too, and `thumbs` already knows
        # how to turn one into a JPEG the right way up — Exif orientation
        # included, which is the majority case on a phone.
        from . import thumbs
        return thumbs.make(source, dest, "preview")
    if suffix != PDF or not available():
        return None
    # -singlefile so poppler writes exactly the name we asked for; without it
    # the page number is appended and the file we then serve does not exist.
    stem = dest.with_suffix("")
    try:
        done = subprocess.run(
            ["pdftoppm", "-jpeg", "-jpegopt", f"quality={QUALITY}",
             "-scale-to", str(SIDE), "-f", str(page), "-l", str(page), "-singlefile",
             str(source), str(stem)],
            capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    # The exit status, not the presence of output: a pipeline that swallowed a
    # failure is how a broken build once shipped a tag that did not exist.
    if done.returncode != 0 or not dest.exists():
        return None
    return dest


def forget(source: Path, doc_id: int) -> int:
    """Drop every rendered page of one document. Returns how many went.

    Called when the document is deleted: the row goes, the original goes, and a
    directory of pictures of a file nobody has any more is litter that would
    outlive every trace of what it was.
    """
    gone = 0
    folder = source.parent / ".cache"
    if not folder.is_dir():
        return 0
    for copy in folder.glob(f"doc{doc_id}-p*.jpg"):
        try:
            copy.unlink()
            gone += 1
        except OSError:
            pass
    return gone


def count_for(con, row) -> int:
    """Pages of a stored document, asked once and remembered.

    `pdfinfo` is a process, and the trip page needs the number for every
    document it lists — twenty processes to draw one page, on a phone, over a
    tunnel. The count is a property of a file that never changes, so it is
    written to `documents.page_count` the first time anybody asks and read from
    there afterwards. NULL means nobody has asked yet; 0 means asked and
    unanswerable, which the viewer prints as an honest panel.
    """
    stored = row["stored_path"]
    try:
        known = row["page_count"]
    except (IndexError, KeyError):
        known = None
    if known is not None:
        return int(known)
    if not stored or not viewable(row["filename"]):
        n = 0
    elif Path(stored).suffix.lower() == PDF and not available():
        # No poppler on this box: the answer is "cannot say", which must not be
        # written down as "no pages". A developer machine renders nothing and
        # the image renders everything; a stored zero would follow the database
        # from one to the other and make the viewer permanently blank.
        return 0
    else:
        n = count(Path(stored))
    con.execute("UPDATE documents SET page_count=? WHERE id=?", (n, row["id"]))
    con.commit()
    return n

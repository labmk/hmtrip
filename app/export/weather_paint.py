"""Drawing a weather bar onto a PDF page.

Split out of `kit.py` so the shape lives next to nothing else: the screen draws
this with a CSS gradient, the page draws it with a row of rectangles, and both
read the same numbers from `app.weather`.
"""
from __future__ import annotations


SLICES = 14


def draw(doc, page, day, span, x: float, y: float, w: float,
         height: float = 4.5) -> None:
    """One day's min→max, positioned within the trip's whole range."""
    from .. import weather as wx
    lo, hi = span
    width = max(hi - lo, 1e-6)
    left = x + (day.tmin - lo) / width * w
    right = x + (day.tmax - lo) / width * w
    if right - left < 6:
        right = left + 6

    top = page.height - y
    # The empty track, so a cool day still reads as a short bar on a long scale
    # rather than as a bar with nothing to compare it to.
    page.ops.append(f"0.88 0.88 0.88 rg {x:.2f} {top - 3:.2f} {w:.2f} "
                    f"{height:.2f} re f")
    step = (right - left) / SLICES
    for i in range(SLICES):
        temp = day.tmin + (day.tmax - day.tmin) * (i / max(SLICES - 1, 1))
        r, g, b = _rgb(wx.colour(temp))
        page.ops.append(f"{r:.3f} {g:.3f} {b:.3f} rg {left + i * step:.2f} "
                        f"{top - 3:.2f} {step + 0.4:.2f} {height:.2f} re f")
    doc.text(page, x - 26, y + 1, f"{round(day.tmin)}°", 7.5, grey=0.35)
    doc.text(page, x + w + 4, y + 1, f"{round(day.tmax)}°", 7.5, grey=0.35)


def _rgb(colour: str) -> tuple[float, float, float]:
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))

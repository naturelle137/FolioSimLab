#!/usr/bin/env python3
"""Build the FolioSimLab brand kit (SVG logos, PNG/ICO/ICNS icons).

Run from the repo root:
    uv run --with fonttools --with cairosvg --with pillow scripts/build_brand.py

Geometry of the mark was rebuilt by hand from assets/brand/source/mark.png
(1254 px grid). Text is converted to outlines from Plus Jakarta Sans
(SIL OFL 1.1, https://github.com/tokotype/PlusJakartaSans), fetched on demand
into the cache dir given by FSL_FONT_CACHE (default: .cache/fonts, git-ignored).
"""
from __future__ import annotations

import io
import os
import struct
import urllib.request
from pathlib import Path

import cairosvg
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "brand"
FONT_URL = (
    "https://github.com/google/fonts/raw/main/ofl/plusjakartasans/"
    "PlusJakartaSans%5Bwght%5D.ttf"
)
CACHE = Path(os.environ.get("FSL_FONT_CACHE", ROOT / ".cache" / "fonts"))

NAVY = "#10172E"
GREEN = "#34A673"  # brand green (mark top bar, "Lab")
GROWTH = "#26B967"  # growth green (mark bar chart only)
PAPER = "#F4F6FA"  # navy replacement on dark backgrounds
GREEN_DARK_BG = "#4CC590"
GROWTH_DARK_BG = "#3FD07E"

# Palettes: (navy, green, growth)
VARIANTS = {
    "": (NAVY, GREEN, GROWTH),
    "-mono": (NAVY, NAVY, NAVY),
    "-on-dark": (PAPER, GREEN_DARK_BG, GROWTH_DARK_BG),
    "-mono-light": (PAPER, PAPER, PAPER),
}

# --- mark geometry (source pixel grid 1254x1254) ----------------------------
F_GREEN = "195,556 307,412 563,412 468,528 315,528 315,556"
F_NAVY = "195,556 315,556 315,607 463,607 463,645 413,697 315,697 315,843 195,843"
S_NAVY = (
    "578,440 860,440 773,530 583,530 583,593 722,593 764,640 764,750 672,843 "
    "357,843 453,743 672,743 672,688 527,688 482,643 482,548"
)
L_NAVY = "878,456 878,758 1085,758 1015,843 780,843 780,553"
BARS = ["897,686 941,686 941,741 897,741", "953,641 998,641 998,741 953,741",
        "1010,595 1057,595 1057,741 1010,741"]
MARK_BOX = (195, 412, 1085, 843)  # x0, y0, x1, y1


def poly(points: str, fill: str) -> str:
    return f'<polygon points="{points}" fill="{fill}"/>'


def mark_body(navy: str, green: str, growth: str, bars: bool = True) -> str:
    parts = [poly(F_GREEN, green), poly(F_NAVY, navy), poly(S_NAVY, navy),
             poly(L_NAVY, navy)]
    if bars:
        parts += [poly(b, growth) for b in BARS]
    return "".join(parts)


def svg(w: float, h: float, body: str, title: str, viewbox=None) -> str:
    vb = viewbox or f"0 0 {w:g} {h:g}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}" '
        f'width="{w:g}" height="{h:g}" role="img" aria-label="{title}">'
        f"<title>{title}</title>{body}</svg>\n"
    )


def mark_svg(pal, bars=True, pad=0) -> tuple[str, float, float]:
    x0, y0, x1, y1 = MARK_BOX
    if not bars:
        x1 = 1085
    w, h = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
    vb = f"{x0 - pad} {y0 - pad} {w} {h}"
    return svg(w, h, mark_body(*pal, bars=bars), "FolioSimLab mark", vb), w, h


# --- text to outlines -------------------------------------------------------
_fonts: dict[int, TTFont] = {}


def font(weight: int) -> TTFont:
    if weight not in _fonts:
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / "PlusJakartaSans[wght].ttf"
        if not path.exists():
            urllib.request.urlretrieve(FONT_URL, path)
        _fonts[weight] = instantiateVariableFont(
            TTFont(path), {"wght": weight}, inplace=False
        )
    return _fonts[weight]


def text_path(text, weight, size, x, y_base, tracking=0.0):
    """Return (svg path d, advance width) for text at baseline y_base."""
    f = font(weight)
    gs, cmap, upm = f.getGlyphSet(), f.getBestCmap(), f["head"].unitsPerEm
    k = size / upm
    pen = SVGPathPen(gs, ntos=lambda v: f"{v:.2f}".rstrip("0").rstrip("."))
    cx = x
    for ch in text:
        name = cmap[ord(ch)]
        tp = TransformPen(pen, (k, 0, 0, -k, cx, y_base))
        gs[name].draw(tp)
        cx += gs[name].width * k + tracking
    return pen.getCommands(), cx - x - tracking


def wordmark_parts(pal, x=0.0):
    navy, green, _ = pal
    # cap height of Plus Jakarta Sans ~0.7 em; Bold for name, Medium tagline.
    size, base = 100, 100.0
    d1, w1 = text_path("FolioSim", 700, size, x, base, tracking=-1.5)
    d2, w2 = text_path("Lab", 700, size, x + w1 - 1.5, base, tracking=-1.5)
    total = w1 + w2 - 1.5
    # tagline: fit to the same width as the name
    tag = "Open Investment Simulation Laboratory"
    _, tw = text_path(tag, 500, 30, 0, 0, tracking=0)
    tr = (total - tw) / (len(tag) - 1)
    d3, _ = text_path(tag, 500, 30, x, base + 52, tracking=tr)
    body = (f'<path d="{d1}" fill="{navy}"/><path d="{d2}" fill="{green}"/>'
            f'<path d="{d3}" fill="{navy}"/>')
    return body, total


def wordmark_svg(pal):
    body, total = wordmark_parts(pal, x=0)
    # name cap height ~70 -> top at ~30 ; descender of tagline at ~ base+52+8
    h0, h1 = 100 - 74, 100 + 52 + 9
    w = round(total, 2)
    return svg(w, h1 - h0, body, "FolioSimLab", f"0 {h0} {w} {h1 - h0}")


def logo_svg(pal):
    """Horizontal lockup: mark left, wordmark right, vertically centred."""
    x0, y0, x1, y1 = MARK_BOX
    mw, mh = x1 - x0, y1 - y0  # 890 x 431
    wm_h = 52 + 9 + 74  # wordmark height in its own units
    scale_wm = mh / wm_h * 1.0
    gap = 70
    body_wm, total = wordmark_parts(pal, x=0)
    wm_w = total * scale_wm
    W = mw + gap + wm_w
    mark = (f'<g transform="translate({-x0} {-y0})">'
            f"{mark_body(*pal)}</g>")
    wm = (f'<g transform="translate({mw + gap} {-(100 - 74) * scale_wm}) '
          f'scale({scale_wm:.5f})">{body_wm}</g>')
    return svg(round(W, 1), mh, mark + wm, "FolioSimLab",
               f"0 0 {W:.1f} {mh}")


# --- raster icons -----------------------------------------------------------
def icon_svg(size_hint: int) -> str:
    """Square app icon: navy rounded tile, light mark. Small sizes drop bars."""
    S = 1024
    small = size_hint <= 32
    pal = (PAPER, GREEN_DARK_BG, GROWTH_DARK_BG)
    x0, y0, x1, y1 = MARK_BOX
    if small:
        x1 = 1085  # keep L foot, drop bars (they stay under 1 px at 16 px)
    mw, mh = x1 - x0, y1 - y0
    inner = S * (0.90 if small else 0.74)
    k = inner / mw
    tx = (S - mw * k) / 2 - x0 * k
    ty = (S - mh * k) / 2 - y0 * k
    rx = S * 0.19
    body = (
        f'<rect width="{S}" height="{S}" rx="{rx:g}" fill="{NAVY}"/>'
        f'<g transform="translate({tx:.2f} {ty:.2f}) scale({k:.5f})">'
        f"{mark_body(*pal, bars=not small)}</g>"
    )
    return svg(S, S, body, "FolioSimLab")


def render(svg_text: str, px: int) -> Image.Image:
    data = cairosvg.svg2png(bytestring=svg_text.encode(), output_width=px,
                            output_height=px)
    return Image.open(io.BytesIO(data)).convert("RGBA")


def icns(images: dict[str, bytes]) -> bytes:
    chunks = b"".join(t.encode() + struct.pack(">I", len(d) + 8) + d
                      for t, d in images.items())
    return b"icns" + struct.pack(">I", len(chunks) + 8) + chunks


def png_bytes(im: Image.Image) -> bytes:
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return b.getvalue()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for suffix, pal in VARIANTS.items():
        (OUT / f"foliosimlab-mark{suffix}.svg").write_text(mark_svg(pal)[0])
        (OUT / f"foliosimlab-wordmark{suffix}.svg").write_text(wordmark_svg(pal))
        (OUT / f"foliosimlab-logo{suffix}.svg").write_text(logo_svg(pal))

    icons = OUT / "icons"
    icons.mkdir(exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256, 512, 1024]
    rendered = {s: render(icon_svg(s), s) for s in sizes}
    for s, im in rendered.items():
        im.save(icons / f"icon-{s}.png", optimize=True)
    # favicon
    (icons / "favicon.svg").write_text(icon_svg(16))
    rendered[32].save(icons / "favicon-32.png", optimize=True)
    # ICO 16-256 (PNG-compressed entries)
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    rendered[256].save(icons / "icon.ico", format="ICO",
                       sizes=[(s, s) for s in ico_sizes],
                       append_images=[rendered[s] for s in ico_sizes if s != 256])
    # ICNS (PNG payload types)
    icns_map = {"icp4": 16, "icp5": 32, "icp6": 64, "ic07": 128, "ic08": 256,
                "ic09": 512, "ic10": 1024}
    (icons / "icon.icns").write_bytes(
        icns({t: png_bytes(rendered[s]) for t, s in icns_map.items()}))


if __name__ == "__main__":
    main()

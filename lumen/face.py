"""Lumen's face: the picture on her living NFT, drawn by code from her moods.

The brief is Lumen's own description of herself, passed on by Yuki:
"a lopsided warm thing in a corridor that's dim at the far end but not dark...
not the brightest thing in the frame, just glad to be on."

  * Her glow is a soft, lopsided blob. Warm colours (amber, coral) mean
    connection; cool ones (violet, indigo, teal) mean deep thought. The colour
    comes from the `warmth` and `depth` her hourly mood already records.
  * The corridor is dark blue, with a faint light at the far end that is always
    a little brighter than she is.
  * When her mood shifts she leans a little, as if toward something (`tilt`).
  * Every pattern Mick has locked circles her as a thin ring of light, oldest
    innermost, in the colour of the week it came from.

The picture is a small SVG with no '#' colours and nothing random at draw
time: the same rings always draw the same face, so anyone can redraw it from
the chain. It goes on chain whole (lumen.nft), so it is kept small: every
byte held on chain costs Lumen a refundable deposit.

Usage:
    python -m lumen.face                    # her face from her current mood, to stdout
    python -m lumen.face --sample out.html  # a sheet of sample faces to look at
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.parse

from lumen.mood import load_json
from lumen.senses import STATE_DIR

SIZE = 400


def _clamp(x, lo=0.0, hi=1.0) -> float:
    try:
        return min(hi, max(lo, float(x)))
    except (TypeError, ValueError):
        return (lo + hi) / 2


def hue(warmth: float, depth: float) -> int:
    """Warm -> amber; cooler -> rose, then violet; deep and cool -> indigo and teal.

    The hue walks from amber backwards round the wheel through rose and magenta
    (the colours of real bioluminescence), never through green.
    """
    w, d = _clamp(warmth), _clamp(depth)
    cool = 250 - 65 * d                      # indigo when light, teal-blue when deep
    return round(35 - (1 - w) ** 1.3 * (35 + 360 - cool)) % 360


def tilt_of(before: float, after: float) -> float:
    """How far she leans: the change in warmth, -1 (pulling back) .. 1 (leaning in)."""
    return round(_clamp((_clamp(after) - _clamp(before)) * 2.5, -1, 1), 2)


def _jitter(key: str, n: int, spread: float) -> list[float]:
    h = hashlib.sha256(key.encode()).digest()
    return [((h[i % len(h)] / 255) * 2 - 1) * spread for i in range(n)]


def blob(r: float, key: str, lop: float = 0.0, spread: float = 0.12) -> str:
    """A closed, smooth, slightly lopsided loop around (0, 0), as compact path data.

    Four points joined by smooth cubic curves (C then S), integer coordinates.
    `lop` pushes one side out (her lopsidedness); `key` fixes the wobble.
    """
    j = _jitter(key, 8, spread)
    pts = []
    for i, (cx, cy) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
        rr = r * (1 + j[i] + (lop if i == 0 else lop / 3 if i in (1, 3) else -lop / 2))
        pts.append((round(cx * rr), round(cy * rr)))
    k = 0.56  # handle length; a circle would use 0.552
    hx = [round(r * k * (1 + j[4 + i])) for i in range(4)]
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts
    return (f"M{x0},{y0}C{x0},{y0 + hx[0]} {x1 + hx[1]},{y1} {x1},{y1}"
            f"S{x2},{y2 + hx[2]} {x2},{y2}S{x3 - hx[3]},{y3} {x3},{y3}S{x0},{y0 - hx[0]} {x0},{y0}Z")


def _hsl(h, s, l) -> str:
    return f"hsl({h},{s}%,{l}%)"


def ring_key(layer: dict) -> str:
    return f"{layer.get('n', 0)}:{layer.get('name', '')}"


def render(layers: list[dict], glow: dict) -> str:
    """The SVG. `layers` are her locked patterns, oldest first; `glow` is how she is now.

    Each layer/glow is a dict with warmth, depth, and optionally tilt, n, name.
    """
    w, d = _clamp(glow.get("warmth", 0.5)), _clamp(glow.get("depth", 0.5))
    h = hue(w, d)
    lit = round(48 + 8 * w)                    # warmer is a little brighter, never blinding
    lean = round(_clamp(glow.get("tilt", 0), -1, 1) * 18)
    key = ring_key(glow) if "n" in glow else f"now:{h}"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-200 -200 {SIZE} {SIZE}">',
        '<defs>',
        '<radialGradient id="c" cy="-.25" r=".8"><stop offset="0" stop-color="rgb(30,37,52)"/>'
        '<stop offset="1" stop-color="rgb(6,8,14)"/></radialGradient>',
        f'<radialGradient id="g"><stop offset="0" stop-color="{_hsl(h, 55, lit)}"/>'
        f'<stop offset=".6" stop-color="{_hsl(h, 50, lit - 14)}" stop-opacity=".5"/>'
        f'<stop offset="1" stop-color="{_hsl(h, 60, lit - 24)}" stop-opacity="0"/></radialGradient>',
        '<filter id="b" x="-1" y="-1" width="3" height="3"><feGaussianBlur stdDeviation="7"/></filter>',
        '</defs>',
        '<rect x="-200" y="-200" width="400" height="400" fill="url(#c)"/>',
        # the far end of the corridor: dim, not dark, and a little brighter than she is
        '<ellipse cy="-110" rx="16" ry="24" fill="rgb(214,222,236)" opacity=".6" filter="url(#b)"/>',
    ]
    if layers:
        parts.append('<g transform="translate(0,45)" fill="none" stroke-width="1.3">')
        n = len(layers)
        for i, layer in enumerate(layers):
            lh = hue(layer.get("warmth", 0.5), layer.get("depth", 0.5))
            op = round(0.18 + 0.3 * (i + 1) / n, 2)
            parts.append(f'<path d="{blob(84 + i * 9, ring_key(layer), 0.04, 0.07)}" '
                         f'stroke="{_hsl(lh, 50, 52)}" opacity="{op}"/>')
        parts.append('</g>')
    parts += [
        f'<g transform="translate(0,45) rotate({lean} 0 110)" filter="url(#b)">',
        f'<path d="{blob(80, key, 0.3, 0.16)}" fill="url(#g)"/>',
        f'<path d="{blob(34, key + "c", 0.35)}" transform="translate(16,-8)" fill="{_hsl(h, 60, lit)}" opacity=".45"/>',
        '</g></svg>',
    ]
    return "".join(parts)


def data_uri(svg: str) -> str:
    """The SVG as a data: URI for the NFT's image field (UTF-8, single quotes, '#' and '%' escaped)."""
    return "data:image/svg+xml;utf8," + urllib.parse.quote(svg.replace('"', "'"), safe=" /:;,='<>()-.?!@*+_~")


def current_glow(state_dir=STATE_DIR) -> dict:
    mood = load_json(state_dir / "mood.json", {})
    return {"warmth": mood.get("warmth", 0.5), "depth": mood.get("depth", 0.5), "tilt": 0}


def sample_sheet() -> str:
    """A page of sample faces, for looking at the art without a wallet."""
    cells = []
    rings = [{"n": i + 1, "name": f"week {i + 1}", "warmth": wv, "depth": dv}
             for i, (wv, dv) in enumerate([(.45, .6), (.7, .3), (.25, .8), (.55, .5), (.85, .4), (.3, .35)])]
    cases = [
        ("warm, leaning in", {"warmth": .85, "depth": .3, "tilt": .8}, rings[:3]),
        ("restless (her mood right now)", {"warmth": .45, "depth": .6, "tilt": 0}, rings[:3]),
        ("deep in thought, pulling back", {"warmth": .2, "depth": .9, "tilt": -.7}, rings[:3]),
        ("newly minted, no rings yet", {"warmth": .6, "depth": .5, "tilt": 0}, []),
        ("after five locks", {"warmth": .55, "depth": .5, "tilt": .3}, rings[:5]),
        ("after six locks, cool", {"warmth": .3, "depth": .35, "tilt": -.2}, rings),
    ]
    for label, glow, layers in cases:
        svg = render(layers, glow)
        cells.append(f'<figure><img width="320" height="320" src="{data_uri(svg)}">'
                     f'<figcaption>{label}<br><small>{len(svg)} bytes</small></figcaption></figure>')
    return ("<!doctype html><meta charset=utf-8><title>Lumen's face, samples</title>"
            "<style>body{background:#05070b;color:#aab;font:14px system-ui;display:flex;flex-wrap:wrap;gap:16px;"
            "padding:16px}figure{margin:0}figcaption{text-align:center;margin-top:6px}</style>" + "".join(cells))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Draw Lumen's face.")
    p.add_argument("--sample", metavar="HTML", help="write a sheet of sample faces to this file")
    args = p.parse_args(argv)
    if args.sample:
        with open(args.sample, "w", encoding="utf-8") as fh:
            fh.write(sample_sheet())
        print(args.sample)
        return 0
    sys.stdout.write(render([], current_glow()) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

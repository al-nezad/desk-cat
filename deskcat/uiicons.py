"""
Sidebar icons for the settings window: a small Pillow-only rasteriser for SVG stroke icons.

The icons are from Hugeicons (free set, MIT licence; notice at the end of this file). Their
24x24 path data is embedded below as strings, so no .js/.svg asset is read at run time.

    icon(name, px, color, stroke_scale=1.0) -> PIL.Image  (RGBA, px x px, straight alpha)

Path support: M L H V C S Q T A Z (absolute and relative) plus <circle> with an optional
matrix(a b c d e f) transform. Strokes are drawn into an 8-bit mask at a supersample factor as one
quad per flattened segment plus a disc at every vertex (round joins, round or butt caps), then
reduced with a box filter and tinted. Miter joins are drawn round; none of the bundled icons
needs a miter (their only miter-default path is a smooth closed curve).
Needs: pillow
"""
import math
import re
from collections import OrderedDict

from PIL import Image, ImageDraw

# ------------------------------------------------------------------ icon data (Hugeicons, MIT)
# Each element: ("path", d, stroke_width, round_caps) or ("circle", cx, cy, r, stroke_width, transform).
ICONS = {
    "cat": [
        ("path", "M8 11V11.5", 1.5, True),
        ("path", "M16 11V11.5", 1.5, True),
        ("path", "M11 15H13L12 16L11 15Z", 1.5, True),
        ("path", "M18 14.5L22 14", 1.5, True),
        ("path", "M18 17L21.5 18", 1.5, True),
        ("path", "M6 14.5L2 14", 1.5, True),
        ("path", "M6 17L2.5 18", 1.5, True),
        ("path", "M3.28125 11C3.34566 10.7775 3.42057 10.5588 3.50547 10.3443C3.71942 9.8037 3.82639 9.53341 "
                 "3.83453 9.36834C3.84266 9.20326 3.75537 8.89775 3.58077 8.28671C3.23955 7.09254 3.19717 5.63145 "
                 "3.52602 4.5068C3.65296 4.07268 3.71643 3.85562 4.38389 3.58155C5.05136 3.30749 5.39987 3.5011 "
                 "6.09689 3.88833L8.99774 5.4999C8.99774 5.4999 9.99774 4.9999 11.9977 4.9999C13.9977 4.9999 "
                 "14.9977 5.4999 14.9977 5.4999L17.8986 3.88833C18.5956 3.5011 18.9441 3.30749 19.6116 3.58155C20.2791 "
                 "3.85562 20.3425 4.07268 20.4695 4.5068C20.7983 5.63145 20.7559 7.09254 20.4147 8.28671C20.2401 "
                 "8.89775 20.1528 9.20326 20.161 9.36834C20.1691 9.53341 20.2761 9.8037 20.49 10.3443C20.5749 "
                 "10.5588 20.6498 10.7775 20.7142 11", 1.5, True),
        ("path", "M17 19.6528C15.5699 20.5037 13.8501 21 12 21C10.1499 21 8.4301 20.5037 7 19.6528", 1.5, True),
    ],
    "information-circle": [
        ("circle", 12, 12, 10, 1.5, None),
        ("path", "M12 16V12", 1.5, True),
        ("path", "M12.125 8.25H12M12.25 8.25C12.25 8.11193 12.1381 8 12 8C11.8619 8 11.75 8.11193 11.75 8.25C11.75 "
                 "8.38807 11.8619 8.5 12 8.5C12.1381 8.5 12.25 8.38807 12.25 8.25Z", 1.5, True),
    ],
    "paint-board": [
        ("path", "M22 12C22 6.47715 17.5228 2 12 2C6.47715 2 2 6.47715 2 12C2 17.5228 6.47715 22 12 22C12.8417 22 "
                 "14 22.1163 14 21C14 20.391 13.6832 19.9212 13.3686 19.4544C12.9082 18.7715 12.4523 18.0953 13 "
                 "17C13.6667 15.6667 14.7778 15.6667 16.4815 15.6667C17.3334 15.6667 18.3334 15.6667 19.5 15.5C21.601 "
                 "15.1999 22 13.9084 22 12Z", 1.5, False),
        ("circle", 9.5, 8.5, 1.5, 1.5, None),
        ("circle", 16.5, 9.5, 1.5, 1.5, None),
        ("path", "M7.125 15H7M7.25 15C7.25 15.1381 7.13807 15.25 7 15.25C6.86193 15.25 6.75 15.1381 6.75 15C6.75 "
                 "14.8619 6.86193 14.75 7 14.75C7.13807 14.75 7.25 14.8619 7.25 15Z", 1.5, True),
    ],
    "paw-print": [
        ("circle", 8.49219, 6, 2, 1.5, None),
        ("circle", 2, 2, 2, 1.5, (-1, 0, 0, 1, 17.4922, 4)),
        ("circle", 3.99219, 11, 2, 1.5, None),
        ("circle", 2, 2, 2, 1.5, (-1, 0, 0, 1, 21.9922, 9)),
        ("path", "M7.31094 20C6.65469 20 6.10417 19.7604 5.65938 19.2813C5.21458 18.8021 4.99219 18.2361 4.99219 "
                 "17.5833C4.99219 16.8611 5.25104 16.2292 5.76875 15.6875C6.28646 15.1458 6.80052 14.6111 7.31094 "
                 "14.0833C7.73385 13.6528 8.09844 13.184 8.40469 12.6771C8.71094 12.1701 9.07552 11.6944 9.49844 "
                 "11.25C9.81927 10.8889 10.1911 10.5903 10.6141 10.3542C11.037 10.1181 11.4964 10 11.9922 10C12.488 "
                 "10 12.9474 10.1111 13.3703 10.3333C13.7932 10.5556 14.1651 10.8472 14.4859 11.2083C14.8943 11.6528 "
                 "15.2552 12.1319 15.5688 12.6458C15.8823 13.1597 16.2505 13.6389 16.6734 14.0833C17.1839 14.6111 "
                 "17.6979 15.1458 18.2156 15.6875C18.7333 16.2292 18.9922 16.8611 18.9922 17.5833C18.9922 18.2361 "
                 "18.7698 18.8021 18.325 19.2813C17.8802 19.7604 17.3297 20 16.6734 20C15.8859 20 15.1057 19.9375 "
                 "14.3328 19.8125C13.5599 19.6875 12.7797 19.625 11.9922 19.625C11.2047 19.625 10.4245 19.6875 "
                 "9.65156 19.8125C8.87865 19.9375 8.09844 20 7.31094 20Z", 1.5, False),
    ],
    "download-04": [                                   # Download04Icon (added by UI for the Updates page)
        ("path", "M16.9504 12.1817C17.1981 12.814 16.5076 13.5726 15.1267 15.0899C13.6702 16.6902 12.9201 17.4904 12 "
                 "17.5C11.0799 17.4904 10.3298 16.6902 8.87331 15.0899C7.49239 13.5726 6.80193 12.814 7.04964 "
                 "12.1817C7.05868 12.1586 7.06851 12.1359 7.0791 12.1135C7.34928 11.542 8.24477 11.5029 10 "
                 "11.5002V4.99998C10 4.53501 10 4.30253 10.0511 4.11179C10.1898 3.59414 10.5941 3.1898 11.1118 "
                 "3.05111C11.3025 3 11.535 3 12 3C12.4649 3 12.6974 3 12.8882 3.05111C13.4058 3.1898 13.8102 3.59414 "
                 "13.9489 4.11179C14 4.30253 14 4.53501 14 4.99998V11.5002C15.7552 11.5029 16.6507 11.542 16.9209 "
                 "12.1135C16.9315 12.1359 16.9413 12.1586 16.9504 12.1817Z", 1.5, True),
        ("path", "M5.00006 21H19.0001", 1.5, True),
    ],
    # Desk Cat's own icons for the AI chat, drawn in the same 24 px, 1.5 px-stroke style (not from Hugeicons).
    "sparkles": [
        ("path", "M15 2L15.6 4.9C15.9 6.4 17.1 7.6 18.6 7.9L21.5 8.5L18.6 9.1C17.1 9.4 15.9 10.6 15.6 12.1L15 15"
                 "L14.4 12.1C14.1 10.6 12.9 9.4 11.4 9.1L8.5 8.5L11.4 7.9C12.9 7.6 14.1 6.4 14.4 4.9Z", 1.5, True),
        ("path", "M7 12L7.4 14.1C7.6 15.1 8.4 15.9 9.4 16.1L11.5 16.5L9.4 16.9C8.4 17.1 7.6 17.9 7.4 18.9L7 21"
                 "L6.6 18.9C6.4 17.9 5.6 17.1 4.6 16.9L2.5 16.5L4.6 16.1C5.6 15.9 6.4 15.1 6.6 14.1Z", 1.5, True),
    ],
    "terminal": [
        ("path", "M2.5 12C2.5 7.52 2.5 5.28 3.89 3.89C5.28 2.5 7.52 2.5 12 2.5C16.48 2.5 18.72 2.5 20.11 3.89"
                 "C21.5 5.28 21.5 7.52 21.5 12C21.5 16.48 21.5 18.72 20.11 20.11C18.72 21.5 16.48 21.5 12 21.5"
                 "C7.52 21.5 5.28 21.5 3.89 20.11C2.5 18.72 2.5 16.48 2.5 12Z", 1.5, True),
        ("path", "M7 9L10 12L7 15", 1.5, True),
        ("path", "M13 15.75H17", 1.5, True),
    ],
    "chip": [
        ("path", "M5 10C5 7.64 5 6.46 5.73 5.73C6.46 5 7.64 5 10 5H14C16.36 5 17.54 5 18.27 5.73C19 6.46 19 7.64 "
                 "19 10V14C19 16.36 19 17.54 18.27 18.27C17.54 19 16.36 19 14 19H10C7.64 19 6.46 19 5.73 18.27"
                 "C5 17.54 5 16.36 5 14Z", 1.5, True),
        ("path", "M9.5 9.5H14.5V14.5H9.5Z", 1.5, True),
        ("path", "M9 2V5M15 2V5M9 19V22M15 19V22M2 9H5M2 15H5M19 9H22M19 15H22", 1.5, True),
    ],
    "arrow-up": [
        ("path", "M12 19V5", 2.0, True),
        ("path", "M6 11L12 5L18 11", 2.0, True),
    ],
    "copy": [
        ("path", "M9 11.5C9 9.86 9 9.04 9.44 8.49C9.53 8.38 9.63 8.28 9.74 8.19C10.29 7.75 11.11 7.75 12.75 7.75"
                 "H16.25C17.89 7.75 18.71 7.75 19.26 8.19C19.37 8.28 19.47 8.38 19.56 8.49C20 9.04 20 9.86 20 11.5"
                 "V16.25C20 17.89 20 18.71 19.56 19.26C19.47 19.37 19.37 19.47 19.26 19.56C18.71 20 17.89 20 16.25 20"
                 "H12.75C11.11 20 10.29 20 9.74 19.56C9.63 19.47 9.53 19.37 9.44 19.26C9 18.71 9 17.89 9 16.25Z",
         1.5, True),
        ("path", "M15 7.75C15 5.55 15 4.45 14.32 3.83C13.64 3.2 12.56 3.2 10.4 3.2H8.6C6.44 3.2 5.36 3.2 4.68 3.83"
                 "C4 4.45 4 5.55 4 7.75V10.25C4 12.45 4 13.55 4.68 14.17C5.36 14.8 6.44 14.8 8.6 14.8H9", 1.5, True),
    ],
}
ALIASES = {"CatIcon": "cat", "InformationCircleIcon": "information-circle", "info": "information-circle",
           "PaintBoardIcon": "paint-board", "paint": "paint-board", "look": "paint-board",
           "PawPrintIcon": "paw-print", "paw": "paw-print", "behaviour": "paw-print", "about": "information-circle",
           "Download04Icon": "download-04", "updates": "download-04", "ai": "sparkles", "SparklesIcon": "sparkles"}
NAMES = tuple(ICONS)
VIEWBOX = 24.0

# ------------------------------------------------------------------ SVG path -> polylines
_TOK = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TOL = 0.02                     # flattening tolerance in viewBox units (24 units = icon size)


def _cubic(p0, p1, p2, p3):
    ln = math.dist(p0, p1) + math.dist(p1, p2) + math.dist(p2, p3)
    n = max(2, int(math.ceil(math.sqrt(ln / _TOL))))
    out = []
    for i in range(1, n + 1):
        u = i / n
        a, b, c, e = (1 - u) ** 3, 3 * (1 - u) ** 2 * u, 3 * (1 - u) * u ** 2, u ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + e * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + e * p3[1]))
    return out


def _arc(p0, rx, ry, phi, large, sweep, p1):
    """SVG elliptical arc, endpoint -> centre parameterisation (SVG 1.1 implementation notes F.6.5)."""
    if p0 == p1:
        return []
    if rx == 0 or ry == 0:
        return [p1]
    phi = math.radians(phi)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x1, y1 = cp * dx + sp * dy, -sp * dx + cp * dy
    rx, ry = abs(rx), abs(ry)
    lam = x1 * x1 / (rx * rx) + y1 * y1 / (ry * ry)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    co = math.sqrt(max(0.0, (rx * rx * ry * ry - den) / den)) if den else 0.0
    if large == sweep:
        co = -co
    cx1, cy1 = co * rx * y1 / ry, -co * ry * x1 / rx
    cx = cp * cx1 - sp * cy1 + (p0[0] + p1[0]) / 2
    cy = sp * cx1 + cp * cy1 + (p0[1] + p1[1]) / 2

    def ang(ux, uy, vx, vy):
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
    t1 = ang(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    dt = ang((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(2, int(math.ceil(abs(dt) / (2 * math.acos(max(-1.0, 1 - _TOL / max(rx, ry)))))))
    out = []
    for i in range(1, n + 1):
        t = t1 + dt * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cp * x - sp * y + cx, sp * x + cp * y + cy))
    out[-1] = p1
    return out


def path_polylines(d):
    """Flatten an SVG path string into [(points, closed)] in viewBox units."""
    toks = _TOK.findall(d)
    i, cmd = 0, None
    cur = start = (0.0, 0.0)
    last_c = last_q = None
    subs, pts = [], []

    def num():
        nonlocal i
        v = float(toks[i])
        i += 1
        return v

    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]
            i += 1
            if cmd in "Zz":
                if pts:
                    subs.append((pts, True))
                pts, cur, last_c, last_q = [], start, None, None
                continue
        elif cmd is None:
            raise ValueError("path data must start with a command")
        rel = cmd.islower()
        C = cmd.upper()
        ox, oy = cur if rel else (0.0, 0.0)
        if C == "M":
            if pts:
                subs.append((pts, False))
            cur = start = (ox + num(), oy + num())
            pts = [cur]
            cmd = "l" if rel else "L"                   # extra pairs after M are line-tos
            last_c = last_q = None
            continue
        if not pts:                                     # drawing after Z starts a new subpath at the start point
            pts = [cur]
        if C == "L":
            cur = (ox + num(), oy + num())
            pts.append(cur)
            last_c = last_q = None
        elif C == "H":
            cur = ((cur[0] if rel else 0.0) + num(), cur[1])
            pts.append(cur)
            last_c = last_q = None
        elif C == "V":
            cur = (cur[0], (cur[1] if rel else 0.0) + num())
            pts.append(cur)
            last_c = last_q = None
        elif C in "CS":
            if C == "C":
                p1 = (ox + num(), oy + num())
            else:
                p1 = (2 * cur[0] - last_c[0], 2 * cur[1] - last_c[1]) if last_c else cur
            p2 = (ox + num(), oy + num())
            p3 = (ox + num(), oy + num())
            pts += _cubic(cur, p1, p2, p3)
            cur, last_c, last_q = p3, p2, None
        elif C in "QT":
            if C == "Q":
                q = (ox + num(), oy + num())
            else:
                q = (2 * cur[0] - last_q[0], 2 * cur[1] - last_q[1]) if last_q else cur
            p3 = (ox + num(), oy + num())
            p1 = (cur[0] + 2 / 3 * (q[0] - cur[0]), cur[1] + 2 / 3 * (q[1] - cur[1]))
            p2 = (p3[0] + 2 / 3 * (q[0] - p3[0]), p3[1] + 2 / 3 * (q[1] - p3[1]))
            pts += _cubic(cur, p1, p2, p3)
            cur, last_q, last_c = p3, q, None
        elif C == "A":
            rx, ry, phi, la, sw = num(), num(), num(), num(), num()
            p3 = (ox + num(), oy + num())
            pts += _arc(cur, rx, ry, phi, int(la), int(sw), p3)
            cur = p3
            last_c = last_q = None
        else:
            raise ValueError(f"unsupported path command {cmd!r}")
    if pts:
        subs.append((pts, False))
    return subs


def _circle_polyline(cx, cy, r, m):
    if m:
        a, b, c, d, e, f = m
        cx, cy = a * cx + c * cy + e, b * cx + d * cy + f
        r *= math.sqrt(abs(a * d - b * c))
    n = max(12, int(math.ceil(math.pi / math.acos(max(-1.0, 1 - _TOL / r)))))
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


# ------------------------------------------------------------------ rasteriser
def _stroke(draw, pts, closed, r, round_caps, s):
    P = [(x * s, y * s) for x, y in pts]
    if closed and P[0] != P[-1]:
        P.append(P[0])
    for (x0, y0), (x1, y1) in zip(P, P[1:]):
        L = math.hypot(x1 - x0, y1 - y0)
        if L < 1e-9:
            continue
        nx, ny = -(y1 - y0) / L * r, (x1 - x0) / L * r
        draw.polygon([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], fill=255)
    joints = P if (closed or round_caps) else P[1:-1]
    if len(P) == 1:                                     # a lone point: only round caps show it
        joints = P if round_caps else []
    for x, y in joints:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=255)


_MASKS = OrderedDict()
_MASK_LIMIT = 64


def _mask(name, px, stroke_scale):
    key = (name, px, stroke_scale)
    hit = _MASKS.get(key)
    if hit is not None:
        _MASKS.move_to_end(key)
        return hit
    ss = 8 if px < 32 else 4                          # supersample: >= 128 px canvas for small icons
    s = px * ss / VIEWBOX
    m = Image.new("L", (px * ss, px * ss), 0)
    d = ImageDraw.Draw(m)
    for el in ICONS[name]:
        if el[0] == "path":
            _, data, width, round_caps = el
            r = width * stroke_scale * s / 2
            for pts, closed in path_polylines(data):
                _stroke(d, pts, closed, r, round_caps, s)
        else:
            _, cx, cy, rad, width, tf = el
            _stroke(d, _circle_polyline(cx, cy, rad, tf), True, width * stroke_scale * s / 2, True, s)
    m = m.reduce(ss)
    _MASKS[key] = m
    while len(_MASKS) > _MASK_LIMIT:
        _MASKS.popitem(last=False)
    return m


def _rgba(color):
    if isinstance(color, str):
        h = color.lstrip("#")
        if len(h) in (3, 4):
            h = "".join(ch * 2 for ch in h)
        vals = tuple(int(h[i:i + 2], 16) for i in range(0, len(h), 2))
    else:
        vals = tuple(int(v) for v in color)
    if len(vals) == 3:
        vals += (255,)
    if len(vals) != 4:
        raise ValueError(f"bad colour {color!r}")
    return vals


def icon(name, px, color, stroke_scale=1.0):
    """Render a bundled icon as a px x px RGBA image (straight alpha) in one colour.
    name: one of NAMES or an alias ("CatIcon", "paw", "info", ...); color: (r, g, b[, a]) or "#rrggbb[aa]";
    stroke_scale: multiplies the 1.5-unit stroke (e.g. 1.2 for a bolder selected state)."""
    name = ALIASES.get(name, name)
    if name not in ICONS:
        raise KeyError(f"unknown icon {name!r}; known: {', '.join(NAMES)}")
    px = int(px)
    if px < 1:
        raise ValueError("px must be >= 1")
    r, g, b, a = _rgba(color)
    m = _mask(name, px, float(stroke_scale))
    if a != 255:
        m = m.point(lambda v: v * a // 255)
    out = Image.new("RGBA", m.size, (r, g, b, 0))
    out.putalpha(m)
    return out


LICENSE_HUGEICONS = """MIT License

Copyright (c) 2025 Hugeicons

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

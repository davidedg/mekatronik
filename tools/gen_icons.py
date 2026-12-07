"""Generate the icons in linux/icons/hicolor: the keycap with the circuit M, in several themes.

There is no SVG to edit by hand: the keycap is projected from 3D here and the M and its traces are
drawn on its faces, so every theme shares the drawing. Up to 64 pixels (the tray) the keycap is seen from
the front with a single-stroke M ending in two pads, its lines on the pixel grid, also at twice the size
(the @2 folders, for HiDPI); 128 and up is the full drawing (seen from the corner, outlined M, all the
traces, glow). The scalable SVG is the 64 drawing: trays and task bars ask for in-between sizes (28, 40...),
where the full drawing is a blur.

Icons (APP = Mekatronik, the application id), the tray ones named after the setting that picks them:
    APP              application icon: light line drawing on a dark tile
    APP-default      tray, drawn by Plasma in the panel's text colour (ColorScheme-Text), elsewhere in light
                     lines (most other panels are dark): SVG only
    APP-darktheme    tray, light lines, for a dark theme
    APP-brighttheme  tray, dark lines, for a bright theme
    APP-electronic1  tray, black keycap with blue and red traces

Needs rsvg-convert (librsvg):
    python3 -I tools/gen_icons.py [--out DIR]

windows/Mekatronik.ico (the icon of the Windows programs and of their installer) is made of the application
icon's PNG files; alone, without rsvg-convert:
    python3 -I tools/gen_icons.py --ico
"""
import argparse
import math
import pathlib
import struct
import subprocess

APP = "Mekatronik"
SIZES = (16, 22, 24, 32, 48, 64, 128, 256)
SMALL = (16, 22, 24, 32, 48, 64)  # seen from the front, on the pixel grid
LIGHT, DARK = "#e3e7ec", "#232629"  # the lines of the line drawings
OUT = pathlib.Path(__file__).resolve().parent.parent / "linux" / "icons" / "hicolor"
ICO = pathlib.Path(__file__).resolve().parent.parent / "windows" / f"{APP}.ico"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
# line widths in pixels: outline, marks, pad radius (on the pixel grid: whole widths, pads centred like the marks)
WIDTHS = {16: (1, 1, 1.5), 22: (1, 2, 2), 24: (1, 2, 2), 32: (2, 3, 2.5), 48: (2, 3, 3.5), 64: (3, 4, 4),
          128: (4.0, 3.5, 4.5), 256: (6.0, 5.0, 6.5)}

# The M and the traces, on the top face (u right, v back), the right face (s back, t up) and the front
# face (s right, t up); u, v, s -1..1 across a face, t 0..1. A trace may run over an edge onto the next face.
# A mark is (tone, closed, points, pad at the start, pad at the end); the tone picks a colour in two-colour
# themes.
M_OUTLINE = [(-0.76, -0.62), (-0.76, 0.50), (-0.50, 0.50), (-0.13, 0.02), (0.24, 0.50), (0.50, 0.50),
             (0.50, -0.62), (0.26, -0.62), (0.26, 0.10), (-0.13, -0.40), (-0.52, 0.10), (-0.52, -0.62)]
FULL = [
    (0, True, [("top", u, v) for u, v in M_OUTLINE], False, False),
    (1, False, [("top", 0.50, 0.32), ("top", 0.66, 0.32)], False, True),
    (1, False, [("top", 0.50, -0.24), ("top", 0.72, -0.24)], False, True),
    (0, False, [("top", 0.38, -0.62), ("top", 0.38, -0.80)], False, True),
    (0, False, [("top", 0.50, 0.14), ("top", 1.0, 0.14), ("right", 0.14, 0.64), ("right", -0.08, 0.48),
                ("right", -0.08, 0.06)], False, False),
    (1, False, [("top", 0.50, 0.00), ("top", 1.0, 0.00), ("right", 0.00, 0.70), ("right", -0.24, 0.52),
                ("right", -0.24, 0.06)], False, False),
    (0, False, [("top", 0.82, 0.66), ("top", 1.0, 0.66), ("right", 0.66, 0.80), ("right", 0.66, 0.50)], True, True),
    (1, False, [("right", 0.34, 0.24)], False, True),
]
FRONT = [(0, False, [("top", -0.64, -0.50), ("top", -0.64, 0.62), ("top", 0.0, -0.04), ("top", 0.64, 0.62),
                     ("top", 0.64, -0.50)], True, True)]

CORNERS = ((1, -1, -90), (1, 1, 0), (-1, 1, 90), (-1, -1, 180))  # front-right, back-right, back-left, front-left
ARC = 6  # segments per rounded corner


class View:
    """Orthographic view, turned by theta about the vertical axis, seen from phi above the horizon.
    x right, y back, z up; on screen y goes down."""

    def __init__(self, theta, phi):
        t, p = math.radians(theta), math.radians(phi)
        self.ct, self.st, self.cp, self.sp = math.cos(t), math.sin(t), math.cos(p), math.sin(p)
        self.eye = (self.st * self.cp, -self.ct * self.cp, self.sp)  # towards the viewer

    def __call__(self, x, y, z):
        depth = -x * self.st + y * self.ct
        return x * self.ct + y * self.st, -(z * self.cp + depth * self.sp)

    def sees(self, normal):
        return sum(a * b for a, b in zip(normal, self.eye)) > 0


class Slab:
    """A frustum with rounded square ends: half side h0 at height z0, h1 at z1, corner radii r0, r1."""

    def __init__(self, view, z0, z1, h0, h1, r0, r1):
        self.view, self.z0, self.z1, self.h0, self.h1, self.r0, self.r1 = view, z0, z1, h0, h1, r0, r1

    def ring(self, top):
        h, r, z = (self.h1, self.r1, self.z1) if top else (self.h0, self.r0, self.z0)
        pts = []
        for sx, sy, a0 in CORNERS:
            cx, cy = sx * (h - r), sy * (h - r)
            for i in range(ARC + 1):
                a = math.radians(a0 + 90 * i / ARC)
                pts.append(self.view(cx + r * math.cos(a), cy + r * math.sin(a), z))
        return pts

    def at(self, face, a, b):
        if face == "top":
            return self.view(a * self.h1, b * self.h1, self.z1)
        h = self.h0 + (self.h1 - self.h0) * b
        z = self.z0 + (self.z1 - self.z0) * b
        if face == "front":
            return self.view(a * h, -h, z)
        return self.view(h, a * h, z)

    def visible(self, face):
        slope, height = self.h0 - self.h1, self.z1 - self.z0
        return self.view.sees({"front": (0, -height, slope), "right": (height, 0, slope),
                               "left": (-height, 0, slope)}[face])

    def outline(self):
        """The silhouette, the part of it below the top face, the top face, and the corner edges inside
        the silhouette (between two visible faces) as (top, bottom, the face on the right of the edge)."""
        top, bottom = self.ring(True), self.ring(False)
        hull = convex_hull([(p, True) for p in top] + [(p, False) for p in bottom])
        n = len(hull)
        k = next(i for i in range(n) if hull[i][1] and not hull[(i + 1) % n][1])
        skirt = [hull[k][0]]
        while True:
            k += 1
            skirt.append(hull[k % n][0])
            if hull[k % n][1]:
                break
        edges = []
        for corner, left, right in ((3, "left", "front"), (0, "front", "right")):
            if self.visible(left) and self.visible(right):
                i = corner * (ARC + 1) + ARC // 2
                edges.append((top[i], bottom[i], right))
        return [p for p, _ in hull], skirt, top, edges


def convex_hull(tagged):
    pts = sorted(tagged, key=lambda pt: pt[0])

    def cross(o, a, b):
        return (a[0][0] - o[0][0]) * (b[0][1] - o[0][1]) - (a[0][1] - o[0][1]) * (b[0][0] - o[0][0])

    lower, upper = [], []
    for chain, seq in ((lower, pts), (upper, reversed(pts))):
        for p in seq:
            while len(chain) >= 2 and cross(chain[-2], chain[-1], p) <= 0:
                chain.pop()
            chain.append(p)
    return lower[:-1] + upper[:-1]


class Fit:
    """Projected units -> canvas pixels: the points fill the canvas but for the margin, centred."""

    def __init__(self, points, size, margin):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        self.s = (size - 2 * margin) / max(w, h)
        self.ox = (size - self.s * w) / 2 - self.s * min(xs)
        self.oy = (size - self.s * h) / 2 - self.s * min(ys)

    def __call__(self, p):
        return self.ox + self.s * p[0], self.oy + self.s * p[1]


class Svg:
    def __init__(self, size):
        self.size, self.defs, self.body, self.ids = size, [], [], 0

    def id(self, stem):
        self.ids += 1
        return f"{stem}{self.ids}"

    def add(self, tag, **attrs):
        self.body.append(f"<{tag} " + " ".join(f'{k.rstrip("_").replace("_", "-")}="{v}"'
                                               for k, v in attrs.items()) + "/>")

    def gradient(self, stops, y1, y2):
        gid = self.id("g")
        st = "".join(f'<stop offset="{o}" stop-color="{c}"/>' for o, c in stops)
        self.defs.append(f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="0" y1="{y1:.2f}" x2="0" '
                         f'y2="{y2:.2f}">{st}</linearGradient>')
        return f"url(#{gid})"

    def clip(self, d):
        cid = self.id("c")
        self.defs.append(f'<clipPath id="{cid}"><path d="{d}"/></clipPath>')
        return f"url(#{cid})"

    def blur(self, deviation):
        fid = self.id("f")
        self.defs.append(f'<filter id="{fid}" x="-50%" y="-50%" width="200%" height="200%">'
                         f'<feGaussianBlur stdDeviation="{deviation:.2f}"/></filter>')
        return f"url(#{fid})"

    def text(self, style=""):
        defs = f"<defs>{''.join(self.defs)}</defs>" if self.defs else ""
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.size}" height="{self.size}" '
                f'viewBox="0 0 {self.size} {self.size}">{style}{defs}{"".join(self.body)}</svg>\n')


def path(points, fit, closed=False, width=None):
    """With a width, the points go on the pixel grid where a line that wide is sharp."""
    pts = map(fit, points) if width is None else (snap(p, width) for p in map(fit, points))
    d = "M" + " L".join(f"{x:.2f},{y:.2f}" for x, y in pts)
    return d + " Z" if closed else d


def snap(p, width):
    off = 0.5 if round(width) % 2 else 0.0
    return tuple(round(v - off) + off for v in p)


def half_plane(fit, a, b, right):
    """A polygon covering the canvas on the right or the left of the line from a down to b."""
    a, b = fit(a), fit(b)
    dx, dy = b[0] - a[0], b[1] - a[1]
    far = 1000 / math.hypot(dx, dy)
    dx, dy = dx * far, dy * far
    nx, ny = (dy, -dx) if right else (-dy, dx)
    pts = [(a[0] - dx, a[1] - dy), (b[0] + dx, b[1] + dy), (b[0] + dx + nx, b[1] + dy + ny),
           (a[0] - dx + nx, a[1] - dy + ny)]
    return "M" + " L".join(f"{x:.2f},{y:.2f}" for x, y in pts) + " Z"


# Keycap shapes: corner on for the line drawing (the mono mockup), from the front-right for the solid one,
# straight from the front for the small sizes.
LINE_VIEW, SOLID_VIEW, FRONT_VIEW = View(45, 38), View(28, 40), View(0, 50)


def keycap(view, small):
    if small:
        return Slab(view, 0, 0.42, 0.5, 0.40, 0.06, 0.07)
    return Slab(view, 0, 0.56, 0.5, 0.36, 0.07, 0.06)


def marks(slab, small):
    """The M and the traces as (tone, closed, screen points); the pads as (tone, screen point)."""
    lines, pads = [], []
    for tone, closed, pts, start, end in FRONT if small else FULL:
        pts = [slab.at(*p) for p in pts]
        if len(pts) > 1:
            lines.append((tone, closed, pts))
        pads += [(tone, pts[0])] * start + [(tone, pts[-1])] * end
    return lines, pads


def draw_lines(svg, size, colour, margin=None, cls=None):
    """The line drawing (outline, M, traces, ring pads) in one colour."""
    small = size in SMALL
    slab = keycap(FRONT_VIEW if small else LINE_VIEW, small)
    hull, skirt, top, edges = slab.outline()
    fit = Fit(hull, size, margin if margin is not None else size * 0.04)
    wide, thin, radius = WIDTHS[size]
    common = {"fill": "none", "stroke": colour, "stroke_linejoin": "round", "stroke_linecap": "round"}
    if cls:
        common["class_"] = cls
    d = [path(top, fit, True, wide if small else None), path(skirt, fit, False, wide if small else None)]
    if not small:  # too close to the outline when small
        d += [path(e[:2], fit) for e in edges]
    svg.add("path", d=" ".join(d), stroke_width=wide, **common)
    lines, pads = marks(slab, small)
    svg.add("path", d=" ".join(path(pts, fit, closed, thin if small else None) for _, closed, pts in lines),
            stroke_width=thin, **common)
    for _, p in pads:
        x, y = snap(fit(p), thin) if small else fit(p)
        if small:  # too small for a ring
            svg.add("circle", cx=f"{x:.2f}", cy=f"{y:.2f}", r=f"{radius:.2f}", fill=colour,
                    **({"class_": cls} if cls else {}))
        else:
            svg.add("circle", cx=f"{x:.2f}", cy=f"{y:.2f}", r=f"{radius:.2f}", stroke_width=thin * 0.8, **common)


def app_icon(size):
    svg = Svg(size)
    m = size * 0.04
    svg.add("rect", x=m, y=m, width=size - 2 * m, height=size - 2 * m, rx=size * 0.16,
            fill=svg.gradient([(0, "#2a2b2f"), (1, "#141517")], m, size - m), stroke="#3a3c41",
            stroke_width=max(1.0, size / 128))
    draw_lines(svg, size, "#dfe4ea", margin=size * (0.12 if size in SMALL else 0.11))
    return svg.text()


def mono_icon(size, colour):
    svg = Svg(size)
    if colour:
        draw_lines(svg, size, colour)
        return svg.text()
    draw_lines(svg, size, "currentColor", cls="ColorScheme-Text")
    return svg.text(f'<style type="text/css" id="current-color-scheme">.ColorScheme-Text {{ color:{LIGHT}; }}</style>')


def glow(svg, d, colour, width, deviation, opacity=1.0):
    svg.add("path", d=d, fill="none", stroke=colour, stroke_width=f"{width:.2f}", stroke_linejoin="round",
            stroke_linecap="round", stroke_opacity=opacity, filter=svg.blur(deviation))


def body(svg, fit, slab, theme, size):
    """The keycap: the sides from the theme's gradient, the side faces shaded, the top face."""
    small = size in SMALL
    grid = 2 if small else None  # sharp edges
    hull, skirt, top, edges = slab.outline()
    ys = [fit(p)[1] for p in hull]
    outline = path(hull, fit, True, grid)
    svg.body.append(f'<g clip-path="{svg.clip(outline)}">')
    svg.add("path", d=outline, fill=svg.gradient(theme["side"], min(ys), max(ys)))
    for a, b, face in edges:
        if face == "right":
            svg.add("path", d=half_plane(fit, a, b, True), fill="#000", fill_opacity=theme.get("shade", 0.3))
        else:  # front face right of a left face: the left face is the darker one
            svg.add("path", d=half_plane(fit, a, b, False), fill="#000", fill_opacity=theme.get("shade", 0.3) / 2)
    svg.body.append("</g>")
    if grid and "contour" in theme:  # a dark keycap must not vanish on a dark panel
        svg.add("path", d=path(hull, fit, True, 1), fill="none", stroke=theme["contour"], stroke_width=1,
                stroke_linejoin="round")
    tys = [fit(p)[1] for p in top]
    svg.add("path", d=path(top, fit, True, grid), fill=svg.gradient(theme["top"], min(tys), max(tys)))
    if "edge" in theme:
        width = max(1.0, size / 96)
        svg.add("path", d=path(top, fit, True, width if grid else None), fill="none", stroke=theme["edge"],
                stroke_width=f"{width:.2f}", stroke_opacity=0.6)


def colour_icon(size, theme):
    svg = Svg(size)
    small = size in SMALL
    slab = keycap(FRONT_VIEW if small else SOLID_VIEW, small)
    fit = Fit(slab.outline()[0], size, size * 0.04)
    body(svg, fit, slab, theme, size)
    lines, pads = marks(slab, small)
    wide, thin, radius = WIDTHS[size]
    tones = theme["lines"]
    for tone in sorted({t for t, _, _ in lines}):
        d = " ".join(path(pts, fit, closed, thin if small else None) for t, closed, pts in lines if t == tone)
        line = tones[tone % len(tones)]
        if "groove" in theme and not small:
            svg.add("path", d=d, fill="none", stroke=theme["groove"], stroke_width=f"{thin * 1.8:.2f}",
                    stroke_linejoin="round", stroke_linecap="round")
        if theme.get("glow") and not small:
            glow(svg, d, line, thin * 1.6, size / 64, 0.9)
        core = 1 if small else theme.get("core", 1)
        svg.add("path", d=d, fill="none", stroke=line, stroke_width=f"{thin * core:.2f}", stroke_linejoin="round",
                stroke_linecap="round")
    for tone, p in pads:
        x, y = snap(fit(p), thin) if small else fit(p)
        line = tones[tone % len(tones)]
        if small:
            svg.add("circle", cx=f"{x:.2f}", cy=f"{y:.2f}", r=f"{radius:.2f}", fill=line)
            continue
        svg.add("circle", cx=f"{x:.2f}", cy=f"{y:.2f}", r=f"{radius * 1.6:.2f}", fill=line, fill_opacity=0.8,
                filter=svg.blur(size / 90))
        svg.add("circle", cx=f"{x:.2f}", cy=f"{y:.2f}", r=f"{radius * 0.6:.2f}", fill=theme["dots"])
    return svg.text()


THEMES = {
    # black keycap, blue and red neon traces (the mockup's "Red Current 4")
    "electronic1": {"side": [(0, "#2c2d32"), (1, "#141518")], "top": [(0, "#5a5c62"), (1, "#3e4045")],
                    "edge": "#787a80", "contour": "#5a5c63", "groove": "#18191c", "lines": ["#46a3ff", "#ff3d55"],
                    "core": 0.6, "glow": True, "dots": "#e6f2ff"},
}


def icons():
    """name -> size -> SVG text."""
    out = {APP: {s: app_icon(s) for s in SIZES},
           f"{APP}-default": {s: mono_icon(s, None) for s in SIZES},
           f"{APP}-darktheme": {s: mono_icon(s, LIGHT) for s in SIZES},
           f"{APP}-brighttheme": {s: mono_icon(s, DARK) for s in SIZES}}
    for name, theme in THEMES.items():
        out[f"{APP}-{name}"] = {s: colour_icon(s, theme) for s in SIZES}
    return out


def ico(folder, out):
    """The application icon's PNG files as one .ico (PNG entries: Windows Vista and later)."""
    images = [(size, (folder / f"{size}x{size}" / "apps" / f"{APP}.png").read_bytes()) for size in ICO_SIZES]
    offset = 6 + 16 * len(images)
    head = struct.pack("<HHH", 0, 1, len(images))
    for size, data in images:
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(head + b"".join(data for _, data in images))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=pathlib.Path, default=OUT)
    ap.add_argument("--ico", action="store_true", help=f"only write {ICO.name} from the PNG files there")
    a = ap.parse_args()
    if a.ico:
        ico(a.out, ICO)
        return
    for name, sizes in icons().items():
        scalable = a.out / "scalable" / "apps" / f"{name}.svg"
        scalable.parent.mkdir(parents=True, exist_ok=True)
        scalable.write_text(sizes[64])
        for size, text in sizes.items():
            for scale in (1, 2) if size in SMALL else (1,):
                folder = a.out / (f"{size}x{size}" + (f"@{scale}" if scale > 1 else "")) / "apps"
                folder.mkdir(parents=True, exist_ok=True)
                if name == f"{APP}-default":  # the desktop recolours SVGs only
                    (folder / f"{name}.svg").write_text(text)
                    continue
                subprocess.run(["rsvg-convert", "-w", str(size * scale), "-h", str(size * scale), "-o",
                                str(folder / f"{name}.png")], input=text.encode(), check=True)
    ico(a.out, ICO)


if __name__ == "__main__":
    main()

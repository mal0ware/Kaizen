# ruff: noqa
# Small drawing kit on top of engine.py. Text is converted to outlines, so the SVGs need no font.
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from engine import Doc, measure, wrap, fmt, esc


class Fig:
    def __init__(self, w, h, th, title, desc):
        self.d = Doc(w, h, title, desc); self.th = th; self.w, self.h = w, h
        self.n = 0

    def uid(self, p):
        self.n += 1
        return f'{p}{self.n}'

    def add(self, s):
        self.d.add(s)

    def t(self, x, y, s, face, size, fill, anchor='start', track=0.0, op=None):
        self.d.add(self.d.text(x, y, s, face, size, fill, anchor=anchor, track=track, opacity=op))

    def lines(self, x, y, text, face, size, fill, maxw, lh, anchor='start', op=None):
        ls = wrap(text, face, size, maxw)
        for i, l in enumerate(ls):
            self.t(x, y + i * lh, l, face, size, fill, anchor=anchor, op=op)
        return len(ls)

    def rect(self, x, y, w, h, fill='none', stroke=None, r=0, sw=1.5, op=None, dash=None, extra=''):
        s = f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" rx="{r}" fill="{fill}"'
        if stroke: s += f' stroke="{stroke}" stroke-width="{sw}"'
        if dash: s += f' stroke-dasharray="{dash}"'
        if op is not None: s += f' opacity="{op}"'
        self.add(s + extra + '/>')

    def circle(self, cx, cy, r, fill='none', stroke=None, sw=1.5, op=None, dash=None):
        s = f'<circle cx="{fmt(cx)}" cy="{fmt(cy)}" r="{fmt(r)}" fill="{fill}"'
        if stroke: s += f' stroke="{stroke}" stroke-width="{sw}"'
        if dash: s += f' stroke-dasharray="{dash}"'
        if op is not None: s += f' opacity="{op}"'
        self.add(s + '/>')

    def path(self, d, fill='none', stroke=None, sw=1.5, cap='round', op=None, dash=None):
        s = f'<path d="{d}" fill="{fill}"'
        if stroke: s += f' stroke="{stroke}" stroke-width="{sw}" stroke-linecap="{cap}" stroke-linejoin="round"'
        if dash: s += f' stroke-dasharray="{dash}"'
        if op is not None: s += f' opacity="{op}"'
        self.add(s + '/>')

    def arrow(self, x1, y1, x2, y2, color, sw=2.2, head=8, dash=None):
        import math
        a = math.atan2(y2 - y1, x2 - x1)
        ex, ey = x2 - math.cos(a) * 2, y2 - math.sin(a) * 2
        self.path(f'M{fmt(x1)} {fmt(y1)}L{fmt(ex)} {fmt(ey)}', stroke=color, sw=sw, dash=dash)
        for s in (0.45, -0.45):
            hx, hy = x2 - head * math.cos(a - s), y2 - head * math.sin(a - s)
            self.path(f'M{fmt(hx)} {fmt(hy)}L{fmt(x2)} {fmt(y2)}', stroke=color, sw=sw)

    def pill(self, x, y, w, h, label, fill, ink, face='G6', size=15, stroke=None):
        self.rect(x, y, w, h, fill=fill, stroke=stroke, r=h / 2, sw=1.2)
        self.t(x + w / 2, y + h / 2 + size * 0.34, label, face, size, ink, anchor='middle')

    def svg(self):
        return self.d.render()

# ruff: noqa
# Text-to-outline engine for the profile README images.
# Every letter in the images is a path, so they look the same on every machine
# and need no font on the reader's side. The faces are the ones mal0ss.com uses
# (Bricolage Grotesque, Martian Mono, Permanent Marker); this file only reads them.
import math, random
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer
from fontTools.pens.svgPathPen import SVGPathPen

import os
# Four font files: bricolage-display-latin.woff2, bricolage-latin.woff2, martian-mono-latin.woff2 and
# permanent-marker-latin.woff2. The site keeps them in site/public/fonts. Point MAL0_FONT_DIR at that
# folder, or copy the four files into tools/fonts.
FONT_DIR = os.environ.get("MAL0_FONT_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
if not os.path.isfile(os.path.join(FONT_DIR, "bricolage-latin.woff2")):
    raise SystemExit("Fonts not found in " + FONT_DIR + ". Set MAL0_FONT_DIR to the folder that holds the site's "
                     ".woff2 files (site/public/fonts in the portfolio repo), or copy them into tools/fonts.")

def fmt(v):
    s = f"{v:.2f}".rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s

class Face:
    def __init__(self, key, fname, wght=None):
        f = TTFont(f"{FONT_DIR}/{fname}")
        if wght is not None and 'fvar' in f:
            f = instancer.instantiateVariableFont(f, {'wght': wght}, inplace=False)
        self.key = key
        self.font = f
        self.upm = f['head'].unitsPerEm
        self.cmap = f.getBestCmap()
        self.gs = f.getGlyphSet()
        self.hmtx = f['hmtx'].metrics
        self.order = {g: i for i, g in enumerate(f.getGlyphOrder())}
        self.cap = getattr(f['OS/2'], 'sCapHeight', 700) or 700
        self._kc = {}
        self._subs = self._gpos_subs()
        self._kern = {}
        if 'kern' in f:
            for t in f['kern'].kernTables:
                if hasattr(t, 'kernTable'):
                    self._kern.update(t.kernTable)
        self._paths = {}

    def _gpos_subs(self):
        f = self.font
        if 'GPOS' not in f: return []
        g = f['GPOS'].table
        if not g.FeatureList: return []
        idx = set()
        for fr in g.FeatureList.FeatureRecord:
            if fr.FeatureTag == 'kern': idx.update(fr.Feature.LookupListIndex)
        out = []
        for li in sorted(idx):
            lk = g.LookupList.Lookup[li]
            sts = []
            for st in lk.SubTable:
                if type(st).__name__ == 'ExtensionPos': st = st.ExtSubTable
                if type(st).__name__ == 'PairPos':
                    sts.append((st, {n: i for i, n in enumerate(st.Coverage.glyphs)}))
            if sts: out.append(sts)
        return out

    def kern(self, l, r):
        k = (l, r)
        if k in self._kc: return self._kc[k]
        tot = self._kern.get(k, 0)
        for sts in self._subs:
            for st, cov in sts:
                if l not in cov: continue
                if st.Format == 1:
                    hit = False
                    for pvr in st.PairSet[cov[l]].PairValueRecord:
                        if pvr.SecondGlyph == r:
                            v = pvr.Value1
                            tot += (getattr(v, 'XAdvance', 0) or 0) if v else 0
                            hit = True; break
                    if hit: break
                else:
                    c1 = st.ClassDef1.classDefs.get(l, 0)
                    c2 = st.ClassDef2.classDefs.get(r, 0)
                    v = st.Class1Record[c1].Class2Record[c2].Value1
                    tot += (getattr(v, 'XAdvance', 0) or 0) if v else 0
                    break
        self._kc[k] = tot
        return tot

    def glyph(self, ch):
        g = self.cmap.get(ord(ch))
        if g is None: raise KeyError(f"{self.key}: no glyph for {ch!r}")
        return g

    def layout(self, s, track=0.0):
        """-> (advance in font units, [(glyphname, x)])"""
        x = 0; items = []; prev = None
        tr = track * self.upm
        for i, ch in enumerate(s):
            g = self.glyph(ch)
            if prev is not None: x += self.kern(prev, g) + tr
            items.append((g, x))
            x += self.hmtx[g][0]
            prev = g
        return x, items

    def path(self, g):
        if g not in self._paths:
            pen = SVGPathPen(self.gs, ntos=lambda v: fmt(v))
            self.gs[g].draw(pen)
            self._paths[g] = pen.getCommands()
        return self._paths[g]

FACES = {}
def faces():
    if not FACES:
        for key, fn, w in [
            ('D8', 'bricolage-display-latin.woff2', 800),
            ('D6', 'bricolage-display-latin.woff2', 600),
            ('G4', 'bricolage-latin.woff2', 400),
            ('G6', 'bricolage-latin.woff2', 600),
            ('M4', 'martian-mono-latin.woff2', 400),
            ('M6', 'martian-mono-latin.woff2', 650),
            ('PM', 'permanent-marker-latin.woff2', None),
        ]:
            FACES[key] = Face(key, fn, w)
    return FACES

def measure(s, face, size, track=0.0):
    F = faces()[face]
    adv, _ = F.layout(s, track)
    return adv * size / F.upm

def wrap(s, face, size, maxw, track=0.0):
    words = s.split(' '); lines = []; cur = ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if measure(t, face, size, track) <= maxw or not cur: cur = t
        else: lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines

class Doc:
    def __init__(self, w, h, title, desc):
        self.w, self.h, self.title, self.desc = w, h, title, desc
        self.used = {}      # id -> path d
        self.css = []
        self.defs = []
        self.body = []
        self._n = 0

    def uid(self, p='u'):
        self._n += 1
        return f"{p}{self._n}"

    def _reg(self, face, g):
        F = faces()[face]
        d = F.path(g)
        if not d: return None
        gid = f"{face}{F.order[g]}"
        self.used[gid] = d
        return gid

    def text(self, x, y, s, face, size, fill, anchor='start', track=0.0, opacity=None, extra=''):
        F = faces()[face]; sc = size / F.upm
        adv, items = F.layout(s, track)
        w = adv * sc
        if anchor == 'middle': x -= w / 2
        elif anchor == 'end': x -= w
        uses = []
        for g, xo in items:
            gid = self._reg(face, g)
            if gid:
                uses.append(f'<use xlink:href="#{gid}"' + (f' x="{fmt(xo)}"' if xo else '') + '/>')
        op = f' opacity="{opacity}"' if opacity is not None else ''
        return (f'<g transform="translate({fmt(x)} {fmt(y)}) scale({sc:.5f} -{sc:.5f})" fill="{fill}"{op}{extra}>'
                + ''.join(uses) + '</g>')

    def arc_text(self, cx, cy, r, s, face, size, fill, start_deg=-90, track=0.0, opacity=None):
        """text set clockwise around a circle, baseline on radius r, centred on start_deg"""
        F = faces()[face]; sc = size / F.upm
        adv, items = F.layout(s, track)
        total = adv * sc
        a0 = math.radians(start_deg) - (total / r) / 2
        out = []
        for g, xo in items:
            gid = self._reg(face, g)
            if not gid: continue
            gw = F.hmtx[g][0] * sc
            a = a0 + (xo * sc + gw / 2) / r
            deg = math.degrees(a) + 90
            px = cx + r * math.cos(a); py = cy + r * math.sin(a)
            out.append(f'<use xlink:href="#{gid}" transform="translate({fmt(px)} {fmt(py)}) rotate({fmt(deg)}) scale({sc:.5f} -{sc:.5f}) translate({fmt(-F.hmtx[g][0]/2)} 0)"/>')
        op = f' opacity="{opacity}"' if opacity is not None else ''
        return f'<g fill="{fill}"{op}>' + ''.join(out) + '</g>'

    def add(self, *parts):
        self.body.extend(parts)

    def render(self):
        defs = ''.join(f'<path id="{k}" d="{d}"/>' for k, d in sorted(self.used.items()))
        css = ''.join(self.css)
        if css:
            css += '@media (prefers-reduced-motion:reduce){*{animation:none!important}.mv{display:none}}'
        style = f'<style>{css}</style>' if css else ''
        return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" role="img" aria-labelledby="t d">'
                f'<title id="t">{esc(self.title)}</title><desc id="d">{esc(self.desc)}</desc>'
                f'{style}<defs>{defs}{"".join(self.defs)}</defs>' + ''.join(self.body) + '</svg>\n')

def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')

# ---------- shared drawing helpers ----------

def grain(w, h, n, color, seed, x0=0, y0=0, op=0.16):
    r = random.Random(seed)
    d = ''.join(f'M{fmt(x0 + r.random()*w)} {fmt(y0 + r.random()*h)}h{fmt(0.3 + r.random()*0.9)}' for _ in range(n))
    return f'<path d="{d}" stroke="{color}" stroke-width="0.9" stroke-linecap="round" fill="none" opacity="{op}"/>'

def sheet_path(x, y, w, h, r=3, ear=0, holes=()):
    """paper sheet, optional dog-ear at top right, optional punched holes (evenodd)"""
    x2, y2 = x + w, y + h
    if ear:
        d = (f'M{fmt(x+r)} {fmt(y)}H{fmt(x2-ear)}L{fmt(x2)} {fmt(y+ear)}V{fmt(y2-r)}'
             f'Q{fmt(x2)} {fmt(y2)} {fmt(x2-r)} {fmt(y2)}H{fmt(x+r)}Q{fmt(x)} {fmt(y2)} {fmt(x)} {fmt(y2-r)}'
             f'V{fmt(y+r)}Q{fmt(x)} {fmt(y)} {fmt(x+r)} {fmt(y)}Z')
    else:
        d = (f'M{fmt(x+r)} {fmt(y)}H{fmt(x2-r)}Q{fmt(x2)} {fmt(y)} {fmt(x2)} {fmt(y+r)}V{fmt(y2-r)}'
             f'Q{fmt(x2)} {fmt(y2)} {fmt(x2-r)} {fmt(y2)}H{fmt(x+r)}Q{fmt(x)} {fmt(y2)} {fmt(x)} {fmt(y2-r)}'
             f'V{fmt(y+r)}Q{fmt(x)} {fmt(y)} {fmt(x+r)} {fmt(y)}Z')
    for hx, hy, hr in holes:
        d += f'M{fmt(hx-hr)} {fmt(hy)}a{hr} {hr} 0 1 0 {2*hr} 0a{hr} {hr} 0 1 0 {-2*hr} 0Z'
    return d

def pencil_loop(cx, cy, rx, ry, seed, turns=1.12, start=200):
    """hand-drawn loop: a wobbly ellipse that overshoots its start. Returns path d."""
    r = random.Random(seed)
    n = 26
    pts = []
    wob = [r.uniform(-0.045, 0.045) for _ in range(n + 1)]
    for i in range(n + 1):
        t = i / n
        a = math.radians(start + 360 * turns * t)
        k = 1 + wob[i] + 0.05 * t
        pts.append((cx + rx * k * math.cos(a), cy + ry * k * math.sin(a) - 2.5 * t))
    # Catmull-Rom to cubic
    d = f'M{fmt(pts[0][0])} {fmt(pts[0][1])}'
    for i in range(len(pts) - 1):
        p0 = pts[max(i - 1, 0)]; p1 = pts[i]; p2 = pts[i + 1]; p3 = pts[min(i + 2, len(pts) - 1)]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d += f'C{fmt(c1[0])} {fmt(c1[1])} {fmt(c2[0])} {fmt(c2[1])} {fmt(p2[0])} {fmt(p2[1])}'
    return d

def barcode(x, y, w, h, seed, color, op=0.85):
    r = random.Random(seed)
    out = []; cx = x
    while cx < x + w - 1:
        bw = r.choice([0.8, 0.8, 1.4, 2.2])
        if cx + bw > x + w: break
        out.append(f'M{fmt(cx)} {fmt(y)}h{fmt(bw)}v{fmt(h)}h{fmt(-bw)}z')
        cx += bw + r.choice([0.9, 1.3, 2.0])
    return f'<path d="{"".join(out)}" fill="{color}" opacity="{op}"/>'

def arrow_ne(x, y, s, color, sw=1.4):
    """small north-east arrow, the 'opens elsewhere' mark"""
    return (f'<path d="M{fmt(x)} {fmt(y+s)}L{fmt(x+s)} {fmt(y)}M{fmt(x+s*0.35)} {fmt(y)}H{fmt(x+s)}V{fmt(y+s*0.65)}" '
            f'fill="none" stroke="{color}" stroke-width="{sw}" stroke-linecap="square"/>')

# ruff: noqa
# Draws the Kaizen README figures as paired light/dark SVGs. Every letter is an outline.
#   MAL0_FONT_DIR=<fonts folder> python tools/figures.py
# Numbers come from the repo's own files: evals/results/*.json and the README. Where a figure shows
# text from a session it says so in a caption. Nothing here is a screenshot.
import json, math, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from figkit import Fig, fmt, measure, wrap

ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, 'assets')
os.makedirs(OUT, exist_ok=True)

TH = {
 'dark': dict(bg='#0B1210', surf='#111B17', surf2='#17241F', stroke='#2A3D35', ink='#E9F0EB', ink2='#B3C2B9',
              ink3='#80948A', acc='#FF6A45', green='#5FD3A0', blue='#7FB5FF', amber='#FFC15E', onacc='#0B1210', grid='#1A2822'),
 'light': dict(bg='#F2F4EE', surf='#FBFCF8', surf2='#E6EAE0', stroke='#C4CCBD', ink='#14201B', ink2='#41524A',
               ink3='#6B7C73', acc='#D2381A', green='#16805A', blue='#2A62C4', amber='#B86E00', onacc='#FFFFFF', grid='#E3E8DD'),
}

def frame(f, th, x=0, y=0, w=None, h=None, r=22):
    w = w or f.w; h = h or f.h
    f.rect(x + 1, y + 1, w - 2, h - 2, fill=th['surf'], stroke=th['stroke'], r=r, sw=1.5)

def dots(f, th, x, y, w, h, step=28):
    d = ''
    for i in range(int(w // step) + 1):
        for j in range(int(h // step) + 1):
            d += f'M{fmt(x + i * step)} {fmt(y + j * step)}h1.4'
    f.path(d, stroke=th['grid'], sw=2.2, cap='round')

def seal(f, th, cx, cy, s, label='APPROVED', rot=-9):
    """a square hanko-style stamp, rotated"""
    k = s / 100.0
    f.add(f'<g transform="rotate({rot} {fmt(cx)} {fmt(cy)})">')
    f.rect(cx - 62 * k, cy - 34 * k, 124 * k, 68 * k, stroke=th['acc'], r=8 * k, sw=4 * k)
    f.rect(cx - 55 * k, cy - 27 * k, 110 * k, 54 * k, stroke=th['acc'], r=5 * k, sw=1.6 * k)
    f.t(cx, cy + 9 * k, label, 'M6', 20 * k, th['acc'], anchor='middle', track=0.04)
    f.add('</g>')

def box(f, th, x, y, w, h, title, sub=None, kind='plain', size=19):
    fill = th['surf2']; stroke = th['stroke']; tcol = th['ink']
    if kind == 'gate': fill = th['surf']; stroke = th['acc']
    if kind == 'tier': fill = th['surf']
    f.rect(x, y, w, h, fill=fill, stroke=stroke, r=12, sw=2 if kind == 'gate' else 1.4)
    if sub:
        f.t(x + w / 2, y + h / 2 - 2, title, 'G6', size, tcol, anchor='middle')
        n = f.lines(x + w / 2, y + h / 2 + 20, sub, 'G4', 14.5, th['ink3'], w - 24, 18, anchor='middle')
    else:
        f.t(x + w / 2, y + h / 2 + size * 0.34, title, 'G6', size, tcol, anchor='middle')

def head(f, th, x, y, s):
    f.t(x, y, s, 'M6', 13, th['ink3'], track=0.12)

# ------------------------------------------------------------------ hero
def hero(tid):
    th = TH[tid]
    f = Fig(1280, 430, th, 'Kaizen',
            'Kaizen, a personal AI agent. Below the title, a proposal card drawn from the mock-mode session in the README: '
            'an instinct proposal with confidence 0.40, "short answers, no preamble", with approve and reject buttons and an approved stamp. '
            'The picture is an illustration, not a screenshot.')
    frame(f, th, 0, 0, 1280, 400)
    dots(f, th, 40, 36, 1200, 330)
    f.t(72, 92, 'PERSONAL AI AGENT', 'M6', 15, th['acc'], track=0.16)
    f.t(68, 214, 'Kaizen', 'D8', 128, th['ink'], track=-0.02)
    f.t(72, 268, 'Learns how you like things.', 'G4', 29, th['ink'])
    f.t(72, 306, 'Asks before it changes itself.', 'G4', 29, th['ink'])
    # tiers
    f.t(72, 352, 'MODEL TIERS', 'M6', 12, th['ink3'], track=0.14)
    x = 196
    for i, (lab, col) in enumerate((('local', th['green']), ('cheap', th['blue']), ('frontier', th['amber']))):
        w = measure(lab, 'M4', 15) + 30
        f.rect(x, 336, w, 24, fill='none', stroke=col, r=12, sw=1.6)
        f.circle(x + 13, 348, 3.6, fill=col)
        f.t(x + 23, 353, lab, 'M4', 15, th['ink2'])
        x += w + 10
    # card
    cx, cy, cw, ch = 690, 46, 520, 296
    f.rect(cx + 6, cy + 8, cw, ch, fill=th['bg'], r=16, op=0.55)
    f.rect(cx, cy, cw, ch, fill=th['bg'], stroke=th['stroke'], r=16, sw=1.6)
    f.t(cx + 28, cy + 44, 'PROPOSAL  b348c2e1', 'M6', 14, th['ink3'], track=0.1)
    f.pill(cx + 28, cy + 62, 86, 26, 'instinct', 'none', th['ink2'], face='M4', size=14, stroke=th['stroke'])
    f.pill(cx + 124, cy + 62, 100, 26, 'conf 0.40', 'none', th['ink2'], face='M4', size=14, stroke=th['stroke'])
    f.t(cx + 28, cy + 140, 'short answers, no preamble', 'G6', 33, th['ink'])
    f.lines(cx + 28, cy + 176, 'why: Observed 1 time(s) in this session as a stated preference.', 'M4', 14, th['ink3'], cw - 56, 21)
    f.rect(cx + 28, cy + 230, 128, 40, fill=th['acc'], r=10)
    f.t(cx + 92, cy + 256, 'approve', 'G6', 18, th['onacc'], anchor='middle')
    f.rect(cx + 168, cy + 230, 110, 40, fill='none', stroke=th['stroke'], r=10, sw=1.6)
    f.t(cx + 223, cy + 256, 'reject', 'G6', 18, th['ink2'], anchor='middle')
    seal(f, th, cx + cw - 96, cy + 236, 96)
    f.t(640, 420, 'The text is from the mock-mode session in the README. This is an illustration, not a screenshot.', 'M4', 13, th['ink3'], anchor='middle')
    return f.svg()

# ------------------------------------------------------------------ meters
def meters(tid):
    th = TH[tid]
    f = Fig(1280, 190, th, 'Kaizen at a glance',
            '425 tests, 422 of which need no infrastructure. 55 scenario evals pass in CI with 1 known gap and 3 skipped. '
            'The routing classifier gets 45 of 49 held-out messages right against 31 for keyword rules. 14 decision records. MIT licence.')
    frame(f, th, 0, 0, 1280, 190)
    cells = [('TESTS', '425', '422 need no infrastructure', th['green']),
             ('SCENARIO EVALS', '55', 'pass in CI. 1 known gap, 3 skipped', th['green']),
             ('ROUTING', '45/49', 'held-out messages. Keyword rules: 31', th['blue']),
             ('DECISION RECORDS', '14', 'one file per settled choice', th['amber']),
             ('LICENCE', 'MIT', 'runs on your machine, not deployed', th['acc'])]
    cw = 1280 / 5
    for i, (a, b, c, col) in enumerate(cells):
        x = i * cw + 36
        if i: f.path(f'M{fmt(i * cw)} 30V160', stroke=th['stroke'], sw=1.2)
        f.t(x, 56, a, 'M6', 13, col, track=0.14)
        f.t(x - 3, 118, b, 'D8', 58, th['ink'], track=-0.02)
        f.lines(x, 146, c, 'G4', 14.5, th['ink3'], cw - 56, 19)
    return f.svg()

# ------------------------------------------------------------------ flow
def flow(tid):
    th = TH[tid]
    f = Fig(1280, 560, th, 'How a message moves through Kaizen',
            'Two lanes. Top lane, one turn: you write on the terminal, Discord or the web page. Likely credentials are redacted. '
            'The router picks a local, cheap or frontier model. A code check compares claims about you with stored facts. Then the reply goes out. '
            'Bottom lane, learning in the background: the scribe saves facts to memory and the curator turns stated preferences into proposals. '
            'Proposals wait in a queue until you approve them, and only then do they become traits and skills that reach the prompt.')
    frame(f, th, 0, 0, 1280, 560)
    head(f, th, 40, 50, 'ONE TURN')
    y = 78; h = 96
    xs = [40, 230, 410, 640, 850, 1060]
    ws = [150, 140, 190, 170, 160, 180]
    box(f, th, xs[0], y + 29, ws[0], 112, 'You', 'terminal, Discord or the web page')
    box(f, th, xs[1], y + 29, ws[1], 112, 'Redact', 'likely keys removed')
    box(f, th, xs[2], y + 29, ws[2], 112, 'Router', 'picks a tier, with a daily spend cap')
    # tiers stacked
    tiers = [('local', 'Ollama', th['green']), ('cheap', 'Anthropic', th['blue']), ('frontier', 'Anthropic or Claude Code', th['amber'])]
    for i, (a, b, col) in enumerate(tiers):
        ty = y + i * 60
        f.rect(xs[3], ty, ws[3], 50, fill=th['surf'], stroke=col, r=10, sw=1.8)
        f.t(xs[3] + 16, ty + 22, a, 'G6', 17, th['ink'])
        f.t(xs[3] + 16, ty + 40, b, 'G4', 12.5, th['ink3'])
    box(f, th, xs[4], y + 29, ws[4], 112, 'Fact check', 'claims about you, checked in code')
    box(f, th, xs[5], y + 29, ws[5], 112, 'Reply', 'with a note where it conflicts')
    mid = y + 85
    for a, b in ((0, 1), (1, 2), (4, 5)):
        f.arrow(xs[a] + ws[a] + 4, mid, xs[b] - 4, mid, th['ink3'], sw=2)
    f.path(f'M{xs[2] + ws[2] + 4} {mid}H{xs[2] + ws[2] + 24}', stroke=th['ink3'], sw=2)
    for i in range(3):
        ty = y + i * 60 + 25
        f.path(f'M{xs[2] + ws[2] + 24} {mid}V{ty}', stroke=th['ink3'], sw=2)
        f.arrow(xs[2] + ws[2] + 24, ty, xs[3] - 4, ty, th['ink3'], sw=2)
        f.path(f'M{xs[3] + ws[3] + 4} {ty}H{xs[3] + ws[3] + 22}V{mid}', stroke=th['ink3'], sw=2)
    f.arrow(xs[3] + ws[3] + 22, mid, xs[4] - 4, mid, th['ink3'], sw=2)
    # divider
    f.path('M40 300H1240', stroke=th['stroke'], sw=1.2, dash='3 7')
    head(f, th, 40, 336, 'LEARNING, IN THE BACKGROUND')
    y2 = 366
    box(f, th, 40, y2 - 6, 190, 72, 'Scribe', 'facts into memory')
    box(f, th, 40, y2 + 78, 190, 84, 'Curator', 'stated preferences become proposals')
    # merge to queue
    f.path(f'M234 {y2 + 34}H262V{y2 + 75}', stroke=th['ink3'], sw=2)
    f.path(f'M234 {y2 + 116}H262V{y2 + 75}', stroke=th['ink3'], sw=2)
    f.arrow(262, y2 + 75, 302, y2 + 75, th['ink3'], sw=2)
    box(f, th, 306, y2 + 36, 200, 78, 'Proposal queue', 'saved, survives restarts')
    f.t(406, y2 + 150, 'optional: scored on a local model first', 'G4', 13.5, th['ink3'], anchor='middle')
    # gate
    f.arrow(510, y2 + 75, 600, y2 + 75, th['ink3'], sw=2)
    gx = 612
    f.rect(gx, y2 - 6, 220, 168, fill=th['surf'], stroke=th['acc'], r=14, sw=2.4)
    f.t(gx + 110, y2 + 44, 'Your approval', 'G6', 24, th['acc'], anchor='middle')
    f.t(gx + 110, y2 + 74, '/approve or /reject', 'M4', 15, th['ink2'], anchor='middle')
    f.t(gx + 110, y2 + 108, 'Nothing applies without it.', 'G4', 15, th['ink3'], anchor='middle')
    f.t(gx + 110, y2 + 130, 'It cannot approve itself.', 'G4', 15, th['ink3'], anchor='middle')
    f.arrow(836, y2 + 75, 926, y2 + 75, th['acc'], sw=2.4)
    box(f, th, 930, y2 + 30, 310, 90, 'Traits and skills', 'saved on disk, added to the prompt of later turns')
    # return line up
    f.path(f'M1085 {y2 + 26}V314H505V236', stroke=th['acc'], sw=2, dash='2 6')
    f.arrow(505, 240, 505, 222, th['acc'], sw=2, head=9)
    f.t(520, 308, 'approved traits and skills reach the next turn', 'G4', 13.5, th['acc'])
    return f.svg()

# ------------------------------------------------------------------ surfaces / daemon
def daemon(tid):
    th = TH[tid]
    f = Fig(1280, 400, th, 'Kaizen surfaces and the daemon',
            'The terminal, the Discord bot and the web page attach to one daemon over HTTP. The daemon holds one memory, one set of traits, '
            'one approval queue and one owner conversation. Each surface can also run on its own with its own state when no daemon is up.')
    frame(f, th, 0, 0, 1280, 400)
    head(f, th, 40, 50, 'SURFACES')
    for i, (a, b) in enumerate((('Terminal', 'python -m kaizen'), ('Discord', 'DMs and server channels'), ('Web page', '127.0.0.1:8420'))):
        y = 72 + i * 84
        f.rect(40, y, 250, 68, fill=th['surf2'], stroke=th['stroke'], r=12, sw=1.4)
        f.t(62, y + 30, a, 'G6', 20, th['ink'])
        f.t(62, y + 53, b, 'M4', 13.5, th['ink3'])
        f.arrow(294, y + 34, 420, 180 + (i - 1) * 26, th['ink3'], sw=2)
    f.t(357, 336, 'HTTP, same machine', 'G4', 13.5, th['ink3'], anchor='middle')
    f.rect(424, 60, 816, 262, fill=th['surf'], stroke=th['green'], r=16, sw=2)
    f.t(452, 98, 'DAEMON', 'M6', 13, th['green'], track=0.14)
    f.t(452, 130, 'python -m kaizen serve', 'M4', 16, th['ink2'])
    cells = [('One memory', 'facts per person, SQLite or Postgres'), ('One set of traits', 'what you approved'),
             ('One approval queue', 'proposals and held ones'), ('One owner conversation', 'follows you between surfaces')]
    for i, (a, b) in enumerate(cells):
        x = 452 + (i % 2) * 380; y = 156 + (i // 2) * 84
        f.rect(x, y, 356, 68, fill=th['surf2'], stroke=th['stroke'], r=12, sw=1.4)
        f.t(x + 20, y + 30, a, 'G6', 19, th['ink'])
        f.t(x + 20, y + 52, b, 'G4', 14, th['ink3'])
    f.t(832, 360, 'A server channel gets its own conversation and recalls nothing about anyone.', 'G4', 14, th['ink3'], anchor='middle')
    return f.svg()

# ------------------------------------------------------------------ results
def results(tid):
    th = TH[tid]
    f = Fig(1280, 470, th, 'Measured results',
            'Three panels. Routing: on 49 held-out messages the CPU classifier is right on 45 and keyword rules on 31. '
            'Fact extraction on qwen2.5:7b-instruct over 96 made-up messages, two runs each: the current prompt catches 36 percent of facts, '
            'a plain prompt 72, a prompt with examples 97 with 16 false positives in 48 runs, and a strict prompt 91 with 1 false positive. '
            'Measured proposals: a trait scored 0.50 before and 0.90 to 0.94 after on 5 probes.')
    frame(f, th, 0, 0, 1280, 470)
    # panel 1: routing
    px = 40
    head(f, th, px, 52, 'ROUTING  49 HELD-OUT MESSAGES')
    bw = 300
    for i, (lab, n, col) in enumerate((('Keyword rules', 31, th['ink3']), ('CPU classifier', 45, th['green']))):
        y = 96 + i * 100
        f.t(px, y, lab, 'G6', 19, th['ink'])
        f.rect(px, y + 14, bw, 26, fill=th['surf2'], r=6)
        f.rect(px, y + 14, bw * n / 49, 26, fill=col, r=6)
        f.t(px + bw * n / 49 - 10, y + 33, str(n), 'M6', 15, th['bg'] if tid == 'dark' else '#FFFFFF', anchor='end')
        f.t(px + bw + 14, y + 33, 'of 49', 'M4', 14, th['ink3'])
    f.lines(px, 300, 'The 49 rows were kept out of tuning and scored once. The keyword rules get all 54 dev rows they were tuned on right.', 'G4', 14.5, th['ink3'], 330, 20)
    f.lines(px, 372, 'Misses: two short safety questions stayed local, two plain ones went to the frontier.', 'G4', 14.5, th['ink3'], 330, 20)
    f.path('M420 36V430', stroke=th['stroke'], sw=1.2)
    # panel 2: extraction
    px = 452
    head(f, th, px, 52, 'FACT EXTRACTION  QWEN2.5:7B-INSTRUCT')
    f.t(px, 82, 'share of facts caught, and false positives on messages with nothing to keep', 'G4', 14, th['ink3'])
    rows = [('current', '0.36', 0.355, '0 / 48', th['ink3']), ('plain', '0.72', 0.717, '0 / 48', th['blue']),
            ('examples', '0.97', 0.974, '16 / 48', th['amber']), ('strict', '0.91', 0.914, '1 / 48', th['green'])]
    bw = 300
    f.t(px + 108 + bw + 46, 118, 'false pos.', 'M6', 12, th['ink3'], track=0.06)
    for i, (lab, val, v, fp, col) in enumerate(rows):
        y = 150 + i * 66
        f.t(px, y + 22, lab, 'M6', 16, th['ink'])
        f.rect(px + 100, y, bw, 30, fill=th['surf2'], r=6)
        f.rect(px + 100, y, bw * v, 30, fill=col, r=6)
        f.t(px + 100 + bw * v - 10, y + 21, val, 'M6', 15, th['bg'] if tid == 'dark' else '#FFFFFF', anchor='end')
        f.t(px + 108 + bw + 46, y + 22, fp, 'M4', 15, th['acc'] if fp.startswith('16') else th['ink2'])
    f.lines(px, 430, '96 made-up messages, 2 runs each. Real messages are harder, so the scribe keeps its current prompt for now.', 'G4', 14, th['ink3'], 500, 19)
    f.path('M1010 36V430', stroke=th['stroke'], sw=1.2)
    # panel 3: trial
    px = 1042
    head(f, th, px, 52, 'MEASURED PROPOSAL')
    f.t(px, 100, 'score on 5 probes', 'G4', 14, th['ink3'])
    f.t(px, 190, '0.50', 'D8', 54, th['ink3'], track=-0.02)
    f.t(px + 118, 184, 'before', 'G4', 15, th['ink3'])
    f.path(f'M{px} 214H{px + 160}', stroke=th['stroke'], sw=1.2)
    f.t(px, 282, '0.90', 'D8', 54, th['green'], track=-0.02)
    f.t(px + 118, 276, 'to 0.94 after', 'G4', 15, th['ink3'])
    f.lines(px, 330, '"short answers, no preamble", scored by small programs on the local model. The model never grades itself.', 'G4', 14, th['ink3'], 190, 19)
    return f.svg()

# ------------------------------------------------------------------ evals by group
def evals(tid):
    th = TH[tid]
    res = json.load(open(os.path.join(ROOT, 'evals', 'results', '2026-12-23-mock.json'), encoding='utf-8'))['results']
    names = [('gate', 'Approval gate'), ('routing', 'Routing'), ('memory', 'Memory'), ('tools', 'Tools'), ('persona', 'Persona'),
             ('learning', 'Learning'), ('budget', 'Budget'), ('identity', 'Identity'), ('sessions', 'Sessions'), ('web', 'Web client'),
             ('factcheck', 'Fact check'), ('world', 'World awareness')]
    tot = {'PASS': 0, 'GAP': 0, 'SKIP': 0}
    cnt = {}
    for r in res:
        g = r['group']; cnt.setdefault(g, {'PASS': 0, 'GAP': 0, 'SKIP': 0})[r['status']] += 1
        tot[r['status']] += 1
    f = Fig(1280, 520, th, 'Scenario evals by group',
            'The 59 mock-mode scenario evals of 2026-12-23 in twelve groups. %d pass, %d are a known gap and %d are skipped. '
            % (tot['PASS'], tot['GAP'], tot['SKIP']) + ', '.join(f"{lab} {cnt[k]['PASS']} pass" for k, lab in names) + '.')
    frame(f, th, 0, 0, 1280, 520)
    head(f, th, 40, 50, 'SCENARIO EVALS, MOCK MODE, 2026-12-23 RESULT FILE')
    cw, ch = 288, 118
    for i, (k, lab) in enumerate(names):
        x = 40 + (i % 4) * (cw + 20); y = 76 + (i // 4) * (ch + 16)
        c = cnt[k]
        f.rect(x, y, cw, ch, fill=th['surf2'], stroke=th['stroke'], r=14, sw=1.4)
        f.t(x + 20, y + 32, lab, 'G6', 19, th['ink'])
        f.t(x + 20, y + 88, str(c['PASS']), 'D8', 46, th['green'], track=-0.02)
        f.t(x + 20 + measure(str(c['PASS']), 'D8', 46) + 10, y + 86, 'pass', 'G4', 15, th['ink3'])
        bits = []
        if c['GAP']: bits.append(('%d known gap' % c['GAP'], th['amber']))
        if c['SKIP']: bits.append(('%d skipped' % c['SKIP'], th['ink3']))
        bx = x + cw - 20
        for s, col in reversed(bits):
            w = measure(s, 'M4', 12.5) + 18
            f.rect(bx - w, y + 16, w, 22, fill='none', stroke=col, r=11, sw=1.3)
            f.t(bx - w / 2, y + 31, s, 'M4', 12.5, col, anchor='middle')
            bx -= w + 6
    f.t(40, 500, 'Totals: %d pass, %d known gap, %d skipped. Each scenario plays a short conversation and reads the agent\'s state afterwards.' % (tot['PASS'], tot['GAP'], tot['SKIP']), 'G4', 14.5, th['ink3'])
    return f.svg()

FIGS = {'hero': hero, 'meters': meters, 'flow': flow, 'daemon': daemon, 'results': results, 'evals': evals}

if __name__ == '__main__':
    for name, fn in FIGS.items():
        for tid in ('light', 'dark'):
            with open(os.path.join(OUT, f'{name}-{tid}.svg'), 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(fn(tid))
        print('ok', name)

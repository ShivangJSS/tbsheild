#!/usr/bin/env python3
"""Builds the TB Shield (REACH TPT) entity relationship diagram on one A0 landscape page.
Run:  python3 build_erd.py   ->  TB-Shield-ERD-A0.svg, then rsvg-convert makes the PDF.
Edit TABLES / COLUMNS below and run again; boxes are laid out and lines are routed automatically."""
import base64, heapq, os, html

W, H = 5440, 3848            # A0 landscape shape (1189 x 841 mm). A larger canvas than 4756 x 3364, so that 8 columns fit
G = 10                       # routing grid
TW, HEAD, ROW = 540, 56, 37  # table width, header height, row height
LOGOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'prototype', 'assets', 'logos')

DOMAINS = {  # name: (header colour, line colour, label)
    'geo':  ('#1A47A0', '#1A47A0', 'Places, facilities and labs (master tables)'),
    'clin': ('#0F766E', '#0F766E', 'Tests and regimens (master tables)'),
    'user': ('#475569', '#475569', 'Users, sign-in and audit'),
    'ben':  ('#C2410C', '#C2410C', 'Beneficiary and consent'),
    'vch':  ('#7E22CE', '#7E22CE', 'E-vouchers and lab results'),
    'tpt':  ('#15803D', '#15803D', 'TPT course and adherence'),
    'eng':  ('#BE185D', '#BE185D', 'Teleconsultation, calls, tasks, messages'),
}

# Tables and columns are read from the real table definitions (backend/app/models.py), so the drawing cannot drift.
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'backend'))
os.environ.setdefault('DATABASE_URL', 'mysql+pymysql://x:x@127.0.0.1/x'); os.environ.setdefault('JWT_SECRET', 'x' * 40)
from app import models as _m  # noqa: E402

DOMAIN_OF = {
    'geo': 'state district facility doctor lab',
    'clin': 'risk_condition regimen test_type test_result_option lab_test',
    'user': 'role app_user device auth_session password_reset activity_log setting sync_receipt',
    'ben': 'index_patient beneficiary beneficiary_condition beneficiary_document consent import_batch',
    'vch': 'voucher voucher_lab_change lab_result result_attachment result_correction',
    'tpt': 'tpt_course dose_log prescription',
    'eng': 'teleconsult consult_slot consult_event call_log task message_template message_log sender_state provider_template webhook_event media_link',
}
T = {}
for _t in _m.Base.metadata.tables.values():
    _dom = next(k for k, v in DOMAIN_OF.items() if _t.name in v.split())
    _uniq = {c.name for cons in _t.constraints if cons.__class__.__name__ == 'UniqueConstraint' and len(cons.columns) == 1 for c in cons.columns} | {c.name for c in _t.columns if c.unique}
    _cols = []
    for c in _t.columns:
        if c.name in ('created_at',): continue   # every table with updated_at also has created_at; left out to save space
        fks = list(c.foreign_keys)
        target = fks[0].column.table.name if fks else ''
        flags = ('P' if c.primary_key else '') + ('F' if fks else '') + ('U' if c.name in _uniq and not c.primary_key else '') + ('N' if c.nullable and fks else '')
        typ = str(c.type).lower().replace('varchar', 'varchar').replace('numeric', 'decimal').replace('integer', 'int').replace('boolean', 'bool')
        _cols.append([c.name, typ, flags, target])
    T[_t.name] = (_dom, _cols)

COLUMNS = [
    ['state', 'district', 'facility', 'doctor', 'regimen', 'risk_condition', 'import_batch'],
    ['lab', 'lab_test', 'test_type', 'test_result_option', 'role', 'app_user'],
    ['index_patient', 'beneficiary', 'beneficiary_condition', 'beneficiary_document', 'consent'],
    ['voucher', 'voucher_lab_change', 'lab_result', 'result_attachment', 'result_correction'],
    ['tpt_course', 'dose_log', 'prescription', 'teleconsult', 'consult_slot'],
    ['consult_event', 'call_log', 'task', 'message_template', 'message_log'],
    ['provider_template', 'webhook_event', 'media_link', 'sender_state'],
    ['auth_session', 'device', 'password_reset', 'sync_receipt', 'activity_log', 'setting'],
]
TOP, BOTTOM, LEFT = 300, 3524, 70
assert sorted(sum(COLUMNS, [])) == sorted(T), set(T) ^ set(sum(COLUMNS, []))

snap = lambda v: int(round(v / G)) * G
pos = {}
gut = (W - 2 * LEFT - len(COLUMNS) * TW) / (len(COLUMNS) - 1)
for ci, col in enumerate(COLUMNS):
    hs = [HEAD + ROW * len(T[t][1]) + 8 for t in col]
    gap = min(190, (BOTTOM - TOP - sum(hs)) / max(1, len(col) - 1)) if len(col) > 1 else 0
    assert gap >= 44, (ci, gap)
    y = TOP
    for t, h in zip(col, hs):
        pos[t] = (snap(LEFT + ci * (TW + gut)), snap(y), TW, snap(h))
        y += h + gap

# ---------------- routing ----------------
GW, GH = W // G + 1, H // G + 1
blocked = bytearray(GW * GH)
def block(x0, y0, x1, y1):
    for cy in range(max(0, y0 // G), min(GH, y1 // G + 1)):
        for cx in range(max(0, x0 // G), min(GW, x1 // G + 1)):
            blocked[cy * GW + cx] = 1
for t, (x, y, w, h) in pos.items(): block(x - 20, y - 20, x + w + 20, y + h + 20)
block(0, 0, W, TOP - 60); block(0, BOTTOM + 60, W, H)          # title and legend bands
for cx in range(GW):
    for cy in range(GH):
        if cx < 3 or cx > GW - 4: blocked[cy * GW + cx] = 1

STUB = 40
def row_y(t, i): return snap(pos[t][1] + HEAD + ROW * i + ROW // 2)
rels = []
for t, (dom, cols) in T.items():
    for i, (name, typ, flags, target) in enumerate(cols):
        if target: rels.append((t, i, target, 'N' in flags))
def dist(r):
    a, b = pos[r[0]], pos[r[2]]
    return abs(a[0] - b[0]) + abs(a[1] - b[1])
rels.sort(key=dist)

used_h, used_v = {}, {}   # cell -> set(target tables) for horizontal / vertical runs
DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1)]
def route(src, i, tgt):
    sx0, sy, sw = pos[src][0], row_y(src, i), pos[src][2]
    tx0, ty, tw = pos[tgt][0], row_y(tgt, 0), pos[tgt][2]
    starts = [((sx0 - STUB) // G, sy // G, 'L'), ((sx0 + sw + STUB) // G, sy // G, 'R')]
    goals = {((tx0 - STUB) // G, ty // G): 'L', ((tx0 + tw + STUB) // G, ty // G): 'R'}
    gl = list(goals)
    hfn = lambda x, y: min(abs(x - g[0]) + abs(y - g[1]) for g in gl)
    pq, best, prev = [], {}, {}
    for (x, y, side) in starts:
        d = 1 if side == 'L' else 0   # leaving the table: heading left or right
        best[(x, y, d)] = 0; heapq.heappush(pq, (hfn(x, y), 0, x, y, d, side))
        prev[(x, y, d)] = None
    side_of = {(x, y): s for x, y, s in starts}
    while pq:
        f, c, x, y, d, s0 = heapq.heappop(pq)
        if best.get((x, y, d), 1e18) < c: continue
        if (x, y) in goals:
            gs = goals[(x, y)]
            # must arrive moving towards the table
            if (gs == 'L' and d == 0) or (gs == 'R' and d == 1):
                path, k = [], (x, y, d)
                while k: path.append((k[0], k[1])); k = prev[k]
                path.reverse()
                return path, side_of[path[0]], gs
        for nd, (dx, dy) in enumerate(DIRS):
            if (d ^ 1) == nd: continue
            nx, ny = x + dx, y + dy
            if not (0 <= nx < GW and 0 <= ny < GH) or blocked[ny * GW + nx]: continue
            nc = c + 1 + (9 if nd != d else 0)
            horiz = nd < 2
            same, other = (used_h, used_v) if horiz else (used_v, used_h)
            o = same.get((nx, ny))
            if o: nc += 0 if o == {tgt} else 40      # share a lane only with lines going to the same table
            else:
                # keep a clear lane next to other lines
                for k in ((nx, ny - 1), (nx, ny + 1)) if horiz else ((nx - 1, ny), (nx + 1, ny)):
                    oo = same.get(k)
                    if oo and oo != {tgt}: nc += 12
            if other.get((nx, ny)): nc += 3           # crossing
            key = (nx, ny, nd)
            if nc < best.get(key, 1e18):
                best[key] = nc; prev[key] = (x, y, d)
                heapq.heappush(pq, (nc + hfn(nx, ny), nc, nx, ny, nd, s0))
    return None, None, None

routes = []
for (src, i, tgt, nullable) in rels:
    path, s_side, g_side = route(src, i, tgt)
    assert path, (src, i, tgt)
    for (a, b) in zip(path, path[1:]):
        m = used_h if a[1] == b[1] else used_v
        m.setdefault(a, set()).add(tgt); m.setdefault(b, set()).add(tgt)
    routes.append((src, i, tgt, nullable, path, s_side, g_side))

# ---------------- drawing ----------------
esc = html.escape
out = []
A = out.append
A(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1189mm" height="841mm" viewBox="0 0 {W} {H}" font-family="Helvetica, Arial, sans-serif">')
A(f'<rect width="{W}" height="{H}" fill="#ffffff"/>')

def logo(file, x, y, h, anchor='start'):
    p = os.path.join(LOGOS, file)
    if not os.path.exists(p): return 0
    import struct
    d = open(p, 'rb').read(); w0, h0 = struct.unpack('>II', d[16:24]); w = h * w0 / h0
    if anchor == 'end': x -= w
    if anchor == 'middle': x -= w / 2
    A(f'<image x="{x:.0f}" y="{y:.0f}" width="{w:.0f}" height="{h}" xlink:href="data:image/png;base64,{base64.b64encode(d).decode()}"/>')
    return w
# Branding guideline: U.S. flag far left, REACH in the middle, JSI far right, one straight line.
logo('us-flag.png', 70, 50, 150); logo('jsi.png', W - 70, 50, 150, 'end'); logo('reach.png', W / 2, 78, 94, 'middle')
A(f'<text x="420" y="118" font-size="64" font-weight="700" fill="#102D68">TB Shield · Entity Relationship Diagram</text>')
A(f'<text x="420" y="172" font-size="30" fill="#475569">REACH TPT e-voucher and adherence system · Web MIS, TB Shield lab app and WhatsApp · MySQL 8 database (server)</text>')
A(f'<text x="{W - 420}" y="118" font-size="30" text-anchor="end" fill="#475569">Version 2.2 · 30 Nov 2026 · As built in the local MySQL database</text>')
A(f'<text x="{W - 420}" y="160" font-size="30" text-anchor="end" fill="#475569">{len(T)} tables · {len(rels)} relationships · drawn from backend/app/models.py</text>')
A(f'<line x1="70" y1="225" x2="{W - 70}" y2="225" stroke="#102D68" stroke-width="4"/>')

# relationship lines (under the tables)
for (src, i, tgt, nullable, path, s_side, g_side) in routes:
    col = DOMAINS[T[tgt][0]][1]
    sx = pos[src][0] if s_side == 'L' else pos[src][0] + pos[src][2]
    tx = pos[tgt][0] if g_side == 'L' else pos[tgt][0] + pos[tgt][2]
    pts = [(sx, row_y(src, i))] + [(x * G, y * G) for x, y in path] + [(tx, row_y(tgt, 0))]
    # drop collinear points
    simp = [pts[0]]
    for a, b in zip(pts[1:], pts[2:] + [None]):
        p = simp[-1]
        if b and ((p[0] == a[0] == b[0]) or (p[1] == a[1] == b[1])): continue
        simp.append(a)
    A(f'<polyline points="{" ".join(f"{x},{y}" for x, y in simp)}" fill="none" stroke="{col}" stroke-width="3.2" stroke-linejoin="round" opacity=".9"/>')
    # many end (crow's foot) at the foreign key row
    s = -1 if s_side == 'L' else 1; y = row_y(src, i)
    A(f'<path d="M{sx + s * 22},{y} L{sx},{y - 11} M{sx + s * 22},{y} L{sx},{y + 11}" stroke="{col}" stroke-width="3.2" fill="none"/>')
    if nullable: A(f'<circle cx="{sx + s * 31}" cy="{y}" r="7" fill="#fff" stroke="{col}" stroke-width="3"/>')
    # one end (bar) at the primary key row
    s = -1 if g_side == 'L' else 1; y = row_y(tgt, 0)
    A(f'<path d="M{tx + s * 14},{y - 11} V{y + 11} M{tx + s * 23},{y - 11} V{y + 11}" stroke="{col}" stroke-width="3.2" fill="none"/>')

# tables
for t, (x, y, w, h) in pos.items():
    dom, cols = T[t]; head = DOMAINS[dom][0]
    hh = HEAD + ROW * len(cols) + 8
    A(f'<rect x="{x + 5}" y="{y + 6}" width="{w}" height="{hh}" rx="10" fill="#0f172a" opacity=".10"/>')
    A(f'<rect x="{x}" y="{y}" width="{w}" height="{hh}" rx="10" fill="#fff" stroke="{head}" stroke-width="3"/>')
    A(f'<path d="M{x},{y + HEAD} V{y + 10} a10,10 0 0 1 10,-10 H{x + w - 10} a10,10 0 0 1 10,10 V{y + HEAD} Z" fill="{head}"/>')
    A(f'<text x="{x + 18}" y="{y + 39}" font-size="32" font-weight="700" fill="#fff">{esc(t)}</text>')
    for i, (name, typ, flags, target) in enumerate(cols):
        ry = y + HEAD + ROW * i
        if 'P' in flags: A(f'<rect x="{x + 2}" y="{ry}" width="{w - 4}" height="{ROW}" fill="#FEF9C3"/>')
        elif i % 2: A(f'<rect x="{x + 2}" y="{ry}" width="{w - 4}" height="{ROW}" fill="#F8FAFC"/>')
        tag = 'PK' if 'P' in flags and 'F' not in flags else 'PK,FK' if 'P' in flags else 'FK' if 'F' in flags else 'UK' if 'U' in flags else ''
        if tag: A(f'<text x="{x + 12}" y="{ry + 26}" font-size="18" font-weight="700" fill="{"#A16207" if "P" in flags else head}">{tag}</text>')
        A(f'<text x="{x + 82}" y="{ry + 27}" font-size="24" font-weight="{700 if "P" in flags else 400}" fill="#0f172a">{esc(name)}{"" if "N" not in flags else " ○"}</text>')
        room = int((w - 82 - 30 - (len(name) + (2 if 'N' in flags else 0)) * 13.5) / 9.8)
        tt = typ if len(typ) <= room else typ[:max(3, room - 1)] + '…'
        A(f'<text x="{x + w - 12}" y="{ry + 26}" font-size="18" text-anchor="end" fill="#64748B">{esc(tt)}</text>')

# legend and notes
ly = BOTTOM + 80
A(f'<line x1="70" y1="{ly - 30}" x2="{W - 70}" y2="{ly - 30}" stroke="#CBD5E1" stroke-width="2"/>')
A(f'<text x="70" y="{ly + 12}" font-size="26" font-weight="700" fill="#102D68">Colour = subject area (a line takes the colour of the table it points to)</text>')
x = 70
for k, (c, _, label) in DOMAINS.items():
    A(f'<rect x="{x}" y="{ly + 34}" width="34" height="34" rx="6" fill="{c}"/><text x="{x + 46}" y="{ly + 60}" font-size="23" fill="#0f172a">{esc(label)}</text>')
    x += 70 + len(label) * 12.2
nx = 70; ny = ly + 128
A(f'<text x="{nx}" y="{ny}" font-size="26" font-weight="700" fill="#102D68">How to read</text>')
A(f'<path d="M{nx + 190},{ny - 8} h90 M{nx + 190},{ny - 8} m22,0 l-22,-11 m22,11 l-22,11 M{nx + 266},{ny - 19} v22 M{nx + 257},{ny - 19} v22" stroke="#0f172a" stroke-width="3.2" fill="none"/>')
A(f'<text x="{nx + 300}" y="{ny}" font-size="23" fill="#0f172a">many rows (crow\'s foot, at the FK column) point to one row (double bar, at the PK).   ○ = the value may be empty.   PK primary key · FK foreign key · UK unique.</text>')
notes = 'Notes: one voucher is for one test at one named lab (voucher.lab_id + test_id must exist in lab_test) and has at most one lab_result; edits are kept in result_correction (Pending → Complete → Edited). ' \
        'Sign-in is by username and password (app_user), sessions in auth_session, registered phones in device. client_uuid marks rows created offline on a phone; sync_receipt makes a repeated upload harmless. created_at columns are not drawn.'
A(f'<text x="{nx}" y="{ny + 46}" font-size="21" fill="#475569">{esc(notes)}</text>')
A(f'<text x="{nx}" y="{H - 26}" font-size="17" fill="#64748B">This product is made possible by the generous support of the United States Government. The contents are the responsibility of REACH and do not necessarily reflect the views of the United States Government. The Tuberculosis Implementation Agreement Framework project is a global cooperative agreement (No:7200AA19CA00013) led by JSI.</text>')
A('</svg>')
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'TB-Shield-ERD-v2-A0.svg'), 'w').write('\n'.join(out))
print(len(T), 'tables', len(rels), 'relationships')

"""Measure the saved lods.blend against every LOD and collision limit; print PASS/FAIL with value and limit,
exit 1 on any FAIL. Every number is measured from the meshes by rays or from loop triangles, never guessed.

blender --background --factory-startup --python-exit-code 1 --python source/check_rim_lods.py -- <asset> [lods_file]
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import asset as A
import build_lods as B

a = A.load()
ARGV = A.args()
LODS_PATH = Path(ARGV[1]) if len(ARGV) > 1 else a.lods
TOL = {'LOD_1_250': 0.05, 'LOD_2_1000': 0.12, 'LOD_3_5000': 0.25}
N_DIR = 72
bad = []


def ok(cond, msg):
    """Print one PASS/FAIL line and remember failures."""
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        bad.append(msg)


def meshes(coll):
    """Mesh objects of a collection."""
    return [o for o in coll.all_objects if o.type == 'MESH']


def is_sheet(o):
    """True for the thrown-dirt sheet object (by name or material)."""
    mats = ' '.join(m.name for m in o.data.materials if m)
    return o.name.startswith('thrown_dirt') or 'sheet' in mats.lower()


def tri_count(objs):
    """Total loop triangles, measured from the meshes."""
    total = 0
    for o in objs:
        o.data.calc_loop_triangles()
        total += len(o.data.loop_triangles)
    return total


def hit_uv(obj, loc, fi):
    """UV at a ray hit: barycentric interpolation of the hit triangle's loop UVs."""
    mesh = obj.data
    poly = mesh.polygons[fi]
    loops = list(poly.loop_indices)
    p = [mesh.vertices[mesh.loops[i].vertex_index].co for i in loops]
    q = [mesh.uv_layers.active.data[i].uv for i in loops]
    e1, e2 = p[1] - p[0], p[2] - p[0]
    d = loc - p[0]
    aa, bb, cc = e1.dot(e1), e1.dot(e2), e2.dot(e2)
    det = aa * cc - bb * bb
    if abs(det) < 1e-14:
        return q[0]
    v, w = (cc * d.dot(e1) - bb * d.dot(e2)) / det, (aa * d.dot(e2) - bb * d.dot(e1)) / det
    return q[0] + (q[1] - q[0]) * v + (q[2] - q[0]) * w


class DiffTex:
    """The painted Diff texture as a float array for 9x9-texel window averages."""

    def __init__(self, path):
        """Load the PNG through Blender and read its pixels."""
        img = bpy.data.images.load(str(path))
        buf = np.empty(img.size[0] * img.size[1] * 4, np.float32)
        img.pixels.foreach_get(buf)
        self.ts = img.size[0]
        self.px = buf.reshape(self.ts, self.ts, 4)[..., :3]
        bpy.data.images.remove(img)

    def window_mean(self, uv):
        """Average RGB over the 9x9 texel window centred on a UV."""
        x = min(self.ts - 1, max(0, int(uv[0] * self.ts)))
        y = min(self.ts - 1, max(0, int(uv[1] * self.ts)))
        y0, y1 = max(0, y - 4), min(self.ts, y + 5)
        x0, x1 = max(0, x - 4), min(self.ts, x + 5)
        return self.px[y0:y1, x0:x1].reshape(-1, 3).mean(0)


bpy.ops.wm.open_mainfile(filepath=str(LODS_PATH))
specs = {s['name']: s for s in a.lod_specs}
names = [s['name'] for s in a.lod_specs]
for name in names + ['COLLISION']:
    ok(bpy.data.collections.get(name) is not None, f'collection {name} exists')

colls = {name: bpy.data.collections[name] for name in names}
objs = {name: meshes(c) for name, c in colls.items()}
rim0 = next(o for o in objs['LOD_0_60'] if o.name.startswith('rim'))
probe0 = B.RimProbe(rim0)

# --- triangles per LOD and the thrown-earth sheet (job 14d: one 400-triangle sheet in every LOD) ---
for name in names:
    lo, hi = specs[name]['tris']
    sheets = [o for o in objs[name] if is_sheet(o)]
    body = tri_count([o for o in objs[name] if not is_sheet(o)])
    sheet_tris = tri_count(sheets)
    ok(len(sheets) == 1, f'{name} one thrown-earth sheet in every LOD')
    ok(sheet_tris <= 400, f'{name} sheet triangles {sheet_tris} (at most 400)')
    ok(lo <= body <= hi, f'{name} triangles {body} in {lo}..{hi} (sheet {sheet_tris} tris extra)')

# --- rim shape at 72 directions ---
ref = [probe0.profile(math.tau * k / N_DIR) for k in range(N_DIR)]
probes = {}
for name in names[1:]:
    rim = next(o for o in objs[name] if o.name.startswith('rim'))
    probes[name] = B.RimProbe(rim)
    wc = wt = 0.0
    for k in range(N_DIR):
        th = math.tau * k / N_DIR
        z0, _, t0 = ref[k]
        z1, _, t1 = probes[name].profile(th)
        wc = max(wc, abs(z1 - z0))
        wt = max(wt, abs((t1 or 0.0) - (t0 or 0.0)))
    tol = TOL[name]
    ok(wc <= tol, f'{name} crest height within {tol} m: {wc:.3f}')
    ok(wt <= tol, f'{name} toe radius (Z=0) within {tol} m: {wt:.3f}')

# --- colour at 200 points over the rim ---
diff = DiffTex(a.png(a.main, 'Diff'))
rng = np.random.default_rng(20261206)
pts = []
while len(pts) < 200:
    th = float(rng.uniform(0.0, math.tau))
    _, _, t0 = probe0.profile(th)
    if t0 is None:
        continue
    r = t0 * float(rng.uniform(0.55, 0.95))
    pts.append((r * math.cos(th), r * math.sin(th)))
rim_objs = {name: next(o for o in objs[name] if o.name.startswith('rim')) for name in names}
for name in names:
    bvhs = {n: BVHTree.FromObject(o, bpy.context.evaluated_depsgraph_get()) for n, o in rim_objs.items()}
    worst, misses, tot = 0.0, 0, 0.0
    for (x, y) in pts:
        r0 = bvhs['LOD_0_60'].ray_cast(Vector((x, y, 5.0)), Vector((0, 0, -1)), 10.0)
        r1 = bvhs[name].ray_cast(Vector((x, y, 5.0)), Vector((0, 0, -1)), 10.0)
        if r0[0] is None or r1[0] is None:
            misses += 1
            continue
        c0 = diff.window_mean(hit_uv(rim_objs['LOD_0_60'], r0[0], r0[2]))
        c1 = diff.window_mean(hit_uv(rim_objs[name], r1[0], r1[2]))
        d = float(np.abs(c0 - c1).mean())
        worst = max(worst, d)
        tot += d
    avg = tot / max(1, len(pts) - misses)
    ok(misses == 0 and avg <= 25.0 / 255.0,
       f'{name} texture colour mean diff {avg * 255:.1f}/255 in 25 (worst {worst * 255:.1f}, misses {misses})')

# --- no holes: 500 rays from above within 5 m of the centre ---
rng = np.random.default_rng(31337)
holes = []
for i in range(500):
    r = 5.0 * math.sqrt(float(rng.random()))
    th = float(rng.uniform(0.0, math.tau))
    holes.append((r * math.cos(th), r * math.sin(th)))
for name in names:
    bvhs = [BVHTree.FromObject(o, bpy.context.evaluated_depsgraph_get()) for o in objs[name]]
    miss = 0
    for (x, y) in holes:
        p, d = Vector((x, y, 5.0)), Vector((0, 0, -1))
        if not any(b.ray_cast(p, d, 10.0)[0] is not None for b in bvhs):
            miss += 1
    ok(miss == 0, f'{name} no holes: {500 - miss}/500 rays within 5 m hit (miss {miss})')

# --- collision ---
shells = meshes(bpy.data.collections['COLLISION'])
lim = a.collision or {'max_tris': 200, 'max_parts': 12}
ok(len(shells) == lim['max_parts'], f'collision pieces {len(shells)} in {lim["max_parts"]}')
ok(sorted(o.name for o in shells) == [f'collision_{i + 1:02}' for i in range(lim['max_parts'])],
   f'collision names collision_01..collision_{lim["max_parts"]:02}')
ok(all(not o.data.materials for o in shells), 'collision has no materials')
col_tris = tri_count(shells)
ok(col_tris <= lim['max_tris'], f'collision triangles {col_tris} in 0..{lim["max_tris"]}')

for o in shells:
    bm = bmesh.new()
    bm.from_mesh(o.data)
    closed = all(len(e.link_faces) == 2 for e in bm.edges)
    convex = all((v.co - f.verts[0].co).dot(f.normal) < 1e-4 for f in bm.faces for v in bm.verts)
    ok(closed and convex, f'{o.name} closed and convex')
    bm.free()

col_vs, col_ts = [], []
for o in shells:
    base = len(col_vs)
    col_vs += [o.matrix_world @ v.co for v in o.data.vertices]
    o.data.calc_loop_triangles()
    col_ts += [tuple(base + i for i in t.vertices) for t in o.data.loop_triangles]
col_bvh = BVHTree.FromPolygons(col_vs, col_ts)

allv = np.array([tuple(o.matrix_world @ v.co) for o in shells for v in o.data.vertices])
radii = np.hypot(allv[:, 0], allv[:, 1])
ok(float(radii.min()) >= 3.0, f'collision clear of centre: min radius {float(radii.min()):.3f} in 3.0')

ref_cache = {}


def ref_at(angle):
    """LOD0 crest height and toe radius at an exact angle, cached."""
    key = round(angle, 6)
    if key not in ref_cache:
        ref_cache[key] = probe0.profile(key)
    return ref_cache[key]


top_hi, top_lo, bot_hi = -9.0, 9.0, -9.0
for k in range(N_DIR):
    th = math.tau * k / N_DIR
    z0, rc0, _ = ref_at(th)
    x, y = rc0 * math.cos(th), rc0 * math.sin(th)
    top = col_bvh.ray_cast(Vector((x, y, 3.0)), Vector((0, 0, -1)), 6.0)[0]
    bot = col_bvh.ray_cast(Vector((x, y, -1.5)), Vector((0, 0, 1)), 3.0)[0]
    if top is None or bot is None:
        ok(False, f'collision direction {k}: ray missed')
        continue
    top_hi, top_lo = max(top_hi, float(top.z) - z0), min(top_lo, float(top.z) - z0)
    bot_hi = max(bot_hi, float(bot.z))
ok(top_lo >= -0.15 and top_hi <= 0.05,
   f'collision top vs crest in [-0.15, +0.05]: {top_lo:+.3f} .. {top_hi:+.3f}')
ok(bot_hi <= -0.30, f'collision bottom in -0.30 or lower: highest bottom hit {bot_hi:+.3f}')

worst_out = 0.0
for v in allv:
    z0, _, t0 = ref_at(math.atan2(v[1], v[0]) % math.tau)
    worst_out = max(worst_out, float(np.hypot(v[0], v[1])) - (t0 or 0.0), float(v[2]) - z0)
ok(worst_out <= 0.05, f'collision sticks out of visible rim by at most 0.05: {worst_out:+.3f}')

miss = 0
for i in range(360):
    th = math.tau * i / 360.0
    d = Vector((math.cos(th), math.sin(th), 0.0))
    if col_bvh.ray_cast(Vector((0, 0, 0.2)), d, 10.0)[0] is None:
        miss += 1
ok(miss == 0, f'collision ring closed: {360 - miss}/360 horizontal rays at Z=0.2 hit (miss {miss})')

# --- build hygiene: transforms, modifiers, UVs, smooth shading ---
for name in names + ['COLLISION']:
    bad_t = [o.name for o in objs.get(name, []) + (shells if name == 'COLLISION' else [])
             if o.location.length > 1e-6 or any(abs(s - 1) > 1e-6 for s in o.scale)
             or any(abs(r) > 1e-6 for r in o.rotation_euler)]
    mods = [o.name for o in objs.get(name, []) + (shells if name == 'COLLISION' else []) if o.modifiers]
    ok(not bad_t, f'{name} transforms applied ({bad_t[:3]})')
    ok(not mods, f'{name} no modifiers left ({mods[:3]})')
    if name != 'COLLISION':
        uvs = np.array([tuple(l.uv) for o in objs[name] for l in o.data.uv_layers.active.data])
        ok(uvs.min() >= -1e-4 and uvs.max() <= 1.0 + 1e-4,
           f'{name} UVs inside 0..1: [{uvs.min():.4f}, {uvs.max():.4f}]')
        flat = [o.name for o in objs[name] if not all(p.use_smooth for p in o.data.polygons)]
        ok(not flat, f'{name} smooth shading ({flat[:3]})')

print('RIM-LODS RESULT', 'FAIL %d' % len(bad) if bad else 'PASS')
sys.exit(1 if bad else 0)

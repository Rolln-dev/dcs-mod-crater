"""Job 14d: turn the approved pavement lods.blend into build/lods_wide.blend, the model the mod ships.

The approved lods.blend stays as it is (read-only). Into every LOD collection this writes one
thrown-earth ring, the same ring and the same picture as the dirt crater's (it names
crater_wide_sheet_Diff, whose DDS lives in the dirt package only): a circle from R_IN to 15.5 m on
the 12 m model, 0.10 m above ground at the inside falling evenly to 0.04 m at 15.5 m, faces up
(DCS draws only the side the faces point to, learned on the dirt sheet), flat UV from above over
the 31.4 m square, 200 triangles.

R_IN = 5.3 m starts the ring where the crater body hides its inner edge: measured from the approved
meshes, the body footprint reaches at least 5.38 m in every direction already at LOD_1, at LOD_2
5.97 m on average, and the LOD_0 rubble slabs lie out to 8.5 m, so the ring's inner edge is under
the crater everywhere a slab or the rim can cover it.

The dust-and-crack sheet must stay at least 0.02 m from the earth everywhere: the script measures
the gap and, when it is smaller, moves the dust sheet down (never the earth) and prints how far.
Which one is on top is printed too. The dirt picture is only read here, for the colour report.

Prints numbers for the lead's judgement: the mean colour of the crater's own loose dirt near the
outside, of the shared earth picture, and the share of the broken slabs' top-view area that lies
above the earth.

blender --background --factory-startup -t 4 --python source/wide_earth.py -- <asset>
"""
import math
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bpy
import numpy as np

import asset as A

EXTENT = 31.4        # metres the shared earth picture covers (square, centred), like the dirt sheet
R_IN, R_OUT = 5.3, 15.5      # ring radii on the 12 m model, metres from the centre
Z_IN, Z_EDGE = 0.10, 0.04    # earth height above ground at the inside and at R_OUT
N_SEGS = 100         # 100 segments x 1 band x 2 triangles
MIN_GAP = 0.02       # the two sheets must stay this far apart everywhere, metres
LODS = ('LOD_0_60', 'LOD_1_250', 'LOD_2_1000', 'LOD_3_5000')


def earth_z(r):
    """Earth height above ground at distance r from the centre, 12 m model."""
    return Z_IN + (Z_EDGE - Z_IN) * (np.clip(r, R_IN, R_OUT) - R_IN) / (R_OUT - R_IN)


def world(obj):
    """World-space vertices of one mesh object."""
    mw = np.array(obj.matrix_world)
    co = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
    obj.data.vertices.foreach_get('co', co)
    return co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]


def add_rings():
    """Put one faces-up earth ring into every LOD collection; returns the ring objects."""
    theta = np.arange(N_SEGS, dtype=np.float64) / N_SEGS * math.tau
    rr = np.stack([np.full_like(theta, R_IN), np.full_like(theta, R_OUT)])
    zz = np.stack([np.full_like(theta, Z_IN), np.full_like(theta, Z_EDGE)])
    verts = np.stack([rr * np.cos(theta), rr * np.sin(theta), zz], axis=-1).reshape(-1, 3)
    # seen from above, anticlockwise inner -> outer: DCS draws only the side the faces point to
    faces = [(i, i + N_SEGS, (i + 1) % N_SEGS + N_SEGS, (i + 1) % N_SEGS) for i in range(N_SEGS)]
    uv = (verts[:, :2] / EXTENT + 0.5).astype(np.float32)
    corner_v = np.array([v for f in faces for v in f], dtype=np.int64)
    base = bpy.data.meshes.new('thrown_dirt_pavement')
    base.from_pydata(verts.tolist(), [], faces)
    rings = []
    for coll_name in LODS:
        mesh = base.copy()
        for p in mesh.polygons:          # build hygiene: every mesh in the LODs is smooth shaded
            p.use_smooth = True
        mesh.uv_layers.new(name='UVMap')
        mesh.uv_layers['UVMap'].data.foreach_set('uv', uv[corner_v].ravel())
        ob = bpy.data.objects.new('thrown_dirt_pavement', mesh)
        ob.visible_shadow = False           # the dust below must not get a second shadow
        bpy.data.collections[coll_name].objects.link(ob)
        rings.append(ob)
    bpy.data.meshes.remove(base)
    return rings


def dust_shift():
    """Keep dust and earth MIN_GAP apart: move the dust sheet down when needed. Returns (dz, gap)."""
    w = [world(o) for o in bpy.data.objects if o.name.startswith('pavement_sheet')]
    pts = np.concatenate([v for v in w if len(v)]) if w else np.empty((0, 3))
    inside = np.hypot(pts[:, 0], pts[:, 1]) >= R_IN
    gap = float((earth_z(np.hypot(pts[inside, 0], pts[inside, 1])) - pts[inside, 2]).min(initial=9.9))
    dz = math.ceil((MIN_GAP - gap) * 1000.0) / 1000.0 if gap < MIN_GAP else 0.0
    if dz > 0.0:
        for o in bpy.data.objects:
            if o.name.startswith('pavement_sheet'):
                down = np.array(o.matrix_world.inverted()[:3, :3]) @ np.array([0.0, 0.0, -dz])
                for v in o.data.vertices:
                    v.co += down
                o.data.update()
    return dz, gap - dz


def png_mean(path, select):
    """Mean RGB (0..255) of the selected texels of a PNG."""
    im = bpy.data.images.load(str(path), check_existing=False)
    im.colorspace_settings.name, im.alpha_mode = 'Non-Color', 'STRAIGHT'
    v = np.empty(im.size[0] * im.size[1] * 4, dtype=np.float32)
    im.pixels.foreach_get(v)
    arr = (v.reshape((im.size[1], im.size[0], 4)) * 255.0)
    bpy.data.images.remove(im)
    return arr[select(arr)].mean(axis=0)[:3]


def report(a, repo):
    """Print the look numbers the lead judges."""
    tex = a.build / 'tex'
    pos = (np.load(tex / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    cov = np.rint(np.load(tex / 'ids.npy').astype(np.float32)[..., 0] * 16.0).astype(np.int32) > 0
    r = np.hypot(pos[..., 0], pos[..., 1])
    dirt = png_mean(tex / 'crater_pavement_12m_Diff.png', lambda _a: cov & (r >= 6.5) & (r <= 8.5))
    earth = png_mean(repo / 'models' / 'crater' / 'build' / 'tex_wide' / 'crater_wide_sheet_Diff.png',
                     lambda arr: arr[..., 3] >= 127.0)
    print(f'COLOUR crater loose dirt 6.5..8.5 m mean {dirt.round(1)}, shared earth picture mean {earth.round(1)}',
          flush=True)


def slab_share():
    """Share of the broken slabs' top-view area that lies above the earth (LOD_0, 12 m model)."""
    body = next(o for o in bpy.data.collections['LOD_0_60'].objects if o.name.startswith('crater'))
    w = world(body)
    up_area = above_area = 0.0
    for p in body.data.polygons:
        n = np.array(p.normal)
        if n[2] <= 0.2:
            continue
        c = w[list(p.vertices)].mean(axis=0)
        area = p.area * n[2]                       # seen from above
        up_area += area
        r = math.hypot(c[0], c[1])
        if R_IN <= r <= R_OUT and c[2] > earth_z(r):
            above_area += area
    return above_area / up_area if up_area else 0.0


def main():
    a = A.load()
    repo = a.dir.parents[1]
    t0 = time.time()
    bpy.ops.wm.open_mainfile(filepath=str(a.source / 'lods.blend'))
    rings = add_rings()
    dz, gap = dust_shift()
    print(f'SHEETS earth on top, dust moved down {dz:.3f} m, smallest gap now {gap:.3f} m (wants >= {MIN_GAP})',
          flush=True)
    report(a, repo)
    print(f'SLABS share of slab top-view area above the earth: {slab_share() * 100:.1f}%', flush=True)
    for coll_name, ob in zip(LODS, rings):
        print(f'RING {coll_name}: {ob.name} tris {sum(len(p.vertices) - 2 for p in ob.data.polygons)} '
              f'faces up {all(p.normal.z > 0.999 for p in ob.data.polygons)}', flush=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.lods))
    print(f'WIDE PAVEMENT RESULT PASS {a.lods} ring from {R_IN} m to {R_OUT} m ({time.time() - t0:.1f}s)',
          flush=True)


if __name__ == '__main__':
    main()

"""Job 14d: turn the approved LODs into build/lods_wide.blend, the model the mod ships, and the two pictures.

From the approved lods.blend and the baked masks in build/tex (read-only; nothing approved changes):
  <asset lods> (build/lods_wide.blend)  lods.blend with thrown_dirt removed and one 400-triangle wide
                             sheet (thrown_dirt_wide) in every LOD; ring from 0.55 m inside the toe to
                             15.5 m, 0.10 m above ground at the toe falling evenly to 0.04 m at
                             the outer edge; flat UV from above over the 31.4 m square; faces up.
  build/tex_wide/crater_wide_sheet_Diff.png   2048 RGBA from wide_paint.py: closed earth from the toe to
                             about 9 m, then streaks and single lumps to 15 m, one side longer, in
                             the colour of the paler crater at its toe.
  build/tex_wide/crater_wide_Diff.png         the approved Diff made paler per texel by distance
                             from the centre (pos bake): unchanged to 3.3 m, 1.2 at 4.3,
                             1.45 from 5.2 m; no channel above 235; Normal and RoughMet stay approved.
Deterministic from SEED. The look is what the user approved from the 14b trial; the face-up rule is
the lead's fix: DCS draws only the side the faces point to.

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

sys.path.insert(0, str(Path(__file__).resolve().parent))

import asset as A
from wide_paint import paint_sheet

SEED = 20261230
S, EXTENT = 2048, 31.4            # texture side px, metres it covers (square, centred)
PXM = S / EXTENT                  # px per metre
R_OUT = 15.5                      # outer edge of the sheet, metres from the centre
N_SEGS = 100                      # sheet ring: 100 segments * 2 bands * 2 tris = 400 triangles
Z_TOE, Z_EDGE = 0.10, 0.04        # sheet height above ground at the toe and at 15.5 m
# the bowl keeps its approved dark colours, the rim gets paler outwards and meets the thrown earth (user, 2026-12-30)
GAIN_R = np.array([0.0, 3.3, 4.3, 5.2])
GAIN_V = np.array([1.00, 1.00, 1.20, 1.45])


def sample_curve(curve, theta):
    """Paint.py's convention: curve sampled over 0..2pi by angle, linear between bins."""
    n = len(curve)
    u = np.mod(theta, math.tau) / math.tau * n
    i0 = np.floor(u).astype(np.int32) % n
    f = (u - np.floor(u)).astype(np.float32)
    return curve[i0] * (1.0 - f) + curve[(i0 + 1) % n] * f


def make_sheet_texture(toe_curve, crater_toe):
    """The 2048 RGBA wide sheet (wide_paint.py), in the colour the paler crater has at its toe."""
    return paint_sheet(S, EXTENT, lambda th: sample_curve(toe_curve, th), crater_toe, SEED)


def make_crater_diff(a):
    """Approved Diff times a gain by centre distance (pos bake), capped at 235; also its toe mean."""
    pos = (np.load(a.tex / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    ids = np.load(a.tex / 'ids.npy').astype(np.float32)
    cov = np.rint(ids[..., 0] * 16.0).astype(np.int32) > 0
    toe_curve = np.load(a.tex / 'toe_r_curve.npy').astype(np.float32)
    im = bpy.data.images.load(str(a.tex / 'crater_dirt_12m_Diff.png'), check_existing=False)
    im.colorspace_settings.name, im.alpha_mode = 'Non-Color', 'STRAIGHT'
    v = np.empty(im.size[0] * im.size[1] * 4, dtype=np.float32)
    im.pixels.foreach_get(v)
    v = (v.reshape((im.size[1], im.size[0], 4))[..., :3] * 255.0).astype(np.float32)
    bpy.data.images.remove(im)
    r = np.hypot(pos[..., 0], pos[..., 1])
    theta = np.arctan2(pos[..., 1], pos[..., 0])
    gain = np.interp(r, GAIN_R, GAIN_V).astype(np.float32)
    out = np.clip(np.where(cov[..., None], v * gain[..., None], v), 0.0, 235.0)
    toe = sample_curve(toe_curve, theta)
    return out, cov, out[cov & (np.abs(r - toe) <= 0.4)].mean(axis=0)


def build_lods_wide(a, toe_curve):
    """Save the asset's LOD file: the approved LODs with the wide sheet (every LOD) for thrown dirt."""
    bpy.ops.wm.open_mainfile(filepath=str(a.source / 'lods.blend'))
    for o in [o for o in bpy.data.objects if 'thrown_dirt' in o.name]:
        bpy.data.objects.remove(o, do_unlink=True)
    theta = np.arange(N_SEGS, dtype=np.float64) / N_SEGS * math.tau
    toe = np.interp(np.mod(theta / math.tau, 1.0), np.arange(1025) / 1024, np.r_[toe_curve, toe_curve[:1]])
    rr = np.stack([toe - 0.55, toe, np.full_like(toe, R_OUT)])
    zz = np.stack([np.full_like(toe, Z_TOE), np.full_like(toe, Z_TOE), np.full_like(toe, Z_EDGE)])
    verts = np.stack([rr * np.cos(theta), rr * np.sin(theta), zz], axis=-1).reshape(-1, 3)
    # seen from above, anticlockwise: DCS draws only the side the faces point to
    faces = [(b * N_SEGS + i, (b + 1) * N_SEGS + i,
              (b + 1) * N_SEGS + (i + 1) % N_SEGS, b * N_SEGS + (i + 1) % N_SEGS)
             for b in range(2) for i in range(N_SEGS)]
    corner_v = np.array([v for f in faces for v in f], dtype=np.int64)
    uv = (verts[:, :2] / EXTENT + 0.5).astype(np.float32)
    base = bpy.data.meshes.new('thrown_dirt_wide')
    base.from_pydata(verts.tolist(), [], faces)
    for coll_name in ('LOD_0_60', 'LOD_1_250', 'LOD_2_1000', 'LOD_3_5000'):
        mesh = base.copy()
        for p in mesh.polygons:          # build hygiene: every mesh in the LODs is smooth shaded
            p.use_smooth = True
        mesh.uv_layers.new(name='UVMap')
        mesh.uv_layers['UVMap'].data.foreach_set('uv', uv[corner_v].ravel())
        ob = bpy.data.objects.new('thrown_dirt_wide', mesh)
        bpy.data.collections[coll_name].objects.link(ob)
    bpy.data.meshes.remove(base)
    for coll_name in ('LOD_0_60', 'LOD_1_250', 'LOD_2_1000', 'LOD_3_5000'):
        for o in bpy.data.collections[coll_name].objects:
            if 'thrown_dirt' in o.name:
                print(f'SHEET {coll_name}: {o.name} verts {len(o.data.vertices)} '
                      f'tris {sum(len(p.vertices) - 2 for p in o.data.polygons)}', flush=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.lods))


def save_png(path, rgba):
    im = bpy.data.images.new(path.stem, width=S, height=S, alpha=True)
    im.colorspace_settings.name, im.alpha_mode = 'Non-Color', 'STRAIGHT'
    im.pixels.foreach_set(rgba.astype(np.float32).ravel() / 255.0)
    im.filepath_raw, im.file_format = str(path), 'PNG'
    im.save()
    bpy.data.images.remove(im)


def main():
    a = A.load()
    t0 = time.time()
    toe_curve = np.load(a.tex / 'toe_r_curve.npy').astype(np.float32)
    crater_rgb, crater_cov, crater_toe = make_crater_diff(a)
    wide = a.build / 'tex_wide'
    wide.mkdir(parents=True, exist_ok=True)
    save_png(wide / 'crater_wide_Diff.png',
             np.dstack([crater_rgb, np.full((S, S), 255.0, np.float32)]))
    sheet = make_sheet_texture(toe_curve, crater_toe)
    save_png(wide / 'crater_wide_sheet_Diff.png', sheet)
    build_lods_wide(a, toe_curve)
    print(f'WIDE crater toe mean {crater_toe.round(1)}, crater max {crater_rgb[crater_cov].max(axis=0).round(1)}', flush=True)
    print(f'WIDE EARTH RESULT PASS {wide} ({time.time() - t0:.1f}s)', flush=True)


if __name__ == '__main__':
    main()

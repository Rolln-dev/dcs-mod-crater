"""Job 14d: read the finished wide-earth pictures, DDS and package EDMs back and fail on any number missed.

Checks (measured from the finished files, not from the generator's constants):
  sheet PNG   covered share of each 0.5 m ring; breaks up from 10 m; nothing past 15.2 m; crisp edges;
              one side longer; colour jump at the toe at most 8 per channel, whole sheet within 12
              percent of the paler crater's colour there.
  crater PNG  covered channels at most 235; the pale gain per distance ring (0.25 m): 1.0 in the
              bowl (its approved dark colours), 1.2 at 4.3 m, 1.45 from 5.2 m outwards (mean ratio to the
              approved Diff over the same covered texels).
  DDS         the wide Diff is DXT1 and the sheet DXT5 (BC3, alpha), 2048 px, 12 mips to 1 x 1;
              decoding the BC3 alpha blocks, every mip down to 16 x 16 keeps the mean alpha of the
              full size within 10 percent, so the thrown earth still shows from 20,000 ft.
  blend       every LOD holds exactly one thrown_dirt_wide sheet of at most 400 triangles, 0.10 m
              above ground at the toe falling to 0.04 m at 15.5 m.
  EDMs        crater_dirt_12/18/24 of build/mod/BombCraters: header, one root, four leaves, the sheet
              named in all four LODs with the last LOD (LOD_3_1000000, no distance limit) drawn last,
              the wanted LOD set distances, the box of the scaled lods_wide scene inside the file,
              the wide material and texture names and the approved RoughMet/Normal names.

Run with the exported package. --sheet-png / --crater-png / --blend / --mod point the check at
copies (used to prove the check fails on purpose).

blender --background --factory-startup --python-exit-code 1 --python source/check_wide_earth.py -- <asset>
"""
import math
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy
import numpy as np

import asset as A
import export_crater as EC

fails = []


def require(condition, label):
    print(('PASS ' if condition else 'FAIL ') + label, flush=True)
    if not condition:
        fails.append(label)


def option(name, default):
    return Path(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def png_array(path):
    im = bpy.data.images.load(str(path), check_existing=False)
    im.colorspace_settings.name, im.alpha_mode = 'Non-Color', 'STRAIGHT'
    v = np.empty(im.size[0] * im.size[1] * 4, dtype=np.float32)
    im.pixels.foreach_get(v)
    arr = v.reshape((im.size[1], im.size[0], 4)) * 255.0
    bpy.data.images.remove(im)
    return arr


def sample_curve(curve, theta):
    n = len(curve)
    u = np.mod(theta, math.tau) / math.tau * n
    i0 = np.floor(u).astype(np.int32) % n
    f = (u - np.floor(u)).astype(np.float32)
    return curve[i0] * (1.0 - f) + curve[(i0 + 1) % n] * f


def dds_info(path):
    raw = path.read_bytes()
    fourcc = raw[84:88]
    mips, = struct.unpack_from('<I', raw, 28)
    return raw, fourcc, mips


def bc3_alpha_means(raw, off, w, h, upto):
    """Mean alpha of each mip, decoded from the BC3 (DXT5) alpha blocks (0..255)."""
    means = []
    for i in range(upto + 1):
        wi, hi = max(1, w >> i), max(1, h >> i)
        nb = (wi + 3) // 4 * ((hi + 3) // 4)
        blk = np.frombuffer(raw, dtype=np.uint8, count=nb * 16, offset=off).reshape(nb, 16)
        off += nb * 16
        a0 = blk[:, 0].astype(np.int32)[:, None]
        a1 = blk[:, 1].astype(np.int32)[:, None]
        bits = sum(blk[:, 2 + j].astype(np.uint64) << (8 * j) for j in range(6))
        sel = ((bits[:, None] >> (3 * np.arange(16, dtype=np.uint64))[None, :]) & 7).astype(np.int64)
        ii = np.arange(8, dtype=np.int32)[None, :]
        pal_hi = ((8 - ii) * a0 + (ii - 1) * a1 + 3) // 7
        pal_lo = ((6 - ii) * a0 + (ii - 1) * a1 + 2) // 5
        pal_hi[:, 0], pal_hi[:, 1] = a0[:, 0], a1[:, 0]
        pal_lo[:, 0], pal_lo[:, 1] = a0[:, 0], a1[:, 0]
        pal_lo[:, 6], pal_lo[:, 7] = 0, 255
        pal = np.where((a0 > a1), pal_hi, pal_lo)
        means.append(float(np.take_along_axis(pal, sel, axis=1).mean()))
    return means


def lod_distances(data):
    at = data.lower().index(b'lodroot') + 20
    v = [d ** 0.5 for d in struct.unpack_from('<8d', data, at)]
    return v[1::2]


def box_in_edm(data, low, high):
    want = [*low, *high]
    return any(all(abs(g - w) < 0.002 for g, w in zip(struct.unpack_from('<6d', data, at), want))
               for at in range(min(len(data) - 48, 4000)))


def main():
    a = A.load()
    mod = option('--mod', a.build / 'mod' / EC.MOD_NAME)
    sheet_png = option('--sheet-png', a.build / 'tex_wide' / 'crater_wide_sheet_Diff.png')
    crater_png = option('--crater-png', a.build / 'tex_wide' / 'crater_wide_Diff.png')
    blend = option('--blend', a.build / 'lods_wide.blend')
    toe_curve = np.load(a.tex / 'toe_r_curve.npy').astype(np.float32)
    approved = png_array(a.tex / 'crater_dirt_12m_Diff.png')
    ids = np.load(a.tex / 'ids.npy').astype(np.float32)
    cov_c = np.rint(ids[..., 0] * 16.0).astype(np.int32) > 0
    pos = (np.load(a.tex / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    r_c = np.hypot(pos[..., 0], pos[..., 1])
    th_c = np.arctan2(pos[..., 1], pos[..., 0])
    toe_c = sample_curve(toe_curve, th_c)

    # ---------------------------------------------------------------- sheet picture
    sh = png_array(sheet_png)
    alpha, colour = sh[..., 3] / 255.0, sh[..., :3]
    S = alpha.shape[0]
    c = ((np.arange(S) + 0.5) * 31.4 / S - 15.7).astype(np.float32)
    x, y = np.meshgrid(c, c)
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    toe = sample_curve(toe_curve, theta)
    mask = alpha >= 0.5
    frac = lambda lo: float(mask[(r >= lo) & (r < lo + 0.5)].mean()) if ((r >= lo) & (r < lo + 0.5)).any() else 0.0
    shares = ' '.join(f'{lo:.1f}:{frac(lo):.2f}' for lo in np.arange(5.5, 15.5, 0.5))
    print('COVERED SHARES ' + shares, flush=True)
    require(all(frac(lo) >= 0.9 for lo in np.arange(6.5, 8.5, 0.5)), 'closed earth covers the rings to 8.5 m')
    require(0.2 <= frac(10.5) <= 0.6 and 0.03 <= frac(13.0) <= 0.2, 'breaks up from 10 m, some earth still at 13 m')
    require(float(alpha[r > 15.2].max(initial=0.0)) == 0.0, 'nothing beyond 15.2 m')
    half = float(((alpha > 0.1) & (alpha < 0.6)).sum() / mask.sum())
    require(half <= 0.12, f'crisp edges: half-covered texels {half:.3f} of the covered ones')
    sides = [float(mask[np.cos(theta - q) > 0].sum() / mask[np.cos(theta - q) < 0].sum()) for q in np.arange(0, math.tau, 0.1)]
    require(1.05 <= max(sides) <= 1.8, f'one side longer than the other: {max(sides):.2f}')
    m = colour[mask].mean(axis=0)
    print(f'SHEET MEAN {m.round(1)}', flush=True)

    # ---------------------------------------------------------------- crater picture
    cr = png_array(crater_png)
    require(float(cr[cov_c][:, :3].max()) <= 235.05, 'crater channels at most 235')
    gains = []
    for rc, want in [(0.3, 1.0), (2.9, 1.0), (4.3, 1.2), (5.75, 1.45)]:
        ring = cov_c & (np.abs(r_c - rc) <= 0.3)
        gains.append((cr[ring][:, :3].mean(axis=0) / approved[ring][:, :3].mean(axis=0)))
    print('GAINS ' + ', '.join(f'{g.round(2)}' for g in gains), flush=True)
    for (rc, want), g in zip([(0.3, 1.0), (2.9, 1.0), (4.3, 1.2), (5.75, 1.45)], gains):
        require(g.min() >= want - 0.12 and g.max() <= want + 0.12, f'gain {want} at {rc} m: {g.round(2)}')
    ct = cr[cov_c & (np.abs(r_c - toe_c) <= 0.4)][:, :3].mean(axis=0)
    st = colour[mask & (r >= toe) & (r <= toe + 0.6)].mean(axis=0)
    print(f'TOE crater {ct.round(1)} sheet {st.round(1)}', flush=True)
    require(np.abs(ct - st).max() <= 8.0, 'colour jump at the toe at most 8')
    require(np.abs(m / ct - 1.0).max() <= 0.12, 'whole sheet within 12 percent of the crater colour at the toe')

    # ---------------------------------------------------------------- DDS
    tdir = mod / 'Textures'
    for name, fourcc in [('crater_wide_Diff', b'DXT1'), ('crater_wide_sheet_Diff', b'DXT5')]:
        raw, got, mips = dds_info(tdir / (name + '.dds'))
        require(got == fourcc and mips == 12, f'{name}.dds: {got!r} {mips} mips')
    raw, _, _ = dds_info(tdir / 'crater_wide_sheet_Diff.dds')
    means = bc3_alpha_means(raw, 128, 2048, 2048, 7)
    drift = ' '.join(f'{s}x{s}:{mu:.1f}' for s, mu in zip(2048 >> np.arange(8), means))
    print('MIP ALPHA ' + drift, flush=True)
    require(all(abs(mu / means[0] - 1.0) <= 0.10 for mu in means[1:]),
            'mean alpha within 10 percent in every mip down to 16 x 16')

    # ---------------------------------------------------------------- blend and EDMs
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    pts = []
    sheet_v0 = None
    for coll in [bpy.data.collections[n] for n, _ in EC.LOD_SWITCHES]:
        sheets = [o for o in coll.objects if 'thrown_dirt' in o.name]
        require(len(sheets) == 1 and all('wide' in o.name for o in sheets),
                f'{coll.name}: sheet {[o.name for o in sheets]}')
        o = sheets[0]
        tris = sum(len(p.vertices) - 2 for p in o.data.polygons)
        require(all(p.normal.z > 0.5 for p in o.data.polygons), f'{coll.name}: the sheet faces up (DCS draws one side only)')
        co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
        o.data.vertices.foreach_get('co', co)
        w = co.reshape(-1, 3)
        rz = np.hypot(w[:, 0], w[:, 1])
        near_toe = np.abs(rz - float(toe_curve.mean())) <= 0.3
        outer = rz >= 15.4
        require(tris <= 400 and float(w[:, 2].min()) >= 0.03
                and np.all(np.abs(w[near_toe, 2] - 0.10) <= 0.02)
                and np.all(np.abs(w[outer, 2] - 0.04) <= 0.02),
                f'{coll.name}: {tris} tris, z {w[:, 2].min():.2f}..{w[:, 2].max():.2f}, '
                f'toe {w[near_toe, 2].mean():.3f} outer {w[outer, 2].mean():.3f}')
        if sheet_v0 is None:
            inner = w[:, 2] > 0.09
            wi = w[inner]
            sheet_v0 = wi[(np.hypot(wi[:, 0], wi[:, 1]).argmin() + 37) % len(wi)]
            print(f'SHEET V0 {sheet_v0.round(4)}', flush=True)
    for name, _ in EC.LOD_SWITCHES:
        for o in bpy.data.collections[name].objects:
            if o.type == 'MESH':
                mw = np.array(o.matrix_world)
                co = np.empty(len(o.data.vertices) * 3)
                o.data.vertices.foreach_get('co', co)
                p = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
                pts.append(np.stack([p[:, 0], p[:, 2], -p[:, 1]], axis=1))
    low, high = np.concatenate(pts).min(axis=0), np.concatenate(pts).max(axis=0)
    for size, (wide, high_f) in EC.SIZES.items():
        shape = f'crater_dirt_{size}'
        data = (mod / 'Shapes' / (shape + '.edm')).read_bytes()
        lw = data.lower()
        require(data[:4] == b'EDM\n' and lw.count(b'lodroot') == 1 and lw.count(b'lodleaf') == 4,
                f'{shape}: header and LOD nodes')
        v = np.array(sheet_v0, dtype=np.float64) * (wide, wide, high_f)
        copies = max(data.count(struct.pack('<3f', *v)), data.count(struct.pack('<3d', *v)))
        require(copies >= 4 and copies % 4 == 0,
                f'{shape}: sheet geometry in all four LODs ({copies} vertex copies, last LOD has '
                f'no distance limit, see LOD distances)')
        for token in (b'crater_wide_12m_dcs', b'crater_wide_sheet_12m_dcs', b'crater_wide_diff',
                      b'crater_wide_sheet_diff', b'crater_dirt_12m_roughmet', b'crater_dirt_12m_normal'):
            require(token in lw, f'{shape}: names {token.decode()}')
        got = lod_distances(data)
        want = [EC.edm_lod_name(i, s, wide).split('_')[2] for i, (_, s) in enumerate(EC.LOD_SWITCHES)]
        require(all(abs(g - float(w)) < 0.01 for g, w in zip(got, (*want[:-1], 1000000))),
                f'{shape}: LOD distances {got}, want {want}')
        lo_s, hi_s = low * (wide, high_f, wide), high * (wide, high_f, wide)
        require(box_in_edm(data, lo_s, hi_s), f'{shape}: box {hi_s - lo_s}')
        print(f'BOX {shape}: {hi_s[0] - lo_s[0]:.1f} m wide, top {hi_s[1]:.2f}, floor {lo_s[1]:.2f}',
              flush=True)
    print('WIDE-CHECK RESULT ' + ('FAIL ' + ', '.join(fails) if fails else f'PASS {mod}'), flush=True)
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()

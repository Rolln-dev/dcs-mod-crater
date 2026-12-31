"""Measure the finished paint maps, UV stretch, clod grounding/match, dark specks, crumb sharpness,
and thrown-dirt sheet against Ticket 05 acceptance.

Measures ONLY finished files (model.blend + PNG textures + baked geometry masks).
Supports optional overrides (--blend, --diff, --roughmet, --normal, --ao, --sheet, --texdir)
so broken copies AND the round 1 snapshot can be tested without modifying the real build outputs.

blender --background --factory-startup --python-exit-code 1 --python source/check_paint.py -- <asset> [opts]
"""
import colorsys
import math
import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

import asset as A

# Brief targets (sRGB 0..255) from models/crater/brief.md
BRIEF_TARGETS = {
    'crest': (106.0, 95.0, 76.0),
    'outer': ( 86.0,  77.0, 61.0),
    'floor': ( 53.0,  47.0, 37.0),
    'sheet': ( 86.0,  77.0, 61.0),
}
SHEET_UV_EXTENT = 8.75  # [-8.75, +8.75] m planar UV on 1024 RGBA sheet


def load_png_bottom_up(path):
    """Load a PNG via Blender image API into float32 (H, W, 4) in [0, 255] bottom-to-top."""
    im = bpy.data.images.load(str(path), check_existing=False)
    w, h = im.size[0], im.size[1]
    ch = im.channels
    buf = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(buf)
    arr = buf.reshape(h, w, 4) * 255.0
    bpy.data.images.remove(im)
    return arr, w, h, ch


def rgb_saturation(rgb):
    r, g, b = float(rgb[0]) / 255.0, float(rgb[1]) / 255.0, float(rgb[2]) / 255.0
    _, s, _ = colorsys.rgb_to_hsv(max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)))
    return s


def sample_curve(curve, theta):
    n = len(curve)
    u = np.mod(theta, math.tau) / math.tau * n
    i0 = np.floor(u).astype(np.int32) % n
    i1 = (i0 + 1) % n
    f = u - np.floor(u)
    return curve[i0] * (1.0 - f) + curve[i1] * f


def dilate_mask_8px(cov, radius=8):
    """Exact Euclidean dilation within <= radius texels using pure NumPy."""
    h, w = cov.shape
    out = cov.copy()
    r2 = radius * radius
    for dy in range(-radius, radius + 1):
        max_dx = int(math.floor(math.sqrt(r2 - dy * dy)))
        y_src_s = max(0, -dy)
        y_src_e = min(h, h - dy)
        y_dst_s = max(0, dy)
        y_dst_e = min(h, h + dy)
        for dx in range(-max_dx, max_dx + 1):
            if dx == 0 and dy == 0:
                continue
            x_src_s = max(0, -dx)
            x_src_e = min(w, w - dx)
            x_dst_s = max(0, dx)
            x_dst_e = min(w, w + dx)
            out[y_dst_s:y_dst_e, x_dst_s:x_dst_e] |= cov[y_src_s:y_src_e, x_src_s:x_src_e]
    return out


def box_sum_2d(arr, k):
    """Fast O(H*W) separable box sum of size k (odd) using integral image, pure NumPy."""
    r = k // 2
    p = np.pad(arr.astype(np.float64), ((r, r), (r, r)), mode='edge')
    cs = np.cumsum(p, axis=0)
    cs = np.vstack([np.zeros((1, cs.shape[1])), cs])
    v = cs[k:, :] - cs[:-k, :]
    cs2 = np.cumsum(v, axis=1)
    cs2 = np.hstack([np.zeros((cs2.shape[0], 1)), cs2])
    return (cs2[:, k:] - cs2[:, :-k]).astype(np.float32)


def gaussian_blur_2d(arr, sigma):
    """Fast separable 1D Gaussian convolution in pure NumPy (no scipy needed inside Blender)."""
    rad = max(1, int(math.ceil(3.0 * sigma)))
    x = np.arange(-rad, rad + 1, dtype=np.float32)
    ker = np.exp(-0.5 * (x / sigma) ** 2)
    ker /= ker.sum()
    p = np.pad(arr.astype(np.float32), ((0, 0), (rad, rad)), mode='edge')
    tmp = np.zeros_like(arr, dtype=np.float32)
    for i, w in enumerate(ker):
        tmp += w * p[:, i:i + arr.shape[1]]
    p2 = np.pad(tmp, ((rad, rad), (0, 0)), mode='edge')
    out = np.zeros_like(arr, dtype=np.float32)
    for i, w in enumerate(ker):
        out += w * p2[i:i + arr.shape[0], :]
    return out


def projected_crumb_chords(lum, pos, rim):
    """Measure contiguous bright chip cores on two UV axes in world metres.

    Remove the soil tone at ~20 cm before thresholding. A chord is a lower bound
    on a chip's width, not a diameter estimate; reject runs ending at the mask edge.
    """
    bright = (lum - gaussian_blur_2d(lum, 9.0) >= 8.0) & rim
    lengths = []
    for axis in (0, 1):
        on = bright if axis == 0 else bright.T
        mask = rim if axis == 0 else rim.T
        p = pos if axis == 0 else pos.transpose(1, 0, 2)
        starts = np.argwhere(on[:, 1:-1] & ~on[:, :-2])
        ends = np.argwhere(on[:, 1:-1] & ~on[:, 2:])
        # A bright run touching any texture border cannot be paired reliably.
        if len(starts) != len(ends) or np.any(starts[:, 0] != ends[:, 0]):
            raise ValueError('crumb chord mask touches atlas border')
        row = starts[:, 0]
        lo, hi = starts[:, 1] + 1, ends[:, 1] + 1
        keep = (hi - lo >= 2) & mask[row, lo - 1] & mask[row, hi + 1]
        row, lo, hi = row[keep], lo[keep], hi[keep]
        delta = 0.5 * (p[row, hi + 1] + p[row, hi] - p[row, lo] - p[row, lo - 1])
        lengths.extend(np.linalg.norm(delta, axis=1))
    return np.asarray(lengths)


def measure_outer_slope_anisotropy(rim_obj, crest_curve):
    """Compute UV-to-3D Jacobian singular value ratio (longest/shortest) for every outer-slope triangle."""
    mesh = rim_obj.data
    mesh.calc_loop_triangles()
    uv_layer = mesh.uv_layers.active.data
    mat = rim_obj.matrix_world

    ratios = []
    areas = []
    for tri in mesh.loop_triangles:
        p = [mat @ mesh.vertices[vi].co for vi in tri.vertices]
        ctr = (p[0] + p[1] + p[2]) / 3.0
        if ctr.z <= 0.02:
            continue
        r = math.hypot(ctr.x, ctr.y)
        ang = math.atan2(ctr.y, ctr.x)
        rc = float(sample_curve(crest_curve, ang))
        if r < rc:
            continue

        e1 = p[1] - p[0]
        e2 = p[2] - p[0]
        n = e1.cross(e2)
        area = 0.5 * n.length
        if area < 1e-8:
            continue

        t1 = e1.normalized()
        t2 = n.normalized().cross(t1)
        x1, y1 = e1.dot(t1), e1.dot(t2)
        x2, y2 = e2.dot(t1), e2.dot(t2)
        det_p = x1 * y2 - x2 * y1
        if abs(det_p) < 1e-10:
            continue

        u0 = uv_layer[tri.loops[0]].uv
        u1 = uv_layer[tri.loops[1]].uv
        u2 = uv_layer[tri.loops[2]].uv
        du1, dv1 = u1.x - u0.x, u1.y - u0.y
        du2, dv2 = u2.x - u0.x, u2.y - u0.y

        inv_p = np.array([[y2, -x2], [-y1, x1]], dtype=np.float64) / det_p
        d_uv = np.array([[du1, du2], [dv1, dv2]], dtype=np.float64)
        J = d_uv @ inv_p
        sv = np.linalg.svd(J, compute_uv=False)
        ratio = 99.0 if sv[1] < 1e-12 else float(sv[0] / sv[1])
        ratios.append(ratio)
        areas.append(area)

    if not ratios:
        return 0.0, 99.0, 99.0
    r_arr = np.array(ratios, dtype=np.float64)
    a_arr = np.array(areas, dtype=np.float64)
    pct_area = float(np.sum(a_arr[r_arr <= 1.50]) / np.sum(a_arr)) * 100.0
    pct_cnt = float(np.mean(r_arr <= 1.50)) * 100.0
    p95 = float(np.percentile(r_arr, 95))
    return min(pct_area, pct_cnt), p95, float(r_arr.max())


def measure_clod_lower_corners(clod_objs, rim_bvh, toe_curve):
    """Check that EVERY lower corner (z <= z_min + 0.35*height) of EVERY clod is >= 0.010 m under the surface."""
    bad_clods = 0
    bad_verts = 0
    total_clods = 0
    worst_burial = 9.0

    for o in clod_objs:
        m = o.data
        mat = o.matrix_world
        n = len(m.vertices)
        if n == 0:
            continue
        adj = [[] for _ in range(n)]
        for e in m.edges:
            adj[e.vertices[0]].append(e.vertices[1])
            adj[e.vertices[1]].append(e.vertices[0])
        seen = [-1] * n
        for i in range(n):
            if seen[i] != -1:
                continue
            q = deque([i])
            seen[i] = 1
            idxs = []
            while q:
                u = q.popleft()
                idxs.append(u)
                for w in adj[u]:
                    if seen[w] == -1:
                        seen[w] = 1
                        q.append(w)
            if len(idxs) < 4:
                continue
            total_clods += 1
            pts = [mat @ m.vertices[k].co for k in idxs]
            zs = [p.z for p in pts]
            zmin, zmax = min(zs), max(zs)
            h = max(zmax - zmin, 1e-5)
            c_bad = False
            for p in pts:
                if p.z <= zmin + 0.35 * h:
                    r = math.hypot(p.x, p.y)
                    ang = math.atan2(p.y, p.x)
                    rt = float(sample_curve(toe_curve, ang))
                    if r <= rt + 0.02:
                        loc, _, _, _ = rim_bvh.ray_cast(Vector((p.x, p.y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
                        sup = float(loc.z) if loc is not None else 0.0
                    else:
                        sup = 0.0
                    burial = sup - float(p.z)
                    worst_burial = min(worst_burial, burial)
                    if burial < 0.010:
                        bad_verts += 1
                        c_bad = True
            if c_bad:
                bad_clods += 1
    return total_clods, bad_clods, bad_verts, worst_burial


def sample_bilinear_bottom_up(img_arr, u, v):
    h, w = img_arr.shape[:2]
    x = np.clip(u, 0.0, 1.0) * (w - 1)
    y = np.clip(v, 0.0, 1.0) * (h - 1)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = x - x0
    fy = y - y0
    c00 = img_arr[y0, x0]
    c10 = img_arr[y0, x1]
    c01 = img_arr[y1, x0]
    c11 = img_arr[y1, x1]
    if img_arr.ndim == 3:
        fx = fx[..., None] if np.ndim(fx) else fx
        fy = fy[..., None] if np.ndim(fy) else fy
    return (c00 * (1 - fx) + c10 * fx) * (1 - fy) + (c01 * (1 - fx) + c11 * fx) * fy


def parse_opts(argv):
    opts = {}
    i = 0
    while i < len(argv):
        if argv[i].startswith('--') and i + 1 < len(argv):
            opts[argv[i][2:]] = Path(argv[i + 1])
            i += 2
        else:
            i += 1
    return opts


def main():
    a = A.load()
    opts = parse_opts(A.args()[1:])

    tex_dir = opts.get('texdir', a.tex)
    tex_stem = a.materials[a.main]['tex']
    sheet_stem = a.materials['crater_sheet']['tex']

    blend_path = opts.get('blend', a.model)
    diff_path = opts.get('diff', tex_dir / f'{tex_stem}_Diff.png')
    rm_path = opts.get('roughmet', tex_dir / f'{tex_stem}_RoughMet.png')
    norm_path = opts.get('normal', tex_dir / f'{tex_stem}_Normal.png')
    ao_path = opts.get('ao', tex_dir / f'{tex_stem}_AO.png')
    sheet_path = opts.get('sheet', tex_dir / f'{sheet_stem}_Diff.png')

    bad = []

    def check(cond, label, measured, limit):
        status = 'PASS' if cond else 'FAIL'
        print(f'{status} {label}: measured={measured} | limit={limit}')
        if not cond:
            bad.append(f'{label}: {measured} (limit {limit})')

    # =========================================================================
    # 1. TEXTURE SIZES & FORMATS
    # =========================================================================
    missing = [p.name for p in (diff_path, rm_path, norm_path, sheet_path) if not p.is_file()]
    check(len(missing) == 0, 'textures_present', f'missing={missing}' if missing else 'all 4 present', 'Diff, RoughMet, Normal, sheet_Diff')
    if missing:
        print('PAINT RESULT FAIL (missing textures)')
        sys.exit(1)

    diff_arr, dw, dh, _ = load_png_bottom_up(diff_path)
    rm_arr, rw, rh, _ = load_png_bottom_up(rm_path)
    norm_arr, nw, nh, _ = load_png_bottom_up(norm_path)
    sheet_arr, sw, sh, sch = load_png_bottom_up(sheet_path)
    # Check shipped AO channel (RoughMet R) for dark specks on the finished texture set!
    ao_map = rm_arr[..., 0] / 255.0

    diff_rgb = diff_arr[..., :3]
    rm_rgb = rm_arr[..., :3] / 255.0
    norm_rgb = norm_arr[..., :3]
    sheet_rgb = sheet_arr[..., :3]
    sheet_alpha = sheet_arr[..., 3] / 255.0

    sizes_ok = (dw == 2048 and dh == 2048 and rw == 2048 and rh == 2048 and nw == 2048 and nh == 2048 and sw == 1024 and sh == 1024 and sch == 4)
    check(sizes_ok, 'texture_sizes',
          f'Diff={dw}x{dh}, RoughMet={rw}x{rh}, Normal={nw}x{nh}, Sheet={sw}x{sh}({sch}ch)',
          'Crater=2048x2048, Sheet=1024x1024(4ch RGBA)')

    # Load baked geometry masks from tex_dir
    pos = (np.load(tex_dir / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    nor = np.load(tex_dir / 'nor.npy').astype(np.float32) * 2.0 - 1.0
    ids = np.load(tex_dir / 'ids.npy').astype(np.float32)
    toe_curve = np.load(tex_dir / 'toe_r_curve.npy').astype(np.float32)
    crest_curve = np.load(tex_dir / 'crest_r_curve.npy').astype(np.float32)

    paint_id = np.rint(ids[..., 0] * 16.0).astype(np.int32)
    clod_uid = np.rint(ids[..., 2] * 200.0).astype(np.int32)
    cov = paint_id > 0
    is_dirt = (paint_id == a.paints.index('dirt') + 1)
    is_clod = (paint_id == a.paints.index('clod') + 1)
    is_wood = (paint_id == a.paints.index('wood') + 1)

    x, y, z = pos[..., 0], pos[..., 1], pos[..., 2]
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    rc = sample_curve(crest_curve, theta)
    rt = sample_curve(toe_curve, theta)

    m_floor = is_dirt & (r <= 2.50) & (z >= 0.05)
    m_crest = is_dirt & (np.abs(r - rc) <= 0.65) & (z >= 0.55)
    m_outer = is_dirt & (r > rc + 0.40) & (z >= 0.02)
    m_inner = is_dirt & (r > 2.50) & (r < rc - 0.55) & (z >= 0.05)

    # =========================================================================
    # 2. AVERAGE COLOUR PER ZONE WITHIN 8 OF BRIEF + NEUTRAL BROWN + SATURATION
    # =========================================================================
    avg_crest = diff_rgb[m_crest].mean(axis=0)
    avg_outer = diff_rgb[m_outer].mean(axis=0)
    avg_floor = diff_rgb[m_floor].mean(axis=0)
    avg_inner = diff_rgb[m_inner].mean(axis=0)
    avg_clods = diff_rgb[is_clod].mean(axis=0)
    avg_sticks = diff_rgb[is_wood].mean(axis=0)
    w_sh = float(sheet_alpha.sum())
    avg_sheet = (sheet_rgb * sheet_alpha[..., None]).sum(axis=(0, 1)) / max(w_sh, 1e-6)

    for zname, avg in [('crest', avg_crest), ('outer', avg_outer), ('floor', avg_floor), ('sheet', avg_sheet)]:
        tgt = np.array(BRIEF_TARGETS[zname], dtype=np.float64)
        err = float(np.max(np.abs(avg - tgt)))
        check(err <= 8.0, f'zone_avg_{zname}',
              f'({avg[0]:.1f},{avg[1]:.1f},{avg[2]:.1f}) max_err={err:.1f}',
              f'({tgt[0]:.0f},{tgt[1]:.0f},{tgt[2]:.0f}) ±8')

    inner_between = bool(np.all(avg_inner > avg_floor + 2.0) and np.all(avg_inner < avg_crest - 2.0))
    check(inner_between, 'zone_avg_inner_between',
          f'({avg_inner[0]:.1f},{avg_inner[1]:.1f},{avg_inner[2]:.1f})',
          f'between floor ({avg_floor[0]:.0f},{avg_floor[1]:.0f},{avg_floor[2]:.0f}) and crest ({avg_crest[0]:.0f},{avg_crest[1]:.0f},{avg_crest[2]:.0f})')

    sticks_darker = float(avg_sticks.mean()) < float(avg_crest.mean()) - 6.0
    check(sticks_darker, 'zone_avg_sticks_darker_than_crest',
          f'({avg_sticks[0]:.1f},{avg_sticks[1]:.1f},{avg_sticks[2]:.1f}) lum={avg_sticks.mean():.1f}',
          f'< crest {avg_crest.mean():.1f} - 6')

    zones_all = {
        'crest': avg_crest, 'outer': avg_outer, 'inner': avg_inner,
        'floor': avg_floor, 'clods': avg_clods, 'sticks': avg_sticks, 'sheet': avg_sheet,
    }
    rgb_order_bad = [k for k, v in zones_all.items() if not (v[0] > v[1] > v[2])]
    check(len(rgb_order_bad) == 0, 'neutral_brown_r_gt_g_gt_b',
          'all zones R>G>B' if not rgb_order_bad else f'failed={rgb_order_bad}',
          'R > G > B everywhere on average')

    sats = {k: rgb_saturation(v) for k, v in zones_all.items()}
    max_sat_zone = max(sats, key=sats.get)
    max_sat = sats[max_sat_zone]
    check(max_sat <= 0.35, 'zone_saturation_max',
          f'{max_sat:.3f} ({max_sat_zone})', '<= 0.35')

    # =========================================================================
    # 3. DYNAMIC RANGE (< 1% OF COVERED TEXELS < 20 OR > 200)
    # =========================================================================
    cov_rgb = diff_rgb[cov]
    under_20 = float(np.mean(np.min(cov_rgb, axis=1) < 20.0)) * 100.0
    over_200 = float(np.mean(np.max(cov_rgb, axis=1) > 200.0)) * 100.0
    extreme_pct = float(np.mean((np.min(cov_rgb, axis=1) < 20.0) | (np.max(cov_rgb, axis=1) > 200.0))) * 100.0
    check(extreme_pct < 1.0, 'texel_dynamic_range',
          f'extreme={extreme_pct:.3f}% (<20: {under_20:.3f}%, >200: {over_200:.3f}%)',
          '< 1.0%')

    # =========================================================================
    # 4. NO UNPAINTED TEXEL INSIDE OR WITHIN 8 TEXELS OF A UV ISLAND
    # =========================================================================
    dilated_8 = dilate_mask_8px(cov, radius=8)
    unpainted_mask = dilated_8 & (np.max(diff_rgb, axis=-1) < 12.0)
    n_unpainted = int(np.sum(unpainted_mask))
    check(n_unpainted == 0, 'no_unpainted_within_8px_of_island',
          f'{n_unpainted} unpainted texels', '0 texels (max RGB >= 12 within 8 px)')

    # =========================================================================
    # 5. BRIGHTNESS DOES NOT FOLLOW COMPASS DIRECTION (CORRELATION < 0.1)
    # =========================================================================
    lum = 0.299 * diff_rgb[..., 0] + 0.587 * diff_rgb[..., 1] + 0.114 * diff_rgb[..., 2]
    slope_m = is_dirt & (z >= 0.02) & (np.hypot(nor[..., 0], nor[..., 1]) >= 0.08)
    l_s = lum[slope_m]
    nx_s = nor[..., 0][slope_m]
    ny_s = nor[..., 1][slope_m]
    corr_x = float(np.corrcoef(l_s, nx_s)[0, 1]) if len(l_s) > 10 else 0.0
    corr_y = float(np.corrcoef(l_s, ny_s)[0, 1]) if len(l_s) > 10 else 0.0
    max_corr = max(abs(corr_x), abs(corr_y))
    l_all = lum[is_dirt & (z >= 0.02)]
    cx_all = np.cos(theta[is_dirt & (z >= 0.02)])
    cy_all = np.sin(theta[is_dirt & (z >= 0.02)])
    corr_ax = float(np.corrcoef(l_all, cx_all)[0, 1]) if len(l_all) > 10 else 0.0
    corr_ay = float(np.corrcoef(l_all, cy_all)[0, 1]) if len(l_all) > 10 else 0.0
    max_corr_all = max(max_corr, abs(corr_ax), abs(corr_ay))
    check(max_corr_all < 0.10, 'no_directional_light_baked',
          f'normal=({corr_x:+.3f},{corr_y:+.3f}) azim=({corr_ax:+.3f},{corr_ay:+.3f}) max={max_corr_all:.3f}',
          '< 0.10')

    dry_m = (is_dirt | is_clod) & (r > 2.50) & (z >= 0.02)
    dry_rough_mean = float(rm_rgb[..., 1][dry_m].mean())
    floor_rough_min = float(rm_rgb[..., 1][m_floor].min())
    max_met = float(rm_rgb[..., 2][cov].max())
    check(0.85 <= dry_rough_mean <= 1.00 and floor_rough_min >= 0.65 and max_met <= 0.02,
          'roughness_matt_no_metal',
          f'dry_rough={dry_rough_mean:.3f}, floor_min={floor_rough_min:.3f}, max_met={max_met:.3f}',
          'dry 0.85..1.00, floor >=0.65, met <=0.02')

    # =========================================================================
    # 5b. ROUND 2 NEW CHECK A: EACH CLOD'S AVG COLOUR WITHIN 15% OF DIRT WITHIN 0.3 m
    # =========================================================================
    m_rim_above = is_dirt & (z >= 0.01)
    rim_xy = np.stack([x[m_rim_above], y[m_rim_above]], axis=1)[::8]
    rim_rgb_s = diff_rgb[m_rim_above][::8]
    # Also prepare sheet coordinates for scatter clods outside rim toe
    coords_sh = np.linspace(-SHEET_UV_EXTENT, SHEET_UV_EXTENT, sw, dtype=np.float32)
    xx_sh, yy_sh = np.meshgrid(coords_sh, coords_sh)

    unique_uids = np.unique(clod_uid[is_clod])
    unique_uids = unique_uids[unique_uids > 0]
    clod_color_fails = 0
    worst_clod_err = 0.0
    worst_clod_desc = ''
    for uid in unique_uids:
        mc = is_clod & (clod_uid == uid)
        if np.sum(mc) < 10:
            continue
        c_xy = np.array([float(x[mc].mean()), float(y[mc].mean())], dtype=np.float32)
        c_rgb = diff_rgb[mc].mean(axis=0)
        d2 = (rim_xy[:, 0] - c_xy[0]) ** 2 + (rim_xy[:, 1] - c_xy[1]) ** 2
        near_rim = d2 <= (0.30 ** 2)
        if np.any(near_rim):
            loc_rgb = rim_rgb_s[near_rim].mean(axis=0)
        else:
            # Scatter clod outside rim toe: compare against thrown-dirt sheet within 0.30 m (or sheet avg).
            ms_near = ((xx_sh - c_xy[0]) ** 2 + (yy_sh - c_xy[1]) ** 2) <= (0.30 ** 2)
            loc_rgb = sheet_rgb[ms_near].mean(axis=0) if np.any(ms_near) else avg_sheet
        rel_err = float(np.max(np.abs(c_rgb - loc_rgb) / np.maximum(loc_rgb, 1.0)))
        if rel_err > worst_clod_err:
            worst_clod_err = rel_err
            worst_clod_desc = f'uid={int(uid)} clod=({c_rgb[0]:.0f},{c_rgb[1]:.0f},{c_rgb[2]:.0f}) vs dirt=({loc_rgb[0]:.0f},{loc_rgb[1]:.0f},{loc_rgb[2]:.0f})'
        if rel_err > 0.15:
            clod_color_fails += 1
    check(clod_color_fails == 0, 'clod_colour_matches_local_dirt',
          f'fails={clod_color_fails}/{len(unique_uids)}, max_err={worst_clod_err*100:.1f}% ({worst_clod_desc})',
          '0 fails (every clod within 15% of dirt within 0.3 m)')

    # =========================================================================
    # 5c. ROUND 2 NEW CHECK B: NO DARK SPECK ON RIM (< 50% OF 5 cm LOCAL AVG, OR INVERTED NORMAL)
    # =========================================================================
    # 5 cm on rim (~7.1 mm/px) = 7 px radius -> 15x15 px box kernel!
    m_rim_z = is_dirt & (z >= 0.02)
    w_rim = m_rim_z.astype(np.float32)
    w_sum_5cm = box_sum_2d(w_rim, 15)
    lum_loc_5cm = box_sum_2d(lum * w_rim, 15) / np.maximum(w_sum_5cm, 1e-4)
    ao_loc_5cm = box_sum_2d(ao_map * w_rim, 15) / np.maximum(w_sum_5cm, 1e-4)
    n_speck_diff = int(np.sum(m_rim_z & (lum < 0.50 * lum_loc_5cm)))
    n_speck_ao = int(np.sum(m_rim_z & (ao_map < 0.50 * ao_loc_5cm)))
    n_inv_norm = int(np.sum(m_rim_z & (norm_rgb[..., 2] < 128.0)))
    total_specks = n_speck_diff + n_speck_ao + n_inv_norm
    check(total_specks == 0, 'no_dark_speck_on_rim',
          f'diff={n_speck_diff}, ao={n_speck_ao}, inv_norm={n_inv_norm}',
          '0 specks (none <50% of 5 cm local avg & 0 inverted normals)')

    # Crumb-scale tangent relief in half-metre world XY squares. Use only squares
    # with enough rim samples, and ignore the atlas edge and the buried skirt.
    m_co = is_dirt & (r >= rc - 0.65) & (z >= 0.05) & (box_sum_2d(w_rim, 19) == 361)
    d_crumb = gaussian_blur_2d(lum, 1.0) - gaussian_blur_2d(lum, 3.2)
    nx_t = (norm_rgb[..., 0] - 127.5) / 127.5
    ny_t = (norm_rgb[..., 1] - 127.5) / 127.5
    nc_x = gaussian_blur_2d(nx_t, 1.0) - gaussian_blur_2d(nx_t, 3.2)
    nc_y = gaussian_blur_2d(ny_t, 1.0) - gaussian_blur_2d(ny_t, 3.2)
    _, square = np.unique(np.floor(pos[m_co, :2] / 0.5).astype(np.int32), axis=0, return_inverse=True)
    count = np.bincount(square)
    norm_sq = nc_x[m_co] ** 2 + nc_y[m_co] ** 2
    relief = np.sqrt(np.bincount(square, weights=norm_sq) / np.maximum(count, 1))
    order = np.flatnonzero(count >= 1400)
    order = order[np.argsort(relief[order])]
    tenth = max(1, len(order) // 10)
    low, high = order[:tenth], order[-tenth:]
    strong = np.isin(square, high)
    weak_rms = float(relief[low].mean())
    strong_rms = float(relief[high].mean())
    ratio = strong_rms / max(weak_rms, 1e-4)
    diff_rms = float(np.sqrt(np.mean(d_crumb[m_co][strong] ** 2)))
    norm_rms = float(np.sqrt(np.mean(norm_sq[strong])))
    check(ratio >= 2.5, 'crumb_relief_varies_across_rim',
          f'{len(order)} squares, tenth RMS weak={weak_rms:.3f}, strong={strong_rms:.3f}, ratio={ratio:.2f}',
          'strongest tenth / weakest tenth >= 2.5 in 0.5 m squares')
    check(diff_rms >= 5.5 and norm_rms >= 0.17, 'crumb_sharpness_3_to_8_texels',
          f'strongest tenth: diffuse RMS={diff_rms:.2f}, normal RMS={norm_rms:.3f}',
          'diffuse RMS >= 5.5, normal RMS >= 0.17 (crumbly patches only)')
    chords = projected_crumb_chords(lum, pos, m_co)
    small = np.count_nonzero((chords >= 0.02) & (chords < 0.04))
    medium = np.count_nonzero((chords >= 0.04) & (chords < 0.08))
    large = np.count_nonzero((chords >= 0.08) & (chords <= 0.12))
    upper = np.count_nonzero((chords >= 0.105) & (chords <= 0.12))
    # Compare counts per centimetre: the smallest bin is half as wide.
    check(small >= 100 and 2 * small > medium > large >= 10 and upper >= 3, 'crumb_sizes_spread_2_to_12_cm',
          f'bright chords 2–4/4–8/8–12 cm: {small}/{medium}/{large} (10.5–12 cm: {upper})',
          'small >= 100, 2 × small > medium > large >= 10, upper >= 3')

    # =========================================================================
    # 6. MESH UV, CLOD LOWER CORNERS, & THROWN-DIRT SHEET GEOMETRY CHECKS
    # =========================================================================
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    col = bpy.data.collections.get(a.collection)
    rim_obj = bpy.data.objects.get(a.body)
    sheet_obj = bpy.data.objects.get('thrown_dirt')
    clod_objs = [o for o in (col.all_objects if col else []) if o.type == 'MESH' and o.name.startswith('clods')]

    check(rim_obj is not None and sheet_obj is not None, 'rim_and_sheet_objects_present',
          f'rim={rim_obj is not None}, sheet={sheet_obj is not None}', 'both present')
    if rim_obj is None or sheet_obj is None:
        print('PAINT RESULT FAIL (missing mesh objects)')
        sys.exit(1)

    dg = bpy.context.evaluated_depsgraph_get()
    rim_bvh = BVHTree.FromObject(rim_obj, dg)

    # 6a. ROUND 2 NEW CHECK C: EVERY LOWER CORNER OF EVERY CLOD >= 0.01 m UNDER SURFACE AT THAT SPOT
    n_cl, bad_cl, bad_v, worst_b = measure_clod_lower_corners(clod_objs, rim_bvh, toe_curve)
    check(bad_cl == 0, 'clod_lower_corners_buried',
          f'bad_clods={bad_cl}/{n_cl}, bad_verts={bad_v}, min_burial={worst_b:+.4f} m',
          '0 bad clods (every lower corner >= +0.010 m under local surface)')

    # 6b. Outer slope texel size ratio (longest / shortest) <= 1.5 for >= 95% of outer slope!
    pct_iso, p95_iso, max_iso = measure_outer_slope_anisotropy(rim_obj, crest_curve)
    check(pct_iso >= 95.0, 'outer_slope_texel_ratio',
          f'{pct_iso:.1f}% <= 1.5 (p95={p95_iso:.2f}, max={max_iso:.2f})',
          '>= 95.0% <= 1.5')

    # 6c. Sheet inner edge sits under the rim all the way round!
    sm = sheet_obj.data
    smat = sheet_obj.matrix_world
    edge_cnt = {}
    for poly in sm.polygons:
        vs = list(poly.vertices)
        for i in range(len(vs)):
            e = (min(vs[i], vs[(i + 1) % len(vs)]), max(vs[i], vs[(i + 1) % len(vs)]))
            edge_cnt[e] = edge_cnt.get(e, 0) + 1
    bnd_verts = set()
    for (v0, v1), cnt in edge_cnt.items():
        if cnt == 1:
            bnd_verts.add(v0)
            bnd_verts.add(v1)

    n_sec = 36
    all_bnd_r = [math.hypot((smat @ sm.vertices[vi].co).x, (smat @ sm.vertices[vi].co).y) for vi in bnd_verts]
    mid_r = 0.5 * (min(all_bnd_r) + max(all_bnd_r))
    inner_verts = []
    outer_verts = []
    for vi in bnd_verts:
        p = smat @ sm.vertices[vi].co
        rp = math.hypot(p.x, p.y)
        if rp < mid_r:
            inner_verts.append((vi, p, rp))
        else:
            outer_verts.append((vi, p, rp))

    inner_set = {vi for vi, _, _ in inner_verts}
    inner_pts = [p for _, p, _ in inner_verts]
    for (v0, v1), cnt in edge_cnt.items():
        if cnt == 1 and v0 in inner_set and v1 in inner_set:
            p0 = smat @ sm.vertices[v0].co
            p1 = smat @ sm.vertices[v1].co
            inner_pts.append(0.5 * (p0 + p1))

    sec_pts = [[] for _ in range(n_sec)]
    for p in inner_pts:
        sec = int(((math.atan2(p.y, p.x) + 1e-4) % math.tau) / math.tau * n_sec) % n_sec
        sec_pts[sec].append(p)

    exposed_sectors = 0
    worst_in_margin = 99.0
    worst_z_clearance = 99.0
    for sec in range(n_sec):
        if not sec_pts[sec]:
            exposed_sectors += 1
            continue
        for p in sec_pts[sec]:
            rp = math.hypot(p.x, p.y)
            ang = math.atan2(p.y, p.x)
            rt_s = float(sample_curve(toe_curve, ang))
            in_margin = rt_s - rp
            loc, _, _, _ = rim_bvh.ray_cast(Vector((p.x, p.y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
            z_rim = float(loc.z) if loc is not None else -9.0
            z_clear = z_rim - float(p.z)
            worst_in_margin = min(worst_in_margin, in_margin)
            worst_z_clearance = min(worst_z_clearance, z_clear)
            if in_margin <= 0.02 or z_clear <= 0.0:
                exposed_sectors += 1
                break
    check(exposed_sectors == 0, 'sheet_inner_edge_under_rim',
          f'exposed={exposed_sectors}/{n_sec}, min_in_toe={worst_in_margin:+.3f} m, min_under_z={worst_z_clearance:+.3f} m',
          '0 exposed sectors (inside toe & below rim all around)')

    # 6d. Sheet alpha == 0 on its outer edge
    uv_s = sm.uv_layers.active.data
    vert_uv = {}
    for poly in sm.polygons:
        for li in poly.loop_indices:
            vert_uv[sm.loops[li].vertex_index] = uv_s[li].uv
    outer_alphas = []
    outer_set = {vi for vi, _, _ in outer_verts}
    for (v0, v1), cnt in edge_cnt.items():
        if cnt == 1 and v0 in outer_set and v1 in outer_set:
            u0, u1 = vert_uv[v0], vert_uv[v1]
            for t in np.linspace(0.0, 1.0, 9):
                uu = u0.x * (1 - t) + u1.x * t
                vv = u0.y * (1 - t) + u1.y * t
                outer_alphas.append(float(sample_bilinear_bottom_up(sheet_alpha, uu, vv)))
    border_max = float(max(
        sheet_alpha[0, :].max(), sheet_alpha[-1, :].max(),
        sheet_alpha[:, 0].max(), sheet_alpha[:, -1].max(),
    ))
    max_outer_alpha = max(max(outer_alphas) if outer_alphas else 1.0, border_max)
    check(max_outer_alpha <= 0.004, 'sheet_outer_edge_alpha_zero',
          f'max_alpha={max_outer_alpha:.4f} (border={border_max:.4f})',
          '== 0 (<= 0.004)')

    # 6e. Sheet coverage falling with distance from toe
    rs = np.hypot(xx_sh, yy_sh)
    ths = np.arctan2(yy_sh, xx_sh)
    rts = sample_curve(toe_curve, ths)
    ds = rs - rts

    band_edges = [0.0, 0.45, 0.90, 1.35, 1.80, 2.25, 2.75]
    band_means = []
    for b0, b1 in zip(band_edges[:-1], band_edges[1:]):
        mb = (ds >= b0) & (ds < b1)
        band_means.append(float(sheet_alpha[mb].mean()) if np.any(mb) else 0.0)
    falling = all(band_means[i] > band_means[i + 1] + 0.002 for i in range(len(band_means) - 1))
    bm_str = ','.join(f'{v:.3f}' for v in band_means)
    check(falling, 'sheet_coverage_falling_with_distance',
          f'bands=[{bm_str}]', 'strictly decreasing from toe to outer edge')

    check(0.60 <= band_means[0] <= 0.80, 'sheet_first_band_coverage',
          f'mean alpha={band_means[0]:.3f} from 0 to 0.45 m beyond toe', '0.60..0.80')

    # 6f. Sheet finger length varying by at least 1.5 m (with bare bays near 0 m!)
    finger_reaches = []
    r_steps = np.linspace(0.0, 3.2, 65)
    for k in range(72):
        ang0 = math.tau * k / 72.0
        rt0 = float(sample_curve(toe_curve, ang0))
        d_reach = 0.0
        for dr in r_steps:
            rr = rt0 + dr
            if rr > SHEET_UV_EXTENT - 0.05:
                break
            a_vals = []
            for da in (-0.025, 0.0, 0.025):
                px = rr * math.cos(ang0 + da)
                py = rr * math.sin(ang0 + da)
                uu = 0.5 + px / (2.0 * SHEET_UV_EXTENT)
                vv = 0.5 + py / (2.0 * SHEET_UV_EXTENT)
                a_vals.append(float(sample_bilinear_bottom_up(sheet_alpha, uu, vv)))
            if sum(a_vals) / len(a_vals) >= 0.15:
                d_reach = float(dr)
        finger_reaches.append(d_reach)
    min_f = float(min(finger_reaches))
    max_f = float(max(finger_reaches))
    span_f = max_f - min_f
    check(span_f >= 1.50, 'sheet_finger_length_variation',
          f'span={span_f:.2f} m ({min_f:.2f}..{max_f:.2f} m past toe)',
          '>= 1.50 m')

    # 6g. Sheet colour at toe within 6 of rim's colour at toe
    m_rim_toe = is_dirt & (rt - r >= 0.05) & (rt - r <= 0.55) & (z >= 0.01)
    m_sheet_toe = (np.abs(ds) <= 0.25) & (sheet_alpha >= 0.50)
    rim_toe_avg = diff_rgb[m_rim_toe].mean(axis=0)
    sheet_toe_avg = sheet_rgb[m_sheet_toe].mean(axis=0)
    toe_diff = float(np.max(np.abs(sheet_toe_avg - rim_toe_avg)))
    check(toe_diff <= 6.0, 'sheet_toe_colour_matches_rim',
          f'sheet=({sheet_toe_avg[0]:.1f},{sheet_toe_avg[1]:.1f},{sheet_toe_avg[2]:.1f}) vs rim=({rim_toe_avg[0]:.1f},{rim_toe_avg[1]:.1f},{rim_toe_avg[2]:.1f}) max_diff={toe_diff:.1f}',
          '<= 6.0 per channel')

    print('PAINT RESULT', f'FAIL {len(bad)}' if bad else 'PASS')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()

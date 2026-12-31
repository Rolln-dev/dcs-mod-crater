"""Paint the 12 m pavement crater (2048 Diff + RoughMet + Normal) and 2048 RGBA see-through sheet.

Reads ONLY baked masks from build/tex/ (pos.npy, nor.npy, ids.npy, ao.npy, sculpt_rel_h.npy,
bend_r_curve.npy, lip_r_curve.npy, toe_r_curve.npy, is_notch_ang.npy, crack_starts.npy,
sheet_plate_mask.npy, sheet_earth_mask.npy, normal_baked.png) so colour/surface tweaks run in < 1 min.

Round 2 (Ticket 10 review):
  1. High-density (~140+ px/m) grainy, pitted, cracked weathered runway concrete on plate tops,
     matching Kob_rwy_top grain up close (`02-close.png`, `12-plate-close.png`).
  2. See-through sheet strictly alpha=0 over plates (outside a torn 0..9 cm dust/crumb line along
     each plate's outer runway edge to hide the transition).
  3. 2048x2048 RGBA sheet (`112 px/m`): razor-sharp jagged cracks (zero zippering) + scattered
     crumbs and thin earth at the foot of spilled earth / notches on the runway.
  4. Uneven bowl pieces painted in dirty old plate grey (darker than plates, never bright white).
  5. Earth crumbs scaled to true world cm & softened to match the dirt crater's brightness contrast
     (within 20%), and wet middle floor feathered smoothly over 0.8..1.2 m.

Reuses earth soil/crumb utilities from models/crater/source/paint.py (read-only).
All target colours live in COLOURS at the top of this file. Deterministic fixed seed.

python source/paint.py <asset>
"""
import math
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter

import asset as A

# Import shared soil/crumb helpers from read-only dirt crater paint script
_DIRT_SRC = str(Path(__file__).resolve().parents[2] / 'crater' / 'source')
if _DIRT_SRC not in sys.path:
    sys.path.insert(0, _DIRT_SRC)

from paint import (  # noqa: E402
    COLOURS as DIRT_COLOURS,
    cellular_crumbs_2d,
    fbm_2d,
    make_lut,
    perturb_normal_from_height,
    sample_curve,
    smoothstep,
)

# =============================================================================
# COLOUR & ROUGHNESS TABLE (one place to adjust after DCS look)
# Texture averages in sRGB 0..255 from models/crater-pavement/brief.md
# =============================================================================
COLOURS = {
    'plate_top':   (113, 112, 110),          # bare worn concrete/tarmac (DCS: 172, 169, 162)
    'broken_face': (125, 123, 120),          # fresh paler rough concrete + 1-3 cm stones (DCS: 190, 185, 175)
    'crack':       ( 30,  29,  27),          # cracks and gaps (DCS: 50, 47, 42)
    'dust':        ( 85,  76,  60),          # dust & thrown dirt on plates and sheet (DCS: 125, 107, 92)
    'earth_crest': DIRT_COLOURS['crest'],    # (105, 94, 75)
    'earth_outer': DIRT_COLOURS['outer'],    # ( 85, 76, 60)
    'earth_inner': DIRT_COLOURS['inner'],    # ( 79, 70, 56)
    'earth_floor': DIRT_COLOURS['floor'],    # ( 52, 46, 36)
}

ROUGHNESS = {
    'plate_top':   0.90,  # worn matte concrete/tarmac
    'plate_dust':  0.95,  # dusty concrete
    'broken_face': 0.96,  # rough fractured concrete & aggregate
    'earth_dry':   0.96,  # dry soil crumbs
    'earth_mid':   0.91,  # fine earth
    'earth_damp':  0.71,  # damp pockets on crater floor
}

PAINT_SEED = 20261230
SHEET_SIZE = 2048                         # Point 6: 2048x2048 (112 px/m, zero zippering!)
SHEET_R_OUTER = 9.00
SHEET_UV_EXTENT = SHEET_R_OUTER + 0.15    # 9.15 m, matching build_pavement_sheet()


def c_arr(name):
    return np.array(COLOURS[name], dtype=np.float32) / 255.0


def zone_gain(arr_rgb, mask, target_rgb, lo=0.80, hi=1.24):
    if not np.any(mask):
        return np.ones(3, dtype=np.float32)
    cur = arr_rgb[mask].mean(axis=0)
    return np.clip(target_rgb / np.maximum(cur, 1e-4), lo, hi).astype(np.float32)


def stamp_loose_soil_physical(patch, dirt, mpp, seed):
    """Angular broken-earth stamps scaled to the earth island's true physical metres/pixel
    so crumbs match the dirt crater's 2-10 cm world scale (not oversized gravel!).
    """
    rng = np.random.default_rng(seed)
    heights = np.zeros_like(patch, dtype=np.float32)
    candidates = np.flatnonzero(dirt)
    if len(candidates) == 0:
        return heights
    # Match physical stamp density per m^2 to dirt crater (~140 px/m -> 1/19 pixels = ~1030/m^2)
    stride = max(6, int(round(19.0 * (0.00713 / max(mpp, 0.004)) ** 2)))
    centers = rng.choice(candidates, size=max(1, len(candidates) // stride), replace=False)
    rows, cols = np.unravel_index(centers, patch.shape)
    local = patch[rows, cols]
    chance = rng.random(len(rows)) < (0.12 + 0.78 * local)
    rows, cols, local = rows[chance], cols[chance], local[chance]
    max_d = 0.036 + 0.064 * np.sqrt(local)
    diameters = 0.018 * (max_d / 0.018) ** (rng.random(len(rows)) ** 1.85)
    angles = rng.uniform(0.0, math.tau, len(rows))
    for j, i, diameter, angle in zip(rows, cols, diameters, angles):
        radius = max(1.0, 0.5 * diameter / mpp)
        pad = math.ceil(radius * 1.2)
        ys = slice(max(0, j - pad), min(j + pad + 1, patch.shape[0]))
        xs = slice(max(0, i - pad), min(i + pad + 1, patch.shape[1]))
        dy = (np.arange(ys.start, ys.stop, dtype=np.float32)[:, None] - j) / radius
        dx = (np.arange(xs.start, xs.stop, dtype=np.float32)[None, :] - i) / radius
        c, s = math.cos(angle), math.sin(angle)
        u, v = dx * c + dy * s, (-dx * s + dy * c) / rng.uniform(0.68, 1.0)
        cut = np.maximum(abs(u + 0.16 * v), abs(v) * 1.15)
        cut = np.maximum(cut, abs(u - 0.85 * v) * 0.82)
        cut = np.maximum(cut, (u + v) * rng.uniform(0.62, 1.02))
        cap = smoothstep(1.06, 0.40, cut) * np.clip(0.85 - 0.28 * u + 0.17 * v, 0.45, 1.0)
        cap *= rng.uniform(0.62, 1.06) * (0.42 + 0.58 * patch[j, i])
        np.maximum(heights[ys, xs], cap, out=heights[ys, xs])
    return heights


def aggregate_stones_field(u, v, cell_size, seed, angle_deg=0.0):
    """Vectorized 2D angular stone aggregate field (height, stone tone, mortar-rim shadow)
    for crisp 1-3 cm angular stones in broken concrete faces.
    """
    rng = np.random.default_rng(seed)
    t_sz = 64
    mask = t_sz - 1
    jx = rng.uniform(0.16, 0.84, (t_sz, t_sz)).astype(np.float32)
    jy = rng.uniform(0.16, 0.84, (t_sz, t_sz)).astype(np.float32)
    rad = rng.uniform(0.28, 0.50, (t_sz, t_sz)).astype(np.float32)
    tone = rng.uniform(-1.0, 1.0, (t_sz, t_sz)).astype(np.float32)
    ang = rng.uniform(0.0, math.tau, (t_sz, t_sz)).astype(np.float32)
    ca_t, sa_t = np.cos(ang), np.sin(ang)
    sq_t = rng.uniform(0.55, 0.95, (t_sz, t_sz)).astype(np.float32)
    present = (rng.random((t_sz, t_sz)) < 0.68).astype(np.float32)

    inv_c = np.float32(1.0 / cell_size)
    if angle_deg != 0.0:
        ar = math.radians(angle_deg)
        c0, s0 = np.float32(math.cos(ar)), np.float32(math.sin(ar))
        gx = (u * c0 - v * s0) * inv_c
        gy = (u * s0 + v * c0) * inv_c
    else:
        gx, gy = u * inv_c, v * inv_c

    ix0 = np.floor(gx).astype(np.int32)
    iy0 = np.floor(gy).astype(np.int32)
    fx = (gx - ix0).astype(np.float32)
    fy = (gy - iy0).astype(np.float32)

    h_max = np.zeros_like(fx, dtype=np.float32)
    t_out = np.zeros_like(fx, dtype=np.float32)
    rim_out = np.zeros_like(fx, dtype=np.float32)
    for ox in (-1, 0, 1):
        cx = (ix0 + ox) & mask
        for oy in (-1, 0, 1):
            cy = (iy0 + oy) & mask
            p_cell = present[cx, cy]
            dx = fx - (ox + jx[cx, cy])
            dy = fy - (oy + jy[cx, cy])
            ca, sa = ca_t[cx, cy], sa_t[cx, cy]
            lu = dx * ca + dy * sa
            lv = (-dx * sa + dy * ca) / sq_t[cx, cy]
            d_ang = np.maximum(np.abs(lu) + 0.35 * np.abs(lv), np.abs(lv) + 0.35 * np.abs(lu))
            d_norm = d_ang / rad[cx, cy]
            pebble = p_cell * smoothstep(1.02, 0.42, d_norm)
            rim = p_cell * smoothstep(1.32, 0.98, d_norm) * smoothstep(0.62, 0.95, d_norm)
            better = pebble > h_max
            h_max = np.where(better, pebble, h_max)
            t_out = np.where(better, tone[cx, cy], t_out)
            rim_out = np.maximum(rim_out, rim)
    return h_max, t_out, rim_out


def rasterize_plate_stress_cracks(x, y, mask_2d, bend_curve, lip_curve, seed):
    """Crisp, fine jagged concrete stress fractures across plate tops (6-16 mm wide at 140+ px/m,
    with small branches — reads as genuine cracked old runway concrete, never blurry marble veins!).
    """
    rng = np.random.default_rng(seed)
    h, w = mask_2d.shape
    mask_idx = np.flatnonzero(mask_2d)
    px_all = x.ravel()[mask_idx]
    py_all = y.ravel()[mask_idx]

    crack_core = np.zeros(len(mask_idx), dtype=np.float32)
    crack_chip = np.zeros(len(mask_idx), dtype=np.float32)

    def draw_poly(pts, ws):
        for si in range(len(pts) - 1):
            ax, ay = pts[si]
            bx, by = pts[si + 1]
            wa, wb = ws[si], ws[si + 1]
            pad = max(wa, wb) * 3.5 + 0.03
            mb = (
                (px_all >= min(ax, bx) - pad) & (px_all <= max(ax, bx) + pad)
                & (py_all >= min(ay, by) - pad) & (py_all <= max(ay, by) + pad)
            )
            if not np.any(mb):
                continue
            vx, vy = bx - ax, by - ay
            sl2 = max(vx * vx + vy * vy, 1e-8)
            qx, qy = px_all[mb], py_all[mb]
            t = np.clip(((qx - ax) * vx + (qy - ay) * vy) / sl2, 0.0, 1.0)
            dm = np.hypot(qx - (ax + t * vx), qy - (ay + t * vy))
            hw = 0.5 * (wa * (1.0 - t) + wb * t)
            dn = dm / np.maximum(hw, 0.003)
            c_seg = 1.0 - smoothstep(0.55, 1.45, dn)
            ch_seg = (1.0 - smoothstep(1.10, 2.75, dn)) * (1.0 - c_seg)
            crack_core[mb] = np.maximum(crack_core[mb], c_seg)
            crack_chip[mb] = np.maximum(crack_chip[mb], ch_seg)

    # 48 crisp multi-segment stress cracks + branches across steep & low plates!
    n_cracks = 48
    for ci in range(n_cracks):
        ang0 = (ci / n_cracks) * math.tau + float(rng.uniform(-0.07, 0.07))
        rb0 = float(sample_curve(bend_curve, np.array([ang0], dtype=np.float32))[0])
        rc0 = float(sample_curve(lip_curve, np.array([ang0], dtype=np.float32))[0])
        mode = ci % 3
        if mode == 0:
            r0 = rc0 + float(rng.uniform(0.02, 0.30))
            cdir = ang0 + float(rng.uniform(-0.40, 0.40))
            clen = float(rng.uniform(0.65, 1.55))
        elif mode == 1:
            r0 = rc0 + float(rng.uniform(0.30, 1.25))
            cdir = ang0 + (1.0 if ci % 2 == 0 else -1.0) * float(rng.uniform(0.75, 1.55))
            clen = float(rng.uniform(0.55, 1.30))
        else:
            r0 = rb0 + float(rng.uniform(-0.08, 0.45))
            cdir = ang0 + float(rng.uniform(-0.55, 0.55))
            clen = float(rng.uniform(0.50, 1.25))

        cx, cy = r0 * math.cos(ang0), r0 * math.sin(ang0)
        n_segs = int(rng.integers(4, 8))
        pts = [(cx, cy)]
        w0 = float(rng.uniform(0.008, 0.016))  # crisp 8..16 mm fractured hairline!
        ws = [w0]
        br_pt, br_dir = None, None
        for si in range(1, n_segs + 1):
            cdir += float(rng.uniform(-0.45, 0.45))
            step = (clen / n_segs) * float(rng.uniform(0.70, 1.30))
            cx += step * math.cos(cdir)
            cy += step * math.sin(cdir)
            pts.append((cx, cy))
            ws.append(max(0.005, w0 * (1.0 - 0.55 * (si / n_segs))))
            if si == n_segs // 2 and rng.random() < 0.55:
                br_pt = (cx, cy)
                br_dir = cdir + (1.0 if ci % 2 == 0 else -1.0) * float(rng.uniform(0.45, 0.95))
        draw_poly(pts, ws)
        if br_pt is not None:
            bx, by = br_pt
            bd = br_dir
            b_pts = [(bx, by)]
            b_ws = [w0 * 0.75]
            b_len = float(rng.uniform(0.22, 0.55))
            for bi in range(1, 4):
                bd += float(rng.uniform(-0.35, 0.35))
                bx += (b_len / 3.0) * math.cos(bd)
                by += (b_len / 3.0) * math.sin(bd)
                b_pts.append((bx, by))
                b_ws.append(max(0.004, w0 * 0.70 * (1.0 - 0.5 * bi / 3.0)))
            draw_poly(b_pts, b_ws)

    out_c = np.zeros((h, w), dtype=np.float32)
    out_ch = np.zeros((h, w), dtype=np.float32)
    out_c.ravel()[mask_idx] = crack_core
    out_ch.ravel()[mask_idx] = crack_chip
    return out_c, out_ch


def paint_sheet_from_bake(a, lut_a, lut_b, lut_c):
    """Load what the see-through sheet needs from the bake and paint it."""
    d = a.tex
    paint_pavement_sheet(
        a,
        np.load(d / 'bend_r_curve.npy').astype(np.float32),
        np.load(d / 'is_notch_ang.npy').astype(np.float32),
        np.load(d / 'crack_starts.npy').astype(np.float32),
        np.load(d / 'sheet_plate_mask.npy'),
        np.load(d / 'sheet_earth_mask.npy'),
        lut_a, lut_b, lut_c,
    )


def paint_crater_maps(a, lut_a, lut_b, lut_c):
    t0 = time.time()
    d = a.tex
    pos = (np.load(d / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    nor = np.load(d / 'nor.npy').astype(np.float32) * 2.0 - 1.0
    ids = np.load(d / 'ids.npy').astype(np.float32)
    ao_raw = np.load(d / 'ao.npy').astype(np.float32)
    rel_h = np.load(d / 'sculpt_rel_h.npy').astype(np.float32)
    bend_curve = np.load(d / 'bend_r_curve.npy').astype(np.float32)
    lip_curve = np.load(d / 'lip_r_curve.npy').astype(np.float32)
    toe_curve = np.load(d / 'toe_r_curve.npy').astype(np.float32)
    is_notch_curve = np.load(d / 'is_notch_ang.npy').astype(np.float32)
    crack_starts = np.load(d / 'crack_starts.npy').astype(np.float32)
    sheet_plate_mask = np.load(d / 'sheet_plate_mask.npy')
    sheet_earth_mask = np.load(d / 'sheet_earth_mask.npy')

    paint_id = np.rint(ids[..., 0] * 16.0).astype(np.int32)
    part_id = np.rint(ids[..., 1] * 128.0).astype(np.int32)
    cat_id = np.rint(ids[..., 2] * 4.0).astype(np.int32)  # 1=earth, 2=steep, 3=low, 4=debris

    cov = paint_id > 0
    is_pave = (paint_id == a.paints.index('pavement') + 1)
    is_edge = (paint_id == a.paints.index('pavement_edge') + 1)
    is_dirt = (paint_id == a.paints.index('dirt') + 1)
    is_debris = (paint_id == a.paints.index('debris') + 1)
    is_steep = (cat_id == 2)
    is_low = (cat_id == 3)

    res = cov.shape[0]
    x = np.where(cov, pos[..., 0], 0.0)
    y = np.where(cov, pos[..., 1], 0.0)
    z = np.where(cov, pos[..., 2], 0.0)
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    rc = sample_curve(lip_curve, theta)
    rb = sample_curve(bend_curve, theta)
    rt = sample_curve(toe_curve, theta)
    in_notch = sample_curve(is_notch_curve, theta)

    ao_safe = np.where(cov & (ao_raw > 0.05), ao_raw, 0.92)
    ao_clean = np.clip(gaussian_filter(ao_safe, sigma=0.50), 0.36, 1.0).astype(np.float32)
    ao_rm = np.clip(0.22 + 0.78 * ao_clean, 0.38, 1.0)

    rel_safe = np.where(cov & (rel_h > 0.02), rel_h, 0.5)
    rel_c = np.clip((rel_safe - 0.5) * 2.0, -1.0, 1.0)

    # Measure physical metres/pixel on earth island so crumb stamps match true world cm!
    du_e = np.linalg.norm(np.roll(pos, -1, 1) - np.roll(pos, 1, 1), axis=-1) * 0.5
    earth_mpp = float(np.median(du_e[is_dirt & (du_e > 1e-4) & (du_e < 0.08)])) if np.any(is_dirt) else 0.0114

    # Multi-scale isotropic world noise fields (zero compass direction bias!)
    n_macro_1 = fbm_2d(lut_a, x * 0.42 + 1.7, y * 0.42 - 2.3, octaves=2)
    n_macro_2 = fbm_2d(lut_b, x * 0.95 - 4.1, y * 0.95 + 3.6, octaves=2)
    n_macro = 0.58 * n_macro_1 + 0.42 * n_macro_2
    n_sub = fbm_2d(lut_b, x * 2.10 + 8.2, y * 2.10 - 6.1, octaves=2)
    n_med = fbm_2d(lut_c, x * 5.2 - 3.7, y * 5.2 + 5.1, octaves=3)
    n_mottle = fbm_2d(lut_a, x * 13.0 - 2.2, y * 13.0 + 7.4, octaves=3)
    n_fine = fbm_2d(lut_b, x * 34.0 + z * 14.0, y * 34.0 - z * 13.0, octaves=2)
    n_grit = fbm_2d(lut_c, x * 78.0 - z * 28.0, y * 78.0 + z * 23.0, octaves=2)
    n_micro = fbm_2d(lut_a, x * 145.0 + z * 42.0, y * 145.0 - z * 37.0, octaves=2)

    # =========================================================================
    # 1. EARTH (Point 5: soft crumb contrast matching dirt crater within 20%,
    #    wet middle fading softly over 0.8..1.2 m!)
    # =========================================================================
    c_floor = c_arr('earth_floor')
    c_inner = c_arr('earth_inner')
    c_crest = c_arr('earth_crest')
    c_outer = c_arr('earth_outer')

    foot_in = np.exp(-0.5 * ((r - 2.75) / 0.55) ** 2)
    foot_out = np.exp(-0.5 * ((rt - r - 0.25) / 0.35) ** 2)
    tongue_or_notch = smoothstep(rc - 0.20, rc + 0.25, r) * (0.12 + 0.08 * in_notch)
    patch_field = n_sub + 0.34 * n_macro_2 + 0.05 * (foot_in + foot_out) + 0.05 * np.maximum(0.0, -rel_c) + tongue_or_notch
    # Softer patch envelope so crumb patches blend smoothly into fine earth (no gravel islands!)
    crumb_patch = smoothstep(-0.14, 0.28, patch_field)

    chips = stamp_loose_soil_physical(crumb_patch, is_dirt, earth_mpp, PAINT_SEED + 101)
    chip_skirt = gaussian_filter(chips, sigma=1.75)
    h_c_zero = chips - 0.82 * chip_skirt

    # Soft, gradual wet-middle fade over ~1.0 m (NO sharp puddle rim in 04-heli.png!)
    r_eff_floor = r + 0.65 * n_macro_1 + 0.55 * n_sub
    w_floor = 1.0 - smoothstep(1.30, 3.05, r_eff_floor)
    dry_islands = smoothstep(0.04, 0.30, n_sub - 0.30 * n_macro_2) * w_floor
    w_floor *= 1.0 - 0.22 * dry_islands

    d_crest = np.abs(r - rc)
    w_crest_rad = np.exp(-0.5 * (d_crest / 0.78) ** 2)
    w_crest_z = smoothstep(0.45, 0.75, z + 0.12 * n_macro_2)
    w_crest = np.clip(w_crest_rad * (0.42 + 0.72 * w_crest_z), 0.0, 1.0) * (1.0 - w_floor)
    w_outer_side = smoothstep(rc - 0.12, rc + 0.45, r)
    w_outer = w_outer_side * (1.0 - w_crest * 0.80) * (1.0 - w_floor)
    w_inner = np.clip(1.0 - w_floor - w_crest - w_outer, 0.0, 1.0)

    w_sum = np.maximum(w_floor + w_inner + w_crest + w_outer, 1e-6)
    wf, wi, wc, wo = w_floor / w_sum, w_inner / w_sum, w_crest / w_sum, w_outer / w_sum

    t_in_h = smoothstep(0.16, 0.74, z)
    c_inner_grad = (
        c_floor[None, None, :] * (0.36 * (1.0 - t_in_h[..., None]))
        + c_inner[None, None, :] * 0.48
        + c_crest[None, None, :] * (0.16 + 0.36 * t_in_h[..., None])
    )
    base_earth = (
        wf[..., None] * c_floor[None, None, :]
        + wi[..., None] * c_inner_grad
        + wc[..., None] * c_crest[None, None, :]
        + wo[..., None] * c_outer[None, None, :]
    )

    # Gradual dampness variation (feathers smoothly out over 0.8..1.2 m!)
    damp_noise = smoothstep(-0.34, 0.32, -n_macro_1 * 0.75 - n_sub * 0.70)
    damp_mask = damp_noise * (wf * (1.0 - dry_islands) + wi * (1.0 - t_in_h) * 0.35)

    # Softened diffuse crumb contrast (+0.43 * h_c_zero -> matches dirt crater's 3.6 RMS!)
    # while keeping full crisp crumb relief in the Normal map!
    mod_earth = (
        1.0
        + 0.22 * n_macro
        + 0.06 * n_sub
        + 0.11 * rel_c
        + 0.56 * h_c_zero
        + 0.14 * n_fine
        - 0.15 * damp_mask
    )
    mod_earth = np.clip(mod_earth, 0.68, 1.36)
    col_earth = base_earth * mod_earth[..., None]
    dryness = np.clip(0.5 + 0.42 * n_macro + 0.45 * h_c_zero + 0.24 * rel_c - 0.60 * damp_mask, 0.0, 1.0)
    lum_e = (0.299 * col_earth[..., 0] + 0.587 * col_earth[..., 1] + 0.114 * col_earth[..., 2])[..., None]
    dust_desat = 0.08 * smoothstep(0.58, 0.96, dryness)[..., None]
    col_earth = col_earth * (1.0 - dust_desat) + lum_e * dust_desat
    col_earth = col_earth * (0.85 + 0.15 * ao_clean[..., None])

    m_e_floor = is_dirt & (r <= 2.20) & (z >= 0.05)
    m_e_crest = is_dirt & (np.abs(r - rc) <= 0.65) & (z >= 0.48)
    m_e_outer = is_dirt & (r > rc + 0.25) & (z >= 0.02)
    m_e_inner = is_dirt & (r > 2.20) & (r < rc - 0.55) & (z >= 0.05)

    g_ef = zone_gain(col_earth, m_e_floor, c_floor)
    g_ei = zone_gain(col_earth, m_e_inner, c_inner)
    g_ec = zone_gain(col_earth, m_e_crest, c_crest)
    g_eo = zone_gain(col_earth, m_e_outer, c_outer)
    g_eb = wf[..., None] * g_ef + wi[..., None] * g_ei + wc[..., None] * g_ec + wo[..., None] * g_eo
    col_earth = np.clip(col_earth * g_eb, 28.0 / 255.0, 198.0 / 255.0)

    rough_earth = (
        ROUGHNESS['earth_mid']
        + 0.05 * smoothstep(0.05, 0.50, h_c_zero + 0.30 * n_macro)
        + 0.04 * wc
        - (ROUGHNESS['earth_mid'] - ROUGHNESS['earth_damp']) * damp_mask
    )
    rough_earth = np.clip(rough_earth, 0.69, 0.99).astype(np.float32)

    # =========================================================================
    # 2. PLATE TOPS & DEBRIS TOPS (~140+ px/m!): crisp grainy worn runway concrete
    #    matching Kob_rwy_top & fig46b up close! Real sand/cement grit, pits,
    #    sharp jagged hairline cracks, chipped crumbling edges, dusty bowl slabs!
    # =========================================================================
    c_plate = c_arr('plate_top')
    c_edge = c_arr('broken_face')
    c_crack = c_arr('crack')
    c_dust = c_arr('dust')

    rng_p = np.random.default_rng(PAINT_SEED + 33)
    part_tone = rng_p.uniform(0.974, 1.026, size=140).astype(np.float32)
    part_tone[0] = 1.0
    p_tone_map = part_tone[np.clip(part_id, 0, 139)]

    # Authentic old runway concrete texture at ~6.5 mm/px:
    # 1. Medium weathered oil/water/wear blotches (0.6..2.2 m — zero 12 m compass bias!)
    stain_blotch = fbm_2d(lut_a, x * 1.35 - 4.2, y * 1.35 + 6.1, octaves=3)
    stain_mid = fbm_2d(lut_b, x * 2.95 + 2.8, y * 2.95 - 3.9, octaves=3)
    wx_s = x + 0.50 * stain_blotch
    wy_s = y + 0.50 * stain_mid
    scuff = fbm_2d(lut_c, wx_s * 1.05, wy_s * 2.85, octaves=2)

    # 2. Crisp concrete surface grain (1-3 cm fine aggregate/sand + micro-pitting like Kob_rwy_top!)
    c_sand_f = cellular_crumbs_2d(x, y, cell_size=0.022, seed=PAINT_SEED + 405, angle_deg=71.0)
    c_sand_m = cellular_crumbs_2d(x, y, cell_size=0.013, seed=PAINT_SEED + 406, angle_deg=23.0)
    # Sharp dark concrete weather pits (1.5-4 cm scattered worn pockmarks!)
    pit_raw = fbm_2d(lut_c, x * 22.0 + 4.1, y * 22.0 - 7.3, octaves=2) + 0.55 * n_grit
    pit_dark = smoothstep(0.18, 0.44, -pit_raw) * 0.22
    # Crisp mineral salt-and-pepper grain (dark basalt specks + pale quartz flecks in worn mortar)
    mineral_speck = (
        0.38 * n_mottle
        + 0.55 * n_fine
        + 0.65 * n_grit
        + 0.55 * n_micro
        + 0.22 * (c_sand_f - 0.50)
        + 0.18 * (c_sand_m - 0.50)
    )
    dark_patches = smoothstep(0.02, 0.30, -stain_blotch * 0.72 - stain_mid * 0.58) * 0.18
    scuff_dark = smoothstep(0.06, 0.26, scuff) * 0.085

    # 3. Sharp jagged branching hairline cracks across plate tops!
    top_mask = is_pave | is_debris
    hairline, hairline_chip = rasterize_plate_stress_cracks(x, y, top_mask, bend_curve, lip_curve, PAINT_SEED + 555)
    hairline = np.clip(hairline * (0.76 + 0.42 * (n_grit + 0.5)), 0.0, 1.0)
    hairline_chip = np.clip(hairline_chip * (0.65 + 0.55 * (n_fine + 0.5)), 0.0, 1.0)

    # 4. Chipped, crumbling concrete edges (at ~145 px/m, 14-24 px = 10-16 cm of real edge spalling!)
    dist_edge_px = distance_transform_edt(top_mask).astype(np.float32)
    c_spall = cellular_crumbs_2d(x, y, cell_size=0.085, seed=PAINT_SEED + 409, angle_deg=15.0)
    spall_w = 8.0 + 11.0 * (n_med + 0.5) + 7.5 * c_spall
    edge_chip = (1.0 - smoothstep(1.5, np.maximum(5.0, spall_w), dist_edge_px)) * top_mask
    edge_crumble = (1.0 - smoothstep(0.8, 7.5, dist_edge_px)) * top_mask * smoothstep(-0.22, 0.24, n_grit + 0.55 * n_fine)
    chip_pale = edge_chip * smoothstep(-0.14, 0.22, n_med * 0.55 + n_fine * 0.65 + 0.38 * (c_spall - 0.5))

    plate_mod = (
        p_tone_map
        * (1.0 - dark_patches - scuff_dark - pit_dark + 0.14 * stain_blotch + 0.13 * stain_mid + 0.17 * mineral_speck)
    )
    plate_mod = np.clip(plate_mod, 0.66, 1.34)
    col_plate_bare = c_plate[None, None, :] * plate_mod[..., None]

    # Pale spalled mortar along chipped slab rims & hairline crack shoulders
    spall_mix = np.clip(0.65 * chip_pale + 0.40 * hairline_chip, 0.0, 0.72)
    col_plate_bare = col_plate_bare * (1.0 - spall_mix[..., None]) + c_edge[None, None, :] * spall_mix[..., None]
    col_plate_bare = col_plate_bare * (1.0 - 0.22 * edge_crumble[..., None])
    # Dark jagged hairline cracks (crisp 1-2 px dark crevices, staying safely above 50% dark-speck limit!)
    col_plate_bare = col_plate_bare * (1.0 - 0.40 * hairline[..., None]) + c_crack[None, None, :] * (0.40 * hairline[..., None])

    # 5. Dust & thrown dirt on plates (plates carry ALL their own dust — sheet is alpha=0 over plates!)
    d_from_lip = np.maximum(0.0, r - rc)
    dust_grit = 0.52 + 0.48 * smoothstep(0.14, 0.80, c_sand_f * 0.50 + 0.50 * (n_mottle + 0.5) + 0.35 * n_med)
    lip_dust = (1.0 - smoothstep(0.06, 0.82, d_from_lip + 0.35 * n_sub + 0.20 * n_med)) * is_steep * dust_grit
    crevice_dust = smoothstep(0.46, 0.88, 1.0 - ao_clean) * 0.82
    downhill_patch = (
        smoothstep(-0.02, 0.30, n_sub * 0.75 + n_med * 0.60 + 0.18 * n_macro)
        * (1.0 - smoothstep(0.25, 2.35, d_from_lip))
        * dust_grit
    )
    notch_dust = smoothstep(0.05, 0.55, gaussian_filter(in_notch, sigma=6.0)) * 0.34 * (1.0 - smoothstep(0.4, 2.4, d_from_lip))
    # Low plates: gritty dust near inner bend/crack & patchy light grime along edges (outer concrete stays crisp!)
    low_bend_dust = is_low * (1.0 - smoothstep(0.0, 0.85, np.maximum(0.0, r - rb) + 0.28 * n_sub)) * 0.44 * dust_grit
    low_edge_grime = is_low * edge_chip * 0.26

    dust_w = np.clip(
        0.74 * lip_dust + 0.52 * crevice_dust + 0.30 * downhill_patch + notch_dust + low_bend_dust + low_edge_grime,
        0.0, 0.86,
    )
    outer_low_clean = is_low * smoothstep(0.45, 1.25, np.maximum(0.0, r - rb))
    dust_w = dust_w * (1.0 - 0.60 * outer_low_clean)

    # Point 4: Bowl pieces (`debris_slid`, inside crater `r < rc`) in dirty old plate grey (darker than plates!)
    # Heavy clinging earth around edges & lower/sunk side; weathered old grey concrete peeking through!
    is_bowl_debris = is_debris & (r < rc)
    bowl_dust = np.clip(
        0.48 + 0.32 * (0.5 + n_sub + 0.6 * n_mottle) + 0.28 * edge_chip + 0.30 * crevice_dust,
        0.34, 0.84,
    )
    outer_debris_dust = np.clip(0.28 + 0.32 * (0.5 + n_sub) + 0.26 * crevice_dust, 0.14, 0.66)
    dust_w = np.where(is_bowl_debris, bowl_dust, np.where(is_debris, outer_debris_dust, dust_w))
    # The loose rubble shares six tiles in the strip at the bottom right of the texture. They are baked at
    # positions inside the bowl, but most rubble lies on the runway: dusty concrete, every second tile dirtier.
    row, colm = np.indices(is_debris.shape, dtype=np.float32) / float(res)
    is_rubble_tile = is_debris & (row < 0.066) & (colm > 0.582)
    is_bowl_debris &= ~is_rubble_tile
    dirtier = (np.floor((colm - 0.584) / 0.032) % 2.0) * 0.20
    rubble_dust = np.clip(0.10 + dirtier + 0.30 * (0.5 + n_mottle) + 0.20 * n_fine, 0.05, 0.55)
    dust_w = np.where(is_rubble_tile, rubble_dust, dust_w)

    dust_col = c_dust[None, None, :] * np.clip(
        1.0 + 0.20 * n_macro + 0.18 * n_med + 0.18 * (c_sand_f - 0.45) + 0.14 * n_fine, 0.72, 1.32
    )[..., None]
    col_plate = col_plate_bare * (1.0 - dust_w[..., None]) + dust_col * dust_w[..., None]
    # Slightly darken dirty weathered bowl pieces so they sit solidly inside the crater!
    col_plate = np.where(is_bowl_debris[..., None], col_plate * 0.90, col_plate)
    col_plate = col_plate * (0.85 + 0.15 * ao_clean[..., None])

    m_plate_bare_cal = is_pave & (r >= rc + 0.65)
    g_pb = zone_gain(col_plate, m_plate_bare_cal, c_plate, lo=0.88, hi=1.16)
    col_plate = np.clip(col_plate * g_pb[None, None, :], 34.0 / 255.0, 206.0 / 255.0)

    rough_plate = (
        ROUGHNESS['plate_top']
        + (ROUGHNESS['plate_dust'] - ROUGHNESS['plate_top']) * dust_w
        + 0.04 * edge_chip
        + 0.03 * mineral_speck
        - 0.04 * dark_patches
    )
    rough_plate = np.clip(rough_plate, 0.80, 0.99).astype(np.float32)

    # =========================================================================
    # 3. BROKEN FACES (`pavement_edge`, >= 90 px/m!): crisp 1-3 cm angular stones!
    # =========================================================================
    eu = x * 0.78 - y * 0.62 + z * 0.31
    ev = x * 0.41 + y * 0.52 + z * 0.75
    st_h1, st_t1, st_r1 = aggregate_stones_field(eu, ev, cell_size=0.030, seed=PAINT_SEED + 501, angle_deg=19.0)
    st_h2, st_t2, st_r2 = aggregate_stones_field(eu + 1.3, ev - 2.1, cell_size=0.017, seed=PAINT_SEED + 607, angle_deg=63.0)
    st_h = np.maximum(st_h1, 0.85 * st_h2)
    st_tone = np.where(st_h1 >= 0.85 * st_h2, st_t1, st_t2)
    st_rim = np.maximum(st_r1, 0.75 * st_r2)

    mortar_mod = 1.0 + 0.11 * n_med + 0.13 * n_fine + 0.11 * n_grit - 0.15 * st_rim
    stone_rgb = c_edge[None, None, :] * (1.0 + 0.34 * st_tone[..., None] + 0.07 * st_h[..., None])
    stone_rgb = np.stack([
        stone_rgb[..., 0] * (1.0 + 0.04 * st_tone),
        stone_rgb[..., 1] * (1.0 + 0.01 * st_tone),
        stone_rgb[..., 2] * (1.0 - 0.04 * st_tone),
    ], axis=-1)
    mortar_rgb = c_edge[None, None, :] * np.clip(mortar_mod, 0.74, 1.26)[..., None]
    col_edge = mortar_rgb * (1.0 - st_h[..., None]) + stone_rgb * st_h[..., None]

    edge_dust = np.clip(0.32 * smoothstep(0.50, 0.88, 1.0 - ao_clean) + 0.14 * smoothstep(0.35, 0.05, z), 0.0, 0.34)
    col_edge = col_edge * (1.0 - edge_dust[..., None]) + dust_col * edge_dust[..., None]
    col_edge = col_edge * (0.85 + 0.15 * ao_clean[..., None])

    g_edge = zone_gain(col_edge, is_edge, c_edge, lo=0.84, hi=1.20)
    col_edge = np.clip(col_edge * g_edge[None, None, :], 38.0 / 255.0, 218.0 / 255.0)
    rough_edge = np.clip(ROUGHNESS['broken_face'] - 0.05 * st_h + 0.03 * n_grit, 0.85, 0.99).astype(np.float32)

    # =========================================================================
    # 4. COMBINE MATERIALS & MICRO-RELIEF NORMAL ENHANCEMENT
    # =========================================================================
    col = np.zeros((res, res, 3), dtype=np.float32)
    rough = np.full((res, res), ROUGHNESS['plate_top'], dtype=np.float32)

    col = np.where(is_dirt[..., None], col_earth, col)
    col = np.where(top_mask[..., None], col_plate, col)
    col = np.where(is_edge[..., None], col_edge, col)

    rough = np.where(is_dirt, rough_earth, rough)
    rough = np.where(top_mask, rough_plate, rough)
    rough = np.where(is_edge, rough_edge, rough)

    baked_norm_path = d / 'normal_baked.png'
    norm_path = a.png(a.main, 'Normal')
    src_norm_path = baked_norm_path if baked_norm_path.is_file() else norm_path
    norm_baked_bu = np.asarray(Image.open(src_norm_path).convert('RGB'), dtype=np.float32)[::-1] / 255.0

    h_earth = 0.024 * chips + 0.0022 * n_fine
    h_plate = (
        0.0009 * mineral_speck                  # about 1 mm of grain: 5 mm looked like bark in DCS's low sun
        - 0.0060 * pit_dark * 1.5               # scattered 1-3 cm concrete pits
        - 0.0075 * hairline                     # sharp incised jagged concrete fractures
        - 0.0155 * edge_chip * (0.35 + 0.65 * np.maximum(0.0, c_spall))  # chipped crumbling rims
        - 0.0095 * edge_crumble
        + 0.0038 * dust_w * (n_mottle + 0.4 * c_sand_f)
    )
    h_edge = 0.0130 * st_h - 0.0048 * st_rim + 0.0044 * n_med + 0.0032 * n_fine

    h_phys = np.where(is_dirt, h_earth, np.where(is_edge, h_edge, h_plate)).astype(np.float32)
    n_strength = np.where(is_dirt, 1.00, np.where(is_edge, 1.40, 1.15)).astype(np.float32)
    norm_enhanced = perturb_normal_from_height(norm_baked_bu, h_phys, pos, part_id, cov, n_strength)

    # Nearest-neighbor EDT padding: 0 unpainted texels inside or within 8+ px of any UV island!
    ind = distance_transform_edt(~cov, return_distances=False, return_indices=True)
    diff_out = col[ind[0], ind[1]]
    rm_out = np.dstack([ao_rm, rough, np.zeros_like(rough)])[ind[0], ind[1]]
    norm_out = norm_enhanced[ind[0], ind[1]]

    Image.fromarray(np.rint(np.clip(diff_out, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8)).save(a.png(a.main, 'Diff'))
    Image.fromarray(np.rint(np.clip(rm_out, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8)).save(a.png(a.main, 'RoughMet'))
    Image.fromarray(np.rint(np.clip(norm_out, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8)).save(norm_path)

    for lbl, m in [
        ('plate_bare', m_plate_bare_cal),
        ('broken_face', is_edge),
        ('bowl_debris', is_bowl_debris),
        ('earth_crest', m_e_crest),
        ('earth_outer', m_e_outer),
        ('earth_floor', m_e_floor),
    ]:
        if np.any(m):
            avg = col[m].mean(axis=0) * 255.0
            print(f'  zone {lbl:12s}: sRGB=({avg[0]:.1f}, {avg[1]:.1f}, {avg[2]:.1f})')
    print(f'PAINTED crater 2048 Diff+RoughMet+Normal in {time.time() - t0:.1f}s (cov={cov.mean()*100:.1f}%, earth_mpp={earth_mpp*1000:.1f}mm)')


def _polyline_dist_field(xx, yy, pts, widths):
    """Exact minimum normalized distance (dist / half_width) to a crooked polyline with varying width."""
    d_min = np.full_like(xx, 99.0, dtype=np.float32)
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        wa, wb = widths[i], widths[i + 1]
        vx, vy = bx - ax, by - ay
        seg_l2 = max(vx * vx + vy * vy, 1e-8)
        pad_m = max(wa, wb) * 3.0 + 0.06
        m_box = (
            (xx >= min(ax, bx) - pad_m) & (xx <= max(ax, bx) + pad_m)
            & (yy >= min(ay, by) - pad_m) & (yy <= max(ay, by) + pad_m)
        )
        if not np.any(m_box):
            continue
        px = xx[m_box]
        py = yy[m_box]
        t = np.clip(((px - ax) * vx + (py - ay) * vy) / seg_l2, 0.0, 1.0)
        dm = np.hypot(px - (ax + t * vx), py - (ay + t * vy))
        hw = 0.5 * (wa * (1.0 - t) + wb * t)
        d_min[m_box] = np.minimum(d_min[m_box], dm / np.maximum(hw, 0.004))
    return d_min


def paint_pavement_sheet(a, bend_curve, is_notch_curve, crack_starts, sheet_plate_mask, sheet_earth_mask, lut_a, lut_b, lut_c):
    """Paint 2048x2048 RGBA see-through sheet (112 px/m, [-9.15, +9.15] m):
      - Point 2: STRICT alpha == 0.0 wherever a plate lies under the sheet outside a torn, uneven
        0..9 cm transition line of dust & crumbs along the plate's outer runway-meeting edge!
      - Point 6: 2048 resolution gives crisp jagged non-zipper cracks (8 radial + 4 branches + 3 transverse),
        PLUS scattered crumbs & thin earth right at the foot of spilled earth / notches on the runway!
      - Ragged dust veil thinning strictly outwards to alpha == 0 before 9.0 m outer edge + 1-8 cm concrete bits.
    """
    t0 = time.time()
    rng = np.random.default_rng(PAINT_SEED + 909)
    sz = SHEET_SIZE
    coords = np.linspace(-SHEET_UV_EXTENT, SHEET_UV_EXTENT, sz, dtype=np.float32)
    xx, yy = np.meshgrid(coords, coords)
    r = np.hypot(xx, yy)
    theta = np.arctan2(yy, xx)
    rb = sample_curve(bend_curve, theta)
    d = r - rb
    px_per_m = (sz - 1) / (2.0 * SHEET_UV_EXTENT)  # 111.86 px/m (8.94 mm/px!)

    plate_m = (sheet_plate_mask > 0)
    earth_m = (sheet_earth_mask > 0)
    # Exact metric distance INSIDE any plate from its boundary, and OUTSIDE solid earth/plates!
    dist_in_plate_m = distance_transform_edt(plate_m).astype(np.float32) / px_per_m
    dist_out_plate_m = distance_transform_edt(~plate_m).astype(np.float32) / px_per_m
    dist_out_earth_m = distance_transform_edt(~earth_m).astype(np.float32) / px_per_m

    c_dust = c_arr('dust')
    c_crack = c_arr('crack')
    c_plate = c_arr('plate_top')
    c_edge = c_arr('broken_face')

    # =========================================================================
    # 1. GRITTY RAGGED DUST VEIL + SCATTERED CRUMBS AT SPILLED-EARTH FOOT (Point 6!)
    # =========================================================================
    notch_ang_smooth = gaussian_filter(is_notch_curve.astype(np.float32), sigma=10.0, mode='wrap')
    notch_fan = smoothstep(0.08, 0.55, sample_curve(notch_ang_smooth, theta))

    n_d1 = fbm_2d(lut_a, xx * 0.85 + 1.9, yy * 0.85 - 3.4, octaves=3)
    n_d2 = fbm_2d(lut_b, xx * 2.80 - 5.2, yy * 2.80 + 4.1, octaves=3)
    n_d3 = fbm_2d(lut_c, xx * 9.50 + 2.3, yy * 9.50 - 6.7, octaves=2)
    c_clump = cellular_crumbs_2d(xx, yy, cell_size=0.095, seed=PAINT_SEED + 710, angle_deg=17.0)
    c_grain = cellular_crumbs_2d(xx, yy, cell_size=0.042, seed=PAINT_SEED + 711, angle_deg=53.0)

    w_x = xx + 0.36 * n_d1 * smoothstep(0.0, 1.0, d)
    w_y = yy + 0.36 * n_d2 * smoothstep(0.0, 1.0, d)
    th_w = np.arctan2(w_y, w_x)
    fan_var = fbm_2d(lut_a, np.cos(th_w) * 5.0, np.sin(th_w) * 5.0, octaves=2)
    blast_rays = fbm_2d(lut_b, np.cos(th_w) * 15.0 + r * 0.15, np.sin(th_w) * 15.0 - r * 0.15, octaves=2)
    dust_reach = np.clip(1.08 + 0.72 * fan_var + 1.40 * notch_fan + 0.42 * blast_rays, 0.42, 2.65)
    dust_reach = np.minimum(dust_reach, np.maximum(0.35, 8.65 - rb))
    u_d = np.clip(d / np.maximum(dust_reach, 0.25), 0.0, 2.0)

    grit_tex = 0.44 + 0.56 * smoothstep(0.10, 0.78, 0.48 * c_clump + 0.52 * c_grain + 0.42 * n_d2)
    # Only tuck solid dust under earth at the 3 notches (NEVER under plates -> Point 2!)
    under_notch_earth = (1.0 - smoothstep(-0.20, 0.08, d)) * (~plate_m)
    foot_veil = (0.58 + 0.34 * notch_fan) * grit_tex * (1.0 - smoothstep(0.00, 0.80, u_d + 0.48 * n_d1 + 0.30 * n_d2))
    patch_mask = smoothstep(-0.02, 0.24, n_d1 * 0.90 + n_d2 * 0.85 + 0.25 * (c_clump - 0.45) + 0.22 * blast_rays)
    outer_veil = (0.46 + 0.30 * notch_fan) * patch_mask * grit_tex * (1.0 - smoothstep(0.16, 1.02, u_d))
    clump_veil = 0.65 * smoothstep(0.58, 0.82, np.maximum(c_clump, c_grain) + 0.32 * n_d2) * (1.0 - smoothstep(0.18, 1.22, u_d))

    # Point 6: Extra scattered crumbs & thin irregular earth right in front of the spilled-earth/notch foot!
    earth_foot_band = (1.0 - smoothstep(0.02, 0.85 + 0.35 * n_d2, dist_out_earth_m)) * (~plate_m)
    earth_foot_thin = earth_foot_band * (0.45 + 0.40 * smoothstep(-0.15, 0.22, n_d2 + 0.35 * n_d3)) * grit_tex
    earth_foot_crumbs = earth_foot_band * 0.82 * smoothstep(0.52, 0.78, np.maximum(c_clump * 0.95, c_grain) + 0.28 * n_d3)

    # Solid soil right at the foot of the spilled earth, with a ragged edge 5 to 70 cm out, hides the line
    # where the earth mesh meets the ground.
    foot_reach = np.clip(0.26 + 0.75 * n_d2 + 0.30 * n_d3 + 0.35 * (c_clump - 0.45), 0.05, 0.70)
    earth_foot_solid = 0.96 * (1.0 - smoothstep(0.55, 1.0, dist_out_earth_m / foot_reach)) * (~plate_m)

    dust_alpha = np.maximum(
        np.maximum(under_notch_earth * 0.88, earth_foot_solid),
        np.maximum(foot_veil, np.maximum(outer_veil, np.maximum(clump_veil, np.maximum(earth_foot_thin, earth_foot_crumbs)))),
    )

    # Point 2: Torn, uneven 0..8.8 cm line of dust & crumbs ONLY along the outer runway-meeting edge of plates!
    # Strictly alpha == 0.0 everywhere on plates beyond 9.2 cm!
    # Identify outer runway-meeting plate edges (r >= rb - 0.05, bordering open runway where ~earth_m)
    on_outer_strip = plate_m & (dist_in_plate_m <= 0.090) & (r >= rb - 0.05)
    # Uneven torn width 0..8.5 cm modulated by crisp noise & crumbs (never a straight bar!)
    torn_limit_m = np.clip(0.052 + 0.055 * n_d2 + 0.032 * n_d3 + 0.024 * (c_grain - 0.45), 0.004, 0.088)
    edge_torn_mask = on_outer_strip & (dist_in_plate_m <= torn_limit_m)
    edge_torn_fade = (1.0 - smoothstep(0.0, np.maximum(torn_limit_m, 0.010), dist_in_plate_m))
    # Torn dusty seam + scattered crumbs bridging the exact runway-to-low-plate line
    seam_dust_a = np.where(
        edge_torn_mask,
        edge_torn_fade * (0.48 + 0.40 * smoothstep(0.35, 0.80, np.maximum(c_grain, c_clump) + 0.35 * n_d3)),
        0.0,
    )
    # Also add matching ragged dust/crumbs just OUTSIDE the plate edge (0..18 cm onto the runway!)
    just_out_seam = (~plate_m) & (dist_out_plate_m <= 0.20) & (r >= rb - 0.05)
    out_seam_fade = 1.0 - smoothstep(0.0, 0.14 + 0.09 * n_d2 + 0.04 * n_d3, dist_out_plate_m)
    out_seam_a = np.where(
        just_out_seam,
        out_seam_fade * (0.45 + 0.40 * smoothstep(0.38, 0.82, np.maximum(c_grain, c_clump) + 0.30 * n_d3)),
        0.0,
    )

    dust_alpha = np.where(plate_m, seam_dust_a, np.maximum(dust_alpha, out_seam_a))

    outer_cutoff = 1.0 - smoothstep(7.90, 8.75, r)
    dust_alpha = np.where(r >= 8.78, 0.0, dust_alpha * outer_cutoff)
    dust_alpha = np.clip(dust_alpha, 0.0, 0.92).astype(np.float32)

    dust_mod = np.clip(
        1.0 + 0.22 * n_d1 + 0.20 * n_d2 + 0.16 * n_d3 + 0.22 * (c_grain - 0.46) + 0.14 * (c_clump - 0.46),
        0.68, 1.38,
    )
    dust_rgb = c_dust[None, None, :] * dust_mod[..., None]
    m_dense_dust = (dust_alpha >= 0.45) & (~plate_m) & (d >= 0.0)
    if np.any(m_dense_dust):
        g_sd = zone_gain(dust_rgb, m_dense_dust, c_dust, lo=0.86, hi=1.16)
        dust_rgb = np.clip(dust_rgb * g_sd[None, None, :], 26.0 / 255.0, 192.0 / 255.0)

    # =========================================================================
    # 2. 8 RAZOR-SHARP 2048 OPEN CRACKS + 4 BRANCHES + 3 TRANSVERSE CRACKS
    #    At 112 px/m (8.9 mm/px), 1.4..4.6 cm cracks are 1.6..5.2 px wide -> ZERO zippering!
    #    Strictly masked off plate tops (outside the 9 cm outer margin)!
    # =========================================================================
    def open_ground(ang):
        """True where a crack starting at the bend is not hidden under a low plate."""
        rb_a = float(sample_curve(bend_curve, np.array([ang], dtype=np.float32))[0])
        rr = np.linspace(rb_a + 0.04, rb_a + 0.60, 12)
        ix = np.clip(((rr * math.cos(ang) + SHEET_UV_EXTENT) * px_per_m).astype(int), 0, sz - 1)
        iy = np.clip(((rr * math.sin(ang) + SHEET_UV_EXTENT) * px_per_m).astype(int), 0, sz - 1)
        return not bool(plate_m[iy, ix].any())

    # First the gaps between the steep plates, then whatever open ground is left; never evenly spaced
    cand_starts = sorted([float(row[2]) % math.tau for row in crack_starts])
    spare = [math.radians(v) for v in (7, 53, 81, 112, 148, 171, 199, 214, 236, 251, 279, 288, 309, 337, 351)]
    chosen_ang = []
    for gap_deg, cands in ((26.0, cand_starts), (22.0, spare), (15.0, [math.radians(v) for v in range(0, 360, 2)])):
        for a_rad in cands:
            if len(chosen_ang) < 8 and open_ground(a_rad) and all(
                abs(((a_rad - ca + math.pi) % math.tau) - math.pi) >= math.radians(gap_deg) for ca in chosen_ang
            ):
                chosen_ang.append(a_rad)
    chosen_ang.sort()
    print('  cracks start at', [round(math.degrees(v)) for v in chosen_ang], 'deg')

    crack_lengths = [2.42, 0.72, 1.85, 0.58, 2.48, 1.28, 2.08, 0.94]
    has_branch = [True, False, True, False, True, False, True, False]

    crack_core = np.zeros((sz, sz), dtype=np.float32)
    crack_chip_edge = np.zeros((sz, sz), dtype=np.float32)
    wall_jit = 0.22 * n_d3 + 0.10 * (c_grain - 0.5)

    for ci, (ang0, clen, do_br) in enumerate(zip(chosen_ang, crack_lengths, has_branch)):
        rb0 = float(sample_curve(bend_curve, np.array([ang0], dtype=np.float32))[0])
        r_start = rb0 - 0.10
        max_len_safe = max(0.55, min(clen, 8.62 - rb0))
        n_segs = max(5, int(round(max_len_safe / 0.18)))
        pts, widths = [], []
        cur_x, cur_y = r_start * math.cos(ang0), r_start * math.sin(ang0)
        cur_dir = ang0 + float(rng.uniform(-0.14, 0.14))
        pts.append((cur_x, cur_y))
        w0 = float(rng.uniform(0.034, 0.048))  # 3.4..4.8 cm wide at slab gap
        widths.append(w0)
        step_len = (max_len_safe + 0.10) / n_segs
        branch_pt, branch_dir, branch_w = None, None, 0.022
        for si in range(1, n_segs + 1):
            u = si / n_segs
            cur_dir += float(rng.uniform(-0.34, 0.34))
            d_ang = ((ang0 - cur_dir + math.pi) % math.tau) - math.pi
            cur_dir += 0.22 * d_ang
            cur_x += step_len * math.cos(cur_dir)
            cur_y += step_len * math.sin(cur_dir)
            rr_c = math.hypot(cur_x, cur_y)
            if rr_c > 8.68:
                cur_x *= 8.68 / rr_c
                cur_y *= 8.68 / rr_c
            pts.append((cur_x, cur_y))
            w_cur = max(0.015, w0 * (1.0 - 0.62 * (u ** 0.85)) * float(rng.uniform(0.86, 1.14)))
            widths.append(w_cur)
            if do_br and si == max(2, n_segs // 2):
                branch_pt = (cur_x, cur_y)
                branch_dir = cur_dir + (1.0 if (ci % 2 == 0) else -1.0) * float(rng.uniform(0.42, 0.78))
                branch_w = max(0.018, w_cur * 0.82)

        d_norm = _polyline_dist_field(xx, yy, pts, widths)
        dn_rag = d_norm + wall_jit
        core_c = 1.0 - smoothstep(0.60, 1.25, dn_rag)
        chip_c = (1.0 - smoothstep(1.00, 2.70, dn_rag)) * (1.0 - core_c) * smoothstep(-0.20, 0.22, n_d3 + 0.3 * c_grain)
        crack_core = np.maximum(crack_core, core_c)
        crack_chip_edge = np.maximum(crack_chip_edge, chip_c)

        if do_br and branch_pt is not None:
            b_pts, b_ws = [branch_pt], [branch_w]
            bx, by = branch_pt
            bd = branch_dir
            b_len = float(rng.uniform(0.42, 0.92))
            bn = max(3, int(round(b_len / 0.18)))
            for bi in range(1, bn + 1):
                bu = bi / bn
                bd += float(rng.uniform(-0.30, 0.30))
                bx += (b_len / bn) * math.cos(bd)
                by += (b_len / bn) * math.sin(bd)
                rr_b = math.hypot(bx, by)
                if rr_b > 8.66:
                    bx *= 8.66 / rr_b
                    by *= 8.66 / rr_b
                b_pts.append((bx, by))
                b_ws.append(max(0.014, branch_w * (1.0 - 0.45 * bu)))
            bd_rag = _polyline_dist_field(xx, yy, b_pts, b_ws) + wall_jit
            b_core = 1.0 - smoothstep(0.60, 1.25, bd_rag)
            b_chip = (1.0 - smoothstep(1.00, 2.50, bd_rag)) * (1.0 - b_core) * smoothstep(-0.20, 0.22, n_d3)
            crack_core = np.maximum(crack_core, b_core * 0.94)
            crack_chip_edge = np.maximum(crack_chip_edge, b_chip * 0.85)

    trans_specs = [
        (chosen_ang[0] + 0.14, 0.85, 0.78),

        (chosen_ang[4] + 0.18, 1.05, 0.82),
    ]
    for ta, dr_off, tlen in trans_specs:
        rbt = float(sample_curve(bend_curve, np.array([ta], dtype=np.float32))[0]) + dr_off
        tx0, ty0 = rbt * math.cos(ta), rbt * math.sin(ta)
        tdir = ta + math.pi * 0.5 + float(rng.uniform(-0.28, 0.28))
        t_pts = [(tx0, ty0)]
        tw0 = float(rng.uniform(0.018, 0.028))
        t_ws = [tw0 * 0.85]
        tn = 4
        cx, cy = tx0, ty0
        for ti in range(1, tn + 1):
            tdir += float(rng.uniform(-0.25, 0.25))
            cx += (tlen / tn) * math.cos(tdir)
            cy += (tlen / tn) * math.sin(tdir)
            rr_t = math.hypot(cx, cy)
            if rr_t > 8.64:
                cx *= 8.64 / rr_t
                cy *= 8.64 / rr_t
            t_pts.append((cx, cy))
            t_ws.append(max(0.014, tw0 * math.sin(math.pi * ti / (tn + 0.35))))
        td_rag = _polyline_dist_field(xx, yy, t_pts, t_ws) + wall_jit
        t_core = 1.0 - smoothstep(0.60, 1.25, td_rag)
        t_chip = (1.0 - smoothstep(1.00, 2.35, td_rag)) * (1.0 - t_core)
        crack_core = np.maximum(crack_core, t_core * 0.90)
        crack_chip_edge = np.maximum(crack_chip_edge, t_chip * 0.78)

    # Strictly ZERO cracks on plate interiors (outside 7 cm outer plate edge!) or beyond r = 8.74 m!
    plate_interior = plate_m & (dist_in_plate_m > 0.070)
    crack_core = np.where((r >= 8.74) | plate_interior, 0.0, crack_core)
    crack_chip_edge = np.where((r >= 8.74) | plate_interior, 0.0, crack_chip_edge)

    # =========================================================================
    # 3. ~680 CRISP 1 TO 8 cm ANGULAR CONCRETE BITS + EARTH CRUMBS AT FEET!
    # =========================================================================
    bits_alpha = np.zeros((sz, sz), dtype=np.float32)
    bits_rgb = np.zeros((sz, sz, 3), dtype=np.float32)

    n_bits = 680
    for bi in range(n_bits):
        u_cat = rng.random()
        if u_cat < 0.50:
            ba = float(rng.uniform(0.0, math.tau))
            rb_b = float(sample_curve(bend_curve, np.array([ba], dtype=np.float32))[0])
            is_n = float(sample_curve(notch_ang_smooth, np.array([ba], dtype=np.float32))[0])
            br = rb_b + float(rng.exponential(0.55 + 0.90 * is_n))
        elif u_cat < 0.80:
            ba = chosen_ang[bi % len(chosen_ang)] + float(rng.uniform(-0.15, 0.15))
            rb_b = float(sample_curve(bend_curve, np.array([ba], dtype=np.float32))[0])
            br = rb_b + float(rng.uniform(0.05, 2.05))
        else:
            ba = float(rng.uniform(0.0, math.tau))
            rb_b = float(sample_curve(bend_curve, np.array([ba], dtype=np.float32))[0])
            br = rb_b + float(rng.uniform(0.25, 2.45))
        if br > 8.55 or br < 5.30:
            continue
        bx, by = br * math.cos(ba), br * math.sin(ba)
        ci_px = int(round((bx + SHEET_UV_EXTENT) * px_per_m))
        cj_px = int(round((by + SHEET_UV_EXTENT) * px_per_m))
        if not (6 <= ci_px < sz - 6 and 6 <= cj_px < sz - 6):
            continue
        # Never stamp loose bits onto plate interiors (outside 8 cm outer transition line!)
        if plate_m[cj_px, ci_px] and dist_in_plate_m[cj_px, ci_px] > 0.075:
            continue
        diam = 0.014 * (0.080 / 0.014) ** (rng.random() ** 1.55)
        rad_px = max(1.0, 0.5 * diam * px_per_m)
        pad_p = int(math.ceil(rad_px * 1.7)) + 1
        y0, y1 = max(4, cj_px - pad_p), min(sz - 4, cj_px + pad_p + 1)
        x0, x1 = max(4, ci_px - pad_p), min(sz - 4, ci_px + pad_p + 1)
        if y1 <= y0 or x1 <= x0:
            continue
        dy = (np.arange(y0, y1, dtype=np.float32)[:, None] - cj_px) / rad_px
        dx = (np.arange(x0, x1, dtype=np.float32)[None, :] - ci_px) / rad_px
        rot = float(rng.uniform(0.0, math.tau))
        c_r, s_r = math.cos(rot), math.sin(rot)
        asp = float(rng.uniform(0.55, 1.0))
        u_b = dx * c_r + dy * s_r
        v_b = (-dx * s_r + dy * c_r) / asp
        cut = np.maximum(np.abs(u_b + 0.22 * v_b), np.abs(v_b) * 1.12)
        cut = np.maximum(cut, np.abs(u_b - 0.80 * v_b) * 0.85)
        a_b = smoothstep(1.12, 0.42, cut) * 0.96
        # Mix concrete shards (70%) and dirt crumbs near notches/earth feet (30%)!
        near_earth = dist_out_earth_m[cj_px, ci_px] < 0.70
        if near_earth and rng.random() < 0.50:
            rgb_b = c_dust * float(rng.uniform(0.84, 1.16))
        else:
            base_b = c_edge if rng.random() < 0.72 else c_plate
            tone_b = float(rng.uniform(0.90, 1.16))
            dust_mix = float(rng.uniform(0.04, 0.24))
            rgb_b = (base_b * tone_b) * (1.0 - dust_mix) + c_dust * dust_mix
        m_upd = a_b > bits_alpha[y0:y1, x0:x1]
        bits_alpha[y0:y1, x0:x1] = np.where(m_upd, a_b, bits_alpha[y0:y1, x0:x1])
        bits_rgb[y0:y1, x0:x1] = np.where(m_upd[..., None], rgb_b[None, None, :], bits_rgb[y0:y1, x0:x1])

    # =========================================================================
    # 4. COMPOSITE & ENFORCE STRICT ZERO OVER PLATE INTERIORS & OUTER EDGE!
    # =========================================================================
    rgb = dust_rgb.copy()
    alpha = dust_alpha.copy()

    sh_a = crack_chip_edge * 0.56
    sh_rgb = c_edge[None, None, :] * (0.94 + 0.12 * n_d3)[..., None]
    out_a = sh_a + alpha * (1.0 - sh_a)
    rgb = np.where(out_a[..., None] > 1e-4, (sh_rgb * sh_a[..., None] + rgb * (alpha * (1.0 - sh_a))[..., None]) / np.maximum(out_a[..., None], 1e-4), rgb)
    alpha = out_a

    ck_a = np.clip(crack_core * 0.96, 0.0, 0.98)
    ck_rgb = c_crack[None, None, :] * np.clip(1.0 + 0.12 * n_d3, 0.85, 1.15)[..., None]
    out_a = ck_a + alpha * (1.0 - ck_a)
    rgb = np.where(out_a[..., None] > 1e-4, (ck_rgb * ck_a[..., None] + rgb * (alpha * (1.0 - ck_a))[..., None]) / np.maximum(out_a[..., None], 1e-4), rgb)
    alpha = out_a

    bt_a = bits_alpha * (1.0 - 0.65 * crack_core)
    out_a = bt_a + alpha * (1.0 - bt_a)
    rgb = np.where(out_a[..., None] > 1e-4, (bits_rgb * bt_a[..., None] + rgb * (alpha * (1.0 - bt_a))[..., None]) / np.maximum(out_a[..., None], 1e-4), rgb)
    alpha = out_a

    # Point 2 HARD GUARANTEE: alpha == 0.0 on EVERY plate pixel outside the 9.2 cm outer line!
    alpha = np.where(plate_m & (dist_in_plate_m > 0.092), 0.0, alpha)
    alpha = np.where(r >= 8.82, 0.0, alpha)
    alpha[:6, :] = 0.0
    alpha[-6:, :] = 0.0
    alpha[:, :6] = 0.0
    alpha[:, -6:] = 0.0
    alpha = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    rgb = np.clip(rgb, 18.0 / 255.0, 214.0 / 255.0).astype(np.float32)

    rgba = np.dstack([rgb, alpha])
    sheet_path = a.png('crater_sheet', 'Diff')
    Image.fromarray(np.rint(np.clip(rgba, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8), mode='RGBA').save(sheet_path)

    m_ck = (crack_core >= 0.65) & (~plate_m) & (d >= 0.05)
    m_ds = (dust_alpha >= 0.45) & (~plate_m) & (crack_core < 0.10) & (bits_alpha < 0.10) & (d >= 0.0)
    ck_avg = rgb[m_ck].mean(axis=0) * 255.0 if np.any(m_ck) else np.zeros(3)
    ds_avg = rgb[m_ds].mean(axis=0) * 255.0 if np.any(m_ds) else np.zeros(3)
    print(f'  sheet 2048 cracks ({len(chosen_ang)} rad + {len(trans_specs)} trans): sRGB=({ck_avg[0]:.1f}, {ck_avg[1]:.1f}, {ck_avg[2]:.1f})')
    print(f'  sheet dense dust: sRGB=({ds_avg[0]:.1f}, {ds_avg[1]:.1f}, {ds_avg[2]:.1f}), mean_alpha={alpha.mean():.3f}')
    print(f'PAINTED pavement 2048 RGBA sheet in {time.time() - t0:.1f}s -> {sheet_path.name}')


def main():
    t_all = time.time()
    a = A.load()
    lut_a = make_lut(PAINT_SEED + 11)
    lut_b = make_lut(PAINT_SEED + 29)
    lut_c = make_lut(PAINT_SEED + 53)
    if 'sheet' in sys.argv[2:]:
        paint_sheet_from_bake(a, lut_a, lut_b, lut_c)
        return
    # The sheet doesn't depend on the crater's own textures: paint it in a second process at the same time.
    helper = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), str(a.dir), 'sheet'])
    paint_crater_maps(a, lut_a, lut_b, lut_c)
    if helper.wait() != 0:
        raise SystemExit('PAINT RESULT FAIL: painting the sheet failed')
    print(f'PAINT TOTAL {time.time() - t_all:.1f}s')


if __name__ == '__main__':
    main()

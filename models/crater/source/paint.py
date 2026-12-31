"""Paint the 12 m dirt crater (2048 Diff + RoughMet + crisp crumb-enhanced Normal) and 1024 RGBA thrown-dirt sheet.

Reads ONLY baked masks from build/tex/ (pos.npy, nor.npy, ids.npy, ao.npy, sculpt_rel_h.npy,
toe_r_curve.npy, crest_r_curve.npy, normal_baked.png) so colour/crumb tweaks run in ~22 s with no new sculpt.

Round 3: fine earth between sparse, angular crumbs of several sizes; wet pockets and slide tracks
inside the bowl; a ragged apron under the broken outer fingers. Local clod colour matching is unchanged.

All target zone colours live in COLOURS at the top of this file.
Deterministic output from a fixed seed. Pure system Python (numpy, scipy, Pillow).

python source/paint.py <asset>
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter
from scipy.spatial import cKDTree

import asset as A

# =============================================================================
# COLOUR & ROUGHNESS TABLE (one place to adjust after DCS look)
# Texture averages in sRGB 0..255 from brief.md (DCS June noon linear x2.3/2.2/1.6)
# =============================================================================
COLOURS = {
    'crest':  (105,  94,  75),  # dry, pale crumbs on crest & tops of heaps (brief: 106, 95, 76)
    'outer':  ( 85,  76,  60),  # outer slope & thrown dirt (brief: 86, 77, 61)
    'inner':  ( 79,  70,  56),  # inner slope midpoint (between floor and crest)
    'floor':  ( 52,  46,  36),  # damp, darkest within 2.5 m of centre (brief: 53, 47, 37)
    'sticks': ( 70,  62,  50),  # grey-brown sticks & roots, darker than crest
    'sheet':  ( 85,  76,  60),  # thrown-dirt sheet (matched to rim at toe)
}

ROUGHNESS = {
    'earth_dry':   0.97,  # dry crumbs on crest & outer slope (brief: 0.85..1.0)
    'earth_mid':   0.91,  # regular loose earth
    'floor_damp':  0.70,  # damp dark patches on crater floor (brief: down to 0.7)
    'clod_damp':   0.83,  # subtle damp side on some clods
    'sticks':      0.88,
}

PAINT_SEED = 20260502
SHEET_SIZE = 1024
SHEET_R_OUTER = 8.60
FLOOR_Z = 0.505          # floor height of the 12 m model (build_model.py floor_z_min)
SHEET_UV_EXTENT = SHEET_R_OUTER + 0.15  # 8.75 m, matching build_thrown_dirt_sheet()


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def make_lut(seed, size=64):
    return np.random.default_rng(seed).random((size, size)).astype(np.float32)


def value_noise_2d(lut, x, y):
    """Fast tiled smooth 2D value noise in [0, 1], float32."""
    n = lut.shape[0]
    mask = n - 1
    ix = np.floor(x).astype(np.int32)
    iy = np.floor(y).astype(np.int32)
    fx = (x - ix).astype(np.float32)
    fy = (y - iy).astype(np.float32)
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)
    x0 = ix & mask
    y0 = iy & mask
    x1 = (x0 + 1) & mask
    y1 = (y0 + 1) & mask
    v00 = lut[x0, y0]
    v10 = lut[x1, y0]
    v01 = lut[x0, y1]
    v11 = lut[x1, y1]
    a = v00 + (v10 - v00) * ux
    b = v01 + (v11 - v01) * ux
    return a + (b - a) * uy


def fbm_2d(lut, x, y, octaves=3, lac=2.03, gain=0.52):
    """Zero-mean 2D fBM roughly in [-0.5, +0.5], with per-octave rotation to kill grid lines."""
    out = np.zeros_like(x, dtype=np.float32)
    amp = 1.0
    tot = 0.0
    c_r, s_r = 0.7986355, 0.6018150
    rx, ry = x.astype(np.float32), y.astype(np.float32)
    for k in range(octaves):
        ox = 17.3 * k + 3.1
        oy = 29.7 * k - 5.4
        out += (value_noise_2d(lut, rx + ox, ry + oy) - 0.5) * amp
        tot += amp
        amp *= gain
        nx = (rx * c_r - ry * s_r) * lac
        ny = (rx * s_r + ry * c_r) * lac
        rx, ry = nx, ny
    return out / max(tot, 1e-6)


def cellular_crumbs_2d(x, y, cell_size, seed, angle_deg=0.0):
    """Fast vectorized 2D jittered cellular crumb height field in [0, 1].
    Produces crisp, individual rounded-irregular soil crumbs (high pale tops = 0.7..1.0)
    separated by sharp narrow darker gaps (0.0), 100% isotropic in every direction!
    """
    rng = np.random.default_rng(seed)
    t_sz = 64
    mask = t_sz - 1
    jx = rng.uniform(0.14, 0.86, (t_sz, t_sz)).astype(np.float32)
    jy = rng.uniform(0.14, 0.86, (t_sz, t_sz)).astype(np.float32)
    # Varied crumb radius & peak height -> irregular loose crumbs, never uniform polka dots!
    rad = rng.uniform(0.42, 0.64, (t_sz, t_sz)).astype(np.float32)
    amp = rng.uniform(0.58, 1.05, (t_sz, t_sz)).astype(np.float32)
    # Slight random elliptical squash per crumb (random angle) so crumbs look like broken dirt grains!
    ang = rng.uniform(0.0, math.tau, (t_sz, t_sz)).astype(np.float32)
    ca_t = np.cos(ang)
    sa_t = np.sin(ang)
    sq_t = rng.uniform(0.74, 1.00, (t_sz, t_sz)).astype(np.float32)

    inv_c = np.float32(1.0 / cell_size)
    if angle_deg != 0.0:
        ar = math.radians(angle_deg)
        c0, s0 = np.float32(math.cos(ar)), np.float32(math.sin(ar))
        gx = (x * c0 - y * s0) * inv_c
        gy = (x * s0 + y * c0) * inv_c
    else:
        gx = x * inv_c
        gy = y * inv_c

    ix0 = np.floor(gx).astype(np.int32)
    iy0 = np.floor(gy).astype(np.int32)
    fx = (gx - ix0).astype(np.float32)
    fy = (gy - iy0).astype(np.float32)

    h_max = np.zeros_like(fx, dtype=np.float32)
    for ox in (-1, 0, 1):
        cx = (ix0 + ox) & mask
        for oy in (-1, 0, 1):
            cy = (iy0 + oy) & mask
            dx = fx - (ox + jx[cx, cy])
            dy = fy - (oy + jy[cx, cy])
            # Elliptical local distance per cell
            ca = ca_t[cx, cy]
            sa = sa_t[cx, cy]
            u = dx * ca + dy * sa
            v = (-dx * sa + dy * ca) / sq_t[cx, cy]
            r2 = (u * u + v * v) / (rad[cx, cy] * rad[cx, cy])
            # Crisp domed-faceted soil crumb profile (drops sharply to 0 at inter-crumb gap!)
            dome = np.clip(1.0 - r2, 0.0, 1.0)
            dome = amp[cx, cy] * np.sqrt(dome)
            h_max = np.maximum(h_max, dome)

    return np.clip(h_max, 0.0, 1.0)


def stamp_loose_soil(patch, dirt, seed):
    """Sparse, tilted broken-earth stamps on the conformal rim UV island.

    Stamp size is sampled on a log scale, with an extra bias towards small chips.
    The cut planes make irregular asymmetric footprints, not tiled or domed cells.
    """
    rng = np.random.default_rng(seed)
    metres_per_pixel = 14.6 / (patch.shape[0] - 1)
    heights = np.zeros_like(patch)
    candidates = np.flatnonzero(dirt)
    centers = rng.choice(candidates, size=len(candidates) // 19, replace=False)
    rows, cols = np.unravel_index(centers, patch.shape)
    local = patch[rows, cols]
    chance = rng.random(len(rows)) < (0.11 + 0.80 * local)
    rows, cols, local = rows[chance], cols[chance], local[chance]
    max_d = 0.042 + 0.078 * np.sqrt(local)
    diameters = 0.022 * (max_d / 0.022) ** (rng.random(len(rows)) ** 1.8)
    angles = rng.uniform(0.0, math.tau, len(rows))
    for j, i, diameter, angle in zip(rows, cols, diameters, angles):
        radius = 0.5 * diameter / metres_per_pixel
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
        cap *= rng.uniform(0.65, 1.12) * (0.45 + 0.55 * patch[j, i])
        np.maximum(heights[ys, xs], cap, out=heights[ys, xs])
    return heights


def sample_curve(curve, theta):
    n = len(curve)
    u = np.mod(theta, math.tau) / math.tau * n
    i0 = np.floor(u).astype(np.int32) % n
    i1 = (i0 + 1) % n
    f = (u - np.floor(u)).astype(np.float32)
    return curve[i0] * (1.0 - f) + curve[i1] * f


def c_arr(name):
    return np.array(COLOURS[name], dtype=np.float32) / 255.0


def perturb_normal_from_height(norm_baked_bu, h_field, pos, part_id, cov, strength_map):
    """Blend isotropic tangent-space micro-normals from `h_field` (in metres) onto `norm_baked_bu`
    (bottom-up float32 [0..1] RGB) using physical texel spacing -> crisp 3-8 texel normal crumbs!
    """
    # Convert [0, 1] -> [-1, 1] tangent normal
    n0 = norm_baked_bu * 2.0 - 1.0

    # Valid interior pixels where neighbors belong to the same part (no bleed across UV seams!)
    ok_u = cov & np.roll(cov, 1, 1) & np.roll(cov, -1, 1) & (np.roll(part_id, 1, 1) == part_id) & (np.roll(part_id, -1, 1) == part_id)
    ok_v = cov & np.roll(cov, 1, 0) & np.roll(cov, -1, 0) & (np.roll(part_id, 1, 0) == part_id) & (np.roll(part_id, -1, 0) == part_id)

    du_dist = np.linalg.norm(np.roll(pos, -1, 1) - np.roll(pos, 1, 1), axis=-1)
    dv_dist = np.linalg.norm(np.roll(pos, -1, 0) - np.roll(pos, 1, 0), axis=-1)
    dh_u = np.roll(h_field, -1, 1) - np.roll(h_field, 1, 1)
    dh_v = np.roll(h_field, -1, 0) - np.roll(h_field, 1, 0)

    # Physical slope dh/ds in tangent U and V directions (clamped cleanly to prevent grazing artifacts!)
    sx = np.where(ok_u & (du_dist > 1e-4) & (du_dist < 0.08), dh_u / np.maximum(du_dist, 0.005), 0.0)
    sy = np.where(ok_v & (dv_dist > 1e-4) & (dv_dist < 0.08), dh_v / np.maximum(dv_dist, 0.005), 0.0)
    sx = np.clip(sx * strength_map, -0.95, 0.95)
    sy = np.clip(sy * strength_map, -0.95, 0.95)

    # Whiteout tangent-space normal blend: preserves baked sculpt curvature + adds crisp 3-8 px crumbs!
    nx = n0[..., 0] - sx
    ny = n0[..., 1] - sy
    nz = np.maximum(n0[..., 2], 0.35)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz)
    n_out = np.stack([nx * inv_len, ny * inv_len, nz * inv_len], axis=-1)
    return np.clip(n_out * 0.5 + 0.5, 0.0, 1.0).astype(np.float32)


def paint_crater_maps(a, lut_a, lut_b, lut_c):
    t0 = time.time()
    d = a.tex
    pos = (np.load(d / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    nor = np.load(d / 'nor.npy').astype(np.float32) * 2.0 - 1.0
    ids = np.load(d / 'ids.npy').astype(np.float32)
    ao_raw = np.load(d / 'ao.npy').astype(np.float32)
    rel_h = np.load(d / 'sculpt_rel_h.npy').astype(np.float32)
    toe_curve = np.load(d / 'toe_r_curve.npy').astype(np.float32)
    crest_curve = np.load(d / 'crest_r_curve.npy').astype(np.float32)

    paint_id = np.rint(ids[..., 0] * 16.0).astype(np.int32)
    part_id = np.rint(ids[..., 1] * 128.0).astype(np.int32)
    clod_uid = np.rint(ids[..., 2] * 200.0).astype(np.int32)
    cov = paint_id > 0
    is_dirt = (paint_id == a.paints.index('dirt') + 1)
    is_clod = (paint_id == a.paints.index('clod') + 1)
    is_wood = (paint_id == a.paints.index('wood') + 1)

    res = cov.shape[0]
    x = np.where(cov, pos[..., 0], 0.0)
    y = np.where(cov, pos[..., 1], 0.0)
    z = np.where(cov, pos[..., 2], 0.0)
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    ct = np.cos(theta)
    st = np.sin(theta)
    rc = sample_curve(crest_curve, theta)
    rt = sample_curve(toe_curve, theta)

    ao_safe = np.where(cov & (ao_raw > 0.05), ao_raw, 0.92)
    ao_clean = np.clip(gaussian_filter(ao_safe, sigma=0.45), 0.35, 1.0).astype(np.float32)
    ao_rm = np.clip(0.18 + 0.82 * ao_clean, 0.0, 1.0)

    rel_safe = np.where(cov & (rel_h > 0.02), rel_h, 0.5)
    rel_c = np.clip((rel_safe - 0.5) * 2.0, -1.0, 1.0)

    # =========================================================================
    # 1. MACRO EARTH VARIATION (1-3 m, keeps Round 1 aerial view) + CRISP 3-8 TEXEL CRUMBS!
    #    Fewer soft 5-20 cm blotches; ZERO downhill streaks on outer slope!
    # =========================================================================
    n_macro_1 = fbm_2d(lut_a, x * 0.42 + 1.7, y * 0.42 - 2.3, octaves=2)
    n_macro_2 = fbm_2d(lut_b, x * 0.88 - 4.1, y * 0.88 + 3.6, octaves=2)
    n_macro = 0.58 * n_macro_1 + 0.42 * n_macro_2

    # Mild medium variation (0.35-0.75 m) ONLY — no blurry 5-20 cm blotches!
    n_sub = fbm_2d(lut_b, x * 1.8 + 8.2, y * 1.8 - 6.1, octaves=2)

    # Collect deposits in terrain hollows, at both feet and next to loose clods.
    foot_in = np.exp(-0.5 * ((r - 2.85) / 0.48) ** 2)
    foot_out = np.exp(-0.5 * ((rt - r - 0.27) / 0.32) ** 2)
    distance_to_clod = np.full(r.shape, np.inf, dtype=np.float32)
    clod_xy = np.column_stack((x[is_clod], y[is_clod]))
    if len(clod_xy):
        distance_to_clod[is_dirt] = cKDTree(clod_xy[::12]).query(
            np.column_stack((x[is_dirt], y[is_dirt])))[0]
    clod_trap = 1.0 - smoothstep(0.04, 0.26, distance_to_clod)
    patch_field = n_sub + 0.36 * n_macro_2 + 0.06 * (foot_in + foot_out)
    patch_field += 0.12 * clod_trap + 0.05 * np.maximum(0.0, -rel_c)
    crumb_patch = smoothstep(-0.027, 0.22, patch_field)
    fine = fbm_2d(lut_c, x * 34.0, y * 34.0, octaves=2)
    chips = stamp_loose_soil(crumb_patch, is_dirt, PAINT_SEED + 101)
    # Local dark interstices around pale crumb tops, not fake directional light.
    chip_skirt = gaussian_filter(chips, sigma=2.15)
    h_crumb = chips.copy()
    h_c_zero = chips - 0.85 * chip_skirt

    # Keep the existing close grain on the relatively small clod islands.
    cx_p, cy_p = x[is_clod] + 0.45 * z[is_clod], y[is_clod] - 0.45 * z[is_clod]
    c_med = cellular_crumbs_2d(cx_p, cy_p, 0.052, PAINT_SEED + 101, 17.0)
    c_fin = cellular_crumbs_2d(cx_p, cy_p, 0.030, PAINT_SEED + 202, 61.0)
    h_crumb[is_clod] = np.clip(0.62 * c_med + 0.56 * c_fin - 0.14 * c_med * c_fin, 0.0, 1.0)
    clod_patch = np.clip(0.32 + 0.72 * smoothstep(-0.26, 0.24, n_macro_2) + 0.35 * foot_in + 0.3 * foot_out, 0.28, 1.25)
    h_c_zero[is_clod] = (h_crumb[is_clod] - 0.46) * clod_patch[is_clod]

    # Inner-bowl radial dirt-slide streaks ONLY (NO downhill streaks on outer slope!)
    streak_in = (
        0.55 * fbm_2d(lut_c, ct * 8.5 + r * 0.20, st * 8.5 + r * 0.20, octaves=2)
        + 0.45 * fbm_2d(lut_a, ct * 18.0 - r * 0.16, st * 18.0 + r * 0.16, octaves=2)
    )

    # =========================================================================
    # 2. ZONE BASE COLOURS ON RIM (exact Round 1 zones & averages preserved!)
    # =========================================================================
    c_floor = c_arr('floor')
    c_inner = c_arr('inner')
    c_crest = c_arr('crest')
    c_outer = c_arr('outer')
    c_sticks = c_arr('sticks')

    r_eff_floor = r + 1.25 * n_macro_1 + 1.15 * n_sub + 1.2 * streak_in * smoothstep(0.8, 2.2, r)
    w_floor = 1.0 - smoothstep(1.95, 2.85, r_eff_floor)
    dry_islands = smoothstep(0.08, 0.27, n_sub - 0.36 * n_macro_2) * w_floor
    w_floor *= 1.0 - 0.25 * dry_islands

    # The paint was tuned on a wall from 0.155 m (floor) to 0.80 m (mean crest). With the floor raised to
    # FLOOR_Z, read inner heights on that same scale, or the damp floor would be painted as dry slope.
    inside = 1.0 - smoothstep(rc - 0.9, rc - 0.1, r)
    z = z + inside * (0.155 + (z - FLOOR_Z) * 0.645 / (0.80 - FLOOR_Z) - z)

    d_crest = np.abs(r - rc)
    w_crest_rad = np.exp(-0.5 * (d_crest / 0.68) ** 2)
    w_crest_z = smoothstep(0.50, 0.80, z + 0.12 * n_macro_2)
    w_crest = np.clip(w_crest_rad * (0.45 + 0.70 * w_crest_z), 0.0, 1.0) * (1.0 - w_floor)

    w_outer_side = smoothstep(rc - 0.15, rc + 0.55, r)
    w_outer = w_outer_side * (1.0 - w_crest * 0.82) * (1.0 - w_floor)

    w_inner = np.clip(1.0 - w_floor - w_crest - w_outer, 0.0, 1.0)
    w_sum = np.maximum(w_floor + w_inner + w_crest + w_outer, 1e-6)
    wf, wi, wc, wo = w_floor / w_sum, w_inner / w_sum, w_crest / w_sum, w_outer / w_sum

    t_in_h = smoothstep(0.18, 0.72, z)
    c_inner_grad = (
        c_floor[None, None, :] * (0.38 * (1.0 - t_in_h[..., None]))
        + c_inner[None, None, :] * 0.48
        + c_crest[None, None, :] * (0.14 + 0.38 * t_in_h[..., None])
    )

    base_earth = (
        wf[..., None] * c_floor[None, None, :]
        + wi[..., None] * c_inner_grad
        + wc[..., None] * c_crest[None, None, :]
        + wo[..., None] * c_outer[None, None, :]
    )

    damp_noise = smoothstep(-0.17, 0.20, -n_macro_1 * 0.85 - n_sub * 0.88)
    damp_mask = damp_noise * (wf * (1.0 - dry_islands) + wi * (1.0 - t_in_h) * 0.32)
    in_streak_w = wi * (1.0 - wf * 0.5)
    # Short, feathered ends to the inner slide tracks; a few terraced slumps on the lower bank.
    slump_lines = np.abs(np.sin(13.0 * r + 14.0 * n_sub + 7.0 * streak_in))
    slump = (1.0 - smoothstep(0.10, 0.45, slump_lines)) * smoothstep(0.05, 0.22, streak_in)
    slump *= smoothstep(1.55, 2.2, r) * (1.0 - smoothstep(3.0, 3.65, r))
    mod_val = (
        1.0
        + 0.27 * n_macro              # 1-3 m macro variation (keeps aerial view rich!)
        + 0.06 * n_sub                # minimal 0.5 m mottling (no blurry 5-20 cm blotches!)
        + 0.12 * rel_c                # sculpt lump tops vs hollows
        + 0.66 * h_c_zero             # pale chips, small dark gaps, undisturbed soil between
        + 0.19 * fine
        + 0.52 * in_streak_w * streak_in
        - 0.20 * slump
        - 0.19 * damp_mask
    )
    # Prevent any single pixel from dropping below 0.62 of local base (zero dark specks!)
    mod_val = np.clip(mod_val, 0.63, 1.44)

    dryness = np.clip(0.5 + 0.50 * n_macro + 0.70 * h_c_zero + 0.30 * rel_c - 0.65 * damp_mask, 0.0, 1.0)
    col_earth = base_earth * mod_val[..., None]
    lum_e = (0.299 * col_earth[..., 0] + 0.587 * col_earth[..., 1] + 0.114 * col_earth[..., 2])[..., None]
    dust_desat = 0.18 * smoothstep(0.55, 0.95, dryness)[..., None]
    col_earth = col_earth * (1.0 - dust_desat) + lum_e * dust_desat
    # Light AO in albedo (16% strength) — full AO goes into RoughMet R.
    col_earth = col_earth * (0.84 + 0.16 * ao_clean[..., None])

    # Matt earth roughness: 0.85..0.99 dry, damp floor pockets down to 0.70!
    rough_earth = (
        ROUGHNESS['earth_mid']
        + 0.06 * smoothstep(0.05, 0.50, h_c_zero + 0.3 * n_macro)
        + 0.04 * wc
        - (ROUGHNESS['earth_mid'] - ROUGHNESS['floor_damp']) * damp_mask
    )
    rough_earth = np.clip(rough_earth, 0.69, 0.99).astype(np.float32)

    # Calibrate rim zone averages cleanly BEFORE sampling local dirt colour for each clod!
    m_floor = is_dirt & (r <= 2.50) & (z >= 0.05)
    m_crest = is_dirt & (np.abs(r - rc) <= 0.65) & (z >= 0.55)
    m_outer = is_dirt & (r > rc + 0.40) & (z >= 0.02)
    m_inner = is_dirt & (r > 2.50) & (r < rc - 0.55) & (z >= 0.05)

    def zone_gain(arr_rgb, mask, target_rgb):
        if not np.any(mask):
            return np.ones(3, dtype=np.float32)
        cur = arr_rgb[mask].mean(axis=0)
        return np.clip(target_rgb / np.maximum(cur, 1e-4), 0.82, 1.20).astype(np.float32)

    g_floor = zone_gain(col_earth, m_floor, c_floor)
    g_inner = zone_gain(col_earth, m_inner, c_inner)
    g_crest = zone_gain(col_earth, m_crest, c_crest)
    g_outer = zone_gain(col_earth, m_outer, c_outer)

    g_blend = (
        wf[..., None] * g_floor[None, None, :]
        + wi[..., None] * g_inner[None, None, :]
        + wc[..., None] * g_crest[None, None, :]
        + wo[..., None] * g_outer[None, None, :]
    )
    col_earth = np.clip(col_earth * g_blend, 26.0 / 255.0, 196.0 / 255.0)

    # Exact measured rim toe RGB (used for scatter clods AND thrown-dirt sheet!)
    m_toe_rim = is_dirt & (rt - r >= 0.05) & (rt - r <= 0.55) & (z >= 0.01)
    rim_toe_rgb = col_earth[m_toe_rim].mean(axis=0) if np.any(m_toe_rim) else c_outer

    # =========================================================================
    # 3. CLODS: EACH TAKES ITS EXACT COLOUR FROM DIRT WITHIN 0.30 m (±9%), + DRY CRUMBS ON TOP!
    # =========================================================================
    # Paint thrown-dirt sheet FIRST so scatter clods outside toe match the EXACT sheet RGB under them!
    sheet_rgb_bu, _ = paint_thrown_dirt_sheet(a, toe_curve, rim_toe_rgb, lut_a, lut_b, lut_c)
    coords_sh = np.linspace(-SHEET_UV_EXTENT, SHEET_UV_EXTENT, SHEET_SIZE, dtype=np.float32)
    xx_sh, yy_sh = np.meshgrid(coords_sh, coords_sh)

    m_rim_above = is_dirt & (z >= 0.01)
    rim_xy_s = np.stack([x[m_rim_above], y[m_rim_above]], axis=1)[::8]
    rim_rgb_s = col_earth[m_rim_above][::8]

    rng_clod = np.random.default_rng(PAINT_SEED + 77)
    max_uid = 200
    # Per-clod brightness variation in [0.91, 1.09] (±9% -> strictly inside ±15% everywhere, ZERO dark stones!)
    clod_gain = rng_clod.uniform(0.91, 1.09, size=max_uid).astype(np.float32)
    clod_gain[0] = 1.0
    clod_has_damp = (rng_clod.random(size=max_uid) < 0.40)
    clod_has_damp[0] = False
    clod_damp_ang = rng_clod.uniform(0.0, math.tau, size=max_uid).astype(np.float32)
    clod_dx = np.cos(clod_damp_ang)
    clod_dy = np.sin(clod_damp_ang)

    # Crisp crumbs on clods (dry dusty pale tops where nor.z > 0.25 & h_crumb is high!)
    clod_top_dry = smoothstep(0.15, 0.72, nor[..., 2]) * smoothstep(0.38, 0.85, h_crumb)
    uid_safe = np.clip(clod_uid, 0, max_uid - 1)
    side_dot = nor[..., 0] * clod_dx[uid_safe] + nor[..., 1] * clod_dy[uid_safe]
    c_damp = np.where(clod_has_damp[uid_safe], smoothstep(0.20, 0.75, side_dot), 0.0).astype(np.float32)

    clod_mod = (
        1.0
        + 0.48 * h_c_zero
        + 0.16 * rel_c
        + 0.14 * clod_top_dry
        - 0.10 * c_damp
    )
    clod_mod = np.clip(clod_mod, 0.66, 1.42) * (0.90 + 0.10 * ao_clean)

    col_clod = np.zeros((res, res, 3), dtype=np.float32)
    rough_clod = np.clip(rough_earth * (1.0 - 0.09 * c_damp) + 0.03 * clod_top_dry, 0.81, 0.99)

    unique_uids = np.unique(clod_uid[is_clod])
    unique_uids = unique_uids[unique_uids > 0]
    for uid in unique_uids:
        mc = is_clod & (clod_uid == uid)
        if not np.any(mc):
            continue
        c_xy = np.array([float(x[mc].mean()), float(y[mc].mean())], dtype=np.float32)
        d2 = (rim_xy_s[:, 0] - c_xy[0]) ** 2 + (rim_xy_s[:, 1] - c_xy[1]) ** 2
        near = d2 <= (0.30 ** 2)
        if np.any(near):
            loc_dirt = rim_rgb_s[near].mean(axis=0)
        else:
            ms_near = ((xx_sh - c_xy[0]) ** 2 + (yy_sh - c_xy[1]) ** 2) <= (0.30 ** 2)
            loc_dirt = sheet_rgb_bu[ms_near].mean(axis=0) if np.any(ms_near) else rim_toe_rgb

        m_vals = clod_mod[mc]
        m_norm = m_vals / max(float(m_vals.mean()), 1e-4)
        target_c = loc_dirt * clod_gain[uid]
        c_rgb = target_c[None, :] * m_norm[:, None]
        top_w = (0.14 * clod_top_dry[mc])[:, None]
        lum_c = (0.299 * c_rgb[:, 0] + 0.587 * c_rgb[:, 1] + 0.114 * c_rgb[:, 2])[:, None]
        c_rgb = c_rgb * (1.0 - top_w) + lum_c * top_w
        col_clod[mc] = np.clip(c_rgb, 26.0 / 255.0, 196.0 / 255.0)

    # =========================================================================
    # 4. STICKS & ROOTS: grey-brown, darker than crest, fibrous bark streaks
    # =========================================================================
    bark_streak = fbm_2d(lut_c, x * 24.0 + z * 18.0, y * 24.0 - z * 14.0, octaves=2)
    bark_mod = 1.0 + 0.24 * bark_streak + 0.12 * rel_c
    col_wood = c_sticks[None, None, :] * bark_mod[..., None] * (0.84 + 0.16 * ao_clean[..., None])
    g_wood = zone_gain(col_wood, is_wood, c_sticks)
    col_wood = np.clip(col_wood * g_wood[None, None, :], 26.0 / 255.0, 196.0 / 255.0)
    rough_wood = np.clip(ROUGHNESS['sticks'] + 0.08 * bark_streak, 0.82, 0.96).astype(np.float32)

    col = np.zeros((res, res, 3), dtype=np.float32)
    rough = np.full((res, res), ROUGHNESS['earth_mid'], dtype=np.float32)
    col = np.where(is_dirt[..., None], col_earth, col)
    col = np.where(is_clod[..., None], col_clod, col)
    col = np.where(is_wood[..., None], col_wood, col)

    rough = np.where(is_dirt, rough_earth, rough)
    rough = np.where(is_clod, rough_clod, rough)
    rough = np.where(is_wood, rough_wood, rough)

    # =========================================================================
    # 5. CRISP 3-8 TEXEL MICRO-CRUMB NORMAL ENHANCEMENT (idempotent from normal_baked.png!)
    # =========================================================================
    baked_norm_path = d / 'normal_baked.png'
    norm_path = a.png(a.main, 'Normal')
    src_norm_path = baked_norm_path if baked_norm_path.is_file() else norm_path
    norm_baked_bu = np.asarray(Image.open(src_norm_path).convert('RGB'), dtype=np.float32)[::-1] / 255.0

    # Fine earth has little relief; angular deposits stand visibly above it.
    h_phys = np.where(is_clod, 0.0145 * h_crumb * clod_patch,
                      0.025 * chips + 0.0023 * fine - 0.004 * slump).astype(np.float32)
    n_strength = np.where(is_dirt, 1.0, np.where(is_clod, 1.35, 0.0)).astype(np.float32)
    norm_enhanced = perturb_normal_from_height(norm_baked_bu, h_phys, pos, part_id, cov, n_strength)

    # =========================================================================
    # 6. NEAREST-NEIGHBOR PADDING (zero unpainted texels anywhere, incl. 8+ px margin)
    # =========================================================================
    ind = distance_transform_edt(~cov, return_distances=False, return_indices=True)

    diff_out = col[ind[0], ind[1]]
    rm_out = np.dstack([ao_rm, rough, np.zeros_like(rough)])[ind[0], ind[1]]
    norm_out = norm_enhanced[ind[0], ind[1]]

    diff_path = a.png(a.main, 'Diff')
    rm_path = a.png(a.main, 'RoughMet')

    Image.fromarray(np.rint(np.clip(diff_out, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8)).save(diff_path)
    Image.fromarray(np.rint(np.clip(rm_out, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8)).save(rm_path)
    Image.fromarray(np.rint(np.clip(norm_out, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8)).save(norm_path)

    for lbl, m in [('crest', m_crest), ('outer', m_outer), ('inner', m_inner), ('floor', m_floor), ('clods', is_clod), ('sticks', is_wood)]:
        if np.any(m):
            avg = col[m].mean(axis=0) * 255.0
            print(f'  zone {lbl:6s}: sRGB=({avg[0]:.1f}, {avg[1]:.1f}, {avg[2]:.1f})')
    print(f'  rim toe  : sRGB=({rim_toe_rgb[0]*255:.1f}, {rim_toe_rgb[1]*255:.1f}, {rim_toe_rgb[2]*255:.1f})')
    print(f'PAINTED crater 2048 Diff+RoughMet+Normal in {time.time() - t0:.1f}s (cov={cov.mean()*100:.1f}%)')
    return toe_curve, rim_toe_rgb


def paint_thrown_dirt_sheet(a, toe_curve, rim_toe_rgb, lut_a, lut_b, lut_c):
    """Paint 1024x1024 RGBA thrown-dirt sheet (Round 2b: ragged broken tongues + patches + crumbs,
    ZERO star/shark-tooth spikes, wide open grass bays reaching right back to the toe!).
    """
    t0 = time.time()
    sz = SHEET_SIZE
    coords = np.linspace(-SHEET_UV_EXTENT, SHEET_UV_EXTENT, sz, dtype=np.float32)
    xx, yy = np.meshgrid(coords, coords)
    r = np.hypot(xx, yy)
    theta = np.arctan2(yy, xx)
    rt = sample_curve(toe_curve, theta)
    d = r - rt

    # =========================================================================
    # 1. ASYMMETRIC BROKEN SPLASH TONGUES OF VERY DIFFERENT LENGTH + WIDE BARE BAYS!
    #    Strong XY domain warping kills straight triangular "shark tooth" spikes!
    # =========================================================================
    w_x = xx + 0.38 * fbm_2d(lut_a, xx * 0.85 + 2.1, yy * 0.85 - 4.3, octaves=2) * smoothstep(0.0, 1.0, d)
    w_y = yy + 0.38 * fbm_2d(lut_b, xx * 0.85 - 5.4, yy * 0.85 + 3.2, octaves=2) * smoothstep(0.0, 1.0, d)
    th_w = np.arctan2(w_y, w_x)
    ct_w, st_w = np.cos(th_w), np.sin(th_w)

    # Very uneven lengths (0.55 m stubs to 2.75 m broken sprays) & uneven spacing with wide bare bays!
    finger_specs = [
        # (angle_rad, half_width_rad, length_past_toe_m)
        (0.18, 0.055, 2.55),   # long broken E spray
        (0.44, 0.032, 0.95),   # short narrow splay
        (0.96, 0.068, 2.75),   # major broken NE tongue
        # -> WIDE BARE BAY (1.15 .. 1.92 rad): grass reaches right back to toe!
        (2.04, 0.050, 2.25),   # narrow broken NW finger
        (2.34, 0.038, 1.15),   # shorter flank patch-trail
        # -> WIDE BARE BAY (2.55 .. 3.25 rad)!
        (3.40, 0.044, 0.80),   # short stubby splash W
        (3.96, 0.062, 2.10),   # medium broken SW tongue
        # -> BARE BAY (4.22 .. 4.62 rad)!
        (4.74, 0.046, 1.45),   # modest ragged foreground splash S
        (5.48, 0.072, 2.70),   # long broken SE spray
        (5.78, 0.034, 0.70),   # short narrow stub
    ]

    # Bare bays drop all the way back to the toe (0.01..0.10 m)
    bay_n = fbm_2d(lut_c, ct_w * 4.2, st_w * 4.2, octaves=2)
    reach = np.clip(0.04 + 0.06 * bay_n, 0.01, 0.11).astype(np.float32)
    # Wider spray halo around fingers where detached patches & scattered crumbs land!
    halo_reach = reach.copy()

    for fa, fw, flen in finger_specs:
        da = np.arctan2(np.sin(th_w - fa), np.cos(th_w - fa))
        w_jit = 1.0 + 0.42 * fbm_2d(lut_c, xx * 1.4 + fa, yy * 1.4 - fa, octaves=2)
        fw_eff = np.maximum(0.014, fw * w_jit * (1.0 - 0.38 * np.clip(d / max(flen, 0.4), 0.0, 1.0)))
        prof = np.exp(-0.5 * (da / fw_eff) ** 2)
        reach = np.maximum(reach, flen * prof)
        # Wider broken-splash fan (2.1x angular spread, extends 0.45 m past tongue root) for detached patches & crumbs!
        prof_h = np.exp(-0.5 * (da / np.maximum(0.035, fw * 2.15)) ** 2)
        halo_reach = np.maximum(halo_reach, (flen + 0.45) * prof_h)

    ray_hi = (
        0.55 * fbm_2d(lut_a, ct_w * 16.0 + r * 0.18, st_w * 16.0 - r * 0.18, octaves=2)
        + 0.45 * fbm_2d(lut_b, ct_w * 30.0 - r * 0.12, st_w * 30.0 + r * 0.12, octaves=2)
    )
    reach = np.minimum(reach * np.clip(1.0 + 0.50 * ray_hi, 0.48, 1.40), np.maximum(0.04, 8.32 - rt))
    halo_reach = np.minimum(halo_reach * np.clip(1.0 + 0.35 * ray_hi, 0.60, 1.30), np.maximum(0.06, 8.36 - rt))

    # =========================================================================
    # 2. ALPHA: solid under rim -> narrow ragged tongues -> BOLD detached patches & crumbs -> 0!
    # =========================================================================
    u_reach = np.clip(d / np.maximum(reach, 0.05), 0.0, 2.5)
    u_halo = np.clip(d / np.maximum(halo_reach, 0.06), 0.0, 2.5)

    n_patch = fbm_2d(lut_a, xx * 1.55 - 3.3, yy * 1.55 + 4.7, octaves=3)     # 0.30..0.70 m irregular dirt patches
    n_clump = fbm_2d(lut_b, xx * 3.8 + 7.1, yy * 3.8 - 5.8, octaves=2)       # 0.12..0.28 m soil clumps
    c_sh_l = cellular_crumbs_2d(xx, yy, cell_size=0.140, seed=PAINT_SEED + 355, angle_deg=11.0)
    c_sh_m = cellular_crumbs_2d(xx, yy, cell_size=0.085, seed=PAINT_SEED + 401, angle_deg=23.0)
    c_sh_f = cellular_crumbs_2d(xx, yy, cell_size=0.046, seed=PAINT_SEED + 502, angle_deg=67.0)
    h_sh = np.clip(0.58 * c_sh_m + 0.55 * c_sh_f, 0.0, 1.0)

    # Solid coverage tucked under rim (d <= 0.0), breaking into crumbly edge right at toe in bare bays!
    # Most of the toe meets a continuous apron. A few narrow bays come back to the toe;
    # a ragged second edge merges into the longer broken streaks rather than tracing the rim.
    apron_width = np.clip(0.59 + 1.1 * bay_n + 0.36 * n_patch, 0.30, 0.99)
    for bay_angle, bay_width in ((1.53, 0.055), (2.93, 0.074), (4.38, 0.059), (6.14, 0.045)):
        da = np.arctan2(np.sin(th_w - bay_angle), np.cos(th_w - bay_angle))
        apron_width *= 1.0 - 0.94 * np.exp(-0.5 * (da / bay_width) ** 2)
    ragged_edge = d - 0.41 * n_patch - 0.27 * n_clump - 0.06 * (h_sh - 0.45)
    apron = 0.84 * (1.0 - smoothstep(0.11, np.maximum(apron_width, 0.115), ragged_edge))
    under_rim = 1.0 - smoothstep(-0.20, 0.025, d)
    a_core = np.maximum(under_rim, apron)

    # Narrow connected tongue root (breaks up into grass-crossed islands beyond ~45% of finger length!)
    has_finger = smoothstep(0.18, 0.45, reach)
    root_body = (1.0 - smoothstep(0.05, 0.58, u_reach)) + 0.55 * n_patch + 0.35 * n_clump + 0.20 * (h_sh - 0.45)
    a_root = has_finger * smoothstep(0.24, 0.70, root_body) * (1.0 - smoothstep(0.40, 0.76, u_reach))

    # BOLD detached dirt patches (0.25-0.70 m irregular islands) scattered along outer fingers & flanks!
    has_halo = smoothstep(0.28, 0.65, halo_reach)
    patch_env = has_halo * smoothstep(0.14, 0.32, u_halo) * (1.0 - smoothstep(0.68, 1.12, u_halo))
    # Threshold tuned to actual fbm_2d range ([-0.28, +0.28]) so clear islands pop out with grass between!
    patch_field = n_patch * 1.15 + n_clump * 0.75 + 0.14 * (h_sh - 0.48)
    a_patches = smoothstep(0.01, 0.18, patch_field) * patch_env * 0.92

    # Crisp scattered soil clumps & individual crumbs (6-14 cm) visible from 03 & 04 trailing into grass!
    crumb_env = has_halo * smoothstep(0.08, 0.24, u_halo) * (1.0 - smoothstep(0.60, 1.18, u_halo))
    crumb_spots = smoothstep(0.66, 0.84, np.maximum(c_sh_l * 0.95, c_sh_m) + 0.32 * n_patch + 0.24 * n_clump)
    a_crumbs = crumb_spots * crumb_env * 0.90

    alpha = np.maximum(a_core, np.maximum(a_root, np.maximum(a_patches, a_crumbs)))

    # Monotonic outer cutoff hitting STRICT ZERO before r = 8.44 m (sheet outer edge = 8.60 m!).
    outer_fade = 1.0 - smoothstep(7.70, 8.40, r)
    alpha = alpha * outer_fade
    alpha = np.where(r >= 8.42, 0.0, alpha)
    alpha[:4, :] = 0.0
    alpha[-4:, :] = 0.0
    alpha[:, :4] = 0.0
    alpha[:, -4:] = 0.0
    alpha = np.clip(alpha, 0.0, 1.0).astype(np.float32)

    # =========================================================================
    # 3. SHEET RGB: crisp cellular dirt crumbs + macro soil variation, matched to rim toe!
    # =========================================================================
    c_sheet_target = 0.78 * rim_toe_rgb + 0.22 * c_arr('sheet')
    n_macro = 0.58 * fbm_2d(lut_a, xx * 0.42 + 1.7, yy * 0.42 - 2.3, octaves=2) + \
              0.42 * fbm_2d(lut_b, xx * 0.88 - 4.1, yy * 0.88 + 3.6, octaves=2)

    mod = (
        1.0
        + 0.24 * n_macro
        + 0.16 * ray_hi
        + 0.15 * (h_sh - 0.45)
        + 0.14 * n_patch + 0.12 * n_clump
    )
    rgb = c_sheet_target[None, None, :] * np.clip(mod, 0.66, 1.36)[..., None]

    m_toe_band = (np.abs(d) <= 0.25) & (alpha >= 0.5)
    if np.any(m_toe_band):
        cur_toe = rgb[m_toe_band].mean(axis=0)
        gain = np.clip(c_sheet_target / np.maximum(cur_toe, 1e-4), 0.88, 1.14)
        rgb = rgb * gain[None, None, :]

    rgb = np.clip(rgb, 26.0 / 255.0, 192.0 / 255.0)
    rgba = np.dstack([rgb, alpha])
    sheet_path = a.png('crater_sheet', 'Diff')
    Image.fromarray(np.rint(np.clip(rgba, 0.0, 1.0)[::-1] * 255.0).astype(np.uint8), mode='RGBA').save(sheet_path)

    w_sum = float(alpha.sum())
    avg_rgb = (rgb * alpha[..., None]).sum(axis=(0, 1)) / max(w_sum, 1e-6) * 255.0
    print(f'  sheet avg: sRGB=({avg_rgb[0]:.1f}, {avg_rgb[1]:.1f}, {avg_rgb[2]:.1f}), mean_alpha={alpha.mean():.3f}')
    print(f'PAINTED thrown-dirt 1024 RGBA sheet in {time.time() - t0:.1f}s -> {sheet_path.name}')
    return rgb, alpha


def main():
    t_all = time.time()
    a = A.load()
    lut_a = make_lut(PAINT_SEED + 11)
    lut_b = make_lut(PAINT_SEED + 29)
    lut_c = make_lut(PAINT_SEED + 53)

    paint_crater_maps(a, lut_a, lut_b, lut_c)
    print(f'PAINT TOTAL {time.time() - t_all:.1f}s')


if __name__ == '__main__':
    main()

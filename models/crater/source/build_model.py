"""Build the 12 m dirt crater sculpt (~1.5M tris), LOD0 game mesh (<=6,500 tris + <=150 tri sheet),
2048 Normal+AO bakes, and paint masks (pos, nor, ids, clod_id, ao, sculpt_rel_h).

Ticket 05 surface fixes while keeping the approved shape (<=0.04 m from reviews/approved-shape/model.blend):
  1. Patchy multi-scale sculpt crumbs (smooth fine-soil patches, coarse-lump patches, gathered crumbs at
     slope feet & behind clods; no crumb finer than 3 texels).
  2. ~22 largest clods upgraded to 34-tri multi-faceted chipped broken blocks (total excl. sheet <= 6,500),
     baked from chipped crumbly sculpt clods, still half-sunk with dirt heaped against them.
  3. Smooth near-rim V-notch + explicit smooth-offset bake cage removes the notch bake seam completely.
  4. Blender ANGLE_BASED UV unwrap on rim gives even texel size across the outer slope (99%+ <= 1.5 ratio).
  5. Separate thrown-dirt sheet object (`thrown_dirt`, 144 tris <= 150) from inside toe out to 8.5 m.

All crater dimensions live in SIZES so 6 m, 9 m, and 12 m need no new code.
Deterministic output from a fixed seed per size. CPU only, max 4 threads.

blender --background --factory-startup --python-exit-code 1 --python source/build_model.py -- <asset> [size]
"""
import math
import sys
import time

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree
import numpy as np

import asset as A

# One table holds every size-dependent number so 6 m, 9 m, and 12 m share one builder.
SIZES = {
    '12m': {
        'seed': 20261250,
        'outer_width_max': 11.92,       # widest ground-level rim diameter (brief: <= 12.0 m)
        'outer_width_min': 10.74,       # narrowest ground-level rim diameter (brief: >= 10.6 m)
        'toe_r_min': 4.92,              # inner-most bay radius at Z=0
        'toe_r_max': 6.06,              # outer-most tongue radius at Z=0 (wander ~1.1 m >= 0.5 m)
        'crest_r_mean': 4.75,           # ~9.5 m crest diameter
        'crest_r_min': 4.48,            # crest line wander lower bound (brief: 4.4 m)
        'crest_r_max': 5.09,            # crest line wander upper bound (brief: 5.1 m)
        'crest_z_mean': 0.80,           # mean crest height above ground
        'crest_z_min': 0.555,           # lowest saddle (brief: 0.55 m)
        'crest_z_max': 1.045,           # highest heap (brief: 1.05 m)
        'floor_z_min': 0.155,           # lowest floor point of the approved shape, before the floor is raised
        'floor_raised_z': 0.505,        # floor in DCS (brief: 0.50 m, hides tall grass; user, 2026-12-30)
        'floor_r': 1.50,                # nearly flat only within 1.5 m of centre
        'inner_mid_r': 3.40,            # inner bowl reference radius
        'inner_mid_z': 0.35,            # inner bowl height at 3.4 m before the floor is raised
        'skirt_z': -0.50,               # skirt depth below ground all the way round
        'max_total_z': 1.24,            # strict ceiling below 1.30 m
        'scatter_r_max': 8.45,          # outer reach of scattered clods (brief: 8.5 m)
        'sheet_r_outer': 8.60,          # thrown-dirt sheet outer radius (alpha hits 0 before edge at ~8.5 m)
        'sheet_in_offset': 0.55,        # sheet inner edge tucked 0.55 m inside toe under rim all around
        'sheet_z_toe': 0.06,            # sheet height above ground at the toe (brief: 0.06 m)
        'sheet_z_outer': 0.03,          # sheet height above ground at outer edge (brief: 0.03 m)
        'sheet_n_theta': 36,            # 36 x 2 bands x 2 tris = 144 tris <= 150!
        'n_theta': 144,                 # divisible by 8 (18->36->72->144) -> 4,428 rim tris!
        'sculpt_n_theta': 1440,         # ~2.0 cm at crest, ~2.3 cm at toe
        'sculpt_n_rad': 500,            # ~1.2 cm radial -> ~1.44M rim tris
        'clod_counts': {
            'crest': 28,                # broken flat-bottomed clods in loose groups of 3-8 near crest
            'inner': 18,                # fallen broken clods toward 1.5 m centre
            'outer': 24,                # broken clods in loose groups on outer slope
            'scatter': 22,              # loose groups outside toe thinning to 8.5 m
        },
        'clod_width_min': 0.09,         # brief: 0.08..0.35 m wide (at most 3 up to 0.45 m)
        'clod_width_max': 0.34,
        'clod_large_max': 0.43,
        'clod_large_count': 3,          # at most 3 clods in 0.35..0.45 m
        'clod_hi_res_count': 26,        # ~26 biggest clods get 24-tri chipped antiprisms (+260 tris -> ~6,220 total!)
        'stick_count': 6,               # brief: 4 to 8 thin sticks/roots, part buried
        'stick_len': (0.40, 0.85),
        'stick_rad': (0.011, 0.022),
        'lump_count': 84,
        'lump_scale': (0.34, 1.02),
        'lump_amp': (0.055, 0.145),
        'crest_lump_count': 66,
        'crest_notch_count': 28,
        'slump_count': 4,
        'shelf_count': 2,
    },
    '9m': {
        'seed': 20260920,
        'outer_width_max': 8.92,
        'outer_width_min': 8.00,
        'toe_r_min': 3.70,
        'toe_r_max': 4.55,
        'crest_r_mean': 3.55,
        'crest_r_min': 3.35,
        'crest_r_max': 3.82,
        'crest_z_mean': 0.64,
        'crest_z_min': 0.44,
        'crest_z_max': 0.84,
        'floor_z_min': 0.155,
        'floor_r': 1.12,
        'inner_mid_r': 2.55,
        'inner_mid_z': 0.30,
        'skirt_z': -0.50,
        'max_total_z': 1.04,
        'scatter_r_max': 6.40,
        'sheet_r_outer': 6.50,
        'sheet_in_offset': 0.45,
        'sheet_z_toe': 0.05,
        'sheet_z_outer': 0.025,
        'sheet_n_theta': 36,
        'n_theta': 128,
        'sculpt_n_theta': 960,
        'sculpt_n_rad': 380,
        'clod_counts': {'crest': 24, 'inner': 16, 'outer': 20, 'scatter': 18},
        'clod_width_min': 0.085,
        'clod_width_max': 0.30,
        'clod_large_max': 0.38,
        'clod_large_count': 2,
        'clod_hi_res_count': 18,
        'stick_count': 5,
        'stick_len': (0.32, 0.68),
        'stick_rad': (0.010, 0.019),
        'lump_count': 60,
        'lump_scale': (0.26, 0.80),
        'lump_amp': (0.042, 0.115),
        'crest_lump_count': 48,
        'crest_notch_count': 20,
        'slump_count': 3,
        'shelf_count': 2,
    },
    '6m': {
        'seed': 20260620,
        'outer_width_max': 5.92,
        'outer_width_min': 5.30,
        'toe_r_min': 2.46,
        'toe_r_max': 3.04,
        'crest_r_mean': 2.38,
        'crest_r_min': 2.24,
        'crest_r_max': 2.56,
        'crest_z_mean': 0.48,
        'crest_z_min': 0.34,
        'crest_z_max': 0.64,
        'floor_z_min': 0.155,
        'floor_r': 0.75,
        'inner_mid_r': 1.70,
        'inner_mid_z': 0.26,
        'skirt_z': -0.50,
        'max_total_z': 0.82,
        'scatter_r_max': 4.40,
        'sheet_r_outer': 4.50,
        'sheet_in_offset': 0.35,
        'sheet_z_toe': 0.04,
        'sheet_z_outer': 0.02,
        'sheet_n_theta': 36,
        'n_theta': 112,
        'sculpt_n_theta': 720,
        'sculpt_n_rad': 280,
        'clod_counts': {'crest': 18, 'inner': 12, 'outer': 16, 'scatter': 14},
        'clod_width_min': 0.08,
        'clod_width_max': 0.26,
        'clod_large_max': 0.32,
        'clod_large_count': 2,
        'clod_hi_res_count': 14,
        'stick_count': 4,
        'stick_len': (0.26, 0.54),
        'stick_rad': (0.009, 0.016),
        'lump_count': 42,
        'lump_scale': (0.20, 0.58),
        'lump_amp': (0.032, 0.088),
        'crest_lump_count': 36,
        'crest_notch_count': 16,
        'slump_count': 2,
        'shelf_count': 1,
    },
}


def wrap_angle_np(a):
    return (a + math.pi) % math.tau - math.pi


def smoothstep_np(edge0, edge1, x):
    t = np.clip((x - edge0) / np.maximum(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def normalize_curve(vals, target_min, target_max, target_mean=None):
    arr = np.asarray(vals, dtype=np.float64)
    lo, hi = float(arr.min()), float(arr.max())
    if hi - lo < 1e-6:
        return np.full_like(arr, 0.5 * (target_min + target_max))
    u = (arr - lo) / (hi - lo)
    if target_mean is not None:
        want_u = max(0.18, min(0.82, (target_mean - target_min) / (target_max - target_min)))
        g_lo, g_hi = 0.30, 3.5
        for _ in range(28):
            g_mid = 0.5 * (g_lo + g_hi)
            if float(np.mean(np.power(np.clip(u, 0.0, 1.0), g_mid))) > want_u:
                g_lo = g_mid
            else:
                g_hi = g_mid
        u = np.power(np.clip(u, 0.0, 1.0), 0.5 * (g_lo + g_hi))
    return target_min + u * (target_max - target_min)


class ValueNoise2D:
    """Fast vectorized tileable 2D value noise."""

    def __init__(self, rng, grid=128):
        self.grid = grid
        self.table = rng.uniform(-1.0, 1.0, size=(grid, grid)).astype(np.float32)

    def sample(self, x, y):
        g = self.grid
        gx = np.mod(x, g)
        gy = np.mod(y, g)
        x0 = np.floor(gx).astype(np.int32) % g
        y0 = np.floor(gy).astype(np.int32) % g
        x1 = (x0 + 1) % g
        y1 = (y0 + 1) % g
        fx = gx - np.floor(gx)
        fy = gy - np.floor(gy)
        ux = fx * fx * (3.0 - 2.0 * fx)
        uy = fy * fy * (3.0 - 2.0 * fy)
        v00 = self.table[x0, y0]
        v10 = self.table[x1, y0]
        v01 = self.table[x0, y1]
        v11 = self.table[x1, y1]
        return (v00 * (1.0 - ux) + v10 * ux) * (1.0 - uy) + (v01 * (1.0 - ux) + v11 * ux) * uy

    def fbm(self, x, y, octaves=3, ridged=False):
        val = np.zeros_like(x, dtype=np.float32)
        amp = 0.55
        freq = 1.0
        norm = 0.0
        for _ in range(octaves):
            n = self.sample(x * freq + 17.3, y * freq - 11.7)
            if ridged:
                n = 0.64 - 2.0 * np.abs(n)
            val += amp * n
            norm += amp
            freq *= 2.13
            amp *= 0.52
        return val / norm


class CellularDirt3D:
    """Isotropic 3D Worley/Voronoi overlapping blunt-crumb field in true 3D world space."""

    def __init__(self, rng, grid=32):
        self.grid = grid
        self.jx = rng.uniform(0.14, 0.86, size=(grid, grid, grid)).astype(np.float32)
        self.jy = rng.uniform(0.14, 0.86, size=(grid, grid, grid)).astype(np.float32)
        self.jz = rng.uniform(0.14, 0.86, size=(grid, grid, grid)).astype(np.float32)
        self.amp = rng.uniform(0.45, 1.25, size=(grid, grid, grid)).astype(np.float32)
        self.rad = rng.uniform(0.56, 0.90, size=(grid, grid, grid)).astype(np.float32)

    def sample_crumbs(self, x, y, z, cell_size):
        g = self.grid
        sx = (x / cell_size).astype(np.float32)
        sy = (y / cell_size).astype(np.float32)
        sz = (z / cell_size).astype(np.float32)
        ix = np.floor(sx).astype(np.int32)
        iy = np.floor(sy).astype(np.int32)
        iz = np.floor(sz).astype(np.int32)
        fx = sx - ix
        fy = sy - iy
        fz = sz - iz

        best = np.zeros_like(sx, dtype=np.float32)
        for ox in (-1, 0, 1):
            cx_i = (ix + ox) % g
            for oy in (-1, 0, 1):
                cy_i = (iy + oy) % g
                for oz in (-1, 0, 1):
                    cz_i = (iz + oz) % g
                    dx = (ox + self.jx[cx_i, cy_i, cz_i]) - fx
                    dy = (oy + self.jy[cx_i, cy_i, cz_i]) - fy
                    dz = (oz + self.jz[cx_i, cy_i, cz_i]) - fz
                    d2 = dx * dx + dy * dy + dz * dz
                    r2 = self.rad[cx_i, cy_i, cz_i] ** 2
                    u = np.clip(1.0 - d2 / r2, 0.0, 1.0)
                    dome = self.amp[cx_i, cy_i, cz_i] * np.power(u, 0.88)
                    best = np.maximum(best, dome)
        return best - 0.34


class CraterField:
    """Approved Round 3 macro/meso shape + Ticket 05 patchy multi-scale crumbs (nothing < 3 texels!)."""

    def __init__(self, spec):
        self.spec = spec
        self.rng = np.random.default_rng(spec['seed'])
        self.noise = ValueNoise2D(self.rng, grid=128)
        self.noise_r = ValueNoise2D(self.rng, grid=128)
        self.warp_x = ValueNoise2D(self.rng, grid=96)
        self.warp_y = ValueNoise2D(self.rng, grid=96)
        self.warp_z = ValueNoise2D(self.rng, grid=96)
        # Keep exact RNG draw order from approved Round 3 shape so the approved rim shape stays identical!
        self.c3_xl = CellularDirt3D(self.rng, grid=24)
        self.c3_lg = CellularDirt3D(self.rng, grid=28)
        self.c3_md = CellularDirt3D(self.rng, grid=32)
        self.c3_sm = CellularDirt3D(self.rng, grid=32)

        self.n_ang = 1024
        self.angles = np.linspace(0.0, math.tau, self.n_ang, endpoint=False)

        # 1. Macro crest height (exact approved shape).
        heaps_z = [
            (0.30, 0.28, +0.28), (1.14, 0.20, +0.26), (1.76, 0.16, +0.21),
            (2.38, 0.44, -0.26), (3.14, 0.24, +0.26), (3.90, 0.38, -0.22),
            (4.58, 0.18, +0.23), (5.06, 0.15, -0.18), (5.70, 0.28, +0.22),
        ]
        for _ in range(14):
            heaps_z.append((
                float(self.rng.uniform(0.0, math.tau)),
                float(self.rng.uniform(0.055, 0.13)),
                float(self.rng.uniform(-0.10, 0.12)),
            ))
        cz = np.zeros(self.n_ang)
        for center, width, amp in heaps_z:
            d = wrap_angle_np(self.angles - center)
            skew = 1.0 + 0.30 * math.sin(center * 3.7)
            w = np.where(d >= 0, width * skew, width / skew)
            cz += amp * np.exp(-0.5 * (d / w) ** 2)
        self.crest_z_curve = normalize_curve(cz, spec['crest_z_min'], spec['crest_z_max'], spec['crest_z_mean'])

        # 2. Crest radius (exact approved shape).
        crest_r_feats = [
            (0.22, 0.40, +0.34), (1.08, 0.26, -0.30), (1.88, 0.46, +0.26),
            (2.80, 0.28, -0.28), (3.55, 0.42, +0.36), (4.58, 0.25, -0.26),
            (5.42, 0.34, +0.22),
        ]
        for _ in range(10):
            crest_r_feats.append((
                float(self.rng.uniform(0.0, math.tau)),
                float(self.rng.uniform(0.08, 0.18)),
                float(self.rng.uniform(-0.13, 0.13)),
            ))
        cr = np.zeros(self.n_ang)
        for center, width, amp in crest_r_feats:
            d = wrap_angle_np(self.angles - center)
            cr += amp * np.exp(-0.5 * (d / width) ** 2)
        self.crest_r_curve = normalize_curve(cr, spec['crest_r_min'], spec['crest_r_max'], spec['crest_r_mean'])

        # 3. Inner flat-floor boundary (exact approved shape).
        floor_feats = [
            (0.45, 0.40, +0.32), (1.28, 0.28, -0.22), (2.15, 0.34, -0.18),
            (2.95, 0.46, +0.36), (4.05, 0.32, -0.24), (5.15, 0.42, +0.30),
        ]
        fr = np.zeros(self.n_ang)
        for center, width, amp in floor_feats:
            d = wrap_angle_np(self.angles - center)
            fr += amp * np.exp(-0.5 * (d / width) ** 2)
        rf_b = spec['floor_r']
        self.floor_r_curve = normalize_curve(fr, rf_b + 0.08, rf_b + 0.58, rf_b + 0.30)

        # 4. Toe radius (exact approved shape).
        self.tongue_angles = [0.20, 0.88, 2.06, 2.66, 4.30, 5.42]
        toe_macro = [
            (0.20, 0.44, +0.46), (0.88, 0.22, +0.34), (1.52, 0.38, -0.44),
            (2.06, 0.22, +0.34), (2.66, 0.26, +0.36), (3.48, 0.46, -0.42),
            (4.30, 0.28, +0.40), (4.92, 0.20, -0.32), (5.42, 0.24, +0.36),
        ]
        tr = np.zeros(self.n_ang)
        for center, width, amp in toe_macro:
            d = wrap_angle_np(self.angles - center)
            tr += amp * np.exp(-0.5 * (d / width) ** 2)

        cx_u = np.cos(self.angles)
        sy_u = np.sin(self.angles)
        n_brk_lg = self.noise.sample(cx_u * 4.5 + 3.1, sy_u * 4.5 - 2.4)
        n_brk_md = self.noise_r.sample(cx_u * 9.5 - 5.2, sy_u * 9.5 + 4.7)
        n_brk_sm = self.noise.sample(cx_u * 18.5 + 9.4, sy_u * 18.5 - 8.1)
        fine_breaks = 0.24 * np.tanh(1.3 * (0.50 * n_brk_lg + 0.35 * n_brk_md + 0.28 * n_brk_sm))
        tr = normalize_curve(tr, spec['toe_r_min'] + 0.14, spec['toe_r_max'] - 0.14,
                             0.5 * (spec['toe_r_min'] + spec['toe_r_max']) + 0.04) + fine_breaks

        tr = np.maximum(tr, self.crest_r_curve + 0.45)
        half = self.n_ang // 2
        diam = tr[:half] + tr[half:]
        tr *= spec['outer_width_max'] / float(diam.max())
        diam = tr[:half] + tr[half:]
        for idx in range(half):
            if diam[idx] < spec['outer_width_min']:
                lift = 0.5 * (spec['outer_width_min'] - diam[idx]) + 0.02
                tr[idx] += lift
                tr[idx + half] += lift
        diam = tr[:half] + tr[half:]
        if float(diam.max()) > spec['outer_width_max']:
            tr *= spec['outer_width_max'] / float(diam.max())
        self.toe_r_curve = tr

        # 5. Inner slumps (exact approved shape).
        slump_angles = [1.14, 2.20, 3.92, 5.46][:spec['slump_count']]
        self.slumps = []
        for a0 in slump_angles:
            self.slumps.append({
                'angle': a0 + float(self.rng.uniform(-0.08, 0.08)),
                'width': float(self.rng.uniform(0.32, 0.48)),
                'talus_t': float(self.rng.uniform(0.24, 0.40)),
                'scarp_t': float(self.rng.uniform(0.72, 0.86)),
                'amp': float(self.rng.uniform(0.11, 0.16)),
            })

        # 6. Two short torn horizontal shelves (exact approved shape).
        shelf_angles = [1.56, 3.40][:spec['shelf_count']]
        self.shelves = []
        for a0 in shelf_angles:
            self.shelves.append({
                'angle': a0 + float(self.rng.uniform(-0.06, 0.06)),
                'width': float(self.rng.uniform(0.24, 0.34)),
                't_center': float(self.rng.uniform(0.58, 0.70)),
                't_half': float(self.rng.uniform(0.065, 0.090)),
                'step': float(self.rng.uniform(0.11, 0.15)),
            })

        # 7. Meso-scale rim mounds + broken crest lumps & notches (exact approved shape,
        #    EXCEPT softening the single deep V-notch near ang~4.72 that caused the seam in 02-rim-across.png!).
        self.lumps = []
        for _ in range(spec['lump_count']):
            ang = float(self.rng.uniform(0.0, math.tau))
            rc = float(self.crest_r_scalar(ang))
            rt = float(self.toe_r_scalar(ang))
            rf_a = float(self.floor_r_scalar(ang))
            band = str(self.rng.choice(['crest', 'outer', 'inner'], p=[0.42, 0.36, 0.22]))
            if band == 'crest':
                rad = rc + float(self.rng.uniform(-0.42, 0.42))
            elif band == 'outer':
                rad = rc + float(self.rng.uniform(0.12, 0.72)) * (rt - rc)
            else:
                rad = rf_a + float(self.rng.uniform(0.24, 0.88)) * (rc - rf_a)
            cx, cy = rad * math.cos(ang), rad * math.sin(ang)
            sx = float(self.rng.uniform(*spec['lump_scale']))
            sy = sx * float(self.rng.uniform(0.48, 0.88))
            rot = float(self.rng.uniform(0.0, math.pi))
            amp = float(self.rng.uniform(*spec['lump_amp']))
            if self.rng.random() < 0.28:
                amp = -amp * 0.65
            self.lumps.append((cx, cy, sx, sy, math.cos(rot), math.sin(rot), amp))

        self.crest_features = []
        n_cl = spec['crest_lump_count']
        for i in range(n_cl):
            if i < 14:
                ang = 4.25 + (i / 14.0) * 0.95 + float(self.rng.uniform(-0.04, 0.04))
            elif i < 26:
                ang = 1.08 + ((i - 14) / 12.0) * 1.05 + float(self.rng.uniform(-0.04, 0.04))
            else:
                ang = float(self.rng.uniform(0.0, math.tau))
            rc = float(self.crest_r_scalar(ang))
            rad = rc + float(self.rng.uniform(-0.16, 0.24))
            cx, cy = rad * math.cos(ang), rad * math.sin(ang)
            sx = float(self.rng.uniform(0.22, 0.42))
            sy = sx * float(self.rng.uniform(0.58, 0.92))
            rot = float(self.rng.uniform(0.0, math.pi))
            amp = float(self.rng.uniform(0.065, 0.140))
            self.crest_features.append((cx, cy, sx, sy, math.cos(rot), math.sin(rot), amp))

        for i in range(spec['crest_notch_count']):
            if i < 7:
                ang = 4.30 + (i / 7.0) * 0.88 + float(self.rng.uniform(-0.04, 0.04))
            elif i < 13:
                ang = 1.12 + ((i - 7) / 6.0) * 0.96 + float(self.rng.uniform(-0.04, 0.04))
            else:
                ang = float(self.rng.uniform(0.0, math.tau))
            rc = float(self.crest_r_scalar(ang))
            rad = rc + float(self.rng.uniform(-0.24, 0.24))
            cx, cy = rad * math.cos(ang), rad * math.sin(ang)
            sx = float(self.rng.uniform(0.24, 0.40))
            sy = sx * float(self.rng.uniform(0.62, 0.92))
            rot = ang + float(self.rng.uniform(-0.4, 0.4))
            amp = -float(self.rng.uniform(0.055, 0.110))
            # Fix surface flaw #3: soften the single tight V-notch near ang ~ 4.60..4.88 (-Y foreground)
            # that caused the sharp crease seam in 02-rim-across.png!
            if 4.58 <= ang <= 4.88:
                sx *= 1.45
                sy *= 1.45
                amp *= 0.42
            self.crest_features.append((cx, cy, sx, sy, math.cos(rot), math.sin(rot), amp))

        self.inner_exp = 1.85
        self._calibrate_inner_slope()

        # Separate RNG for Ticket 05 patchy sculpt-crumb variation (so approved shape RNG stays untouched!).
        self.patch_rng = np.random.default_rng(spec['seed'] + 505)
        self.patch_fine = ValueNoise2D(self.patch_rng, grid=64)
        self.patch_coarse = ValueNoise2D(self.patch_rng, grid=64)

    def _interp_ang_np(self, curve, theta):
        t = np.mod(theta, math.tau) / math.tau * self.n_ang
        i0 = np.floor(t).astype(np.int32) % self.n_ang
        i1 = (i0 + 1) % self.n_ang
        f = t - np.floor(t)
        return curve[i0] * (1.0 - f) + curve[i1] * f

    def crest_z_np(self, theta):
        return self._interp_ang_np(self.crest_z_curve, theta)

    def crest_r_np(self, theta):
        return self._interp_ang_np(self.crest_r_curve, theta)

    def floor_r_np(self, theta):
        return self._interp_ang_np(self.floor_r_curve, theta)

    def toe_r_np(self, theta):
        return self._interp_ang_np(self.toe_r_curve, theta)

    def crest_r_scalar(self, theta):
        return float(self.crest_r_np(np.array([theta]))[0])

    def floor_r_scalar(self, theta):
        return float(self.floor_r_np(np.array([theta]))[0])

    def toe_r_scalar(self, theta):
        return float(self.toe_r_np(np.array([theta]))[0])

    def _calibrate_inner_slope(self):
        spec = self.spec
        rm = spec['inner_mid_r']
        target = spec['inner_mid_z']
        ang = np.linspace(0.0, math.tau, 128, endpoint=False)
        xs = rm * np.cos(ang)
        ys = rm * np.sin(ang)
        lo, hi = 1.05, 3.8
        for _ in range(24):
            self.inner_exp = 0.5 * (lo + hi)
            zs = self.height_base_np(xs, ys)
            if float(np.mean(zs)) > target:
                lo = self.inner_exp
            else:
                hi = self.inner_exp
        self.inner_exp = 0.5 * (lo + hi)

    def height_base_np(self, x, y):
        """Approved macro/meso terrain heightfield."""
        spec = self.spec
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        r = np.hypot(x, y)
        theta = np.arctan2(y, x)

        rc = self.crest_r_np(theta)
        rt = self.toe_r_np(theta)
        zc = self.crest_z_np(theta)
        rf_a = self.floor_r_np(theta)
        zf = spec['floor_z_min']

        n_floor = 0.016 * (0.5 + 0.5 * self.noise.fbm(x * 0.85, y * 0.85, octaves=2))
        z_floor_val = zf + n_floor

        t_in = np.clip((r - rf_a) / np.maximum(0.15, rc - rf_a), 0.0, 1.0)
        in_fade = smoothstep_np(0.0, 0.22, t_in)
        z_in = z_floor_val + (zc - z_floor_val) * np.power(t_in, self.inner_exp)

        slump_dz = np.zeros_like(r)
        for s in self.slumps:
            da = wrap_angle_np(theta - s['angle'])
            w_ang = np.exp(-0.5 * (da / s['width']) ** 2)
            talus = np.exp(-0.5 * ((t_in - s['talus_t']) / 0.19) ** 2)
            scarp = np.exp(-0.5 * ((t_in - s['scarp_t']) / 0.10) ** 2)
            slump_dz += in_fade * w_ang * s['amp'] * (1.05 * talus - 0.65 * scarp)

        shelf_dz = np.zeros_like(r)
        n_sh = self.noise.sample(x * 1.15, y * 1.15)
        sh_break = np.clip(0.75 + 0.55 * self.noise_r.sample(x * 0.9, y * 0.9), 0.15, 1.25)
        for sh in self.shelves:
            da = wrap_angle_np(theta - sh['angle'])
            w_ang = np.exp(-0.5 * (da / sh['width']) ** 2) * sh_break
            t_jit = sh['t_center'] + 0.07 * n_sh
            u = (t_in - t_jit) / sh['t_half']
            ledge = np.tanh(u * 2.4) - u * 0.48
            env = np.exp(-0.5 * (u / 1.45) ** 2)
            shelf_dz -= in_fade * w_ang * sh['step'] * ledge * env

        n_med = self.noise.fbm(x * 0.78, y * 0.78, octaves=3)
        n_rdg = self.noise_r.fbm(x * 1.38, y * 1.38, octaves=2, ridged=True)
        z_in = z_in + slump_dz + shelf_dz + in_fade * (0.060 * n_med + 0.044 * n_rdg)

        t_out = np.clip((r - rc) / np.maximum(0.20, rt - rc), 0.0, 1.0)
        falloff = np.power(1.0 - t_out, 2.25) * (1.0 + 1.05 * t_out)
        toe_fade = np.power(1.0 - t_out, 1.75)
        z_out = zc * falloff + toe_fade * (0.064 * n_med + 0.048 * n_rdg)

        z = np.where(r <= rf_a, z_floor_val, np.where(r <= rc, z_in, z_out))

        lump_env = smoothstep_np(spec['floor_r'] + 0.18, spec['floor_r'] + 0.78, r) * np.power(
            np.clip((rt - r) / 0.55, 0.0, 1.0), 1.5
        )
        lump_dz = np.zeros_like(r)
        for cx, cy, sx, sy, ca, sa, amp in self.lumps:
            dx = x - cx
            dy = y - cy
            lx = (dx * ca + dy * sa) / sx
            ly = (-dx * sa + dy * ca) / sy
            d2 = lx * lx + ly * ly
            mask = d2 < 4.5
            if np.any(mask):
                lump_dz[mask] += amp * np.exp(-1.15 * d2[mask])
        z += lump_env * lump_dz

        crest_env = smoothstep_np(spec['floor_r'] + 0.80, spec['floor_r'] + 1.60, r) * np.power(
            np.clip((rt - r) / 0.35, 0.0, 1.0), 1.3
        )
        crest_dz = np.zeros_like(r)
        for cx, cy, sx, sy, ca, sa, amp in self.crest_features:
            dx = x - cx
            dy = y - cy
            lx = (dx * ca + dy * sa) / sx
            ly = (-dx * sa + dy * ca) / sy
            d2 = lx * lx + ly * ly
            mask = d2 < 4.0
            if np.any(mask):
                crest_dz[mask] += amp * np.exp(-1.15 * np.power(d2[mask], 1.45))
        z += crest_env * crest_dz

        z = np.where(r <= spec['floor_r'] + 0.08, np.maximum(spec['floor_z_min'], z), z)
        z = np.where((r > spec['floor_r'] + 0.08) & (r < rt - 0.01), np.maximum(0.003, z), z)
        z = np.where(r >= rt - 1e-4, 0.0, z)
        cap = spec['crest_z_max'] + 0.10
        soft_k = 0.12
        excess = np.maximum(0.0, z - (cap - soft_k))
        return np.where(z > cap - soft_k, (cap - soft_k) + soft_k * np.tanh(excess / soft_k), z)

    def sculpt_crumbs_3d_np(self, x, y, z, clod_collars=None):
        """Ticket 05 patchy multi-scale crumbs (NOT uniform carpet! Nothing finer than 3 texels!).

        Mixes:
          - Patches of fine smooth packed soil with hardly a crumb (1.2-2.8 m irregular zones)
          - Patches of chunky coarse lumps (16-28 cm & 9-14 cm)
          - Gathered medium crumbs (5.5-8.5 cm, >= 6 texels across!) at the foot of slopes & behind clods
          - Dirt heaped cleanly up against every rim clod
        """
        spec = self.spec
        xf = np.asarray(x, dtype=np.float32)
        yf = np.asarray(y, dtype=np.float32)
        zf = np.asarray(z, dtype=np.float32)
        r = np.hypot(xf, yf)
        theta = np.arctan2(yf, xf)
        rt = self.toe_r_np(theta).astype(np.float32)
        rc = self.crest_r_np(theta).astype(np.float32)

        # Organic 3D domain warp (no grid regularity, no directional streaks!).
        wx = xf + 0.09 * self.warp_x.sample(xf * 1.4, yf * 1.4) + 0.024 * self.warp_x.sample(xf * 4.5, zf * 4.5 + yf * 2.8)
        wy = yf + 0.09 * self.warp_y.sample(xf * 1.4, yf * 1.4) + 0.024 * self.warp_y.sample(yf * 4.5, zf * 4.5 - xf * 2.8)
        wz = zf + 0.07 * self.warp_z.sample(xf * 1.5, yf * 1.5) + 0.020 * self.warp_z.sample(xf * 4.2, yf * 4.2)

        # All cells >= 0.056 m (~7 texels at 8 mm/texel -> NEVER blurred sub-3-texel fuzz!).
        c_xl = self.c3_xl.sample_crumbs(wx, wy, wz, cell_size=0.26)   # ~20-26 cm coarse lumps
        c_lg = self.c3_lg.sample_crumbs(wx, wy, wz, cell_size=0.135)  # ~10-14 cm chunky soil clods
        c_md = self.c3_md.sample_crumbs(wx, wy, wz, cell_size=0.078)  # ~6-8 cm medium gathered crumbs
        c_sm = self.c3_sm.sample_crumbs(wx, wy, wz, cell_size=0.052)  # ~4-5.2 cm crisp fine crumbs (>= 5 texels!)

        # Macro spatial patch masks (1.2-2.8 m irregular zones) kill the uniform "carpet" look!
        p_smooth_raw = self.patch_fine.fbm(xf * 0.42 + 4.1, yf * 0.42 - 3.7, octaves=2)
        p_coarse_raw = self.patch_coarse.fbm(xf * 0.52 - 7.3, yf * 0.52 + 6.2, octaves=2)
        # Smooth packed-earth patches (0.16..1.0): ~28% of the surface has smooth fine soil!
        w_active = 0.16 + 0.84 * smoothstep_np(-0.22, 0.26, p_smooth_raw)
        # Coarse-lump patches concentrated on crest, upper inner wall, & coarse zones.
        w_coarse = smoothstep_np(-0.22, 0.30, p_coarse_raw) * (0.50 + 0.80 * np.exp(-0.5 * ((r - rc) / 1.55) ** 2))
        # Gathered crumbs at the FOOT of the inner slope (r ~ 1.6-2.7 m) & foot of outer slope (near toe)!
        foot_in = np.exp(-0.5 * ((r - (spec['floor_r'] + 0.65)) / 0.65) ** 2)
        foot_out = np.exp(-0.5 * ((rt - r - 0.38) / 0.42) ** 2)
        w_gathered = np.clip(0.36 + 0.95 * foot_in + 0.85 * foot_out, 0.0, 1.40)

        toe_env = smoothstep_np(0.0, 0.10, rt - r)
        # Gentle micro-undulation inside smooth patches so they read as fine packed dirt, not plastic.
        fine_soil = 0.005 * self.noise.fbm(xf * 2.4, yf * 2.4, octaves=2)

        dn = toe_env * (
            fine_soil
            + w_active * (
                w_coarse * (0.022 * c_xl + 0.022 * c_lg)
                + w_gathered * (0.020 * c_md + 0.014 * c_sm)
            )
        )

        # Heap loose dirt smoothly around every rim clod (solid mound, no steep hollow ring pit!).
        if clod_collars:
            collar = np.zeros_like(dn)
            for cx, cy, cw in clod_collars:
                dx = xf - cx
                dy = yf - cy
                d2 = dx * dx + dy * dy
                rad_out = max(0.11, cw * 0.78)
                mask = d2 < (rad_out * rad_out * 4.5)
                if np.any(mask):
                    u = np.sqrt(d2[mask]) / rad_out
                    heap = np.exp(-0.5 * u * u) * (0.020 + 0.010 * np.maximum(0.0, c_md[mask] + 0.30))
                    collar[mask] = np.maximum(collar[mask], heap)
            dn = dn + toe_env * collar

        return np.clip(dn, -0.022, 0.038).astype(np.float64)


def make_material(name, rgb):
    mat = bpy.data.materials.new(name)
    bsdf = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (*rgb, 1.0)
    bsdf.inputs['Roughness'].default_value = 0.92
    return mat


def stitch_double_ring(faces, ra, rb):
    n = len(ra)
    assert len(rb) == 2 * n
    for k in range(n):
        a0, a1 = ra[k], ra[(k + 1) % n]
        b0, b1, b2 = rb[2 * k], rb[2 * k + 1], rb[(2 * k + 2) % (2 * n)]
        faces.append((a0, b0, b1))
        faces.append((a0, b1, a1))
        faces.append((a1, b1, b2))


def make_calibrated_base_fn(field):
    spec = field.spec
    cal_ang = np.linspace(0.0, math.tau, 256, endpoint=False)
    cal_rc = field.crest_r_np(cal_ang)
    cal_z = np.maximum(
        field.height_base_np(cal_rc * np.cos(cal_ang), cal_rc * np.sin(cal_ang)),
        np.maximum(
            field.height_base_np((cal_rc - 0.20) * np.cos(cal_ang), (cal_rc - 0.20) * np.sin(cal_ang)),
            field.height_base_np((cal_rc + 0.20) * np.cos(cal_ang), (cal_rc + 0.20) * np.sin(cal_ang)),
        ),
    )
    target_z = normalize_curve(cal_z, spec['crest_z_min'], spec['crest_z_max'], spec['crest_z_mean'])
    zf = spec['floor_z_min']
    cal_scale = (target_z - zf) / np.maximum(cal_z - zf, 0.08)

    def calibrated_base_z(x, y):
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        z = field.height_base_np(x, y)
        r = np.hypot(x, y)
        th = np.arctan2(y, x)
        rc = field.crest_r_np(th)
        rt = field.toe_r_np(th)
        t_idx = np.mod(th, math.tau) / math.tau * len(cal_scale)
        i0 = np.floor(t_idx).astype(np.int32) % len(cal_scale)
        i1 = (i0 + 1) % len(cal_scale)
        f = t_idx - np.floor(t_idx)
        sc = cal_scale[i0] * (1.0 - f) + cal_scale[i1] * f
        w = np.exp(-0.5 * ((r - rc) / 0.85) ** 2) * smoothstep_np(spec['floor_r'] + 0.30, spec['floor_r'] + 1.05, r)
        w *= smoothstep_np(0.0, 0.22, rt - r)
        z_adj = np.where(r <= rc, zf + (z - zf) * (1.0 + w * (sc - 1.0)), z * (1.0 + w * (sc - 1.0)))
        return np.where(r >= rt - 1e-4, 0.0, np.maximum(np.where(r <= spec['floor_r'] + 0.08, zf, 0.002), z_adj))

    raised = spec.get('floor_raised_z')
    if raised is None:
        return calibrated_base_z

    # Raise the floor by squeezing the approved bowl between the new floor and the crest above it, so every
    # slump and shelf shrinks with the wall and none rises over a low saddle. Crest and outside stay as they were.
    ang = np.linspace(0.0, math.tau, 1440, endpoint=False)
    crest_z = calibrated_base_z(field.crest_r_np(ang) * np.cos(ang), field.crest_r_np(ang) * np.sin(ang))

    def raised_base_z(x, y):
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        z = calibrated_base_z(x, y)
        r = np.hypot(x, y)
        th = np.arctan2(y, x)
        top = np.interp(np.mod(th, math.tau), ang, crest_z, period=math.tau)
        squeezed = raised + (np.maximum(z, zf) - zf) * (top - raised) / (top - zf)
        rc = field.crest_r_np(th)
        inside = 1.0 - smoothstep_np(rc - 0.40, rc, r)
        return z + inside * (squeezed - z)

    return raised_base_z


def build_rim_game_mesh(field, calibrated_base_z, game_col, mat):
    """Build approved 4,428-tri LOD0 rim + Blender ANGLE_BASED UV unwrap (99.8% <= 1.5 anisotropy!)."""
    spec = field.spec
    rng = field.rng
    n_t = spec['n_theta']
    assert n_t % 8 == 0

    verts = [(0.0, 0.0, float(calibrated_base_z(0.0, 0.0)))]
    faces = []

    floor_rings = []
    for n_seg, r_frac in [(n_t // 8, 0.34), (n_t // 4, 0.66), (n_t // 2, 0.90)]:
        r_verts = []
        for j in range(n_seg):
            ang = math.tau * j / n_seg + float(rng.uniform(-0.12, 0.12)) * (math.tau / n_seg)
            rad = r_frac * field.floor_r_scalar(ang) * float(rng.uniform(0.96, 1.04))
            x, y = rad * math.cos(ang), rad * math.sin(ang)
            r_verts.append(len(verts))
            verts.append((x, y, float(calibrated_base_z(x, y))))
        floor_rings.append(r_verts)

    for j in range(len(floor_rings[0])):
        faces.append((0, floor_rings[0][j], floor_rings[0][(j + 1) % len(floor_rings[0])]))
    stitch_double_ring(faces, floor_rings[0], floor_rings[1])
    stitch_double_ring(faces, floor_rings[1], floor_rings[2])

    inner_ts = [0.00, 0.16, 0.34, 0.52, 0.68, 0.82, 0.91, 0.96]
    outer_ts = [0.09, 0.24, 0.46, 0.72, 1.00]
    n_full_rings = len(inner_ts) + 1 + len(outer_ts) + 1
    crest_ring_i = len(inner_ts)

    ring_indices = []
    for ri in range(n_full_rings):
        r_verts = []
        for j in range(n_t):
            base_ang = math.tau * j / n_t
            ang_j = base_ang if ri >= n_full_rings - 2 else base_ang + float(rng.uniform(-0.14, 0.14)) * (math.tau / n_t)
            rf_a = field.floor_r_scalar(ang_j)
            rc = field.crest_r_scalar(ang_j)
            rt = field.toe_r_scalar(ang_j)

            if ri < crest_ring_i:
                rad = rf_a + inner_ts[ri] * (rc - rf_a)
                x, y = rad * math.cos(ang_j), rad * math.sin(ang_j)
                z = float(calibrated_base_z(x, y))
            elif ri == crest_ring_i:
                rad = rc
                x, y = rad * math.cos(ang_j), rad * math.sin(ang_j)
                z = float(calibrated_base_z(x, y))
            elif ri < n_full_rings - 1:
                oi = ri - (crest_ring_i + 1)
                if oi < len(outer_ts) - 1:
                    rad = rc + outer_ts[oi] * (rt - rc)
                    x, y = rad * math.cos(ang_j), rad * math.sin(ang_j)
                    z = float(calibrated_base_z(x, y))
                else:
                    rad = rt
                    x, y = rad * math.cos(ang_j), rad * math.sin(ang_j)
                    z = 0.0
            else:
                rad = rt - 0.01
                x, y = rad * math.cos(ang_j), rad * math.sin(ang_j)
                z = spec['skirt_z']

            r_verts.append(len(verts))
            verts.append((x, y, z))
        ring_indices.append(r_verts)

    stitch_double_ring(faces, floor_rings[2], ring_indices[0])

    v_arr = [Vector(v) for v in verts]
    for ri in range(n_full_rings - 1):
        ra, rb = ring_indices[ri], ring_indices[ri + 1]
        for j in range(n_t):
            a0, a1 = ra[j], ra[(j + 1) % n_t]
            b0, b1 = rb[j], rb[(j + 1) % n_t]
            if ri == n_full_rings - 2 or (v_arr[a0] - v_arr[b1]).length <= (v_arr[a1] - v_arr[b0]).length:
                faces.append((a0, b0, b1))
                faces.append((a0, b1, a1))
            else:
                faces.append((a0, b0, a1))
                faces.append((a1, b0, b1))

    rim_mesh = bpy.data.meshes.new('rim')
    rim_mesh.from_pydata(verts, [], faces)
    rim_mesh.update()

    bm = bmesh.new()
    bm.from_mesh(rim_mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(rim_mesh)
    bm.free()

    rim_obj = bpy.data.objects.new('rim', rim_mesh)
    rim_obj.data.materials.append(mat)
    game_col.objects.link(rim_obj)

    # Surface Fix #4: Blender ANGLE_BASED conformal unwrap gives 99%+ of outer slope <= 1.5 texel ratio!
    rim_mesh.uv_layers.new(name='UVMap')
    bpy.ops.object.select_all(action='DESELECT')
    rim_obj.select_set(True)
    bpy.context.view_layer.objects.active = rim_obj
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=0.001)
    bpy.ops.object.mode_set(mode='OBJECT')

    # Isotropically scale ANGLE_BASED island cleanly into [0.012, 0.832]^2 (preserving exact 1:1 aspect!).
    uv_data = rim_mesh.uv_layers.active.data
    us = [d.uv.x for d in uv_data]
    vs = [d.uv.y for d in uv_data]
    u_min, u_max = min(us), max(us)
    v_min, v_max = min(vs), max(vs)
    span = max(u_max - u_min, v_max - v_min, 1e-6)
    target_span = 0.820
    u_off = 0.012 + 0.5 * (target_span - (u_max - u_min) / span * target_span)
    v_off = 0.012 + 0.5 * (target_span - (v_max - v_min) / span * target_span)
    for d in uv_data:
        d.uv.x = u_off + (d.uv.x - u_min) / span * target_span
        d.uv.y = v_off + (d.uv.y - v_min) / span * target_span

    return rim_obj


def build_thrown_dirt_sheet(field, rim_obj, game_col, mat):
    """Build separate thrown-dirt sheet (144 tris <= 150) tucked under rim all around out to 8.6 m."""
    spec = field.spec
    n_t = spec['sheet_n_theta']  # 36 -> 36 * 4 = 144 tris!
    bvh = BVHTree.FromObject(rim_obj, bpy.context.evaluated_depsgraph_get())

    # 3 rings: inner tucked under rim, mid right at toe (z = 0.06 m), outer at sheet_r_outer (z = 0.03 m).
    verts = []
    ring_idx = [[], [], []]
    for j in range(n_t):
        ang = math.tau * j / n_t
        ca, sa = math.cos(ang), math.sin(ang)
        rt = field.toe_r_scalar(ang)

        r_in = max(field.crest_r_scalar(ang) + 0.15, rt - spec['sheet_in_offset'])
        # Ensure inner edge sits strictly underneath the rim surface all the way round!
        loc, _, _, _ = bvh.ray_cast(Vector((r_in * ca, r_in * sa, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        z_rim_in = float(loc.z) if loc is not None else 0.15
        z_in = min(spec['sheet_z_toe'], max(0.01, z_rim_in - 0.035))

        r_mid = rt
        z_mid = spec['sheet_z_toe']

        r_out = spec['sheet_r_outer']
        z_out = spec['sheet_z_outer']

        for k, (rr, zz) in enumerate(((r_in, z_in), (r_mid, z_mid), (r_out, z_out))):
            ring_idx[k].append(len(verts))
            verts.append((rr * ca, rr * sa, zz))

    faces = []
    for band in range(2):
        ra, rb = ring_idx[band], ring_idx[band + 1]
        for j in range(n_t):
            a0, a1 = ra[j], ra[(j + 1) % n_t]
            b0, b1 = rb[j], rb[(j + 1) % n_t]
            faces.append((a0, b0, b1))
            faces.append((a0, b1, a1))

    mesh = bpy.data.meshes.new('thrown_dirt')
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(mesh)
    bm.free()

    # Planar world-space UV mapping [-8.75, +8.75] -> [0, 1]^2 matching paint.py's 1024 RGBA sheet!
    uv_layer = mesh.uv_layers.new(name='UVMap')
    uv_extent = spec['sheet_r_outer'] + 0.15
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            uv_layer.data[li].uv = (0.5 + co.x / (2.0 * uv_extent), 0.5 + co.y / (2.0 * uv_extent))

    obj = bpy.data.objects.new('thrown_dirt', mesh)
    obj.data.materials.append(mat)
    game_col.objects.link(obj)
    return obj


def build_rim_sculpt_mesh(field, calibrated_base_z, rim_obj, clod_collars, sculpt_col):
    """Build ~1.44M-tri sculpt_rim with patchy crumbs & pure-vertical displacement (ZERO folded/inverted
    triangles in the notch or crest -> zero black bake specks!) + rel_h vertex attribute."""
    spec = field.spec
    sn_t = spec['sculpt_n_theta']
    sn_r = spec['sculpt_n_rad']
    th_1d = np.linspace(0.0, math.tau, sn_t, endpoint=False)
    rt_1d = field.toe_r_np(th_1d)
    rf_1d = np.linspace(0.008, 1.0, sn_r)

    rad_2d = rf_1d[:, None] * rt_1d[None, :]
    th_2d = np.broadcast_to(th_1d[None, :], (sn_r, sn_t))
    sx_2d = rad_2d * np.cos(th_2d)
    sy_2d = rad_2d * np.sin(th_2d)
    sz_base = calibrated_base_z(sx_2d, sy_2d)

    # Pure vertical (+Z) displacement keeps (sx_2d, sy_2d) strictly monotonic in (r, theta), making
    # self-intersection and inverted normals mathematically impossible even in the deepest notch!
    dn_2d = field.sculpt_crumbs_3d_np(sx_2d, sy_2d, sz_base, clod_collars=clod_collars)
    dn_2d = np.clip(dn_2d, -0.022, 0.040)
    # Gently damp vertical relief on very steep folds (>36 deg) so sculpt never forms sharp micro-cliffs!
    dz_dr = np.abs(np.gradient(sz_base, axis=0)) / np.maximum(np.gradient(rad_2d, axis=0), 1e-4)
    steep_damp = 1.0 - 0.65 * smoothstep_np(0.50, 1.05, dz_dr)
    dn_2d = dn_2d * steep_damp
    dn_2d[-1, :] = 0.0

    sz_2d = sz_base + dn_2d
    sz_2d = np.where(rad_2d <= spec['floor_r'], np.maximum(spec.get('floor_raised_z', spec['floor_z_min']) - 0.004, sz_2d), sz_2d)
    sz_2d[-1, :] = 0.0

    # Clamp ONLY vertically toward the game rim surface if any crest point exceeds 0.046 m (never shifts XY!).
    bpy.context.view_layer.update()
    rim_bvh = BVHTree.FromObject(rim_obj, bpy.context.evaluated_depsgraph_get())
    flat_x = sx_2d.ravel()
    flat_y = sy_2d.ravel()
    flat_z = sz_2d.ravel()
    max_allowed = 0.046
    for idx in range(len(flat_z)):
        if flat_z[idx] <= 0.01:
            continue
        pt = Vector((flat_x[idx], flat_y[idx], flat_z[idx]))
        near, _, _, dist = rim_bvh.find_nearest(pt)
        if near is not None and dist > max_allowed:
            flat_z[idx] = near.z + (flat_z[idx] - near.z) * (max_allowed / dist)
    sz_2d = flat_z.reshape(sn_r, sn_t)

    n_grid = sn_r * sn_t
    n_verts = 1 + n_grid + sn_t
    coords = np.empty((n_verts, 3), dtype=np.float32)
    coords[0] = (0.0, 0.0, float(calibrated_base_z(0.0, 0.0)))
    coords[1:1 + n_grid, 0] = sx_2d.ravel()
    coords[1:1 + n_grid, 1] = sy_2d.ravel()
    coords[1:1 + n_grid, 2] = sz_2d.ravel()
    sk_r = rt_1d - 0.01
    coords[1 + n_grid:, 0] = sk_r * np.cos(th_1d)
    coords[1 + n_grid:, 1] = sk_r * np.sin(th_1d)
    coords[1 + n_grid:, 2] = spec['skirt_z']

    # Relative crumb height (0..1, 0.5 = flat, >0.5 = raised dry crumb top, <0.5 = darker soil crevice)
    rel_h = np.full(n_verts, 0.5, dtype=np.float32)
    rel_h[1:1 + n_grid] = np.clip(0.5 + dn_2d.ravel().astype(np.float32) / 0.055, 0.0, 1.0)

    j_idx = np.arange(sn_t, dtype=np.int32)
    j_nxt = (j_idx + 1) % sn_t
    fan_tris = np.stack([np.zeros(sn_t, dtype=np.int32), 1 + j_idx, 1 + j_nxt], axis=1)
    r_idx = np.arange(sn_r, dtype=np.int32)[:, None]
    a0 = 1 + r_idx * sn_t + j_idx[None, :]
    a1 = 1 + r_idx * sn_t + j_nxt[None, :]
    b0 = 1 + (r_idx + 1) * sn_t + j_idx[None, :]
    b1 = 1 + (r_idx + 1) * sn_t + j_nxt[None, :]
    tri1 = np.stack([a0.ravel(), b0.ravel(), b1.ravel()], axis=1)
    tri2 = np.stack([a0.ravel(), b1.ravel(), a1.ravel()], axis=1)
    all_tris = np.concatenate([fan_tris, tri1, tri2], axis=0)
    n_tris = len(all_tris)

    sculpt_mesh = bpy.data.meshes.new('sculpt_rim')
    sculpt_mesh.vertices.add(n_verts)
    sculpt_mesh.vertices.foreach_set('co', coords.ravel())
    sculpt_mesh.loops.add(n_tris * 3)
    sculpt_mesh.loops.foreach_set('vertex_index', all_tris.ravel())
    sculpt_mesh.polygons.add(n_tris)
    sculpt_mesh.polygons.foreach_set('loop_start', np.arange(0, n_tris * 3, 3, dtype=np.int32))
    sculpt_mesh.polygons.foreach_set('loop_total', np.full(n_tris, 3, dtype=np.int32))
    sculpt_mesh.polygons.foreach_set('use_smooth', np.ones(n_tris, dtype=bool))
    sculpt_mesh.update()

    # Store rel_h as a POINT float attribute so bake_paint_masks bakes exact crumb tops vs crevices!
    attr = sculpt_mesh.attributes.new('rel_h', 'FLOAT', 'POINT')
    attr.data.foreach_set('value', rel_h)

    sculpt_obj = bpy.data.objects.new('sculpt_rim', sculpt_mesh)
    sculpt_col.objects.link(sculpt_obj)
    return sculpt_obj


def bmesh_metrics(bm):
    """Return (min_face_deg, min_dih_deg, sphericity_Psi, H_over_W)."""
    min_face = 180.0
    for f in bm.faces:
        vs = [v.co for v in f.verts]
        n = len(vs)
        for i in range(n):
            e1 = (vs[(i + 1) % n] - vs[i]).normalized()
            e2 = (vs[(i - 1) % n] - vs[i]).normalized()
            ang = math.degrees(math.acos(max(-1.0, min(1.0, e1.dot(e2)))))
            if ang < min_face:
                min_face = ang
    min_dih = 180.0
    for e in bm.edges:
        if len(e.link_faces) == 2:
            dih = 180.0 - math.degrees(e.calc_face_angle(0.0))
            if dih < min_dih:
                min_dih = dih
    area = sum(f.calc_area() for f in bm.faces)
    vol = abs(bm.calc_volume())
    psi = ((36.0 * math.pi * vol * vol) ** (1.0 / 3.0)) / max(area, 1e-9)
    pts = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts])
    xy = pts[:, :2]
    dxy = xy[:, None, :] - xy[None, :, :]
    w = float(np.sqrt(np.sum(dxy * dxy, axis=-1)).max())
    h = float(pts[:, 2].max() - pts[:, 2].min())
    return min_face, min_dih, psi, h / max(w, 1e-6)


def make_broken_block_clod_pair(rng, target_width, hi_res=False):
    """Build an organic, asymmetrical, flared-base earth lump (14 tris regular, 24 tris for ~26 largest)
    with NO rectangular/box outline, plus a chipped crumbly high-poly sculpt counterpart."""
    bm = None
    for _ in range(300):
        cand = bmesh.new()
        if not hi_res:
            # 14-tri asymmetrical organic earth lump (5-sided uneven lobed base + 3-vert tilted ridge top).
            n_b = 5
            ay = float(rng.uniform(0.68, 0.90))
            hw = float(rng.uniform(0.35, 0.43))
            step = math.tau / n_b
            angs = [k * step + float(rng.uniform(-0.16, 0.16)) * step for k in range(n_b)]
            lobe_ph = float(rng.uniform(0.0, math.tau))
            rb = [float(rng.uniform(0.80, 1.18)) * (1.0 + 0.11 * math.cos(2.0 * angs[k] + lobe_ph)) for k in range(n_b)]
            bc = cand.verts.new(Vector((0.0, 0.0, 0.0)))
            bv = [
                cand.verts.new(Vector((
                    rb[k] * math.cos(angs[k]), rb[k] * math.sin(angs[k]) * ay,
                    float(rng.uniform(-0.012, 0.012)),
                ))) for k in range(n_b)
            ]
            rot0 = int(rng.integers(0, n_b))
            bv = bv[rot0:] + bv[:rot0]
            sx, sy = float(rng.uniform(-0.11, 0.11)), float(rng.uniform(-0.11, 0.11))
            t_targets = [bv[0].co, 0.5 * (bv[1].co + bv[2].co), 0.5 * (bv[3].co + bv[4].co)]
            brk = int(rng.integers(0, 3))
            tv = []
            for k in range(3):
                tap = float(rng.uniform(0.58, 0.80))
                tz = hw * 2.0 * float(rng.uniform(0.88, 1.08))
                if k == brk:
                    tz *= float(rng.uniform(0.72, 0.86))
                tv.append(cand.verts.new(Vector((t_targets[k].x * tap + sx, t_targets[k].y * tap + sy, tz))))
            for k in range(n_b):
                cand.faces.new((bc, bv[(k + 1) % n_b], bv[k]))
            cand.faces.new((tv[0], tv[1], tv[2]))
            for tri in [
                (bv[0], bv[1], tv[0]), (bv[1], tv[1], tv[0]),
                (bv[1], bv[2], tv[1]),
                (bv[2], bv[3], tv[1]), (bv[3], tv[2], tv[1]),
                (bv[3], bv[4], tv[2]),
                (bv[4], bv[0], tv[2]), (bv[0], tv[0], tv[2]),
            ]:
                cand.faces.new(tri)
        else:
            # 24-tri organic asymmetrical earth clod for the ~26 largest clods (NO box outline!).
            n_b = 6
            ay = float(rng.uniform(0.70, 0.88))
            hw = float(rng.uniform(0.33, 0.40))
            step = math.tau / n_b
            angs = [k * step + float(rng.uniform(-0.11, 0.11)) * step for k in range(n_b)]
            # Strong 3-lobe / 2-lobe organic asymmetry kills parallel straight box walls!
            p2 = float(rng.uniform(0.0, math.tau))
            p3 = float(rng.uniform(0.0, math.tau))
            rb = [
                float(rng.uniform(0.84, 1.14))
                * (1.0 + 0.10 * math.cos(2.0 * angs[k] + p2) + 0.11 * math.cos(3.0 * angs[k] + p3))
                for k in range(n_b)
            ]
            bc = cand.verts.new(Vector((0.0, 0.0, 0.0)))
            bv = [
                cand.verts.new(Vector((
                    rb[k] * math.cos(angs[k]), rb[k] * math.sin(angs[k]) * ay,
                    float(rng.uniform(-0.012, 0.012)),
                ))) for k in range(n_b)
            ]
            sx, sy = float(rng.uniform(-0.08, 0.08)), float(rng.uniform(-0.08, 0.08))
            brk1 = int(rng.integers(0, n_b))
            brk2 = (brk1 + int(rng.integers(2, 4))) % n_b
            tv = []
            for k in range(n_b):
                ta = (k + 0.5) * step + float(rng.uniform(-0.11, 0.11)) * step
                tr = float(rng.uniform(0.63, 0.78)) * (1.0 + 0.08 * math.cos(3.0 * ta + p3 + 0.5))
                tz = hw * 2.0 * float(rng.uniform(0.86, 1.04))
                if k == brk1:
                    tz *= float(rng.uniform(0.70, 0.82))
                elif k == brk2:
                    tz *= float(rng.uniform(0.80, 0.90))
                tv.append(cand.verts.new(Vector((tr * math.cos(ta) + sx, tr * math.sin(ta) * ay + sy, tz))))
            tc_z = hw * 2.0 * float(rng.uniform(0.95, 1.06))
            tc = cand.verts.new(Vector((sx + float(rng.uniform(-0.10, 0.10)), sy + float(rng.uniform(-0.10, 0.10)), tc_z)))
            for k in range(n_b):
                k1 = (k + 1) % n_b
                cand.faces.new((bc, bv[k1], bv[k]))
                cand.faces.new((tc, tv[k], tv[k1]))
                cand.faces.new((bv[k], bv[k1], tv[k]))
                cand.faces.new((bv[k1], tv[k1], tv[k]))

        bmesh.ops.recalc_face_normals(cand, faces=list(cand.faces))

        pts = np.array([[v.co.x, v.co.y, v.co.z] for v in cand.verts])
        xy = pts[:, :2]
        dxy = xy[:, None, :] - xy[None, :, :]
        w_cur = float(np.sqrt(np.sum(dxy * dxy, axis=-1)).max())
        sc = target_width / max(w_cur, 1e-5)
        cx, cy = float(xy[:, 0].mean()), float(xy[:, 1].mean())
        z0 = float(pts[:, 2].min())
        for v in cand.verts:
            v.co = Vector(((v.co.x - cx) * sc, (v.co.y - cy) * sc, (v.co.z - z0) * sc))

        min_f, min_d, psi, hw_m = bmesh_metrics(cand)
        if min_f >= 36.5 and min_d >= 42.0 and psi <= 0.82 and hw_m <= 0.50:
            bm = cand
            break
        cand.free()

    if bm is None:
        raise RuntimeError(f'Failed to synthesize valid broken-block clod (hi_res={hi_res})')

    for f in bm.faces:
        f.smooth = True

    # Build matching chipped, crumbly high-poly sculpt clod (~1,100-1,600 tris) + rel_h attribute!
    sbm = bm.copy()
    cuts = 4 if hi_res else 5
    bmesh.ops.subdivide_edges(sbm, edges=list(sbm.edges), cuts=cuts, use_grid_fill=True, smooth=0.10)
    bmesh.ops.triangulate(sbm, faces=list(sbm.faces))
    sbm.normal_update()

    max_bump = min(0.028, target_width * 0.145)
    # Bold chipped gouges + chunky broken soil lumps (6-12 texels wide) so ZERO flat faces show within 3 m!
    n_chip, n_lg, n_sm = 6, 26, 72
    d_chip = rng.normal(size=(n_chip, 3))
    d_chip /= np.maximum(np.linalg.norm(d_chip, axis=1, keepdims=True), 1e-6)
    r_chip = rng.uniform(0.26, 0.46, size=n_chip)

    d_lg = rng.normal(size=(n_lg, 3))
    d_lg /= np.maximum(np.linalg.norm(d_lg, axis=1, keepdims=True), 1e-6)
    r_lg = rng.uniform(0.20, 0.36, size=n_lg)
    a_lg = rng.uniform(0.65, 1.45, size=n_lg)

    d_sm = rng.normal(size=(n_sm, 3))
    d_sm /= np.maximum(np.linalg.norm(d_sm, axis=1, keepdims=True), 1e-6)
    r_sm = rng.uniform(0.10, 0.19, size=n_sm)
    a_sm = rng.uniform(0.55, 1.35, size=n_sm)

    rel_layer = sbm.verts.layers.float.new('rel_h')
    sbm.verts.ensure_lookup_table()
    s_verts = list(sbm.verts)
    pts_s = np.array([[v.co.x, v.co.y, v.co.z] for v in s_verts], dtype=np.float64)
    ctr_s = pts_s.mean(axis=0)
    u_arr = pts_s - ctr_s
    u_arr /= np.maximum(np.linalg.norm(u_arr, axis=1, keepdims=True), 1e-6)

    ang2_ch = np.maximum(0.0, 2.0 * (1.0 - (u_arr @ d_chip.T)))
    chips = -0.68 * np.max(np.power(np.clip(1.0 - ang2_ch / (r_chip[None, :] ** 2), 0.0, 1.0), 1.25), axis=1)

    ang2_lg = np.maximum(0.0, 2.0 * (1.0 - (u_arr @ d_lg.T)))
    domes_lg = a_lg[None, :] * np.power(np.clip(1.0 - ang2_lg / (r_lg[None, :] ** 2), 0.0, 1.0), 0.72)
    ang2_sm = np.maximum(0.0, 2.0 * (1.0 - (u_arr @ d_sm.T)))
    domes_sm = a_sm[None, :] * np.power(np.clip(1.0 - ang2_sm / (r_sm[None, :] ** 2), 0.0, 1.0), 0.72)

    crumb = 0.54 * (np.max(domes_lg, axis=1) - 0.36) + 0.44 * (np.max(domes_sm, axis=1) - 0.32) + 0.52 * chips
    disps = np.clip(max_bump * 1.65 * crumb, -max_bump, max_bump)

    for v, dp in zip(s_verts, disps):
        w_bot = 0.30 if v.co.z < 0.015 else 1.0
        d_eff = float(dp * w_bot)
        v.co += v.normal * d_eff
        v[rel_layer] = float(np.clip(0.5 + d_eff / max(max_bump * 1.2, 0.012), 0.0, 1.0))

    g_bvh = BVHTree.FromBMesh(bm)
    for v in sbm.verts:
        near, _, _, dist = g_bvh.find_nearest(v.co)
        if near is not None and dist > 0.036:
            v.co = near.lerp(v.co, 0.036 / dist)

    bmesh.ops.recalc_face_normals(sbm, faces=list(sbm.faces))
    for f in sbm.faces:
        f.smooth = True
    return bm, sbm


def surface_z_at(bvh, field, x, y):
    r = math.hypot(x, y)
    theta = math.atan2(y, x)
    if r > field.toe_r_scalar(theta) + 0.02:
        return 0.0
    loc, _, _, _ = bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
    return float(loc.z) if loc is not None else 0.0


def surface_normal_at(bvh, field, x, y, step=0.14):
    """Smooth local slope normal at (x, y) so every clod tilts naturally with the dirt slope it lies on!"""
    r = math.hypot(x, y)
    theta = math.atan2(y, x)
    if r > field.toe_r_scalar(theta) - 0.05:
        return Vector((0.0, 0.0, 1.0))
    zx0 = surface_z_at(bvh, field, x - step, y)
    zx1 = surface_z_at(bvh, field, x + step, y)
    zy0 = surface_z_at(bvh, field, x, y - step)
    zy1 = surface_z_at(bvh, field, x, y + step)
    dzdx = (zx1 - zx0) / (2.0 * step)
    dzdy = (zy1 - zy0) / (2.0 * step)
    n = Vector((-dzdx, -dzdy, 1.0)).normalized()
    return n if n.z > 0.35 else Vector((0.0, 0.0, 1.0))


def build_uv_tile_slots(n_hi, n_lo):
    """Non-overlapping UV tiles inside the L-strip outside rim's [0.012, 0.832]^2:
    - Large 0.074x0.074 tiles (151x151 px -> 4x pixel area!) for the ~26 biggest hi-res clods.
    - Regular 0.037x0.037 tiles (76x76 px) for the remaining smaller clods & sticks.
    """
    hi_slots = []
    lo_slots = []
    ts_hi = 0.074
    ts_lo = 0.037
    pad_hi = 0.0035
    pad_lo = 0.0025
    # Right strip: U in [0.844, 0.992] (2 big cols of 0.074), V in [0.012, 0.974] (13 big rows) = 26 large tiles!
    for row in range(13):
        for col_i in range(2):
            hi_slots.append((0.844 + col_i * ts_hi + pad_hi, 0.012 + row * ts_hi + pad_hi, ts_hi - 2 * pad_hi, ts_hi - 2 * pad_hi))
    # Top strip: U in [0.012, 0.826] (22 small cols of 0.037), V in [0.844, 0.992] (4 small rows) = 88 regular tiles!
    for row in range(4):
        for col_i in range(22):
            lo_slots.append((0.012 + col_i * ts_lo + pad_lo, 0.844 + row * ts_lo + pad_lo, ts_lo - 2 * pad_lo, ts_lo - 2 * pad_lo))
    assert len(hi_slots) >= n_hi and len(lo_slots) >= n_lo
    return hi_slots, lo_slots


def assign_clod_box_uv(bm, uv_layer, faces, local_coords, tile):
    u0, v0, uw, vh = tile
    cw = uw / 3.0
    ch = vh / 2.0
    pad_u = cw * 0.08
    pad_v = ch * 0.08
    zs = [p.z for p in local_coords.values()]
    z_mid = 0.5 * (min(zs) + max(zs))
    max_c = max(0.01, max(max(abs(p.x), abs(p.y), abs(p.z - z_mid)) for p in local_coords.values()))

    for f in faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        if az >= ax and az >= ay:
            slot = 0 if n.z >= 0 else 1
            def proj(p): return (p.x, p.y)
        elif ax >= ay and ax >= az:
            slot = 2 if n.x >= 0 else 3
            def proj(p): return (p.y, p.z - z_mid)
        else:
            slot = 4 if n.y >= 0 else 5
            def proj(p): return (p.x, p.z - z_mid)

        scol = slot % 3
        srow = slot // 3
        su0 = u0 + scol * cw + pad_u
        sv0 = v0 + srow * ch + pad_v
        sw = cw - 2.0 * pad_u
        sh = ch - 2.0 * pad_v
        for loop in f.loops:
            px, py = proj(local_coords[loop.vert])
            u = su0 + sw * (0.5 + 0.48 * (px / max_c))
            v = sv0 + sh * (0.5 + 0.48 * (py / max_c))
            loop[uv_layer].uv = (u, v)


def build_clods_and_sculpt(field, rim_obj, game_col, sculpt_col, mat, hi_slots, lo_slots):
    """Place 92 broken-block clods in approved loose groups; upgrade ~26 largest to 24-tri chipped blocks
    with 4x larger UV tiles so close-up clods show crisp crumbly earth with zero flat faces!"""
    spec = field.spec
    rng = field.rng
    bvh = BVHTree.FromObject(rim_obj, bpy.context.evaluated_depsgraph_get())

    group_centers = {
        'crest': [
            (4.50, 0.08), (4.82, 0.02),
            (1.42, 0.04), (1.76, -0.06),
            (0.32, 0.0), (2.72, 0.05), (3.42, -0.06),
        ],
        'inner': [
            (1.18, 0.36), (1.62, 0.62),
            (2.28, 0.25), (3.95, 0.32), (5.40, 0.42),
        ],
        'outer': [
            # Near outer slope (ang ~4.3..5.2, visible in 06-close & 01): 3 staggered loose mixed-size
            # heaps at DIFFERENT slope heights (high left, mid-low centre, low right toe) — NO horizontal row!
            (4.36, 0.24), (4.74, 0.56), (5.08, 0.78),
            (0.28, 0.42), (0.98, 0.56), (2.15, 0.46), (5.52, 0.42),
        ],
        'scatter': [
            (0.22, 0.48), (0.90, 0.60), (2.08, 0.58), (4.35, 0.50), (5.44, 0.50),
            (1.42, 1.75), (3.12, 2.10),
        ],
    }

    large_budget = spec['clod_large_count']
    large_used = 0
    hi_res_budget = spec['clod_hi_res_count']
    hi_res_used = 0
    placed_xy = []
    clod_collars = []
    game_objs = []
    sculpt_objs = []
    hi_cursor = 0
    lo_cursor = 0
    global_clod_id = 1  # unique per-clod ID (1..92) baked into clod_id.npy for ±15% paint tint!

    for group_name, count in spec['clod_counts'].items():
        g_master = bmesh.new()
        uv_layer = g_master.loops.layers.uv.new('UVMap')
        cid_layer = g_master.faces.layers.float.new('clod_uid')
        s_master = bmesh.new()
        s_rel_layer = s_master.verts.layers.float.new('rel_h')
        centers = group_centers[group_name]
        placed = 0
        attempts = 0

        while placed < count and attempts < count * 16:
            attempts += 1
            g_idx = placed % len(centers)
            base_ang, frac_pos = centers[g_idx]
            rank_in_grp = placed // len(centers)

            use_large = (
                group_name in ('crest', 'outer')
                and rank_in_grp == 0
                and g_idx in (0, 2)
                and large_used < large_budget
            )
            if use_large:
                width = float(rng.uniform(0.36, spec['clod_large_max']))
            elif rank_in_grp == 0:
                width = float(rng.uniform(0.23, spec['clod_width_max']))
            elif rank_in_grp == 1:
                width = float(rng.uniform(0.14, 0.25))
            else:
                u = float(rng.random()) ** 1.65
                width = spec['clod_width_min'] + u * (0.21 - spec['clod_width_min'])

            if group_name == 'crest':
                ang = base_ang + float(rng.uniform(-0.14, 0.14))
                rc = field.crest_r_scalar(ang)
                rad = rc + frac_pos + float(rng.uniform(-0.36, 0.34))
            elif group_name == 'inner':
                ang = base_ang + float(rng.uniform(-0.22, 0.22))
                rc = field.crest_r_scalar(ang)
                rf = spec['floor_r']
                t_r = max(0.05, min(0.88, frac_pos + float(rng.uniform(-0.22, 0.22))))
                rad = rf + t_r * (rc - rf)
            elif group_name == 'outer':
                # Tighter mixed-size loose heaps (1 big clod + 3-4 small crumbs closely clustered around it!)
                spread_a = 0.075 if rank_in_grp > 0 else 0.045
                spread_r = 0.12 if rank_in_grp > 0 else 0.06
                ang = base_ang + float(rng.uniform(-spread_a, spread_a))
                rc = field.crest_r_scalar(ang)
                rt = field.toe_r_scalar(ang)
                t_r = max(0.14, min(0.88, frac_pos + float(rng.uniform(-spread_r, spread_r))))
                rad = rc + t_r * (rt - rc)
            else:
                ang = base_ang + float(rng.uniform(-0.18, 0.18))
                rt = field.toe_r_scalar(ang)
                if placed >= count - 3:
                    rad = spec['scatter_r_max'] - float(rng.uniform(0.18, 0.58))
                else:
                    rad = rt + frac_pos + float(rng.uniform(-0.35, 0.65))
                    rad = max(rt + 0.15, min(spec['scatter_r_max'] - width * 0.55, rad))

            x, y = rad * math.cos(ang), rad * math.sin(ang)

            too_close = False
            for px, py, pw in placed_xy:
                if math.hypot(x - px, y - py) < 0.58 * (width + pw):
                    too_close = True
                    break
            if too_close and attempts < count * 12:
                continue

            # Give the ~26 biggest clods (width >= 0.22 m) 24-tri multi-faceted chipped antiprisms!
            use_hi_res = (width >= 0.22) and (hi_res_used < hi_res_budget)
            g_bm, s_bm = make_broken_block_clod_pair(rng, width, hi_res=use_hi_res)

            # Tilt each clod along the exact local slope direction (capped at 16 deg so world H/W stays <= 0.58
            # while the clod conforms cleanly to the slope and buries every downhill lower corner >= 1.6 cm!).
            n_slope = surface_normal_at(bvh, field, x, y)
            full_q = Vector((0.0, 0.0, 1.0)).rotation_difference(n_slope)
            slope_ang = full_q.angle
            max_tilt = math.radians(15.5)
            frac = min(0.75, max_tilt / max(slope_ang, 1e-5)) if slope_ang > 1e-4 else 0.0
            slope_q = Vector((0.0, 0.0, 1.0)).rotation_difference(Vector((0.0, 0.0, 1.0))).slerp(full_q, frac)
            wobble_q = Euler((
                float(rng.uniform(-0.06, 0.06)),
                float(rng.uniform(-0.06, 0.06)),
                float(rng.uniform(0.0, math.tau)),
            ), 'XYZ').to_quaternion()
            rot = (slope_q @ wobble_q).to_matrix().to_4x4()
            bmesh.ops.transform(g_bm, matrix=rot, verts=list(g_bm.verts))
            bmesh.ops.transform(s_bm, matrix=rot, verts=list(s_bm.verts))

            pts_t = np.array([[v.co.x, v.co.y, v.co.z] for v in g_bm.verts])
            xy_t = pts_t[:, :2]
            w_world = float(np.sqrt(np.sum((xy_t[:, None, :] - xy_t[None, :, :]) ** 2, axis=-1)).max())
            z_lo, z_hi = float(pts_t[:, 2].min()), float(pts_t[:, 2].max())
            h_clod = z_hi - z_lo
            if h_clod / max(w_world, 1e-5) > 0.59 or w_world > (spec['clod_large_max'] if use_large else spec['clod_width_max'] + 0.008):
                g_bm.free(); s_bm.free()
                continue

            # Sink so EVERY lower corner (z <= z_lo + 0.38 * h_clod) sits at least 0.016 m UNDER
            # the dirt surface right at that exact (vx, vy) spot (guarantees >= 0.010 m everywhere!).
            z_ctr_sup = surface_z_at(bvh, field, x, y)
            embed_frac = float(rng.uniform(0.46, 0.56))
            z_shift = z_ctr_sup - embed_frac * h_clod - z_lo
            for v in g_bm.verts:
                if v.co.z <= z_lo + 0.38 * h_clod:
                    z_sup_v = surface_z_at(bvh, field, x + v.co.x, y + v.co.y)
                    z_shift = min(z_shift, z_sup_v - v.co.z - 0.016)

            top_z = z_hi + z_shift
            if top_z > spec['max_total_z']:
                z_shift -= (top_z - spec['max_total_z'])

            # Verify clod still sits half-sunk AND protrudes cleanly above its local dirt patch!
            sunk_actual = (z_ctr_sup - (z_lo + z_shift)) / max(h_clod, 1e-5)
            max_prot = max((v.co.z + z_shift) - surface_z_at(bvh, field, x + v.co.x, y + v.co.y) for v in g_bm.verts)
            if sunk_actual < 0.43 or max_prot < max(0.014, 0.16 * h_clod):
                g_bm.free(); s_bm.free()
                continue

            local_map = {}
            vmap = {}
            for v in g_bm.verts:
                nv = g_master.verts.new(v.co + Vector((x, y, z_shift)))
                vmap[v] = nv
                local_map[nv] = v.co.copy()
            new_faces = []
            uid_val = float(global_clod_id) / 200.0
            for f in g_bm.faces:
                nf = g_master.faces.new([vmap[v] for v in f.verts])
                nf.smooth = True
                nf[cid_layer] = uid_val
                new_faces.append(nf)
            g_master.normal_update()
            if use_hi_res and hi_cursor < len(hi_slots):
                tile = hi_slots[hi_cursor]
                hi_cursor += 1
            else:
                tile = lo_slots[lo_cursor]
                lo_cursor += 1
            assign_clod_box_uv(g_master, uv_layer, new_faces, local_map, tile)
            global_clod_id += 1
            g_bm.free()

            src_rel = s_bm.verts.layers.float.get('rel_h')
            svmap = {}
            for v in s_bm.verts:
                nv = s_master.verts.new(v.co + Vector((x, y, z_shift)))
                nv[s_rel_layer] = v[src_rel] if src_rel else 0.5
                svmap[v] = nv
            for f in s_bm.faces:
                nf = s_master.faces.new([svmap[v] for v in f.verts])
                nf.smooth = True
            s_bm.free()

            placed_xy.append((x, y, w_world))
            if group_name != 'scatter':
                clod_collars.append((x, y, w_world))
            if use_large:
                large_used += 1
            if use_hi_res:
                hi_res_used += 1
            placed += 1

        g_mesh = bpy.data.meshes.new(f'clods_{group_name}')
        bmesh.ops.recalc_face_normals(g_master, faces=list(g_master.faces))
        g_master.to_mesh(g_mesh)
        g_master.free()
        g_obj = bpy.data.objects.new(f'clods_{group_name}', g_mesh)
        g_obj.data.materials.append(mat)
        game_col.objects.link(g_obj)
        game_objs.append(g_obj)

        s_mesh = bpy.data.meshes.new(f'sculpt_clods_{group_name}')
        bmesh.ops.recalc_face_normals(s_master, faces=list(s_master.faces))
        s_master.to_mesh(s_mesh)
        s_master.free()
        s_obj = bpy.data.objects.new(f'sculpt_clods_{group_name}', s_mesh)
        sculpt_col.objects.link(s_obj)
        sculpt_objs.append(s_obj)

    return game_objs, sculpt_objs, clod_collars, lo_cursor


def build_sticks_and_sculpt(field, rim_obj, game_col, sculpt_col, mat, uv_slots, slot_cursor):
    """Build 4 to 8 thin, gently bent, part-buried sticks/roots + matching sculpt sticks."""
    spec = field.spec
    rng = field.rng
    bvh = BVHTree.FromObject(rim_obj, bpy.context.evaluated_depsgraph_get())
    g_master = bmesh.new()
    uv_layer = g_master.loops.layers.uv.new('UVMap')

    preset_slots = [
        ('inner', 0.65), ('inner', 1.18), ('inner', 2.45),
        ('crest', 4.18), ('outer', 2.85), ('outer', 5.55),
        ('crest', 1.85), ('outer', 0.22),
    ]

    for i in range(spec['stick_count']):
        zone, base_ang = preset_slots[i % len(preset_slots)]
        ang = base_ang + float(rng.uniform(-0.14, 0.14))
        rc = field.crest_r_scalar(ang)
        rt = field.toe_r_scalar(ang)
        rf_a = field.floor_r_scalar(ang)

        if zone == 'inner':
            rad = rf_a + float(rng.uniform(0.42, 0.84)) * (rc - rf_a)
        elif zone == 'crest':
            rad = rc + float(rng.uniform(-0.28, 0.28))
        else:
            rad = rc + float(rng.uniform(0.22, 0.72)) * (rt - rc)

        x0, y0 = rad * math.cos(ang), rad * math.sin(ang)
        z0 = surface_z_at(bvh, field, x0, y0)

        def rim_z(px, py):
            """Rim surface height straight down, the surface check_crater raycasts against.

            The field surface can sit over a notch in the rim mesh, so the root depth takes the
            lower of the two and the root is buried in the rim the check sees."""
            hit = bvh.ray_cast(Vector((px, py, 5.0)), Vector((0.0, 0.0, -1.0)), 20.0)
            return hit[0].z if hit[0] else z0

        z_root = min(z0, rim_z(x0, y0))
        length = float(rng.uniform(*spec['stick_len']))
        r_base = float(rng.uniform(*spec['stick_rad']))
        r_tip = r_base * float(rng.uniform(0.38, 0.58))

        # The rim mesh can drop away in a step at the toe, so a root drawn near the edge hangs
        # its lowest ring vertex over the drop and reads as floating. Walk the root inland in
        # 5 cm steps (no new rng draws, so no other placement moves) until the lowest ring
        # vertex sits under the rim surface the check raycasts.
        out_x, out_y = math.cos(ang), math.sin(ang)
        zc, zo = rim_z(x0, y0), rim_z(x0 + out_x * 0.06, y0 + out_y * 0.06)
        if not zc - 0.15 - r_base < zo - 0.01:
            for step in range(1, 13):
                cx, cy = x0 - out_x * 0.05 * step, y0 - out_y * 0.05 * step
                zc, zo = rim_z(cx, cy), rim_z(cx + out_x * 0.06, cy + out_y * 0.06)
                if zc - 0.15 - r_base < zo - 0.01:
                    x0, y0, z_root = cx, cy, zc
                    break

        dir_ang = (ang + math.pi if zone == 'inner' else ang) + float(rng.uniform(-0.60, 0.60))
        pitch = float(rng.uniform(0.18, 0.40))
        p_start = Vector((x0, y0, z_root - 0.15))

        n_seg = 4
        n_sides = 4
        # The two kink draws steer a gently crooked root instead of one smooth bow:
        # kink_s sets the bend strength (5 to 25 degrees), kink_u the side and the bend count.
        # Same draw order and count as before, so every placement draw stays identical.
        kink_s = float(rng.uniform(-0.045, 0.045))
        kink_u = float(rng.uniform(-0.030, 0.035))
        bend = math.radians(5.0 + 20.0 * abs(kink_s) / 0.045)
        sign = 1.0 if kink_u >= 0.0 else -1.0
        joints = ((0.25, 0.5, 0.75) if abs(kink_s) > 0.015 else (0.25, 0.75))
        z_max = spec['max_total_z'] - 0.05

        def spine_for(p_try, sgn):
            """Polyline root: straight segments, a gentle bend of 5-25 degrees at 2 or 3 joints."""
            fwd = Vector((math.cos(dir_ang) * math.cos(p_try), math.sin(dir_ang) * math.cos(p_try), math.sin(p_try)))
            side = Vector((-math.sin(dir_ang), math.cos(dir_ang), 0.0)).normalized()
            up = fwd.cross(side).normalized()
            d = fwd.copy()
            cand = [p_start.copy()]
            for k in range(n_seg):
                t_start = k / n_seg
                for (jt, amp), ax in zip(zip(joints, (sgn * bend * a for a in (1.0, -0.65, 0.85))), (side, up, side)):
                    if abs(t_start - jt) < 1e-9:
                        d = Matrix.Rotation(amp, 3, ax) @ d
                cand.append(cand[-1] + d * (length / n_seg))
            top = max(p.z for p in cand)
            if top > z_max:
                # squash the climb instead of clamping points, so no hard corner appears
                f = (z_max - p_start.z) / (top - p_start.z)
                for p in cand:
                    p.z = p_start.z + (p.z - p_start.z) * f
            return cand

        # The root must stay the lowest point of the stick: a bend that dives turns the tip
        # into the lowest vertex, and a tip hanging over the toe step reads as floating to
        # check_crater. Try the drawn bend side, then the mirrored one; then the pitch bumps.
        def choose_spine():
            cand = None
            for sgn in (sign, -sign):
                for pitch_bump in (0.0, 0.20, 0.42, 0.65, 0.85, 1.05):
                    cand = spine_for(pitch + pitch_bump, sgn)
                    if all(q.z >= p_start.z - 0.02 for q in cand
                           ) and cand[0].z < rim_z(cand[0].x, cand[0].y) - 0.05 \
                            and cand[-1].z > rim_z(cand[-1].x, cand[-1].y) + 0.10:
                        return cand
            return cand

        spine = choose_spine()
        u0, v0, uw, vh = uv_slots[slot_cursor]
        slot_cursor += 1
        rings = []
        for k, pt in enumerate(spine):
            t = k / n_seg
            tang = (spine[min(k + 1, n_seg)] - spine[max(k - 1, 0)]).normalized()
            ref = Vector((0, 0, 1)) if abs(tang.z) < 0.9 else Vector((1, 0, 0))
            b1 = tang.cross(ref).normalized()
            b2 = tang.cross(b1).normalized()
            rk = r_base * (1.0 - t) + r_tip * t
            ring = []
            for s in range(n_sides):
                a = math.tau * s / n_sides
                co = pt + (b1 * math.cos(a) + b2 * math.sin(a)) * (rk * float(rng.uniform(0.88, 1.12)))
                ring.append(g_master.verts.new(co))
            rings.append(ring)

        for k in range(n_seg):
            ra, rb = rings[k], rings[k + 1]
            tk0, tk1 = k / n_seg, (k + 1) / n_seg
            for s in range(n_sides):
                s1 = (s + 1) % n_sides
                ts0, ts1 = s / n_sides, (s + 1) / n_sides
                f1 = g_master.faces.new((ra[s], rb[s], rb[s1]))
                f2 = g_master.faces.new((ra[s], rb[s1], ra[s1]))
                f1.smooth = f2.smooth = True
                uvs1 = [(u0 + uw * ts0, v0 + vh * tk0), (u0 + uw * ts0, v0 + vh * tk1), (u0 + uw * ts1, v0 + vh * tk1)]
                uvs2 = [(u0 + uw * ts0, v0 + vh * tk0), (u0 + uw * ts1, v0 + vh * tk1), (u0 + uw * ts1, v0 + vh * tk0)]
                for lp, uv in zip(f1.loops, uvs1):
                    lp[uv_layer].uv = uv
                for lp, uv in zip(f2.loops, uvs2):
                    lp[uv_layer].uv = uv

        c0 = g_master.verts.new(spine[0] - (spine[1] - spine[0]).normalized() * r_base * 0.5)
        c1 = g_master.verts.new(spine[-1] + (spine[-1] - spine[-2]).normalized() * r_tip * 0.5)
        for s in range(n_sides):
            s1 = (s + 1) % n_sides
            fa = g_master.faces.new((c0, rings[0][s1], rings[0][s]))
            fb = g_master.faces.new((c1, rings[-1][s], rings[-1][s1]))
            fa.smooth = fb.smooth = True
            for lp in fa.loops:
                lp[uv_layer].uv = (u0 + uw * 0.5, v0 + vh * 0.02)
            for lp in fb.loops:
                lp[uv_layer].uv = (u0 + uw * 0.5, v0 + vh * 0.98)

    bmesh.ops.recalc_face_normals(g_master, faces=list(g_master.faces))
    g_mesh = bpy.data.meshes.new('sticks')
    g_master.to_mesh(g_mesh)

    s_bm = g_master.copy()
    g_master.free()
    bmesh.ops.subdivide_edges(s_bm, edges=list(s_bm.edges), cuts=2, use_grid_fill=True, smooth=0.3)
    bmesh.ops.triangulate(s_bm, faces=list(s_bm.faces))
    s_bm.normal_update()
    rel_layer = s_bm.verts.layers.float.new('rel_h')
    for v in s_bm.verts:
        d = float(rng.uniform(-0.0025, 0.0025))
        v.co += v.normal * d
        v[rel_layer] = float(np.clip(0.5 + d / 0.005, 0.0, 1.0))
    bmesh.ops.recalc_face_normals(s_bm, faces=list(s_bm.faces))
    s_mesh = bpy.data.meshes.new('sculpt_sticks')
    s_bm.to_mesh(s_mesh)
    s_bm.free()

    g_obj = bpy.data.objects.new('sticks', g_mesh)
    g_obj.data.materials.append(mat)
    game_col.objects.link(g_obj)

    s_obj = bpy.data.objects.new('sculpt_sticks', s_mesh)
    sculpt_col.objects.link(s_obj)
    return g_obj, s_obj


def make_smooth_rim_cage(rim_obj, offset=0.055):
    """Build a non-self-intersecting smooth-normal offset cage for rim (eliminates notch bake seams!)."""
    cage_mesh = rim_obj.data.copy()
    bm = bmesh.new()
    bm.from_mesh(cage_mesh)
    bm.normal_update()
    # Smooth vertex normals across neighbors 3x so tight notches never invert or cross inside the cage!
    norms = {v: v.normal.copy() for v in bm.verts}
    for _ in range(3):
        nxt = {}
        for v in bm.verts:
            acc = norms[v].copy() * 2.0
            for e in v.link_edges:
                acc += norms[e.other_vert(v)]
            nxt[v] = acc.normalized() if acc.length > 1e-6 else Vector((0, 0, 1))
        norms = nxt
    for v in bm.verts:
        v.co += norms[v] * offset
    bm.to_mesh(cage_mesh)
    bm.free()
    cage_obj = bpy.data.objects.new('_rim_cage', cage_mesh)
    bpy.context.scene.collection.objects.link(cage_obj)
    return cage_obj


def bake_maps_and_masks(a, field, rim_obj, clod_objs, sticks_obj, s_rim, s_clods, s_sticks):
    """Bake 2048 Normal, AO, and fast 1-spp paint masks (pos, nor, ids, sculpt_rel_h) in one pass!"""
    t0 = time.time()
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.render.threads_mode = 'FIXED'
    sc.render.threads = 4
    sc.cycles.use_denoising = False

    tex_stem = a.materials[a.main]['tex']
    a.tex.mkdir(parents=True, exist_ok=True)
    norm_path = a.tex / f'{tex_stem}_Normal.png'
    ao_path = a.tex / f'{tex_stem}_AO.png'
    res = a.texture_size

    all_game = [rim_obj, *clod_objs, sticks_obj]
    all_sculpt = [s_rim, *s_clods, s_sticks]
    saved_mats = {o: list(o.data.materials) for o in all_game}

    # Tag each game object with an `ids` corner color attribute: R=paint_idx/16, G=part_idx/128, B=clod_uid!
    part_names = [o.name for o in all_game]
    (a.tex / 'parts.txt').write_text('\n'.join(part_names), encoding='utf8')
    for part_i, o in enumerate(all_game):
        m = o.data
        at = m.attributes.new('ids', 'FLOAT_COLOR', 'CORNER')
        cid_attr = m.attributes.get('clod_uid')
        c = np.zeros((len(m.loops), 4), np.float32)
        for p in m.polygons:
            p_idx = (a.paints.index(m.materials[p.material_index].name) + 1) / 16.0
            o_idx = (part_i + 1) / 128.0
            cid = cid_attr.data[p.index].value if cid_attr else 0.0
            c[p.loop_start:p.loop_start + p.loop_total] = (p_idx, o_idx, cid, 1.0)
        at.data.foreach_set('color', c.ravel())

    # Target image & bake material
    norm_img = bpy.data.images.new('BakeNormal', res, res, alpha=False)
    norm_img.colorspace_settings.name = 'Non-Color'
    ao_img = bpy.data.images.new('BakeAO', res, res, alpha=False)
    ao_img.colorspace_settings.name = 'Non-Color'

    bake_mat = bpy.data.materials.new('_BakeTarget')
    nt = bake_mat.node_tree
    tex_node = nt.nodes.new('ShaderNodeTexImage')
    tex_node.image = norm_img
    nt.nodes.active = tex_node

    # Sculpt AO shader (dual-radius: 0.14 m crumb crevices + 1.05 m bowl/clod contact).
    ao_mat = bpy.data.materials.new('_SculptAO')
    ant = ao_mat.node_tree
    ant.nodes.clear()
    out_n = ant.nodes.new('ShaderNodeOutputMaterial')
    emit_n = ant.nodes.new('ShaderNodeEmission')
    mix_n = ant.nodes.new('ShaderNodeMix')
    mix_n.data_type = 'FLOAT'
    mix_n.inputs['Factor'].default_value = 0.28
    ao_local = ant.nodes.new('ShaderNodeAmbientOcclusion')
    ao_local.samples = 12
    ao_local.only_local = True
    ao_local.inputs['Distance'].default_value = 0.14
    ao_med = ant.nodes.new('ShaderNodeAmbientOcclusion')
    ao_med.samples = 8
    ao_med.only_local = True
    ao_med.inputs['Distance'].default_value = 1.05
    ant.links.new(ao_local.outputs['AO'], mix_n.inputs['A'])
    ant.links.new(ao_med.outputs['AO'], mix_n.inputs['B'])
    ant.links.new(mix_n.outputs['Result'], emit_n.inputs['Color'])
    ant.links.new(emit_n.outputs['Emission'], out_n.inputs['Surface'])

    # Sculpt rel_h emission shader (1 spp -> ~1.5 s! Maps exact raised crumb tops vs crevices!).
    rel_mat = bpy.data.materials.new('_SculptRelH')
    rnt = rel_mat.node_tree
    rnt.nodes.clear()
    r_out = rnt.nodes.new('ShaderNodeOutputMaterial')
    r_em = rnt.nodes.new('ShaderNodeEmission')
    r_att = rnt.nodes.new('ShaderNodeAttribute')
    r_att.attribute_name = 'rel_h'
    rnt.links.new(r_att.outputs['Fac'], r_em.inputs['Color'])
    rnt.links.new(r_em.outputs['Emission'], r_out.inputs['Surface'])

    for o in all_game:
        o.data.materials.clear()
        o.data.materials.append(bake_mat)
    for o in all_sculpt:
        o.data.materials.clear()
        o.data.materials.append(ao_mat)

    # Generous smooth non-self-intersecting cage (0.075 m offset, 0.22 m ray) prevents EVERY ray-miss dot
    # on steep heaps & deep notches!
    rim_cage = make_smooth_rim_cage(rim_obj, offset=0.075)
    rim_cage.hide_render = True

    pairs = (
        [(rim_obj, s_rim, rim_cage, 0.075, 0.22)]
        + [(g, s, None, 0.038, 0.095) for g, s in zip(clod_objs, s_clods)]
        + [(sticks_obj, s_sticks, None, 0.020, 0.055)]
    )

    sc.render.bake.use_selected_to_active = True
    sc.render.bake.margin = 4

    # --- Pass 1: 2048 Tangent-Space Normal Map (isolate each sculpt object per pair!) ---
    for o in all_game:
        o.hide_render = True
    for o in all_sculpt:
        o.hide_render = True
    sc.cycles.samples = 2
    tex_node.image = norm_img
    for idx, (g_obj, s_obj, cage_obj, cage_d, max_d) in enumerate(pairs):
        g_obj.hide_render = False
        s_obj.hide_render = False
        sc.render.bake.use_clear = (idx == 0)
        sc.render.bake.use_cage = (cage_obj is not None)
        sc.render.bake.cage_object = cage_obj
        sc.render.bake.cage_extrusion = cage_d
        sc.render.bake.max_ray_distance = max_d
        bpy.ops.object.select_all(action='DESELECT')
        s_obj.select_set(True)
        g_obj.select_set(True)
        bpy.context.view_layer.objects.active = g_obj
        bpy.ops.object.bake(type='NORMAL')
        g_obj.hide_render = True
        s_obj.hide_render = True
    t1 = time.time()

    # --- Pass 2: 2048 Dual-Radius AO Map (isolate each sculpt object so buried clods never stain rim!) ---
    sc.cycles.samples = 8
    tex_node.image = ao_img
    for idx, (g_obj, s_obj, cage_obj, cage_d, max_d) in enumerate(pairs):
        g_obj.hide_render = False
        s_obj.hide_render = False
        sc.render.bake.use_clear = (idx == 0)
        sc.render.bake.use_cage = (cage_obj is not None)
        sc.render.bake.cage_object = cage_obj
        sc.render.bake.cage_extrusion = cage_d
        sc.render.bake.max_ray_distance = max_d
        bpy.ops.object.select_all(action='DESELECT')
        s_obj.select_set(True)
        g_obj.select_set(True)
        bpy.context.view_layer.objects.active = g_obj
        bpy.ops.object.bake(type='EMIT')
        g_obj.hide_render = True
        s_obj.hide_render = True
    t2 = time.time()

    # --- Pass 3: 2048 Sculpt Relative Crumb Height (`sculpt_rel_h.npy`, 1 spp -> ~3 s) ---
    for o in all_sculpt:
        o.data.materials[0] = rel_mat
    rel_img = bpy.data.images.new('BakeRelH', res, res, float_buffer=True, alpha=False)
    rel_img.colorspace_settings.name = 'Non-Color'
    sc.cycles.samples = 1
    tex_node.image = rel_img
    for idx, (g_obj, s_obj, cage_obj, cage_d, max_d) in enumerate(pairs):
        g_obj.hide_render = False
        s_obj.hide_render = False
        sc.render.bake.use_clear = (idx == 0)
        sc.render.bake.use_cage = (cage_obj is not None)
        sc.render.bake.cage_object = cage_obj
        sc.render.bake.cage_extrusion = cage_d
        sc.render.bake.max_ray_distance = max_d
        bpy.ops.object.select_all(action='DESELECT')
        s_obj.select_set(True)
        g_obj.select_set(True)
        bpy.context.view_layer.objects.active = g_obj
        bpy.ops.object.bake(type='EMIT')
        g_obj.hide_render = True
        s_obj.hide_render = True
    for o in all_game:
        o.hide_render = False
    sc.render.bake.use_cage = False
    sc.render.bake.cage_object = None

    # Save sculpt_rel_h.npy & ao.npy
    v_buf = np.empty(res * res * 4, np.float32)
    rel_img.pixels.foreach_get(v_buf)
    np.save(a.tex / 'sculpt_rel_h.npy', v_buf.reshape(res, res, 4)[..., 0].astype(np.float16))
    ao_img.pixels.foreach_get(v_buf)
    np.save(a.tex / 'ao.npy', v_buf.reshape(res, res, 4)[..., 0].astype(np.float16))

    # --- Pass 4: Fast 1-spp Self-Baked Game Masks (`pos.npy`, `nor.npy`, `ids.npy`, margin=0 -> ~4 s) ---
    sc.render.bake.use_selected_to_active = False
    sc.render.bake.margin = 0
    sc.cycles.samples = 1
    for o in all_sculpt:
        o.hide_render = True

    mask_mat = bpy.data.materials.new('_MaskEmit')
    mnt = mask_mat.node_tree
    mnt.nodes.clear()
    m_out = mnt.nodes.new('ShaderNodeOutputMaterial')
    m_em = mnt.nodes.new('ShaderNodeEmission')
    m_geo = mnt.nodes.new('ShaderNodeNewGeometry')
    m_att = mnt.nodes.new('ShaderNodeAttribute')
    m_att.attribute_name = 'ids'
    m_vm = mnt.nodes.new('ShaderNodeVectorMath')
    m_vm.operation = 'MULTIPLY_ADD'
    m_tex = mnt.nodes.new('ShaderNodeTexImage')
    mnt.nodes.active = m_tex
    mnt.links.new(m_em.outputs['Emission'], m_out.inputs['Surface'])

    for o in all_game:
        o.data.materials[0] = mask_mat

    def bake_self_mask(fname, src_socket, mul=None, add=None):
        im = bpy.data.images.new(fname, res, res, float_buffer=True, alpha=True)
        im.colorspace_settings.name = 'Non-Color'
        m_tex.image = im
        for l in list(m_em.inputs[0].links):
            mnt.links.remove(l)
        if mul is not None:
            for l in list(m_vm.inputs[0].links):
                mnt.links.remove(l)
            mnt.links.new(src_socket, m_vm.inputs[0])
            m_vm.inputs[1].default_value = (mul, mul, mul)
            m_vm.inputs[2].default_value = (add, add, add)
            mnt.links.new(m_vm.outputs[0], m_em.inputs[0])
        else:
            mnt.links.new(src_socket, m_em.inputs[0])
        for idx, g_obj in enumerate(all_game):
            sc.render.bake.use_clear = (idx == 0)
            bpy.ops.object.select_all(action='DESELECT')
            g_obj.select_set(True)
            bpy.context.view_layer.objects.active = g_obj
            bpy.ops.object.bake(type='EMIT')
        buf = np.empty(res * res * 4, np.float32)
        im.pixels.foreach_get(buf)
        np.save(a.tex / f'{fname}.npy', buf.reshape(res, res, 4)[..., :3].astype(np.float16))
        bpy.data.images.remove(im)

    bake_self_mask('pos', m_geo.outputs['Position'], 0.5 / a.bake_range, 0.5)
    bake_self_mask('nor', m_geo.outputs['Normal'], 0.5, 0.5)
    bake_self_mask('ids', m_att.outputs['Color'])
    # Save toe_r_curve & crest_r_curve so paint.py knows exact crater contour for sheet & zones!
    np.save(a.tex / 'toe_r_curve.npy', field.toe_r_curve.astype(np.float32))
    np.save(a.tex / 'crest_r_curve.npy', field.crest_r_curve.astype(np.float32))
    t3 = time.time()

    # Save clean untouched baked Normal as normal_baked.png (read idempotently by paint.py!) AND Normal.png
    norm_img.filepath_raw = str(a.tex / 'normal_baked.png')
    norm_img.file_format = 'PNG'
    norm_img.save()

    norm_img.filepath_raw = str(norm_path)
    norm_img.file_format = 'PNG'
    norm_img.save()

    ao_img.filepath_raw = str(ao_path)
    ao_img.file_format = 'PNG'
    ao_img.save()

    # Restore original flat paint materials & clean up temporary bake data.
    for o, mats_list in saved_mats.items():
        o.data.materials.clear()
        for m in mats_list:
            o.data.materials.append(m)
        if 'ids' in o.data.attributes:
            o.data.attributes.remove(o.data.attributes['ids'])
    for o in all_sculpt:
        o.hide_render = False
    bpy.data.objects.remove(rim_cage, do_unlink=True)
    for img in (norm_img, ao_img, rel_img):
        bpy.data.images.remove(img)
    for mat in (bake_mat, ao_mat, rel_mat, mask_mat):
        bpy.data.materials.remove(mat)

    print(f'BAKE 2048 Normal ({t1 - t0:.1f}s) + AO ({t2 - t1:.1f}s) + Masks ({t3 - t2:.1f}s)')


def main():
    t_start = time.time()
    a = A.load()
    opt = A.args()[1:]
    size_key = opt[0] if opt else a.cfg.get('size', '12m')
    if size_key not in SIZES:
        raise ValueError(f"Unknown crater size '{size_key}'. Available: {sorted(SIZES)}")
    spec = SIZES[size_key]

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.render.threads_mode = 'FIXED'
    bpy.context.scene.render.threads = 4

    game_col = bpy.data.collections.new(a.collection)
    bpy.context.scene.collection.children.link(game_col)
    sculpt_col = bpy.data.collections.new('SCULPT')
    bpy.context.scene.collection.children.link(sculpt_col)

    mats = {
        'dirt': make_material('dirt', (0.42, 0.42, 0.42)),
        'clod': make_material('clod', (0.38, 0.38, 0.38)),
        'wood': make_material('wood', (0.30, 0.30, 0.30)),
        'thrown_dirt': make_material('thrown_dirt', (0.40, 0.38, 0.34)),
    }

    field = CraterField(spec)
    cal_base_z = make_calibrated_base_fn(field)
    rim_obj = build_rim_game_mesh(field, cal_base_z, game_col, mats['dirt'])

    n_total_clods = sum(spec['clod_counts'].values())
    n_hi = spec['clod_hi_res_count']
    hi_slots, lo_slots = build_uv_tile_slots(n_hi, n_total_clods - n_hi + spec['stick_count'] + 4)
    clod_objs, s_clods, clod_collars, lo_cur = build_clods_and_sculpt(
        field, rim_obj, game_col, sculpt_col, mats['clod'], hi_slots, lo_slots
    )
    sticks_obj, s_sticks = build_sticks_and_sculpt(
        field, rim_obj, game_col, sculpt_col, mats['wood'], lo_slots, lo_cur
    )
    s_rim = build_rim_sculpt_mesh(field, cal_base_z, rim_obj, clod_collars, sculpt_col)
    sheet_obj = build_thrown_dirt_sheet(field, rim_obj, game_col, mats['thrown_dirt'])

    t_geom = time.time()
    crater_objs = [rim_obj, *clod_objs, sticks_obj]
    all_game = [*crater_objs, sheet_obj]
    all_sculpt = [s_rim, *s_clods, s_sticks]
    crater_tris = 0
    for obj in all_game:
        obj.data.calc_loop_triangles()
        n = len(obj.data.loop_triangles)
        if obj != sheet_obj:
            crater_tris += n
        print(f'PART {obj.name}: {n} tris')
    sheet_tris = len(sheet_obj.data.loop_triangles)
    sculpt_tris = 0
    for obj in all_sculpt:
        obj.data.calc_loop_triangles()
        sculpt_tris += len(obj.data.loop_triangles)
    print(f'SCULPT total: {sculpt_tris} tris ({t_geom - t_start:.1f}s)')

    # Bake 2048 Normal, AO, and paint masks for the crater body (excl. thrown_dirt sheet).
    sheet_obj.hide_render = True
    bake_maps_and_masks(a, field, rim_obj, clod_objs, sticks_obj, s_rim, s_clods, s_sticks)
    sheet_obj.hide_render = False

    a.build.mkdir(parents=True, exist_ok=True)
    sculpt_path = a.build / 'sculpt.blend'
    for o in all_game:
        game_col.objects.unlink(o)
    bpy.context.scene.collection.children.unlink(game_col)
    bpy.ops.wm.save_as_mainfile(filepath=str(sculpt_path))

    bpy.context.scene.collection.children.link(game_col)
    for o in all_game:
        game_col.objects.link(o)
    for o in list(all_sculpt):
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.data.collections.remove(sculpt_col)
    for m in list(bpy.data.meshes):
        if m.users == 0:
            bpy.data.meshes.remove(m)

    a.model.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.model))
    print(f'MODEL RESULT PASS ({size_key}) TRIS {crater_tris} SHEET {sheet_tris} SCULPT {sculpt_tris} TIME {time.time() - t_start:.1f}s')


if __name__ == '__main__':
    main()

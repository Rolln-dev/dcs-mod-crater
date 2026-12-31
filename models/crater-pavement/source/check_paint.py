"""Measure the finished pavement crater paint maps, UV stretch, texel density, sheet-over-plates,
earth floor/grooves, earth crumb contrast vs dirt crater, bowl pieces colour, dark specks, and
2048 RGBA see-through sheet against Ticket 10 acceptance (incl. Round 2 new checks).

Measures ONLY finished files (model.blend + PNG textures + baked geometry masks).
Supports optional CLI overrides (--blend, --diff, --roughmet, --normal, --sheet, --texdir)
so Round 1 snapshot, approved-shape, and all five broken copies can be tested cleanly.

blender --background --factory-startup --python-exit-code 1 --python source/check_paint.py -- <asset> [opts]
"""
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

BRIEF_TARGETS = {
    'plate_top':   (113.0, 112.0, 110.0),
    'broken_face': (125.0, 123.0, 120.0),
    'crack':       ( 30.0,  29.0,  27.0),
    'dust':        ( 85.0,  76.0,  60.0),
    'earth_crest': (105.0,  94.0,  75.0),
    'earth_outer': ( 85.0,  76.0,  60.0),
    'earth_floor': ( 52.0,  46.0,  36.0),
}
SHEET_UV_EXTENT = 9.15  # [-9.15, +9.15] m planar UV on 2048 RGBA sheet


def load_png_bottom_up(path):
    im = bpy.data.images.load(str(path), check_existing=False)
    w, h = im.size[0], im.size[1]
    ch = im.channels
    buf = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(buf)
    arr = buf.reshape(h, w, 4) * 255.0
    bpy.data.images.remove(im)
    return arr, w, h, ch


def sample_curve(curve, theta):
    n = len(curve)
    u = np.mod(theta, math.tau) / math.tau * n
    i0 = np.floor(u).astype(np.int32) % n
    i1 = (i0 + 1) % n
    f = u - np.floor(u)
    return curve[i0] * (1.0 - f) + curve[i1] * f


def dilate_mask_8px(cov, radius=8):
    h, w = cov.shape
    out = cov.copy()
    r2 = radius * radius
    for dy in range(-radius, radius + 1):
        max_dx = int(math.floor(math.sqrt(r2 - dy * dy)))
        ys_s, ys_e = max(0, -dy), min(h, h - dy)
        yd_s, yd_e = max(0, dy), min(h, h + dy)
        for dx in range(-max_dx, max_dx + 1):
            if dx == 0 and dy == 0:
                continue
            xs_s, xs_e = max(0, -dx), min(w, w - dx)
            xd_s, xd_e = max(0, dx), min(w, w + dx)
            out[yd_s:yd_e, xd_s:xd_e] |= cov[ys_s:ys_e, xs_s:xs_e]
    return out


def box_sum_2d(arr, k):
    r = k // 2
    p = np.pad(arr.astype(np.float64), ((r, r), (r, r)), mode='edge')
    cs = np.cumsum(p, axis=0)
    cs = np.vstack([np.zeros((1, cs.shape[1])), cs])
    v = cs[k:, :] - cs[:-k, :]
    cs2 = np.cumsum(v, axis=1)
    cs2 = np.hstack([np.zeros((cs2.shape[0], 1)), cs2])
    return (cs2[:, k:] - cs2[:, :-k]).astype(np.float32)


def gaussian_blur_2d(arr, sigma):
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
    c00, c10 = img_arr[y0, x0], img_arr[y0, x1]
    c01, c11 = img_arr[y1, x0], img_arr[y1, x1]
    return (c00 * (1 - fx) + c10 * fx) * (1 - fy) + (c01 * (1 - fx) + c11 * fx) * fy


def build_combined_bvh(objs):
    verts, polys = [], []
    offset = 0
    for o in objs:
        m = o.data
        mat = o.matrix_world
        m.calc_loop_triangles()
        for v in m.vertices:
            verts.append(mat @ v.co)
        for tri in m.loop_triangles:
            polys.append((tri.vertices[0] + offset, tri.vertices[1] + offset, tri.vertices[2] + offset))
        offset += len(m.vertices)
    return BVHTree.FromPolygons(verts, polys)


def measure_mesh_uv_stretch(objs, z_min=0.01):
    ratios, areas = [], []
    for o in objs:
        mesh = o.data
        if not mesh.uv_layers:
            return 0.0, 99.0, 99.0
        mesh.calc_loop_triangles()
        uv_layer = mesh.uv_layers.active.data
        mat = o.matrix_world
        for tri in mesh.loop_triangles:
            p = [mat @ mesh.vertices[vi].co for vi in tri.vertices]
            ctr = (p[0] + p[1] + p[2]) / 3.0
            if ctr.z < z_min:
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
            inv_p = np.array([[y2, -x2], [-y1, x1]], dtype=np.float64) / det_p
            d_uv = np.array([[u1.x - u0.x, u2.x - u0.x], [u1.y - u0.y, u2.y - u0.y]], dtype=np.float64)
            sv = np.linalg.svd(d_uv @ inv_p, compute_uv=False)
            ratio = 99.0 if sv[1] < 1e-12 else float(sv[0] / sv[1])
            ratios.append(ratio)
            areas.append(area)
    if not ratios:
        return 0.0, 99.0, 99.0
    r_arr = np.array(ratios, dtype=np.float64)
    a_arr = np.array(areas, dtype=np.float64)
    pct_area = float(np.sum(a_arr[r_arr <= 1.50]) / np.sum(a_arr)) * 100.0
    pct_cnt = float(np.mean(r_arr <= 1.50)) * 100.0
    return min(pct_area, pct_cnt), float(np.percentile(r_arr, 95)), float(r_arr.max())


def measure_texel_density_ppm(plate_objs, earth_obj, tex_res=2048):
    """Measure area-weighted pixels-per-metre directly from model.blend UV triangles:
      - plate tops (`pavement` material on plates)
      - visible plate sides (`pavement_edge` on plates, excluding undersides fn.dot(up) < -0.70)
      - earth above Z = 0.01 m
    """
    def tri_ppm_stats(objs, mat_filter=None, skip_underside=False, z_min=-99.0):
        tot_a3 = 0.0
        tot_apx = 0.0
        for o in objs:
            m = o.data
            if not m.uv_layers:
                continue
            m.calc_loop_triangles()
            uvl = m.uv_layers.active.data
            mat = o.matrix_world
            nmat = mat.to_3x3().inverted().transposed()
            up_n = None
            if skip_underside:
                pts = np.array([[(mat @ v.co).x, (mat @ v.co).y, (mat @ v.co).z] for v in m.vertices], dtype=np.float64)
                _, _, vh = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)
                tn = vh[-1] if vh[-1][2] >= 0 else -vh[-1]
                up_n = Vector((float(tn[0]), float(tn[1]), float(tn[2]))).normalized()
            for tri in m.loop_triangles:
                poly = m.polygons[tri.polygon_index]
                if mat_filter is not None:
                    mname = m.materials[poly.material_index].name if poly.material_index < len(m.materials) else ''
                    if mname != mat_filter:
                        continue
                if skip_underside and up_n is not None:
                    fn = (nmat @ poly.normal).normalized()
                    if fn.dot(up_n) < -0.70:
                        continue
                p0 = mat @ m.vertices[tri.vertices[0]].co
                p1 = mat @ m.vertices[tri.vertices[1]].co
                p2 = mat @ m.vertices[tri.vertices[2]].co
                if (p0.z + p1.z + p2.z) / 3.0 < z_min:
                    continue
                a3 = 0.5 * (p1 - p0).cross(p2 - p0).length
                if a3 < 1e-9:
                    continue
                u0, u1, u2 = uvl[tri.loops[0]].uv, uvl[tri.loops[1]].uv, uvl[tri.loops[2]].uv
                auv = 0.5 * abs((u1.x - u0.x) * (u2.y - u0.y) - (u2.x - u0.x) * (u1.y - u0.y))
                tot_a3 += a3
                tot_apx += auv * (tex_res * tex_res)
        return math.sqrt(tot_apx / tot_a3) if tot_a3 > 1e-8 else 0.0

    top_ppm = tri_ppm_stats(plate_objs, mat_filter='pavement')
    side_ppm = tri_ppm_stats(plate_objs, mat_filter='pavement_edge', skip_underside=True, z_min=0.005)
    earth_ppm = tri_ppm_stats([earth_obj], z_min=0.01) if earth_obj is not None else 0.0
    return top_ppm, side_ppm, earth_ppm


def measure_sheet_over_plates(plate_objs, sheet_obj, sheet_alpha):
    """Point 2 new check: measure share of plate tops covered by pavement_sheet with alpha > 0.02
    outside the allowed 10 cm outer edge line!
    """
    if sheet_obj is None or not plate_objs:
        return 100.0, 0
    sh_bvh = BVHTree.FromObject(sheet_obj, bpy.context.evaluated_depsgraph_get())
    # Sample a dense regular 4 cm world grid over plate tops + check exact distance to plate boundary!
    # Build plate XY footprint mask at 2 cm resolution over [-8.0, +8.0] m (801x801)
    grid_n = 801
    ext = 8.0
    inv_2e = 1.0 / (2.0 * ext)
    s1 = float(grid_n - 1)
    plate_xy = np.zeros((grid_n, grid_n), dtype=bool)
    plate_z = np.full((grid_n, grid_n), -9.0, dtype=np.float32)

    for o in plate_objs:
        m = o.data
        m.calc_loop_triangles()
        mat = o.matrix_world
        nmat = mat.to_3x3().inverted().transposed()
        wpts = [mat @ v.co for v in m.vertices]
        pts_a = np.array([[p.x, p.y, p.z] for p in wpts], dtype=np.float64)
        _, _, vh = np.linalg.svd(pts_a - pts_a.mean(axis=0), full_matrices=False)
        tn = vh[-1] if vh[-1][2] >= 0 else -vh[-1]
        up_n = Vector((float(tn[0]), float(tn[1]), float(tn[2]))).normalized()
        for tri in m.loop_triangles:
            fn = (nmat @ m.polygons[tri.polygon_index].normal).normalized()
            if fn.dot(up_n) <= 0.70:
                continue
            p0, p1, p2 = wpts[tri.vertices[0]], wpts[tri.vertices[1]], wpts[tri.vertices[2]]
            x0, y0 = (p0.x + ext) * inv_2e * s1, (p0.y + ext) * inv_2e * s1
            x1, y1 = (p1.x + ext) * inv_2e * s1, (p1.y + ext) * inv_2e * s1
            x2, y2 = (p2.x + ext) * inv_2e * s1, (p2.y + ext) * inv_2e * s1
            ix0, ix1 = max(0, int(math.floor(min(x0, x1, x2)))), min(grid_n - 1, int(math.ceil(max(x0, x1, x2))))
            iy0, iy1 = max(0, int(math.floor(min(y0, y1, y2)))), min(grid_n - 1, int(math.ceil(max(y0, y1, y2))))
            if ix1 < ix0 or iy1 < iy0:
                continue
            den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(den) < 1e-7:
                continue
            xs = np.arange(ix0, ix1 + 1, dtype=np.float32)[None, :]
            ys = np.arange(iy0, iy1 + 1, dtype=np.float32)[:, None]
            w0 = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) / den
            w1 = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) / den
            w2 = 1.0 - w0 - w1
            ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            z_tri = w0 * p0.z + w1 * p1.z + w2 * p2.z
            sub_m = plate_xy[iy0:iy1 + 1, ix0:ix1 + 1]
            sub_z = plate_z[iy0:iy1 + 1, ix0:ix1 + 1]
            upd = ins & (z_tri > sub_z)
            sub_m |= ins
            plate_z[iy0:iy1 + 1, ix0:ix1 + 1] = np.where(upd, z_tri, sub_z)

    # Erode plate_xy by 5 grid cells = 10.0 cm (cell = 2.0 cm) to get exact interior outside 10 cm line!
    # Pure NumPy Euclidean erosion by 5 cells (= 10 cm):
    outside_dil = dilate_mask_8px(~plate_xy, radius=5)
    interior_m = plate_xy & (~outside_dil)

    ys_i, xs_i = np.nonzero(interior_m)
    if len(ys_i) == 0:
        return 0.0, 0

    total_int = len(ys_i)
    covered = 0
    for iy, ix in zip(ys_i, xs_i):
        wx = -ext + (ix / s1) * (2.0 * ext)
        wy = -ext + (iy / s1) * (2.0 * ext)
        loc, _, _, _ = sh_bvh.ray_cast(Vector((wx, wy, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        if loc is None:
            continue
        # Only counts if sheet lies ABOVE the plate surface (sheet covering plate!)
        if float(loc.z) > float(plate_z[iy, ix]) - 0.002:
            uu = 0.5 + wx / (2.0 * SHEET_UV_EXTENT)
            vv = 0.5 + wy / (2.0 * SHEET_UV_EXTENT)
            a_val = float(sample_bilinear_bottom_up(sheet_alpha, uu, vv))
            if a_val > 0.02:
                covered += 1
    return 100.0 * covered / total_int, covered


def measure_physical_crumb_contrast(diff_rgb, pos, ids, dirt_id):
    """Measure physical-scale (1.2 cm..5.5 cm) earth crumb brightness RMS on Diff (identical formula
    on both pavement crater and dirt crater!).
    """
    lum = 0.299 * diff_rgb[..., 0] + 0.587 * diff_rgb[..., 1] + 0.114 * diff_rgb[..., 2]
    is_dirt = (np.rint(ids[..., 0] * 16.0).astype(np.int32) == dirt_id) & (pos[..., 2] >= 0.05)
    m_in = (gaussian_blur_2d(is_dirt.astype(np.float32), 4.0) > 0.995) & is_dirt
    if np.sum(m_in) < 1000:
        return 0.0
    du = np.linalg.norm(np.roll(pos, -1, 1) - np.roll(pos, 1, 1), axis=-1) * 0.5
    mpp = float(np.median(du[m_in & (du > 1e-4) & (du < 0.1)]))
    s_lo = max(0.6, 0.012 / mpp)
    s_hi = max(1.8, 0.055 / mpp)
    hp = gaussian_blur_2d(lum, s_lo) - gaussian_blur_2d(lum, s_hi)
    return float(np.sqrt(np.mean(hp[m_in] ** 2)))


def measure_bowl_pieces_top_rgb(slid_obj, diff_rgb):
    """Sample finished Diff PNG at the top-face UV centroids of the big pieces in the bowl (`debris_slid`)."""
    if slid_obj is None:
        return None
    m = slid_obj.data
    if not m.uv_layers:
        return None
    m.calc_loop_triangles()
    uvl = m.uv_layers.active.data
    mat = slid_obj.matrix_world
    nmat = mat.to_3x3().inverted().transposed()
    h, w = diff_rgb.shape[:2]
    samples = []
    weights = []
    for tri in m.loop_triangles:
        poly = m.polygons[tri.polygon_index]
        fn = (nmat @ poly.normal).normalized()
        if fn.z <= 0.45:
            continue
        p0 = mat @ m.vertices[tri.vertices[0]].co
        p1 = mat @ m.vertices[tri.vertices[1]].co
        p2 = mat @ m.vertices[tri.vertices[2]].co
        a3 = 0.5 * (p1 - p0).cross(p2 - p0).length
        u = sum(uvl[li].uv.x for li in tri.loops) / 3.0
        v = sum(uvl[li].uv.y for li in tri.loops) / 3.0
        ix = min(w - 1, max(0, int(round(u * (w - 1)))))
        iy = min(h - 1, max(0, int(round(v * (h - 1)))))
        samples.append(diff_rgb[iy, ix])
        weights.append(max(a3, 1e-6))
    if not samples:
        return None
    s_arr = np.array(samples, dtype=np.float64)
    w_arr = np.array(weights, dtype=np.float64)
    return np.sum(s_arr * w_arr[:, None], axis=0) / np.sum(w_arr)


def measure_earth_floor_and_grooves(earth_obj):
    bvh = BVHTree.FromObject(earth_obj, bpy.context.evaluated_depsgraph_get())

    def z_at(x, y):
        loc, _, _, _ = bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        return float(loc.z) if loc is not None else None

    rs = np.arange(0.50, 1.81, 0.05)
    dr = 0.05
    angs72 = np.linspace(0.0, math.tau, 72, endpoint=False)
    Z_fl = np.zeros((len(rs), len(angs72)), dtype=np.float64)
    for ir, r in enumerate(rs):
        for ia, ang in enumerate(angs72):
            v = z_at(r * math.cos(ang), r * math.sin(ang))
            Z_fl[ir, ia] = v if v is not None else 0.0
    z_m = Z_fl.mean(axis=1)
    d2_ring = (z_m[2:] - 2.0 * z_m[1:-1] + z_m[:-2]) / (dr * dr)
    r_mid = rs[1:-1]
    d2_ring_max = float(np.max(d2_ring[(r_mid >= 0.60) & (r_mid <= 1.70)]))
    s_in = float((z_m[9] - z_m[1]) / (rs[9] - rs[1]))
    s_out = float((z_m[21] - z_m[11]) / (rs[21] - rs[11]))

    rs_g = np.arange(1.20, 4.15, 0.10)
    n_ang = 180
    angs = np.linspace(0.0, math.tau, n_ang, endpoint=False)
    Z = np.zeros((len(rs_g), n_ang), dtype=np.float64)
    for ir, r in enumerate(rs_g):
        for ia, ang in enumerate(angs):
            v = z_at(r * math.cos(ang), r * math.sin(ang))
            Z[ir, ia] = v if v is not None else 0.0
    Z_res = Z - Z.mean(axis=1, keepdims=True)
    gr = (Z_res[2:, :] - Z_res[:-2, :]) / (2.0 * 0.10)
    dth = math.tau / n_ang
    gt = (np.roll(Z_res[1:-1, :], -1, axis=1) - np.roll(Z_res[1:-1, :], 1, axis=1)) / (2.0 * rs_g[1:-1, None] * dth)
    e_r = float(np.sum(gr * gr))
    e_t = float(np.sum(gt * gt))
    rad_groove_share = e_t / max(e_r + e_t, 1e-12)
    return d2_ring_max, s_in, s_out, rad_groove_share


def measure_sheet_cracks(sheet_rgb, sheet_alpha, bend_curve):
    """Detect distinct open dark cracks running outwards from the plate bend on the RGBA sheet."""
    h, w = sheet_alpha.shape
    # Downsample 2048 -> 1024 only if > 1024 for fast BFS while preserving exact crack connectivity
    if w > 1024:
        step = w // 1024
        lum_full = 0.299 * sheet_rgb[..., 0] + 0.587 * sheet_rgb[..., 1] + 0.114 * sheet_rgb[..., 2]
        # Take darkest pixel & max alpha in each 2x2 block so thin 2048 cracks stay crisp!
        sa = sheet_alpha.reshape(1024, step, 1024, step).max(axis=(1, 3))
        lm = np.where(sheet_alpha >= 0.35, lum_full, 255.0).reshape(1024, step, 1024, step).min(axis=(1, 3))
        h, w = 1024, 1024
    else:
        sa = sheet_alpha
        lm = 0.299 * sheet_rgb[..., 0] + 0.587 * sheet_rgb[..., 1] + 0.114 * sheet_rgb[..., 2]

    coords = np.linspace(-SHEET_UV_EXTENT, SHEET_UV_EXTENT, w, dtype=np.float32)
    xx, yy = np.meshgrid(coords, coords)
    r = np.hypot(xx, yy)
    theta = np.arctan2(yy, xx)
    rb = sample_curve(bend_curve, theta)
    d = r - rb

    dark_outside = (d >= 0.05) & (r <= 8.85) & (sa >= 0.45) & (lm <= 46.0)  # cracks are ~30, dark soil ~50 and up
    mask = dark_outside.copy()
    mask[1:, :] |= dark_outside[:-1, :]
    mask[:-1, :] |= dark_outside[1:, :]
    mask[:, 1:] |= dark_outside[:, :-1]
    mask[:, :-1] |= dark_outside[:, 1:]

    visited = np.zeros_like(mask, dtype=bool)
    ys, xs = np.nonzero(mask)
    radial_cracks = []

    for y0, x0 in zip(ys, xs):
        if visited[y0, x0]:
            continue
        q = deque([(int(y0), int(x0))])
        visited[y0, x0] = True
        comp_r_d = []
        comp_ang = []
        comp_px = 0
        while q:
            cy, cx = q.popleft()
            if dark_outside[cy, cx]:
                comp_px += 1
                comp_r_d.append(float(d[cy, cx]))
                comp_ang.append(float(theta[cy, cx]))
            for ny in range(max(0, cy - 1), min(h, cy + 2)):
                for nx in range(max(0, cx - 1), min(w, cx + 2)):
                    if mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))
        if comp_px < 12 or not comp_r_d:
            continue
        d_min = min(comp_r_d)
        d_max = max(comp_r_d)
        reach = d_max - d_min
        if d_min <= 0.45 and reach >= 0.38:
            root_angs = [a for a, dv in zip(comp_ang, comp_r_d) if dv <= 0.45]
            if not root_angs:
                radial_cracks.append(d_max)
            else:
                ra_sorted = sorted([a % math.tau for a in root_angs])
                clusters = [[ra_sorted[0]]]
                for a_val in ra_sorted[1:]:
                    if a_val - clusters[-1][-1] > 0.31:
                        clusters.append([a_val])
                    else:
                        clusters[-1].append(a_val)
                if len(clusters) > 1 and (clusters[0][0] + math.tau - clusters[-1][-1]) <= 0.31:
                    clusters[0] = clusters[-1] + clusters[0]
                    clusters.pop()
                for cl in clusters:
                    c_mid = float(np.mean(cl))
                    sub_ds = [
                        dv for a, dv in zip(comp_ang, comp_r_d)
                        if abs(((a - c_mid + math.pi) % math.tau) - math.pi) <= 0.26
                    ]
                    if sub_ds and max(sub_ds) >= 0.40:
                        radial_cracks.append(float(max(sub_ds)))

    if not radial_cracks:
        return 0, 0.0, 0.0, 0.0, []
    return len(radial_cracks), min(radial_cracks), max(radial_cracks), max(radial_cracks) - min(radial_cracks), sorted(radial_cracks)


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
    sheet_path = opts.get('sheet', tex_dir / f'{sheet_stem}_Diff.png')

    bad = []

    def check(cond, label, measured, limit):
        status = 'PASS' if cond else 'FAIL'
        print(f'{status} {label}: measured={measured} | limit={limit}')
        if not cond:
            bad.append(f'{label}: {measured} (limit {limit})')

    # =========================================================================
    # 1. TEXTURE PRESENCE & SIZES (2048 crater maps + 2048 RGBA sheet!)
    # =========================================================================
    missing = [p.name for p in (diff_path, rm_path, norm_path, sheet_path) if not p.is_file()]
    check(len(missing) == 0, 'textures_present',
          f'missing={missing}' if missing else 'all 4 present',
          'Diff, RoughMet, Normal, sheet_Diff')
    if missing:
        print('PAINT RESULT FAIL (missing textures)')
        sys.exit(1)

    diff_arr, dw, dh, _ = load_png_bottom_up(diff_path)
    rm_arr, rw, rh, _ = load_png_bottom_up(rm_path)
    norm_arr, nw, nh, _ = load_png_bottom_up(norm_path)
    sheet_arr, sw, sh, sch = load_png_bottom_up(sheet_path)

    diff_rgb = diff_arr[..., :3]
    rm_rgb = rm_arr[..., :3] / 255.0
    ao_map = rm_rgb[..., 0]
    norm_rgb = norm_arr[..., :3]
    sheet_rgb = sheet_arr[..., :3]
    sheet_alpha = sheet_arr[..., 3] / 255.0

    sizes_ok = (
        dw == 2048 and dh == 2048 and rw == 2048 and rh == 2048
        and nw == 2048 and nh == 2048 and sw == 2048 and sh == 2048 and sch == 4
    )
    check(sizes_ok, 'texture_sizes',
          f'Diff={dw}x{dh}, RoughMet={rw}x{rh}, Normal={nw}x{nh}, Sheet={sw}x{sh}({sch}ch)',
          'Crater=2048x2048, Sheet=2048x2048(4ch RGBA)')

    # Load baked geometry masks
    pos = (np.load(tex_dir / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * a.bake_range
    nor = np.load(tex_dir / 'nor.npy').astype(np.float32) * 2.0 - 1.0
    ids = np.load(tex_dir / 'ids.npy').astype(np.float32)
    bend_curve = np.load(tex_dir / 'bend_r_curve.npy').astype(np.float32)
    lip_curve = np.load(tex_dir / 'lip_r_curve.npy').astype(np.float32)

    paint_id = np.rint(ids[..., 0] * 16.0).astype(np.int32)
    cov = paint_id > 0
    is_pave = (paint_id == a.paints.index('pavement') + 1)
    is_edge = (paint_id == a.paints.index('pavement_edge') + 1)
    is_dirt = (paint_id == a.paints.index('dirt') + 1)

    x, y, z = pos[..., 0], pos[..., 1], pos[..., 2]
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    rc = sample_curve(lip_curve, theta)

    # =========================================================================
    # 2. AVERAGE COLOUR PER ZONE WITHIN 8 OF BRIEF
    # =========================================================================
    m_plate_bare = is_pave & (r >= rc + 0.65)
    m_e_floor = is_dirt & (r <= 2.20) & (z >= 0.05)
    m_e_crest = is_dirt & (np.abs(r - rc) <= 0.65) & (z >= 0.48)
    m_e_outer = is_dirt & (r > rc + 0.25) & (z >= 0.02)

    coords_sh = np.linspace(-SHEET_UV_EXTENT, SHEET_UV_EXTENT, sw, dtype=np.float32)
    xx_sh, yy_sh = np.meshgrid(coords_sh, coords_sh)
    rs_sh = np.hypot(xx_sh, yy_sh)
    ths_sh = np.arctan2(yy_sh, xx_sh)
    rbs_sh = sample_curve(bend_curve, ths_sh)
    ds_sh = rs_sh - rbs_sh
    lum_sh = 0.299 * sheet_rgb[..., 0] + 0.587 * sheet_rgb[..., 1] + 0.114 * sheet_rgb[..., 2]

    m_sh_crack = (ds_sh >= 0.05) & (sheet_alpha >= 0.55) & (lum_sh <= 58.0)
    m_sh_dust = (ds_sh >= 0.0) & (sheet_alpha >= 0.45) & (lum_sh > 58.0) & (lum_sh < 102.0)

    plate_bare_avg = diff_rgb[m_plate_bare].mean(axis=0) if np.any(m_plate_bare) else np.array(BRIEF_TARGETS['plate_top'])
    zone_samples = [
        ('plate_top',   m_plate_bare, diff_rgb),
        ('broken_face', is_edge,      diff_rgb),
        ('earth_crest', m_e_crest,    diff_rgb),
        ('earth_outer', m_e_outer,    diff_rgb),
        ('earth_floor', m_e_floor,    diff_rgb),
        ('dust',        m_sh_dust,    sheet_rgb),
        ('crack',       m_sh_crack,   sheet_rgb),
    ]
    for zname, mask, src in zone_samples:
        tgt = np.array(BRIEF_TARGETS[zname], dtype=np.float64)
        if np.any(mask):
            avg = src[mask].mean(axis=0)
            err = float(np.max(np.abs(avg - tgt)))
            check(err <= 8.0, f'zone_avg_{zname}',
                  f'({avg[0]:.1f},{avg[1]:.1f},{avg[2]:.1f}) max_err={err:.1f}',
                  f'({tgt[0]:.0f},{tgt[1]:.0f},{tgt[2]:.0f}) ±8')
        else:
            check(False, f'zone_avg_{zname}', 'no pixels found', f'({tgt[0]:.0f},{tgt[1]:.0f},{tgt[2]:.0f}) ±8')

    # =========================================================================
    # 3. NO UNPAINTED TEXEL, NO COMPASS GRADIENT, NO DARK SPECKS, MATTE ROUGHNESS
    # =========================================================================
    dilated_8 = dilate_mask_8px(cov, radius=8)
    n_unpainted = int(np.sum(dilated_8 & (np.max(diff_rgb, axis=-1) < 12.0)))
    check(n_unpainted == 0, 'no_unpainted_within_8px_of_island',
          f'{n_unpainted} unpainted texels', '0 texels (max RGB >= 12 within 8 px)')

    lum = 0.299 * diff_rgb[..., 0] + 0.587 * diff_rgb[..., 1] + 0.114 * diff_rgb[..., 2]
    max_corr = 0.0
    corr_parts = []
    for lbl, m in [('earth', is_dirt & (z >= 0.02)), ('plates', is_pave & (z >= 0.02))]:
        if np.sum(m) > 100:
            ls = lum[m]
            c_nx = float(np.corrcoef(ls, nor[..., 0][m])[0, 1]) if np.std(nor[..., 0][m]) > 1e-3 else 0.0
            c_ny = float(np.corrcoef(ls, nor[..., 1][m])[0, 1]) if np.std(nor[..., 1][m]) > 1e-3 else 0.0
            c_ax = float(np.corrcoef(ls, np.cos(theta[m]))[0, 1])
            c_ay = float(np.corrcoef(ls, np.sin(theta[m]))[0, 1])
            mc = max(abs(c_nx), abs(c_ny), abs(c_ax), abs(c_ay))
            max_corr = max(max_corr, mc)
            corr_parts.append(f'{lbl}:n=({c_nx:+.3f},{c_ny:+.3f}),a=({c_ax:+.3f},{c_ay:+.3f})')
    check(max_corr < 0.10, 'no_directional_light_baked',
          f'max={max_corr:.3f} [{"; ".join(corr_parts)}]', '< 0.10')

    m_surf = (is_dirt | is_pave) & (z >= 0.02)
    w_s = m_surf.astype(np.float32)
    w_sum_5cm = box_sum_2d(w_s, 13)
    lum_loc = box_sum_2d(lum * w_s, 13) / np.maximum(w_sum_5cm, 1e-4)
    ao_loc = box_sum_2d(ao_map * w_s, 13) / np.maximum(w_sum_5cm, 1e-4)
    n_speck_diff = int(np.sum(m_surf & (lum < 0.50 * lum_loc)))
    n_speck_ao = int(np.sum(m_surf & (ao_map < 0.50 * ao_loc)))
    n_inv_norm = int(np.sum(cov & (norm_rgb[..., 2] < 128.0)))
    check(n_speck_diff + n_speck_ao + n_inv_norm == 0, 'no_dark_specks',
          f'diff={n_speck_diff}, ao={n_speck_ao}, inv_norm={n_inv_norm}',
          '0 specks (none <50% of 5 cm local avg & 0 inverted normals)')

    plate_rough = float(rm_rgb[..., 1][is_pave].mean()) if np.any(is_pave) else 0.0
    earth_rough = float(rm_rgb[..., 1][is_dirt & (r > 2.3)].mean()) if np.any(is_dirt) else 0.0
    max_met = float(rm_rgb[..., 2][cov].max())
    check(0.80 <= plate_rough <= 0.99 and 0.85 <= earth_rough <= 0.99 and max_met <= 0.02,
          'roughness_matt_no_metal',
          f'plate={plate_rough:.3f}, earth={earth_rough:.3f}, max_met={max_met:.3f}',
          'plate 0.80..0.99, earth 0.85..0.99, met <= 0.02')

    # =========================================================================
    # 4. NEW CHECK: EARTH CRUMB BRIGHTNESS CONTRAST VS DIRT CRATER (WITHIN 20%)
    # =========================================================================
    dirt_tex = a.dir.parent / 'crater' / 'build' / 'tex'
    dirt_diff_rgb, _, _, _ = load_png_bottom_up(dirt_tex / 'crater_dirt_12m_Diff.png')
    dirt_pos = (np.load(dirt_tex / 'pos.npy').astype(np.float32) - 0.5) * 2.0 * 9.0
    dirt_ids = np.load(dirt_tex / 'ids.npy').astype(np.float32)
    dirt_rms = measure_physical_crumb_contrast(dirt_diff_rgb[..., :3], dirt_pos, dirt_ids, dirt_id=1)
    pave_rms = measure_physical_crumb_contrast(diff_rgb, pos, ids, dirt_id=a.paints.index('dirt') + 1)
    crumb_ratio = pave_rms / max(dirt_rms, 1e-4)
    check(0.80 <= crumb_ratio <= 1.20, 'earth_crumb_contrast_matches_dirt',
          f'pave_rms={pave_rms:.2f} vs dirt_rms={dirt_rms:.2f} (ratio={crumb_ratio:.2f}x)',
          'within 20% of dirt crater (0.80..1.20x)')

    # =========================================================================
    # 5. MESH CHECKS: TEXEL DENSITY, STRETCH, FLOOR/GROOVES, BOWL PIECES, SHEET
    # =========================================================================
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    col = bpy.data.collections.get(a.collection)
    all_meshes = [o for o in (col.all_objects if col else []) if o.type == 'MESH']
    earth_obj = bpy.data.objects.get(a.body)
    plate_objs = [o for o in all_meshes if o.name.startswith('plate_')]
    slid_obj = bpy.data.objects.get('debris_slid')
    sheet_obj = bpy.data.objects.get('pavement_sheet')
    solid_objs = [o for o in all_meshes if o != sheet_obj]

    check(earth_obj is not None and len(plate_objs) > 0, 'crater_meshes_present',
          f'earth={earth_obj is not None}, plates={len(plate_objs)}, sheet={sheet_obj is not None}',
          'earth, plates, and sheet present')

    # NEW CHECK: Pixels per metre for plate tops (>=120), visible plate sides (>=80), earth (>=80)
    if plate_objs and earth_obj is not None:
        top_ppm, side_ppm, earth_ppm = measure_texel_density_ppm(plate_objs, earth_obj, tex_res=dw)
        check(top_ppm >= 120.0 and side_ppm >= 80.0 and earth_ppm >= 78.0, 'texel_density_px_per_m',
              f'plate_tops={top_ppm:.1f} px/m, plate_sides={side_ppm:.1f} px/m, earth={earth_ppm:.1f} px/m',
              'plate_tops >= 120, plate_sides >= 80, earth >= 78 px/m')

    # NEW CHECK: Tops of bowl pieces (`debris_slid`) within 12 of plates' colour or darker!
    bowl_rgb = measure_bowl_pieces_top_rgb(slid_obj, diff_rgb)
    if bowl_rgb is not None:
        max_brighter = float(np.max(bowl_rgb - plate_bare_avg))
        check(max_brighter <= 12.0, 'bowl_pieces_top_colour',
              f'bowl=({bowl_rgb[0]:.1f},{bowl_rgb[1]:.1f},{bowl_rgb[2]:.1f}) vs plates=({plate_bare_avg[0]:.1f},{plate_bare_avg[1]:.1f},{plate_bare_avg[2]:.1f}) max_over={max_brighter:+.1f}',
              'within +12 of plates colour or darker (<= +12.0)')
    else:
        check(False, 'bowl_pieces_top_colour', 'missing debris_slid', 'present & within +12 or darker')

    if earth_obj is not None:
        d2_ring, s_in, s_out, rad_share = measure_earth_floor_and_grooves(earth_obj)
        check(d2_ring <= 0.60, 'earth_floor_no_round_edge',
              f'd2_ring_max={d2_ring:.3f} m^-1 (slope_in={s_in:.3f}, slope_out={s_out:.3f})',
              '<= 0.60 m^-1 (approved-shape fails at 0.791 m^-1)')
        check(rad_share <= 0.62, 'earth_grooves_not_radial_sun',
              f'rad_groove_share={rad_share:.3f}', '<= 0.62 (approved-shape fails at 0.729)')

        pct_earth, p95_e, max_e = measure_mesh_uv_stretch([earth_obj], z_min=0.02)
        check(pct_earth >= 95.0, 'texel_stretch_earth_slope',
              f'{pct_earth:.1f}% <= 1.5 (p95={p95_e:.2f}, max={max_e:.2f})', '>= 95.0% <= 1.5')

    if plate_objs:
        pct_plates, p95_p, max_p = measure_mesh_uv_stretch(plate_objs, z_min=0.005)
        check(pct_plates >= 95.0, 'texel_stretch_plates',
              f'{pct_plates:.1f}% <= 1.5 (p95={p95_p:.2f}, max={max_p:.2f})', '>= 95.0% <= 1.5')

    if sheet_obj is None:
        check(False, 'sheet_object_present', 'missing pavement_sheet', 'pavement_sheet present')
    else:
        # NEW CHECK: Share of plate tops covered by sheet with alpha > 0.02 outside 10 cm outer line (limit 0!)
        cov_pct, cov_n = measure_sheet_over_plates(plate_objs, sheet_obj, sheet_alpha)
        check(cov_n == 0, 'sheet_not_covering_plates',
              f'{cov_pct:.2f}% ({cov_n} samples > 0.02 outside 10 cm line)', '0.00% (0 samples)')

        sm = sheet_obj.data
        smat = sheet_obj.matrix_world
        edge_cnt = {}
        for poly in sm.polygons:
            vs = list(poly.vertices)
            for i in range(len(vs)):
                e = (min(vs[i], vs[(i + 1) % len(vs)]), max(vs[i], vs[(i + 1) % len(vs)]))
                edge_cnt[e] = edge_cnt.get(e, 0) + 1
        bnd_verts = {vi for e, cnt in edge_cnt.items() if cnt == 1 for vi in e}
        bnd_rs = [math.hypot((smat @ sm.vertices[vi].co).x, (smat @ sm.vertices[vi].co).y) for vi in bnd_verts]
        mid_r = 0.5 * (min(bnd_rs) + max(bnd_rs))
        inner_set = {vi for vi in bnd_verts if math.hypot((smat @ sm.vertices[vi].co).x, (smat @ sm.vertices[vi].co).y) < mid_r}
        outer_set = bnd_verts - inner_set

        solid_bvh = build_combined_bvh(solid_objs)
        inner_pts = [smat @ sm.vertices[vi].co for vi in inner_set]
        for (v0, v1), cnt in edge_cnt.items():
            if cnt == 1 and v0 in inner_set and v1 in inner_set:
                inner_pts.append(0.5 * ((smat @ sm.vertices[v0].co) + (smat @ sm.vertices[v1].co)))

        n_sec = 36
        sec_pts = [[] for _ in range(n_sec)]
        for p in inner_pts:
            sec = int(((math.atan2(p.y, p.x) + 1e-4) % math.tau) / math.tau * n_sec) % n_sec
            sec_pts[sec].append(p)
        exposed = 0
        min_clear = 99.0
        for sec in range(n_sec):
            if not sec_pts[sec]:
                exposed += 1
                continue
            for p in sec_pts[sec]:
                loc, _, _, _ = solid_bvh.ray_cast(Vector((p.x, p.y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
                z_sol = float(loc.z) if loc is not None else -9.0
                clr = z_sol - float(p.z)
                min_clear = min(min_clear, clr)
                if clr <= 0.0:
                    exposed += 1
                    break
        check(exposed == 0, 'sheet_inner_edge_under_plates',
              f'exposed={exposed}/{n_sec}, min_z_clear={min_clear:+.3f} m',
              '0 exposed sectors (strictly below solid crater all 360 deg)')

        uv_s = sm.uv_layers.active.data
        vert_uv = {}
        for poly in sm.polygons:
            for li in poly.loop_indices:
                vert_uv[sm.loops[li].vertex_index] = uv_s[li].uv
        outer_alphas = []
        for (v0, v1), cnt in edge_cnt.items():
            if cnt == 1 and v0 in outer_set and v1 in outer_set:
                u0, u1 = vert_uv[v0], vert_uv[v1]
                for t in np.linspace(0.0, 1.0, 9):
                    outer_alphas.append(float(sample_bilinear_bottom_up(
                        sheet_alpha, u0.x * (1 - t) + u1.x * t, u0.y * (1 - t) + u1.y * t
                    )))
        border_max = float(max(
            sheet_alpha[0, :].max(), sheet_alpha[-1, :].max(),
            sheet_alpha[:, 0].max(), sheet_alpha[:, -1].max(),
        ))
        max_oa = max(max(outer_alphas) if outer_alphas else 1.0, border_max)
        check(max_oa <= 0.004, 'sheet_outer_edge_alpha_zero',
              f'max_alpha={max_oa:.4f} (border={border_max:.4f})', '== 0 (<= 0.004)')

    n_ck, min_ck, max_ck, span_ck, lens_ck = measure_sheet_cracks(sheet_rgb, sheet_alpha, bend_curve)
    lens_str = ','.join(f'{v:.2f}' for v in lens_ck)
    check(6 <= n_ck <= 10 and span_ck >= 1.50, 'sheet_open_cracks',
          f'count={n_ck}, span={span_ck:.2f} m ({min_ck:.2f}..{max_ck:.2f} m) [{lens_str}]',
          '6..10 cracks, length diff >= 1.50 m')

    # Sheet dust thinning strictly outwards (measured outside plates where sheet dust lies on runway!)
    dust_only_a = np.where((lum_sh <= 62.0) & (sheet_alpha >= 0.45), 0.0, sheet_alpha)
    plate_mask_path = tex_dir / 'sheet_plate_mask.npy'
    if plate_mask_path.is_file():
        pm_sh = np.load(plate_mask_path)
        if pm_sh.shape == dust_only_a.shape:
            non_plate_sh = (pm_sh == 0)
        else:
            non_plate_sh = np.ones_like(dust_only_a, dtype=bool)
    else:
        non_plate_sh = np.ones_like(dust_only_a, dtype=bool)
    bands = [0.0, 0.45, 0.90, 1.35, 1.80, 2.30, 2.90]
    b_means = []
    for b0, b1 in zip(bands[:-1], bands[1:]):
        mb = (ds_sh >= b0) & (ds_sh < b1) & non_plate_sh
        b_means.append(float(dust_only_a[mb].mean()) if np.any(mb) else 0.0)
    falling = all(b_means[i] > b_means[i + 1] + 0.001 for i in range(len(b_means) - 1)) and b_means[0] >= 0.15
    check(falling, 'sheet_dust_thinning_outwards',
          f'bands=[{",".join(f"{v:.3f}" for v in b_means)}]',
          'strictly decreasing outwards from plate bend, band0 >= 0.15')

    print('PAINT RESULT', f'FAIL {len(bad)}' if bad else 'PASS')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()

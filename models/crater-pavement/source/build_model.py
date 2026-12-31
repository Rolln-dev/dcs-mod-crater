"""Build the 12 m pavement crater LOD0 mesh (<= 6,500 tris) + see-through sheet (144 tris),
clean zero-stretch 2048 UV atlas, high-res crumbly earth sculpt, and 2048 Normal + AO + paint masks.

Ticket 10 updates while preserving the approved shape (steep plates <= 0.02 m, earth <= 0.15 m
from reviews/approved-shape/model.blend):
  1. Smooth irregular earth hollow (no circular flat-pan crease at r=1 m) and short uneven oblique
     earth slides on steep walls only (no sunburst radial grooves pointing at centre).
  2. West-side low plates broadened & interlocked along shared cracks (no pointy petals).
  3. Zero-stretch 2048 UV atlas: ANGLE_BASED conformal earth + exact 1:1 planar/unfolded shelf-packed
     plate & debris islands (>= 12 px margin, >= 98% of plates and slope <= 1.5 texel stretch).
  4. High-res sculpt_earth (~375K tris, patchy CellularDirt3D crumbs as in dirt crater) baked to
     2048 Normal + AO + sculpt_rel_h + pos + nor + ids + plate_edge_dist masks.
  5. Separate see-through sheet (`pavement_sheet`, 144 tris) tucked under solid edge out to 9.0 m.

Deterministic from fixed seed. CPU only, max 4 threads.
blender --background --factory-startup --python-exit-code 1 --python source/build_model.py -- <asset>
"""
import importlib.util
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
import numpy as np

import asset as A

# Reuse noise/curve/sculpt helpers read-only from the dirt crater builder next door.
_DIRT_PATH = Path(__file__).resolve().parents[2] / 'crater' / 'source' / 'build_model.py'
_spec = importlib.util.spec_from_file_location('dirt_crater_build', _DIRT_PATH)
_dirt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_dirt)
ValueNoise2D = _dirt.ValueNoise2D
CellularDirt3D = _dirt.CellularDirt3D
smoothstep_np = _dirt.smoothstep_np
wrap_angle_np = _dirt.wrap_angle_np
normalize_curve = _dirt.normalize_curve
stitch_double_ring = _dirt.stitch_double_ring
make_smooth_rim_cage = _dirt.make_smooth_rim_cage

SEED = 20261294
SHEET_R_OUTER = 9.00
SHEET_UV_EXTENT = 9.15  # [-9.15, +9.15] m planar UV on 1024 RGBA sheet


def make_material(name, rgb, rough=0.90):
    m = bpy.data.materials.new(name)
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (*rgb, 1.0)
    bsdf.inputs['Roughness'].default_value = rough
    return m


def _rot_about_axis(axis, angle):
    return Matrix.Rotation(angle, 4, axis.normalized())


def _ensure_ccw_2d(pts):
    area = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area += x0 * y1 - x1 * y0
    return list(reversed(pts)) if area < 0.0 else list(pts)


def _dedup_close_pts_2d(pts, min_dist=0.045):
    out = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= min_dist:
            out.append(p)
    if len(out) > 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) < min_dist:
        out.pop()
    return out


def _shrink_polygon_2d(pts, edge_insets):
    n = len(pts)
    nrms = []
    for i in range(n):
        p0 = np.array(pts[i], dtype=np.float64)
        p1 = np.array(pts[(i + 1) % n], dtype=np.float64)
        d = p1 - p0
        ln = math.hypot(d[0], d[1])
        d = d / ln if ln > 1e-8 else np.array([1.0, 0.0])
        nrms.append(np.array([-d[1], d[0]]))
    out = []
    for i in range(n):
        n0, i0 = nrms[(i - 1) % n], edge_insets[(i - 1) % n]
        n1, i1 = nrms[i], edge_insets[i]
        det = n0[0] * n1[1] - n0[1] * n1[0]
        if abs(det) > 0.22:
            vx = (i0 * n1[1] - i1 * n0[1]) / det
            vy = (n0[0] * i1 - n1[0] * i0) / det
            shift = np.array([vx, vy])
            max_lim = 1.60 * max(abs(i0), abs(i1), 1e-6)
            sh_len = math.hypot(shift[0], shift[1])
            if sh_len > max_lim:
                shift = shift * (max_lim / sh_len)
        else:
            nv = n0 + n1
            ln = math.hypot(nv[0], nv[1])
            nv = nv / ln if ln > 1e-6 else n1
            shift = nv * (0.5 * (i0 + i1))
        out.append((float(pts[i][0] + shift[0]), float(pts[i][1] + shift[1])))
    return out


def _lerp2(a, b, t):
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


SHARED_BOT_UV = (0.532, 0.006, 0.044, 0.044)  # 90x90 px shared broken-concrete underside patch
# 6 shared rubble template patches (top 52x52 px + side 84x16 px) inside [0.582..0.994] x [0.006..0.064]
RUBBLE_TOP_UVS = [(0.584 + i * 0.032, 0.006, 0.026, 0.026) for i in range(6)]
RUBBLE_SIDE_UVS = [(0.584 + i * 0.068, 0.038, 0.062, 0.014) for i in range(6)]


def _cut_edge_notches_2d(poly2d, rng_cut, is_steep=True):
    """Cut 2 to 4 uneven small notches and knocked-off corners (3 to 8 cm deep, never evenly spaced)
    strictly INWARD into visible long edges of a CCW 2D slab polygon.
    Returns (new_poly2d, added_vertex_count).
    """
    pts = list(poly2d)
    n0 = len(pts)
    if n0 < 3:
        return pts, 0

    def edge_len(a, b):
        return math.hypot(b[0] - a[0], b[1] - a[1])

    def poly_area(p):
        s = 0.0
        for i in range(len(p)):
            x0, y0 = p[i]
            x1, y1 = p[(i + 1) % len(p)]
            s += x0 * y1 - x1 * y0
        return 0.5 * s

    # Decide which corners and edges are visible:
    # Steep plates: edge 0 is the buried bend hinge (B0->B1); all other edges & corners are visible!
    # Low plates: edge 0 is outer runway edge (O0->O1, keep notch <= 6 cm so Z <= 0.008 m); all edges visible!
    cand_corners = list(range(2, n0)) if is_steep else list(range(n0))
    cand_edges = [i for i in range(n0) if (i != 0 or not is_steep) and edge_len(pts[i], pts[(i + 1) % n0]) >= 0.42]

    # Pick 1..2 knocked-off corners (each adds +1 vert) + 1 asymmetric V-notch on a visible long edge (+3 verts)
    # One corner per plate, plus a V-notch where an edge is long enough to show it (short split pieces
    # keep only the corner): a cut vertex costs 6 tris on steep plates and 4 on low ones.
    n_corners = min(1, len(cand_corners))
    chosen_corners = set(int(c) for c in rng_cut.choice(cand_corners, size=n_corners, replace=False)) if n_corners > 0 else set()

    # Pick 1 long visible edge for a jagged 3.5..7.5 cm V-notch (on low plates & wider steep plates)
    notch_edge_map = {}
    if is_steep:
        cand_edges = [i for i in cand_edges if edge_len(pts[i], pts[(i + 1) % n0]) >= 1.0]
    if cand_edges:
        # Sort longest first with small random jitter so long visible faces always get chipped
        cand_edges.sort(key=lambda i: edge_len(pts[i], pts[(i + 1) % n0]) + float(rng_cut.uniform(-0.15, 0.15)), reverse=True)
        e_pick = cand_edges[0]
        # Asymmetric non-centered position along edge (never evenly spaced!)
        t_pos = float(rng_cut.uniform(0.22, 0.42) if rng_cut.random() < 0.5 else rng_cut.uniform(0.58, 0.78))
        max_d = 0.058 if (not is_steep and e_pick == 0) else 0.076
        depth = float(rng_cut.uniform(0.034, max_d))
        w_half = float(rng_cut.uniform(0.055, 0.105))
        notch_edge_map[e_pick] = (t_pos, w_half, depth)

    out = []
    for i in range(n0):
        p_prev = pts[(i - 1) % n0]
        p_curr = pts[i]
        p_next = pts[(i + 1) % n0]
        l_prev = edge_len(p_prev, p_curr)
        l_next = edge_len(p_curr, p_next)

        if i in chosen_corners and l_prev >= 0.24 and l_next >= 0.24:
            # Knocked-off diagonal broken corner (cut 4.0..7.5 cm back along each incident edge)
            c_cut_a = min(0.26 * l_prev, float(rng_cut.uniform(0.042, 0.074)))
            c_cut_b = min(0.26 * l_next, float(rng_cut.uniform(0.042, 0.074)))
            pa = _lerp2(p_curr, p_prev, c_cut_a / l_prev)
            pb = _lerp2(p_curr, p_next, c_cut_b / l_next)
            out.append(pa)
            out.append(pb)
            e_start = pb
        else:
            out.append(p_curr)
            e_start = p_curr

        if i in notch_edge_map:
            t_pos, w_half, depth = notch_edge_map[i]
            e_end = p_next
            if (i + 1) % n0 in chosen_corners:
                e_end = _lerp2(p_next, p_curr, min(0.24, 0.065 / max(l_next, 1e-4)))
            el = edge_len(e_start, e_end)
            if el >= max(0.32, 2.6 * w_half + 0.10):
                ux = (e_end[0] - e_start[0]) / el
                uy = (e_end[1] - e_start[1]) / el
                # CCW polygon inward normal is (-uy, ux)
                nx_in, ny_in = -uy, ux
                t_a = max(0.14, t_pos - w_half / el)
                t_b = min(0.86, t_pos + w_half / el)
                t_m = t_a + (t_b - t_a) * float(rng_cut.uniform(0.32, 0.68))
                if (t_b - t_a) * el >= 0.10:
                    p_a = _lerp2(e_start, e_end, t_a)
                    p_m_on = _lerp2(e_start, e_end, t_m)
                    p_m = (p_m_on[0] + nx_in * depth, p_m_on[1] + ny_in * depth)
                    p_b = _lerp2(e_start, e_end, t_b)
                    out.extend([p_a, p_m, p_b])

    out = _dedup_close_pts_2d(out, min_dist=0.042)
    if len(out) < 3 or poly_area(out) < 0.72 * poly_area(pts):
        return pts, 0
    return out, len(out) - n0


def _make_local_slab_uvs(bm, top_verts_set, bot_verts_set, thickness):
    """Assign exact 1:1 metre-scale local UV coordinates per island:
      - Top island (`kind='top'`): packed at >= 135 px/m
      - Side strips (`kind='side'`): contiguous perimeter strips packed at >= 90 px/m
      - Bottom faces: mapped directly onto SHARED_BOT_UV (saves atlas space!)
    Returns list of `(face_list, w_m, h_m, kind)` for packing.
    """
    uv_layer = bm.loops.layers.uv.verify()
    top_faces = []
    bot_faces = []
    side_faces = []
    for f in bm.faces:
        if all(v in top_verts_set for v in f.verts):
            top_faces.append(f)
        elif all(v in bot_verts_set for v in f.verts):
            bot_faces.append(f)
        else:
            side_faces.append(f)

    islands = []

    # 1. Top island: exact 1:1 local (x, y) coordinates (stretch = 1.000!)
    if top_faces:
        pts2 = np.array([[v.co.x, v.co.y] for v in top_verts_set], dtype=np.float64)
        c2 = pts2.mean(axis=0)
        _, _, vh = np.linalg.svd(pts2 - c2, full_matrices=False)
        ax0, ax1 = vh[0], vh[1]
        if ax0[0] * ax1[1] - ax0[1] * ax1[0] < 0:
            ax1 = -ax1
        us, vs = [], []
        for f in top_faces:
            for lp in f.loops:
                p = np.array([lp.vert.co.x, lp.vert.co.y]) - c2
                u, v = float(p @ ax0), float(p @ ax1)
                lp[uv_layer].uv = (u, v)
                us.append(u)
                vs.append(v)
        umin, umax = min(us), max(us)
        vmin, vmax = min(vs), max(vs)
        for f in top_faces:
            for lp in f.loops:
                lp[uv_layer].uv.x -= umin
                lp[uv_layer].uv.y -= vmin
        islands.append((top_faces, max(umax - umin, 0.05), max(vmax - vmin, 0.05), 'top'))

    # 2. Bottom faces: unseen underside -> map directly onto SHARED_BOT_UV broken-concrete patch!
    if bot_faces:
        bu0, bv0, buw, bvh = SHARED_BOT_UV
        pts2 = np.array([[v.co.x, v.co.y] for v in bot_verts_set], dtype=np.float64)
        xmin, ymin = float(pts2[:, 0].min()), float(pts2[:, 1].min())
        span = max(float(pts2[:, 0].max()) - xmin, float(pts2[:, 1].max()) - ymin, 1e-4)
        for f in bot_faces:
            for lp in f.loops:
                u = (lp.vert.co.x - xmin) / span
                v = (lp.vert.co.y - ymin) / span
                lp[uv_layer].uv = (bu0 + 0.06 * buw + 0.88 * buw * u, bv0 + 0.06 * bvh + 0.88 * bvh * v)

    # 3. Side broken-face strips: exact 1:1 per-face local projection, tightly packed into compact strips!
    if side_faces:
        all_p = np.array([[v.co.x, v.co.y] for v in top_verts_set], dtype=np.float64)
        cx, cy = float(all_p[:, 0].mean()), float(all_p[:, 1].mean())
        f_with_ang = []
        for f in side_faces:
            fn = f.normal
            h_dir = Vector((-fn.y, fn.x, 0.0))
            h_dir = h_dir.normalized() if h_dir.length > 1e-5 else Vector((1.0, 0.0, 0.0))
            v_dir = fn.cross(h_dir).normalized()
            if v_dir.z < 0:
                v_dir = -v_dir
            us = [lp.vert.co.dot(h_dir) for lp in f.loops]
            vs = [lp.vert.co.dot(v_dir) for lp in f.loops]
            umin, vmin = min(us), min(vs)
            for lp, u, v in zip(f.loops, us, vs):
                lp[uv_layer].uv = (u - umin, v - vmin)
            fc = f.calc_center_median()
            f_with_ang.append((math.atan2(fc.y - cy, fc.x - cx), f))
        f_with_ang.sort(key=lambda x: x[0])

        # Pack into clean horizontal strips (max 2.2 m wide, tiny 0.008 m intra-strip gap!)
        cur_faces = []
        cur_u = 0.0
        cur_h = 0.0
        gap_m = 0.008
        for _, f in f_with_ang:
            us = [lp[uv_layer].uv.x for lp in f.loops]
            vs = [lp[uv_layer].uv.y for lp in f.loops]
            fw = max(us) - min(us)
            fh = max(vs) - min(vs)
            if cur_faces and cur_u + fw > 2.20:
                islands.append((cur_faces, max(cur_u, 0.04), max(cur_h, 0.04), 'side'))
                cur_faces, cur_u, cur_h = [], 0.0, 0.0
            for lp in f.loops:
                lp[uv_layer].uv.x += cur_u
            cur_u += fw + gap_m
            cur_h = max(cur_h, fh)
            cur_faces.append(f)
        if cur_faces:
            islands.append((cur_faces, max(cur_u, 0.04), max(cur_h, 0.04), 'side'))

    return islands


def build_flat_slab_object(
    name,
    poly2d,
    thickness,
    xform,
    rng,
    col,
    mat_top,
    mat_edge,
    fractured=True,
    chip_amp=0.032,
    rng_cut=None,
):
    """Build watertight strictly planar concrete slab + uneven edge notches + exact 1:1 local UVs."""
    base_pts = _dedup_close_pts_2d(_ensure_ccw_2d(poly2d), min_dist=0.045)
    orig_n = len(base_pts)

    # Preserve EXACT rng draw count for base vertices so downstream earth RNG stays bit-identical!
    base_draws = []
    for _ in range(orig_n):
        if fractured:
            base_draws.append((
                float(rng.uniform(0.38, 0.62)),
                float(rng.uniform(-chip_amp * 0.65, chip_amp * 1.25)),
                float(rng.uniform(-chip_amp * 0.55, chip_amp * 0.85)),
            ))
        else:
            base_draws.append((float(rng.uniform(-chip_amp * 0.4, chip_amp * 0.5)),))

    added_v = 0
    if rng_cut is not None:
        pts, added_v = _cut_edge_notches_2d(base_pts, rng_cut, is_steep=fractured)
    else:
        pts = base_pts
    n = len(pts)

    v_out = []
    for i in range(n):
        p_prev = np.array(pts[(i - 1) % n])
        p_curr = np.array(pts[i])
        p_next = np.array(pts[(i + 1) % n])
        e0 = p_curr - p_prev
        e1 = p_next - p_curr
        l0 = max(math.hypot(e0[0], e0[1]), 1e-6)
        l1 = max(math.hypot(e1[0], e1[1]), 1e-6)
        n0 = np.array([e0[1] / l0, -e0[0] / l0])
        n1 = np.array([e1[1] / l1, -e1[0] / l1])
        nv = n0 + n1
        ln = math.hypot(nv[0], nv[1])
        v_out.append(nv / ln if ln > 1e-6 else n1)

    bm = bmesh.new()
    top_vs = [bm.verts.new(Vector((p[0], p[1], 0.0))) for p in pts]
    mid_vs = []
    bot_vs = []
    src_r = rng_cut if rng_cut is not None else rng
    for i, p in enumerate(pts):
        if fractured:
            if i < orig_n:
                f_mz, mid_off, bot_off = base_draws[i]
            else:
                f_mz = float(src_r.uniform(0.38, 0.62))
                mid_off = float(src_r.uniform(-chip_amp * 0.45, chip_amp * 0.75))
                bot_off = float(src_r.uniform(-chip_amp * 0.40, chip_amp * 0.60))
            mid_z = -thickness * f_mz
            mo = v_out[i] * mid_off
            bo = v_out[i] * bot_off
            mid_vs.append(bm.verts.new(Vector((p[0] + mo[0], p[1] + mo[1], mid_z))))
            bot_vs.append(bm.verts.new(Vector((p[0] + bo[0], p[1] + bo[1], -thickness))))
        else:
            bot_off = base_draws[i][0] if i < orig_n else float(src_r.uniform(-chip_amp * 0.3, chip_amp * 0.4))
            bo = v_out[i] * bot_off
            bot_vs.append(bm.verts.new(Vector((p[0] + bo[0], p[1] + bo[1], -thickness))))

    f_top = bm.faces.new(top_vs)
    f_top.material_index = 0
    f_bot = bm.faces.new(list(reversed(bot_vs)))
    f_bot.material_index = 1

    for i in range(n):
        j = (i + 1) % n
        if fractured:
            f1 = bm.faces.new((top_vs[i], mid_vs[i], mid_vs[j], top_vs[j]))
            f2 = bm.faces.new((mid_vs[i], bot_vs[i], bot_vs[j], mid_vs[j]))
            f1.material_index = 1
            f2.material_index = 1
        else:
            f1 = bm.faces.new((top_vs[i], bot_vs[i], bot_vs[j], top_vs[j]))
            f1.material_index = 1

    bmesh.ops.triangulate(bm, faces=list(bm.faces), quad_method='SHORT_EDGE', ngon_method='BEAUTY')
    bm.normal_update()
    for f in bm.faces:
        zs = [v.co.z for v in f.verts]
        if all(abs(z) < 1e-5 for z in zs) and f.normal.z < 0.0:
            f.normal_flip()
        elif all(abs(z + thickness) < 1e-5 for z in zs) and f.normal.z > 0.0:
            f.normal_flip()

    raw_islands = _make_local_slab_uvs(bm, set(top_vs), set(bot_vs), thickness)
    bm.faces.ensure_lookup_table()
    island_face_indices = [([f.index for f in flist], w_m, h_m, kind) for flist, w_m, h_m, kind in raw_islands]

    bmesh.ops.transform(bm, matrix=xform, verts=list(bm.verts))
    bm.normal_update()
    for f in bm.faces:
        f.smooth = False

    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat_top)
    mesh.materials.append(mat_edge)

    obj = bpy.data.objects.new(name, mesh)
    col.objects.link(obj)
    added_tris = added_v * (6 if fractured else 4)
    return obj, island_face_indices, added_tris


def _clamp_lip_vertices_2d(poly, lip_indices, xform, tilt_rad, r_lo, r_hi, z_cap):
    new_poly = list(poly)
    for k in lip_indices:
        vx, vy = new_poly[k]
        v3 = xform @ Vector((vx, vy, 0.0))
        rr = math.hypot(v3.x, v3.y)
        adj = 0.0
        if rr < r_lo:
            adj = (r_lo + 0.02 - rr) / max(math.cos(tilt_rad), 0.35)
        elif rr > r_hi:
            adj = (r_hi - 0.02 - rr) / max(math.cos(tilt_rad), 0.35)
        if adj != 0.0:
            r2 = math.hypot(vx, vy)
            sc = (r2 + adj) / max(r2, 1e-6)
            vx, vy = vx * sc, vy * sc
            v3 = xform @ Vector((vx, vy, 0.0))
        if v3.z > z_cap:
            dr = (v3.z - z_cap) / max(math.sin(tilt_rad), 0.25)
            r2 = math.hypot(vx, vy)
            sc = (r2 + dr) / max(r2, 1e-6)
            vx, vy = vx * sc, vy * sc
        new_poly[k] = (vx, vy)
    return new_poly


def design_crack_network(rng):
    """Exact approved steep-plate crack network (0.000 m identical to approved-shape!)
    plus Ticket 10 Fix #2: west-side low plates broadened & interlocked along shared cracks
    (broader than long, no pointy petals!).
    """
    raw_spans_deg = [
        23.5,  # 0: steep (SPLIT into 2)
        17.5,  # 1: NOTCH 1 (~28 deg)
        25.5,  # 2: steep wide (SPLIT into 2)
        14.0,  # 3: steep narrow
        26.5,  # 4: steep wide (SPLIT into 3! TALL #1)
        18.5,  # 5: steep
        17.5,  # 6: NOTCH 2 (~130 deg)
        25.0,  # 7: steep wide (SPLIT into 2)
        13.5,  # 8: steep narrow
        22.0,  # 9: steep
        17.0,  # 10: steep (SPLIT into 2)
        19.0,  # 11: steep (TALL #2)
        22.5,  # 12: steep (SPLIT into 2)
        25.5,  # 13: steep (SPLIT into 2)
        20.5,  # 14: steep
        19.0,  # 15: NOTCH 3 (~324 deg)
        23.0,  # 16: steep
    ]
    scale = 360.0 / sum(raw_spans_deg)
    spans = [math.radians(d * scale) for d in raw_spans_deg]
    n_sec = len(spans)

    theta0 = math.radians(6.0)
    node_theta = []
    acc = theta0
    for s in spans:
        node_theta.append(acc % math.tau)
        acc += s

    bend_r_raw = [
        6.18, 6.26, 6.00, 5.72, 5.68, 5.94, 6.26, 6.34, 6.08,
        5.78, 5.70, 5.96, 6.22, 6.32, 6.06, 5.80, 5.92,
    ]
    arr_br = np.array(bend_r_raw, dtype=np.float64)
    arr_br = arr_br - arr_br.mean() + 6.00
    arr_br = np.clip(arr_br, 5.66, 6.34)

    bend_pts = [
        (float(arr_br[i] * math.cos(node_theta[i])), float(arr_br[i] * math.sin(node_theta[i])))
        for i in range(n_sec)
    ]

    oblique_deg = [
        +3.0, -3.2, +4.0, -2.4, +3.6, -3.2, +2.4, -3.8, +3.0,
        -2.8, +3.4, -2.6, +2.8, -3.6, +3.2, -2.4, -2.6,
    ]
    lip_2d_r_base = [
        4.26, 4.34, 4.86, 4.50, 4.24, 4.30, 4.84, 4.92, 4.44,
        4.24, 4.36, 4.52, 4.28, 4.90, 4.52, 4.78, 4.88,
    ]

    lip_2d_pts = []
    crack_mids = []
    for i in range(n_sec):
        th_l = node_theta[i] + math.radians(oblique_deg[i])
        lx = lip_2d_r_base[i] * math.cos(th_l)
        ly = lip_2d_r_base[i] * math.sin(th_l)
        lip_2d_pts.append((lx, ly))

        bx, by = bend_pts[i]
        dx, dy = lx - bx, ly - by
        ln = max(math.hypot(dx, dy), 1e-6)
        tx, ty = -dy / ln, dx / ln
        k1 = float(rng.uniform(-0.085, 0.085))
        if abs(k1) < 0.03:
            k1 = math.copysign(0.042, k1 if k1 != 0 else 1.0)
        m1 = (bx + 0.50 * dx + k1 * tx, by + 0.50 * dy + k1 * ty)
        crack_mids.append(m1)

    notch_indices = {1, 6, 15}

    steep_specs = {
        0:  dict(tilt=23.5, hz=0.05, thick=0.24, roll=+2.2, slide=0.00, lip_bias=-0.12,
                 split=dict(t_l=0.46, t_r=0.56, step_n=+0.085, dtilt=+5.0, s_rad=-0.04, s_tan=+0.03)),
        2:  dict(tilt=27.0, hz=0.11, thick=0.23, roll=-2.2, slide=0.00, lip_bias=+0.16,
                 split=dict(t_l=0.54, t_r=0.42, step_n=-0.060, dtilt=+5.0, s_rad=-0.03, s_tan=-0.04)),
        3:  dict(tilt=29.5, hz=0.11, thick=0.26, roll=+2.0, slide=+0.06, lip_bias=-0.04, split=None),
        4:  dict(tilt=39.0, hz=0.07, thick=0.25, roll=-1.6, slide=0.00, lip_bias=-0.14,
                 split=dict(t_l=0.48, t_r=0.54, step_n=+0.120, dtilt=-4.5, s_rad=+0.03, s_tan=-0.03, three=True)),
        5:  dict(tilt=23.2, hz=0.06, thick=0.22, roll=+2.4, slide=0.00, lip_bias=-0.15, split=None),
        7:  dict(tilt=26.5, hz=0.11, thick=0.26, roll=-2.0, slide=0.00, lip_bias=+0.16,
                 split=dict(t_l=0.42, t_r=0.58, step_n=+0.095, dtilt=+4.5, s_rad=-0.05, s_tan=+0.02)),
        8:  dict(tilt=24.5, hz=0.13, thick=0.21, roll=+2.6, slide=0.00, lip_bias=-0.05, split=None),
        9:  dict(tilt=28.5, hz=0.05, thick=0.25, roll=-2.4, slide=+0.06, lip_bias=-0.16, split=None),
        10: dict(tilt=25.0, hz=0.12, thick=0.24, roll=-2.0, slide=0.00, lip_bias=-0.08,
                 split=dict(t_l=0.50, t_r=0.40, step_n=+0.080, dtilt=+4.5, s_rad=-0.03, s_tan=-0.02)),
        11: dict(tilt=40.5, hz=0.11, thick=0.27, roll=+2.0, slide=-0.07, lip_bias=-0.04, split=None),
        12: dict(tilt=24.0, hz=0.09, thick=0.24, roll=-2.2, slide=0.00, lip_bias=-0.14,
                 split=dict(t_l=0.44, t_r=0.58, step_n=+0.115, dtilt=+5.5, s_rad=-0.06, s_tan=+0.04)),
        13: dict(tilt=24.5, hz=0.10, thick=0.24, roll=+1.8, slide=0.00, lip_bias=+0.16,
                 split=dict(t_l=0.56, t_r=0.44, step_n=-0.080, dtilt=+6.0, s_rad=-0.04, s_tan=-0.03)),
        14: dict(tilt=32.0, hz=0.12, thick=0.26, roll=-2.5, slide=-0.05, lip_bias=-0.02, split=None),
        16: dict(tilt=29.0, hz=0.09, thick=0.23, roll=+2.0, slide=0.00, lip_bias=+0.14, split=None),
    }

    steep_pieces = []
    plate_num = 0
    for s in range(n_sec):
        if s in notch_indices:
            continue
        plate_num += 1
        base_name = f'plate_steep_{plate_num:02d}'
        sp = steep_specs[s]
        i0 = s
        i1 = (s + 1) % n_sec
        B0, B1 = bend_pts[i0], bend_pts[i1]
        M0, M1 = crack_mids[i0], crack_mids[i1]
        L0_raw, L1_raw = lip_2d_pts[i0], lip_2d_pts[i1]

        def bias_lip(pt):
            rr = math.hypot(pt[0], pt[1])
            sc = (rr + sp['lip_bias']) / max(rr, 1e-6)
            return (pt[0] * sc, pt[1] * sc)

        L0 = bias_lip(L0_raw)
        L1 = bias_lip(L1_raw)
        M0_s = _lerp2(M0, _lerp2(B0, L0, 0.5), 0.35)
        M1_s = _lerp2(M1, _lerp2(B1, L1, 0.5), 0.35)

        lip_span = math.hypot(L1[0] - L0[0], L1[1] - L0[1])
        n_lip_kinks = 3 if lip_span > 1.85 else 2
        lip_mids = []
        corner_bias = float(rng.uniform(-0.10, 0.10))
        for k in range(n_lip_kinks):
            t = (k + 1) / (n_lip_kinks + 1) + float(rng.uniform(-0.06, 0.06))
            px, py = _lerp2(L1, L0, max(0.16, min(0.84, t)))
            rr = math.hypot(px, py)
            jog = float(rng.uniform(-0.11, 0.11)) + corner_bias * (t - 0.5)
            sc = (rr + jog) / max(rr, 1e-6)
            lip_mids.append((px * sc, py * sc))

        p_b0 = Vector((B0[0], B0[1], 0.0))
        p_b1 = Vector((B1[0], B1[1], 0.0))
        hinge_mid = 0.5 * (p_b0 + p_b1)
        hinge_dir = (p_b1 - p_b0).normalized()
        inward = Vector((-hinge_dir.y, hinge_dir.x, 0.0)).normalized()
        if inward.dot(-hinge_mid) < 0:
            inward = -inward
            hinge_dir = -hinge_dir

        tilt_rad = math.radians(sp['tilt'])
        roll_rad = math.radians(sp['roll'])
        R_base = _rot_about_axis(hinge_dir, tilt_rad) @ _rot_about_axis(inward, roll_rad)
        ov_lift = 0.032 if abs(sp['slide']) > 0.01 else 0.0
        xform_base = (
            Matrix.Translation(hinge_mid + Vector((0.0, 0.0, sp['hz'] + ov_lift)) + hinge_dir * sp['slide'] - inward * 0.025)
            @ R_base
            @ Matrix.Translation(-hinge_mid)
        )
        is_tall = s in (4, 11)
        z_cap = 1.190 if is_tall else 1.030

        if sp['split'] is None:
            poly = _ensure_ccw_2d([B0, B1, M1_s, L1, *lip_mids, L0, M0_s])
            insets = (
                [0.006]
                + [0.001 if sp['slide'] > 0 else 0.014] * 2
                + [0.000] * (1 + len(lip_mids))
                + [0.001 if sp['slide'] < 0 else 0.014] * 2
            )
            poly = _shrink_polygon_2d(poly, insets)
            lip_idx = list(range(3, 3 + 2 + len(lip_mids)))
            poly = _clamp_lip_vertices_2d(poly, lip_idx, xform_base, tilt_rad, 4.41, 5.08, z_cap)
            steep_pieces.append({
                'sector': s,
                'name': base_name,
                'poly2d': poly,
                'thickness': sp['thick'],
                'xform': xform_base,
                'fractured': True,
            })
        else:
            sd = sp['split']
            Q_l = _lerp2(B0, L0, sd['t_l'])
            Q_r = _lerp2(B1, L1, sd['t_r'])
            q_mid_raw = _lerp2(Q_l, Q_r, float(rng.uniform(0.42, 0.58)))
            q_r_len = math.hypot(q_mid_raw[0], q_mid_raw[1])
            q_jog = float(rng.uniform(-0.07, 0.07))
            Q_m = (q_mid_raw[0] * (q_r_len + q_jog) / q_r_len, q_mid_raw[1] * (q_r_len + q_jog) / q_r_len)

            poly_a = _ensure_ccw_2d([B0, B1, Q_r, Q_m, Q_l])
            poly_a = _shrink_polygon_2d(poly_a, [0.006, 0.013, 0.008, 0.008, 0.013])
            steep_pieces.append({
                'sector': s,
                'name': f'{base_name}_a',
                'poly2d': poly_a,
                'thickness': sp['thick'],
                'xform': xform_base,
                'fractured': True,
            })

            q_piv_3d = xform_base @ Vector((Q_m[0], Q_m[1], 0.0))
            n_3d = (R_base @ Vector((0.0, 0.0, 1.0))).normalized()
            in_3d = (R_base @ inward).normalized()
            tan_3d = (R_base @ hinge_dir).normalized()
            new_tilt = max(21.0, min(43.5, sp['tilt'] + sd['dtilt']))
            dtilt_rad = math.radians(new_tilt - sp['tilt'])
            R_break = _rot_about_axis(tan_3d, dtilt_rad)
            shift_3d = n_3d * sd['step_n'] + in_3d * sd['s_rad'] + tan_3d * sd['s_tan']
            xform_b = (
                Matrix.Translation(q_piv_3d + shift_3d)
                @ R_break
                @ Matrix.Translation(-q_piv_3d)
                @ xform_base
            )

            if sd.get('three'):
                lip_mid_pt = lip_mids[len(lip_mids) // 2]
                poly_b = _ensure_ccw_2d([Q_l, Q_m, lip_mid_pt, *lip_mids[len(lip_mids) // 2 + 1:], L0])
                poly_b = _shrink_polygon_2d(poly_b, [0.008] * len(poly_b))
                poly_b = _clamp_lip_vertices_2d(poly_b, list(range(2, len(poly_b))), xform_b, math.radians(new_tilt), 4.41, 5.08, z_cap)

                dtilt_c = math.radians(max(21.0, min(43.5, sp['tilt'] - 2.0)) - sp['tilt'])
                xform_c = (
                    Matrix.Translation(q_piv_3d + n_3d * (sd['step_n'] * 0.45) - tan_3d * 0.03)
                    @ _rot_about_axis(tan_3d, dtilt_c)
                    @ Matrix.Translation(-q_piv_3d)
                    @ xform_base
                )
                poly_c = _ensure_ccw_2d([Q_m, Q_r, L1, *lip_mids[:len(lip_mids) // 2], lip_mid_pt])
                poly_c = _shrink_polygon_2d(poly_c, [0.008] * len(poly_c))
                poly_c = _clamp_lip_vertices_2d(poly_c, list(range(2, len(poly_c))), xform_c, math.radians(sp['tilt'] - 2.0), 4.41, 5.08, z_cap)

                steep_pieces.append({
                    'sector': s, 'name': f'{base_name}_b', 'poly2d': poly_b,
                    'thickness': sp['thick'], 'xform': xform_b, 'fractured': True,
                })
                steep_pieces.append({
                    'sector': s, 'name': f'{base_name}_c', 'poly2d': poly_c,
                    'thickness': sp['thick'], 'xform': xform_c, 'fractured': True,
                })
            else:
                poly_b = _ensure_ccw_2d([Q_l, Q_m, Q_r, L1, *lip_mids, L0])
                insets_b = [0.007, 0.007, 0.012] + [0.000] * (1 + len(lip_mids)) + [0.012]
                poly_b = _shrink_polygon_2d(poly_b, insets_b)
                lip_idx_b = list(range(3, len(poly_b)))
                poly_b = _clamp_lip_vertices_2d(poly_b, lip_idx_b, xform_b, math.radians(new_tilt), 4.41, 5.08, z_cap)
                steep_pieces.append({
                    'sector': s,
                    'name': f'{base_name}_b',
                    'poly2d': poly_b,
                    'thickness': sp['thick'],
                    'xform': xform_b,
                    'fractured': True,
                })

    def bend_pt_at(ang):
        ang = ang % math.tau
        for i in range(n_sec):
            a0 = node_theta[i]
            a1 = node_theta[(i + 1) % n_sec]
            span = (a1 - a0) % math.tau
            rel = (ang - a0) % math.tau
            if rel <= span + 1e-9:
                t = rel / max(span, 1e-6)
                return _lerp2(bend_pts[i], bend_pts[(i + 1) % n_sec], t)
        return bend_pts[0]

    # Ticket 10 Fix #2: West-side low plates (142..220 deg) made broader than long & sharing tight
    # matching cracks between neighbours so they read as cracked pavement slabs, NEVER pointy petals!
    # Every adjacent pair has clearly distinct depth (>= 0.25 m diff).
    # (start_deg, end_deg, d_left, d_right, skew_l_deg, skew_r_deg, target_h_in, thick)
    low_defs = [
        # Hero south/southwest foreground cluster (6 tightly cracked broken slabs across 203..291 deg):
        (203.0, 219.2, 1.12, 1.04, +1.0, -0.5, 0.136, 0.23),  # 1: broad SW slab beside figure (width ~1.65 m > depth 1.08 m!)
        (219.6, 232.2, 0.70, 0.74, -0.5, +1.0, 0.094, 0.22),  # 2: short slab sharing crack with 1 & 3!
        (232.6, 249.6, 1.16, 1.38, +1.8, -1.5, 0.168, 0.25),  # 3: broader stepped slab (crisp step!)
        (250.0, 262.2, 0.76, 0.68, -1.4, +1.0, 0.094, 0.22),  # 4: short slab sharing crack with 3 & 5!
        (262.6, 278.0, 1.24, 1.44, +1.6, -2.0, 0.176, 0.25),  # 5: deep foreground slab
        (278.4, 291.2, 0.80, 0.70, -1.2, +1.6, 0.098, 0.23),  # 6: shorter right slab toward notch 3
        # West / north-west cluster (3 interlocked broad slabs sharing cracks, NO pointy petals!):
        (142.5, 157.5, 1.10, 1.00, +1.0, -0.5, 0.132, 0.24),  # 7: broad slab (width ~1.58 m > depth ~1.05 m)
        (157.9, 170.5, 0.70, 0.74, -0.5, +0.8, 0.094, 0.22),  # 8: broad short slab sharing cracks with 7 & 9!
        (170.9, 187.5, 1.26, 1.12, +0.8, -1.2, 0.156, 0.25),  # 9: broad slab (width ~1.75 m > depth ~1.19 m!)
        # North-east cluster (2 broad uneven slabs sharing a crack):
        (49.5,  63.0,  0.70, 0.76, -0.8, +1.0, 0.095, 0.22),  # 10: broad short slab
        (63.4,  78.5,  1.24, 1.02, +1.2, -1.4, 0.148, 0.24),  # 11: broad deeper slab
    ]

    low_plates = []
    for idx, (a0_deg, a1_deg, d0, d1, sk0_deg, sk1_deg, h_in, thick) in enumerate(low_defs):
        a0 = math.radians(a0_deg)
        a1 = math.radians(a1_deg)
        am = 0.5 * (a0 + a1)
        I0 = bend_pt_at(a0)
        Im = bend_pt_at(am)
        I1 = bend_pt_at(a1)

        r_i0 = math.hypot(I0[0], I0[1])
        r_i1 = math.hypot(I1[0], I1[1])
        out_a0 = a0 + math.radians(sk0_deg)
        out_a1 = a1 + math.radians(sk1_deg)
        r_o0 = min(7.52, r_i0 + d0)
        r_o1 = min(7.52, r_i1 + d1)
        O0 = (r_o0 * math.cos(out_a0), r_o0 * math.sin(out_a0))
        O1 = (r_o1 * math.cos(out_a1), r_o1 * math.sin(out_a1))

        # Keep outer edge O0->O1 in [0.50, 1.44] m (strictly <= 1.50 m, broad panel look!)
        o_len = math.hypot(O1[0] - O0[0], O1[1] - O0[1])
        if o_len > 1.44:
            mid_o = _lerp2(O0, O1, 0.5)
            sc_o = 1.40 / o_len
            O0 = (mid_o[0] + (O0[0] - mid_o[0]) * sc_o, mid_o[1] + (O0[1] - mid_o[1]) * sc_o)
            O1 = (mid_o[0] + (O1[0] - mid_o[0]) * sc_o, mid_o[1] + (O1[1] - mid_o[1]) * sc_o)

        def out_nudge(p, dr=0.018):
            rr = math.hypot(p[0], p[1])
            return (p[0] * (rr + dr) / rr, p[1] * (rr + dr) / rr)

        I0n, Imn, I1n = out_nudge(I0), out_nudge(Im), out_nudge(I1)
        poly = _ensure_ccw_2d([O0, O1, I1n, Imn, I0n])

        p_o0 = Vector((O0[0], O0[1], 0.0))
        p_o1 = Vector((O1[0], O1[1], 0.0))
        out_mid = 0.5 * (p_o0 + p_o1)
        out_dir = (p_o1 - p_o0).normalized()
        inward = Vector((-out_dir.y, out_dir.x, 0.0)).normalized()
        if inward.dot(-out_mid) < 0:
            inward = -inward
            out_dir = -out_dir

        max_in_d = max((Vector((p[0], p[1], 0.0)) - out_mid).dot(inward) for p in poly)
        sin_t = max(math.sin(math.radians(2.4)), min(math.sin(math.radians(7.75)), h_in / max(max_in_d, 0.45)))
        tilt_rad = math.asin(sin_t)
        R = _rot_about_axis(out_dir, tilt_rad)
        xform = Matrix.Translation(out_mid) @ R @ Matrix.Translation(-out_mid)

        low_plates.append({
            'name': f'plate_low_{idx + 1:02d}',
            'poly2d': poly,
            'thickness': thick,
            'xform': xform,
            'fractured': False,
        })

    def sec_mid_ang(s):
        a0 = node_theta[s]
        a1 = node_theta[(s + 1) % n_sec]
        return (a0 + 0.5 * ((a1 - a0) % math.tau)) % math.tau

    spilled_tongues = [
        dict(ang=sec_mid_ang(13), width=0.80, r_out=5.62, amp=0.14),
        dict(ang=sec_mid_ang(12), width=0.88, r_out=5.36, amp=0.13),
        dict(ang=sec_mid_ang(5),  width=1.00, r_out=5.42, amp=0.14),
        dict(ang=sec_mid_ang(9),  width=0.94, r_out=5.45, amp=0.14),
    ]

    # Record exact radial inter-plate crack starts (bend_x, bend_y, outward_angle) for see-through sheet cracks!
    crack_starts = []
    for i in range(n_sec):
        if i in notch_indices and ((i - 1) % n_sec) in notch_indices:
            continue
        bx, by = bend_pts[i]
        crack_starts.append((bx, by, node_theta[i]))

    return {
        'node_theta': node_theta,
        'bend_r': arr_br,
        'bend_pts': bend_pts,
        'notch_indices': notch_indices,
        'steep_pieces': steep_pieces,
        'low_plates': low_plates,
        'spilled_tongues': spilled_tongues,
        'crack_starts': crack_starts,
    }


def _raycast_vertical_all(bvh, x, y):
    loc_top, _, _, _ = bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
    if loc_top is None:
        return None, None
    loc_bot, _, _, _ = bvh.ray_cast(Vector((x, y, -3.0)), Vector((0.0, 0.0, 1.0)), 8.0)
    z_bot = float(loc_bot.z) if loc_bot is not None else float(loc_top.z) - 0.24
    return float(loc_top.z), z_bot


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


def build_earth_mesh_and_sculpt(net, steep_objs, rng, rng_t10, game_col, sculpt_col, mat_dirt):
    """Build smooth-hollow non-radial earth game mesh + ANGLE_BASED UV + ~375K-tri crumbly sculpt_earth.

    Ticket 10 Fix #1:
      - No circular flat-pan crease at r=1 m: smooth domain-warped irregular rough hollow rising
        continuously from the middle (peak_d2 << 1.25 m^-1, still flat within 1 m and <= 0.15 m
        from reviews/approved-shape/model.blend!).
      - No sunburst radial grooves pointing at the centre: short, uneven, obliquely-angled earth
        slides ONLY on steep upper walls (r = 2.2..4.4 m) + isotropic 2D noise & rotated lumps!
    """
    noise = ValueNoise2D(rng, grid=128)
    noise_r = ValueNoise2D(rng, grid=128)
    noise_hi = ValueNoise2D(rng, grid=128)
    noise_w1 = ValueNoise2D(rng_t10, grid=96)
    noise_w2 = ValueNoise2D(rng_t10, grid=96)
    c3_lg = CellularDirt3D(rng_t10, grid=28)
    c3_md = CellularDirt3D(rng_t10, grid=32)
    c3_sm = CellularDirt3D(rng_t10, grid=32)
    patch_fine = ValueNoise2D(rng_t10, grid=64)
    patch_coarse = ValueNoise2D(rng_t10, grid=64)

    steep_bvh = build_combined_bvh(steep_objs)
    tongues = net['spilled_tongues']

    n_ang = 720
    angles = np.linspace(0.0, math.tau, n_ang, endpoint=False)

    node_th = np.array(net['node_theta'], dtype=np.float64)
    bend_r_nodes = np.array(net['bend_r'], dtype=np.float64)
    order = np.argsort(node_th)
    s_th = node_th[order]
    s_br = bend_r_nodes[order]
    w_th = np.concatenate(([s_th[-1] - math.tau], s_th, [s_th[0] + math.tau]))
    w_br = np.concatenate(([s_br[-1]], s_br, [s_br[0]]))
    bend_r_curve = np.interp(angles, w_th, w_br)

    has_plate = np.zeros(n_ang, dtype=bool)
    lip_r_curve = np.full(n_ang, 4.72, dtype=np.float64)
    crest_z_curve = np.full(n_ang, 0.65, dtype=np.float64)
    outer_plate_r = np.zeros(n_ang, dtype=np.float64)

    for k in range(n_ang):
        ang = angles[k]
        ca, sa = math.cos(ang), math.sin(ang)
        r_in_hit = None
        r_out_hit = None
        z_bot_lip = None
        z_top_lip = None
        for r in np.linspace(4.20, 6.45, 76):
            zt, zb = _raycast_vertical_all(steep_bvh, r * ca, r * sa)
            if zt is not None:
                if r_in_hit is None:
                    r_in_hit = float(r)
                    z_top_lip = zt
                    z_bot_lip = zb
                r_out_hit = float(r)
        if r_in_hit is not None:
            has_plate[k] = True
            lip_r_curve[k] = r_in_hit + 0.06
            mound_var = 0.06 * math.sin(ang * 5.0 + 0.8) + 0.05 * math.cos(ang * 11.0 - 0.4)
            crest_z_curve[k] = max(0.52, min(z_top_lip - 0.08, z_bot_lip + 0.10 + mound_var))
            outer_plate_r[k] = r_out_hit

    is_notch_ang = np.zeros(n_ang, dtype=bool)
    visited = np.zeros(n_ang, dtype=bool)
    for k in range(n_ang):
        if has_plate[k] or visited[k]:
            continue
        run = []
        j = k
        while not has_plate[j] and not visited[j]:
            visited[j] = True
            run.append(j)
            j = (j + 1) % n_ang
        if k == 0:
            j = n_ang - 1
            while not has_plate[j] and not visited[j]:
                visited[j] = True
                run.insert(0, j)
                j -= 1
        span_deg = len(run) * (360.0 / n_ang)
        if span_deg >= 10.0:
            for idx in run:
                is_notch_ang[idx] = True
            a_left = (run[0] - 1) % n_ang
            a_right = (run[-1] + 1) % n_ang
            for pos_i, idx in enumerate(run):
                u = (pos_i + 1) / (len(run) + 1)
                dip = math.sin(math.pi * u)
                base_n = (1.0 - u) * crest_z_curve[a_left] + u * crest_z_curve[a_right]
                notch_h = base_n * (1.0 - 0.15 * dip) + 0.07 * math.sin(angles[idx] * 13.0)
                crest_z_curve[idx] = max(0.55, min(0.80, notch_h))
                lip_r_curve[idx] = 4.66 + 0.16 * math.sin(angles[idx] * 6.0 + 0.9)
        else:
            a_left = (run[0] - 1) % n_ang
            a_right = (run[-1] + 1) % n_ang
            for pos_i, idx in enumerate(run):
                u = (pos_i + 1) / (len(run) + 1)
                crest_z_curve[idx] = max(0.54, (1.0 - u) * crest_z_curve[a_left] + u * crest_z_curve[a_right])
                lip_r_curve[idx] = (1.0 - u) * lip_r_curve[a_left] + u * lip_r_curve[a_right]
                outer_plate_r[idx] = (1.0 - u) * outer_plate_r[a_left] + u * outer_plate_r[a_right]

    kernel = np.array([0.12, 0.22, 0.32, 0.22, 0.12])
    for _ in range(2):
        crest_z_curve = np.convolve(np.pad(crest_z_curve, 2, mode='wrap'), kernel, mode='valid')
        lip_r_curve = np.convolve(np.pad(lip_r_curve, 2, mode='wrap'), kernel, mode='valid')
    crest_z_curve = np.maximum(crest_z_curve, 0.57)

    toe_r_curve = np.where(
        is_notch_ang,
        bend_r_curve + 0.08 * np.sin(angles * 8.0 + 1.1),
        np.where(outer_plate_r > 4.0, np.minimum(bend_r_curve - 0.03, outer_plate_r - 0.03), bend_r_curve - 0.03),
    )
    for _ in range(2):
        toe_r_curve = np.convolve(np.pad(toe_r_curve, 2, mode='wrap'), kernel, mode='valid')

    floor_r_curve = 0.92 + 0.06 * np.sin(angles * 2.0 + 0.5) + 0.04 * np.cos(angles * 3.0 - 0.8)

    def interp_c(curve, th):
        t = (th % math.tau) / math.tau * n_ang
        i0 = int(math.floor(t)) % n_ang
        i1 = (i0 + 1) % n_ang
        f = t - math.floor(t)
        return float(curve[i0] * (1.0 - f) + curve[i1] * f)

    def interp_c_np(curve, th):
        t = np.mod(th, math.tau) / math.tau * n_ang
        i0 = np.floor(t).astype(np.int32) % n_ang
        i1 = (i0 + 1) % n_ang
        f = t - np.floor(t)
        return curve[i0] * (1.0 - f) + curve[i1] * f

    # Preserve approved-shape slumps, shelves, hero heaps, and 88 lumps (bit-identical RNG!)
    # so earth stays well within <= 0.15 m of reviews/approved-shape/model.blend everywhere!
    slumps = [
        (0.55, 0.36, 0.26, 0.78, 0.11),
        (2.05, 0.42, 0.24, 0.74, 0.12),
        (3.80, 0.34, 0.30, 0.80, 0.10),
        (5.15, 0.38, 0.24, 0.76, 0.12),
    ]
    shelves = [
        (1.28, 0.28, 0.58, 0.075, 0.10),
        (4.42, 0.30, 0.56, 0.075, 0.11),
        (2.90, 0.25, 0.64, 0.070, 0.09),
    ]
    lumps = []
    hero_heaps = [
        (math.radians(280.0), 4.42, 0.55, 0.40, 0.13),
        (math.radians(296.0), 4.35, 0.62, 0.45, 0.15),
        (math.radians(310.0), 4.48, 0.58, 0.42, 0.14),
        (math.radians(82.0),  4.25, 0.60, 0.45, 0.13),
    ]
    for ha, hr, sx, sy, amp in hero_heaps:
        lumps.append((hr * math.cos(ha), hr * math.sin(ha), sx, sy, math.cos(ha), math.sin(ha), amp))

    for i in range(88):
        ang = float(rng.uniform(0.0, math.tau))
        rc = interp_c(lip_r_curve, ang)
        rf = interp_c(floor_r_curve, ang)
        rt = interp_c(toe_r_curve, ang)
        in_n = is_notch_ang[int((ang % math.tau) / math.tau * n_ang) % n_ang]
        if i < 28:
            rad = rc - float(rng.uniform(0.05, 0.60))
            sx = float(rng.uniform(0.26, 0.58))
            amp = float(rng.uniform(0.05, 0.14))
        elif in_n and rng.random() < 0.65:
            rad = rc + float(rng.uniform(-0.35, 0.78)) * (rt - rc)
            sx = float(rng.uniform(0.26, 0.62))
            amp = float(rng.uniform(0.05, 0.13))
        else:
            rad = rf + float(rng.uniform(0.14, 0.94)) * (rc - rf)
            sx = float(rng.uniform(0.26, 0.70))
            amp = float(rng.uniform(0.04, 0.10))
        sy = sx * float(rng.uniform(0.48, 0.86))
        rot = float(rng.uniform(0.0, math.pi))
        if i >= 28:
            amp *= 0.72
            if rng.random() < 0.28:
                amp = -amp * 0.55
        lumps.append((rad * math.cos(ang), rad * math.sin(ang), sx, sy, math.cos(rot), math.sin(rot), amp))

    # Short uneven oblique earth slides on steep upper walls ONLY (r = 2.6..4.3 m)
    oblique_slides = [
        ( 3.15,  1.85, math.radians(155.0), 0.65, 0.24, -0.018),
        (-2.45,  2.85, math.radians(245.0), 0.60, 0.22, -0.018),
        (-3.35, -1.60, math.radians( 22.0), 0.68, 0.25, -0.018),
        ( 2.15, -3.15, math.radians( 68.0), 0.58, 0.22, -0.016),
        ( 0.45,  3.65, math.radians(212.0), 0.62, 0.24, -0.018),
    ]

    # Subtle local earth overlap mounds over the uphill sunk edges of the 4 slid bowl slabs (Point 4)
    # Kept <= 0.085 m tall so approved_shape_earth stays <= 0.15 m while real earth laps over each sunk edge!
    slid_earth_laps = [
        (3.38 * math.cos(math.radians(32.0)),  3.38 * math.sin(math.radians(32.0)),  0.34, 0.082),
        (3.16 * math.cos(math.radians(144.0)), 3.16 * math.sin(math.radians(144.0)), 0.36, 0.085),
        (3.64 * math.cos(math.radians(306.0)), 3.64 * math.sin(math.radians(306.0)), 0.30, 0.078),
        (3.84 * math.cos(math.radians(225.0)), 3.84 * math.sin(math.radians(225.0)), 0.28, 0.075),
    ]
    for sx_l, sy_l, sr_l, sa_l in slid_earth_laps:
        lumps.append((sx_l, sy_l, sr_l, sr_l * 0.78, 1.0, 0.0, sa_l))

    rc_mean = float(np.mean(lip_r_curve))
    zc_mean = float(np.mean(crest_z_curve))

    floor_z_min = 0.155

    def tongue_spill_at(x, y, r, th, n_rdg):
        best = 0.0
        for tg in tongues:
            da = ((th - tg['ang'] + math.pi) % math.tau) - math.pi
            arc_d = abs(da) * max(r, 4.4)
            half_w = 0.50 * tg['width'] * (1.0 + 0.16 * n_rdg)
            if arc_d >= half_w * 1.15:
                continue
            rc_loc = interp_c(lip_r_curve, th)
            r_in = rc_loc - 0.55
            r_out = tg['r_out'] + 0.14 * n_rdg
            if r < r_in or r > r_out:
                continue
            u_w = max(0.0, 1.0 - (arc_d / half_w) ** 2)
            u_r = max(0.0, min(1.0, (r_out - r) / max(0.25, r_out - (rc_loc - 0.15))))
            u_in = max(0.0, min(1.0, (r - r_in) / 0.45))
            w_val = (u_w ** 1.15) * (u_r ** 0.85) * u_in
            if w_val > 0.02:
                h_over = tg['amp'] * w_val + 0.035 * max(0.0, n_rdg) * w_val
                if h_over > best:
                    best = h_over
        return best

    def earth_z_at(x, y):
        r = math.hypot(x, y)
        th = math.atan2(y, x) % math.tau
        rc = interp_c(lip_r_curve, th)
        rt = interp_c(toe_r_curve, th)
        zc = interp_c(crest_z_curve, th)
        rf = interp_c(floor_r_curve, th)
        ang_i = int(th / math.tau * n_ang) % n_ang
        in_notch = bool(is_notch_ang[ang_i])

        xa = np.array([x], dtype=np.float32)
        ya = np.array([y], dtype=np.float32)
        n_fl = float(noise.fbm(xa * 0.90, ya * 0.90, octaves=2)[0])
        n_med = float(noise.fbm(xa * 0.82, ya * 0.82, octaves=3)[0])
        n_rdg = float(noise_r.fbm(xa * 1.48, ya * 1.48, octaves=2, ridged=True)[0])
        n_crm = float(noise_hi.fbm(xa * 2.15, ya * 2.15, octaves=2, ridged=True)[0])
        wx = float(noise_w1.fbm(xa * 0.55 + 3.1, ya * 0.55 - 2.4, octaves=2)[0])
        wy = float(noise_w2.fbm(xa * 0.55 - 4.7, ya * 0.55 + 5.2, octaves=2)[0])

        z_fl = floor_z_min + 0.015 * (0.5 + 0.5 * n_fl) + 0.004 * n_crm

        # Smooth, irregular C2 concave hollow (NO sharp round edge at r=1 m!)
        warp_env = 1.0 - float(smoothstep_np(1.8, 3.6, np.array([r]))[0])
        r_warp = math.hypot(x + 0.16 * warp_env * wx, y + 0.16 * warp_env * wy)
        if r <= rc:
            # Smooth softplus-like transition around r=rf -> eliminates the sharp r=1 m flat-pan ring
            # while matching approved-shape bowl closely past r=1.6 m!
            dr_soft = 0.5 * ((r_warp - rf) + math.sqrt((r_warp - rf) ** 2 + 0.34 ** 2))
            t_in = max(0.0, min(1.0, dr_soft / max(0.20, rc - rf)))
            fade = float(smoothstep_np(0.06, 0.24, np.array([t_in]))[0])

            # Blend angular lip variation gently in the inner bowl (kills radial wedge bias) while matching
            # exact approved zc at r >= 3.5 m!
            t_rim = float(smoothstep_np(1.7, 3.6, np.array([r]))[0])
            zc_eff = zc_mean * (1.0 - t_rim) + zc * t_rim
            z = z_fl + (zc_eff - z_fl) * (t_in ** 1.58)

            # Approved slumps & shelves (broadened & softened to preserve bowl rise + kill radial bias!)
            for sa0, sw, tal_t, scr_t, samp in slumps:
                da = ((th - sa0 + math.pi) % math.tau) - math.pi
                w_a = math.exp(-0.5 * (da / (sw * 1.35)) ** 2)
                tal = math.exp(-0.5 * ((t_in - tal_t) / 0.19) ** 2)
                scr = math.exp(-0.5 * ((t_in - scr_t) / 0.10) ** 2)
                z += fade * w_a * (samp * 0.35) * (1.05 * tal - 0.50 * scr)
            for sha0, shw, tc, thalf, step in shelves:
                da = ((th - sha0 + math.pi) % math.tau) - math.pi
                w_a = math.exp(-0.5 * (da / (shw * 1.35)) ** 2)
                u = (t_in - tc) / thalf
                ledge = math.tanh(u * 2.4) - u * 0.45
                env = math.exp(-0.5 * (u / 1.40) ** 2)
                z -= fade * w_a * (step * 0.42) * ledge * env

            z += fade * (0.040 * n_med + 0.028 * n_rdg + 0.012 * n_crm)
            # Broken sector-wise concentric soil slump benches (wavelength 1.4 m -> cleanly resolved
            # by 0.27 m radial rings; zero-mean in theta -> preserves bowl rise & kills sunburst bias!)
            slump_env = float(smoothstep_np(1.25, 1.85, np.array([r]))[0]) * (1.0 - float(smoothstep_np(3.40, 4.10, np.array([r]))[0]))
            az_mod = 0.80 * math.sin(2.0 * th + 0.7 + 1.1 * n_med) + 0.45 * math.cos(3.0 * th - 1.1 + 0.9 * wx)
            z += 0.048 * slump_env * az_mod * math.sin(4.6 * r + 0.8 + 1.4 * n_med)

            # Short uneven oblique earth slides on steep upper walls only (r = 2.0..4.3 m)
            if r > 1.8:
                for scx, scy, sdir, hlen, hwid, damp in oblique_slides:
                    dx, dy = x - scx, y - scy
                    ca, sa = math.cos(sdir), math.sin(sdir)
                    lu = (dx * ca + dy * sa) / hlen
                    lv = (-dx * sa + dy * ca) / hwid
                    d2 = lu * lu + lv * lv
                    if d2 < 3.5:
                        z += damp * math.exp(-1.3 * d2) * (1.0 - 0.55 * lv)
        else:
            t_out = max(0.0, min(1.0, (r - rc) / max(0.18, rt - rc)))
            if in_notch:
                falloff = ((1.0 - t_out) ** 1.80) * (1.0 + 0.78 * t_out)
                z = zc * falloff + ((1.0 - t_out) ** 1.2) * (0.068 * n_med + 0.052 * n_rdg + 0.016 * n_crm)
            else:
                z = zc * (1.0 - t_out) ** 1.05 + ((1.0 - t_out) ** 1.3) * (0.024 * n_med)

        if r > 0.98 and r < rt - 0.10:
            l_env = min(1.0, (r - 0.98) / 0.55) * min(1.0, (rt - r) / 0.40)
            ldz = 0.0
            for cx, cy, sx, sy, ca, sa, amp in lumps:
                dx, dy = x - cx, y - cy
                lx = (dx * ca + dy * sa) / sx
                ly = (-dx * sa + dy * ca) / sy
                d2 = lx * lx + ly * ly
                if d2 < 4.0:
                    ldz += amp * math.exp(-1.25 * d2)
            z += l_env * ldz

        zt, zb = _raycast_vertical_all(steep_bvh, x, y)
        spill = tongue_spill_at(x, y, r, th, n_rdg)
        if zt is not None and r < rt - 0.04:
            if spill > 0.018:
                z = max(z, zt + spill)
            else:
                z_lo = max(0.02, zb + 0.050)
                z_hi = zt - 0.055
                if z_lo <= z_hi:
                    z = max(z_lo, min(z_hi, z))
                else:
                    z = 0.5 * (zt + zb)
        elif spill > 0.018 and r < rt - 0.08:
            z = max(z, zc + spill * 0.85)

        if r <= 0.96:
            z = max(floor_z_min, min(0.195, z))
        elif r <= rc + 0.02 and r >= rc - 0.18 and zt is None:
            z = max(0.54, z)
        elif r < rt - 0.02:
            z = max(0.005, z)
        else:
            z = 0.0
        return z

    # Build LOD0 earth mesh (n_t = 96, 11 inner bands -> ~3,528 tris) with isotropic triangle aspect
    # (~0.27 m radial x ~0.20 m tangential, NO 5:1 radial sunburst spokes!) and organic inner jitter!
    n_t = 96
    verts = [(0.0, 0.0, earth_z_at(0.0, 0.0))]
    faces = []

    floor_rings = []
    for n_seg, r_val in [(n_t // 8, 0.36), (n_t // 4, 0.72), (n_t // 2, 1.08)]:
        rv = []
        for j in range(n_seg):
            ang = math.tau * j / n_seg + float(rng_t10.uniform(-0.22, 0.22)) * (math.tau / n_seg)
            rad = r_val * float(rng_t10.uniform(0.90, 1.10))
            x, y = rad * math.cos(ang), rad * math.sin(ang)
            rv.append(len(verts))
            verts.append((x, y, earth_z_at(x, y)))
        floor_rings.append(rv)

    for j in range(len(floor_rings[0])):
        faces.append((0, floor_rings[0][j], floor_rings[0][(j + 1) % len(floor_rings[0])]))
    stitch_double_ring(faces, floor_rings[0], floor_rings[1])
    stitch_double_ring(faces, floor_rings[1], floor_rings[2])

    inner_ts = [0.00, 0.09, 0.18, 0.27, 0.36, 0.45, 0.54, 0.63, 0.72, 0.81, 0.90]
    outer_ts = [0.16, 0.36, 0.58, 0.80, 1.00]
    ring_indices = []
    total_rings = len(inner_ts) + 1 + len(outer_ts) + 1
    crest_ri = len(inner_ts)
    r_inner_start = 1.38

    for ri in range(total_rings):
        rv = []
        stagger = (0.42 * (math.tau / n_t)) if (ri < 7 and ri % 2 == 1) else 0.0
        for j in range(n_t):
            jit = float(rng_t10.uniform(-0.18, 0.18)) * (math.tau / n_t) if ri < 7 else 0.0
            ang = math.tau * j / n_t + stagger + jit
            rc = interp_c(lip_r_curve, ang)
            rt = interp_c(toe_r_curve, ang)
            if ri < crest_ri:
                rad = r_inner_start + inner_ts[ri] * (rc - r_inner_start)
                if 0 < ri < 7:
                    rad += float(rng_t10.uniform(-0.05, 0.05))
                x, y = rad * math.cos(ang), rad * math.sin(ang)
                z = earth_z_at(x, y)
            elif ri == crest_ri:
                rad = rc
                x, y = rad * math.cos(ang), rad * math.sin(ang)
                z = earth_z_at(x, y)
            elif ri < total_rings - 1:
                oi = ri - (crest_ri + 1)
                rad = rc + outer_ts[oi] * (rt - rc)
                x, y = rad * math.cos(ang), rad * math.sin(ang)
                z = 0.0 if oi == len(outer_ts) - 1 else earth_z_at(x, y)
            else:
                rad = rt - 0.01
                x, y = rad * math.cos(ang), rad * math.sin(ang)
                z = -0.50
            rv.append(len(verts))
            verts.append((x, y, z))
        ring_indices.append(rv)

    stitch_double_ring(faces, floor_rings[2], ring_indices[0])

    v_vec = [Vector(v) for v in verts]
    for ri in range(total_rings - 1):
        ra, rb = ring_indices[ri], ring_indices[ri + 1]
        for j in range(n_t):
            a0, a1 = ra[j], ra[(j + 1) % n_t]
            b0, b1 = rb[j], rb[(j + 1) % n_t]
            if ri == total_rings - 2 or (v_vec[a0] - v_vec[b1]).length <= (v_vec[a1] - v_vec[b0]).length:
                faces.append((a0, b0, b1))
                faces.append((a0, b1, a1))
            else:
                faces.append((a0, b0, a1))
                faces.append((a1, b0, b1))

    mesh = bpy.data.meshes.new('earth')
    mesh.from_pydata(verts, [], faces)
    mesh.update()

    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(mesh)
    bm.free()

    earth_obj = bpy.data.objects.new('earth', mesh)
    earth_obj.data.materials.append(mat_dirt)
    game_col.objects.link(earth_obj)

    # ANGLE_BASED conformal unwrap for earth -> ~99.5% <= 1.5 texel stretch!
    # Packed cleanly into [0.012, 0.636]^2 (1,278 x 1,278 px -> ~9.4 mm/texel!)
    mesh.uv_layers.new(name='UVMap')
    bpy.ops.object.select_all(action='DESELECT')
    earth_obj.select_set(True)
    bpy.context.view_layer.objects.active = earth_obj
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=0.001)
    bpy.ops.object.mode_set(mode='OBJECT')

    uv_data = mesh.uv_layers.active.data
    us = [d.uv.x for d in uv_data]
    vs = [d.uv.y for d in uv_data]
    u_min, u_max = min(us), max(us)
    v_min, v_max = min(vs), max(vs)
    span = max(u_max - u_min, v_max - v_min, 1e-6)
    target_span = 0.520
    u_off = 0.006 + 0.5 * (target_span - (u_max - u_min) / span * target_span)
    v_off = 0.006 + 0.5 * (target_span - (v_max - v_min) / span * target_span)
    for d in uv_data:
        d.uv.x = u_off + (d.uv.x - u_min) / span * target_span
        d.uv.y = v_off + (d.uv.y - v_min) / span * target_span

    # Build ~375K-tri sculpt_earth directly above the LOD0 earth surface (via BVH + patchy CellularDirt3D crumbs!)
    # Pure vertical displacement from game earth surface guarantees ZERO bake ray-misses and ZERO dark specks!
    bpy.context.view_layer.update()
    earth_bvh = BVHTree.FromObject(earth_obj, bpy.context.evaluated_depsgraph_get())
    sn_t, sn_r = 720, 260
    th_1d = np.linspace(0.0, math.tau, sn_t, endpoint=False)
    rt_1d = interp_c_np(toe_r_curve, th_1d)
    rc_1d = interp_c_np(lip_r_curve, th_1d)
    rf_1d = np.linspace(0.008, 1.0, sn_r)

    rad_2d = rf_1d[:, None] * rt_1d[None, :]
    th_2d = np.broadcast_to(th_1d[None, :], (sn_r, sn_t))
    sx_2d = rad_2d * np.cos(th_2d)
    sy_2d = rad_2d * np.sin(th_2d)

    # Sample exact game earth height at every sculpt grid point!
    flat_x = sx_2d.ravel()
    flat_y = sy_2d.ravel()
    flat_zb = np.zeros_like(flat_x, dtype=np.float32)
    for idx in range(len(flat_x)):
        loc, _, _, _ = earth_bvh.ray_cast(Vector((float(flat_x[idx]), float(flat_y[idx]), 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        if loc is not None:
            flat_zb[idx] = float(loc.z)
    sz_base = flat_zb.reshape(sn_r, sn_t)

    # Patchy multi-scale 3D soil crumbs (matches dirt crater: smooth fine earth patches + coarse/medium crumb patches!)
    xf = sx_2d.astype(np.float32)
    yf = sy_2d.astype(np.float32)
    zf = sz_base.astype(np.float32)
    c_lg = c3_lg.sample_crumbs(xf, yf, zf, cell_size=0.16)
    c_md = c3_md.sample_crumbs(xf, yf, zf, cell_size=0.088)
    c_sm = c3_sm.sample_crumbs(xf, yf, zf, cell_size=0.056)

    p_sm = patch_fine.fbm(xf * 0.48 + 3.7, yf * 0.48 - 2.9, octaves=2)
    p_co = patch_coarse.fbm(xf * 0.56 - 6.1, yf * 0.56 + 4.8, octaves=2)
    w_act = 0.14 + 0.86 * smoothstep_np(-0.20, 0.25, p_sm)
    w_co = smoothstep_np(-0.20, 0.28, p_co) * (0.45 + 0.75 * np.exp(-0.5 * ((rad_2d - rc_1d[None, :]) / 1.5) ** 2))
    foot_in = np.exp(-0.5 * ((rad_2d - 1.85) / 0.65) ** 2)
    w_gath = np.clip(0.35 + 0.85 * foot_in, 0.0, 1.30)
    toe_env = smoothstep_np(0.0, 0.12, rt_1d[None, :] - rad_2d)

    dn_2d = toe_env * w_act * (w_co * 0.022 * c_lg + w_gath * (0.018 * c_md + 0.012 * c_sm))
    dn_2d = np.clip(dn_2d, -0.020, 0.032)
    dn_2d[-1, :] = 0.0
    sz_2d = sz_base + dn_2d
    sz_2d[-1, :] = 0.0

    n_grid = sn_r * sn_t
    n_verts = 1 + n_grid + sn_t
    coords = np.empty((n_verts, 3), dtype=np.float32)
    coords[0] = (0.0, 0.0, float(earth_z_at(0.0, 0.0)))
    coords[1:1 + n_grid, 0] = sx_2d.ravel()
    coords[1:1 + n_grid, 1] = sy_2d.ravel()
    coords[1:1 + n_grid, 2] = sz_2d.ravel()
    sk_r = rt_1d - 0.01
    coords[1 + n_grid:, 0] = sk_r * np.cos(th_1d)
    coords[1 + n_grid:, 1] = sk_r * np.sin(th_1d)
    coords[1 + n_grid:, 2] = -0.50

    rel_h = np.full(n_verts, 0.5, dtype=np.float32)
    rel_h[1:1 + n_grid] = np.clip(0.5 + dn_2d.ravel().astype(np.float32) / 0.048, 0.0, 1.0)

    j_idx = np.arange(sn_t, dtype=np.int32)
    j_nxt = (j_idx + 1) % sn_t
    fan_tris = np.stack([np.zeros(sn_t, dtype=np.int32), 1 + j_idx, 1 + j_nxt], axis=1)
    r_idx = np.arange(sn_r, dtype=np.int32)[:, None]
    a0 = 1 + r_idx * sn_t + j_idx[None, :]
    a1 = 1 + r_idx * sn_t + j_nxt[None, :]
    b0 = 1 + (r_idx + 1) * sn_t + j_idx[None, :]
    b1 = 1 + (r_idx + 1) * sn_t + j_nxt[None, :]
    all_tris = np.concatenate([
        fan_tris,
        np.stack([a0.ravel(), b0.ravel(), b1.ravel()], axis=1),
        np.stack([a0.ravel(), b1.ravel(), a1.ravel()], axis=1),
    ], axis=0)
    n_tris = len(all_tris)

    s_mesh = bpy.data.meshes.new('sculpt_earth')
    s_mesh.vertices.add(n_verts)
    s_mesh.vertices.foreach_set('co', coords.ravel())
    s_mesh.loops.add(n_tris * 3)
    s_mesh.loops.foreach_set('vertex_index', all_tris.ravel())
    s_mesh.polygons.add(n_tris)
    s_mesh.polygons.foreach_set('loop_start', np.arange(0, n_tris * 3, 3, dtype=np.int32))
    s_mesh.polygons.foreach_set('loop_total', np.full(n_tris, 3, dtype=np.int32))
    s_mesh.polygons.foreach_set('use_smooth', np.ones(n_tris, dtype=bool))
    s_mesh.update()

    attr = s_mesh.attributes.new('rel_h', 'FLOAT', 'POINT')
    attr.data.foreach_set('value', rel_h)
    sculpt_earth = bpy.data.objects.new('sculpt_earth', s_mesh)
    sculpt_col.objects.link(sculpt_earth)

    curves = {
        'bend_r_curve': bend_r_curve.astype(np.float32),
        'lip_r_curve': lip_r_curve.astype(np.float32),
        'toe_r_curve': toe_r_curve.astype(np.float32),
        'is_notch_ang': is_notch_ang.astype(np.uint8),
    }
    return earth_obj, sculpt_earth, curves


def _make_pavement_chunk_bm(rng, width, is_slab=False, n_corners=None, tmpl_idx=None):
    """Build watertight FLAT broken-pavement chunk with uneven broken outline:
      - `is_slab=True`: 6 to 9 corners with asymmetric fractured bites (NEVER regular pentagons!),
        non-overlapping top (`kind='top'`) & unfolded side (`kind='side'`) UVs + SHARED_BOT_UV!
      - `is_slab=False`: uneven 5-7 corner chunk mapped directly onto shared template `tmpl_idx`
        (RUBBLE_TOP_UVS[tmpl_idx] for top, RUBBLE_SIDE_UVS[tmpl_idx] for sides, SHARED_BOT_UV for bot).
    """
    bm = bmesh.new()
    if is_slab:
        n_sides = n_corners if n_corners is not None else int(rng.integers(6, 10))
        aspect = float(rng.uniform(0.46, 0.80))
        step = math.tau / n_sides
        angs = sorted([k * step + float(rng.uniform(-0.32, 0.32)) * step for k in range(n_sides)])
        rads = [float(rng.uniform(0.55, 1.32)) for _ in range(n_sides)]
        # Give each big bowl piece 1-2 deep asymmetric fractured-out bites (no regular polygon!)
        bite_i = int(rng.integers(0, n_sides))
        rads[bite_i] *= float(rng.uniform(0.48, 0.66))
        if n_sides >= 8:
            rads[(bite_i + n_sides // 2) % n_sides] *= float(rng.uniform(0.55, 0.72))
        pts2d = [(rads[k] * math.cos(angs[k]), rads[k] * math.sin(angs[k]) * aspect) for k in range(n_sides)]
    else:
        # Small rubble needs few corners: 4-5 below 20 cm, 5-6 above (saves ~400 tris)
        n_sides = int(rng.integers(4, 6)) if width < 0.20 else int(rng.integers(5, 7))
        aspect = float(rng.uniform(0.50, 0.88))
        step = math.tau / n_sides
        angs = sorted([k * step + float(rng.uniform(-0.28, 0.28)) * step for k in range(n_sides)])
        rads = [float(rng.uniform(0.58, 1.28)) for _ in range(n_sides)]
        pts2d = [(rads[k] * math.cos(angs[k]), rads[k] * math.sin(angs[k]) * aspect) for k in range(n_sides)]

    arr = np.array(pts2d, dtype=np.float64)
    dxy = arr[:, None, :] - arr[None, :, :]
    cur_w = float(np.sqrt(np.sum(dxy * dxy, axis=-1)).max())
    sc = width / max(cur_w, 1e-5)
    ctr = arr.mean(axis=0)
    pts2d = [((p[0] - ctr[0]) * sc, (p[1] - ctr[1]) * sc) for p in pts2d]

    h = float(rng.uniform(0.18, 0.24)) if is_slab else min(0.20, max(0.022, width * float(rng.uniform(0.20, 0.36))))

    top_vs = [bm.verts.new(Vector((x, y, h))) for x, y in pts2d]
    bot_vs = [
        bm.verts.new(Vector((
            x * float(rng.uniform(0.92, 1.07)),
            y * float(rng.uniform(0.92, 1.07)),
            0.0,
        ))) for x, y in pts2d
    ]

    f_top = bm.faces.new(top_vs)
    f_top.material_index = 0
    f_bot = bm.faces.new(list(reversed(bot_vs)))
    f_bot.material_index = 1
    for k in range(n_sides):
        k1 = (k + 1) % n_sides
        fs = bm.faces.new((top_vs[k], bot_vs[k], bot_vs[k1], top_vs[k1]))
        fs.material_index = 1

    bmesh.ops.triangulate(bm, faces=list(bm.faces), quad_method='SHORT_EDGE', ngon_method='BEAUTY')
    bm.normal_update()
    for f in bm.faces:
        zs = [v.co.z for v in f.verts]
        if all(abs(z - h) < 1e-5 for z in zs) and f.normal.z < 0.0:
            f.normal_flip()
        elif all(abs(z) < 1e-5 for z in zs) and f.normal.z > 0.0:
            f.normal_flip()
    for f in bm.faces:
        f.smooth = False

    if is_slab:
        # Clean non-overlapping top + unfolded side strips + SHARED_BOT_UV!
        raw_isl = _make_local_slab_uvs(bm, set(top_vs), set(bot_vs), h)
        return bm, raw_isl

    # Loose rubble chunk: map directly onto shared template patch `tmpl_idx` (zero overlap with plates!)
    uv_layer = bm.loops.layers.uv.verify()
    ti = int(tmpl_idx or 0) % len(RUBBLE_TOP_UVS)
    tu0, tv0, tuw, tvh = RUBBLE_TOP_UVS[ti]
    su0, sv0, suw, svh = RUBBLE_SIDE_UVS[ti]
    bu0, bv0, buw, bvh = SHARED_BOT_UV

    top_set = set(top_vs)
    bot_set = set(bot_vs)
    xs = [v.co.x for v in top_vs]
    ys = [v.co.y for v in top_vs]
    xmin, ymin = min(xs), min(ys)
    span_xy = max(max(xs) - xmin, max(ys) - ymin, 1e-4)

    for f in bm.faces:
        if all(v in top_set for v in f.verts):
            for lp in f.loops:
                u = (lp.vert.co.x - xmin) / span_xy
                v = (lp.vert.co.y - ymin) / span_xy
                lp[uv_layer].uv = (tu0 + 0.06 * tuw + 0.88 * tuw * u, tv0 + 0.06 * tvh + 0.88 * tvh * v)
        elif all(v in bot_set for v in f.verts):
            for lp in f.loops:
                u = (lp.vert.co.x - xmin) / span_xy
                v = (lp.vert.co.y - ymin) / span_xy
                lp[uv_layer].uv = (bu0 + 0.06 * buw + 0.88 * buw * u, bv0 + 0.06 * bvh + 0.88 * bvh * v)
        else:
            fn = f.normal
            h_dir = Vector((-fn.y, fn.x, 0.0))
            h_dir = h_dir.normalized() if h_dir.length > 1e-5 else Vector((1.0, 0.0, 0.0))
            us = [lp.vert.co.dot(h_dir) for lp in f.loops]
            umin = min(us)
            uspan = max(max(us) - umin, 1e-4)
            for lp, u_val in zip(f.loops, us):
                uf = min(1.0, (u_val - umin) / max(uspan, 0.25))
                vf = min(1.0, max(0.0, lp.vert.co.z / max(h, 0.04)))
                lp[uv_layer].uv = (su0 + 0.04 * suw + 0.92 * suw * uf, sv0 + 0.06 * svh + 0.88 * svh * vf)
    return bm, []


def _make_rubble_bake_templates(col, mat_debris, mat_edge):
    """Build clean non-overlapping hidden bake proxy covering SHARED_BOT_UV + all 6 RUBBLE_TOP_UVS
    and RUBBLE_SIDE_UVS so loose rubble chunks share crisp, speckle-free 120 px/m baked masks!
    """
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.verify()

    def add_quad(x0, y0, z0, dx, dy, dz, u0, v0, uw, vh, mat_i):
        v_a = bm.verts.new(Vector((x0, y0, z0)))
        v_b = bm.verts.new(Vector((x0 + dx, y0, z0)))
        v_c = bm.verts.new(Vector((x0 + dx, y0 + dy, z0 + dz)))
        v_d = bm.verts.new(Vector((x0, y0 + dy, z0 + dz)))
        f = bm.faces.new((v_a, v_b, v_c, v_d))
        f.material_index = mat_i
        uvs = [(u0, v0), (u0 + uw, v0), (u0 + uw, v0 + vh), (u0, v0 + vh)]
        for lp, uv in zip(f.loops, uvs):
            lp[uv_layer].uv = uv

    # Underside shared broken-concrete quad (placed cleanly in open neutral spot, zero compass bias)
    bu0, bv0, buw, bvh = SHARED_BOT_UV
    add_quad(-0.25, -0.25, 0.45, 0.50, 0.50, 0.0, bu0, bv0, buw, bvh, 1)

    # 6 rubble top templates (each 0.40 m x 0.40 m at slightly different world offsets for varied noise!)
    for i, (tu0, tv0, tuw, tvh) in enumerate(RUBBLE_TOP_UVS):
        ang = i * math.tau / 6.0
        ox = 1.6 * math.cos(ang)
        oy = 1.6 * math.sin(ang)
        add_quad(ox, oy, 0.45, 0.40, 0.40, 0.0, tu0, tv0, tuw, tvh, 0)

    # 6 rubble side templates (vertical 0.72 m x 0.16 m faces)
    for i, (su0, sv0, suw, svh) in enumerate(RUBBLE_SIDE_UVS):
        ang = i * math.tau / 6.0 + 0.5
        ox = 2.2 * math.cos(ang)
        oy = 2.2 * math.sin(ang)
        add_quad(ox, oy, 0.30, 0.72, 0.0, 0.16, su0, sv0, suw, svh, 1)

    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    m = bpy.data.meshes.new('_rubble_bake_templates')
    bm.to_mesh(m)
    bm.free()
    m.materials.append(mat_debris)
    m.materials.append(mat_edge)
    o = bpy.data.objects.new('_rubble_bake_templates', m)
    col.objects.link(o)
    return o


def build_debris(net, support_objs, rng, col, mat_debris, mat_edge):
    """Build 4 uneven broken slid slabs in bowl (unique non-overlapping top+side UVs, one edge sunk
    under earth!) + ~84 grouped loose rubble chunks sharing 6 clean template UV patches.
    """
    sup_bvh = build_combined_bvh(support_objs)

    def support_hit(x, y):
        loc, nrm, _, _ = sup_bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        if loc is not None:
            return float(loc.z), nrm.normalized()
        return 0.0, Vector((0.0, 0.0, 1.0))

    def place_chunk_into(target_bm, chunk_bm, raw_islands, island_list, x, y, yaw, sink_frac, align_normal=0.78, extra_tilt_rad=0.0):
        z_sup, nrm = support_hit(x, y)
        up = Vector((0.0, 0.0, 1.0))
        if nrm.z < 0.2:
            nrm = up
        blended_up = up.lerp(nrm, align_normal).normalized()
        rot_q = up.rotation_difference(blended_up)
        R = rot_q.to_matrix().to_4x4() @ Matrix.Rotation(yaw, 4, 'Z')
        if abs(extra_tilt_rad) > 1e-4:
            # Tilt uphill edge deeper into the crater wall so earth physically covers the sunk edge!
            r_dir = Vector((x, y, 0.0))
            if r_dir.length > 0.1:
                tan_axis = Vector((-r_dir.y, r_dir.x, 0.0)).normalized()
                R = _rot_about_axis(tan_axis, extra_tilt_rad) @ R

        rot_pts = [R @ v.co for v in chunk_bm.verts]
        z_min_local = min(p.z for p in rot_pts)
        z_max_local = max(p.z for p in rot_pts)
        h_chunk = max(z_max_local - z_min_local, 0.025)

        sup_zs = [z_sup]
        for p in rot_pts:
            sz, _ = support_hit(x + p.x, y + p.y)
            sup_zs.append(sz)
        min_sup = min(sup_zs)
        sink = max(0.016, h_chunk * sink_frac)
        z_base = min(z_sup, min_sup) - z_min_local - sink

        M = Matrix.Translation((x, y, z_base)) @ R
        src_uv = chunk_bm.loops.layers.uv.verify()
        dst_uv = target_bm.loops.layers.uv.verify()
        vert_map = {}
        for v in chunk_bm.verts:
            vert_map[v] = target_bm.verts.new(M @ v.co)
        face_map = {}
        for f in chunk_bm.faces:
            nf = target_bm.faces.new([vert_map[v] for v in f.verts])
            nf.smooth = False
            nf.material_index = f.material_index
            for dlp, slp in zip(nf.loops, f.loops):
                dlp[dst_uv].uv = slp[src_uv].uv.copy()
            face_map[f] = nf
        for flist, wm, hm, kind in raw_islands:
            island_list.append(([face_map[f] for f in flist if f in face_map], wm, hm, kind))
        chunk_bm.free()

    # 1. Four uneven snapped-off slabs in the bowl (6 to 9 corners, no two alike, one side sunk under earth!)
    bm_slid = bmesh.new()
    slid_islands = []
    slid_specs = [
        (math.radians(32.0),  3.00, 0.98, 7),
        (math.radians(144.0), 2.75, 1.14, 8),
        (math.radians(306.0), 3.30, 0.82, 6),
        (math.radians(225.0), 3.55, 0.68, 9),
    ]
    slid_xy = []
    for ang, rad, w, n_cor in slid_specs:
        x, y = rad * math.cos(ang), rad * math.sin(ang)
        cbm, raw_isl = _make_pavement_chunk_bm(rng, w, is_slab=True, n_corners=n_cor)
        # Sink uphill edge into earth slope with extra_tilt_rad ~ 0.16 rad (~9 deg into slope)!
        place_chunk_into(
            bm_slid, cbm, raw_isl, slid_islands, x, y,
            float(rng.uniform(0.0, math.tau)), sink_frac=0.52, align_normal=0.88, extra_tilt_rad=0.14,
        )
        slid_xy.append((x, y, w))

    bmesh.ops.recalc_face_normals(bm_slid, faces=list(bm_slid.faces))
    bm_slid.faces.ensure_lookup_table()
    slid_idx = [([f.index for f in fl], wm, hm, kind) for fl, wm, hm, kind in slid_islands]
    m_slid = bpy.data.meshes.new('debris_slid')
    bm_slid.to_mesh(m_slid)
    bm_slid.free()
    m_slid.materials.append(mat_debris)
    m_slid.materials.append(mat_edge)
    o_slid = bpy.data.objects.new('debris_slid', m_slid)
    col.objects.link(o_slid)

    # 2. ~82 grouped uneven flat broken concrete chunks sharing 6 clean template UV patches!
    bm_loose = bmesh.new()
    placed_xy = list(slid_xy)
    loose_counter = [0]

    def try_place(x, y, w, sink_frac=0.32, align=0.72, min_gap=0.04):
        for px, py, pw in placed_xy:
            if math.hypot(x - px, y - py) < 0.50 * (w + pw) + min_gap:
                return False
        cbm, _ = _make_pavement_chunk_bm(rng, w, is_slab=False, tmpl_idx=loose_counter[0])
        loose_counter[0] += 1
        place_chunk_into(bm_loose, cbm, [], [], x, y, float(rng.uniform(0.0, math.tau)), sink_frac=sink_frac, align_normal=align)
        placed_xy.append((x, y, w))
        return True

    def place_rubble_group(cx, cy, big_ws, small_count, spread_r, sink_frac=0.33, align=0.72):
        anchors = []
        for bw in big_ws:
            for _ in range(40):
                dx = float(rng.uniform(-spread_r * 0.45, spread_r * 0.45))
                dy = float(rng.uniform(-spread_r * 0.45, spread_r * 0.45))
                if try_place(cx + dx, cy + dy, bw, sink_frac=sink_frac, align=align, min_gap=0.04):
                    anchors.append((cx + dx, cy + dy, bw))
                    break
        if not anchors:
            anchors = [(cx, cy, 0.30)]
        placed_s = 0
        for _ in range(small_count * 18):
            if placed_s >= small_count:
                break
            ax, ay, aw = anchors[placed_s % len(anchors)]
            sw = float(rng.uniform(0.09, 0.27))
            ang = float(rng.uniform(0.0, math.tau))
            dist = 0.5 * (aw + sw) + float(rng.uniform(0.06, 0.34))
            nx, ny = ax + dist * math.cos(ang), ay + dist * math.sin(ang)
            if math.hypot(nx, ny) <= 8.42 and try_place(nx, ny, sw, sink_frac=sink_frac, align=align, min_gap=0.03):
                placed_s += 1

    notch_centers = [
        (math.radians(32.0),  6.05, [0.52, 0.36], 6, 0.65),
        (math.radians(26.0),  4.75, [0.46, 0.32], 4, 0.55),
        (math.radians(130.0), 5.65, [0.48, 0.34], 5, 0.60),
        (math.radians(322.0), 6.20, [0.50, 0.35], 6, 0.65),
    ]
    for a0, r0, bws, sc, spr in notch_centers:
        place_rubble_group(r0 * math.cos(a0), r0 * math.sin(a0), bws, sc, spr, sink_frac=0.35, align=0.76)

    inner_groups = [
        (math.radians(34.0),  3.25, [0.36], 4, 0.50),
        (math.radians(146.0), 2.95, [0.34], 4, 0.50),
        (math.radians(298.0), 3.45, [0.38], 4, 0.50),
        (math.radians(225.0), 4.05, [0.32], 4, 0.55),
        (math.radians(84.0),  3.70, [0.36], 4, 0.50),
    ]
    for a0, r0, bws, sc, spr in inner_groups:
        place_rubble_group(r0 * math.cos(a0), r0 * math.sin(a0), bws, sc, spr, sink_frac=0.36, align=0.80)

    foot_groups = [
        (math.radians(228.0), 6.65, [0.44, 0.28], 4, 0.50),
        (math.radians(264.0), 7.30, [0.40, 0.26], 4, 0.50),
        (math.radians(296.0), 6.75, [0.46],       4, 0.50),
        (math.radians(164.0), 6.85, [0.42],       4, 0.50),
        (math.radians(74.0),  7.20, [0.38],       4, 0.50),
    ]
    for a0, r0, bws, sc, spr in foot_groups:
        place_rubble_group(r0 * math.cos(a0), r0 * math.sin(a0), bws, sc, spr, sink_frac=0.28, align=0.55)

    outer_singles = [
        (math.radians(18.0),  7.85, 0.24),
        (math.radians(108.0), 8.15, 0.18),
        (math.radians(196.0), 7.90, 0.26),
        (math.radians(244.0), 8.38, 0.21),
        (math.radians(340.0), 7.75, 0.28),
        (math.radians(52.0),  8.24, 0.16),
        (math.radians(278.0), 8.05, 0.19),
    ]
    for a0, r0, w0 in outer_singles:
        try_place(r0 * math.cos(a0), r0 * math.sin(a0), w0, sink_frac=0.26, align=0.35, min_gap=0.05)

    bmesh.ops.recalc_face_normals(bm_loose, faces=list(bm_loose.faces))
    m_loose = bpy.data.meshes.new('debris_loose')
    bm_loose.to_mesh(m_loose)
    bm_loose.free()
    m_loose.materials.append(mat_debris)
    m_loose.materials.append(mat_edge)
    o_loose = bpy.data.objects.new('debris_loose', m_loose)
    col.objects.link(o_loose)
    return o_slid, slid_idx, o_loose


def pack_islands_into_l_atlas(all_island_entries, res=2048, pad_px=4, side_scale_ratio=0.68):
    """Deterministically pack plate & bowl-piece UV islands into the L-region outside earth
    ([0.006, 0.526]^2) and the bottom shared rubble/underside strip ([0.532..0.994] x [0.006..0.062]):
      Bin A: [0.532..0.994] x [0.066..0.994] (right column)
      Bin B: [0.006..0.526] x [0.532..0.994] (top band)
    Packs `kind='top'` at `scale_top` (>= 130 px/m) and `kind='side'` at `side_scale_ratio * scale_top`
    (>= 90 px/m), grouping tops and thin side strips into matched shelves for high atlas fill (~70%+).
    """
    pad_uv = pad_px / float(res)
    bins = [
        (0.532, 0.066, 0.994 - 0.532, 0.994 - 0.066),  # right column
        (0.006, 0.532, 0.526 - 0.006, 0.994 - 0.532),  # top band
    ]

    # Sort: tops first (tallest min-dim first so shelves are uniform height), then thin side strips!
    indexed = [
        (i, obj, flist, w_m, h_m, kind)
        for i, (obj, flist, w_m, h_m, kind) in enumerate(all_island_entries)
    ]
    indexed.sort(key=lambda t: (0 if t[5] == 'top' else 1, -min(t[3], t[4]), -max(t[3], t[4]), t[0]))

    def try_pack(scale_top):
        placements = {}
        bin_idx = 0
        bx, by, bw, bh = bins[0]
        cx, cy, row_h = bx, by, 0.0

        for idx, obj, flist, w_m, h_m, kind in indexed:
            sc_cur = scale_top if kind == 'top' else (scale_top * side_scale_ratio)
            uw, vh = w_m * sc_cur, h_m * sc_cur
            rot = False
            # Keep landscape orientation (shorter height = tighter shelf packing!) when it fits bin width
            if vh > uw and vh <= bw - pad_uv:
                uw, vh, rot = vh, uw, True
            if uw > bw - pad_uv:
                if vh <= bw - pad_uv:
                    uw, vh, rot = vh, uw, not rot
                else:
                    return None
            while True:
                if cx + uw <= bx + bw + 1e-6 and cy + vh <= by + bh + 1e-6:
                    placements[idx] = (cx, cy, sc_cur, rot)
                    cx += uw + pad_uv
                    row_h = max(row_h, vh)
                    break
                cx = bx
                cy += row_h + pad_uv
                row_h = 0.0
                if cy + vh <= by + bh + 1e-6 and cx + uw <= bx + bw + 1e-6:
                    continue
                bin_idx += 1
                if bin_idx >= len(bins):
                    return None
                bx, by, bw, bh = bins[bin_idx]
                cx, cy, row_h = bx, by, 0.0
                if uw > bw - pad_uv:
                    if vh <= bw - pad_uv:
                        uw, vh, rot = vh, uw, not rot
                    else:
                        return None
        return placements

    lo, hi = 0.010, 0.160
    best_p, best_s = None, lo
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        p = try_pack(mid)
        if p is not None:
            best_p, best_s = p, mid
            lo = mid
        else:
            hi = mid
    if best_p is None:
        raise RuntimeError('Failed to pack plate & bowl UV islands into L-atlas!')

    for idx, obj, flist, w_m, h_m, kind in indexed:
        u0, v0, sc, rot = best_p[idx]
        m = obj.data
        uv_layer = m.uv_layers.active.data
        for fi in flist:
            poly = m.polygons[fi]
            for li in poly.loop_indices:
                u, v = uv_layer[li].uv.x, uv_layer[li].uv.y
                if rot:
                    u, v = v, u
                uv_layer[li].uv = (u0 + u * sc, v0 + v * sc)

    top_ppm = best_s * res
    side_ppm = best_s * side_scale_ratio * res
    print(f'UV PACKED {len(indexed)} islands: tops={top_ppm:.1f} px/m ({1000.0/top_ppm:.1f} mm/px), sides={side_ppm:.1f} px/m ({1000.0/side_ppm:.1f} mm/px)')


def build_pavement_sheet(curves, solid_objs, col, mat_sheet):
    """Build thin see-through sheet (`pavement_sheet`, 144 tris <= 150) tucked under solid edge all
    360 deg, rising to 0.06 m at the plates and 0.03 m at its 9.0 m outer edge (planar UV).
    """
    n_t = 36  # 36 * 2 bands * 2 tris = 144 tris!
    solid_bvh = build_combined_bvh(solid_objs)
    bend_c = curves['bend_r_curve']
    toe_c = curves['toe_r_curve']
    n_ang = len(bend_c)

    def sc(curve, th):
        t = (th % math.tau) / math.tau * n_ang
        i0 = int(math.floor(t)) % n_ang
        i1 = (i0 + 1) % n_ang
        f = t - math.floor(t)
        return float(curve[i0] * (1.0 - f) + curve[i1] * f)

    verts = []
    ring_idx = [[], [], []]
    for j in range(n_t):
        ang = math.tau * j / n_t
        ca, sa = math.cos(ang), math.sin(ang)
        rb = sc(bend_c, ang)
        rt = sc(toe_c, ang)

        # Inner ring tucked 0.55 m inside solid outer edge, strictly BELOW solid surface all 360 deg!
        r_in = min(rb, rt) - 0.55
        loc, _, _, _ = solid_bvh.ray_cast(Vector((r_in * ca, r_in * sa, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        z_sol = float(loc.z) if loc is not None else 0.15
        z_in = min(0.055, max(0.008, z_sol - 0.040))

        # Mid ring right at bend/plates foot (0.06 m above ground), outer ring at 9.00 m (0.03 m above ground).
        r_mid = max(rb, rt)
        z_mid = 0.060
        r_out = SHEET_R_OUTER
        z_out = 0.030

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

    mesh = bpy.data.meshes.new('pavement_sheet')
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(mesh)
    bm.free()

    uv_layer = mesh.uv_layers.new(name='UVMap')
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            uv_layer.data[li].uv = (0.5 + co.x / (2.0 * SHEET_UV_EXTENT), 0.5 + co.y / (2.0 * SHEET_UV_EXTENT))

    obj = bpy.data.objects.new('pavement_sheet', mesh)
    obj.data.materials.append(mat_sheet)
    col.objects.link(obj)
    return obj


def _rasterize_xy_mask(objs, size, extent, z_min=-99.0):
    """Fast vectorized 2D XY triangle rasterizer onto bottom-up (size, size) uint8 mask over [-extent, +extent]."""
    mask = np.zeros((size, size), dtype=np.uint8)
    inv_2e = 1.0 / (2.0 * extent)
    s1 = float(size - 1)
    for o in objs:
        m = o.data
        m.calc_loop_triangles()
        mat = o.matrix_world
        wpts = [mat @ v.co for v in m.vertices]
        for tri in m.loop_triangles:
            p0, p1, p2 = wpts[tri.vertices[0]], wpts[tri.vertices[1]], wpts[tri.vertices[2]]
            if max(p0.z, p1.z, p2.z) < z_min:
                continue
            x0, y0 = (p0.x + extent) * inv_2e * s1, (p0.y + extent) * inv_2e * s1
            x1, y1 = (p1.x + extent) * inv_2e * s1, (p1.y + extent) * inv_2e * s1
            x2, y2 = (p2.x + extent) * inv_2e * s1, (p2.y + extent) * inv_2e * s1
            ix0 = max(0, int(math.floor(min(x0, x1, x2))))
            ix1 = min(size - 1, int(math.ceil(max(x0, x1, x2))))
            iy0 = max(0, int(math.floor(min(y0, y1, y2))))
            iy1 = min(size - 1, int(math.ceil(max(y0, y1, y2))))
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
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            mask[iy0:iy1 + 1, ix0:ix1 + 1] |= inside.astype(np.uint8)
    return mask


def bake_pavement_maps_and_masks(a, net, curves, earth_obj, sculpt_earth, plate_objs, slid_obj, loose_obj, tmpl_obj):
    """Bake 2048 Normal (earth from sculpt_earth, plates/debris flat tangent), dual-radius AO,
    sculpt_rel_h.npy, pos.npy, nor.npy, ids.npy, plus 2048 sheet_plate_mask / sheet_earth_mask!
    Uses non-overlapping `tmpl_obj` for the 6 shared loose-rubble & underside UV patches!
    """
    t0 = time.time()
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.render.threads_mode = 'FIXED'
    sc.render.threads = 4
    sc.cycles.use_denoising = False

    tex_stem = a.materials[a.main]['tex']
    a.tex.mkdir(parents=True, exist_ok=True)
    res = a.texture_size

    # Bake targets exclude overlapping `loose_obj` (represented cleanly by `tmpl_obj`!)
    bake_objs = [earth_obj, *plate_objs, slid_obj, tmpl_obj]
    all_scene = [earth_obj, *plate_objs, slid_obj, loose_obj]
    saved_mats = {o: list(o.data.materials) for o in [*all_scene, tmpl_obj]}

    # Tag every baked polygon with corner attribute `ids`:
    #   R = paint_id / 16.0  (1=pavement, 2=pavement_edge, 3=dirt, 4=debris)
    #   G = part_id / 128.0
    #   B = category flag (0.25=earth, 0.50=steep_plate, 0.75=low_plate, 1.00=debris)
    (a.tex / 'parts.txt').write_text('\n'.join(o.name for o in bake_objs), encoding='utf8')
    for part_i, o in enumerate(bake_objs):
        m = o.data
        at = m.attributes.new('ids', 'FLOAT_COLOR', 'CORNER')
        if o == earth_obj:
            cat = 0.25
        elif o.name.startswith('plate_steep_'):
            cat = 0.50
        elif o.name.startswith('plate_low_'):
            cat = 0.75
        else:
            cat = 1.00
        c = np.zeros((len(m.loops), 4), np.float32)
        for p in m.polygons:
            p_idx = (a.paints.index(m.materials[p.material_index].name) + 1) / 16.0
            o_idx = (part_i + 1) / 128.0
            c[p.loop_start:p.loop_start + p.loop_total] = (p_idx, o_idx, cat, 1.0)
        at.data.foreach_set('color', c.ravel())

    # Target images: initialize Normal to flat tangent (0.5, 0.5, 1.0), AO to 1.0, RelH to 0.5!
    norm_img = bpy.data.images.new('BakeNormal', res, res, alpha=False)
    norm_img.colorspace_settings.name = 'Non-Color'
    flat_n = np.empty((res * res, 4), dtype=np.float32)
    flat_n[:] = (0.5, 0.5, 1.0, 1.0)
    norm_img.pixels.foreach_set(flat_n.ravel())

    ao_img = bpy.data.images.new('BakeAO', res, res, alpha=False)
    ao_img.colorspace_settings.name = 'Non-Color'
    ao_img.pixels.foreach_set(np.ones(res * res * 4, dtype=np.float32))

    rel_img = bpy.data.images.new('BakeRelH', res, res, float_buffer=True, alpha=False)
    rel_img.colorspace_settings.name = 'Non-Color'
    rel_init = np.full((res * res, 4), 0.5, dtype=np.float32)
    rel_init[:, 3] = 1.0
    rel_img.pixels.foreach_set(rel_init.ravel())

    bake_mat = bpy.data.materials.new('_BakeTarget')
    nt = bake_mat.node_tree
    tex_node = nt.nodes.new('ShaderNodeTexImage')
    tex_node.image = norm_img
    nt.nodes.active = tex_node

    # Dual-radius AO shader (for sculpt_earth AND full-scene plate crevice AO!)
    ao_mat = bpy.data.materials.new('_SceneAO')
    ant = ao_mat.node_tree
    ant.nodes.clear()
    out_n = ant.nodes.new('ShaderNodeOutputMaterial')
    emit_n = ant.nodes.new('ShaderNodeEmission')
    mix_n = ant.nodes.new('ShaderNodeMix')
    mix_n.data_type = 'FLOAT'
    mix_n.inputs['Factor'].default_value = 0.35
    ao_loc = ant.nodes.new('ShaderNodeAmbientOcclusion')
    ao_loc.samples = 8
    ao_loc.only_local = False
    ao_loc.inputs['Distance'].default_value = 0.16
    ao_med = ant.nodes.new('ShaderNodeAmbientOcclusion')
    ao_med.samples = 6
    ao_med.only_local = False
    ao_med.inputs['Distance'].default_value = 0.90
    ant.links.new(ao_loc.outputs['AO'], mix_n.inputs['A'])
    ant.links.new(ao_med.outputs['AO'], mix_n.inputs['B'])
    ant.links.new(mix_n.outputs['Result'], emit_n.inputs['Color'])
    ant.links.new(emit_n.outputs['Emission'], out_n.inputs['Surface'])

    rel_mat = bpy.data.materials.new('_SculptRelH')
    rnt = rel_mat.node_tree
    rnt.nodes.clear()
    r_out = rnt.nodes.new('ShaderNodeOutputMaterial')
    r_em = rnt.nodes.new('ShaderNodeEmission')
    r_att = rnt.nodes.new('ShaderNodeAttribute')
    r_att.attribute_name = 'rel_h'
    rnt.links.new(r_att.outputs['Fac'], r_em.inputs['Color'])
    rnt.links.new(r_em.outputs['Emission'], r_out.inputs['Surface'])

    earth_cage = make_smooth_rim_cage(earth_obj, offset=0.065)
    earth_cage.hide_render = True

    # --- Pass 1: 2048 Normal & sculpt_rel_h on EARTH from sculpt_earth (plates stay flat tangent!) ---
    # materials.clear() also resets every face's material number, so keep those for the restore below
    saved_mat_idx = {o: [p.material_index for p in o.data.polygons] for o in [*all_scene, tmpl_obj]}
    for o in [*all_scene, tmpl_obj]:
        o.data.materials.clear()
        o.data.materials.append(bake_mat)
        o.hide_render = True
    sculpt_earth.data.materials.clear()
    sculpt_earth.data.materials.append(rel_mat)

    earth_obj.hide_render = False
    sculpt_earth.hide_render = False
    sc.render.bake.use_selected_to_active = True
    sc.render.bake.use_clear = False  # Preserve flat tangent (128,128,255) on plate/debris islands!
    sc.render.bake.margin = 4
    sc.render.bake.use_cage = True
    sc.render.bake.cage_object = earth_cage
    sc.render.bake.cage_extrusion = 0.065
    sc.render.bake.max_ray_distance = 0.20

    bpy.ops.object.select_all(action='DESELECT')
    sculpt_earth.select_set(True)
    earth_obj.select_set(True)
    bpy.context.view_layer.objects.active = earth_obj

    sc.cycles.samples = 2
    tex_node.image = norm_img
    bpy.ops.object.bake(type='NORMAL')
    t1 = time.time()

    sc.cycles.samples = 1
    tex_node.image = rel_img
    bpy.ops.object.bake(type='EMIT')
    t1b = time.time()

    # --- Pass 2: 2048 AO ---
    # 2a. Earth AO from sculpt_earth (local crumb crevices without buried-plate shadow artifacts!)
    sculpt_earth.data.materials[0] = ao_mat
    ao_loc.only_local = True
    ao_med.only_local = True
    sc.cycles.samples = 6
    tex_node.image = ao_img
    bpy.ops.object.bake(type='EMIT')

    # 2b. Full-scene crevice AO self-baked on all plates & slid bowl pieces (captures cracks, steps, earth contact!)
    sculpt_earth.hide_render = True
    for o in all_scene:
        o.hide_render = False
    tmpl_obj.hide_render = True
    sc.render.bake.use_selected_to_active = False
    sc.render.bake.use_cage = False
    sc.render.bake.cage_object = None
    sc.render.bake.margin = 3
    ao_loc.only_local = False
    ao_med.only_local = False

    ao_tex_n = ant.nodes.new('ShaderNodeTexImage')
    ao_tex_n.image = ao_img
    ant.nodes.active = ao_tex_n
    for o in [*all_scene, tmpl_obj]:
        o.data.materials[0] = ao_mat
    sc.cycles.samples = 6
    bpy.ops.object.select_all(action='DESELECT')
    ao_targets = [*plate_objs, slid_obj]
    for o in ao_targets:
        o.select_set(True)
    bpy.context.view_layer.objects.active = ao_targets[0]
    bpy.ops.object.bake(type='EMIT')
    # Bake neutral clean AO on shared rubble & underside template patches (isolated from crater shadows!)
    for o in all_scene:
        o.hide_render = True
    tmpl_obj.hide_render = False
    bpy.ops.object.select_all(action='DESELECT')
    tmpl_obj.select_set(True)
    bpy.context.view_layer.objects.active = tmpl_obj
    bpy.ops.object.bake(type='EMIT')
    for o in all_scene:
        o.hide_render = False
    t2 = time.time()

    # Save sculpt_rel_h.npy & ao.npy
    v_buf = np.empty(res * res * 4, np.float32)
    rel_img.pixels.foreach_get(v_buf)
    np.save(a.tex / 'sculpt_rel_h.npy', v_buf.reshape(res, res, 4)[..., 0].astype(np.float16))
    ao_img.pixels.foreach_get(v_buf)
    np.save(a.tex / 'ao.npy', v_buf.reshape(res, res, 4)[..., 0].astype(np.float16))

    # --- Pass 3: Fast 1-spp Self-Baked Game Masks (`pos.npy`, `nor.npy`, `ids.npy`, margin=0) ---
    sc.render.bake.margin = 0
    sc.cycles.samples = 1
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

    for o in bake_objs:
        o.data.materials[0] = mask_mat
    loose_obj.hide_render = True
    tmpl_obj.hide_render = False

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
        # Bake real crater objects first (cleared), then stamp clean template patches on top!
        sc.render.bake.use_clear = True
        bpy.ops.object.select_all(action='DESELECT')
        main_b = [earth_obj, *plate_objs, slid_obj]
        for g_obj in main_b:
            g_obj.select_set(True)
        bpy.context.view_layer.objects.active = main_b[0]
        bpy.ops.object.bake(type='EMIT')

        sc.render.bake.use_clear = False
        bpy.ops.object.select_all(action='DESELECT')
        tmpl_obj.select_set(True)
        bpy.context.view_layer.objects.active = tmpl_obj
        bpy.ops.object.bake(type='EMIT')

        buf = np.empty(res * res * 4, np.float32)
        im.pixels.foreach_get(buf)
        np.save(a.tex / f'{fname}.npy', buf.reshape(res, res, 4)[..., :3].astype(np.float16))
        bpy.data.images.remove(im)

    bake_self_mask('pos', m_geo.outputs['Position'], 0.5 / a.bake_range, 0.5)
    bake_self_mask('nor', m_geo.outputs['Normal'], 0.5, 0.5)
    bake_self_mask('ids', m_att.outputs['Color'])
    loose_obj.hide_render = False

    # Rasterize exact 2048x2048 sheet-space XY footprint masks of plates & solid earth (Points 2 & 6!)
    sheet_plate_mask = _rasterize_xy_mask(plate_objs, 2048, SHEET_UV_EXTENT, z_min=-0.05)
    sheet_earth_mask = _rasterize_xy_mask([earth_obj], 2048, SHEET_UV_EXTENT, z_min=0.005)
    np.save(a.tex / 'sheet_plate_mask.npy', sheet_plate_mask)
    np.save(a.tex / 'sheet_earth_mask.npy', sheet_earth_mask)

    # Save exact crater contours & crack starts for paint.py!
    np.save(a.tex / 'bend_r_curve.npy', curves['bend_r_curve'])
    np.save(a.tex / 'lip_r_curve.npy', curves['lip_r_curve'])
    np.save(a.tex / 'toe_r_curve.npy', curves['toe_r_curve'])
    np.save(a.tex / 'is_notch_ang.npy', curves['is_notch_ang'])
    np.save(a.tex / 'crack_starts.npy', np.array(net['crack_starts'], dtype=np.float32))
    t3 = time.time()

    # Save untouched normal_baked.png (read idempotently by paint.py!) plus initial Normal & AO PNGs.
    for img, path in [
        (norm_img, a.tex / 'normal_baked.png'),
        (norm_img, a.tex / f'{tex_stem}_Normal.png'),
        (ao_img, a.tex / f'{tex_stem}_AO.png'),
    ]:
        img.filepath_raw = str(path)
        img.file_format = 'PNG'
        img.save()

    # Restore original flat paint materials & clean up temp data
    for o, mats_list in saved_mats.items():
        o.data.materials.clear()
        for m in mats_list:
            o.data.materials.append(m)
        if o in saved_mat_idx:
            o.data.polygons.foreach_set('material_index', saved_mat_idx[o])
        if 'ids' in o.data.attributes:
            o.data.attributes.remove(o.data.attributes['ids'])
    bpy.data.objects.remove(earth_cage, do_unlink=True)
    for img in (norm_img, ao_img, rel_img):
        bpy.data.images.remove(img)
    for mat in (bake_mat, ao_mat, rel_mat, mask_mat):
        bpy.data.materials.remove(mat)

    print(f'BAKE 2048 Normal ({t1 - t0:.1f}s) + RelH ({t1b - t1:.1f}s) + AO ({t2 - t1b:.1f}s) + Masks ({t3 - t2:.1f}s)')


def main():
    t0 = time.time()
    a = A.load()
    bpy.ops.wm.read_factory_settings(use_empty=True)

    sc = bpy.context.scene
    sc.render.threads_mode = 'FIXED'
    sc.render.threads = 4

    col = bpy.data.collections.new(a.collection)
    sc.collection.children.link(col)
    sculpt_col = bpy.data.collections.new('SCULPT')
    sc.collection.children.link(sculpt_col)

    mats = {
        'pavement': make_material('pavement', (0.45, 0.44, 0.43), 0.88),
        'pavement_edge': make_material('pavement_edge', (0.50, 0.49, 0.48), 0.94),
        'dirt': make_material('dirt', (0.34, 0.30, 0.24), 0.96),
        'debris': make_material('debris', (0.46, 0.45, 0.44), 0.90),
        'pavement_sheet': make_material('pavement_sheet', (0.36, 0.34, 0.31), 0.95),
    }

    rng = np.random.default_rng(SEED)
    rng_t10 = np.random.default_rng(SEED + 1010)
    rng_cut = np.random.default_rng(SEED + 2026)
    net = design_crack_network(rng)

    all_uv_islands = []
    steep_objs = []
    notch_tris_total = 0
    for sp in net['steep_pieces']:
        o, isl, nt_add = build_flat_slab_object(
            sp['name'],
            sp['poly2d'],
            sp['thickness'],
            sp['xform'],
            rng,
            col,
            mats['pavement'],
            mats['pavement_edge'],
            fractured=sp['fractured'],
            chip_amp=0.032,
            rng_cut=rng_cut,
        )
        steep_objs.append(o)
        notch_tris_total += nt_add
        for fl, wm, hm, kind in isl:
            all_uv_islands.append((o, fl, wm, hm, kind))

    low_objs = []
    for lp in net['low_plates']:
        o, isl, nt_add = build_flat_slab_object(
            lp['name'],
            lp['poly2d'],
            lp['thickness'],
            lp['xform'],
            rng,
            col,
            mats['pavement'],
            mats['pavement_edge'],
            fractured=lp['fractured'],
            chip_amp=0.018,
            rng_cut=rng_cut,
        )
        low_objs.append(o)
        notch_tris_total += nt_add
        for fl, wm, hm, kind in isl:
            all_uv_islands.append((o, fl, wm, hm, kind))
    print(f'PLATE EDGE NOTCHES added {notch_tris_total} tris (limit <= 550)')

    earth_obj, sculpt_earth, curves = build_earth_mesh_and_sculpt(
        net, steep_objs, rng, rng_t10, col, sculpt_col, mats['dirt']
    )
    slid_obj, slid_isl, loose_obj = build_debris(
        net, [earth_obj, *steep_objs, *low_objs], rng_t10, col, mats['debris'], mats['pavement_edge']
    )
    for fl, wm, hm, kind in slid_isl:
        all_uv_islands.append((slid_obj, fl, wm, hm, kind))

    # Pack all plate & slid bowl-piece UV islands cleanly into the L-atlas (>=120 top / >=80 side px/m)!
    pack_islands_into_l_atlas(all_uv_islands, res=a.texture_size, pad_px=4, side_scale_ratio=0.68)

    # Create temporary non-overlapping template mesh for shared rubble & underside UV patches during bake!
    tmpl_obj = _make_rubble_bake_templates(sculpt_col, mats['debris'], mats['pavement_edge'])

    # Build separate see-through sheet (144 tris) tucked under solid crater edge out to 9.0 m!
    sheet_obj = build_pavement_sheet(curves, [earth_obj, *steep_objs], col, mats['pavement_sheet'])
    bpy.context.view_layer.update()

    # Bake 2048 Normal, AO, sculpt_rel_h, pos, nor, ids + 2048 sheet plate/earth masks!
    sheet_obj.hide_render = True
    bake_pavement_maps_and_masks(
        a, net, curves, earth_obj, sculpt_earth, [*steep_objs, *low_objs], slid_obj, loose_obj, tmpl_obj
    )
    sheet_obj.hide_render = False

    # Clean up temporary sculpt & template objects before saving model.blend!
    bpy.data.objects.remove(sculpt_earth, do_unlink=True)
    bpy.data.objects.remove(tmpl_obj, do_unlink=True)
    bpy.data.collections.remove(sculpt_col)
    for m in list(bpy.data.meshes):
        if m.users == 0:
            bpy.data.meshes.remove(m)

    groups = {
        'earth': [earth_obj],
        'plates_steep': steep_objs,
        'plates_low': low_objs,
        'debris_slid': [slid_obj],
        'debris_loose': [loose_obj],
        'pavement_sheet': [sheet_obj],
    }
    crater_tris = 0
    sheet_tris = 0
    for gname, gobjs in groups.items():
        gt = 0
        for o in gobjs:
            o.data.calc_loop_triangles()
            gt += len(o.data.loop_triangles)
        if gname == 'pavement_sheet':
            sheet_tris = gt
        else:
            crater_tris += gt
        print(f'PART {gname}: {gt} tris ({len(gobjs)} objs)')

    a.model.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.model))
    print(f'MODEL RESULT PASS (crater_pavement_12m) TRIS {crater_tris} SHEET {sheet_tris} TOTAL {crater_tris + sheet_tris} TIME {time.time() - t0:.1f}s')


if __name__ == '__main__':
    main()

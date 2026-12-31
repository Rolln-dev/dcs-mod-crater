"""Measure the finished 12 m pavement crater mesh against every row of brief.md and ticket 09 (Round 2).

Measures ONLY the finished mesh geometry in model.blend (never reads build_model.py settings).
Prints measured value and limit for every check. Accepts optional [blend_path] for regression/broken-copy tests.

blender --background --factory-startup --python-exit-code 1 --python source/check_pavement.py -- <asset> [blend_path]
"""
import math
import re
import sys
from collections import defaultdict, deque
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

import asset as A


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


def mesh_islands_full(obj):
    """Split a mesh object into disconnected islands returning (world_pts, tri_tuples) per island."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    n = len(mesh.vertices)
    if n == 0:
        return []
    adj = [[] for _ in range(n)]
    for e in mesh.edges:
        a, b = e.vertices[0], e.vertices[1]
        adj[a].append(b)
        adj[b].append(a)
    seen = [-1] * n
    mat = obj.matrix_world
    wpts = [mat @ v.co for v in mesh.vertices]
    islands_v = []
    iid = 0
    for i in range(n):
        if seen[i] != -1:
            continue
        q = deque([i])
        seen[i] = iid
        idxs = []
        while q:
            u = q.popleft()
            idxs.append(u)
            for w in adj[u]:
                if seen[w] == -1:
                    seen[w] = iid
                    q.append(w)
        islands_v.append(idxs)
        iid += 1
    islands_f = [[] for _ in range(iid)]
    for tri in mesh.loop_triangles:
        v0, v1, v2 = tri.vertices[0], tri.vertices[1], tri.vertices[2]
        islands_f[seen[v0]].append((wpts[v0], wpts[v1], wpts[v2]))
    out = []
    for idxs, tris in zip(islands_v, islands_f):
        if len(idxs) >= 4 and len(tris) >= 4:
            out.append(([wpts[i] for i in idxs], tris))
    return out


def harmonic_dominance(arr):
    arr = np.asarray(arr, dtype=np.float64)
    if len(arr) < 6:
        return 0.0
    x = arr - np.mean(arr)
    power = np.abs(np.fft.rfft(x)) ** 2
    total = float(np.sum(power[1:]))
    if total < 1e-9:
        return 1.0
    return float(np.max(power[3:]) / total) if len(power) > 3 else 0.0


def plate_group_key(name):
    """Group split pieces like plate_steep_04_a / plate_steep_04_b under plate_steep_04."""
    m = re.match(r'^(plate_steep_\d+)', name)
    return m.group(1) if m else name


def measure_plate_piece(obj):
    """Measure one slab object directly from its finished mesh geometry."""
    m = obj.data
    mat = obj.matrix_world
    nrm_mat = mat.to_3x3().inverted().transposed()
    wpts = [mat @ v.co for v in m.vertices]

    all_arr = np.array([[p.x, p.y, p.z] for p in wpts], dtype=np.float64)
    all_ctr = all_arr.mean(axis=0)
    _, _, vh_all = np.linalg.svd(all_arr - all_ctr, full_matrices=False)
    thin_n = vh_all[-1]
    if thin_n[2] < 0.0:
        thin_n = -thin_n
    up_n = Vector((float(thin_n[0]), float(thin_n[1]), float(thin_n[2]))).normalized()

    top_v_idx = set()
    bot_v_idx = set()
    top_area = 0.0
    top_tris = []
    for poly in m.polygons:
        fn = (nrm_mat @ poly.normal).normalized()
        if fn.dot(up_n) > 0.70:
            top_v_idx.update(poly.vertices)
            top_area += poly.area
            top_tris.append([wpts[i] for i in poly.vertices])
        elif fn.dot(up_n) < -0.70:
            bot_v_idx.update(poly.vertices)

    top_pts = np.array([[wpts[i].x, wpts[i].y, wpts[i].z] for i in sorted(top_v_idx)], dtype=np.float64)
    if len(top_pts) < 3:
        top_pts = all_arr

    ctr = top_pts.mean(axis=0)
    centered = top_pts - ctr
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    plane_n = vh[-1]
    if plane_n[2] < 0.0:
        plane_n = -plane_n
    dists = np.abs(centered @ plane_n)
    flatness_m = float(dists.max())
    tilt_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(plane_n[2])))))

    top_proj = float(np.median(top_pts @ plane_n))
    if bot_v_idx:
        bot_pts = np.array([[wpts[i].x, wpts[i].y, wpts[i].z] for i in sorted(bot_v_idx)], dtype=np.float64)
        bot_proj = float(np.median(bot_pts @ plane_n))
    else:
        bot_proj = float(np.min(all_arr @ plane_n))
    thickness_m = top_proj - bot_proj

    radii = np.hypot(top_pts[:, 0], top_pts[:, 1])
    r_min = float(radii.min())
    r_max_top = float(radii.max())
    r_all_max = float(np.hypot(all_arr[:, 0], all_arr[:, 1]).max())

    r_span = max(r_max_top - r_min, 1e-4)
    bend_mask = radii >= r_max_top - 0.25 * r_span
    lip_mask = radii <= r_min + 0.30 * r_span
    bend_r_m = float(np.mean(radii[bend_mask]))
    lip_r_m = float(np.mean(radii[lip_mask]))
    lip_z_max = float(top_pts[:, 2].max())

    theta_mid = math.atan2(float(ctr[1]), float(ctr[0])) % math.tau
    tang = np.array([-math.sin(theta_mid), math.cos(theta_mid)])
    t_proj = top_pts[:, :2] @ tang
    width_m = float(t_proj.max() - t_proj.min())

    rad_dir = np.array([math.cos(theta_mid), math.sin(theta_mid)])
    outward_tilt = bool(float(plane_n[:2] @ rad_dir) > 0.0)

    # Outer top boundary edges (for low plate levelness and max outer edge length <= 1.5 m).
    # Extract boundary edges of the top surface only!
    edge_cnt = defaultdict(int)
    for poly in m.polygons:
        fn = (nrm_mat @ poly.normal).normalized()
        if fn.dot(up_n) <= 0.70:
            continue
        vs = list(poly.vertices)
        for i in range(len(vs)):
            a, b = vs[i], vs[(i + 1) % len(vs)]
            edge_cnt[(min(a, b), max(a, b))] += 1
    top_bnd_edges = [e for e, c in edge_cnt.items() if c == 1]

    # Identify outer-facing boundary edges (whose midpoint sits on the outside of the plate
    # or whose lowest-Z edge sits near ground for low plates).
    outer_edge_z_max = 0.0
    outer_edge_len_max = 0.0
    outer_edge_found = False
    # For low plates: outer edge is the edge(s) furthest out radially (average radius in top 35% of radial span
    # and roughly tangential, i.e., |dr| < 0.75 * edge_len) OR lowest-Z edge (near Z=0)!
    # Even simpler and exact: any top boundary edge whose outward 2D normal points away from the crater
    # (dot(edge_out_2d, radial) > 0.45)!
    top_ctr2 = ctr[:2]
    for a, b in top_bnd_edges:
        pa, pb = wpts[a], wpts[b]
        mid2 = np.array([0.5 * (pa.x + pb.x), 0.5 * (pa.y + pb.y)])
        d2 = np.array([pb.x - pa.x, pb.y - pa.y])
        elen = float(math.hypot(d2[0], d2[1]))
        if elen < 0.15:  # sides of edge notches and knocked-off corners (5..13 cm) are not the outer edge
            continue
        # Outward 2D normal pointing away from top_ctr2
        n2 = np.array([d2[1], -d2[0]]) / elen
        if float(n2 @ (mid2 - top_ctr2)) < 0.0:
            n2 = -n2
        rad_m = mid2 / max(math.hypot(mid2[0], mid2[1]), 1e-6)
        ra = math.hypot(pa.x, pa.y)
        rb = math.hypot(pb.x, pb.y)
        # True outer edge faces outward (within ~48 deg of radial) and both endpoints sit outside inner bend!
        if float(n2 @ rad_m) > 0.66 and min(ra, rb) > r_min + 0.25 * r_span:
            outer_edge_found = True
            outer_edge_len_max = max(outer_edge_len_max, elen)
            outer_edge_z_max = max(outer_edge_z_max, abs(pa.z), abs(pb.z))
    if not outer_edge_found:
        outer_edge_z_max = float(np.min(np.abs(top_pts[bend_mask, 2])))

    return {
        'obj': obj,
        'name': obj.name,
        'group': plate_group_key(obj.name),
        'flatness_m': flatness_m,
        'tilt_deg': tilt_deg,
        'plane_n': plane_n,
        'plane_ctr': ctr,
        'top_pts': top_pts,
        'top_area': top_area,
        'thickness_m': thickness_m,
        'width_m': width_m,
        'bend_r_m': bend_r_m,
        'lip_r_m': lip_r_m,
        'r_min_top': r_min,
        'r_max_top': r_max_top,
        'lip_z_max': lip_z_max,
        'theta_mid': theta_mid,
        'r_max': r_all_max,
        'outward_tilt': outward_tilt,
        'outer_edge_z_max': outer_edge_z_max,
        'outer_edge_len_max': outer_edge_len_max,
    }


def measure_split_group_break(pieces):
    """Measure actual 3D misalignment (plane step or tilt difference) between pieces of a split plate."""
    best_step = 0.0
    best_tilt_diff = 0.0
    for i in range(len(pieces)):
        for j in range(i + 1, len(pieces)):
            pa, pb = pieces[i], pieces[j]
            best_tilt_diff = max(best_tilt_diff, abs(pa['tilt_deg'] - pb['tilt_deg']))
            # Measure normal offset between the closest pair of top vertices on pieces a and b!
            pts_a = pa['top_pts']
            pts_b = pb['top_pts']
            diff = pts_a[:, None, :] - pts_b[None, :, :]
            d2 = np.sum(diff * diff, axis=-1)
            ia, ib = np.unravel_index(int(np.argmin(d2)), d2.shape)
            # Orthogonal step between piece b's closest vertex and piece a's top plane
            step_ab = abs(float((pts_b[ib] - pa['plane_ctr']) @ pa['plane_n']))
            step_ba = abs(float((pts_a[ia] - pb['plane_ctr']) @ pb['plane_n']))
            best_step = max(best_step, step_ab, step_ba)
    return best_step, best_tilt_diff


def aggregate_steep_group(gname, pieces):
    """Combine 1..3 pieces of a steep plate sector into sector-level metrics."""
    all_top = np.concatenate([p['top_pts'] for p in pieces], axis=0)
    radii = np.hypot(all_top[:, 0], all_top[:, 1])
    r_min = float(radii.min())
    r_max = float(radii.max())
    r_span = max(r_max - r_min, 1e-4)
    bend_r_m = float(np.mean(radii[radii >= r_max - 0.22 * r_span]))
    lip_r_m = float(np.mean(radii[radii <= r_min + 0.24 * r_span]))
    ctr = all_top.mean(axis=0)
    theta_mid = math.atan2(float(ctr[1]), float(ctr[0])) % math.tau
    tang = np.array([-math.sin(theta_mid), math.cos(theta_mid)])
    t_proj = all_top[:, :2] @ tang
    width_m = float(t_proj.max() - t_proj.min())
    area_sum = sum(p['top_area'] for p in pieces)
    tilt_deg = sum(p['tilt_deg'] * p['top_area'] for p in pieces) / max(area_sum, 1e-6)
    lip_z_max = max(p['lip_z_max'] for p in pieces)
    all_outward = all(p['outward_tilt'] for p in pieces)
    return {
        'name': gname,
        'n_pieces': len(pieces),
        'pieces': pieces,
        'bend_r_m': bend_r_m,
        'lip_r_m': lip_r_m,
        'lip_z_max': lip_z_max,
        'width_m': width_m,
        'tilt_deg': tilt_deg,
        'theta_mid': theta_mid,
        'outward_tilt': all_outward,
    }


def measure_spilled_earth(earth_bvh, steep_bvh, steep_objs):
    """Measure tongues of earth lying ON TOP of steep plates and bare steep-plate fraction."""
    # Dense polar sampling over steep-plate footprint (360 deg x 40 radial rings from 4.35..6.35 m).
    n_a, n_r = 360, 40
    rs = np.linspace(4.35, 6.35, n_r)
    bare_cnt = 0
    cov_grid = np.zeros((n_a, n_r), dtype=bool)
    steep_grid = np.zeros((n_a, n_r), dtype=bool)

    for ia in range(n_a):
        ang = math.radians(ia)
        ca, sa = math.cos(ang), math.sin(ang)
        for ir, r in enumerate(rs):
            x, y = r * ca, r * sa
            loc_s, _, _, _ = steep_bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
            if loc_s is None:
                continue
            steep_grid[ia, ir] = True
            loc_e, _, _, _ = earth_bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
            if loc_e is not None and loc_e.z > loc_s.z + 0.015:
                cov_grid[ia, ir] = True
            else:
                bare_cnt += 1

    total_steep_cells = int(steep_grid.sum())
    bare_frac = bare_cnt / max(total_steep_cells, 1)

    # Cluster covered cells into connected tongues (wrap-around in azimuth).
    seen = np.zeros_like(cov_grid)
    tongues = []
    for ia in range(n_a):
        for ir in range(n_r):
            if not cov_grid[ia, ir] or seen[ia, ir]:
                continue
            q = deque([(ia, ir)])
            seen[ia, ir] = True
            cells = []
            while q:
                ua, ur = q.popleft()
                cells.append((ua, ur))
                for da, dr in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    va = (ua + da) % n_a
                    vr = ur + dr
                    if 0 <= vr < n_r and cov_grid[va, vr] and not seen[va, vr]:
                        seen[va, vr] = True
                        q.append((va, vr))
            if len(cells) < 12:
                continue
            # Unwrap azimuths & compute tangential width at mean radius
            angs_rad = np.array([math.radians(c[0]) for c in cells])
            a0 = angs_rad[0]
            rel = (angs_rad - a0 + math.pi) % math.tau - math.pi
            mean_r = float(np.mean([rs[c[1]] for c in cells]))
            width_m = float((rel.max() - rel.min()) * mean_r)
            rad_span = float(max(rs[c[1]] for c in cells) - min(rs[c[1]] for c in cells))
            if width_m >= 0.25 and rad_span >= 0.15:
                tongues.append((width_m, rad_span, len(cells)))
    return tongues, bare_frac


def main():
    a = A.load()
    opt = A.args()[1:]
    blend_path = Path(opt[0]) if len(opt) >= 1 else a.model
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))

    bad = []

    def check(cond, label, measured, limit):
        status = 'PASS' if cond else 'FAIL'
        print(f'{status} {label}: measured={measured} | limit={limit}')
        if not cond:
            bad.append(f'{label}: {measured} (limit {limit})')

    col = bpy.data.collections.get(a.collection)
    objs = [o for o in (col.all_objects if col else []) if o.type == 'MESH']
    earth_obj = next((o for o in objs if o.name == a.body), None)
    sheet_obj = next((o for o in objs if o.name == 'pavement_sheet'), None)
    crater_objs = [o for o in objs if o != sheet_obj]
    steep_objs = sorted([o for o in crater_objs if o.name.startswith('plate_steep_')], key=lambda o: o.name)
    low_objs = sorted([o for o in crater_objs if o.name.startswith('plate_low_')], key=lambda o: o.name)
    debris_objs = sorted([o for o in crater_objs if o.name.startswith('debris')], key=lambda o: o.name)

    check(earth_obj is not None, 'earth_mesh_present', earth_obj.name if earth_obj else 'None', f'object "{a.body}"')
    if earth_obj is None:
        print('PAVEMENT RESULT FAIL (missing earth)')
        sys.exit(1)

    # 1. Triangle budget: <= 6,500 excl. sheet, <= 6,650 with sheet (sheet <= 150)
    tri_by_group = {'earth': 0, 'plates_steep': 0, 'plates_low': 0, 'debris': 0, 'sheet': 0}
    crater_tris = 0
    for o in objs:
        o.data.calc_loop_triangles()
        nt = len(o.data.loop_triangles)
        if o == sheet_obj:
            tri_by_group['sheet'] += nt
        else:
            crater_tris += nt
            if o == earth_obj:
                tri_by_group['earth'] += nt
            elif o in steep_objs:
                tri_by_group['plates_steep'] += nt
            elif o in low_objs:
                tri_by_group['plates_low'] += nt
            elif o in debris_objs:
                tri_by_group['debris'] += nt
    total_with_sheet = crater_tris + tri_by_group['sheet']
    check(
        2000 <= crater_tris <= 6500 and total_with_sheet <= 6650 and tri_by_group['sheet'] <= 150,
        'lod0_triangles',
        f'{crater_tris} + sheet {tri_by_group["sheet"]} = {total_with_sheet} '
        f'(earth={tri_by_group["earth"]}, steep={tri_by_group["plates_steep"]}, '
        f'low={tri_by_group["plates_low"]}, debris={tri_by_group["debris"]})',
        '<= 6500 excl. sheet, <= 6650 total, sheet <= 150',
    )

    # 1b. Approved-shape preservation (Ticket 10): steep plates & lip <= 0.02 m, earth <= 0.15 m
    approved_path = a.reviews / 'approved-shape' / 'model.blend'
    if approved_path.is_file() and blend_path == a.model:
        with bpy.data.libraries.load(str(approved_path), link=False) as (df, dt):
            dt.objects = [n for n in df.objects if n == a.body or n.startswith('plate_steep_')]
        app_objs = [o for o in dt.objects if o is not None and o.type == 'MESH']
        app_earth = [o for o in app_objs if o.name.startswith(a.body)]
        app_steep = [o for o in app_objs if o.name.startswith('plate_steep_')]
        if app_steep and steep_objs:
            app_steep_bvh = build_combined_bvh(app_steep)
            max_steep_drift = 0.0
            for o in steep_objs:
                mat = o.matrix_world
                nmat = mat.to_3x3().inverted().transposed()
                # Check top-surface vertices (Point 3: 0.02 m holds for plate surfaces, not inward edge notches!)
                all_arr = np.array([[ (mat @ v.co).x, (mat @ v.co).y, (mat @ v.co).z ] for v in o.data.vertices], dtype=np.float64)
                _, _, vh = np.linalg.svd(all_arr - all_arr.mean(axis=0), full_matrices=False)
                tn = vh[-1] if vh[-1][2] >= 0 else -vh[-1]
                up_n = Vector((float(tn[0]), float(tn[1]), float(tn[2]))).normalized()
                top_v = set()
                for poly in o.data.polygons:
                    if (nmat @ poly.normal).normalized().dot(up_n) > 0.70:
                        top_v.update(poly.vertices)
                for vi in top_v:
                    _, _, _, d = app_steep_bvh.find_nearest(mat @ o.data.vertices[vi].co)
                    if d is not None and d > max_steep_drift:
                        max_steep_drift = float(d)
            check(max_steep_drift <= 0.020, 'approved_shape_steep_plates',
                  f'max_drift={max_steep_drift:.4f} m', '<= 0.020 m from approved-shape (plate surfaces)')
        if app_earth:
            app_earth_bvh = build_combined_bvh(app_earth)
            max_earth_drift = 0.0
            emat = earth_obj.matrix_world
            for v in earth_obj.data.vertices:
                p = emat @ v.co
                if p.z < -0.05:
                    continue
                _, _, _, d = app_earth_bvh.find_nearest(p)
                if d is not None and d > max_earth_drift:
                    max_earth_drift = float(d)
            check(max_earth_drift <= 0.150, 'approved_shape_earth',
                  f'max_drift={max_earth_drift:.4f} m', '<= 0.150 m from approved-shape')
        for o in app_objs:
            bpy.data.objects.remove(o, do_unlink=True)

    # 2. Measure every plate piece directly from finished geometry
    steep_pieces = [measure_plate_piece(o) for o in steep_objs]
    low_pieces = [measure_plate_piece(o) for o in low_objs]
    low_pieces.sort(key=lambda d: d['theta_mid'])

    # Group steep pieces by sector plate (plate_steep_XX[_a/_b/_c])
    groups_map = defaultdict(list)
    for p in steep_pieces:
        groups_map[p['group']].append(p)
    steep_m = [aggregate_steep_group(g, ps) for g, ps in sorted(groups_map.items())]
    steep_m.sort(key=lambda d: d['theta_mid'])

    # Steep plate count (11..16)
    n_steep = len(steep_m)
    check(11 <= n_steep <= 16, 'steep_plate_count', f'{n_steep} ({len(steep_pieces)} pieces)', '11..16')

    # NEW: Split plates (5..8 steep plates broken across into 2..3 misaligned pieces with step 0.05..0.20 m or tilt diff)
    split_groups = [g for g in steep_m if 2 <= g['n_pieces'] <= 3]
    valid_splits = 0
    split_details = []
    for g in split_groups:
        step_m, tdiff = measure_split_group_break(g['pieces'])
        split_details.append((g['name'], g['n_pieces'], round(step_m, 3), round(tdiff, 1)))
        if (0.045 <= step_m <= 0.22) or (tdiff >= 3.0):
            valid_splits += 1
    check(
        5 <= valid_splits <= 8,
        'split_plate_count',
        f'{valid_splits} shifted splits (details={split_details[:4]}...)' if len(split_details) > 4 else f'{valid_splits} shifted splits ({split_details})',
        '5..8 steep plates split into 2..3 shifted pieces (step 0.05..0.20 m or tilt diff)',
    )

    if steep_m:
        # Bend (foot of steep plates): 5.6..6.4 m, wandering, ~12 m across on average
        bend_rs = np.array([d['bend_r_m'] for d in steep_m])
        bend_mean_d = float(2.0 * bend_rs.mean())
        bend_wander = float(bend_rs.max() - bend_rs.min())
        check(
            float(bend_rs.min()) >= 5.55 and float(bend_rs.max()) <= 6.45,
            'bend_radius_range',
            f'{bend_rs.min():.3f}..{bend_rs.max():.3f} m',
            '5.55..6.45 m (brief 5.6..6.4 m)',
        )
        check(11.60 <= bend_mean_d <= 12.40, 'bend_diameter_mean', f'{bend_mean_d:.3f} m', '11.60..12.40 m (avg 12 m)')
        check(bend_wander >= 0.35, 'bend_wander', f'{bend_wander:.3f} m', '>= 0.35 m')

        # Lip radius (4.4..5.1 m) + NEW non-circular lip wander (some plates short, others stick out!)
        lip_rs = np.array([d['lip_r_m'] for d in steep_m])
        lip_wander = float(lip_rs.max() - lip_rs.min())
        check(
            float(lip_rs.min()) >= 4.38 and float(lip_rs.max()) <= 5.12,
            'lip_radius_range',
            f'{lip_rs.min():.3f}..{lip_rs.max():.3f} m',
            '4.38..5.12 m (brief 4.4..5.1 m)',
        )
        check(lip_wander >= 0.50, 'lip_radius_wander', f'{lip_wander:.3f} m', '>= 0.50 m (not a neat circle)')

        # Lip height: 0.55..1.05 m (mean ~0.80 m), 1..2 tall plates up to 1.2 m, neighbors differ
        lip_zs = np.array([d['lip_z_max'] for d in steep_m])
        n_tall = int(np.sum((lip_zs > 1.05) & (lip_zs <= 1.23)))
        n_over = int(np.sum(lip_zs > 1.23))
        z_mean = float(lip_zs.mean())
        z_std = float(lip_zs.std())
        z_span = float(lip_zs.max() - lip_zs.min())
        z_nbr_mean = float(np.mean([abs(steep_m[i]['lip_z_max'] - steep_m[(i + 1) % n_steep]['lip_z_max']) for i in range(n_steep)]))

        check(
            float(lip_zs.min()) >= 0.54 and n_over == 0 and 1 <= n_tall <= 2,
            'lip_height_range_and_tall',
            f'{lip_zs.min():.3f}..{lip_zs.max():.3f} m (1.05..1.23m tall={n_tall}, >1.23m={n_over})',
            '0.55..1.05 m + 1..2 plates up to 1.20 m',
        )
        check(0.72 <= z_mean <= 0.90, 'lip_height_mean', f'{z_mean:.3f} m', '0.72..0.90 m (target ~0.80 m)')
        check(
            z_std >= 0.08 and z_span >= 0.30 and z_nbr_mean >= 0.06,
            'lip_height_variation',
            f'std={z_std:.3f} m, span={z_span:.3f} m, mean_nbr_diff={z_nbr_mean:.3f} m',
            'std >= 0.08 m, span >= 0.30 m, mean_nbr_diff >= 0.06 m',
        )

        # Steep plate width (1.0..3.0 m) & irregularity
        widths = np.array([d['width_m'] for d in steep_m])
        w_ratio = float(widths.max() / max(widths.min(), 1e-4))
        check(
            float(widths.min()) >= 0.98 and float(widths.max()) <= 3.05,
            'steep_plate_width',
            f'{widths.min():.2f}..{widths.max():.2f} m',
            '1.0..3.0 m',
        )
        check(w_ratio >= 1.50, 'steep_plate_width_variety', f'max/min={w_ratio:.2f}', '>= 1.50 (no even petals)')

        # Steep plate tilt (20..45 deg outward, varied between neighbors!)
        piece_tilts = np.array([p['tilt_deg'] for p in steep_pieces])
        group_tilts = np.array([d['tilt_deg'] for d in steep_m])
        all_outward = all(p['outward_tilt'] for p in steep_pieces)
        t_std = float(group_tilts.std())
        t_span = float(group_tilts.max() - group_tilts.min())
        t_nbr_mean = float(np.mean([abs(steep_m[i]['tilt_deg'] - steep_m[(i + 1) % n_steep]['tilt_deg']) for i in range(n_steep)]))
        check(
            all_outward and float(piece_tilts.min()) >= 19.5 and float(piece_tilts.max()) <= 45.5,
            'steep_plate_tilt_range',
            f'{piece_tilts.min():.1f}..{piece_tilts.max():.1f} deg (all_outward={all_outward})',
            '20..45 deg outward',
        )
        check(
            t_std >= 4.0 and t_span >= 14.0 and t_nbr_mean >= 3.5,
            'steep_plate_tilt_variation',
            f'std={t_std:.1f} deg, span={t_span:.1f} deg, mean_nbr_diff={t_nbr_mean:.1f} deg',
            'std >= 4.0 deg, span >= 14.0 deg, mean_nbr_diff >= 3.5 deg',
        )

        harm_z = harmonic_dominance(lip_zs)
        harm_t = harmonic_dominance(group_tilts)
        check(
            max(harm_z, harm_t) <= 0.55,
            'no_regular_star_or_flower',
            f'harm_z={harm_z:.2f}, harm_tilt={harm_t:.2f}',
            '<= 0.55',
        )

    # 3. Plate flatness (<= 0.03 m) and thickness (0.20..0.28 m) across ALL plate pieces!
    all_pieces = steep_pieces + low_pieces
    if all_pieces:
        worst_flat = max(all_pieces, key=lambda d: d['flatness_m'])
        check(
            worst_flat['flatness_m'] <= 0.030,
            'plate_flatness_max',
            f'{worst_flat["flatness_m"]:.4f} m ({worst_flat["name"]})',
            '<= 0.030 m (every plate)',
        )
        thicks = [d['thickness_m'] for d in all_pieces]
        check(
            min(thicks) >= 0.195 and max(thicks) <= 0.285,
            'plate_thickness',
            f'{min(thicks):.3f}..{max(thicks):.3f} m',
            '0.20..0.28 m',
        )

    # 4. UPDATED Low plates (8..14, tilt 2..8 deg, inner edge 0.08..0.20 m, outer edge level Z~0 no step,
    #    depth 0.4..1.6 m from bend, reach <= 7.6 m, no two neighbors same depth, outer edge <= 1.5 m, not closed ring!)
    n_low = len(low_pieces)
    check(8 <= n_low <= 14, 'low_plate_count', f'{n_low}', '8..14')
    if low_pieces:
        l_tilts = [d['tilt_deg'] for d in low_pieces]
        l_heights = [d['lip_z_max'] for d in low_pieces]
        l_rmax = max(d['r_max'] for d in low_pieces)
        l_depths = [d['r_max_top'] - d['r_min_top'] for d in low_pieces]
        l_outer_z = max(d['outer_edge_z_max'] for d in low_pieces)
        l_outer_len = max(d['outer_edge_len_max'] for d in low_pieces)

        # Adjacent low plates (angular separation < 32 deg) must NOT have the same radial depth!
        min_adj_dd = 9.0
        n_adj_pairs = 0
        for i in range(n_low):
            j = (i + 1) % n_low
            da = abs((low_pieces[j]['theta_mid'] - low_pieces[i]['theta_mid'] + math.pi) % math.tau - math.pi)
            if math.degrees(da) < 35.0:
                n_adj_pairs += 1
                min_adj_dd = min(min_adj_dd, abs(l_depths[i] - l_depths[j]))
        if n_adj_pairs == 0:
            min_adj_dd = float(np.std(l_depths))

        low_bvh = build_combined_bvh(low_objs)
        cov = np.zeros(360, dtype=bool)
        for deg in range(360):
            ang = math.radians(deg)
            ca, sa = math.cos(ang), math.sin(ang)
            for rr in np.linspace(5.8, 7.6, 10):
                loc, _, _, _ = low_bvh.ray_cast(Vector((rr * ca, rr * sa, 4.0)), Vector((0.0, 0.0, -1.0)), 8.0)
                if loc is not None:
                    cov[deg] = True
                    break
        low_cov_deg = int(cov.sum())

        check(
            min(l_tilts) >= 1.8 and max(l_tilts) <= 8.2,
            'low_plate_tilt',
            f'{min(l_tilts):.2f}..{max(l_tilts):.2f} deg',
            '2..8 deg',
        )
        check(
            min(l_heights) >= 0.078 and max(l_heights) <= 0.205,
            'low_plate_height',
            f'{min(l_heights):.3f}..{max(l_heights):.3f} m',
            '0.08..0.20 m',
        )
        check(
            l_outer_z <= 0.018,
            'low_plate_outer_level',
            f'max_outer_edge_|z|={l_outer_z:.4f} m',
            '<= 0.018 m (outer edge level with runway, no step)',
        )
        check(
            min(l_depths) >= 0.38 and max(l_depths) <= 1.65 and l_rmax <= 7.62,
            'low_plate_depth_and_reach',
            f'depth={min(l_depths):.2f}..{max(l_depths):.2f} m, max_r={l_rmax:.3f} m',
            'depth 0.40..1.60 m, max_r <= 7.60 m',
        )
        check(
            min_adj_dd >= 0.08 and l_outer_len <= 1.52,
            'low_plate_uneven_wedges',
            f'min_adj_depth_diff={min_adj_dd:.3f} m ({n_adj_pairs} pairs), max_outer_edge={l_outer_len:.3f} m',
            'adj_depth_diff >= 0.08 m, outer_edge <= 1.50 m',
        )
        check(low_cov_deg <= 280, 'low_plates_not_closed_ring', f'{low_cov_deg} deg covered', '<= 280 deg (< 360)')

    # 5. Notches & NEW Spilled Earth Tongues
    steep_bvh = build_combined_bvh(steep_objs) if steep_objs else None
    earth_bvh = build_combined_bvh([earth_obj])
    solid_bvh = build_combined_bvh([earth_obj, *steep_objs])

    if steep_bvh is not None:
        tongues, bare_frac = measure_spilled_earth(earth_bvh, steep_bvh, steep_objs)
        t_widths = [round(t[0], 2) for t in tongues]
        widths_ok = bool(tongues) and all(0.45 <= t[0] <= 1.60 for t in tongues)
        check(
            3 <= len(tongues) <= 5 and widths_ok and bare_frac >= 0.65,
            'spilled_earth_tongues',
            f'{len(tongues)} tongues (widths={t_widths} m), bare_steep={bare_frac:.1%}',
            '3..5 tongues (0.5..1.5 m wide), >= 65% steep plate tops bare',
        )

    ang_has_steep = np.zeros(360, dtype=bool)
    if steep_bvh is not None:
        for deg in range(360):
            ang = math.radians(deg)
            ca, sa = math.cos(ang), math.sin(ang)
            for r in np.linspace(4.4, 6.2, 19):
                loc, _, _, _ = steep_bvh.ray_cast(Vector((r * ca, r * sa, 4.0)), Vector((0.0, 0.0, -1.0)), 8.0)
                if loc is not None:
                    ang_has_steep[deg] = True
                    break

    notches = []
    vis = np.zeros(360, dtype=bool)
    for d in range(360):
        if ang_has_steep[d] or vis[d]:
            continue
        run = []
        j = d
        while not ang_has_steep[j] and not vis[j]:
            vis[j] = True
            run.append(j)
            j = (j + 1) % 360
        if d == 0:
            j = 359
            while not ang_has_steep[j] and not vis[j]:
                vis[j] = True
                run.insert(0, j)
                j -= 1
        if len(run) >= 10:
            notches.append(run)

    check(2 <= len(notches) <= 4, 'notch_count', f'{len(notches)} (widths={[len(r) for r in notches]} deg)', '2..4')

    min_notch_edge = 9.0
    for run in notches:
        for deg in run:
            ang = math.radians(deg)
            ca, sa = math.cos(ang), math.sin(ang)
            best_z = -9.0
            for r in np.linspace(3.8, 5.8, 25):
                loc, _, _, _ = solid_bvh.ray_cast(Vector((r * ca, r * sa, 4.0)), Vector((0.0, 0.0, -1.0)), 8.0)
                if loc is not None and loc.z > best_z:
                    best_z = float(loc.z)
            if best_z < min_notch_edge:
                min_notch_edge = best_z
    if not notches:
        min_notch_edge = 0.0
    check(min_notch_edge >= 0.45, 'notch_solid_edge_height', f'min={min_notch_edge:.3f} m', '>= 0.45 m')

    # 6. Floor: 0.15 m lowest, flat ONLY within 1.0 m of centre, rising continuously without a break!
    def ring_mean_z(radius, n_samples=72):
        vals = []
        for k in range(n_samples):
            a_k = math.tau * k / n_samples
            loc, _, _, _ = earth_bvh.ray_cast(Vector((radius * math.cos(a_k), radius * math.sin(a_k), 4.0)), Vector((0.0, 0.0, -1.0)), 8.0)
            if loc is not None:
                vals.append(float(loc.z))
        return vals

    floor_zs = []
    for r in (0.0, 0.45, 0.95):
        floor_zs.extend(ring_mean_z(r, 1 if r == 0 else 36))
    floor_min = min(floor_zs) if floor_zs else -9.0
    floor_mean = float(np.mean(floor_zs)) if floor_zs else -9.0
    floor_span_1m = (max(floor_zs) - floor_min) if floor_zs else 9.0
    check(0.13 <= floor_min <= 0.18, 'floor_height_min', f'{floor_min:.3f} m (mean={floor_mean:.3f} m)', '0.13..0.18 m (target 0.15 m)')

    z20 = float(np.mean(ring_mean_z(2.0)))
    z28 = float(np.mean(ring_mean_z(2.8)))
    z36 = float(np.mean(ring_mean_z(3.6)))
    check(
        floor_span_1m <= 0.06 and (z20 - floor_mean) >= 0.055 and (z28 - z20) >= 0.065 and (z36 - z28) >= 0.075,
        'floor_bowl_rises_past_1m',
        f'span<=1m={floor_span_1m:.3f}, z@<=1m={floor_mean:.3f}, @2.0m={z20:.3f}, @2.8m={z28:.3f}, @3.6m={z36:.3f}',
        'flat within 1m (<=0.06m), then rising (>= +0.055 / +0.065 / +0.075 m)',
    )

    # 7. Below ground (-0.5 m all around) + Origin centered + NO open gap round the solid edge!
    earth_mat = earth_obj.matrix_world
    earth_pts = [earth_mat @ v.co for v in earth_obj.data.vertices]
    skirt_bins = [[] for _ in range(72)]
    toe_pts = []
    for p in earth_pts:
        r = math.hypot(p.x, p.y)
        if r > 4.0:
            b = int((math.atan2(p.y, p.x) % math.tau) / math.tau * 72) % 72
            skirt_bins[b].append(p.z)
            if abs(p.z) < 0.05:
                toe_pts.append((p.x, p.y))
    worst_skirt = max(min(vals) if vals else 9.0 for vals in skirt_bins)
    check(worst_skirt <= -0.49, 'skirt_below_ground', f'shallowest_sector={worst_skirt:.3f} m', '<= -0.49 m (all 72 sectors)')

    if toe_pts:
        tp = np.array(toe_pts)
        origin_off = float(math.hypot(tp[:, 0].mean(), tp[:, 1].mean()))
    else:
        origin_off = 9.0
    check(origin_off <= 0.40, 'origin_centered', f'offset={origin_off:.3f} m', '<= 0.40 m')

    horiz_leaks = 0
    for deg in range(0, 360, 2):
        ang = math.radians(deg)
        ca, sa = math.cos(ang), math.sin(ang)
        ray_dir = Vector((-ca, -sa, 0.0))
        for zh in (-0.35, -0.15, 0.05, 0.18, 0.30, 0.42):
            orig = Vector((10.0 * ca, 10.0 * sa, zh))
            loc, _, _, _ = solid_bvh.ray_cast(orig, ray_dir, 6.8)
            if loc is None:
                horiz_leaks += 1
    low_edge_degs = 0
    min_solid_edge_z = 9.0
    for deg in range(360):
        ang = math.radians(deg)
        ca, sa = math.cos(ang), math.sin(ang)
        best_z = -9.0
        for r in np.linspace(3.8, 6.2, 25):
            loc, _, _, _ = solid_bvh.ray_cast(Vector((r * ca, r * sa, 4.0)), Vector((0.0, 0.0, -1.0)), 8.0)
            if loc is not None and loc.z > best_z:
                best_z = float(loc.z)
        min_solid_edge_z = min(min_solid_edge_z, best_z)
        if best_z < 0.45:
            low_edge_degs += 1
    ebm = bmesh.new()
    ebm.from_mesh(earth_obj.data)
    ebm.transform(earth_mat)
    boundary_edges = [e for e in ebm.edges if len(e.link_faces) == 1]
    bad_boundary = sum(1 for e in boundary_edges if e.verts[0].co.z > -0.45 or e.verts[1].co.z > -0.45)
    ebm.free()

    check(
        horiz_leaks == 0 and low_edge_degs == 0 and bad_boundary == 0,
        'no_open_gap_solid_edge',
        f'horiz_leaks={horiz_leaks}, low_edge_degs={low_edge_degs} (min_z={min_solid_edge_z:.3f} m), upper_boundary_edges={bad_boundary}',
        '0 leaks, 0 low_edge_degs (>=0.45m), 0 upper_boundary_edges',
    )

    # 8. UPDATED Loose broken pieces (60..110, grouped, flat broken slab chunks — NOT pyramids!,
    #    0.08..0.60 m + 2..4 slid large 0.60..1.20 m inside, reach to 8.5 m, NONE floating!)
    sup_bvh = build_combined_bvh([earth_obj, *steep_objs, *low_objs])
    islands = []
    for o in debris_objs:
        islands.extend(mesh_islands_full(o))
    n_debris = len(islands)
    check(60 <= n_debris <= 110, 'debris_count', f'{n_debris}', '60..110')

    reg_sizes = []
    big_inside = []
    big_outside = []
    radii_all = []
    centers_xy = []
    flat_ratios = []
    hw_ratios = []
    n_inside = 0
    n_outside = 0
    floating = 0
    worst_gap = -9.0

    for pts, tris in islands:
        arr = np.array([[p.x, p.y, p.z] for p in pts], dtype=np.float64)
        xy = arr[:, :2]
        dxy = xy[:, None, :] - xy[None, :, :]
        size = float(np.sqrt(np.sum(dxy * dxy, axis=-1)).max())
        ctr = arr.mean(axis=0)
        rc = math.hypot(ctr[0], ctr[1])
        radii_all.append(rc)
        centers_xy.append((ctr[0], ctr[1], size))
        if rc < 4.5:
            n_inside += 1
        elif rc > 5.8:
            n_outside += 1

        if size > 0.605:
            if rc < 4.5:
                big_inside.append(size)
            else:
                big_outside.append(size)
        else:
            reg_sizes.append(size)

        # Flat broken-slab chunk check (NOT tapered pyramids!):
        # Compare top-face area vs bottom-face area along the chunk's thin normal!
        _, _, vh_c = np.linalg.svd(arr - ctr, full_matrices=False)
        tn = vh_c[-1]
        if tn[2] < 0:
            tn = -tn
        projs = (arr - ctr) @ tn
        thick_c = float(projs.max() - projs.min())
        hw_ratios.append(thick_c / max(size, 1e-4))
        top_a, bot_a = 0.0, 0.0
        for p0, p1, p2 in tris:
            cr = (p1 - p0).cross(p2 - p0)
            ar = 0.5 * cr.length
            if ar < 1e-8:
                continue
            fn = cr / (2.0 * ar)
            dot = float(fn.x * tn[0] + fn.y * tn[1] + fn.z * tn[2])
            if dot > 0.65:
                top_a += ar
            elif dot < -0.65:
                bot_a += ar
        if max(top_a, bot_a) > 1e-6:
            flat_ratios.append(min(top_a, bot_a) / max(top_a, bot_a))

        # Floating check
        low_pt = arr[int(np.argmin(arr[:, 2]))]
        loc, _, _, _ = sup_bvh.ray_cast(Vector((low_pt[0], low_pt[1], 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        sup_z = float(loc.z) if loc is not None else 0.0
        gap = float(low_pt[2]) - sup_z
        if gap > worst_gap:
            worst_gap = gap
        if gap > 0.015:
            floating += 1

    # Grouping check: >= 72% of pieces sit in a tight group (nearest neighbor edge-to-edge <= 0.45 m)!
    grouped_cnt = 0
    for i, (x0, y0, w0) in enumerate(centers_xy):
        nn = min(
            (math.hypot(x0 - x1, y0 - y1) - 0.5 * (w0 + w1) for j, (x1, y1, w1) in enumerate(centers_xy) if j != i),
            default=99.0,
        )
        if nn <= 0.45:
            grouped_cnt += 1
    grouped_frac = grouped_cnt / max(n_debris, 1)

    if reg_sizes:
        check(
            min(reg_sizes) >= 0.078 and max(reg_sizes) <= 0.605,
            'debris_regular_size_range',
            f'{min(reg_sizes):.3f}..{max(reg_sizes):.3f} m ({len(reg_sizes)} pcs)',
            '0.08..0.60 m',
        )
    check(
        2 <= len(big_inside) <= 4 and (not big_inside or max(big_inside) <= 1.22) and len(big_outside) == 0,
        'debris_slid_large_inside',
        f'{len(big_inside)} inside ({[round(s, 2) for s in big_inside]} m), {len(big_outside)} outside',
        '2..4 bigger pieces (0.60..1.20 m) slid inside crater',
    )
    max_deb_r = max(radii_all) if radii_all else 0.0
    check(
        7.50 <= max_deb_r <= 8.58 and n_inside >= 12 and n_outside >= 18,
        'debris_distribution_and_reach',
        f'max_r={max_deb_r:.2f} m, inside={n_inside}, outside={n_outside}',
        'max_r 7.5..8.55 m, inside >= 12, outside >= 18',
    )
    check(
        grouped_frac >= 0.72,
        'debris_grouped',
        f'{grouped_frac:.1%} ({grouped_cnt}/{n_debris} within 0.45 m edge-to-edge of neighbor)',
        '>= 72% in groups (few single ones)',
    )
    med_flat = float(np.median(flat_ratios)) if flat_ratios else 0.0
    max_hw = float(max(hw_ratios)) if hw_ratios else 9.0
    check(
        med_flat >= 0.72 and max_hw <= 0.56,
        'debris_flat_chunk_shape',
        f'median_top_bot_ratio={med_flat:.2f}, max_H/W={max_hw:.2f}',
        'top/bot area ratio >= 0.72, max H/W <= 0.56 (flat broken slabs, no pyramids)',
    )
    check(
        floating == 0,
        'no_floating_debris',
        f'floating={floating}, worst_gap={worst_gap:+.4f} m',
        '0 floating (gap <= +0.015 m)',
    )

    print('PAVEMENT RESULT', f'FAIL {len(bad)}' if bad else 'PASS')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()

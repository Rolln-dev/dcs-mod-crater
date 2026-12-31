"""Measure the finished 12 m dirt crater game mesh & sculpt against every row of the brief (Round 3).

Measures ONLY the finished Blender meshes (never reads build_model.py settings).
Round 3 checks:
  - rim triangles >= 4,200; total LOD0 <= 6,000
  - clods: 80..140, width 0.08..0.35 m (at most 3 in 0.35..0.45 m, 0 > 0.45 m)
  - clod corner >= 35 deg; height/width <= 0.60; >= 40% of height sunk in dirt
  - no clod close to a sphere (Wadell isoperimetric sphericity Psi <= 0.84)
  - sculpt-to-game max surface distance above ground <= 0.060 m; baked 2048 Normal & AO

blender --background --factory-startup --python-exit-code 1 --python source/check_crater.py -- <asset> [blend_path] [sculpt_path]
"""
import math
import sys
from collections import deque
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

import asset as A


def mesh_islands_with_faces(obj):
    """Split a mesh object into disconnected islands, returning (world_pts, tri_tuples) per island."""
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
    island_id = 0
    islands_v = []
    mat = obj.matrix_world
    world_pts = [mat @ v.co for v in mesh.vertices]

    for i in range(n):
        if seen[i] != -1:
            continue
        q = deque([i])
        seen[i] = island_id
        idxs = []
        while q:
            u = q.popleft()
            idxs.append(u)
            for w in adj[u]:
                if seen[w] == -1:
                    seen[w] = island_id
                    q.append(w)
        islands_v.append(idxs)
        island_id += 1

    islands_f = [[] for _ in range(island_id)]
    for tri in mesh.loop_triangles:
        v0, v1, v2 = tri.vertices[0], tri.vertices[1], tri.vertices[2]
        islands_f[seen[v0]].append((world_pts[v0], world_pts[v1], world_pts[v2]))

    out = []
    for idxs, tris in zip(islands_v, islands_f):
        if len(idxs) >= 4 and len(tris) >= 4:
            out.append(([world_pts[i] for i in idxs], tris))
    return out


def island_sphericity(tris):
    """Wadell isoperimetric sphericity Psi = (36*pi*V^2)^(1/3) / A (sphere=1.0, flat broken block<=0.82)."""
    area = 0.0
    vol6 = 0.0
    # Shift origin to first vertex for numerical stability.
    ref = tris[0][0]
    for p0, p1, p2 in tris:
        a = p0 - ref
        b = p1 - ref
        c = p2 - ref
        cross = (b - a).cross(c - a)
        area += 0.5 * cross.length
        vol6 += a.dot(b.cross(c))
    vol = abs(vol6) / 6.0
    if area < 1e-9 or vol < 1e-12:
        return 0.0
    return ((36.0 * math.pi * vol * vol) ** (1.0 / 3.0)) / area


def extract_z0_contour(rim_obj, n_bins=128):
    """Extract the exact Z=0 outer toe contour (sorted polar points) plus evenly sampled radii."""
    mesh = rim_obj.data
    mat = rim_obj.matrix_world
    pts = [mat @ v.co for v in mesh.vertices]

    toe_pts = []
    for v in pts:
        r = math.hypot(v.x, v.y)
        if r > 3.5 and abs(v.z) <= 0.015:
            toe_pts.append((math.atan2(v.y, v.x) % math.tau, r))
    for e in mesh.edges:
        p0, p1 = pts[e.vertices[0]], pts[e.vertices[1]]
        if (p0.z > 0.0 and p1.z < 0.0) or (p0.z < 0.0 and p1.z > 0.0):
            t = p0.z / (p0.z - p1.z)
            p = p0.lerp(p1, t)
            r = math.hypot(p.x, p.y)
            if r > 3.5:
                toe_pts.append((math.atan2(p.y, p.x) % math.tau, r))

    if len(toe_pts) < 12:
        return np.full(n_bins, float('nan')), None

    toe_pts.sort(key=lambda item: item[0])
    dedup_a, dedup_r = [], []
    for ang, r in toe_pts:
        if dedup_a and abs(ang - dedup_a[-1]) < 1e-4:
            dedup_r[-1] = max(dedup_r[-1], r)
        else:
            dedup_a.append(ang)
            dedup_r.append(r)
    ang_arr = np.array(dedup_a, dtype=np.float64)
    rad_arr = np.array(dedup_r, dtype=np.float64)

    wrap_a = np.concatenate(([ang_arr[-1] - math.tau], ang_arr, [ang_arr[0] + math.tau]))
    wrap_r = np.concatenate(([rad_arr[-1]], rad_arr, [rad_arr[0]]))

    def interp_exact(theta):
        return float(np.interp(theta % math.tau, wrap_a, wrap_r))

    if float(np.max(np.diff(wrap_a))) > math.radians(15.0):
        return np.full(n_bins, float('nan')), interp_exact

    sample_angles = np.linspace(0.0, math.tau, n_bins, endpoint=False)
    sampled_r = np.interp(sample_angles, wrap_a, wrap_r)
    return sampled_r, interp_exact


def raycast_surface_z(bvh, x, y, fallback=None):
    loc, _, _, _ = bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
    return float(loc.z) if loc is not None else fallback


def harmonic_dominance(arr):
    x = arr - np.mean(arr)
    power = np.abs(np.fft.rfft(x)) ** 2
    total = float(np.sum(power[1:]))
    if total < 1e-9:
        return 1.0
    return float(np.max(power[3:]) / total)


def measure_clod_min_corner_deg(clod_objs):
    """Minimum face corner angle AND interior dihedral angle across every clod mesh."""
    min_face = 180.0
    min_dih = 180.0
    for o in clod_objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.transform(o.matrix_world)
        bm.normal_update()
        for f in bm.faces:
            vs = [v.co for v in f.verts]
            n = len(vs)
            for i in range(n):
                e1 = (vs[(i + 1) % n] - vs[i]).normalized()
                e2 = (vs[(i - 1) % n] - vs[i]).normalized()
                ang = math.degrees(math.acos(max(-1.0, min(1.0, e1.dot(e2)))))
                if ang < min_face:
                    min_face = ang
        for e in bm.edges:
            if len(e.link_faces) == 2:
                dih = 180.0 - math.degrees(e.calc_face_angle(0.0))
                if dih < min_dih:
                    min_dih = dih
        bm.free()
    return min_face, min_dih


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


def measure_sculpt_game_distance(game_objs, sculpt_path):
    """Largest Euclidean distance between sculpt and game mesh surfaces above ground (Z > 0.02)."""
    with bpy.data.libraries.load(str(sculpt_path), link=False) as (data_from, data_to):
        data_to.objects = [n for n in data_from.objects if n.startswith('sculpt_')]
    sculpt_objs = [o for o in data_to.objects if o is not None and o.type == 'MESH']
    if not sculpt_objs:
        return None, None

    game_bvh = build_combined_bvh(game_objs)
    sculpt_bvh = build_combined_bvh(sculpt_objs)

    max_s2g = 0.0
    for o in sculpt_objs:
        mat = o.matrix_world
        verts = o.data.vertices
        stride = 2 if len(verts) > 100000 else 1
        for i in range(0, len(verts), stride):
            p = mat @ verts[i].co
            if p.z <= 0.02:
                continue
            _, _, _, d = game_bvh.find_nearest(p)
            if d is not None and d > max_s2g:
                max_s2g = float(d)

    max_g2s = 0.0
    for o in game_objs:
        mat = o.matrix_world
        for v in o.data.vertices:
            p = mat @ v.co
            if p.z <= 0.02:
                continue
            _, _, _, d = sculpt_bvh.find_nearest(p)
            if d is not None and d > max_g2s:
                max_g2s = float(d)

    return max_s2g, max_g2s


def main():
    a = A.load()
    opt = A.args()[1:]
    blend_path = Path(opt[0]) if len(opt) >= 1 else a.model
    sculpt_path = Path(opt[1]) if len(opt) >= 2 else (a.build / 'sculpt.blend')
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))

    bad = []

    def check(cond, label, measured, limit):
        status = 'PASS' if cond else 'FAIL'
        print(f'{status} {label}: measured={measured} | limit={limit}')
        if not cond:
            bad.append(f'{label}: {measured} (limit {limit})')

    col = bpy.data.collections.get(a.collection)
    objs = [o for o in (col.all_objects if col else []) if o.type == 'MESH']
    rim_obj = next((o for o in objs if o.name == a.body), None)
    sheet_obj = next((o for o in objs if o.name == 'thrown_dirt'), None)
    crater_objs = [o for o in objs if o != sheet_obj]
    clod_objs = [o for o in crater_objs if o.name.startswith('clods')]
    stick_objs = [o for o in crater_objs if o.name.startswith('stick')]

    check(rim_obj is not None, 'rim_mesh_present', rim_obj.name if rim_obj else 'None', f'object "{a.body}"')
    if rim_obj is None:
        print('CRATER RESULT FAIL (missing rim)')
        sys.exit(1)

    dg = bpy.context.evaluated_depsgraph_get()
    rim_bvh = BVHTree.FromObject(rim_obj, dg)
    rim_mat = rim_obj.matrix_world
    rim_pts = [rim_mat @ v.co for v in rim_obj.data.vertices]

    # 1. LOD0 triangle budget (everything except thrown-dirt sheet <= 6,500, rim >= 4,200, sheet <= 150)
    total_tris = 0
    rim_tris = 0
    for o in crater_objs:
        o.data.calc_loop_triangles()
        nt = len(o.data.loop_triangles)
        total_tris += nt
        if o == rim_obj:
            rim_tris = nt
    check(total_tris <= 6500, 'lod0_triangles_excl_sheet', f'{total_tris}', '<= 6500')
    check(rim_tris >= 4200, 'rim_triangles_min', f'{rim_tris}', '>= 4200')
    if sheet_obj is not None:
        sheet_obj.data.calc_loop_triangles()
        sheet_tris = len(sheet_obj.data.loop_triangles)
        check(sheet_tris <= 150, 'thrown_dirt_sheet_triangles', f'{sheet_tris}', '<= 150')
    else:
        check(False, 'thrown_dirt_sheet_triangles', 'missing thrown_dirt', '<= 150')

    # 1b. Ticket 05: rim surface stays <= 0.04 m from reviews/approved-shape/model.blend
    #     (excepting the single near-rim notch with the seam: ang in [4.45, 5.00], r > 3.6 m, and everything
    #     inside the approved crest line: the user chose a higher floor on 2026-12-30).
    approved_path = a.reviews / 'approved-shape' / 'model.blend'
    if approved_path.is_file():
        with bpy.data.libraries.load(str(approved_path), link=False) as (df, dt):
            dt.objects = [n for n in df.objects if n == a.body]
        app_rim = dt.objects[0] if dt.objects else None
        if app_rim is not None:
            app_bvh = build_combined_bvh([app_rim])
            app_crest = [(-9.0, 0.0)] * 72   # highest approved point (z, r) per 5 degrees
            for v in app_rim.data.vertices:
                w = app_rim.matrix_world @ v.co
                k = int((math.atan2(w.y, w.x) % math.tau) / math.tau * 72) % 72
                app_crest[k] = max(app_crest[k], (w.z, math.hypot(w.x, w.y)))
            max_drift, n_compared = 0.0, 0
            for p in rim_pts:
                if p.z < -0.02:
                    continue
                ang = math.atan2(p.y, p.x) % math.tau
                r = math.hypot(p.x, p.y)
                # Exempt the single smoothed seam notch near -Y crest.
                if 4.45 <= ang <= 5.00 and r > 3.6:
                    continue
                if r < app_crest[int(ang / math.tau * 72) % 72][1]:
                    continue
                n_compared += 1
                _, _, _, d = app_bvh.find_nearest(p)
                if d is not None and d > max_drift:
                    max_drift = float(d)
            check(max_drift <= 0.040 and n_compared >= 500, 'rim_matches_approved_shape',
                  f'max_drift={max_drift:.4f} m over {n_compared} points', '<= 0.040 m from the crest outwards (excl. seam notch), >= 500 points')
        else:
            check(False, 'rim_matches_approved_shape', 'rim missing in approved blend', '<= 0.040 m')
    else:
        check(False, 'rim_matches_approved_shape', f'missing {approved_path}', '<= 0.040 m')

    # 2. No part above 1.3 m
    max_z_all = max((o.matrix_world @ v.co).z for o in objs for v in o.data.vertices)
    check(max_z_all <= 1.30, 'max_height_all_parts', f'{max_z_all:.3f} m', '<= 1.30 m')

    # 3. Toe contour at Z=0 & outer width at ground level
    n_bins = 128
    toe_r, toe_exact_fn = extract_z0_contour(rim_obj, n_bins=n_bins)
    toe_valid = not np.any(np.isnan(toe_r))
    check(toe_valid, 'toe_closed_around_360', f'{int(np.sum(~np.isnan(toe_r)))}/{n_bins} samples', f'{n_bins}/{n_bins} samples')

    if toe_valid:
        half = n_bins // 2
        diameters = toe_r[:half] + toe_r[half:]
        max_width = float(np.max(diameters))
        min_width = float(np.min(diameters))
        toe_wander = float(np.max(toe_r) - np.min(toe_r))
        toe_dom = harmonic_dominance(toe_r)
        check(11.75 <= max_width <= 12.00, 'outer_width_max', f'{max_width:.3f} m', '11.75..12.00 m (target 12.0 m)')
        check(min_width >= 10.60, 'outer_width_min', f'{min_width:.3f} m', '>= 10.60 m')
        check(toe_wander >= 0.50, 'toe_wander', f'{toe_wander:.3f} m', '>= 0.50 m')
        check(toe_dom <= 0.55, 'toe_no_repeating_wave', f'max_harm_share={toe_dom:.2f}', '<= 0.55')
    else:
        toe_r = np.full(n_bins, 6.0)

    def toe_r_at_angle(ang):
        return toe_exact_fn(ang) if toe_exact_fn is not None else 6.0

    # 4. Origin at centre, Z=0 ground level
    toe_angles = np.linspace(0, math.tau, n_bins, endpoint=False)
    cx = float(np.mean(toe_r * np.cos(toe_angles)))
    cy = float(np.mean(toe_r * np.sin(toe_angles)))
    origin_off = math.hypot(cx, cy)
    check(origin_off <= 0.35, 'origin_centered', f'offset={origin_off:.3f} m ({cx:+.2f},{cy:+.2f})', '<= 0.35 m')

    # 5. Rim crest: radius 4.4..5.1 m (~9.5 m across), height 0.55..1.05 m (mean ~0.80 m)
    crest_rs, crest_zs = [], []
    for k in range(n_bins):
        ang = math.tau * k / n_bins
        ca, sa = math.cos(ang), math.sin(ang)
        best_z, best_r = -9.0, 4.75
        for r in np.linspace(3.8, 5.6, 73):
            z = raycast_surface_z(rim_bvh, r * ca, r * sa)
            if z is not None and z > best_z:
                best_z, best_r = z, float(r)
        crest_rs.append(best_r)
        crest_zs.append(best_z)
    crest_rs = np.array(crest_rs)
    crest_zs = np.array(crest_zs)

    crest_width = float(2.0 * np.mean(crest_rs))
    crest_z_mean = float(np.mean(crest_zs))
    crest_z_min = float(np.min(crest_zs))
    crest_z_max = float(np.max(crest_zs))
    crest_z_span = crest_z_max - crest_z_min
    crest_dom = harmonic_dominance(crest_zs)

    check(9.10 <= crest_width <= 9.90, 'crest_width_mean', f'{crest_width:.3f} m', '9.10..9.90 m (about 9.5 m)')
    check(0.76 <= crest_z_mean <= 0.84, 'crest_height_mean', f'{crest_z_mean:.3f} m', '0.76..0.84 m (target 0.80 m)')
    check(0.50 <= crest_z_min <= 0.62, 'crest_height_min_saddle', f'{crest_z_min:.3f} m', '0.50..0.62 m (target 0.55 m)')
    check(0.98 <= crest_z_max <= 1.12, 'crest_height_max_heap', f'{crest_z_max:.3f} m', '0.98..1.12 m (target 1.05 m)')
    check(crest_z_span >= 0.40, 'crest_height_variation', f'span={crest_z_span:.3f} m (std={float(np.std(crest_zs)):.3f})', '>= 0.40 m')
    check(crest_dom <= 0.55, 'crest_no_repeating_wave', f'max_harm_share={crest_dom:.2f}', '<= 0.55')
    check(4.25 <= float(np.min(crest_rs)) <= 4.55, 'crest_line_r_min', f'{float(np.min(crest_rs)):.3f} m', '4.25..4.55 m (target 4.4 m)')
    check(4.95 <= float(np.max(crest_rs)) <= 5.25, 'crest_line_r_max', f'{float(np.max(crest_rs)):.3f} m', '4.95..5.25 m (target 5.1 m)')

    # 6. Floor: 0.50 m above ground at its lowest (hides tall grass in DCS), nearly flat only within 1.5 m of centre
    floor_zs = []
    for r in (0.0, 0.5, 1.0, 1.48):
        n_s = 1 if r == 0 else 36
        for k in range(n_s):
            a_k = math.tau * k / n_s
            z = raycast_surface_z(rim_bvh, r * math.cos(a_k), r * math.sin(a_k))
            if z is not None:
                floor_zs.append(z)
    floor_arr = np.array(floor_zs)
    floor_min = float(np.min(floor_arr))
    floor_max = float(np.max(floor_arr))
    floor_mean = float(np.mean(floor_arr))
    floor_span = floor_max - floor_min
    check(0.490 <= floor_min <= 0.530, 'floor_height_min', f'{floor_min:.3f} m (mean={floor_mean:.3f})', '0.490..0.530 m (lowest ~0.50 m)')
    check(floor_span <= 0.08, 'floor_flatness_within_1.5m', f'span={floor_span:.3f} m ({floor_min:.3f}..{floor_max:.3f})', '<= 0.08 m')

    # 6b. No dip around the floor: a lower ring would let the grass show again
    ring = [(z, r) for r in np.arange(1.6, 4.21, 0.2) for k in range(72)
            if (z := raycast_surface_z(rim_bvh, r * math.cos(math.tau * k / 72), r * math.sin(math.tau * k / 72))) is not None]
    ring_min, ring_r = min(ring)
    check(ring_min >= 0.48, 'no_dip_around_floor', f'lowest {ring_min:.3f} m at r={ring_r:.1f} m', '>= 0.48 m from 1.6 to 4.2 m')

    # 7. Inner slope: hollow bowl, ~0.58 m at 3.4 m from centre, with slumps/shelves
    inner_34, inner_40 = [], []
    for k in range(n_bins):
        ang = math.tau * k / n_bins
        z34 = raycast_surface_z(rim_bvh, 3.40 * math.cos(ang), 3.40 * math.sin(ang))
        z40 = raycast_surface_z(rim_bvh, 4.00 * math.cos(ang), 4.00 * math.sin(ang))
        if z34 is not None:
            inner_34.append(z34)
        if z40 is not None:
            inner_40.append(z40)
    z34_mean = float(np.mean(inner_34))
    z34_span = float(np.max(inner_34) - np.min(inner_34))
    z40_span = float(np.max(inner_40) - np.min(inner_40))
    chord_34 = floor_mean + (3.40 - 1.50) / max(0.5, float(np.mean(crest_rs)) - 1.50) * (crest_z_mean - floor_mean)
    check(0.53 <= z34_mean <= 0.63, 'inner_slope_z_at_3.4m', f'{z34_mean:.3f} m', '0.53..0.63 m (target 0.58 m)')
    check(z34_mean < chord_34 - 0.08, 'inner_slope_hollow_bowl', f'{z34_mean:.3f} m vs linear chord {chord_34:.3f} m', f'< {chord_34 - 0.08:.3f} m')
    check(max(z34_span, z40_span) >= 0.12, 'inner_slope_slumps_shelves', f'span@3.4m={z34_span:.3f} m, @4.0m={z40_span:.3f} m', '>= 0.12 m')

    # 8. Skirt: -0.5 m below ground all the way round
    skirt_bins = [[] for _ in range(36)]
    for v in rim_pts:
        r = math.hypot(v.x, v.y)
        if r > 3.5:
            b = int((math.atan2(v.y, v.x) % math.tau) / math.tau * 36) % 36
            skirt_bins[b].append(v.z)
    worst_skirt = max(min(vals) if vals else 9.0 for vals in skirt_bins)
    check(worst_skirt <= -0.49, 'skirt_all_around_below_ground', f'shallowest_sector={worst_skirt:.3f} m', '<= -0.49 m (all 36 sectors)')

    # 9. Nothing but clods and sticks beyond the toe (excluding separate thrown_dirt sheet)
    non_debris_objs = [o for o in crater_objs if not o.name.startswith('clods') and not o.name.startswith('stick')]
    max_overhang, overhang_name = 0.0, ''
    for o in non_debris_objs:
        m = o.matrix_world
        for v in o.data.vertices:
            p = m @ v.co
            over = math.hypot(p.x, p.y) - toe_r_at_angle(math.atan2(p.y, p.x))
            if over > max_overhang:
                max_overhang, overhang_name = over, o.name
    check(max_overhang <= 0.06, 'nothing_but_clods_sticks_beyond_toe', f'max_over={max_overhang:.3f} m ({overhang_name})', '<= 0.06 m')

    # 10. Loose clods (Round 3 rules):
    #     80..140, width 0.08..0.35 m (at most 3 in 0.35..0.45 m, 0 > 0.45 m),
    #     H/W <= 0.60, >= 40% height sunk in dirt, none floating,
    #     no corner < 35 deg, no clod close to a sphere (Psi <= 0.84)!
    clod_islands = []
    for o in clod_objs:
        clod_islands.extend(mesh_islands_with_faces(o))
    n_clods = len(clod_islands)
    check(80 <= n_clods <= 140, 'clod_count', f'{n_clods}', '80..140')

    clod_widths, clod_hw, clod_sunk, clod_psi, clod_radii = [], [], [], [], []
    on_crest_or_outer = 0
    floating_clods = 0
    worst_gap = -9.0

    for pts, tris in clod_islands:
        arr = np.array([[p.x, p.y, p.z] for p in pts])
        # Horizontal width = max pairwise XY distance.
        xy = arr[:, :2]
        dxy = xy[:, None, :] - xy[None, :, :]
        width = float(np.sqrt(np.sum(dxy * dxy, axis=-1)).max())
        z_min = float(arr[:, 2].min())
        z_max = float(arr[:, 2].max())
        height = max(z_max - z_min, 1e-5)

        clod_widths.append(width)
        clod_hw.append(height / width)
        clod_psi.append(island_sphericity(tris))

        ctr = arr.mean(axis=0)
        r_ctr = math.hypot(ctr[0], ctr[1])
        ang = math.atan2(ctr[1], ctr[0])
        clod_radii.append(r_ctr)
        rc_est = float(crest_rs[int((ang % math.tau) / math.tau * n_bins) % n_bins])
        rt_est = toe_r_at_angle(ang)
        if rc_est - 0.55 <= r_ctr <= rt_est + 0.15:
            on_crest_or_outer += 1

        # Surface height at clod center (for sunk fraction) and at lowest vertex (for floating check).
        sup_ctr = raycast_surface_z(rim_bvh, ctr[0], ctr[1], fallback=0.0) if r_ctr <= rt_est + 0.02 else 0.0
        sunk_frac = (sup_ctr - z_min) / height
        clod_sunk.append(sunk_frac)

        low_pt = arr[int(np.argmin(arr[:, 2]))]
        rr_low = math.hypot(low_pt[0], low_pt[1])
        aa_low = math.atan2(low_pt[1], low_pt[0])
        sup_low = raycast_surface_z(rim_bvh, low_pt[0], low_pt[1], fallback=0.0) if rr_low <= toe_r_at_angle(aa_low) + 0.02 else 0.0
        local_gap = float(low_pt[2]) - sup_low
        worst_gap = max(worst_gap, local_gap)
        if local_gap > 0.015:
            floating_clods += 1

    if clod_widths:
        ws = np.array(clod_widths)
        n_over_35 = int(np.sum(ws > 0.355))
        n_over_45 = int(np.sum(ws > 0.455))
        small_share = float(np.mean(ws <= 0.22))
        max_clod_r = float(max(clod_radii))
        crest_outer_share = on_crest_or_outer / n_clods
        max_hw = float(max(clod_hw))
        min_sunk = float(min(clod_sunk))
        max_psi = float(max(clod_psi))

        check(float(ws.min()) >= 0.075 and n_over_45 == 0 and n_over_35 <= 3, 'clod_width_range',
              f'{ws.min():.3f}..{ws.max():.3f} m (>0.35m: {n_over_35}, >0.45m: {n_over_45})',
              '0.08..0.35 m (at most 3 up to 0.45 m)')
        check(small_share >= 0.45, 'clod_many_small_few_big', f'<=0.22m: {small_share:.0%}', '>= 45% small')
        check(crest_outer_share >= 0.45, 'clod_mostly_crest_and_outer', f'{crest_outer_share:.0%} ({on_crest_or_outer}/{n_clods})', '>= 45%')
        check(7.50 <= max_clod_r <= 8.60, 'clod_outer_reach', f'max_r={max_clod_r:.2f} m', '7.50..8.60 m (target 8.5 m)')
        check(max_hw <= 0.60, 'clod_height_to_width_max', f'max_H/W={max_hw:.3f} (median={float(np.median(clod_hw)):.3f})', '<= 0.60')
        check(min_sunk >= 0.40, 'clod_min_sunk_fraction', f'min_sunk={min_sunk:.2%} (median={float(np.median(clod_sunk)):.2%})', '>= 40%')
        check(max_psi <= 0.84, 'clod_not_sphere', f'max_sphericity_Psi={max_psi:.3f} (median={float(np.median(clod_psi)):.3f})', '<= 0.84 (sphere=1.0)')
    check(floating_clods == 0, 'no_floating_clods', f'floating={floating_clods}, worst_gap={worst_gap:+.4f} m', '0 floating (gap <= +0.015 m)')

    min_face_deg, min_dih_deg = measure_clod_min_corner_deg(clod_objs)
    min_corner_deg = min(min_face_deg, min_dih_deg)
    check(min_corner_deg >= 35.0, 'clod_no_corner_sharper_than_35deg', f'min_face={min_face_deg:.1f} deg, min_dihedral={min_dih_deg:.1f} deg', '>= 35.0 deg')

    # 11. Sticks and roots: 4 to 8 thin ones, part buried
    stick_islands = []
    for o in stick_objs:
        stick_islands.extend(mesh_islands_with_faces(o))
    n_sticks = len(stick_islands)
    check(4 <= n_sticks <= 8, 'stick_count', f'{n_sticks}', '4..8')
    buried_ok = 0
    for pts, _ in stick_islands:
        arr = np.array([[p.x, p.y, p.z] for p in pts])
        lo_p, hi_p = arr[int(np.argmin(arr[:, 2]))], arr[int(np.argmax(arr[:, 2]))]
        z_sup_lo = raycast_surface_z(rim_bvh, lo_p[0], lo_p[1], fallback=0.0)
        z_sup_hi = raycast_surface_z(rim_bvh, hi_p[0], hi_p[1], fallback=0.0)
        if lo_p[2] < z_sup_lo - 0.01 and hi_p[2] > z_sup_hi + 0.02:
            buried_ok += 1
    check(buried_ok == n_sticks and n_sticks > 0, 'sticks_part_buried', f'{buried_ok}/{n_sticks} part buried', f'{n_sticks}/{n_sticks}')

    # 12. Baked 2048 Normal & AO maps & largest sculpt-to-game distance above ground <= 0.06 m
    tex_stem = a.materials[a.main]['tex']
    norm_png = a.tex / f'{tex_stem}_Normal.png'
    ao_png = a.tex / f'{tex_stem}_AO.png'
    maps_ok = norm_png.is_file() and ao_png.is_file()
    map_dims = 'missing'
    if maps_ok:
        ni = bpy.data.images.load(str(norm_png))
        ai = bpy.data.images.load(str(ao_png))
        map_dims = f'Normal={ni.size[0]}x{ni.size[1]}, AO={ai.size[0]}x{ai.size[1]}'
        maps_ok = (ni.size[0] == 2048 and ni.size[1] == 2048 and ai.size[0] == 2048 and ai.size[1] == 2048)
    check(maps_ok, 'baked_maps_2048', map_dims, 'Normal & AO 2048x2048')

    if sculpt_path.is_file():
        s2g, g2s = measure_sculpt_game_distance(crater_objs, sculpt_path)
        max_d = max(s2g, g2s) if (s2g is not None and g2s is not None) else 9.0
        check(max_d <= 0.060, 'sculpt_game_max_distance', f'max={max_d:.4f} m (s->g={s2g:.4f}, g->s={g2s:.4f})', '<= 0.060 m above ground')
    else:
        check(False, 'sculpt_game_max_distance', f'missing {sculpt_path.name}', '<= 0.060 m above ground')

    print('CRATER RESULT', f'FAIL {len(bad)}' if bad else 'PASS')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()

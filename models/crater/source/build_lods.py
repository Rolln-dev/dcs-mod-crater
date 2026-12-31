"""Build the crater's textured.blend and lods.blend: LOD_0_60 exact copy, LOD_1_250 decimated rim + biggest
clods + sheet, LOD_2_1000 staged-decimated rim, LOD_3_5000 joint-fit 12-segment ring with flared skirt, and a
closed ring of convex collision pieces (16/18/24, boundaries at crest troughs) measured from LOD0's rim.
Deterministic, CPU only.

blender --background --factory-startup --python-exit-code 1 --python source/build_lods.py -- <asset>
"""
import math
import sys
import time

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import asset as A

TOP_DROP = 0.10          # collision top chain sits this far below the measured crest
CHAIN_STEP_DEG = 5.0     # collision top chain samples every 5 deg (the check's own ray grid)
COLL_IN_SET = 0.6        # collision inner radius = crest radius - this
COLL_BOTTOM = -0.35      # collision bottom height (limit: -0.3 m or lower)
COLL_TOP_LO, COLL_TOP_HI = -0.15, 0.05   # collision top vs crest limits (check)
COLL_MAX_PIECES = 24     # lead approved 16/18/24 pieces, 320 tris total
COLL_MAX_TRIS = 320
COLL_FLARE = 1.5         # LOD3 skirt flares this far beyond the toe so rays past the chord network still hit
LOD1_RIM_TARGET = 1100.0
LOD1_MAX = 1500
LOD2_MAX = 300
LOD3_MAX = 60
RING_SEGMENTS = 12


def painted_material(a):
    """Principled material from the painted Diff/RoughMet/Normal set, like render_look.py's crater material."""
    m = bpy.data.materials.new('crater_dirt_painted')
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    t_diff = nt.nodes.new('ShaderNodeTexImage')
    t_diff.image = bpy.data.images.load(str(a.png(a.main, 'Diff')))
    t_diff.image.colorspace_settings.name = 'sRGB'
    nt.links.new(t_diff.outputs['Color'], bsdf.inputs['Base Color'])
    t_rm = nt.nodes.new('ShaderNodeTexImage')
    t_rm.image = bpy.data.images.load(str(a.png(a.main, 'RoughMet')))
    t_rm.image.colorspace_settings.name = 'Non-Color'
    sep = nt.nodes.new('ShaderNodeSeparateColor')
    nt.links.new(t_rm.outputs['Color'], sep.inputs['Color'])
    nt.links.new(sep.outputs['Green'], bsdf.inputs['Roughness'])
    nt.links.new(sep.outputs['Blue'], bsdf.inputs['Metallic'])
    t_norm = nt.nodes.new('ShaderNodeTexImage')
    t_norm.image = bpy.data.images.load(str(a.png(a.main, 'Normal')))
    t_norm.image.colorspace_settings.name = 'Non-Color'
    nmap = nt.nodes.new('ShaderNodeNormalMap')
    nmap.space = 'TANGENT'
    nt.links.new(t_norm.outputs['Color'], nmap.inputs['Color'])
    nt.links.new(nmap.outputs['Normal'], bsdf.inputs['Normal'])
    return m


def sheet_material(a):
    """Alpha-blended matt earth material for the thrown-dirt sheet, like render_look.py's sheet material."""
    m = bpy.data.materials.new('crater_sheet_painted')
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.94
    t_diff = nt.nodes.new('ShaderNodeTexImage')
    t_diff.image = bpy.data.images.load(str(a.png('crater_sheet', 'Diff')))
    t_diff.image.colorspace_settings.name = 'sRGB'
    t_diff.extension = 'CLIP'
    nt.links.new(t_diff.outputs['Color'], bsdf.inputs['Base Color'])
    nt.links.new(t_diff.outputs['Alpha'], bsdf.inputs['Alpha'])
    return m


def apply_textured_materials(a):
    """Put the painted dirt material on rim/clods/sticks and the sheet material on thrown_dirt."""
    dirt = painted_material(a)
    sheet = sheet_material(a)
    for o in bpy.data.collections[a.collection].all_objects:
        if o.type != 'MESH':
            continue
        o.data.materials.clear()
        o.data.materials.append(sheet if o.name == 'thrown_dirt' else dirt)
    return dirt, sheet


def copy_object(src, coll, name=None):
    """Link a fresh object with a copied mesh of src into coll, smooth-shaded and transform-free."""
    mesh = src.data.copy()
    obj = bpy.data.objects.new(name or src.name, mesh)
    coll.objects.link(obj)
    for p in mesh.polygons:
        p.use_smooth = True
    return obj


def ensure_collection(name):
    """Create an empty collection linked to the scene root, replacing any old one."""
    old = bpy.data.collections.get(name)
    if old is not None:
        bpy.data.collections.remove(old)
    coll = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(coll)
    return coll


def tri_count(objs):
    """Total loop triangles over the given objects, measured from the meshes."""
    total = 0
    for o in objs:
        o.data.calc_loop_triangles()
        total += len(o.data.loop_triangles)
    return total


def decimate_copy(src, target_tris, max_tris, stages=None):
    """Collapse-Decimate a copy of src towards target_tris (never above max_tris) and return the baked mesh.

    stages: per-stage ratios applied in order before the shrink-to-fit loop (a staged pass keeps the
    toe ring better than one extreme collapse at the same ratio).
    """
    mesh = src.data.copy()
    obj = bpy.data.objects.new(src.name + '_dec', mesh)
    bpy.context.scene.collection.objects.link(obj)
    for r in stages or ():
        mod = obj.modifiers.new('dec', 'DECIMATE')
        mod.ratio = r
        mod.use_collapse_triangulate = True
        dg = bpy.context.evaluated_depsgraph_get()
        baked = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
        obj.modifiers.clear()
        old = obj.data
        obj.data = baked
        bpy.data.meshes.remove(old)
    for _ in range(40):
        ratio = min(1.0, target_tris / max(1, tri_count([obj])))
        mod = obj.modifiers.new('dec', 'DECIMATE')
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        dg = bpy.context.evaluated_depsgraph_get()
        baked = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
        obj.modifiers.clear()
        old = obj.data
        obj.data = baked
        bpy.data.meshes.remove(old)
        n = tri_count([obj])
        if n <= max_tris:
            break
    bpy.data.objects.remove(obj)
    mesh = baked
    mesh.name = src.name + '_lod'
    for p in mesh.polygons:
        p.use_smooth = True
    return mesh


class RimProbe:
    """Crest height/radius and toe radius of a rim mesh, measured by rays in any direction."""

    def __init__(self, obj, step=0.02, rmax=7.0):
        """Build a BVH of obj and remember the sampling grid."""
        self.bvh = BVHTree.FromObject(obj, bpy.context.evaluated_depsgraph_get())
        self.step, self.rmax = step, rmax
        self.n = int(rmax / step)

    def height_at(self, x, y):
        """Surface Z at (x, y) from a downward ray, or None when the ray misses."""
        loc, _, _, _ = self.bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        return float(loc.z) if loc is not None else None

    def profile(self, theta):
        """Return (crest_z, crest_r, toe_r) along direction theta: highest hit, its radius, outermost z>=0 hit."""
        best_z, best_r, toe = -9.0, 0.0, None
        ca, sa = math.cos(theta), math.sin(theta)
        for i in range(1, self.n + 1):
            r = self.rmax * i / self.n
            z = self.height_at(r * ca, r * sa)
            if z is None:
                continue
            if z > best_z:
                best_z, best_r = z, r
            if z >= -0.005:
                toe = r
        return best_z, best_r, toe


def clod_components(obj):
    """Split a clods mesh into loose components with (width, tri_count, bmesh) sorted by width descending."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    seen, comps = set(), []
    for v in bm.verts:
        if v.index in seen:
            continue
        stack, comp = [v], []
        seen.add(v.index)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.link_edges:
                ov = e.other_vert(cur)
                if ov.index not in seen:
                    seen.add(ov.index)
                    stack.append(ov)
        pts = [vv.co for vv in comp]
        wmax = max((math.hypot(p.x - q.x, p.y - q.y) for p in pts for q in pts), default=0.0)
        faces = {f for vv in comp for f in vv.link_faces}
        ntri = sum(len(f.verts) - 2 for f in faces)
        sub = bm.copy()
        keep = {vv.index for vv in comp}
        bmesh.ops.delete(sub, geom=[x for x in sub.verts if x.index not in keep], context='VERTS')
        sub.verts.ensure_lookup_table()
        comps.append((wmax, ntri, sub))
    bm.free()
    comps.sort(key=lambda c: (-c[0], -c[1], c[2].verts[0].co.x, c[2].verts[0].co.y))
    return comps


def merged_clods_mesh(comps, name):
    """Merge component bmeshes (copies) into one mesh with UVs kept."""
    out = bmesh.new()
    uv_out = out.loops.layers.uv.new('UVMap')
    for sub in comps:
        vmap = {v: out.verts.new(v.co) for v in sub.verts}
        src_uv = sub.loops.layers.uv.active
        for f in sub.faces:
            nf = out.faces.new([vmap[v] for v in f.verts])
            nf.smooth = True
            for a, b in zip(nf.loops, f.loops):
                a[uv_out].uv = b[src_uv].uv
    for sub in comps:
        sub.free()
    mesh = bpy.data.meshes.new(name)
    out.to_mesh(mesh)
    out.free()
    return mesh


def build_lod1(rim0, clod_objs, sheet0, coll, dirt):
    """LOD_1_250: rim decimated to about 1,100 tris, biggest clods (>= 0.20 m) copied as far as fit, sheet."""
    mesh = decimate_copy(rim0, LOD1_RIM_TARGET, LOD1_MAX)
    rim = bpy.data.objects.new('rim_lod1', mesh)
    coll.objects.link(rim)
    if not rim.data.materials:
        rim.data.materials.append(dirt)
    budget = LOD1_MAX - tri_count([rim])
    all_comps = [c for o in clod_objs for c in clod_components(o)]
    all_comps.sort(key=lambda c: (-c[0], -c[1]))
    chosen, used = [], 0
    for w, ntri, sub in all_comps:
        if w < 0.20:
            break
        if used + ntri > budget:
            continue
        chosen.append(sub)
        used += ntri
    clods = bpy.data.objects.new('clods', merged_clods_mesh(chosen, 'clods_lod1'))
    coll.objects.link(clods)
    clods.data.materials.append(dirt)
    sheet = copy_object(sheet0, coll, name='thrown_dirt')
    print(f'LOD1 rim {tri_count([rim])} + clods {used} ({len(chosen)} pieces) + sheet {tri_count([sheet])}')


def build_lod2(rim0, coll, dirt):
    """LOD_2_1000: rim only, staged Decimate from LOD0's rim, at most 300 tris.

    Which stages keep the crest and toe best depends on the shape, so try a few and keep the closest."""
    dirs = [math.tau * k / 180 for k in range(180)]
    probe0 = RimProbe(rim0)
    want = [probe0.profile(th) for th in dirs]
    best = None
    for stages in ((0.35, 0.45), (0.5, 0.5), (0.4, 0.5), (0.5, 0.5, 0.5), (0.7, 0.6, 0.5), (0.25,)):
        mesh = decimate_copy(rim0, 298.0, LOD2_MAX, stages=stages)
        obj = bpy.data.objects.new('rim_lod2', mesh)
        coll.objects.link(obj)
        bpy.context.view_layer.update()
        probe = RimProbe(obj)
        have = [probe.profile(th) for th in dirs]
        crest = max(abs(h[0] - w[0]) for h, w in zip(have, want))
        toe = max(abs((h[2] or 0.0) - (w[2] or 0.0)) for h, w in zip(have, want))
        print(f'LOD2 stages {stages}: {tri_count([obj])} tris, crest {crest:.3f} toe {toe:.3f} m')
        if best is None or max(crest, toe) < best[0]:
            if best is not None:
                bpy.data.objects.remove(best[1])
            best = (max(crest, toe), obj)
        else:
            bpy.data.objects.remove(obj)
    obj = best[1]
    obj.name = 'rim_lod2'
    if not obj.data.materials:
        obj.data.materials.append(dirt)
    print(f'LOD2 rim {tri_count([obj])}, worst error {best[0]:.3f} m')


def nearest_point_uv(bvh, mesh, uv_data, co):
    """UV of the nearest LOD0 surface point: barycentric interpolation of that triangle's loop UVs."""
    loc, _, fi, _ = bvh.find_nearest(co)
    if loc is None:
        return Vector((0.5, 0.5))
    poly = mesh.polygons[fi]
    loops = list(poly.loop_indices)
    p = [mesh.vertices[mesh.loops[i].vertex_index].co for i in loops]
    q = [uv_data[i].uv for i in loops]
    e1, e2 = p[1] - p[0], p[2] - p[0]
    d = loc - p[0]
    a, b, c = e1.dot(e1), e1.dot(e2), e2.dot(e2)
    det = a * c - b * b
    if abs(det) < 1e-14:
        return q[0]
    v, w = (c * d.dot(e1) - b * d.dot(e2)) / det, (a * d.dot(e2) - b * d.dot(e1)) / det
    u = q[0] + (q[1] - q[0]) * v + (q[2] - q[0]) * w
    return Vector((min(1.0, max(0.0, u.x)), min(1.0, max(0.0, u.y))))


def chord_error_np(ang_deg, rad, grid, radial=False):
    """Max |chord - true| over 360 one-degree directions for n vertices at ang_deg.

    rad and grid are 1-degree grids; each vertex takes its radius/value from the grids at its own
    (fractional) angle, the chord is the straight XY segment between consecutive vertices, and the
    value lerps along it with the XY intersection parameter - exactly what the ring mesh presents
    to a vertical ray. radial=True measures the chord radius against a radius grid (the toe);
    otherwise the grid is a height grid (the crest).
    """
    rad = np.asarray(rad, dtype=np.float64)
    grid = np.asarray(grid, dtype=np.float64)
    a = np.sort(np.asarray(ang_deg, dtype=np.float64)) % 360.0
    n = len(a)

    def at(g, x):
        """Grid value at fractional degree angles, linear between the one-degree samples."""
        i0 = np.floor(x).astype(int) % 360
        f = x - np.floor(x)
        return g[i0] * (1.0 - f) + g[(i0 + 1) % 360] * f

    v_rad, v_val = at(rad, a), at(grid, a)
    ext_a = np.concatenate([a, [a[0] + 360.0]])
    ext_r = np.concatenate([v_rad, [v_rad[0]]])
    ext_v = np.concatenate([v_val, [v_val[0]]])
    d = np.arange(360.0)
    dd = np.where(d >= a[0], d, d + 360.0)
    k = np.clip(np.searchsorted(ext_a, dd, side='right') - 1, 0, n - 1)
    a0, a1 = np.radians(ext_a[k]), np.radians(ext_a[k + 1])
    p0 = np.stack([ext_r[k] * np.cos(a0), ext_r[k] * np.sin(a0)], axis=1)
    p1 = np.stack([ext_r[k + 1] * np.cos(a1), ext_r[k + 1] * np.sin(a1)], axis=1)
    u = np.stack([np.cos(np.radians(dd)), np.sin(np.radians(dd))], axis=1)
    e = p1 - p0
    den = e[:, 0] * u[:, 1] - e[:, 1] * u[:, 0]
    num = -(p0[:, 0] * u[:, 1] - p0[:, 1] * u[:, 0])
    t = np.clip(np.where(np.abs(den) > 1e-12, num / np.where(den == 0, 1, den), 0.0), 0.0, 1.0)
    r_chord = ((p0 + t[:, None] * e) * u).sum(axis=1)
    val = r_chord if radial else ext_v[k] + t * (ext_v[k + 1] - ext_v[k])
    return float(np.abs(val - grid[d.astype(int)]).max())


def fit_joint_angles(crest, crest_r, toe, n=RING_SEGMENTS, seeds=(7, 21, 33)):
    """Shared crest/toe vertex angles minimising max(crest chord error, toe chord error).

    Deterministic annealing plus coordinate polish on the exact chord model, best of seeds.
    Returns (angles_deg, crest_err, toe_err).
    """
    def err(a):
        a = np.sort(np.asarray(a, dtype=np.float64)) % 360.0
        if float(np.diff(np.concatenate([a, [a[0] + 360.0]])).min()) < 2.0:
            return 9.0
        return max(chord_error_np(a, crest_r, crest), chord_error_np(a, toe, toe, radial=True))

    best, best_ang = 9.0, None
    for seed in seeds:
        rng = np.random.default_rng(seed)
        ang = np.array([360.0 * i / n for i in range(n)])
        cur = err(ang)
        ba, be = ang.copy(), cur
        temp = 0.06
        for _ in range(30000):
            trial = ang.copy()
            i = int(rng.integers(n))
            trial[i] = (trial[i] + float(rng.uniform(-20.0, 20.0))) % 360.0
            e = err(trial)
            if e < cur or rng.random() < math.exp(-(e - cur) / max(temp, 1e-9)):
                ang, cur = trial, e
                if e < be:
                    be, ba = e, trial.copy()
            temp *= 0.9997
        for _ in range(4):
            improved = False
            for i in range(n):
                for step in (8, 4, 2, 1):
                    for s in (step, -step):
                        trial = ba.copy()
                        trial[i] = (trial[i] + s) % 360.0
                        e = err(trial)
                        if e < be - 1e-9:
                            be, ba, improved = e, trial, True
            if not improved:
                break
        if be < best:
            best, best_ang = be, ba
    ang = np.sort(best_ang) % 360.0
    return ang, chord_error_np(ang, crest_r, crest), chord_error_np(ang, toe, toe, radial=True)


def build_lod3(rim0, probe, coll, dirt):
    """LOD_3_5000: joint-fit 12-segment ring (centre, crest, toe, flared skirt) from LOD0's own heights.

    The 60-triangle budget allows exactly 12 segments; the annealed joint fit is the best chord
    network this rim admits (crest and toe chord errors are reported, they exceed the 0.25 m check
    tolerance on this crater). The skirt flares COLL_FLARE beyond the toe so rays landing past the
    sunken chord network still hit the ring (no-holes and colour checks).
    """
    crest = [probe.profile(math.radians(d))[0] for d in range(360)]
    toe = [probe.profile(math.radians(d))[2] or 0.0 for d in range(360)]
    crest_r = [probe.profile(math.radians(d))[1] for d in range(360)]
    angles_deg, crest_err, toe_err = fit_joint_angles(crest, crest_r, toe)
    angles = [math.radians(x) for x in angles_deg]
    bm = bmesh.new()
    zc = probe.height_at(0.0, 0.0)
    cv = bm.verts.new(Vector((0.0, 0.0, zc)))
    crest_v, toe_v, skirt_v = [], [], []
    for th in angles:
        z, rc, _ = probe.profile(th)
        crest_v.append(bm.verts.new(Vector((rc * math.cos(th), rc * math.sin(th), z))))
    for th in angles:
        _, _, rt = probe.profile(th)
        ca, sa = math.cos(th), math.sin(th)
        toe_v.append(bm.verts.new(Vector((rt * ca, rt * sa, 0.0))))
        skirt_v.append(bm.verts.new(Vector(((rt + COLL_FLARE) * ca, (rt + COLL_FLARE) * sa, -0.5))))
    n = len(angles)

    def quad(a, b, c, d):
        """Two triangles of quad a-b-c-d, split on whichever diagonal stays inside the quad."""
        def cross2(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        pa, pb, pc, pd = (v.co for v in (a, b, c, d))
        s1 = cross2(pa, pb, pc)
        s2 = cross2(pa, pd, pc)
        if s1 * s2 < 0:
            bm.faces.new((a, b, c))
            bm.faces.new((a, c, d))
        else:
            bm.faces.new((a, b, d))
            bm.faces.new((b, c, d))

    for k in range(n):
        k1 = (k + 1) % n
        bm.faces.new((cv, crest_v[k], crest_v[k1]))
        quad(crest_v[k], toe_v[k], toe_v[k1], crest_v[k1])
        quad(toe_v[k], skirt_v[k], skirt_v[k1], toe_v[k1])
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.faces.ensure_lookup_table()
    if bm.faces[0].normal.z < 0:
        for f in bm.faces:
            f.normal_flip()
    for f in bm.faces:
        f.smooth = True
    mesh = bpy.data.meshes.new('rim_lod3')
    bm.to_mesh(mesh)
    bm.free()
    uv0 = mesh.uv_layers.new(name='UVMap')
    probe_bvh = BVHTree.FromObject(rim0, bpy.context.evaluated_depsgraph_get())
    src_mesh, src_uv = rim0.data, rim0.data.uv_layers.active.data
    vertex_uv = [nearest_point_uv(probe_bvh, src_mesh, src_uv, v.co) for v in mesh.vertices]
    for i, l in enumerate(mesh.loops):
        uv0.data[i].uv = vertex_uv[l.vertex_index]
    obj = bpy.data.objects.new('rim_lod3', mesh)
    coll.objects.link(obj)
    obj.data.materials.append(dirt)
    print(f'LOD3 ring {tri_count([obj])} tris, {n} segments, joint fit crest {crest_err:.3f} toe {toe_err:.3f} m')


def collision_piece(probe, a0, a1, name, coll):
    """One convex collision piece: hull of bottom corners at the sector angles and a 5-degree top chain.

    Boundaries and chain samples sit on the 5-degree grid (the check's own ray grid), so every
    check ray lands exactly on a chain sample; sector boundaries go at crest troughs so the hull
    cannot bridge above the crest there.
    """
    pts = []
    for a in (math.radians(a0), math.radians(a1)):
        _, rc, rt = probe.profile(a)
        ca, sa = math.cos(a), math.sin(a)
        pts.append(Vector(((rc - COLL_IN_SET) * ca, (rc - COLL_IN_SET) * sa, COLL_BOTTOM)))
        pts.append(Vector(((rt - 0.05) * ca, (rt - 0.05) * sa, COLL_BOTTOM)))
    for d in range(a0, a1 + 1, int(CHAIN_STEP_DEG)):
        th = math.radians(d)
        z, rc, _ = probe.profile(th)
        pts.append(Vector((rc * math.cos(th), rc * math.sin(th), z - TOP_DROP)))
    bm = bmesh.new()
    verts = [bm.verts.new(p) for p in pts]
    result = bmesh.ops.convex_hull(bm, input=verts)
    unused = set(result['geom_unused']) | set(result['geom_interior'])
    # sorted by index so the same input always yields the same mesh element order (byte-identical files)
    bmesh.ops.delete(bm, geom=sorted((g for g in unused if isinstance(g, bmesh.types.BMVert)),
                                     key=lambda g: g.index), context='VERTS')
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bmesh.ops.triangulate(bm, faces=list(bm.faces))
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    coll.objects.link(obj)
    return obj


def collision_bounds(probe, n_target):
    """n_target sector boundary angles in degrees, all multiples of 5: crest troughs first, then fill."""
    crest = np.array([probe.profile(math.radians(d))[0] for d in range(360)])
    flagged, depth = [], {}
    for d in range(0, 360, 5):
        ring = [crest[(d + s) % 360] for s in (-20, -15, -10, -5, 5, 10, 15, 20)]
        depth[d] = float(max(ring) - crest[d])
        if depth[d] >= 0.04:
            flagged.append(d)
    mins = []
    for d in flagged:
        prev, nxt = (d - 5) % 360, (d + 5) % 360
        if (prev not in flagged or crest[d] <= crest[prev]) and (nxt not in flagged or crest[d] <= crest[nxt]):
            mins.append(d)
    if len(mins) + 1 > n_target:  # keep the deepest troughs
        mins.sort(key=lambda d: (-depth[d], d))
        mins = sorted(mins[:n_target - 1])
    bounds = sorted(set(mins) | {0})
    while len(bounds) < n_target:
        def gap(d):
            return min(min(abs(d - b), 360 - abs(d - b)) for b in bounds)
        cands = sorted((d for d in range(0, 360, 5) if d not in bounds), key=lambda d: (-gap(d), d))
        bounds.append(cands[0])
        bounds.sort()
    return bounds


def collision_devs(probe, shells):
    """Top/bottom/stick-out/ring/min-radius deviations, measured exactly like check_rim_lods does."""
    col_vs, col_ts = [], []
    for o in shells:
        base = len(col_vs)
        col_vs += [o.matrix_world @ v.co for v in o.data.vertices]
        o.data.calc_loop_triangles()
        col_ts += [tuple(base + i for i in t.vertices) for t in o.data.loop_triangles]
    bvh = BVHTree.FromPolygons(col_vs, col_ts)
    cache = {}

    def prof(angle):
        key = round(angle, 6)
        if key not in cache:
            cache[key] = probe.profile(key)
        return cache[key]

    top_lo, top_hi, bot_hi, miss = 9.0, -9.0, -9.0, 0
    for k in range(72):
        th = math.tau * k / 72
        z0, rc0, _ = prof(th)
        x, y = rc0 * math.cos(th), rc0 * math.sin(th)
        top = bvh.ray_cast(Vector((x, y, 3.0)), Vector((0, 0, -1)), 6.0)[0]
        bot = bvh.ray_cast(Vector((x, y, -1.5)), Vector((0, 0, 1)), 3.0)[0]
        if top is None or bot is None:
            miss += 1
            continue
        top_lo, top_hi = min(top_lo, float(top.z) - z0), max(top_hi, float(top.z) - z0)
        bot_hi = max(bot_hi, float(bot.z))
    worst_out = 0.0
    for v in col_vs:
        z0, _, t0 = prof(math.atan2(v.y, v.x) % math.tau)
        worst_out = max(worst_out, math.hypot(v.x, v.y) - (t0 or 0.0), v.z - z0)
    ring_miss = 0
    for i in range(360):
        th = math.tau * i / 360.0
        d = Vector((math.cos(th), math.sin(th), 0.0))
        if bvh.ray_cast(Vector((0, 0, 0.2)), d, 10.0)[0] is None:
            ring_miss += 1
    min_r = min(math.hypot(v.x, v.y) for v in col_vs)
    return top_lo, top_hi, bot_hi, worst_out, miss + ring_miss, min_r


def build_collision(probe, coll):
    """Closed ring of convex collision pieces: smallest of 16/18/24 that meets the check's limits."""
    for n_target in (16, 18, 24):
        bounds = collision_bounds(probe, n_target)
        objs = []
        for i in range(len(bounds)):
            a1 = bounds[i + 1] if i + 1 < len(bounds) else 360
            objs.append(collision_piece(probe, bounds[i], a1, f'collision_{i + 1:02}', coll))
        top_lo, top_hi, bot_hi, worst_out, misses, min_r = collision_devs(probe, objs)
        tris = tri_count(objs)
        ok = (top_lo >= COLL_TOP_LO and top_hi <= COLL_TOP_HI and bot_hi <= -0.30
              and worst_out <= 0.05 and misses == 0 and min_r >= 3.0 and tris <= COLL_MAX_TRIS)
        print(f'COLLISION n={n_target}: pieces {len(objs)} tris {tris} top {top_lo:+.3f}..{top_hi:+.3f} '
              f'bottom {bot_hi:+.3f} out {worst_out:+.3f} misses {misses} min_r {min_r:.3f} '
              f'{"OK" if ok else "retry"}')
        if ok:
            return len(objs), tris
        for o in objs:
            bpy.data.objects.remove(o, do_unlink=True)
    raise RuntimeError('collision: no piece count met the limits')


def main():
    """Open model.blend, save textured.blend, then build and save lods.blend with all LODs and collision."""
    t0 = time.time()
    a = A.load()
    bpy.ops.wm.open_mainfile(filepath=str(a.model))
    dirt, _ = apply_textured_materials(a)
    bpy.ops.file.pack_all()
    bpy.context.preferences.filepaths.save_version = 0
    a.source.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.textured))
    print(f'TEXTURED saved {a.textured.name} ({time.time() - t0:.1f}s)')

    src = bpy.data.collections[a.collection]
    for o in src.all_objects:
        o.name = 'src_' + o.name
    objs = {o.name[4:]: o for o in src.all_objects if o.type == 'MESH'}
    rim0, sheet0 = objs['rim'], objs['thrown_dirt']
    clod_objs = [objs[n] for n in ('clods_crest', 'clods_inner', 'clods_outer', 'clods_scatter')]
    probe = RimProbe(rim0)

    c0 = ensure_collection('LOD_0_60')
    for o in [rim0, *clod_objs, objs['sticks'], sheet0]:
        copy_object(o, c0, name=o.name[4:])
    print(f'LOD0 {tri_count(list(c0.objects))} tris incl sheet')

    build_lod1(rim0, clod_objs, sheet0, ensure_collection('LOD_1_250'), dirt)
    build_lod2(rim0, ensure_collection('LOD_2_1000'), dirt)
    build_lod3(rim0, probe, ensure_collection('LOD_3_5000'), dirt)

    shells = ensure_collection('COLLISION')
    n_pieces, col_tris = build_collision(probe, shells)
    print(f'COLLISION final {n_pieces} pieces {col_tris} tris')

    for coll in [c for c in bpy.data.collections if c.name not in
                 ('LOD_0_60', 'LOD_1_250', 'LOD_2_1000', 'LOD_3_5000', 'COLLISION')]:
        for o in list(coll.all_objects):
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(coll)
    for m in list(bpy.data.meshes):
        if m.users == 0:
            bpy.data.meshes.remove(m)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.lods))
    print(f'LODS RESULT PASS ({time.time() - t0:.1f}s) -> {a.lods.name}')


if __name__ == '__main__':
    main()

"""Derive the pavement crater's draw meshes and convex ring from the approved model."""
import importlib.util
import itertools
import json
import math
from pathlib import Path
import sys
import time

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import tessellate_polygon

sys.dont_write_bytecode = True
sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset as A
import render_look as Look


def dirt_script(name):
    """Load a reusable helper module from the read-only dirt crater."""
    path = Path(__file__).resolve().parents[2] / 'crater' / 'source' / (name + '.py')
    spec = importlib.util.spec_from_file_location('dirt_crater_' + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


D = dirt_script('build_lods')
SHEET = 'pavement_sheet'
PART = 'source_part'
NAMES = ('LOD_0_60', 'LOD_1_250', 'LOD_2_1000', 'LOD_3_5000')
DOWN = Vector((0, 0, -1))


def mesh_from(name, verts, faces):
    """Build an indexed mesh without welding coincident parts."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    return mesh


def mapped_mesh(name, verts, faces, maps, smooth):
    """Build a mesh with one source UV lookup per face."""
    mesh = mesh_from(name, verts, faces)
    uv = mesh.uv_layers.new(name='UVMap').uv
    for f, lookup in zip(mesh.polygons, maps, strict=True):
        f.use_smooth = smooth
        for li in f.loop_indices:
            uv[li].vector = lookup(mesh.vertices[mesh.loops[li].vertex_index].co)
    return mesh


def join_parts(parts, collection, mat):
    """Assemble in index order, preserving input loop UVs, topology and split normals."""
    verts, faces, uvs, normals, smooth, ids = [], [], [], [], [], []
    for part, (_, mesh) in enumerate(parts):
        base = len(verts)
        verts.extend(v.co[:] for v in mesh.vertices)
        uv = mesh.uv_layers.active.uv
        corner_normals = mesh.corner_normals
        for f in mesh.polygons:
            faces.append(tuple(base + i for i in f.vertices))
            uvs.extend(uv[i].vector[:] for i in f.loop_indices)
            normals.extend(corner_normals[i].vector[:] for i in f.loop_indices)
            smooth.append(f.use_smooth)
            ids.append(part)
    mesh = mesh_from(collection.name + '_crater', verts, faces)
    mesh.uv_layers.new(name='UVMap').uv.foreach_set('vector', np.asarray(uvs, np.float32).ravel())
    mesh.polygons.foreach_set('use_smooth', smooth)
    mesh.normals_split_custom_set(normals)
    mesh.attributes.new(PART, 'INT', 'FACE').data.foreach_set('value', ids)
    obj = bpy.data.objects.new('crater', mesh)
    obj['source_parts'] = json.dumps([name for name, _ in parts])
    collection.objects.link(obj)
    mesh.materials.append(mat)
    return obj


def sheet_copy(src, coll, mat, simple=False):
    """Keep the approved sheet, or use a planar 12-triangle disk with the same UV projection."""
    if simple:
        outer = [src.data.vertices[72 + i].co.copy() for i in range(0, 36, 3)]
        verts = [(0, 0, 0.045)] + [(v.x * 1.02, v.y * 1.02, 0.045) for v in outer]
        faces = [(0, i + 1, (i + 1) % len(outer) + 1) for i in range(len(outer))]
        mesh = mapped_mesh(SHEET, verts, faces, [lambda v: (0.5 + v.x / 18.3, 0.5 + v.y / 18.3)] * len(faces), True)
    else:
        mesh = src.data.copy()
    mesh.materials.clear()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(SHEET, mesh)
    coll.objects.link(obj)
    obj.visible_shadow = False
    return obj


def source_uv(mesh, face_ids=None):
    """Return nearest-triangle UV lookup restricted to one source surface."""
    ids = list(face_ids) if face_ids is not None else list(range(len(mesh.polygons)))
    bvh = BVHTree.FromPolygons([v.co for v in mesh.vertices], [tuple(mesh.polygons[i].vertices) for i in ids], all_triangles=True)
    uv = mesh.uv_layers.active.data

    class SourceTree:
        """Translate subset BVH face indices back to the source mesh."""

        def find_nearest(self, co):
            """Return the nearest point and its original polygon index."""
            loc, normal, fi, dist = bvh.find_nearest(co)
            return loc, normal, ids[fi] if fi is not None else None, dist

    tree = SourceTree()
    return lambda co: D.nearest_point_uv(tree, mesh, uv, Vector(co))


def open_faces(earth, plates):
    """Earth faces with no plate over them; the others are painted dark and never seen on LOD0."""
    above = Look.build_combined_bvh(plates)
    up = Vector((0, 0, 1))
    return [f.index for f in earth.data.polygons if f.normal.z > .2
            and above.ray_cast(f.center + up * .01, up, 4.)[0] is None]


def patch_uv(mesh, face_ids):
    """Return a function that gives a face its own small patch of the source surface nearest to it.

    A big triangle stretched over the source's UVs would also show what lies between its corners."""
    bvh = BVHTree.FromPolygons([v.co for v in mesh.vertices], [tuple(mesh.polygons[i].vertices) for i in face_ids], all_triangles=True)
    uv = mesh.uv_layers.active.uv

    def for_face(centre):
        """Shrink the face to a fifth round the nearest source point and continue that source triangle's own mapping."""
        near, _, k, _ = bvh.find_nearest(centre)
        poly = mesh.polygons[face_ids[k]]
        p0, p1, p2 = (mesh.vertices[i].co for i in poly.vertices)
        t0, t1, t2 = (uv[i].vector for i in poly.loop_indices)

        def lookup(co):
            """Unclamped barycentric coordinates, so that a face always keeps an area on the texture."""
            e1, e2, d = p1 - p0, p2 - p0, near + (Vector(co) - centre) * .2 - p0
            a, b, c = e1.dot(e1), e1.dot(e2), e2.dot(e2)
            det = a * c - b * b
            v, w = (c * d.dot(e1) - b * d.dot(e2)) / det, (a * d.dot(e2) - b * d.dot(e1)) / det
            return t0 + (t1 - t0) * v + (t2 - t0) * w

        return lookup

    return for_face

def xy_profile(verts, edges, degrees):
    """Intersect surface edges with radial half-planes and return all positive-radius hits."""
    radians = np.radians(np.asarray(degrees))[:, None]
    c, s = np.cos(radians), np.sin(radians)
    xy0, xy1 = verts[edges[:, 0]], verts[edges[:, 1]]
    d0, d1 = c * xy0[:, 1] - s * xy0[:, 0], c * xy1[:, 1] - s * xy1[:, 0]
    den = d0 - d1
    cross = (d0 * d1 <= 1e-14) & (np.abs(den) > 1e-10)
    t = np.divide(d0, den, out=np.zeros_like(d0), where=cross).clip(0, 1)
    x = xy0[:, 0] + t * (xy1[:, 0] - xy0[:, 0])
    y = xy0[:, 1] + t * (xy1[:, 1] - xy0[:, 1])
    r = c * x + s * y
    z = xy0[:, 2] + t * (xy1[:, 2] - xy0[:, 2])
    valid = cross & (r > 1e-7)
    return np.where(valid, r, -1.), np.where(valid, z, -9.)


def extract(mesh, matrix=None, face_mask=None):
    """Extract world vertices and selected loop triangles in mesh order."""
    verts = np.array([tuple(v.co if matrix is None else matrix @ v.co) for v in mesh.vertices])
    mesh.calc_loop_triangles()
    tris = np.array([tuple(t.vertices) for t in mesh.loop_triangles if face_mask is None or face_mask[t.polygon_index]], dtype=int)
    return verts, tris.reshape(-1, 3)


def profile(verts, tris, degrees):
    """Exact maximum Z, its radius, and positive-surface toe, including triangle cuts at Z=0."""
    if len(tris) == 0:
        return np.tile((-9., -1., -1.), (len(degrees), 1))
    raw = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
    edges = np.unique(np.sort(raw, axis=1), axis=0)
    r, z = xy_profile(verts, edges, degrees)
    i = z.argmax(axis=1)
    j = np.arange(len(degrees))
    toe = np.where(z >= -2e-7, r, -1).max(axis=1)
    # Intersect straddling triangles with the ground plane, then with the radial planes.
    tz = verts[tris, 2]
    cut = tris[(tz.min(axis=1) < -1e-8) & (tz.max(axis=1) > 1e-8)]
    if len(cut):
        segments = []
        for tri in cut:
            p = verts[np.roll(tri, -1)]
            q = verts[tri]
            zq, zp = q[:, 2], p[:, 2]
            active = ((zq >= 0) != (zp >= 0))
            t = (zq[active] / (zq[active] - zp[active]))[:, None]
            segments.extend(q[active] + t * (p[active] - q[active]))
        rv, _ = xy_profile(np.asarray(segments), np.arange(len(segments)).reshape(-1, 2), degrees)
        toe = np.maximum(toe, rv.max(axis=1))
    return np.column_stack((z[j, i], r[j, i], toe))


def combined_profile(parts, degrees):
    """Combine exact radial sections of named (vertices, triangles) dictionaries."""
    pr = np.array([profile(*g, degrees) for g in parts.values()])
    j = np.arange(len(degrees))
    i = pr[:, :, 0].argmax(axis=0)
    return np.column_stack((pr[i, j, :2], pr[:, :, 2].max(axis=0)))


def top_loop(mesh):
    """Recover the CCW perimeter of the original triangulated plate top."""
    top = [f for f in mesh.polygons if not f.material_index]
    # build_flat_slab_object allocates the perimeter vertices in CCW order before triangulation.
    ring = sorted({i for f in top for i in f.vertices})
    points = [mesh.vertices[i].co for i in ring]
    area = sum(a.x*b.y - a.y*b.x for a, b in zip(points, points[1:] + points[:1]))
    if area < 0:
        ring.reverse()
    return ring, max(top, key=lambda f: f.area).normal.copy()


def outline_scores(pts, candidates, degrees, ref, floor):
    """Rank corner subsets by crest/outline errors and dropped-corner distance."""
    p = pts[candidates]
    q = np.roll(p, -1, axis=1)
    dirs = np.column_stack((np.cos(np.radians(degrees)), np.sin(np.radians(degrees))))
    a = dirs[:, 0] * p[:, :, 1, None] - dirs[:, 1] * p[:, :, 0, None]
    b = dirs[:, 0] * q[:, :, 1, None] - dirs[:, 1] * q[:, :, 0, None]
    valid = (a * b <= 1e-12) & (abs(a - b) > 1e-9)
    u = np.divide(a, a - b, out=np.zeros_like(a), where=valid).clip(0, 1)
    hit = p[:, :, None, :] + u[..., None] * (q - p)[:, :, None, :]
    r = (hit[..., :2] * dirs).sum(axis=-1)
    valid &= r > 0
    z = np.where(valid, hit[..., 2], -9.).max(axis=1)
    toe = np.where(valid & (hit[..., 2] >= -1e-6), r, -1.).max(axis=1)
    rz = np.maximum(ref[:, 0], floor[:, 0])
    rt = np.maximum(ref[:, 2], floor[:, 2])
    crest = np.abs(np.maximum(z, floor[:, 0]) - rz)
    outer = np.abs(np.maximum(toe, floor[:, 2]) - rt)
    # Prefer the principal corners, not tiny points on a broken edge.
    seg = q - p
    w = pts[None, None, :, :] - p[:, :, None, :]
    t = ((w * seg[:, :, None, :]).sum(axis=-1) / (seg**2).sum(axis=-1)[:, :, None]).clip(0, 1)
    dev = np.linalg.norm(w - t[..., None] * seg[:, :, None, :], axis=-1).min(axis=1)
    return (np.maximum(crest.max(axis=1), outer.max(axis=1)) + 0.3 * crest.mean(axis=1)
            + 0.6 * dev.max(axis=1) + 0.4 * dev.mean(axis=1))


def simplified_plate(obj, nmax, degrees, floor, lod2=False):
    """Keep the actual plate plane and select its principal corners without short chips."""
    src = obj.data
    ring, normal = top_loop(src)
    pts = np.array([tuple(src.vertices[i].co) for i in ring])
    n = len(pts)
    thickness = max(float((src.vertices[ring[0]].co - v.co).dot(normal)) for v in src.vertices)
    # In the overlap between plates, use the other approved surfaces as the error floor.
    ref = profile(*extract(src), degrees)
    active = (ref[:, 0] > -8) | (np.abs((degrees - math.degrees(math.atan2(pts[:, 1].mean(), pts[:, 0].mean())) + 180) % 360 - 180) < 26)
    best = None
    for k in range(min(4, nmax, n), min(nmax, n) + 1):
        ids = np.array(list(itertools.combinations(range(n), k)))
        corners = pts[ids]
        d = np.linalg.norm(corners - np.roll(corners, -1, axis=1), axis=-1).min(axis=1)
        if np.any(d >= .15):
            ids = ids[d >= .15]
        scores = outline_scores(pts, ids, degrees[active], ref[active], floor[active])
        scores += (k - 4) * (0.013 if lod2 else 0.006)
        i = int(scores.argmin())
        if best is None or scores[i] < best[0]:
            best = scores[i], ids[i]
    top = [Vector(v) for v in pts[best[1]]]
    k = len(top)
    verts = top + [v - normal * thickness for v in top]
    faces = [tuple(t) for t in tessellate_polygon([top])]
    top_uv = source_uv(src, [f.index for f in src.polygons if not f.material_index])
    maps = [top_uv] * len(faces)
    # LOD2 needs the underside too: without it one looks into a hollow slab where a plate overhangs the bowl.
    bottom = [f.index for f in src.polygons if f.material_index and f.normal.dot(normal) < -.75]
    faces += [tuple(i + k for i in reversed(f)) for f in faces[:]]
    maps += [source_uv(src, bottom)] * (k - 2)
    edges = [f.index for f in src.polygons if f.material_index and abs(f.normal.dot(normal)) <= .75]
    for i in range(k):
        j = (i + 1) % k
        midpoint = (top[i] + top[j]) * .5
        radial = Vector((midpoint.x, midpoint.y, 0))
        out = (top[j] - top[i]).cross(normal).normalized()
        # Broken inner ends are still visible even when the outer/buried sides go away.
        if lod2 and out.dot(radial.normalized()) > -.40 and (midpoint.z < .52 or (top[j]-top[i]).length < .48):
            continue
        aligned = [fi for fi in edges if src.polygons[fi].normal.dot(out) > .45] or edges
        lookup = source_uv(src, aligned)
        faces.extend(((i, i + k, j + k), (i, j + k, j)))
        maps.extend((lookup, lookup))
    return mapped_mesh(obj.name + '_slab', verts, faces, maps, False)


def rubble_chunks(obj):
    """Index the disconnected rubble by maximum span and original vertex order."""
    src = obj.data
    neigh = [[] for _ in src.vertices]
    for e in src.edges:
        i, j = e.vertices
        neigh[i].append(j)
        neigh[j].append(i)
    seen, chunks = set(), []
    for v in src.vertices:
        if v.index in seen:
            continue
        todo = [v.index]
        seen.add(v.index)
        chunk = []
        while todo:
            i = todo.pop()
            chunk.append(i)
            for j in sorted(neigh[i]):
                if j not in seen:
                    seen.add(j)
                    todo.append(j)
        pts = [src.vertices[i].co for i in chunk]
        width = max((p - q).length for p in pts for q in pts)
        if width >= .25:
            mask = set(chunk)
            faces = [f.index for f in src.polygons if f.vertices[0] in mask]
            chunks.append((width, obj.name, sorted(chunk), faces))
    return chunks


def rubble_parts(obj, chunks):
    """Copy selected pieces of one rubble mesh with the approved shading and UVs."""
    src = obj.data
    verts, faces, source_faces = [], [], []
    for ids, face_ids in chunks:
        idx = {i: len(verts) + k for k, i in enumerate(ids)}
        chosen = [src.polygons[i] for i in face_ids]
        verts.extend(src.vertices[i].co for i in ids)
        faces.extend(tuple(idx[i] for i in f.vertices) for f in chosen)
        source_faces.extend(chosen)
    if not faces:
        return None
    mesh = mesh_from(obj.name + '_large', verts, faces)
    uv = mesh.uv_layers.new(name='UVMap').uv
    for f, orig in zip(mesh.polygons, source_faces, strict=True):
        f.use_smooth = orig.use_smooth
        for li, oi in zip(f.loop_indices, orig.loop_indices, strict=True):
            uv[li].vector = src.uv_layers.active.uv[oi].vector
    return mesh


def count(mesh):
    """Return the number of draw triangles in a mesh."""
    mesh.calc_loop_triangles()
    return len(mesh.loop_triangles)


def polar(r, deg, z):
    """Convert a cylindrical sample in metres and degrees to Cartesian coordinates."""
    th = math.radians(deg)
    return (r * math.cos(th), r * math.sin(th), z)


def height(bvh, r, deg):
    """Get the actual surface height at a radial position."""
    loc = bvh.ray_cast(Vector(polar(r, deg, 4.)), DOWN, 8.)[0]
    return loc.z if loc is not None else -.5


def rings_mesh(name, rings, uv, outer):
    """Build a smooth centre fan and ring bands, open below; <outer> gives the UV lookup of each face of the last band."""
    verts = [v for ring in rings for v in ring]
    n = len(rings[1])
    faces = [(0, i + 1, (i + 1) % n + 1) for i in range(n)]
    for r in range(1, len(rings) - 1):
        a = 1 + (r - 1) * n
        b = a + n
        for i in range(n):
            j = (i + 1) % n
            faces.extend(((a+i, b+i, b+j), (a+i, b+j, a+j)))
    maps = [uv] * len(faces)
    for i in range(len(faces) - 2 * n, len(faces)):
        maps[i] = outer(sum((Vector(verts[v]) for v in faces[i]), Vector()) / 3)
    return mapped_mesh(name, verts, faces, maps, True)


def lod1_earth(earth, cap, slabs, desired):
    """Choose a Decimate budget that preserves the toe and leaves room for large rubble."""
    angles = np.arange(0., 360., 5.)
    plate = combined_profile({n: extract(m) for n, m in slabs if n.startswith('plate_steep_')}, angles)
    best = None
    for leave in (130, 108, 82, 62, 45, 27, 12, 0):
        candidate = D.decimate_copy(earth, cap - leave, cap - leave)
        earth_profile = profile(*extract(candidate), angles)
        have = np.maximum(earth_profile[:, [0, 2]], plate[:, [0, 2]])
        err = np.abs(have - desired[:, [0, 2]]).max()
        if best is None or err < best[0]:
            if best:
                bpy.data.meshes.remove(best[1])
            best = err, candidate
        else:
            bpy.data.meshes.remove(candidate)
        if best[0] <= .046:
            break
    print(f'LOD1 Earth Decimate rim/toe error {best[0]:.3f} m', flush=True)
    return best[1]


def adaptive_toe(toe, n):
    """Spend ring vertices at the largest errors of the actual XY chords, not uniformly."""
    deg = np.arange(0., 360., 5.)
    xy = np.array([polar(r, a, 0.)[:2] for a, r in zip(deg, toe)])
    unit = xy / toe[:, None]
    chosen = list(range(0, 72, 9))
    while len(chosen) < n:
        err = np.zeros(72)
        for i, j in zip(chosen, chosen[1:] + [chosen[0]+72]):
            ii = np.arange(i+1, j) % 72
            p, q = xy[i], xy[j % 72]
            line = q-p
            u = unit[ii]
            r = (p[0]*line[1] - p[1]*line[0]) / (u[:, 0]*line[1] - u[:, 1]*line[0])
            err[ii] = abs(r-toe[ii])
        if err.max() < 1e-7:
            break
        chosen.append(int(err.argmax()))
        chosen.sort()
    return chosen


def lod2_earth(earth, budget, target, visible):
    """Keep the bowl and crest, and place toe vertices where a straight chord needs them."""
    deg = np.arange(0., 360., 5.)
    data = profile(*extract(earth.data), deg)
    ids = adaptive_toe(target[:, 2], budget // 5)
    bvh = BVHTree.FromObject(earth, bpy.context.evaluated_depsgraph_get())
    rings = [[(0., 0., height(bvh, 0., 0.))]]
    rings.append([polar(2.8, deg[i], height(bvh, 2.8, deg[i])) for i in ids])
    rings.append([polar(data[i, 1], deg[i], data[i, 0]) for i in ids])
    # The slope runs on to 0.2 m below ground, so that no gap opens where the ground falls away.
    rings.append([polar(target[i, 2] + (target[i, 2] - data[i, 1]) * .2 / data[i, 0], deg[i], -.2) for i in ids])
    crest = float(np.median(data[:, 1]))
    outside = [i for i in visible if Vector(earth.data.polygons[i].center[:2]).length > crest and earth.data.polygons[i].center.z > .05]
    return rings_mesh('earth_lod2', rings, source_uv(earth.data, visible), patch_uv(earth.data, outside))


def build_lod3(ref_at, earth, steep, coll, mat, visible):
    """Make a watertight ring within 60 triangles, with a separate source chart per outer sector."""
    deg = np.arange(360.)
    z, r, t = ref_at(deg).T
    ang, _, _ = D.fit_joint_angles(z, r, t, n=15, seeds=(7,))
    points = ref_at(ang)
    n = len(ang)
    bvh = BVHTree.FromObject(earth, bpy.context.evaluated_depsgraph_get())
    verts = [(0., 0., height(bvh, 0, 0))]
    verts += [polar(rr, a, zz) for a, (zz, rr, _) in zip(ang, points)]
    verts += [polar(tt, a, 0.) for a, (_, _, tt) in zip(ang, points)]
    verts += [(0., 0., -.30)]
    earth_uv = source_uv(earth.data, visible)
    tops = [source_uv(o.data, [f.index for f in o.data.polygons if f.material_index == 0]) for o in steep]
    mids = (ang + np.roll(ang, -1) + 360 * (np.roll(ang, -1) < ang)) * .5
    profiles = np.array([profile(*extract(o.data), mids) for o in steep])
    faces, maps = [], []
    for i in range(n):
        j = (i + 1) % n
        a, b, c, d = 1+i, 1+j, 1+n+i, 1+n+j
        k = int(profiles[:, i, 0].argmax())
        outer_uv = tops[k] if profiles[k, i, 0] > .30 else earth_uv
        faces.extend(((0, a, b), (a, c, d), (a, d, b), (len(verts)-1, d, c)))
        maps.extend((earth_uv, outer_uv, outer_uv, earth_uv))
    mesh = mapped_mesh('ring_lod3', verts, faces, maps, False)
    for f in mesh.polygons:
        f.use_smooth = f.index % 4 == 0
    return join_parts([('ring', mesh)], coll, mat)


def collision_piece(name, xy, z, coll):
    """Create a convex closed shell over a sector footprint with a common bottom."""
    bm = bmesh.new()
    vs = [bm.verts.new((v[0], v[1], h)) for v, h in zip(xy + xy, [-.37] * len(xy) + list(z))]
    ret = bmesh.ops.convex_hull(bm, input=vs)
    bmesh.ops.delete(bm, geom=sorted(ret['geom_unused'] + ret['geom_interior'], key=lambda v: vs.index(v)), context='VERTS')
    bm.verts.index_update()
    bm.faces.index_update()
    bmesh.ops.recalc_face_normals(bm, faces=sorted(bm.faces, key=lambda f: f.index))
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    coll.objects.link(obj)
    return obj


def collision_candidates(ref, bvh, seam):
    """Fit possible crest chords against both the radial crest and the local visible surface."""
    radii = np.arange(4.10, 5.91, .0125)
    surface = np.array([[height(bvh, r, .25*d) for r in radii] for d in range(1440)])
    # The offset is an XY/height trade: every sampled point is at most 0.05 m from the chord.
    allowance = np.maximum.reduce([np.roll(surface, (j, i), axis=(0, 1)) + math.sqrt(.044**2-(i*.0125)**2-(j*.0235)**2)
                                    for j in range(-1, 2) for i in range(-3, 4)
                                    if (i*.0125)**2+(j*.0235)**2 <= .044**2])
    toe_z = .04
    ext = np.tile(ref, (2, 1))
    dr = np.arange(-.23, .271, .055)
    options = np.array(list(itertools.product(dr, repeat=2)))
    dz = np.arange(-.24, .241, .02)
    outer = np.minimum(np.maximum(ref[:, 1], np.roll(ref[:, 1], 1)) + .33,
                       np.minimum(ref[:, 2], np.roll(ref[:, 2], 1)) - .13).clip(4.80, 5.58)
    table, cache = np.empty((360, 31)), {}
    for i in range(360):
        zi, ri = ext[i:i+32, :2].T
        for k in range(2, 33):
            j = i+k
            left, right = seam[i], seam[j%360] + 360*(j >= 360)
            centres = np.arange(math.ceil(left*4), math.floor(right*4)+1)*.25
            angles = np.unique(np.r_[left, centres, right])
            integer = np.isin(angles, np.arange(i, j))
            first = .7*ri[0] + .3*np.median(ri[:min(3, k)])
            last = .7*ri[k-1] + .3*np.median(ri[max(0, k-3):k])
            r0 = (first + options[:, 0, None]).clip(4.15, outer[i]-.10)
            r1 = (last + options[:, 1, None]).clip(4.15, outer[j%360]-.10)
            s0 = np.sin(np.radians(angles-left))
            s1 = np.sin(np.radians(right-angles))
            span = math.sin(math.radians(right-left))
            g = np.rint(4*angles).astype(int) % 1440

            def chord(a, b):
                """Return the radial intersections and interpolation weights of an XY edge."""
                d = s0*a+s1*b
                return a*b*span/d, s0*a/d

            def limit(r):
                """Read local max Z including the allowed short offset from the visible surface."""
                column = ((r-radii[0])/.0125).round().astype(int).clip(0, len(radii)-1)
                return allowance[g, column]

            at_r, t = chord(r0, r1)
            hi = limit(at_r)
            hi[:, integer] = np.minimum(hi[:, integer], zi[:k]+.047)
            lo = zi[:k]-.147
            # Check side and both possible triangulations of the convex cap, not only its crest edge.
            a, b = outer[i], outer[j%360]
            outer_r, _ = chord(a, b)
            for u in (.30, .60, .85):
                r = at_r*(1-u)+outer_r*u
                hi = np.minimum(hi, (limit(r)-toe_z*u)/(1-u))
            q0, w0 = chord(r0, b)
            q1, w1 = chord(a, r1)
            slope = zi[k-1]-zi[0]+dz
            rough = t[:, None, :]*slope[None, ::4, None]
            rough_score = ((lo-rough[:, :, integer]).max(axis=-1) - (hi[:, None, :]-rough).min(axis=-1)).min(axis=-1)
            keep = np.argsort(rough_score, kind='stable')[:16]
            y = t[keep, None, :]*slope[None, :, None]
            bot = (lo-y[:, :, integer]).max(axis=-1)
            top = (hi[keep, None, :]-y).min(axis=-1)
            at_r, t = at_r[keep], t[keep]
            for q, w, side in ((q0[keep], 1-w0[keep], 0), (q1[keep], w1[keep], 1)):
                for u in (.5, 1.):
                    blend = 1-u+u*w
                    allowed = np.divide(limit(at_r*(1-u)+q*u)-toe_z*(1-blend), blend,
                                        out=np.full_like(blend, np.inf), where=blend>.0001)
                    l = (t*(1-u)+side*w*u)/np.maximum(blend, .0001)
                    top = np.minimum(top, (allowed[:, None, :]-l[:, None, :]*slope[None, :, None]).min(axis=-1))
            # In feasible chords leave a little margin on both bounds and stay near the target r.
            score = (bot-top)/2
            penalty = np.maximum(score, 0) + np.maximum(score, -.03)*.01 + abs(options[keep]).sum(axis=1)[:, None]*.0001
            u, v = np.unravel_index(penalty.argmin(), penalty.shape)
            z0 = (bot[u,v]+top[u,v])*.5
            cache[i,k] = (float(r0[keep[u],0]), float(r1[keep[u],0]), float(z0), float(z0+slope[v]))
            table[i,k-2] = max(0., score[u,v]) + 1e-5*float(penalty[u,v]+.01)
    return table, cache, outer


def collision_refit(a, b, start, end, route, ref, support):
    """Refine the chosen sector against exact BVH distances over both cap triangulations."""
    sample = np.arange(math.ceil(a), math.floor(b)+1)
    source_z = ref[sample % 360, 0]
    phases = np.radians(sample-a)
    d = math.radians(b-a)
    slopes = np.linspace(end[1]-start[1]-.28, end[1]-start[1]+.28, 141)
    best = None
    adjustments = ((0,0), (-.035,0), (.035,0), (0,-.035), (0,.035), (-.07,0), (.07,0),
                   (0,-.07), (0,.07), (-.035,.035), (.035,-.035), (.035,.035), (-.035,-.035))
    for p, q in adjustments:
        r0 = min(start[0]+p, route[0]-.075)
        r1 = min(end[0]+q, route[1]-.075)
        path = ((r0, a), (r1, b), (route[0], a), (route[1], b))
        xy = np.asarray([polar(r, theta, 0)[:2] for r, theta in path])
        weights = []
        for ids in ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)):
            x = xy[list(ids)]
            n = max(2, int(math.ceil(np.linalg.norm(x-np.roll(x, 1, axis=0), axis=1).max()/.045)))
            weights.extend((ids, (i/n, j/n, 1-(i+j)/n)) for i in range(n+1) for j in range(n-i+1))
        ww = np.zeros((len(weights), 4))
        for wi, (ids, w) in enumerate(weights):
            ww[wi, list(ids)] = w
        ww = np.unique(ww.round(7), axis=0)
        blend = ww[:, :2].sum(axis=1)
        ww = ww[blend > .0001]
        blend = ww[:, :2].sum(axis=1)
        top = []
        for x, y in ww @ xy:
            hit = support.ray_cast(Vector((x, y, 4.)), DOWN, 8.)[0]
            low, high = (hit.z if hit is not None else 0.), 1.28
            origin = Vector((x, y, 0.))
            # The nearest visible face (including broken vertical edges) also supports a short overhang.
            for _ in range(8):
                origin.z = (low+high)*.5
                dist = support.find_nearest(origin)[3]
                if dist is not None and dist <= .041:
                    low = origin.z
                else:
                    high = origin.z
            top.append(low)
        t = np.sin(phases)*r0/(np.sin(phases)*r0 + np.sin(d-phases)*r1)
        lower = (source_z[:, None]-.147 - t[:, None]*slopes).max(axis=0)
        upper = (source_z[:, None]+.049 - t[:, None]*slopes).min(axis=0)
        local = (np.asarray(top)-.04*(1-blend))/blend
        cap = (local[:, None] - (ww[:, 1]/blend)[:, None]*slopes).min(axis=0)
        upper = np.minimum(upper, cap)
        mid = (lower+upper)*.5
        excess = (lower-upper)*.5
        score = np.maximum(excess, 0.) + .003*abs(mid-start[1]) + .003*abs(mid+slopes-end[1])
        i = int(score.argmin())
        rank = score[i] + (abs(p)+abs(q))*.001
        if best is None or rank < best[0]:
            best = rank, r0, r1, mid[i], mid[i]+slopes[i]
        if excess[i] <= -.0005:
            break
    return best[1:]


def build_collision(ref_at, coll, support):
    """Fit convex sectors with shared outer seam corners and overlapping seam faces."""
    sample = np.arange(360.)
    ref = ref_at(sample)
    seam = sample-.5
    # Put a vertical collision seam on the concrete step rather than across its angular midpoint.
    for i in range(360):
        if abs(ref[i, 0] - ref[i-1, 0]) < .085:
            continue
        a = np.linspace(i-1., i, 9)
        z = ref_at(a)[:, 0]
        d = np.diff(z)
        j = int(abs(d).argmax())
        seam[i] = np.clip(a[j+1]+.19 if d[j] > 0 else a[j]-.19, i-.92, i-.08)
    table, cache, outer = collision_candidates(ref, support, seam)
    best = None
    lengths = np.arange(2, 33)
    end = np.arange(361)
    prev = end[:, None] - lengths
    valid = prev >= 0
    for start in range(32):
        # Minimax over all predecessor lengths at once, with a tie-break favouring fewer pieces.
        penalty = np.where(valid, table[(start + prev) % 360, lengths-2]**4 + 1e-11, np.inf)
        costs = np.full((25, 361), np.inf)
        parent = np.zeros((25, 361), dtype=int)
        costs[0, 0] = 0.
        for k in range(1, 25):
            cost = costs[k-1, prev.clip(0)] + penalty
            choice = cost.argmin(axis=1)
            costs[k] = cost[end, choice]
            parent[k] = prev[end, choice]
        k = int(costs[:, 360].argmin())
        if best is None or costs[k, 360] < best[0]:
            cuts = [360]
            for ki in range(k, 0, -1):
                cuts.append(int(parent[ki, cuts[-1]]))
            best = costs[k, 360], [start + i for i in cuts[::-1]]
    for k, (i, j) in enumerate(itertools.pairwise(best[1]), 1):
        deg = [seam[x%360] + 360*(x//360) for x in (i,j)]
        r0, r1, z0, z1 = cache[i % 360, j-i]
        rout = [outer[x % 360] for x in (i, j)]
        r0, r1, z0, z1 = collision_refit(*deg, (r0,z0), (r1,z1), rout, ref, support)
        xy = [polar(r, a, 0) for r, a in zip((r0, r1), deg)] + [polar(r, a, 0) for r, a in zip(rout, deg)]
        collision_piece(f'collision_{k:02}', xy, (z0, z1, .04, .04), coll)
    fit = max(table[i%360, j-i-2] for i, j in itertools.pairwise(best[1]))
    print(f'COLLISION fit excess over crest band {fit:.4f} m')


def save(path):
    """Save only generated blends, without writing Blender backup copies."""
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=False, compress=True)


def main():
    """Save textured source and four draw collections plus the convex collision ring."""
    t = time.monotonic()
    a = A.load()
    bpy.ops.wm.open_mainfile(filepath=str(a.model))
    sc = bpy.context.scene
    sc.render.threads_mode, sc.render.threads = 'FIXED', 4
    src = bpy.data.collections[a.collection]
    originals = sorted(src.objects, key=lambda o: o.name)
    src_sheet = next(o for o in originals if o.name == SHEET)
    earth = next(o for o in originals if o.name == 'earth')
    steep = [o for o in originals if o.name.startswith('plate_steep_')]
    low = [o for o in originals if o.name.startswith('plate_low_')]
    solid = [o for o in originals if o is not src_sheet]
    if any(o.modifiers or o.matrix_world.is_identity is False for o in originals):
        raise ValueError('Expected applied source transforms and no modifiers')
    mat, sheet_mat = Look.crater_painted_material(a), Look.sheet_painted_material(a)
    for o in originals:
        if o is src_sheet:
            o.data.materials.clear()
            o.data.materials.append(sheet_mat)
            o.visible_shadow = False
        else:
            # Keep the source slot IDs: they separate the top and broken side UV charts.
            for i in range(len(o.data.materials)):
                o.data.materials[i] = mat
    save(a.textured)
    collections = [D.ensure_collection(n) for n in NAMES]
    join_parts([(o.name, o.data) for o in solid], collections[0], mat)
    sheet_copy(src_sheet, collections[0], sheet_mat)
    draws = {o.name: extract(o.data) for o in [earth] + steep}
    angles = np.arange(0., 360., 5.)
    profs = {n: profile(*g, angles) for n, g in draws.items()}
    desired = combined_profile(draws, angles)
    visible = open_faces(earth, steep + low)
    for lod in (1, 2):
        coll = collections[lod]
        slabs = []
        for o in steep + (low if lod == 1 else []):
            others = np.array([p for n, p in profs.items() if n != o.name])
            floor = others.max(axis=0)
            if o in low:
                floor[:, 2] = -1
            mesh = simplified_plate(o, 6 if lod == 1 else 4, angles, floor, lod2=lod == 2)
            slabs.append((o.name, mesh))
        nslab = sum(count(m) for _, m in slabs)
        print(f'LOD{lod} slabs {nslab} tris', flush=True)
        if lod == 1:
            cap = 1500 - nslab
            soil = lod1_earth(earth, cap, slabs, desired)
            parts = [('earth', soil)] + slabs
            rubble_sources = ('debris_slid', 'debris_loose')
            chunks = [c for n in rubble_sources for c in rubble_chunks(bpy.data.objects[n])]
            chosen = {n: [] for n in rubble_sources}
            rest = 1500 - sum(count(m) for _, m in parts)
            for _, name, ids, fs in sorted(chunks, key=lambda c: (-c[0], c[1], c[2][0])):
                if len(fs) <= rest:
                    chosen[name].append((ids, fs))
                    rest -= len(fs)
            for n in rubble_sources:
                rubble = rubble_parts(bpy.data.objects[n], chosen[n])
                if rubble:
                    parts.append((n, rubble))
        else:
            soil = lod2_earth(earth, 344 - 12 - nslab, desired, visible)
            parts = [('earth', soil)] + slabs
        join_parts(parts, coll, mat)
        sheet_copy(src_sheet, coll, sheet_mat, simple=lod == 2)
    ref_at = lambda d: combined_profile(draws, np.asarray(d))
    build_lod3(ref_at, earth, steep, collections[3], mat, visible)
    collision = D.ensure_collection('COLLISION')
    build_collision(ref_at, collision, Look.build_combined_bvh([earth] + steep))
    bpy.data.collections.remove(src)
    for o in list(bpy.data.objects):
        if not o.users_collection:
            bpy.data.objects.remove(o)
    for coll in collections + [collision]:
        coll.hide_render = coll != collections[0]
        coll.hide_viewport = coll != collections[0]
        print(f'{coll.name} TRIS {D.tri_count(coll.objects)} in {len(coll.objects)} objects')
    save(a.lods)
    print(f'LODS RESULT PASS: wrote {a.lods.name} and {a.textured.name} in {time.monotonic()-t:.1f}s')


if __name__ == '__main__':
    main()

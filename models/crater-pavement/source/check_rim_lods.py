"""Check the saved pavement LODs and collision against the approved source geometry."""
import hashlib
import json
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_lods as B
from build_lods import A, D

TOL = (.05, .15, .35)
DEG = np.arange(360.)


def meshes(coll):
    """Return the collection's mesh objects in stable name order."""
    return sorted((o for o in coll.objects if o.type == 'MESH'), key=lambda o: o.name)


def parts(obj):
    """Read source-part membership, keeping measured positions in world coordinates."""
    mesh = obj.data
    names = json.loads(obj['source_parts'])
    ids = np.array([x.value for x in mesh.attributes[B.PART].data])
    return {n: B.extract(mesh, obj.matrix_world, ids == i) for i, n in enumerate(names)}


def geom_hash(obj):
    """Hash ordered world vertices, indexed polygon loops, UVs and split normals."""
    mesh = obj.data
    digest = hashlib.sha256()
    digest.update(np.asarray([tuple(obj.matrix_world @ v.co) for v in mesh.vertices], dtype='<f4').tobytes())
    digest.update(np.asarray([(p.loop_total, p.use_smooth) for p in mesh.polygons], dtype='<i4').tobytes())
    digest.update(np.asarray([l.vertex_index for l in mesh.loops], dtype='<i4').tobytes())
    if mesh.uv_layers.active:
        digest.update(np.asarray([tuple(l.vector) for l in mesh.uv_layers.active.uv], dtype='<f4').tobytes())
    digest.update(np.asarray([tuple(n.vector) for n in mesh.corner_normals], dtype='<f4').tobytes())
    return digest.hexdigest()


def no_texture_area(obj):
    """Count triangles that cover less than 0.05 square texels: DCS gets no surface direction for them and draws dark dots."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    uv = np.array([tuple(l.vector) for l in mesh.uv_layers.active.uv])
    p = uv[np.array([tuple(t.loops) for t in mesh.loop_triangles])]
    a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    return int((abs(a[:, 0]*b[:, 1] - a[:, 1]*b[:, 0])/2*2048**2 < .05).sum())


def snapshot_approved(a):
    """Read approved draw geometry, including loop UVs, flat flags and authored corner normals."""
    bpy.ops.wm.open_mainfile(filepath=str(a.model))
    originals = meshes(bpy.data.collections[a.collection])
    stats = {}
    for o in originals:
        m = o.data
        stats[o.name] = (B.extract(m, o.matrix_world), [tuple(x.vector) for x in m.uv_layers.active.uv],
                         [tuple(x.vector) for x in m.corner_normals], [p.use_smooth for p in m.polygons])
    return stats


def compare_lod0(obj, sheet, approved, ok):
    """Compare the joined geometry, UVs and shading with the read-only model rather than itself."""
    stats = {k: v for k, v in approved.items() if k != B.SHEET}
    vref, fref, uv, normals, smooth = [], [], [], [], []
    for (v, f), u, n, s in stats.values():
        fref.extend(f + len(vref))
        vref.extend(v)
        uv.extend(u)
        normals.extend(n)
        smooth.extend(s)
    vs, ts = B.extract(obj.data, obj.matrix_world)
    ok(np.array_equal(vref, vs) and np.array_equal(fref, ts), 'LOD0 joined vertices and triangles match approved source')
    m = obj.data
    ok(np.array_equal(uv, [tuple(x.vector) for x in m.uv_layers.active.uv]), 'LOD0 loop UVs match approved source')
    ok(smooth == [p.use_smooth for p in m.polygons], 'LOD0 flat/smooth face flags match approved source')
    have = np.array([tuple(x.vector) for x in m.corner_normals])
    err = float(np.abs(have - normals).max()) if have.shape == np.shape(normals) else float('inf')
    ok(err <= .001, f'LOD0 split normals differ by {err:.6f} (limit .001)')
    v, f = B.extract(sheet.data, sheet.matrix_world)
    (v0, f0), u0, _, _ = approved[B.SHEET]
    ok(np.array_equal(v, v0) and np.array_equal(f, f0) and np.array_equal(u0, [tuple(x.vector) for x in sheet.data.uv_layers.active.uv]),
       'LOD0 sheet geometry and UVs match approved source')


def shell_geometry(o, ok):
    """Check closed convex positive-volume pieces, returning their world-space triangles."""
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.normal_update()
    closed = all(len(e.link_faces) == 2 and e.is_contiguous for e in bm.edges)
    convex = all((v.co - f.verts[0].co).dot(f.normal) <= 1e-4 for f in bm.faces for v in bm.verts)
    ok(closed and convex and bm.calc_volume(signed=True) > 0, f'{o.name} closed, outward and convex')
    bm.free()
    return B.extract(o.data, o.matrix_world)


def protrusion(verts, tris, support):
    """Measure outside distance on collision faces sampled at at most 5 cm spacing."""
    worst = 0., (0., 0., 0.)
    for tri in tris:
        a, b, c = verts[tri]
        if max(a[2], b[2], c[2]) <= 0:
            continue
        n = max(1, int(np.ceil(max(np.linalg.norm(a-b), np.linalg.norm(b-c), np.linalg.norm(c-a))/.05)))
        for i in range(n+1):
            for j in range(n-i+1):
                x, y, z = a + ((b-a)*i + (c-a)*j)/n
                if z <= 0:
                    continue
                loc = support.ray_cast(Vector((x, y, 4.)), B.DOWN, 8.)[0]
                if loc is not None and z <= loc.z + 1e-6:
                    continue
                _, _, _, d = support.find_nearest(Vector((x, y, z)))
                if d is None or d > worst[0]:
                    worst = d if d is not None else float('inf'), (float(x), float(y), float(z))
    return worst


def check_collision(a, shells, contour, visible, ok):
    """Measure every one-degree cross section of the convex ring in world coordinates."""
    ok(0 < len(shells) <= a.collision['max_parts'], f'collision pieces {len(shells)} (max {a.collision["max_parts"]})')
    ok([o.name for o in shells] == [f'collision_{i+1:02}' for i in range(len(shells))], 'collision names are consecutive')
    ok(all(not o.data.materials for o in shells), 'collision meshes have no materials')
    nt = D.tri_count(shells)
    ok(nt <= a.collision['max_tris'], f'collision triangles {nt} (max {a.collision["max_tris"]})')
    tops, bottoms, inside, outside, exposed = [], [], [], [], []
    vref, tref = [], []
    for v, t in visible.values():
        tref.extend(t + len(vref))
        vref.extend(v)
    support = BVHTree.FromPolygons(vref, tref, all_triangles=True)
    for o in shells:
        vs, ts = shell_geometry(o, ok)
        exposed.append(protrusion(vs, ts, support))
        edges = np.unique(np.sort(np.concatenate((ts[:, [0, 1]], ts[:, [1, 2]], ts[:, [2, 0]])), axis=1), axis=0)
        r, z = B.xy_profile(vs, edges, DEG)
        tops.append(z.max(axis=1))
        bottoms.append(np.where(r > 0, z, 9.).min(axis=1))
        outside.append(r.max(axis=1))
        # The closest point of each projected edge (not merely its vertices).
        p, q = vs[edges[:, 0], :2], vs[edges[:, 1], :2]
        line = q-p
        norm = (line*line).sum(axis=1)
        f = np.divide(-(p*line).sum(axis=1), norm, out=np.zeros_like(norm), where=norm>1e-14).clip(0, 1)
        inside.extend(np.linalg.norm(p+line*f[:, None], axis=1))
    if not tops:
        ok(False, 'collision ring has no solid sectors')
        return
    top = np.max(tops, axis=0)
    bottom = np.min(bottoms, axis=0)
    solid = np.max(np.array(tops) - np.array(bottoms), axis=0)
    radial = np.max(outside, axis=0)
    gaps = np.flatnonzero(solid < .40 - 1e-6)
    ok(len(gaps) == 0, f'collision ring has >=0.40 m of solid height in {360-len(gaps)}/360 directions (first gaps {gaps[:6].tolist()})')
    hit = top > -8.
    if hit.any():
        delta = (top - contour[:, 0])[hit]
        lo, hi = float(delta.min()), float(delta.max())
        ok(lo >= -.15 - 1e-6 and hi <= .05 + 1e-6, f'collision top vs crest {lo:+.3f} .. {hi:+.3f} m (limit -0.15 .. +0.05)')
        ok(np.max(bottom[hit]) <= -.30 + 1e-6, f'collision floor {np.max(bottom[hit]):+.3f} m (must reach -0.30)')
        # Check EVERY piece: a deeper neighbouring piece cannot hide a raised bottom.
        raised = [o.name for o, bot in zip(shells, bottoms) if np.any((bot < 8.) & (bot > -.30 + 1e-6))]
        ok(not raised, f'collision every piece reaches -0.30 m (raised {raised})')
        worst = float(max(0., (radial - contour[:, 2]).max()))
        ok(worst <= .05 + 1e-6, f'collision outer edge protrudes {worst:.3f} m beyond outline (limit .05)')
    ok(min(inside) >= 3., f'collision clear of inner 3 m disk: {min(inside):.3f} m')
    worst_piece = max(range(len(exposed)), key=lambda i: exposed[i][0])
    dist, at = exposed[worst_piece]
    # 0.07 m, decided by the lead: as close as tyres rested on the approved dirt crater's rim in DCS.
    ok(dist <= .07 + 1e-6,
       f'collision protrudes {dist:.3f} m above local visible surface at {shells[worst_piece].name} '
       f'{tuple(round(c, 3) for c in at)} (limit .07)')


def check_file(a, path, approved):
    """Open one generated copy, run the same tests, and return the full failure list."""
    bpy.ops.wm.open_mainfile(filepath=str(path))
    failures = []

    def ok(test, message):
        """Print and record an assertion without masking later checks."""
        print(('PASS ' if test else 'FAIL ') + message)
        if not test:
            failures.append(message)

    required = B.NAMES + ('COLLISION',)
    missing = [n for n in required if n not in bpy.data.collections]
    ok(not missing, f'required collections present (missing {missing})')
    if missing:
        return failures
    expected = {n: g for n, (g, *_) in approved.items()}
    crest_src = {n: g for n, g in expected.items() if n != B.SHEET and n != 'debris_loose'}
    toe_src = {n: g for n, g in expected.items() if n == 'earth' or n.startswith('plate_steep_')}
    contour = B.combined_profile(toe_src, DEG)
    crest = B.combined_profile(crest_src, DEG[::5])[:, 0]
    names_expected = {
        0: set(expected) - {B.SHEET},
        1: {n for n in expected if n == 'earth' or n.startswith('plate_')},
        2: set(toe_src),
        3: {'ring'},
    }
    for i, spec in enumerate(a.lod_specs):
        name = spec['name']
        objects = meshes(bpy.data.collections[name])
        bodies = [o for o in objects if 'source_parts' in o]
        sheets = [o for o in objects if o.name.startswith(B.SHEET)]
        rings = [o for o in objects if o.name.startswith('thrown_dirt')]
        ok(len(bodies) == 1 and len(sheets) == (i < 3) and len(rings) == 1
           and len(objects) == len(bodies) + len(sheets) + len(rings),
           f'{name} one crater mesh, the expected sheets and one thrown-earth ring')
        if len(bodies) != 1:
            continue
        obj = bodies[0]
        ok(all(not o.visible_shadow for o in sheets + rings), f'{name} sheets cast no shadows')
        ring_tris = sum(len(p.vertices) - 2 for o in rings for p in o.data.polygons)
        ok(ring_tris <= 200 and all(p.normal.z > 0.999 for o in rings for p in o.data.polygons),
           f'{name} thrown-earth ring {ring_tris} triangles, faces up')
        lo, hi = spec['tris']
        # The approved LOD0 and the LOD1 slab budget are for the main draw mesh, plus the dust sheet; the earth ring is constant.
        n = D.tri_count(bodies if i < 2 else bodies + sheets)
        scope = f' + {D.tri_count(sheets)} sheet triangles' if i < 2 else ' total'
        ok(lo <= n <= hi, f'{name} triangles {n} in {lo}..{hi}{scope}')
        geom = parts(obj)
        actual = {n for n, (_, ts) in geom.items() if len(ts)}
        absent = sorted(names_expected[i] - actual)
        extra = sorted(actual - names_expected[i] - ({'debris_loose', 'debris_slid'} if i == 1 else set()))
        ok(not absent and not extra, f'{name} plate/source parts (missing {absent}; extra {extra})')
        ok(all(0 <= v <= 1 for o in objects for l in o.data.uv_layers.active.uv for v in l.vector), f'{name} UVs inside atlas')
        if i == 0 and sheets:
            compare_lod0(obj, sheets[0], approved, ok)
        if i == 3:
            bm = bmesh.new()
            bm.from_mesh(obj.data)
            ok(all(e.is_manifold and e.is_contiguous for e in bm.edges), f'{name} ring is watertight')
            bm.free()
        if i:
            shape = {n: g for n, g in geom.items() if n != 'debris_loose'}
            toe = {n: g for n, g in geom.items() if n in toe_src or n == 'ring'}
            dz = abs(B.combined_profile(shape, DEG[::5])[:, 0] - crest)
            dr = abs(B.combined_profile(toe, DEG[::5])[:, 2] - contour[::5, 2])
            ok(dz.max() <= TOL[i-1] + 1e-6, f'{name} crest error {dz.max():.3f} m at {5*dz.argmax()}° (limit {TOL[i-1]:.2f})')
            ok(dr.max() <= TOL[i-1] + 1e-6, f'{name} Z=0 outline error {dr.max():.3f} m at {5*dr.argmax()}° (limit {TOL[i-1]:.2f})')
        for o in objects:
            flat = no_texture_area(o)
            ok(flat == 0, f'{name}/{o.name} triangles without texture area {flat} (limit 0; DCS draws them as dark dots)')
        for o in objects:
            print(f'HASH {name}/{o.name} {geom_hash(o)}')
    shells = meshes(bpy.data.collections['COLLISION'])
    check_collision(a, shells, contour, toe_src, ok)
    for n in required:
        for o in meshes(bpy.data.collections[n]):
            ok(not o.modifiers and o.matrix_world == Matrix.Identity(4), f'{n}/{o.name} applied transforms, no modifiers')
            if n == 'COLLISION':
                print(f'HASH {n}/{o.name} {geom_hash(o)}')
    if failures:
        print('FAILED ASSERTIONS: ' + ' | '.join(failures))
    return failures


def break_copy(a, target, case):
    """Make a persisted fault fixture by modifying a fresh read of the generated blend."""
    bpy.ops.wm.open_mainfile(filepath=str(a.lods))
    shells = meshes(bpy.data.collections['COLLISION'])
    if case == 'missing-collision':
        bpy.data.objects.remove(shells[len(shells)//2], do_unlink=True)
    elif case == 'raised-collision':
        for v in shells[len(shells)//2].data.vertices:
            v.co.z += .30
    else:
        lod = bpy.data.collections[B.NAMES[2 if case == 'flat-lod2' else 1]]
        obj = next(o for o in lod.objects if 'source_parts' in o)
        mesh = obj.data
        names = json.loads(obj['source_parts'])
        ids = [r.value for r in mesh.attributes[B.PART].data]
        if case == 'flat-lod2':
            idx = sorted({i for f, k in zip(mesh.polygons, ids) if names[k].startswith('plate_steep_') for i in f.vertices})
            for i in idx:
                mesh.vertices[i].co.z *= .5
        else:
            name = 'plate_steep_10'
            idx = sorted({i for f, k in zip(mesh.polygons, ids) if names[k] == name for i in f.vertices})
            bm = bmesh.new()
            bm.from_mesh(mesh)
            bm.verts.ensure_lookup_table()
            bmesh.ops.delete(bm, geom=[bm.verts[i] for i in idx], context='VERTS')
            bm.to_mesh(mesh)
            bm.free()
    B.save(target)


def main():
    """Check the normal build (or one fixture) and optionally write the four broken copies."""
    a = A.load()
    args = A.args()[1:]
    approved = snapshot_approved(a)
    if args == ['--make-broken']:
        folder = a.build / 'broken_test'
        folder.mkdir(parents=True, exist_ok=True)
        for case in ('missing-collision', 'raised-collision', 'flat-lod2', 'missing-lod1-plate'):
            break_copy(a, folder / (case + '.blend'), case)
        print('BROKEN COPIES RESULT PASS')
        return
    if not args:
        bpy.ops.wm.open_mainfile(filepath=str(a.textured))
        for o in meshes(bpy.data.collections[a.collection]):
            print(f'HASH TEXTURED/{o.name} {geom_hash(o)}')
    failures = check_file(a, Path(args[0]) if args else a.lods, approved)
    print(f'RIM-LODS RESULT FAIL {len(failures)}' if failures else 'RIM-LODS RESULT PASS')
    sys.exit(bool(failures))


if __name__ == '__main__':
    main()

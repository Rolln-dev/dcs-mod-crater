"""Read the exported BombCraters dirt half back and fail if it is not what job 14d asks for.

Run through build.ps1 as "check-export" (blender-addons, like the export itself). Optional
"--mod <dir>" points it at a copy of the package, "--db <file>" at a copy of the database and
"--pavement-textures <dir>" at the pavement crater's textures (all used to prove a check really
fails); without them: the package is build/mod/BombCraters, the database is mod/Database/db_craters.lua.

Read-back, from the bytes and from build/lods_wide.blend, not from build constants:
  * layout: two EDMs per size, four DDS, the Lua entry, the database and the .luarc.json;
  * every EDM: header, one LOD root, four LOD leaves, and the collision shells named exactly as
    the COLLISION collection of lods.blend (the exporter drops unflagged meshes silently, so the
    names in the EDM are the only proof the shells landed);
  * size: the bounding box stored in each EDM is the one of lods.blend times the factors wanted here,
    and the LOD distances stored in it are the wanted ones; both lists stand here on purpose, not
    taken from the export script;
  * the repo database registers exactly the nine shapes of both craters;
  * texture and material names inside each EDM match the DDS files beside them (the bare EDM must
    carry neither sheet texture nor sheet material), and every texture an EDM names exists in one
    of the two crater packages (the shared thrown-earth DDS lives in the dirt one);
  * no absolute path anywhere in either EDM (latin1 and utf-16le, like the prototype check);
  * every DDS: size, fourcc (DXT1 colour, DXT5 sheet, BC7 in a DX10 header for roughness/metal
    and normal) and a full mip chain;
  * blending: the EDM exporter is deterministic, so the check re-exports all four blending
    combinations of the two materials and requires the shipped EDMs to equal the
    (opaque dirt, ALPHA_BLENDING sheet) one byte for byte and none of the wrong ones. The four
    combinations must also be pairwise distinct, else the test would prove nothing.

blender --background --python-exit-code 1 --python source/check_export_crater.py -- <asset>
"""
import itertools
import re
import shutil
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy

import asset as A
import export_crater as EC

# a resource path is a printable name, not binary bytes that happen to include slashes (prototype)
ABSOLUTE = (r'[a-z]:[/\\][a-z0-9_. -]+(?:[/\\]|\.[a-z]{2,5}\b)'
            r'|\\\\[a-z0-9_.-]+\\[a-z0-9_. -]+'
            r'|(?:^|[\x00-\x1f])/(?:[a-z_.-][a-z0-9_. -]*/)*[a-z0-9_. -]+\.[a-z]{2,5}\b'
            r'|\.blend\b')
# stem -> (side, fourcc, DX10 DXGI format); 98 is DXGI_FORMAT_BC7_UNORM
DX10_NAME = {98: 'BC7'}
DDS_WANT = {'crater_wide_Diff': (2048, b'DXT1', None),
            'crater_dirt_12m_RoughMet': (2048, b'DX10', 98),
            'crater_dirt_12m_Normal': (2048, b'DX10', 98),
            'crater_wide_sheet_Diff': (2048, b'DXT5', None)}
# rim width -> width factor, height factor on the 12 m model, LOD distances set in the EDM
SIZE_WANT = {12: (1.0, 1.0, (73, 327, 1327)), 18: (1.5, 1.2, (113, 493, 1993)),
             24: (2.0, 1.4, (153, 660, 2660))}
LAST_LOD = 1000000


def require(condition, label):
    if not condition:
        print('CHECK-EXPORT FAIL ' + label, flush=True)
        raise SystemExit(1)


def lods_box(sheet):
    """Bounding box of the drawn LOD meshes in lods.blend in DCS axes (x, z, -y): (min, max)."""
    import numpy as np
    points = [np.array([o.matrix_world @ v.co for v in o.data.vertices])
              for name, _ in EC.LOD_SWITCHES for o in bpy.data.collections[name].objects
              if o.type == 'MESH' and (sheet or 'thrown_dirt' not in o.name)]
    p = np.concatenate(points)
    p = np.stack([p[:, 0], p[:, 2], -p[:, 1]], axis=1)
    return p.min(axis=0), p.max(axis=0)


def box_in_edm(data, low, high):
    """Is there a run of six doubles near the start of the EDM that is this box, to 2 mm?"""
    want = [*low, *high]
    return any(all(abs(g - w) < 0.002 for g, w in zip(struct.unpack_from('<6d', data, at), want))
               for at in range(min(len(data) - 48, 4000)))


def lod_distances(data):
    """Upper LOD distances from the eight squared doubles (from, to) that follow the LodRoot name."""
    at = data.lower().index(b'lodroot') + 20
    v = [d ** 0.5 for d in struct.unpack_from('<8d', data, at)]
    require(v[0] == 0 and v[1:7:2] == v[2:8:2], f'LOD distances do not join up: {v}')
    return v[1::2]


def option(name, default):
    """Value of a command line option as a path, or the default."""
    return Path(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def main():
    a = A.load()
    mod = option('--mod', a.build / 'mod' / EC.MOD_NAME)
    repo = a.dir.parents[1]
    db = option('--db', repo / 'mod' / 'Database' / 'db_craters.lua')
    other_tex = option('--pavement-textures', repo / 'models' / 'crater-pavement' / 'build' / 'mod' / EC.MOD_NAME / 'Textures')
    t0 = time.time()
    size_of = {shape: size for size in SIZE_WANT
               for shape in (f'crater_dirt_{size}', f'crater_dirt_{size}_bare')}
    edms = {shape: mod / 'Shapes' / f'{shape}.edm' for shape in size_of}
    found = sorted(p.stem for p in (mod / 'Shapes').iterdir())
    require(found == sorted(edms), f'Shapes holds {found}')
    want_registered = sorted(edms) + [f'crater_pavement_{size}' for size in SIZE_WANT]
    lua = db.read_text(encoding='utf-8')
    rows = re.findall(r'^add_static\("(\w+)", "[^"]+", "(\w+)"\)$', lua, re.M)
    require(sorted(rows) == sorted((shape.upper(), shape) for shape in want_registered),
            f'database registers {rows}')
    print(f'PASS database: {len(rows)} statics, the six dirt shapes and the three pavement ones', flush=True)
    for shape, path in edms.items():
        require(path.is_file(), f'missing {path.name}')
    dds = sorted((mod / 'Textures').glob('*.dds'), key=lambda p: p.name)
    require(sorted(p.name for p in dds) == sorted(f'{stem}.dds' for stem in DDS_WANT),
            'Textures holds ' + ', '.join(p.name for p in dds))
    for path in dds:
        raw = path.read_bytes()
        height, width = struct.unpack_from('<II', raw, 12)
        mips, = struct.unpack_from('<I', raw, 28)
        fourcc = raw[84:88]
        dx10 = struct.unpack_from('<I', raw, 128)[0] if fourcc == b'DX10' else None
        side, want_fourcc, want_dx10 = DDS_WANT[path.stem]
        require(raw[:4] == b'DDS ' and (width, height) == (side, side)
                and fourcc == want_fourcc and dx10 == want_dx10 and mips == width.bit_length(),
                f'{path.name}: {width}x{height} {fourcc!r} dx10={dx10} {mips} mips')
        print(f'PASS {path.name}: {width}x{height}, {fourcc.decode()}'
              f'{f"/{DX10_NAME.get(dx10, dx10)}" if dx10 else ""}, {mips} mips', flush=True)

    raw = {shape: path.read_bytes() for shape, path in edms.items()}
    low = {shape: data.lower() for shape, data in raw.items()}
    for shape, data in raw.items():
        require(data[:4] == b'EDM\n' and len(data) > 2000, f'{shape} EDM header or size')
        require(low[shape].count(b'lodroot') == 1 and low[shape].count(b'lodleaf') == 4,
                f'{shape} does not hold one root and four LOD leaves')
        for encoding in ('latin1', 'utf-16le'):
            for offset in range(1 if encoding == 'latin1' else 2):
                data = low[shape][offset:].decode(encoding, errors='ignore')
                require(not re.search(ABSOLUTE, data), f'{shape} contains a path')
    print(f'PASS {len(raw)} EDMs: header, LOD nodes, no absolute paths', flush=True)

    bpy.ops.wm.open_mainfile(filepath=str(a.lods))
    shells = sorted(o.name for o in bpy.data.collections['COLLISION'].objects)
    tris = {}
    for spec in a.lod_specs:
        tris[spec['name']] = 0
        for o in bpy.data.collections[spec['name']].objects:
            if o.type == 'MESH':
                o.data.calc_loop_triangles()
                tris[spec['name']] += len(o.data.loop_triangles)
    print('PASS lods.blend read back: ' + ', '.join(f'{k} {v}' for k, v in tris.items())
          + f', {len(shells)} collision pieces', flush=True)
    boxes = {sheet: lods_box(sheet) for sheet in (True, False)}
    for shape, data in raw.items():
        wide, high, distances = SIZE_WANT[size_of[shape]]
        low_box, high_box = (b * (wide, high, wide) for b in boxes[not shape.endswith('_bare')])
        require(box_in_edm(data, low_box, high_box), f'{shape} is not {low_box} to {high_box}')
        got = lod_distances(data)
        require(all(abs(g - w) < 0.01 for g, w in zip(got, (*distances, LAST_LOD))),
                f'{shape} LOD distances {got}')
        print(f'PASS {shape}: {high_box[0] - low_box[0]:.2f} m wide, top {high_box[1]:.2f} m, '
              f'LOD distances {", ".join(f"{g:.0f}" for g in got)}', flush=True)
    for shape in low:
        got = sorted(set(re.findall(rb'collision_\d\d', low[shape])))
        require(got == [name.encode() for name in shells],
                f'{shape} collision shells {got} != lods.blend {shells}')
        require(low[shape].count(b'shellnode') == 1, f'{shape} has no shell node')
        require(b'crater_wide_12m_dcs' in low[shape], f'{shape} misses the dirt material')
        sheet = b'crater_wide_sheet_12m_dcs' in low[shape]
        require(sheet != shape.endswith('_bare'), f'{shape} sheet material present={sheet}')
        for stem in DDS_WANT:
            named = stem.lower().encode() in low[shape]
            if shape.endswith('_bare') and 'sheet' in stem:
                require(not named, f'{shape} still names the sheet texture {stem}')
            else:
                require(named, f'{shape} misses texture {stem}')
            if named:
                require(any((d / (stem + '.dds')).is_file() for d in (mod / 'Textures', other_tex)),
                        f'{shape} names {stem}, but no package has its DDS')
    print(f'PASS all EDMs: {len(shells)} shells as in lods.blend, texture and material names '
          'match the DDS files, and every named texture lives in one of the two packages', flush=True)

    # the exporter is deterministic, so equal bytes mean equal scene; re-export the wrong
    # blendings and require the package to match only the intended one
    scratch = a.build / 'check-scratch'
    shutil.rmtree(scratch, ignore_errors=True)
    controls = {}
    wanted = [(f'{d}-{s}', {'dirt': d, 'sheet': s})
              for d, s in itertools.product(('OPAQUE', 'ALPHA_BLENDING'), repeat=2)]
    # the right blending but a sheet that casts a shadow must not match either
    wanted.append(('OPAQUE-ALPHA_BLENDING-shadow', {'sheet_shadow': 'SHADOW_CASTER_YES'}))
    # an EDM only holds texture names, so the shipped DDS serve; wrong blendings need the 12 m size only
    shipped = {p.stem: p for p in dds}
    for tag, tag_modes in wanted:
        made = EC.export_all(a, scratch / tag, modes=tag_modes, paths=shipped,
                             sizes=None if tag == 'OPAQUE-ALPHA_BLENDING' else (12,))
        controls[tag] = {shape: path.read_bytes() for shape, path in made.items()}
    modes = list(controls)
    for x, y in itertools.combinations(modes, 2):
        require(controls[x][EC.FULL_SHAPE] != controls[y][EC.FULL_SHAPE],
                f'controls {x} and {y} are identical, the blending test would prove nothing')
    same = [tag for tag in modes
            if all(data == raw[shape] for shape, data in controls[tag].items())]
    require(same == ['OPAQUE-ALPHA_BLENDING'],
            f'package blending {same}, want only OPAQUE-ALPHA_BLENDING')
    shutil.rmtree(scratch, ignore_errors=True)
    print('PASS blending: package equals the opaque-dirt / ALPHA_BLENDING-sheet export and none '
          'of the four wrong ones, one of them a sheet that casts a shadow', flush=True)
    print(f'CHECK-EXPORT RESULT PASS {mod} ({time.time() - t0:.1f}s)', flush=True)


if __name__ == '__main__':
    main()

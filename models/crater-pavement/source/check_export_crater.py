"""Read the pavement crater's exported shapes and textures back and fail if they are not what job 14d asked for.

Same tests as the dirt crater's check_export_crater.py, whose helpers it uses: names, bounding box and LOD distances of every EDM against
lods_wide.blend and against the table below (on purpose not taken from the export script), collision pieces by name, texture and
material names, no absolute path, DDS format and mips, and blending proved by exporting the wrong ones too.
New here: the thrown-earth ring sits in all four LODs with its faces up and its geometry repeats in every EDM, and the
dust-and-crack sheet and the earth keep 0.02 m apart, earth on top; the shared earth DDS must exist in the dirt package
(option --dirt-textures), not here. With "--package <dir>" it also checks the finished mod (mod/package.ps1): all nine
shapes registered and present, files identical to both builds.

blender --background --python-exit-code 1 --python source/check_export_crater.py -- <asset> [--mod <dir>] [--package <dir>]
"""
import itertools
import re
import shutil
import struct
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy
import numpy as np

import asset as A
import export_crater as EC

sys.modules['export_crater'] = EC.E          # the dirt crater's check imports its own export script by this name
D = EC.dirt_script('check_export_crater')
sys.modules['export_crater'] = EC
require = D.require
STEM = 'crater_pavement_12m'
DDS_WANT = {f'{STEM}_Diff': (2048, b'DXT1', None), f'{STEM}_RoughMet': (2048, b'DX10', 98),
            f'{STEM}_Normal': (2048, b'DX10', 98), f'{STEM}_sheet_Diff': (2048, b'DXT5', None)}
EARTH_DDS = 'crater_wide_sheet_Diff'   # shared with the dirt crater, lives in its package only
# rim width -> width factor, height factor on the 12 m model, LOD distances set in the EDM
SIZE_WANT = {12: (1.0, 1.0, (73, 327, 1327)), 18: (1.50, 1.15, (113, 493, 1993)),
             24: (2.00, 1.30, (153, 660, 2660))}


def option(name):
    """Value of a command line option as a path, or None."""
    return Path(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else None


def drawn_box():
    """Bounding box of the drawn LOD meshes in lods_wide.blend in DCS axes (x, z, -y)."""
    p = np.concatenate([np.array([o.matrix_world @ v.co for v in o.data.vertices])
                        for name, _ in EC.E.LOD_SWITCHES for o in bpy.data.collections[name].objects
                        if o.type == 'MESH'])
    p = np.stack([p[:, 0], p[:, 2], -p[:, 1]], axis=1)
    return p.min(axis=0), p.max(axis=0)


def check_dds(path):
    """Size, format and full mip chain of one texture."""
    raw = path.read_bytes()
    height, width = struct.unpack_from('<II', raw, 12)
    mips, = struct.unpack_from('<I', raw, 28)
    fourcc = raw[84:88]
    dx10 = struct.unpack_from('<I', raw, 128)[0] if fourcc == b'DX10' else None
    side, want_fourcc, want_dx10 = DDS_WANT[path.stem]
    require(raw[:4] == b'DDS ' and (width, height) == (side, side) and fourcc == want_fourcc and dx10 == want_dx10
            and mips == width.bit_length(), f'{path.name}: {width}x{height} {fourcc!r} dx10={dx10} {mips} mips')


def check_package(package, builds):
    """The finished mod: every shape registered once and present, every file identical to the build it came from."""
    lua = (package / 'Database/db_craters.lua').read_text(encoding='utf-8')
    rows = sorted(re.findall(r'^add_static\("(\w+)", "[^"]+", "(\w+)"\)$', lua, re.M))
    want = sorted([f'crater_dirt_{size}{bare}' for size in SIZE_WANT for bare in ('', '_bare')] +
                  [f'crater_pavement_{size}' for size in SIZE_WANT])
    require(rows == sorted((s.upper(), s) for s in want), f'package registers {rows}')
    require(sorted(p.stem for p in (package / 'Shapes').iterdir()) == want, 'package shapes differ from the registered ones')
    source = {p.relative_to(b).as_posix(): p for b in builds for sub in ('Shapes', 'Textures') for p in (b / sub).iterdir()}
    have = {p.relative_to(package).as_posix(): p for sub in ('Shapes', 'Textures') for p in (package / sub).iterdir()}
    require(sorted(source) == sorted(have), 'package files differ from the two builds')
    require(all(have[k].read_bytes() == source[k].read_bytes() for k in have), 'a package file is not the one of its build')
    require((package / 'entry.lua').is_file(), 'package has no entry.lua')
    print(f'PASS package: {len(rows)} statics registered, {len(have)} files identical to the builds', flush=True)


def main():
    """Run all tests; the first failure stops with exit code 1."""
    a = A.load()
    t0 = time.time()
    mod = option('--mod') or a.build / 'mod' / EC.MOD_NAME
    dirt_textures = option('--dirt-textures') or (a.dir.parents[1] / 'models' / 'crater'
                                                  / 'build' / 'mod' / EC.MOD_NAME / 'Textures')
    size_of = {shape: size for size in SIZE_WANT for shape in EC.shapes(size)}
    found = sorted(p.stem for p in (mod / 'Shapes').iterdir())
    require(found == sorted(size_of), f'Shapes holds {found}')
    dds = sorted((mod / 'Textures').iterdir(), key=lambda p: p.name)
    require([p.name for p in dds] == sorted(f'{stem}.dds' for stem in DDS_WANT), 'Textures holds ' + ', '.join(p.name for p in dds))
    for path in dds:
        check_dds(path)
    print(f'PASS {len(dds)} textures: size, format, mips', flush=True)

    raw = {shape: (mod / 'Shapes' / f'{shape}.edm').read_bytes() for shape in size_of}
    bpy.ops.wm.open_mainfile(filepath=str(a.lods))
    shells = sorted(o.name.encode() for o in bpy.data.collections['COLLISION'].objects)
    low_box, high_box = drawn_box()

    # the thrown earth: one faces-up ring in every LOD of lods_wide.blend, and its 12 m geometry
    # scaled into every EDM four times (once per LOD); and the dust sheet stays 0.02 m below it
    ring0 = None
    for name, _ in EC.E.LOD_SWITCHES:
        rings = [o for o in bpy.data.collections[name].objects if o.name.startswith(EC.EARTH)]
        require(len(rings) == 1, f'{name} has one thrown-earth ring, has {len(rings)}')
        require(all(p.normal.z > 0.999 for p in rings[0].data.polygons), f'{name} earth ring faces up')
        require(sum(len(p.vertices) - 2 for p in rings[0].data.polygons) <= 200,
                f'{name} earth ring triangles')
        if ring0 is None:
            ring0 = rings[0]
    dust = [o for coll, _ in EC.E.LOD_SWITCHES for o in bpy.data.collections[coll].objects
            if o.name.startswith(EC.SHEET)]
    for o in dust:
        w = np.array([o.matrix_world @ v.co for v in o.data.vertices])
        r = np.hypot(w[:, 0], w[:, 1])
        inside = r >= 5.3
        gap = float(np.min(0.10 + (0.04 - 0.10) * (np.clip(r[inside], 5.3, 15.5) - 5.3) / 10.2
                           - w[inside, 2], initial=9.9))
        require(gap >= 0.02 - 1e-9, f'{o.name} dust-earth gap {gap:.3f} m (wants >= 0.02, earth on top)')
    ring_v = np.array(ring0.data.vertices[0].co) @ np.array(ring0.matrix_world)[:3, :3].T \
        + np.array(ring0.matrix_world)[:3, 3]
    print('PASS lods_wide.blend: thrown-earth ring in all four LODs facing up, dust 0.02 m below it', flush=True)

    for shape, data in raw.items():
        low = data.lower()
        require(data[:4] == b'EDM\n' and low.count(b'lodroot') == 1 and low.count(b'lodleaf') == 4, f'{shape} header, LOD root or leaves')
        for encoding in ('latin1', 'utf-16le'):
            for offset in range(1 if encoding == 'latin1' else 2):
                require(not re.search(D.ABSOLUTE, low[offset:].decode(encoding, errors='ignore')), f'{shape} contains a path')
        wide, high, distances = SIZE_WANT[size_of[shape]]
        require(D.box_in_edm(data, low_box * (wide, high, wide), high_box * (wide, high, wide)),
                f'{shape} is not the scaled lods_wide box')
        got = D.lod_distances(data)
        require(all(abs(g - w) < 0.01 for g, w in zip(got, (*distances, D.LAST_LOD))), f'{shape} LOD distances {got}')
        names = sorted(set(re.findall(rb'collision_\d\d', low)))
        require(names == shells and low.count(b'shellnode') == 1, f'{shape} collision shells {len(names)}, lods.blend has {len(shells)}')
        require(b'crater_pavement_12m_dcs' in low, f'{shape} misses the pavement material')
        require(b'crater_pavement_sheet_12m_dcs' in low, f'{shape} misses the dust sheet material')
        require(b'crater_wide_sheet_12m_dcs' in low, f'{shape} misses the thrown-earth material')
        for stem in list(DDS_WANT) + [EARTH_DDS]:
            require(stem.lower().encode() in low, f'{shape} does not name texture {stem}')
            require(any((d / (stem + '.dds')).is_file() for d in (mod / 'Textures', dirt_textures)),
                    f'{shape} names {stem}, but no package has its DDS')
        v = np.array(ring_v, dtype=np.float64) * (wide, wide, high)
        copies = max(data.count(struct.pack('<3f', *v)), data.count(struct.pack('<3d', *v)))
        require(copies >= 4 and copies % 4 == 0,
                f'{shape}: earth ring geometry in all four LODs ({copies} vertex copies)')
        print(f'PASS {shape}: {high_box[0] * wide - low_box[0] * wide:.2f} m wide, top {high_box[1] * high:.2f} m, '
              f'LOD distances {", ".join(f"{g:.0f}" for g in got)}, {len(names)} shells, earth in {copies} copies', flush=True)

    # equal bytes mean an equal scene: the package must match the right blending and none of the wrong ones
    scratch = a.build / 'check-scratch'
    shutil.rmtree(scratch, ignore_errors=True)
    wanted = [(f'{d}-{s}', {'dirt': d, 'sheet': s}) for d, s in itertools.product(('OPAQUE', 'ALPHA_BLENDING'), repeat=2)]
    wanted.append(('sheet-shadow', {'sheet_shadow': 'SHADOW_CASTER_YES'}))
    right, controls = 'OPAQUE-ALPHA_BLENDING', {}
    for tag, modes in wanted:
        made = EC.export_all(a, scratch / tag, modes=modes, paths={p.stem: p for p in dds}, sizes=None if tag == right else (12,))
        controls[tag] = {shape: path.read_bytes() for shape, path in made.items()}
    full = EC.shapes(12)[0]
    require(len({c[full] for c in controls.values()}) == len(controls), 'two blendings give the same file, the test would prove nothing')
    same = [tag for tag, c in controls.items() if all(data == raw[shape] for shape, data in c.items())]
    require(same == [right], f'package blending is {same}, want only {right}')
    shutil.rmtree(scratch, ignore_errors=True)
    print('PASS blending: opaque crater, see-through sheet without a shadow', flush=True)

    package = option('--package')
    if package:
        check_package(package, (mod, a.dir.parent / 'crater' / 'build' / 'mod' / EC.MOD_NAME))
    print(f'CHECK-EXPORT RESULT PASS {mod} ({time.time() - t0:.1f}s)', flush=True)


if __name__ == '__main__':
    main()

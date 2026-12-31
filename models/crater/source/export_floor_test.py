"""Test only: export the crater with a raised floor, to see how much tall grass each height hides.

Not a step of the build. Writes build/floor-test/BombCratersFloorTest with the statics
CRATER_DIRT_12_F35 and CRATER_DIRT_12_F50 (lowest floor point 0.35 and 0.50 m above ground). It has
no textures of its own: install it beside BombCraters, which carries them.

Every vertex is lifted by a smooth function of its distance from the centre: the full lift inside
1.8 m, none from 4.3 m outwards. The crest (4.48 m and out), the outer slope and the thrown dirt stay
as approved. Collision has nothing inside 3 m and is left alone.

blender --background --python-exit-code 1 --python source/export_floor_test.py -- <asset>
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

import asset as A
import export_crater as EC

FLOOR_NOW = 0.155
HEIGHTS = {'f35': 0.35, 'f50': 0.50}
LIFT_FULL_R, LIFT_NONE_R = 1.8, 4.3

ENTRY = '''---Load the raised-floor test craters. Needs the BombCraters mod for the textures.
declare_plugin("BombCratersFloorTest", {
    installed = true,
    state = "installed",
    dirName = current_mod_path,
    displayName = "Crater floor height test",
    version = "0.0.1",
})

---Mount the shapes; the textures come from BombCraters.
mount_vfs_model_path(current_mod_path .. "/Shapes")
dofile(current_mod_path .. "/Database/db_crater_12.lua")
plugin_done()
'''


def lift_floor(keep, lift):
    """Raise the floor of every LOD mesh by <lift>; returns the lowest z inside 1.5 m of LOD0."""
    lowest = []
    for coll in keep:
        for o in coll.objects:
            if o.type != 'MESH' or o.name.startswith('collision_'):
                continue
            if o.data.users > 1:
                o.data = o.data.copy()
            n = len(o.data.vertices)
            co = np.empty(n * 3, dtype=np.float64)
            o.data.vertices.foreach_get('co', co)
            co = co.reshape(n, 3)
            mw = np.array(o.matrix_world)
            world = co @ mw[:3, :3].T + mw[:3, 3]
            r = np.hypot(world[:, 0], world[:, 1])
            t = np.clip((r - LIFT_FULL_R) / (LIFT_NONE_R - LIFT_FULL_R), 0.0, 1.0)
            world[:, 2] += lift * (1.0 - t * t * (3.0 - 2.0 * t))
            co = (world - mw[:3, 3]) @ np.linalg.inv(mw[:3, :3]).T
            o.data.vertices.foreach_set('co', co.ravel())
            o.data.update()
            near = world[r < 1.5, 2]
            if coll.name.startswith('LOD_0') and o.name.endswith('_rim') and len(near):
                lowest.append(float(near.min()))
    assert lowest, 'no rim mesh with a floor found in LOD0'
    return min(lowest)


def main():
    a = A.load()
    out = a.build / 'floor-test'
    shutil.rmtree(out, ignore_errors=True)
    package = out / 'BombCratersFloorTest'
    prepare = EC.prepare_scene
    for tag, height in HEIGHTS.items():
        def prepare_raised(asset, lift=height - FLOOR_NOW, tag=tag):
            """Open the scene as the real export does, then raise the floor."""
            keep = prepare(asset)
            print(f'FLOOR {tag}: lowest LOD0 point within 1.5 m = {lift_floor(keep, lift)}', flush=True)
            return keep

        EC.prepare_scene = prepare_raised
        made = EC.export_all(a, out / tag)
        (package / 'Shapes').mkdir(parents=True, exist_ok=True)
        shutil.copyfile(made[EC.FULL_SHAPE], package / 'Shapes' / f'crater_dirt_12_{tag}.edm')
        shutil.rmtree(out / tag)
    EC.prepare_scene = prepare

    (package / 'Database').mkdir()
    (package / 'entry.lua').write_text(ENTRY, encoding='utf-8')
    lua = (a.source / 'mod/Database/db_crater_12.lua').read_text(encoding='utf-8')
    head = lua[:lua.index('add_static("CRATER_DIRT_12"')]
    lines = [f'add_static("CRATER_DIRT_12_{tag.upper()}", "12 m dirt crater, floor {h:.2f} m", '
             f'"crater_dirt_12_{tag}")' for tag, h in HEIGHTS.items()]
    (package / 'Database/db_crater_12.lua').write_text(head + '\n\n'.join(lines) + '\n', encoding='utf-8')
    print('FLOOR TEST RESULT PASS', package, flush=True)


if __name__ == '__main__':
    main()

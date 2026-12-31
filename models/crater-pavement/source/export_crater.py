"""Export lods_wide.blend to the pavement crater's half of the mod: three EDMs and four textures in build/mod/BombCraters.

Everything that does not depend on the look comes from the dirt crater's export_crater.py: texture conversion, EDM materials,
size factors, LOD distances and the guard that fails the run on exporter errors printed to stdout. The Lua files are not here
but in the repo's mod folder; mod/package.ps1 puts both craters together.

  crater_pavement_<size>.edm   four LODs, collision ring, the see-through dust-and-crack sheet (LOD 0 to 2)
                               and the thrown-earth ring (every LOD, faces up)

Sizes 12, 18 and 24 m; no _bare version any more: airfields are flat, and the thrown earth shares the dirt
 crater's crater_wide_sheet_Diff.dds, which lives in the dirt package only (the EDM just names it).

Run through build.ps1 as "blender-addons" (WITHOUT --factory-startup: the EDM add-on must be enabled).
blender --background --python-exit-code 1 --python source/export_crater.py -- <asset>
"""
import importlib.util
import shutil
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bpy

import asset as A


def dirt_script(name):
    """Load one of the dirt crater's scripts (read-only) as a module."""
    path = Path(__file__).resolve().parents[2] / 'crater' / 'source' / (name + '.py')
    spec = importlib.util.spec_from_file_location('dirt_crater_' + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


E = dirt_script('export_crater')
MOD_NAME = E.MOD_NAME
# rim width in m -> (width factor, height factor) on the 12 m model, the trial factors the user approved
SIZES = {12: (1.0, 1.0), 18: (1.50, 1.15), 24: (2.00, 1.30)}
SHEET = 'pavement_sheet'      # the dust-and-crack sheet
EARTH = 'thrown_dirt'         # the thrown-earth ring, same picture as the dirt crater's
E.TEXTURES = [('crater_pavement_12m_Diff', 'Diff', 'BC1_UNORM', False),
              ('crater_pavement_12m_RoughMet', 'RoughMet', 'BC7_UNORM', True),
              ('crater_pavement_12m_Normal', 'Normal', 'BC7_UNORM', True),
              ('crater_pavement_12m_sheet_Diff', 'Diff', 'BC3_UNORM', False)]


def shapes(size):
    """EDM name of one size; pavement has no _bare version any more."""
    return (f'crater_pavement_{size}',)


def textures(a, mod_tex, scratch):
    """The four pavement DDS; the normal map is flipped to DirectX (green down), which DCS wants."""
    import bpy
    import numpy as np
    out = {}
    for stem, kind, fmt, _data in E.TEXTURES:
        mat = 'crater_sheet' if 'sheet' in stem else a.main
        source = a.tex / f'{a.materials[mat]["tex"]}_{kind}.png'
        if stem.endswith('_Normal'):
            im = bpy.data.images.load(str(source), check_existing=False)
            im.colorspace_settings.name = 'Non-Color'
            v = np.empty(len(im.pixels), dtype=np.float32)
            im.pixels.foreach_get(v)
            v = v.reshape((im.size[1], im.size[0], 4))
            v[:, :, 1] = 1.0 - v[:, :, 1]
            bpy.data.images.remove(im)
            source = E.write_png(stem, v, scratch)
        out[stem] = E.convert(a, stem, source, fmt, mod_tex)
    return out


def default_material():
    """Append the EDM add-on's default shader material."""
    demo = Path(bpy.utils.user_resource('SCRIPTS', path='addons')) / 'io_scene_edm/Learning_Demo/Fake_Lights.blend'
    with bpy.data.libraries.load(str(demo)) as (available, loaded):
        loaded.materials = list(available.materials)
    bpy.ops.edm.import_matrials()
    return next(m for m in bpy.data.materials if m.node_tree and any(
        n.bl_idname == 'EdmDefaultShaderNodeType' for n in m.node_tree.nodes))


def export_all(a, mod, modes=None, sizes=None, paths=None):
    """Build Shapes and Textures in <mod>; returns {shape: EDM path}.

    <modes> overrides the blending so that the check can export wrong ones, <sizes> limits the sizes, <paths> gives finished textures."""
    modes = {**E.EXPORT_MODES, **(modes or {})}
    t0 = time.time()
    for name in ('Shapes', 'Textures'):
        (mod / name).mkdir(parents=True, exist_ok=True)
    scratch = a.build / 'export-scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    paths = paths or textures(a, mod / 'Textures', scratch)

    keep = E.prepare_scene(a)
    default = default_material()
    solid = E.edm_material(default, 'crater_pavement_12m_DCS',
                           [paths[f'crater_pavement_12m_{kind}'] for kind in ('Diff', 'RoughMet', 'Normal')],
                           transparency=modes['dirt'])
    dust = E.edm_material(default, 'crater_pavement_sheet_12m_DCS', [paths['crater_pavement_12m_sheet_Diff']],
                          transparency=modes['sheet'], shadow=modes['sheet_shadow'])
    # the thrown earth shares the dirt crater's picture: named here, the DDS lives in the dirt package
    earth_dds = (a.dir.parents[1] / 'models' / 'crater' / 'build' / 'mod' / MOD_NAME / 'Textures'
                 / 'crater_wide_sheet_Diff.dds')
    if not earth_dds.is_file():
        raise SystemExit(f'pavement export needs the dirt package built first: {earth_dds} missing')
    earth = E.edm_material(default, 'crater_wide_sheet_12m_DCS', [earth_dds],
                           transparency=modes['sheet'], shadow=modes['sheet_shadow'])
    for coll in keep:
        for o in coll.objects:
            o.data.materials.clear()          # one slot per mesh; collision carries no material
            if o.name.startswith('collision_'):
                continue
            o.data.materials.append(dust if SHEET in o.name else earth if EARTH in o.name else solid)

    from io_scene_edm import run_edm_export

    class Report:
        """Forward exporter reports; raise on errors."""

        def report(self, kinds, message):
            """Print one report line and stop on an error."""
            print('EDM_REPORT', ','.join(sorted(kinds)), message, flush=True)
            if 'ERROR' in kinds:
                raise RuntimeError(message)

    made = {}
    base = E.world_vertices(keep)
    for size in sizes or SIZES:
        E.set_size(keep, base, size, SIZES)
        for shape in shapes(size):
            bpy.context.scene.frame_set(100)
            bpy.context.view_layer.update()
            path = mod / 'Shapes' / (shape + '.edm')
            if run_edm_export(str(path), bpy.context, Report(), False) != {'FINISHED'} or not path.is_file():
                raise RuntimeError(f'EDM export failed: {path}')
            made[shape] = path
            print(f'EXPORTED {path.name} ({time.time() - t0:.1f}s)', flush=True)
    return made


def main():
    """Export into a fresh package folder and fail on any error line of the exporter."""
    a = A.load()
    guard = E.StdoutGuard(sys.stdout)
    sys.stdout = guard
    try:
        mod = a.build / 'mod' / MOD_NAME
        if mod.exists():
            shutil.rmtree(mod)
        export_all(a, mod)
        result = f'EXPORT RESULT PASS {mod}'
    finally:
        sys.stdout = guard.stream
    if guard.bad:
        print('EXPORT RESULT FAIL', len(guard.bad), flush=True)
        for line in guard.bad:
            print('  ', line, flush=True)
        sys.exit(1)
    print(result, flush=True)


if __name__ == '__main__':
    main()

"""Export lods_wide.blend to the DCS mod package build/mod/BombCraters: six EDMs and four textures.

Run through build.ps1 as "blender-addons" (WITHOUT --factory-startup: the EDM add-on must be enabled).
Never calls read_factory_settings (it disables the add-on). Saves no .blend. The Lua files are not
here: mod/package.ps1 puts the repo's mod folder and both craters together.

The io_scene_edm exporter writes errors only to stdout, so every line is teed through a guard that
fails the run on ERROR or Traceback, on top of the Report callback that raises on ERROR kinds.

The model is the 12 m crater of the wide trial (user-approved look, job 14b): thrown earth to 15.5 m
in every LOD, paler rim. The 18 m and 24 m ones are scaled copies of it (SIZES), so all sizes share
its texture set. Two EDMs per size share one scene:
  crater_dirt_<size>.edm      everything: four LODs + collision shell
  crater_dirt_<size>_bare.edm the same without the thrown-earth sheet (objects unlinked, the only
                              reliable exclusion on Blender 5.1: hide_render/hide_set export anyway)

Materials: the crater body carries Diff, RoughMet and Normal in one opaque material; the sheet
carries the see-through earth Diff with node.transparency = 'ALPHA_BLENDING' (knowledge
edm-transparency-node-property-not-socket, never the transparency socket). Collision has none.

LOD collection numbers become the EDM set distances: DCS switches at about 0.75 x set + 5 m at the
default F11 view (knowledge edm-lod-switch-distance-shorter-than-set-f11-default), so set 73/327/
1327 puts the real switches at about 60/250/1000 m and the last LOD (named 1000000) draws past 5 km.
Smaller sizes switch nearer, in step with their width, so every switch is equally hard to see.

blender --background --python-exit-code 1 --python source/export_crater.py -- <asset>
"""
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bpy
import numpy as np

import asset as A

MOD_NAME = 'BombCraters'
# rim width in m -> (width factor, height factor) on the 12 m model, the look the user approved
# from the wide trial in DCS (job 14b, user chose it 2026-12-30)
SIZES = {12: (1.0, 1.0), 18: (1.5, 1.2), 24: (2.0, 1.4)}
FULL_SHAPE, BARE_SHAPE = 'crater_dirt_12', 'crater_dirt_12_bare'
# LOD collection -> real switch distance of the 12 m crater; None is an open last interval, so the far
# LOD is drawn well past 5 km
LOD_SWITCHES = [('LOD_0_60', 60.0), ('LOD_1_250', 250.0), ('LOD_2_1000', 1000.0), ('LOD_3_5000', None)]
# blending per material; the check re-exports all four combinations and requires the package to
# equal the (ALPHA_BLENDING sheet, OPAQUE rim) one byte for byte, since the export is deterministic
# the sheet casts no shadow: on slopes its own shadow drew a dark hard edge under it
EXPORT_MODES = {'dirt': 'OPAQUE', 'sheet': 'ALPHA_BLENDING', 'sheet_shadow': 'SHADOW_CASTER_NO'}
# stem -> (source PNG, DDS format); the wide Diff and sheet come from build/tex_wide (wide_earth.py),
# RoughMet and Normal are still the approved bake

def texture_sources(a):
    """{DDS stem: (source PNG path, texconv format)} for the four textures of the package."""
    wide = a.build / 'tex_wide'
    return {'crater_wide_Diff': (wide / 'crater_wide_Diff.png', 'BC1_UNORM'),
            'crater_dirt_12m_RoughMet': (a.tex / 'crater_dirt_12m_RoughMet.png', 'BC7_UNORM'),
            'crater_dirt_12m_Normal': (a.tex / 'crater_dirt_12m_Normal.png', 'BC7_UNORM'),
            'crater_wide_sheet_Diff': (wide / 'crater_wide_sheet_Diff.png', 'BC3_UNORM')}


def shapes(size):
    """EDM names of one size: with and without the thrown-dirt sheet."""
    return f'crater_dirt_{size}', f'crater_dirt_{size}_bare'


def edm_lod_name(index, switch, factor):
    """Collection name that makes DCS switch at <switch> * <factor> metres (0.75 * set + 5)."""
    distance = 1000000 if switch is None else round((switch * factor - 5.0) / 0.75)
    return f'LOD_{index}_{distance}'


class StdoutGuard:
    """Tee stdout and remember ERROR/Traceback lines; the exporter only reports them there."""

    def __init__(self, stream):
        self.stream, self.bad = stream, []

    def write(self, text):
        for line in text.splitlines():
            if re.search(r'\bERROR\b|Traceback', line, re.I):
                self.bad.append(line)
        return self.stream.write(text)

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def convert(a, stem, source, fmt, out_dir):
    """Compress upright source bytes to DDS with full mips (-m 0) into out_dir."""
    r = subprocess.run([str(A.TEXCONV), '-nologo', '-nogpu', '-bc', 'q', '-y', '--ignore-srgb',
                        '-f', fmt, '-m', '0', '-o', str(out_dir), str(source)],
                       capture_output=True, text=True, errors='replace')
    print(r.stdout, r.stderr, flush=True)
    r.check_returncode()
    dds = next(p for p in out_dir.iterdir() if p.stem == stem)
    final = dds.with_suffix('.dds')
    if dds.name != final.name:
        dds.rename(final)
    return final


def write_png(name, rgba, scratch):
    """Save raw channel values without colour transforms."""
    h, w, _ = rgba.shape
    im = bpy.data.images.new(name, width=w, height=h, alpha=True)
    im.colorspace_settings.name, im.alpha_mode = 'Non-Color', 'STRAIGHT'
    im.pixels.foreach_set(rgba.astype(np.float32).ravel())
    path = scratch / (name + '.png')
    im.filepath_raw, im.file_format = str(path), 'PNG'
    im.save()
    bpy.data.images.remove(im)
    return path


def textures(a, mod_tex, scratch):
    """Make the four DDS; the normal map is flipped to DirectX (green down), which DCS wants."""
    out = {}
    for stem, (source, fmt) in texture_sources(a).items():
        if stem.endswith('_Normal'):
            im = bpy.data.images.load(str(source), check_existing=False)
            im.colorspace_settings.name = 'Non-Color'
            v = np.empty(len(im.pixels), dtype=np.float32)
            im.pixels.foreach_get(v)
            v = v.reshape((im.size[1], im.size[0], 4))
            v[:, :, 1] = 1.0 - v[:, :, 1]
            bpy.data.images.remove(im)
            source = write_png(stem, v, scratch)
        out[stem] = convert(a, stem, source, fmt, mod_tex)
    return out


def edm_material(default, name, paths, transparency='OPAQUE', shadow='SHADOW_CASTER_YES'):
    """Copy the EDM default shader, clean links, one texture by file name only (no absolute path)."""
    mat = default.copy()
    mat.name, tree = name, mat.node_tree
    node = next(n for n in tree.nodes if n.bl_idname == 'EdmDefaultShaderNodeType')
    for other in [n for n in tree.nodes if n != node]:
        tree.nodes.remove(other)
    output = tree.nodes.new('ShaderNodeOutputMaterial')
    if 'BSDF' in node.outputs:
        tree.links.new(node.outputs['BSDF'], output.inputs['Surface'])
    node.transparency = transparency
    node.shadow_caster = shadow
    node.inputs['Emissive Value'].default_value = 0.0
    node.inputs['Normal Encoding DirectX/OpenGL*'].default_value = 0.0
    for path in paths:
        t = tree.nodes.new('ShaderNodeTexImage')
        t.image = bpy.data.images.load(str(path), check_existing=False)
        t.image.colorspace_settings.name = 'sRGB'
        t.image.alpha_mode, t.image.filepath = 'STRAIGHT', path.name
        socket = 'Normal (Non-Color)' if path.stem.endswith('_Normal') else \
            'RoughMet (Non-Color)' if path.stem.endswith('_RoughMet') else 'Base Color'
        tree.links.new(t.outputs['Color'], node.inputs[socket])
    return mat


def prepare_scene(a):
    """Open lods.blend, keep only the LOD and COLLISION collections, rename for the EDM."""
    bpy.ops.wm.open_mainfile(filepath=str(a.lods))
    keep = [bpy.data.collections[name] for name, _ in LOD_SWITCHES] + [bpy.data.collections['COLLISION']]
    keep_objects = {m for c in keep for m in c.all_objects}
    for o in [o for o in bpy.data.objects if o.type == 'MESH' and o not in keep_objects]:
        bpy.data.objects.remove(o, do_unlink=True)
    for c in [c for c in bpy.data.collections if c not in keep]:
        bpy.data.collections.remove(c)
    for c in keep:
        c.hide_viewport = c.hide_render = False
        if c.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(c)
    for layer in bpy.context.view_layer.layer_collection.children:
        layer.exclude = layer.hide_viewport = False
    assert not any(o.type in ('LIGHT', 'CAMERA') for o in bpy.context.scene.objects), 'export rejects lights and cameras'
    # unique names: the exporter keys nodes by name, so same-name copies in two LODs would drop one
    for coll in keep:
        for o in coll.objects:
            if o.type != 'MESH':
                continue
            o.hide_viewport = o.hide_render = False
            o.hide_set(False)
            if not o.name.startswith('collision_'):
                prefix = 'lod' + coll.name.split('_')[1][0] + '_'
                if not o.name.startswith(prefix):
                    o.name = prefix + o.name
            else:
                # without the shell flag the walker drops the mesh silently and no shell lands
                # in the EDM (knowledge: exporter reports nothing); the check counts shell names
                o.EDMProps.SPECIAL_TYPE = 'COLLISION_SHELL'
    return keep


def world_vertices(keep):
    """Give every mesh its own data and return its vertices in metres: {object name: (n, 3) array}."""
    out = {}
    for coll in keep:
        for o in coll.objects:
            if o.type != 'MESH':
                continue
            if o.data.users > 1:
                o.data = o.data.copy()
            co = np.empty(len(o.data.vertices) * 3, dtype=np.float64)
            o.data.vertices.foreach_get('co', co)
            mw = np.array(o.matrix_world)
            out[o.name] = co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]
    return out


def set_size(keep, base, size, table=None):
    """Scale every mesh from its 12 m vertices <base> and set the LOD distances of <size>."""
    wide, high = (table or SIZES)[size]
    for name, world in base.items():
        o = bpy.data.objects[name]
        mw = np.array(o.matrix_world)
        co = (world * (wide, wide, high) - mw[:3, 3]) @ np.linalg.inv(mw[:3, :3]).T
        o.data.vertices.foreach_set('co', co.ravel())
        o.data.update()
    for i, (_, switch) in enumerate(LOD_SWITCHES):
        keep[i].name = edm_lod_name(i, switch, wide)


def export_all(a, mod, modes=None, sizes=None, paths=None, table=None):
    """Build the whole package in <mod>; returns {shape: EDM path}. The caller owns <mod>.

    <modes> overrides EXPORT_MODES so the check can export wrong-blending controls; <sizes> limits
    the sizes; <paths> gives textures that are already made (the EDM only holds their names);
    <table> replaces SIZES for the reuse by the pavement crater's export."""
    modes = {**EXPORT_MODES, **(modes or {})}
    t0 = time.time()
    for name in ('Shapes', 'Textures'):
        (mod / name).mkdir(parents=True, exist_ok=True)
    scratch = a.build / 'export-scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    paths = paths or textures(a, mod / 'Textures', scratch)

    keep = prepare_scene(a)
    demo = Path(bpy.utils.user_resource('SCRIPTS', path='addons')) / 'io_scene_edm/Learning_Demo/Fake_Lights.blend'
    with bpy.data.libraries.load(str(demo)) as (available, loaded):
        loaded.materials = list(available.materials)
    bpy.ops.edm.import_matrials()
    default = next(m for m in bpy.data.materials if m.node_tree and any(
        n.bl_idname == 'EdmDefaultShaderNodeType' for n in m.node_tree.nodes))
    dirt = edm_material(default, 'crater_wide_12m_DCS',
                        [paths['crater_wide_Diff'], paths['crater_dirt_12m_RoughMet'],
                         paths['crater_dirt_12m_Normal']], transparency=modes['dirt'])
    sheet = edm_material(default, 'crater_wide_sheet_12m_DCS',
                         [paths['crater_wide_sheet_Diff']], transparency=modes['sheet'],
                         shadow=modes['sheet_shadow'])
    for coll in keep:
        for o in coll.objects:
            if o.type != 'MESH':
                continue
            if o.name.startswith('collision_'):
                o.data.materials.clear()          # collision carries no material
            else:
                o.data.materials.clear()
                o.data.materials.append(sheet if 'thrown_dirt' in o.name else dirt)

    from io_scene_edm import run_edm_export

    class Report:
        """Forward exporter reports; raise on errors."""

        def report(self, kinds, message):
            print('EDM_REPORT', ','.join(sorted(kinds)), message, flush=True)
            if 'ERROR' in kinds:
                raise RuntimeError(message)

    made = {}
    base = world_vertices(keep)
    sheets = [(c, o) for c in keep for o in c.objects if 'thrown_dirt' in o.name]
    for size in sizes or (table or SIZES):
        set_size(keep, base, size, table)
        for shape in shapes(size):
            for coll, o in sheets:
                # the only reliable exclusion: unlink the sheet from every collection
                if shape.endswith('_bare'):
                    coll.objects.unlink(o)
                elif o.name not in coll.objects:
                    coll.objects.link(o)
            bpy.context.scene.frame_set(100)
            bpy.context.view_layer.update()
            path = mod / 'Shapes' / (shape + '.edm')
            if run_edm_export(str(path), bpy.context, Report(), False) != {'FINISHED'} or not path.is_file():
                raise RuntimeError(f'EDM export failed: {path}')
            made[shape] = path
            print(f'EXPORTED {path.name} ({time.time() - t0:.1f}s)', flush=True)
    return made


def main():
    a = A.load()
    guard = StdoutGuard(sys.stdout)
    sys.stdout = guard
    try:
        mod = a.build / 'mod' / MOD_NAME
        if mod.exists():
            shutil.rmtree(mod)
        export_all(a, mod)
        print(f'EXPORT RESULT PASS {mod}', flush=True)
    finally:
        sys.stdout = guard.stream
    if guard.bad:
        print('EXPORT RESULT FAIL', len(guard.bad), flush=True)
        for line in guard.bad:
            print('  ', line, flush=True)
        sys.exit(1)


if __name__ == '__main__':
    main()
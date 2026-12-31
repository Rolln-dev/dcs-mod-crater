"""Render Round 2 plain mid-grey shape review shots WITH baked 2048 Normal & AO maps,
plus 06-close.png (1.2 m height, 3 m from rim) and 07-bare-mesh.png (bare game mesh), and sheet.png.

CPU Cycles, max 4 threads, sun at 35 degrees elevation.
Writes <asset>/reviews/shape/:
  01-low-2m-20m.png       low view from 2 m height at 20 m (baked maps)
  02-rim-across.png       standing on near rim looking across as in keever-15062.jpg (baked maps)
  03-heli-45deg-40m.png   helicopter view at 45 deg from 40 m (baked maps)
  04-overhead.png         straight down (baked maps)
  05-cross-section.png    bisected crater cross-section with Z=0 ground datum (baked maps)
  06-close.png            1.2 m above ground, 3 m from rim (baked maps)
  07-bare-mesh.png        bare game mesh without baked maps (low oblique view)
  sheet.png               rim view beside keever-15062.jpg; low view beside rough model

blender --background --factory-startup --python-exit-code 1 --python source/render_shape.py -- <asset>
"""
import math
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import asset as A


def matte_grey(name, val, rough=0.92):
    m = bpy.data.materials.new(name)
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (val, val, val, 1.0)
    bsdf.inputs['Roughness'].default_value = rough
    return m


def baked_clay_material(name, norm_path, ao_path, base_val=0.45):
    """One plain mid-grey material driven by the baked 2048 Normal and AO maps."""
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.94

    # Multiply plain mid-grey by baked AO (soft crevice shading for crumbly earth).
    ao_tex = nt.nodes.new('ShaderNodeTexImage')
    ao_tex.image = bpy.data.images.load(str(ao_path))
    ao_tex.image.colorspace_settings.name = 'Non-Color'
    ao_pow = nt.nodes.new('ShaderNodeMath')
    ao_pow.operation = 'POWER'
    ao_pow.inputs[1].default_value = 1.0
    ao_mul = nt.nodes.new('ShaderNodeMix')
    ao_mul.data_type = 'RGBA'
    ao_mul.blend_type = 'MULTIPLY'
    ao_mul.inputs['Factor'].default_value = 0.72
    ao_mul.inputs['A'].default_value = (base_val, base_val, base_val, 1.0)
    nt.links.new(ao_tex.outputs['Color'], ao_pow.inputs[0])
    nt.links.new(ao_pow.outputs['Value'], ao_mul.inputs['B'])
    nt.links.new(ao_mul.outputs['Result'], bsdf.inputs['Base Color'])

    # Connect baked tangent-space 2048 normal map.
    n_tex = nt.nodes.new('ShaderNodeTexImage')
    n_tex.image = bpy.data.images.load(str(norm_path))
    n_tex.image.colorspace_settings.name = 'Non-Color'
    nmap = nt.nodes.new('ShaderNodeNormalMap')
    nmap.space = 'TANGENT'
    nmap.inputs['Strength'].default_value = 1.0
    nt.links.new(n_tex.outputs['Color'], nmap.inputs['Color'])
    nt.links.new(nmap.outputs['Normal'], bsdf.inputs['Normal'])
    return m


def make_figure(col, base_loc, rot_z=0.0):
    """Build a recognizable 1.75 m human scale figure in plain grey."""
    mat_body = matte_grey('fig_body', 0.54, 0.85)
    mat_head = matte_grey('fig_head', 0.64, 0.85)
    parent = bpy.data.objects.new('ScaleFigure_1.75m', None)
    parent.location = base_loc
    parent.rotation_euler = (0.0, 0.0, rot_z)
    col.objects.link(parent)

    parts = [
        ('leg_l', (-0.09, 0.0, 0.44), (0.13, 0.16, 0.88), mat_body),
        ('leg_r', (0.09, 0.0, 0.44), (0.13, 0.16, 0.88), mat_body),
        ('torso', (0.0, 0.0, 1.15), (0.38, 0.21, 0.56), mat_body),
        ('arm_l', (-0.24, 0.0, 1.13), (0.09, 0.13, 0.54), mat_body),
        ('arm_r', (0.24, 0.0, 1.13), (0.09, 0.13, 0.54), mat_body),
        ('head', (0.0, 0.0, 1.61), (0.19, 0.20, 0.28), mat_head),
    ]
    objs = [parent]
    for pname, pos, sz, mat in parts:
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=pos)
        o = bpy.context.object
        o.name = f'fig_{pname}'
        o.scale = sz
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        o.data.materials.append(mat)
        for c in list(o.users_collection):
            c.objects.unlink(o)
        col.objects.link(o)
        o.parent = parent
        objs.append(o)
    return parent, objs


def compose_sheet(out_dir, ref_keever, ref_rough):
    """Compose sheet.png using system Python + Pillow."""
    py_code = r"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

out_dir = Path(sys.argv[1])
p_rim = out_dir / '02-rim-across.png'
p_low = out_dir / '01-low-2m-20m.png'
p_keever = Path(sys.argv[2])
p_rough = Path(sys.argv[3])

def fit_h(img, h):
    w = max(1, round(img.width * (h / img.height)))
    return img.resize((w, h), Image.Resampling.LANCZOS)

im_rim = fit_h(Image.open(p_rim).convert('RGB'), 760)
im_keever = fit_h(Image.open(p_keever).convert('RGB'), 760)
im_low = fit_h(Image.open(p_low).convert('RGB'), 520)
im_rough = fit_h(Image.open(p_rough).convert('RGB'), 520)

pad = 24
lbl_h = 34
W = max(im_rim.width + im_keever.width + pad * 3, im_low.width + im_rough.width + pad * 3)
H = pad + lbl_h + im_rim.height + pad + lbl_h + im_low.height + pad

sheet = Image.new('RGB', (W, H), (28, 28, 30))
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype('arial.ttf', 20)
except Exception:
    font = ImageFont.load_default()

def paste_row(y, left_im, left_lbl, right_im, right_lbl):
    rw = left_im.width + right_im.width + pad
    x0 = (W - rw) // 2
    draw.text((x0, y), left_lbl, fill=(235, 235, 235), font=font)
    sheet.paste(left_im, (x0, y + lbl_h))
    x1 = x0 + left_im.width + pad
    draw.text((x1, y), right_lbl, fill=(235, 235, 235), font=font)
    sheet.paste(right_im, (x1, y + lbl_h))

paste_row(pad, im_rim, 'New crater (baked 2048 Normal+AO) - near rim across', im_keever, 'Reference: keever-15062.jpg')
y2 = pad + lbl_h + im_rim.height + pad
paste_row(y2, im_low, 'New crater (baked 2048 Normal+AO) - low 2 m at 20 m', im_rough, 'Rough prototype - 01-low-2m-20m.png')

out_path = out_dir / 'sheet.png'
sheet.save(out_path)
print('SHEET saved:', out_path, sheet.size)
"""
    subprocess.run(
        ['python', '-c', py_code, str(out_dir), str(ref_keever), str(ref_rough)],
        check=True,
    )


def main():
    a = A.load()
    out = a.reviews / 'shape'
    out.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.open_mainfile(filepath=str(a.model))
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.render.threads_mode = 'FIXED'
    sc.render.threads = 4
    sc.cycles.samples = 24
    sc.cycles.use_denoising = True
    sc.view_settings.view_transform = 'Standard'
    sc.render.image_settings.file_format = 'PNG'

    col = bpy.data.collections[a.collection]
    model_objs = [o for o in col.all_objects if o.type == 'MESH']
    rim_obj = bpy.data.objects[a.body]

    tex_stem = a.materials[a.main]['tex']
    norm_path = a.tex / f'{tex_stem}_Normal.png'
    ao_path = a.tex / f'{tex_stem}_AO.png'

    baked_mat = baked_clay_material('baked_mid_grey', norm_path, ao_path, base_val=0.44)
    bare_mat = matte_grey('bare_mid_grey', 0.42, 0.92)

    for o in model_objs:
        o.data.materials.clear()
        o.data.materials.append(baked_mat)

    stage = bpy.data.collections.new('RenderStage')
    sc.collection.children.link(stage)

    bpy.ops.mesh.primitive_plane_add(size=400.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.object
    ground.name = 'Ground_Z0'
    ground.data.materials.append(matte_grey('ground_grey', 0.30, 0.96))
    for c in list(ground.users_collection):
        c.objects.unlink(ground)
    stage.objects.link(ground)

    # Sky + sun at 35 degrees elevation (raking side-front light to reveal crumbly dirt relief!).
    w = sc.world = bpy.data.worlds.new('ReviewSky')
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    bg.inputs['Color'].default_value = (0.48, 0.50, 0.54, 1.0)
    bg.inputs['Strength'].default_value = 0.42

    # Sun at 35 deg elevation shining from front-left (-X, -Y) so BOTH the near foreground rim,
    # outer slope in 06-close.png, and the far inner wall in 02-rim-across.png get raking cross-light!
    sun_data = bpy.data.lights.new('Sun', 'SUN')
    sun_data.energy = 3.0
    sun_data.angle = math.radians(2.5)
    sun = bpy.data.objects.new('Sun', sun_data)
    elev = math.radians(35.0)
    # Sun rays travel toward (+X, +Y, -Z) (i.e. sun sits in front-left sky at -X, -Y).
    azim = math.radians(38.0)
    sun_dir = Vector((math.cos(elev) * math.cos(azim), math.cos(elev) * math.sin(azim), -math.sin(elev)))
    sun.rotation_euler = sun_dir.to_track_quat('-Z', 'Y').to_euler()
    stage.objects.link(sun)

    cam_data = bpy.data.cameras.new('ReviewCam')
    cam = bpy.data.objects.new('ReviewCam', cam_data)
    stage.objects.link(cam)
    sc.camera = cam

    bvh = BVHTree.FromObject(rim_obj, bpy.context.evaluated_depsgraph_get())

    def hit_z(x, y):
        loc, _, _, _ = bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        return float(loc.z) if loc is not None else 0.0

    # Find exact far-rim peak at x = 0.35 so both feet stand solidly on the rim crest.
    fig_x = 0.35
    far_best_y, far_best_z = 4.75, 0.0
    for yy in [4.1 + 0.05 * i for i in range(25)]:
        zz = min(hit_z(fig_x - 0.09, yy), hit_z(fig_x + 0.09, yy))
        if zz > far_best_z:
            far_best_z, far_best_y = zz, yy

    fig_parent, _ = make_figure(stage, (6.30, -0.35, 0.0), rot_z=0.0)

    def shoot(filename, loc, target, res=(1100, 720), lens=45.0, ortho=None, up='Y'):
        sc.render.resolution_x, sc.render.resolution_y = res
        cam.location = Vector(loc)
        cam.rotation_euler = (Vector(target) - cam.location).to_track_quat('-Z', up).to_euler()
        cam_data.type = 'ORTHO' if ortho else 'PERSP'
        if ortho:
            cam_data.ortho_scale = ortho
        else:
            cam_data.lens = lens
        sc.render.filepath = str(out / filename)
        bpy.ops.render.render(write_still=True)
        print(f'RENDER {filename}')

    # 1. Low view: 2 m height at 20 m (with baked maps)
    fig_parent.location = (6.35, -0.35, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('01-low-2m-20m.png', (0.0, -20.0, 2.0), (0.25, 0.0, 0.35), res=(1000, 700), lens=45.0)

    # 2. Standing on near rim looking across (as in keever-15062.jpg, with baked maps)
    near_z = hit_z(0.0, -5.0)
    fig_parent.location = (fig_x, far_best_y, far_best_z - 0.03)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('02-rim-across.png', (0.0, -6.55, near_z + 1.50), (0.0, 1.8, 0.48), res=(780, 1140), lens=38.0)

    # 3. Helicopter view at 45 degrees from 40 m (with baked maps)
    fig_parent.location = (6.35, -0.35, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, math.radians(-35))
    d45 = 40.0 * math.cos(math.radians(45.0))
    shoot('03-heli-45deg-40m.png', (d45 * 0.65, -d45 * 0.76, d45), (0.0, 0.0, 0.2), res=(1100, 740), lens=50.0)

    # 4. Straight down (ortho, with baked maps)
    fig_parent.location = (6.35, -0.35, 0.0)
    shoot('04-overhead.png', (0.0, 0.0, 26.0), (0.0, 0.0, 0.0), res=(1000, 1000), ortho=19.2, up='Y')

    # 6. Close-up: 1.2 m above ground, 3 m from the rim (rim toe is ~5.6 m -> camera at r ~ 8.6 m!)
    fig_parent.location = (4.80, -3.40, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, math.radians(-25))
    shoot('06-close.png', (-1.2, -8.5, 1.20), (0.2, -3.4, 0.55), res=(1100, 740), lens=42.0)

    # 7. Bare game mesh (WITHOUT baked maps, showing raw LOD0 geometry honestly)
    for o in model_objs:
        o.data.materials.clear()
        o.data.materials.append(bare_mat)
    fig_parent.location = (6.35, -0.35, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, math.radians(-20))
    shoot('07-bare-mesh.png', (0.0, -16.5, 4.2), (0.2, 0.0, 0.35), res=(1100, 720), lens=45.0)

    # Restore baked material for cross-section!
    for o in model_objs:
        o.data.materials.clear()
        o.data.materials.append(baked_mat)

    # 5. Cross-section through Y = 0
    for o in model_objs:
        c = o.copy()
        c.data = o.data.copy()
        stage.objects.link(c)
        bm = bmesh.new()
        bm.from_mesh(c.data)
        bmesh.ops.bisect_plane(
            bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
            dist=1e-4, plane_co=(0.0, 0.0, 0.0), plane_no=(0.0, 1.0, 0.0),
            clear_inner=True,
        )
        bm.to_mesh(c.data)
        bm.free()
        o.hide_render = True

    xs = [-6.2 + 0.02 * i for i in range(621)]
    prof = []
    for x in xs:
        loc, _, _, _ = bvh.ray_cast(Vector((x, 0.0, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        if loc is not None:
            prof.append((x, -0.002, float(loc.z)))
    if len(prof) >= 2:
        fill_verts = prof + [(prof[-1][0], -0.002, -0.58), (prof[0][0], -0.002, -0.58)]
        fill_mesh = bpy.data.meshes.new('SectionFill')
        fill_mesh.from_pydata(fill_verts, [], [tuple(reversed(range(len(fill_verts))))])
        fill_obj = bpy.data.objects.new('SectionFill', fill_mesh)
        fill_obj.data.materials.append(matte_grey('section_fill', 0.16, 0.98))
        stage.objects.link(fill_obj)

    datum_mesh = bpy.data.meshes.new('GroundDatum')
    datum_mesh.from_pydata(
        [(-8.5, -0.015, -0.015), (8.5, -0.015, -0.015), (8.5, -0.015, 0.015), (-8.5, -0.015, 0.015)],
        [], [(0, 1, 2, 3)],
    )
    datum_obj = bpy.data.objects.new('GroundDatum', datum_mesh)
    datum_obj.data.materials.append(matte_grey('datum_line', 0.80, 0.90))
    stage.objects.link(datum_obj)

    ground.hide_render = True
    fig_parent.location = (6.40, 0.15, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('05-cross-section.png', (0.0, -22.0, 0.45), (0.2, 0.0, 0.45), res=(1200, 440), ortho=15.6)

    ref_keever = a.dir / 'references' / 'keever-15062.jpg'
    ref_rough = a.dir.parent.parent / 'prototype' / 'rough-crater' / 'renders' / '01-low-2m-20m.png'
    compose_sheet(out, ref_keever, ref_rough)
    print(f'SHAPE RESULT PASS 8 pictures in {out}')


if __name__ == '__main__':
    main()

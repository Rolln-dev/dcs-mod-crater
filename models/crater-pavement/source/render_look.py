"""Render Ticket 10 colour & see-through sheet review shots in reviews/look/.

Lit like Caucasus noon in June with DCS pavement linear brightness factors (2.50 / 2.45 / 2.30 R/G/B),
standing on unrepeated 1,150x1,150 px centre crops (27.644 m at 41.6 px/m) of Kob_rwy_top.png (runway)
and Sen_road2_top.png (road), pre-divided by the DCS brightness factors, with a plain plane in the
crop's average colour beyond.

Writes <asset>/reviews/look/ (13 pictures):
  01-low.png          2 m high, 20 m away (runway)
  02-close.png        1.6 m high, 4 m outside bend (runway)
  03-rim.png          standing on near lip looking across (runway)
  04-heli.png         45 degrees, 40 m (runway)
  05-top.png          straight overhead (runway)
  06-section.png      bisected cross-section through Y=0 with Z=0 ground datum
  07-close-notch.png  1.6 m high, 3 m outside Notch 1 (runway)
  08-low-sun.png      view 01 on runway, sun at 12 degrees
  09-no-sheet.png     view 04 on runway, without pavement_sheet
  10-road-heli.png    view 04 on Sen_road2_top.png
  11-road-low.png     view 01 on Sen_road2_top.png
  12-plate-close.png  one steep plate and one low plate from 2 m away, eye height 1.7 m (runway)
  sheet.png           02-close.png beside tyndall-1975-fig46b-upheaval.jpg and dirt crater 06-close.png

CPU Cycles, max 4 threads.
blender --background --factory-startup --python-exit-code 1 --python source/render_look.py -- <asset>
"""
import json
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

DCS_PX_PER_M = 41.6
CROP_PX = 1150
CROP_M = CROP_PX / DCS_PX_PER_M  # 27.64423 m exact real-scale square, NOT repeated!
DCS_LINEAR_GAIN = (2.50, 2.45, 2.30)  # Pavement brief.md DCS Caucasus June noon brightening


def prepare_dcs_ground_crop(src_path, out_png_path):
    """Crop exact 1,150x1,150 px centre square (no HUD text), pre-divide linear RGB by DCS_LINEAR_GAIN,
    save sRGB albedo PNG, and return the crop's average pre-divided linear RGB for the plain outer plane.
    """
    py_code = r"""
import json, sys
import numpy as np
from PIL import Image

src = Image.open(sys.argv[1]).convert('RGB')
out_p = sys.argv[2]
crop_px = int(sys.argv[3])
gain = np.array([float(sys.argv[4]), float(sys.argv[5]), float(sys.argv[6])], dtype=np.float32)

w, h = src.size
x0 = (w - crop_px) // 2
y0 = (h - crop_px) // 2
arr = np.asarray(src.crop((x0, y0, x0 + crop_px, y0 + crop_px)), dtype=np.float32) / 255.0

lin = np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
lin_albedo = np.clip(lin / gain[None, None, :], 0.0, 1.0)
avg_lin = [float(lin_albedo[..., c].mean()) for c in range(3)]
srgb_albedo = np.where(lin_albedo <= 0.0031308, lin_albedo * 12.92, 1.055 * (lin_albedo ** (1.0 / 2.4)) - 0.055)
Image.fromarray(np.rint(np.clip(srgb_albedo, 0.0, 1.0) * 255.0).astype(np.uint8)).save(out_p)
print(json.dumps({'avg_lin': avg_lin}))
"""
    res = subprocess.run(
        ['python', '-c', py_code, str(src_path), str(out_png_path), str(CROP_PX),
         str(DCS_LINEAR_GAIN[0]), str(DCS_LINEAR_GAIN[1]), str(DCS_LINEAR_GAIN[2])],
        check=True, capture_output=True, text=True,
    )
    info = json.loads(res.stdout.strip().splitlines()[-1])
    return tuple(info['avg_lin'])


def compose_look_sheet(out_dir, ref_46b, dirt_close):
    py_code = r"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

out_dir = Path(sys.argv[1])
p_close = out_dir / '02-close.png'
p_46b = Path(sys.argv[2])
p_dirt = Path(sys.argv[3])

def fit_h(img, h):
    w = max(1, round(img.width * (h / img.height)))
    return img.resize((w, h), Image.Resampling.LANCZOS)

H_IMG = 640
im_c = fit_h(Image.open(p_close).convert('RGB'), H_IMG)
im_b = fit_h(Image.open(p_46b).convert('RGB'), H_IMG)
im_d = fit_h(Image.open(p_dirt).convert('RGB'), H_IMG)

pad = 22
lbl_h = 34
W = pad + im_c.width + pad + im_b.width + pad + im_d.width + pad
H = pad + lbl_h + H_IMG + pad

sheet = Image.new('RGB', (W, H), (28, 28, 30))
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype('arial.ttf', 19)
except Exception:
    font = ImageFont.load_default()

x = pad
for im, lbl in [
    (im_c, 'Pavement crater: 02-close.png (DCS June noon)'),
    (im_b, 'Reference: tyndall-1975-fig46b-upheaval.jpg'),
    (im_d, 'Dirt crater: reviews/look/06-close.png'),
]:
    draw.text((x, pad), lbl, fill=(235, 235, 235), font=font)
    sheet.paste(im, (x, pad + lbl_h))
    x += im.width + pad

out_path = out_dir / 'sheet.png'
sheet.save(out_path)
print('LOOK SHEET saved:', out_path, sheet.size)
"""
    subprocess.run(['python', '-c', py_code, str(out_dir), str(ref_46b), str(dirt_close)], check=True)


def matte_col(name, rgb, rough=0.92):
    m = bpy.data.materials.new(name)
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (*rgb, 1.0)
    bsdf.inputs['Roughness'].default_value = rough
    return m


def crater_painted_material(a):
    """PBR material driven by painted 2048 Diff, RoughMet (G=rough, B=met), and Normal."""
    m = bpy.data.materials.new('crater_pavement_painted')
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.20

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
    nmap.inputs['Strength'].default_value = 1.0
    nt.links.new(t_norm.outputs['Color'], nmap.inputs['Color'])
    nt.links.new(nmap.outputs['Normal'], bsdf.inputs['Normal'])
    return m


def sheet_painted_material(a):
    """Alpha-blended matt material for the 1024 RGBA pavement see-through sheet."""
    m = bpy.data.materials.new('crater_sheet_painted')
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.94
    bsdf.inputs['Metallic'].default_value = 0.0
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.12

    t_diff = nt.nodes.new('ShaderNodeTexImage')
    t_diff.image = bpy.data.images.load(str(a.png('crater_sheet', 'Diff')))
    t_diff.image.colorspace_settings.name = 'sRGB'
    t_diff.extension = 'CLIP'
    nt.links.new(t_diff.outputs['Color'], bsdf.inputs['Base Color'])
    nt.links.new(t_diff.outputs['Alpha'], bsdf.inputs['Alpha'])
    return m


def unrepeated_ground_material(name, crop_path, avg_lin_rgb, plane_size=400.0):
    """Single-plane ground shader: exact unrepeated 27.644 m crop centred at (0,0),
    plain average colour everywhere beyond (zero repetition, zero z-fighting!).
    """
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.94
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.12

    tc = nt.nodes.new('ShaderNodeTexCoord')
    # Map world Object XY in [-CROP_M/2, +CROP_M/2] -> UV [0, 1]
    mp = nt.nodes.new('ShaderNodeMapping')
    inv_sz = 1.0 / CROP_M
    mp.inputs['Location'].default_value = (0.5, 0.5, 0.0)
    mp.inputs['Scale'].default_value = (inv_sz, inv_sz, 1.0)
    nt.links.new(tc.outputs['Object'], mp.inputs['Vector'])

    t_img = nt.nodes.new('ShaderNodeTexImage')
    t_img.image = bpy.data.images.load(str(crop_path))
    t_img.image.colorspace_settings.name = 'sRGB'
    t_img.extension = 'CLIP'
    nt.links.new(mp.outputs['Vector'], t_img.inputs['Vector'])

    # Inside crop square: t_img.outputs['Alpha'] == 1 (outside CLIP returns alpha 0!)
    mix = nt.nodes.new('ShaderNodeMix')
    mix.data_type = 'RGBA'
    mix.inputs['A'].default_value = (*avg_lin_rgb, 1.0)
    nt.links.new(t_img.outputs['Alpha'], mix.inputs['Factor'])
    nt.links.new(t_img.outputs['Color'], mix.inputs['B'])
    nt.links.new(mix.outputs['Result'], bsdf.inputs['Base Color'])
    return m


def make_figure(col, base_loc, rot_z=0.0):
    """1.75 m human scale figure in neutral matte olive-grey."""
    mat_body = matte_col('fig_body', (0.14, 0.15, 0.12), 0.88)
    mat_head = matte_col('fig_head', (0.28, 0.22, 0.18), 0.85)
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
    return parent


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


def configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=34.0):
    """Calibrate sun + sky so horizontal diffuse receives exact DCS pavement linear (2.50, 2.45, 2.30)."""
    elev = math.radians(elev_deg)
    azim = math.radians(azim_deg)
    sun_dir = Vector((math.cos(elev) * math.cos(azim), math.cos(elev) * math.sin(azim), -math.sin(elev)))
    sun.rotation_euler = sun_dir.to_track_quat('-Z', 'Y').to_euler()

    if elev_deg >= 30.0:
        # Sky ambient (0.58, 0.59, 0.62) + Sun 6.6554 * sin(65)/pi * (1.000, 0.9688, 0.8750) = (2.50, 2.45, 2.30)!
        sun.data.color = (1.000, 0.9688, 0.8750)
        sun.data.energy = 6.6554
        sun.data.angle = math.radians(1.2)
        bg.inputs['Color'].default_value = (0.58, 0.59, 0.62, 1.0)
        bg.inputs['Strength'].default_value = 1.0
    else:
        # 12-degree low sun: raking golden light + cool sky fill
        sun.data.color = (1.00, 0.74, 0.42)
        sun.data.energy = 12.5
        sun.data.angle = math.radians(1.5)
        bg.inputs['Color'].default_value = (0.38, 0.44, 0.56, 1.0)
        bg.inputs['Strength'].default_value = 0.65


SECOND_HALF = '03,06,08,09,10,11'  # rendered by a second Blender at the same time


def main():
    a = A.load()
    out = a.reviews / 'look'
    out.mkdir(parents=True, exist_ok=True)

    # Optional picture numbers after the asset folder (02,12) render only those, without the sheet.
    opts = sys.argv[sys.argv.index('--') + 2:] if '--' in sys.argv else []
    only = set(opts[0].split(',')) if opts else None
    helper = None
    if only is None:
        helper = subprocess.Popen([
            bpy.app.binary_path, '--background', '--factory-startup', '--python-exit-code', '1',
            '--python', str(Path(__file__).resolve()), '--', str(a.dir), SECOND_HALF,
        ])
    tag = '_' + opts[0].replace(',', '') if opts else ''  # own ground files, so two processes never share one

    repo_root = a.dir.parent.parent
    pics_dir = repo_root / '.scratch' / 'bomb-craters' / 'research' / '11-pavement' / 'work' / 'pics'
    rwy_src = pics_dir / 'Kob_rwy_top.png'
    road_src = pics_dir / 'Sen_road2_top.png'
    ref_46b = a.dir / 'references' / 'tyndall-1975-fig46b-upheaval.jpg'
    dirt_close = repo_root / 'models' / 'crater' / 'reviews' / 'look' / '06-close.png'

    rwy_crop_path = a.tex / f'_rwy_crop_albedo{tag}.png'
    road_crop_path = a.tex / f'_road_crop_albedo{tag}.png'
    rwy_avg_lin = prepare_dcs_ground_crop(rwy_src, rwy_crop_path)
    road_avg_lin = prepare_dcs_ground_crop(road_src, road_crop_path)

    bpy.ops.wm.open_mainfile(filepath=str(a.model))
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.render.threads_mode = 'FIXED'
    sc.render.threads = 4
    sc.cycles.samples = 32
    sc.cycles.use_denoising = True
    sc.cycles.max_bounces = 4
    sc.cycles.transparent_max_bounces = 8
    sc.view_settings.view_transform = 'Standard'
    sc.render.image_settings.file_format = 'PNG'

    col = bpy.data.collections[a.collection]
    model_objs = [o for o in col.all_objects if o.type == 'MESH']
    earth_obj = bpy.data.objects[a.body]
    sheet_obj = bpy.data.objects.get('pavement_sheet')
    solid_objs = [o for o in model_objs if o != sheet_obj]

    crater_mat = crater_painted_material(a)
    sheet_mat = sheet_painted_material(a)
    for o in model_objs:
        o.data.materials.clear()
        o.data.materials.append(sheet_mat if o == sheet_obj else crater_mat)
    # Switch off cast shadows on see-through sheet (matches DCS, eliminates shadow band!)
    if sheet_obj is not None:
        sheet_obj.visible_shadow = False

    stage = bpy.data.collections.new('RenderStage')
    sc.collection.children.link(stage)

    bpy.ops.mesh.primitive_plane_add(size=400.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.object
    ground.name = 'DCSGround'
    mat_rwy = unrepeated_ground_material('dcs_runway', rwy_crop_path, rwy_avg_lin)
    mat_road = unrepeated_ground_material('dcs_road', road_crop_path, road_avg_lin)
    ground.data.materials.append(mat_rwy)
    for c in list(ground.users_collection):
        c.objects.unlink(ground)
    stage.objects.link(ground)

    w = sc.world = bpy.data.worlds.new('CaucasusSky')
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    sun_data = bpy.data.lights.new('Sun', 'SUN')
    sun = bpy.data.objects.new('Sun', sun_data)
    stage.objects.link(sun)
    configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=34.0)

    cam_data = bpy.data.cameras.new('LookCam')
    cam = bpy.data.objects.new('LookCam', cam_data)
    stage.objects.link(cam)
    sc.camera = cam

    all_bvh = build_combined_bvh(solid_objs)

    def hit_z(x, y):
        loc, _, _, _ = all_bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        return float(loc.z) if loc is not None else 0.0

    fig = make_figure(stage, (6.85, -0.4, 0.0))

    def shoot(filename, loc, target, res=(1100, 740), lens=45.0, ortho=None, up='Y'):
        number = filename[:2]
        if (only is not None and number not in only) or (only is None and number in SECOND_HALF.split(',')):
            return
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

    # 1. 01-low.png (runway, June noon)
    fig.location = (6.85, -0.4, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('01-low.png', (0.0, -20.0, 2.0), (0.35, 0.0, 0.40), res=(1100, 700), lens=44.0)

    # 2. 02-close.png (runway, matching fig46b)
    fig.location = (-5.75, -3.75, 0.0)
    fig.rotation_euler = (0.0, 0.0, math.radians(-50))
    shoot('02-close.png', (3.6, -9.4, 1.60), (-1.5, -4.6, 0.44), res=(1080, 760), lens=35.0)

    # 2b. 12-plate-close.png: one steep plate and one low plate from 2 m away, eye height 1.7 m (runway)!
    #     Aim directly at the foreground steep+low plate pair around (-1.0, -5.8) from 2 m outside (~(-1.8, -7.8, 1.70))
    #     so both the steep concrete grain/chips/cracks AND the low-plate-to-runway transition fill the frame!
    fig.hide_render = True
    for ch in fig.children:
        ch.hide_render = True
    shoot('12-plate-close.png', (-1.85, -8.35, 1.70), (-1.10, -5.85, 0.28), res=(1100, 780), lens=36.0)
    fig.hide_render = False
    for ch in fig.children:
        ch.hide_render = False

    # 3. 03-rim.png (standing on near lip looking across)
    near_lip_y, near_lip_z = -4.75, 0.70
    for yy in [-4.3 - 0.06 * i for i in range(18)]:
        zz = hit_z(0.0, yy)
        if zz > near_lip_z:
            near_lip_z, near_lip_y = zz, yy
    far_lip_y, far_lip_z = 4.75, 0.0
    for yy in [4.2 + 0.06 * i for i in range(18)]:
        zz = min(hit_z(0.45, yy), hit_z(0.65, yy))
        if zz > far_lip_z:
            far_lip_z, far_lip_y = zz, yy
    fig.location = (0.55, far_lip_y, far_lip_z - 0.02)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('03-rim.png', (0.0, near_lip_y - 0.20, near_lip_z + 1.55), (0.0, 4.6, 0.56), res=(1020, 760), lens=36.0)

    # 4. 07-close-notch.png (runway, outside Notch 1)
    notch_ang = math.radians(36.0)
    cam_r = 9.15
    fig.location = (6.65 * math.cos(math.radians(23.0)), 6.65 * math.sin(math.radians(23.0)), 0.0)
    fig.rotation_euler = (0.0, 0.0, math.radians(125))
    shoot(
        '07-close-notch.png',
        (cam_r * math.cos(notch_ang), cam_r * math.sin(notch_ang), 1.60),
        (4.80 * math.cos(math.radians(34.0)), 4.80 * math.sin(math.radians(34.0)), 0.48),
        res=(1080, 760),
        lens=32.0,
    )

    # 5. 04-heli.png (runway, 45 deg, 40 m) & 09-no-sheet.png (without sheet)
    fig.location = (7.5, -0.5, 0.0)
    fig.rotation_euler = (0.0, 0.0, math.radians(-35))
    d45 = 40.0 * math.cos(math.radians(45.0))
    shoot('04-heli.png', (d45 * 0.52, -d45 * 0.85, d45), (0.0, 0.0, 0.25), res=(1100, 740), lens=50.0)
    if sheet_obj is not None:
        sheet_obj.hide_render = True
    shoot('09-no-sheet.png', (d45 * 0.52, -d45 * 0.85, d45), (0.0, 0.0, 0.25), res=(1100, 740), lens=50.0)
    if sheet_obj is not None:
        sheet_obj.hide_render = False

    # 6. 05-top.png (runway, overhead)
    fig.location = (7.5, -0.5, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('05-top.png', (0.0, 0.0, 26.0), (0.0, 0.0, 0.0), res=(1020, 1020), ortho=19.2, up='Y')

    # 7. 08-low-sun.png (view 01 on runway, sun at 12 degrees)
    configure_june_noon_light(sun, bg, elev_deg=12.0, azim_deg=34.0)
    fig.location = (6.85, -0.4, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('08-low-sun.png', (0.0, -20.0, 2.0), (0.35, 0.0, 0.40), res=(1100, 700), lens=44.0)

    # 8. 10-road-heli.png & 11-road-low.png (June noon on Sen_road2_top.png!)
    configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=34.0)
    ground.data.materials[0] = mat_road
    fig.location = (7.5, -0.5, 0.0)
    fig.rotation_euler = (0.0, 0.0, math.radians(-35))
    shoot('10-road-heli.png', (d45 * 0.52, -d45 * 0.85, d45), (0.0, 0.0, 0.25), res=(1100, 740), lens=50.0)
    fig.location = (6.85, -0.4, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('11-road-low.png', (0.0, -20.0, 2.0), (0.35, 0.0, 0.40), res=(1100, 700), lens=44.0)

    # 9. 06-section.png (bisected cross-section through Y=0 with Z=0 ground datum)
    for o in solid_objs:
        c = o.copy()
        c.data = o.data.copy()
        stage.objects.link(c)
        bm = bmesh.new()
        bm.from_mesh(c.data)
        bm.transform(c.matrix_world)
        bmesh.ops.bisect_plane(
            bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
            dist=1e-4, plane_co=(0.0, 0.0, 0.0), plane_no=(0.0, 1.0, 0.0),
            clear_inner=True,
            use_snap_center=False,
        )
        if o != earth_obj:
            cut_edges = [
                e for e in bm.edges
                if len(e.link_faces) == 1 and abs(e.verts[0].co.y) < 1e-3 and abs(e.verts[1].co.y) < 1e-3
            ]
            if cut_edges:
                bmesh.ops.edgeloop_fill(bm, edges=cut_edges)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.transform(c.matrix_world.inverted())
        bm.to_mesh(c.data)
        bm.free()
        o.hide_render = True
    if sheet_obj is not None:
        sheet_obj.hide_render = True

    earth_bvh = build_combined_bvh([earth_obj])
    xs = [-6.5 + 0.025 * i for i in range(521)]
    prof = []
    for x in xs:
        loc, _, _, _ = earth_bvh.ray_cast(Vector((x, 0.0, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        if loc is not None:
            prof.append((x, -0.003, float(loc.z)))
    if len(prof) >= 2:
        fill_verts = prof + [(prof[-1][0], -0.003, -0.56), (prof[0][0], -0.003, -0.56)]
        fill_mesh = bpy.data.meshes.new('SectionFill')
        fill_mesh.from_pydata(fill_verts, [], [tuple(reversed(range(len(fill_verts))))])
        fill_obj = bpy.data.objects.new('SectionFill', fill_mesh)
        fill_obj.data.materials.append(matte_col('sec_fill', (0.05, 0.04, 0.03), 0.98))
        stage.objects.link(fill_obj)

    datum_mesh = bpy.data.meshes.new('GroundDatum')
    datum_mesh.from_pydata(
        [(-8.8, -0.018, -0.014), (8.8, -0.018, -0.014), (8.8, -0.018, 0.014), (-8.8, -0.018, 0.014)],
        [], [(0, 1, 2, 3)],
    )
    datum_obj = bpy.data.objects.new('GroundDatum', datum_mesh)
    datum_obj.data.materials.append(matte_col('datum_line', (0.35, 0.35, 0.35), 0.90))
    stage.objects.link(datum_obj)

    ground.hide_render = True
    fig.location = (7.4, 0.15, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('06-section.png', (0.0, -24.0, 0.50), (0.2, 0.0, 0.45), res=(1260, 440), ortho=17.4)

    if only is not None:
        for p in (rwy_crop_path, road_crop_path):
            p.unlink(missing_ok=True)
        print(f'LOOK PART PASS {sorted(only)}')
        return
    if helper.wait() != 0:
        raise SystemExit('LOOK RESULT FAIL: the second Blender process failed')
    compose_look_sheet(out, ref_46b, dirt_close)
    print(f'LOOK RESULT PASS 13 pictures in {out}')


if __name__ == '__main__':
    main()

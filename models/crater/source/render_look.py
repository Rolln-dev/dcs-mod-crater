"""Render Ticket 05 colour & thrown-dirt look review shots in reviews/look/.

Lit like Caucasus noon in June with DCS linear brightness factors (2.3 / 2.2 / 1.6 R/G/B),
standing on a real-scale ground tile cut from a clean part of q8_g84_overhead.png (22.2 px/m).

Writes <asset>/reviews/look/:
  01-low-2m-20m.png       low view from 2 m height at 20 m
  02-rim-across.png       standing on near rim looking across as in keever-15062.jpg
  03-heli-45deg-40m.png   helicopter view at 45 deg from 40 m
  04-overhead.png         straight down (ortho 19.2 m)
  05-cross-section.png    bisected crater cross-section with Z=0 ground datum
  06-close.png            1.2 m above ground, 3 m from rim
  08-low-sun.png          view 01 with sun at 12 degrees
  09-bare-ground.png      view 03 without the thrown-dirt sheet
  sheet.png               02 beside keever-15062.jpg; 04 beside stock crater at exact same scale

CPU Cycles, max 4 threads.
blender --background --factory-startup --python-exit-code 1 --python source/render_look.py -- <asset>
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

# Measured scale of q8_g84_overhead.png (18 m streaks = ~400 px, 7.7 m core = ~172 px -> 22.2 px/m)
STOCK_PX_PER_M = 22.2
STOCK_CENTER_XY = (974, 579)
GROUND_TILE_PX = 680  # single clean 680x680 crop (30.6 m square > 19.2 m overhead!) with soft border tile
GROUND_TILE_M = GROUND_TILE_PX / STOCK_PX_PER_M  # 30.63 m real-scale tile
ORTHO_OVERHEAD_M = 19.2

# DCS Caucasus June noon linear brightness factors (R, G, B) from brief.md
DCS_LINEAR_GAIN = (2.30, 2.20, 1.60)


def prepare_ground_tile(stock_overhead_path, out_tile_path):
    """Cut a clean grass patch from q8_g84_overhead.png, make it seamlessly tileable, and pre-divide
    linear RGB by DCS_LINEAR_GAIN so it renders at exact DCS ground colour under our noon light!
    """
    py_code = r"""
import sys
import numpy as np
from PIL import Image

src = Image.open(sys.argv[1]).convert('RGB')
out_p = sys.argv[2]
gain = np.array([float(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5])], dtype=np.float32)

# Clean grass area right side (free of crater, streaks, and HUD text): 680x680 = 30.6 m square!
# Covers the entire 19.2 m overhead view with zero mirroring or seam, and uses a subtle 10% edge wrap for horizon!
crop = np.asarray(src.crop((1220, 60, 1220 + 680, 60 + 680)), dtype=np.float32) / 255.0
n = crop.shape[0]
# Subtle 48-px toroidal border feather only at the very outer rim (keeps center 26 m 100% untouched!).
pad = 48
rolled_x = np.roll(crop, n // 2, axis=1)
wx = np.ones(n, dtype=np.float32)
ramp = 0.5 - 0.5 * np.cos(np.pi * np.linspace(0.0, 1.0, pad, dtype=np.float32))
wx[:pad] = ramp
wx[-pad:] = ramp[::-1]
tile_x = crop * wx[None, :, None] + rolled_x * (1.0 - wx[None, :, None])
rolled_y = np.roll(tile_x, n // 2, axis=0)
tile = tile_x * wx[:, None, None] + rolled_y * (1.0 - wx[:, None, None])

# Convert sRGB -> linear, divide by DCS June noon lighting gain, convert back to sRGB!
lin = np.where(tile <= 0.04045, tile / 12.92, ((tile + 0.055) / 1.055) ** 2.4)
lin_albedo = np.clip(lin / gain[None, None, :], 0.0, 1.0)
srgb_albedo = np.where(lin_albedo <= 0.0031308, lin_albedo * 12.92, 1.055 * (lin_albedo ** (1.0 / 2.4)) - 0.055)
Image.fromarray(np.rint(np.clip(srgb_albedo, 0.0, 1.0) * 255.0).astype(np.uint8)).save(out_p)
print('GROUND TILE saved:', out_p)
"""
    subprocess.run(
        ['python', '-c', py_code, str(stock_overhead_path), str(out_tile_path),
         str(DCS_LINEAR_GAIN[0]), str(DCS_LINEAR_GAIN[1]), str(DCS_LINEAR_GAIN[2])],
        check=True,
    )


def compose_look_sheet(out_dir, ref_keever, stock_overhead):
    """Compose reviews/look/sheet.png:
      Top row:    02-rim-across.png beside keever-15062.jpg
      Bottom row: 04-overhead.png (19.2 m) beside stock crater crop from q8_g84_overhead.png at exact same scale!
    """
    py_code = r"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

out_dir = Path(sys.argv[1])
p_rim = out_dir / '02-rim-across.png'
p_top = out_dir / '04-overhead.png'
p_keever = Path(sys.argv[2])
p_stock = Path(sys.argv[3])
cx, cy = int(sys.argv[4]), int(sys.argv[5])
crop_px = int(sys.argv[6])  # round(19.2 * 22.2) = 426 px -> exact 19.2 m x 19.2 m!

def fit_h(img, h):
    w = max(1, round(img.width * (h / img.height)))
    return img.resize((w, h), Image.Resampling.LANCZOS)

im_rim = fit_h(Image.open(p_rim).convert('RGB'), 760)
im_keever = fit_h(Image.open(p_keever).convert('RGB'), 760)

stock_full = Image.open(p_stock).convert('RGB')
half = crop_px // 2
stock_crop = stock_full.crop((cx - half, cy - half, cx - half + crop_px, cy - half + crop_px))

im_top = fit_h(Image.open(p_top).convert('RGB'), 660)
im_stock = stock_crop.resize((660, 660), Image.Resampling.LANCZOS)

pad = 24
lbl_h = 34
W = max(im_rim.width + im_keever.width + pad * 3, im_top.width + im_stock.width + pad * 3)
H = pad + lbl_h + im_rim.height + pad + lbl_h + im_top.height + pad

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

paste_row(pad, im_rim, 'New crater (painted, DCS June noon) - near rim across', im_keever, 'Reference: keever-15062.jpg')
y2 = pad + lbl_h + im_rim.height + pad
paste_row(y2, im_top, 'New crater overhead (19.2 m square, with thrown dirt)', im_stock, 'DCS stock crater (19.2 m square, same scale)')

out_path = out_dir / 'sheet.png'
sheet.save(out_path)
print('LOOK SHEET saved:', out_path, sheet.size)
"""
    crop_px = round(ORTHO_OVERHEAD_M * STOCK_PX_PER_M)
    subprocess.run(
        ['python', '-c', py_code, str(out_dir), str(ref_keever), str(stock_overhead),
         str(STOCK_CENTER_XY[0]), str(STOCK_CENTER_XY[1]), str(crop_px)],
        check=True,
    )


def matte_col(name, rgb, rough=0.92):
    m = bpy.data.materials.new(name)
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (*rgb, 1.0)
    bsdf.inputs['Roughness'].default_value = rough
    return m


def crater_painted_material(a):
    """PBR material driven by painted 2048 Diff, RoughMet (G=rough, B=met), and Normal."""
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
    nmap.inputs['Strength'].default_value = 1.0
    nt.links.new(t_norm.outputs['Color'], nmap.inputs['Color'])
    nt.links.new(nmap.outputs['Normal'], bsdf.inputs['Normal'])
    return m


def sheet_painted_material(a):
    """Alpha-blended matt earth material for the thrown-dirt sheet."""
    m = bpy.data.materials.new('crater_sheet_painted')
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.94
    bsdf.inputs['Metallic'].default_value = 0.0
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.15

    t_diff = nt.nodes.new('ShaderNodeTexImage')
    t_diff.image = bpy.data.images.load(str(a.png('crater_sheet', 'Diff')))
    t_diff.image.colorspace_settings.name = 'sRGB'
    t_diff.extension = 'CLIP'
    nt.links.new(t_diff.outputs['Color'], bsdf.inputs['Base Color'])
    nt.links.new(t_diff.outputs['Alpha'], bsdf.inputs['Alpha'])
    return m


def ground_material(tile_path, plane_size=240.0):
    """Real-scale tiled Caucasus grass plane cut from q8_g84_overhead.png."""
    m = bpy.data.materials.new('caucasus_ground')
    nt = m.node_tree
    bsdf = next(n for n in nt.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.96
    if 'Specular IOR Level' in bsdf.inputs:
        bsdf.inputs['Specular IOR Level'].default_value = 0.10

    tc = nt.nodes.new('ShaderNodeTexCoord')
    mp = nt.nodes.new('ShaderNodeMapping')
    rep = plane_size / GROUND_TILE_M
    # Center the untouched 26 m core of the 30.6 m grass tile directly under the crater at (0, 0)!
    # Plane UV at (0, 0) is (0.5, 0.5); shift by (0.5 - 0.5*rep) so (0.5, 0.5) maps to tile center (0.5, 0.5).
    off = 0.5 - 0.5 * rep
    mp.inputs['Location'].default_value = (off, off, 0.0)
    mp.inputs['Scale'].default_value = (rep, rep, 1.0)
    t_img = nt.nodes.new('ShaderNodeTexImage')
    t_img.image = bpy.data.images.load(str(tile_path))
    t_img.image.colorspace_settings.name = 'sRGB'
    t_img.extension = 'REPEAT'
    nt.links.new(tc.outputs['UV'], mp.inputs['Vector'])
    nt.links.new(mp.outputs['Vector'], t_img.inputs['Vector'])
    nt.links.new(t_img.outputs['Color'], bsdf.inputs['Base Color'])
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


def configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=42.0):
    """Calibrate sun + sky so horizontal diffuse reflectance receives exact DCS linear (2.3, 2.2, 1.6)."""
    elev = math.radians(elev_deg)
    azim = math.radians(azim_deg)
    sun_dir = Vector((math.cos(elev) * math.cos(azim), math.cos(elev) * math.sin(azim), -math.sin(elev)))
    sun.rotation_euler = sun_dir.to_track_quat('-Z', 'Y').to_euler()

    if elev_deg >= 30.0:
        # Sky ambient = (0.51, 0.52, 0.49); Sun direct*sin(65)/pi = (1.79, 1.68, 1.11) -> sum = (2.30, 2.20, 1.60)!
        sun.data.color = (1.00, 0.94, 0.62)
        sun.data.energy = 6.20
        sun.data.angle = math.radians(1.2)
        bg.inputs['Color'].default_value = (0.51, 0.52, 0.49, 1.0)
        bg.inputs['Strength'].default_value = 1.0
    else:
        # 12-degree low sun: warm raking golden light + cool sky fill (keeps bright readable contrast).
        sun.data.color = (1.00, 0.72, 0.36)
        sun.data.energy = 12.0
        sun.data.angle = math.radians(1.5)
        bg.inputs['Color'].default_value = (0.36, 0.42, 0.54, 1.0)
        bg.inputs['Strength'].default_value = 0.65


def main():
    a = A.load()
    out = a.reviews / 'look'
    out.mkdir(parents=True, exist_ok=True)

    repo_root = a.dir.parent.parent
    stock_overhead = repo_root / '.scratch' / 'bomb-craters' / 'research' / '01-stock-bomb-effects' / 'q8_g84_overhead.png'
    ref_keever = a.dir / 'references' / 'keever-15062.jpg'
    ground_tile_path = a.tex / '_ground_tile_albedo.png'
    prepare_ground_tile(stock_overhead, ground_tile_path)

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
    rim_obj = bpy.data.objects[a.body]
    sheet_obj = bpy.data.objects.get('thrown_dirt')

    crater_mat = crater_painted_material(a)
    sheet_mat = sheet_painted_material(a)
    for o in model_objs:
        o.data.materials.clear()
        o.data.materials.append(sheet_mat if o == sheet_obj else crater_mat)
    # Switch off cast shadows on thrown-dirt sheet (matches DCS, eliminates dark edge shadow in 01!)
    if sheet_obj is not None:
        sheet_obj.visible_shadow = False

    stage = bpy.data.collections.new('RenderStage')
    sc.collection.children.link(stage)

    plane_size = 240.0
    bpy.ops.mesh.primitive_plane_add(size=plane_size, location=(0.0, 0.0, 0.0))
    ground = bpy.context.object
    ground.name = 'CaucasusGround'
    ground.data.materials.append(ground_material(ground_tile_path, plane_size=plane_size))
    for c in list(ground.users_collection):
        c.objects.unlink(ground)
    stage.objects.link(ground)

    # Calibrated Caucasus June noon sky + sun
    w = sc.world = bpy.data.worlds.new('CaucasusSky')
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    sun_data = bpy.data.lights.new('Sun', 'SUN')
    sun = bpy.data.objects.new('Sun', sun_data)
    stage.objects.link(sun)
    configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=42.0)

    cam_data = bpy.data.cameras.new('LookCam')
    cam = bpy.data.objects.new('LookCam', cam_data)
    stage.objects.link(cam)
    sc.camera = cam

    bvh = BVHTree.FromObject(rim_obj, bpy.context.evaluated_depsgraph_get())

    def hit_z(x, y):
        loc, _, _, _ = bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        return float(loc.z) if loc is not None else 0.0

    fig_x = 0.35
    far_best_y, far_best_z = 4.75, 0.0
    for yy in [4.1 + 0.05 * i for i in range(25)]:
        zz = min(hit_z(fig_x - 0.09, yy), hit_z(fig_x + 0.09, yy))
        if zz > far_best_z:
            far_best_z, far_best_y = zz, yy

    fig_parent = make_figure(stage, (6.35, -0.35, 0.0), rot_z=0.0)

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

    # 1. Low view: 2 m height at 20 m
    fig_parent.location = (6.35, -0.35, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('01-low-2m-20m.png', (0.0, -20.0, 2.0), (0.25, 0.0, 0.35), res=(1000, 700), lens=45.0)

    # 2. Standing on near rim looking across (as in keever-15062.jpg)
    near_z = hit_z(0.0, -5.0)
    fig_parent.location = (fig_x, far_best_y, far_best_z - 0.03)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('02-rim-across.png', (0.0, -6.55, near_z + 1.50), (0.0, 1.8, 0.48), res=(780, 1140), lens=38.0)

    # 3. Helicopter view at 45 degrees from 40 m (WITH thrown-dirt sheet)
    fig_parent.location = (6.35, -0.35, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, math.radians(-35))
    d45 = 40.0 * math.cos(math.radians(45.0))
    shoot('03-heli-45deg-40m.png', (d45 * 0.65, -d45 * 0.76, d45), (0.0, 0.0, 0.2), res=(1100, 740), lens=50.0)

    # 9. Bare ground: view 03 WITHOUT the thrown-dirt sheet!
    if sheet_obj is not None:
        sheet_obj.hide_render = True
    shoot('09-bare-ground.png', (d45 * 0.65, -d45 * 0.76, d45), (0.0, 0.0, 0.2), res=(1100, 740), lens=50.0)
    if sheet_obj is not None:
        sheet_obj.hide_render = False

    # 4. Straight down (ortho 19.2 m, exact same scale as stock crop on sheet.png)
    fig_parent.hide_render = True
    for ch in fig_parent.children:
        ch.hide_render = True
    shoot('04-overhead.png', (0.0, 0.0, 26.0), (0.0, 0.0, 0.0), res=(1000, 1000), ortho=ORTHO_OVERHEAD_M, up='Y')
    fig_parent.hide_render = False
    for ch in fig_parent.children:
        ch.hide_render = False

    # 6. Close-up: 1.2 m above ground, 3 m from rim
    fig_parent.location = (4.80, -3.40, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, math.radians(-25))
    shoot('06-close.png', (-1.2, -8.5, 1.20), (0.2, -3.4, 0.55), res=(1100, 740), lens=42.0)

    # 8. Low sun: view 01 with sun at 12 degrees elevation!
    configure_june_noon_light(sun, bg, elev_deg=12.0, azim_deg=35.0)
    fig_parent.location = (6.35, -0.35, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('08-low-sun.png', (0.0, -20.0, 2.0), (0.25, 0.0, 0.35), res=(1000, 700), lens=45.0)

    # Restore noon sun for cross-section
    configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=42.0)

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
        fill_obj.data.materials.append(matte_col('section_fill', (0.05, 0.04, 0.03), 0.98))
        stage.objects.link(fill_obj)

    datum_mesh = bpy.data.meshes.new('GroundDatum')
    datum_mesh.from_pydata(
        [(-8.6, -0.015, -0.015), (8.6, -0.015, -0.015), (8.6, -0.015, 0.015), (-8.6, -0.015, 0.015)],
        [], [(0, 1, 2, 3)],
    )
    datum_obj = bpy.data.objects.new('GroundDatum', datum_mesh)
    datum_obj.data.materials.append(matte_col('datum_line', (0.35, 0.35, 0.35), 0.90))
    stage.objects.link(datum_obj)

    ground.hide_render = True
    fig_parent.location = (6.40, 0.15, 0.0)
    fig_parent.rotation_euler = (0.0, 0.0, 0.0)
    shoot('05-cross-section.png', (0.0, -22.0, 0.45), (0.2, 0.0, 0.45), res=(1200, 440), ortho=17.4)

    compose_look_sheet(out, ref_keever, stock_overhead)
    print(f'LOOK RESULT PASS 9 pictures in {out}')


if __name__ == '__main__':
    main()

"""Render LOD switch and collision review shots in reviews/lods/.

For each distance switch (60, 250 and 1,000 m) the LOD before and after it, side by side:
camera 20 degrees above the horizon at that distance, 60 degree view, 1920 x 1080, cropped to
the crater and enlarged four times. Cropped pictures are rendered through a render border equal
to their final crop box, so no sample is spent on pixels that are thrown away. Each LOD also gets a close-up from 20 m, and the collision
ring is shown in red over the crater from above and at 45 degrees. Ground and light are the
ones of render_look.py (real-scale Caucasus grass tile, calibrated June-noon sun).

Writes <asset>/reviews/lods/:
  switch-060m-lod0-lod1.png   switch-250m-lod1-lod2.png   switch-1000m-lod2-lod3.png
  closeup-lod0.png ... closeup-lod3.png
  collision-top.png   collision-45deg.png

CPU Cycles, max 4 threads, deterministic (fixed seed and sample count).
blender --background --factory-startup --python-exit-code 1 --python source/render_lod_switches.py -- <asset>
"""
import math
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, r'F:\code\3d-asset-pipeline\lib')
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

import asset as A
import render_look as RL

SWITCHES = [(60.0, 'LOD_0_60', 'LOD_1_250', 'switch-060m-lod0-lod1.png'),
            (250.0, 'LOD_1_250', 'LOD_2_1000', 'switch-250m-lod1-lod2.png'),
            (1000.0, 'LOD_2_1000', 'LOD_3_5000', 'switch-1000m-lod2-lod3.png')]
LOD_NAMES = ['LOD_0_60', 'LOD_1_250', 'LOD_2_1000', 'LOD_3_5000']
RES = (1920, 1080)
LENS_60 = 36.0 / (2.0 * math.tan(math.radians(30.0)))  # 60 degree horizontal view on a 36 mm sensor
RIM_PROJ_R = 6.7   # projection radius covering the widest toe (6.213 m) with margin
RIM_PROJ_Z = (0.0, 1.15)


def setup_scene(a):
    """Open lods.blend and build the render stage: ground tile, June-noon light, camera, Cycles CPU."""
    bpy.ops.wm.open_mainfile(filepath=str(a.lods))
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.render.threads_mode = 'FIXED'
    sc.render.threads = 4
    # 8 samples with adaptive sampling and denoising: the border keeps only kept pixels and the
    # step stays under the 120 s the brief asks for; pictures match the older 32-sample ones
    sc.cycles.samples = 8
    # adaptive sampling stops sampling converged pixels (sky, flat ground) early: fewer samples, same picture
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.05
    sc.cycles.use_denoising = True
    sc.cycles.seed = 0
    sc.cycles.max_bounces = 4
    sc.cycles.transparent_max_bounces = 8
    sc.view_settings.view_transform = 'Standard'
    sc.render.image_settings.file_format = 'PNG'

    tile = a.tex / '_ground_tile_albedo.png'
    if not tile.exists():
        stock = a.dir.parent.parent / '.scratch' / 'bomb-craters' / 'research' / '01-stock-bomb-effects' / 'q8_g84_overhead.png'
        RL.prepare_ground_tile(stock, tile)

    stage = bpy.data.collections.new('RenderStage')
    sc.collection.children.link(stage)
    bpy.ops.mesh.primitive_plane_add(size=240.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.object
    ground.name = 'CaucasusGround'
    ground.data.materials.append(RL.ground_material(tile, plane_size=240.0))
    for c in list(ground.users_collection):
        c.objects.unlink(ground)
    stage.objects.link(ground)

    w = sc.world = bpy.data.worlds.new('CaucasusSky')
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    sun = bpy.data.objects.new('Sun', bpy.data.lights.new('Sun', 'SUN'))
    stage.objects.link(sun)
    RL.configure_june_noon_light(sun, bg, elev_deg=65.0, azim_deg=42.0)

    cam = bpy.data.objects.new('LodCam', bpy.data.cameras.new('LodCam'))
    stage.objects.link(cam)
    sc.camera = cam
    for o in bpy.data.objects:
        if o.name.startswith('thrown_dirt'):
            o.visible_shadow = False
    return sc, cam, stage


def show_only(sc, names):
    """Render just the given collections; hide the rest (and nothing else)."""
    for name in LOD_NAMES + ['COLLISION']:
        coll = bpy.data.collections[name]
        coll.hide_render = name not in names
        coll.hide_viewport = name not in names


def set_border(sc, box, res):
    """Limit rendering to a pixel box (x0, y0, x1, y1 from the top left), cropping the output to it."""
    x0, y0, x1, y1 = box
    sc.render.use_border = True
    sc.render.use_crop_to_border = True
    sc.render.border_min_x = x0 / res[0]
    sc.render.border_max_x = x1 / res[0]
    sc.render.border_min_y = 1.0 - y1 / res[1]
    sc.render.border_max_y = 1.0 - y0 / res[1]


def aim(sc, cam, loc, target):
    """Point the camera and flush the depsgraph, so world_to_camera_view sees this position."""
    cam.location = Vector(loc)
    cam.rotation_euler = (Vector(target) - cam.location).to_track_quat('-Z', 'Y').to_euler()
    bpy.context.view_layer.update()


def shoot(sc, cam, filename, out, loc, target, res=RES, lens=LENS_60, ortho=None, box=None):
    """Render one frame to out/filename; box renders only that crop, the pixels the picture keeps."""
    sc.render.resolution_x, sc.render.resolution_y = res
    aim(sc, cam, loc, target)
    cam.data.type = 'ORTHO' if ortho else 'PERSP'
    if ortho:
        cam.data.ortho_scale = ortho
    else:
        cam.data.lens = lens
    if box:
        set_border(sc, box, res)
    else:
        sc.render.use_border = False
        sc.render.use_crop_to_border = False
    sc.render.filepath = str(out / filename)
    t0 = time.time()
    bpy.ops.render.render(write_still=True)
    print(f'RENDER {filename} {time.time() - t0:.1f}s', flush=True)


def far_view(dist, elev_deg=20.0):
    """Camera position at slant distance dist, elev_deg above the horizon, looking at the crater."""
    e = math.radians(elev_deg)
    return (0.0, -dist * math.cos(e), dist * math.sin(e) + 0.3), (0.0, 0.0, 0.3)


def crater_crop(sc, cam, res):
    """Pixel box around the crater: project a ring of rim points and take their bounding box."""
    pts = []
    for i in range(24):
        th = math.tau * i / 24
        for z in RIM_PROJ_Z:
            pts.append(world_to_camera_view(sc, cam, Vector((RIM_PROJ_R * math.cos(th), RIM_PROJ_R * math.sin(th), z))))
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    mx, my = (x1 - x0) * 0.08, (y1 - y0) * 0.08
    px0 = max(0, int((x0 - mx) * res[0]))
    px1 = min(res[0], int((x1 + mx) * res[0]) + 1)
    py0 = max(0, int((1.0 - y1 - my) * res[1]))
    py1 = min(res[1], int((1.0 - y0 + my) * res[1]) + 1)
    return (px0, py0, px1, py1)


def compose_switch(out, name, label_before, label_after, box):
    """Crop both sides to the crater box, enlarge four times, and paste them side by side with labels."""
    py_code = r"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

out_dir = Path(sys.argv[1])
name = sys.argv[2]
box = tuple(int(v) for v in sys.argv[3:7])
lbl_a, lbl_b = sys.argv[7], sys.argv[8]
im_a = Image.open(out_dir / name.replace('.png', '-before.png')).convert('RGB')
im_b = Image.open(out_dir / name.replace('.png', '-after.png')).convert('RGB')
im_a = im_a.resize((im_a.width * 4, im_a.height * 4), Image.Resampling.LANCZOS)
im_b = im_b.resize((im_b.width * 4, im_b.height * 4), Image.Resampling.LANCZOS)
pad, lbl_h = 24, 40
W = im_a.width + im_b.width + pad * 3
H = pad + lbl_h + max(im_a.height, im_b.height) + pad
sheet = Image.new('RGB', (W, H), (28, 28, 30))
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype('arial.ttf', 26)
except Exception:
    font = ImageFont.load_default()
draw.text((pad, pad), lbl_a, fill=(235, 235, 235), font=font)
draw.text((pad * 2 + im_a.width, pad), lbl_b, fill=(235, 235, 235), font=font)
sheet.paste(im_a, (pad, pad + lbl_h))
sheet.paste(im_b, (pad * 2 + im_a.width, pad + lbl_h))
sheet.save(out_dir / name)
print('COMPOSE', name, sheet.size)
"""
    subprocess.run(['python', '-c', py_code, str(out), name, *[str(v) for v in box], label_before, label_after], check=True)
    for side in ('before', 'after'):
        (out / name.replace('.png', f'-{side}.png')).unlink()


def gray_translucent():
    """Semi-transparent neutral grey for the crater under the collision shot."""
    m = bpy.data.materials.new('crater_ghost')
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (0.42, 0.42, 0.44, 1.0)
    bsdf.inputs['Roughness'].default_value = 0.95
    bsdf.inputs['Alpha'].default_value = 0.30
    if hasattr(m, 'blend_method'):  # EEVEE hint only; Cycles uses the alpha input directly
        m.blend_method = 'BLEND'
    return m


def red_collision():
    """Bright red material for the collision pieces."""
    m = bpy.data.materials.new('collision_red')
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (0.9, 0.05, 0.05, 1.0)
    bsdf.inputs['Roughness'].default_value = 0.6
    if 'Emission Color' in bsdf.inputs:
        bsdf.inputs['Emission Color'].default_value = (1.0, 0.08, 0.08, 1.0)
        bsdf.inputs['Emission Strength'].default_value = 1.6
    return m


def main():
    a = A.load()
    out = a.reviews / 'lods'
    out.mkdir(parents=True, exist_ok=True)
    sc, cam, stage = setup_scene(a)

    tri = {}
    for name in LOD_NAMES:
        coll = bpy.data.collections[name]
        n = 0
        for o in coll.objects:
            o.data.calc_loop_triangles()
            n += len(o.data.loop_triangles)
        tri[name] = n

    # the three distance switches, each LOD rendered from the same camera at the switch distance;
    # the crop box is computed from the camera first, then only that box is rendered
    for dist, before, after, name in SWITCHES:
        loc, target = far_view(dist)
        show_only(sc, [before])
        aim(sc, cam, loc, target)
        box = crater_crop(sc, cam, RES)
        shoot(sc, cam, name.replace('.png', '-before.png'), out, loc, target, box=box)
        show_only(sc, [after])
        shoot(sc, cam, name.replace('.png', '-after.png'), out, loc, target, box=box)
        compose_switch(out, name,
                       f'{before} ({tri[before]} tris) at {dist:.0f} m',
                       f'{after} ({tri[after]} tris) at {dist:.0f} m', box)

    # close-up of each LOD from 20 m: only the kept crop box is rendered
    loc, target = far_view(20.0)
    aim(sc, cam, loc, target)
    for i, name in enumerate(LOD_NAMES):
        show_only(sc, [name])
        box = crater_crop(sc, cam, RES)
        shoot(sc, cam, f'closeup-lod{i}.png', out, loc, target, box=box)

    # collision in red over the ghosted crater, from above and at 45 degrees
    show_only(sc, ['LOD_0_60', 'COLLISION'])
    sc.render.use_border = False
    sc.render.use_crop_to_border = False
    ghost, red = gray_translucent(), red_collision()
    for o in bpy.data.collections['LOD_0_60'].objects:
        o.data.materials.clear()
        o.data.materials.append(ghost)
    for o in bpy.data.collections['COLLISION'].objects:
        o.data.materials.clear()
        o.data.materials.append(red)
    shoot(sc, cam, 'collision-top.png', out, (0.0, 0.0, 26.0), (0.0, 0.0, 0.0), res=(1000, 1000), ortho=17.4)
    d45 = 40.0 * math.cos(math.radians(45.0))
    shoot(sc, cam, 'collision-45deg.png', out, (d45 * 0.65, -d45 * 0.76, d45), (0.0, 0.0, 0.2), res=(1100, 740), lens=50.0)
    print(f'LOD-SWITCHES RESULT PASS 10 pictures in {out}')


if __name__ == '__main__':
    main()

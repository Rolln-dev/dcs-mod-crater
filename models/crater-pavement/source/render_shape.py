"""Render untextured shape review shots for the 12 m pavement crater (Ticket 09).

Plates & loose concrete in light grey, earth in mid brown-grey, 1.75 m scale figure,
sun at 35 degrees elevation. CPU Cycles, max 4 threads.

Writes <asset>/reviews/shape/:
  01-low.png          2 m high, 20 m away
  02-close.png        1.6 m high, 4 m outside the bend (matching tyndall-1975-fig46b-upheaval.jpg)
  03-rim.png          standing on the lip, aimed across at the far plates
  04-heli.png         45 degrees, 40 m
  05-top.png          straight overhead
  06-section.png      cross-section through Y=0 with Z=0 ground datum
  07-close-notch.png  1.6 m high, 3 m outside a dirt-filled notch
  sheet.png           02-close.png beside tyndall-1975-fig46b-upheaval.jpg and tyndall-1975-fig46c-upheaval.jpg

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


def make_flat_mat(name, rgb, rough=0.90):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (*rgb, 1.0)
    bsdf.inputs['Roughness'].default_value = rough
    return m


def make_figure(col, base_loc, rot_z=0.0):
    """Build a recognizable 1.75 m human scale figure."""
    mat_body = make_flat_mat('fig_body', (0.28, 0.29, 0.30), 0.85)
    mat_head = make_flat_mat('fig_head', (0.42, 0.42, 0.42), 0.85)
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


def compose_sheet(out_dir, ref_46b, ref_46c):
    py_code = r"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

out_dir = Path(sys.argv[1])
p_close = out_dir / '02-close.png'
p_46b = Path(sys.argv[2])
p_46c = Path(sys.argv[3])

def fit_h(img, h):
    w = max(1, round(img.width * (h / img.height)))
    return img.resize((w, h), Image.Resampling.LANCZOS)

H_IMG = 640
im_c = fit_h(Image.open(p_close).convert('RGB'), H_IMG)
im_b = fit_h(Image.open(p_46b).convert('RGB'), H_IMG)
im_r = fit_h(Image.open(p_46c).convert('RGB'), H_IMG)

pad = 20
lbl_h = 32
W = pad + im_c.width + pad + im_b.width + pad + im_r.width + pad
H = pad + lbl_h + H_IMG + pad

sheet = Image.new('RGB', (W, H), (28, 28, 30))
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype('arial.ttf', 19)
except Exception:
    font = ImageFont.load_default()

x = pad
for im, lbl in [
    (im_c, 'Model: 02-close.png (1.6 m high, 4 m outside bend)'),
    (im_b, 'Reference: tyndall-1975-fig46b-upheaval.jpg'),
    (im_r, 'Reference: tyndall-1975-fig46c-upheaval.jpg'),
]:
    draw.text((x, pad), lbl, fill=(235, 235, 235), font=font)
    sheet.paste(im, (x, pad + lbl_h))
    x += im.width + pad

out_path = out_dir / 'sheet.png'
sheet.save(out_path)
print('SHEET saved:', out_path, sheet.size)
"""
    subprocess.run(['python', '-c', py_code, str(out_dir), str(ref_46b), str(ref_46c)], check=True)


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
    sc.cycles.samples = 28
    sc.cycles.use_denoising = True
    sc.view_settings.view_transform = 'Standard'
    sc.render.image_settings.file_format = 'PNG'

    col = bpy.data.collections[a.collection]
    model_objs = [o for o in col.all_objects if o.type == 'MESH']
    earth_obj = bpy.data.objects[a.body]

    # Clear, unmistakable review materials: plates in light grey, earth in mid brown-grey.
    mat_plate_top = make_flat_mat('rev_plate', (0.68, 0.68, 0.66), 0.88)
    mat_plate_edge = make_flat_mat('rev_plate_edge', (0.61, 0.60, 0.58), 0.93)
    mat_earth = make_flat_mat('rev_earth', (0.35, 0.30, 0.25), 0.96)
    mat_debris = make_flat_mat('rev_debris', (0.66, 0.65, 0.63), 0.90)

    for o in model_objs:
        if o == earth_obj:
            o.data.materials.clear()
            o.data.materials.append(mat_earth)
        elif o.name.startswith('debris'):
            o.data.materials.clear()
            o.data.materials.append(mat_debris)
        else:
            if len(o.data.materials) >= 2:
                o.data.materials[0] = mat_plate_top
                o.data.materials[1] = mat_plate_edge
            else:
                o.data.materials.clear()
                o.data.materials.append(mat_plate_top)

    stage = bpy.data.collections.new('RenderStage')
    sc.collection.children.link(stage)

    # Neutral slightly-darker light-grey flat runway plane at Z=0 so low plates & cracks read cleanly.
    bpy.ops.mesh.primitive_plane_add(size=400.0, location=(0.0, 0.0, 0.0))
    ground = bpy.context.object
    ground.name = 'Ground_Z0'
    ground.data.materials.append(make_flat_mat('rev_runway', (0.50, 0.50, 0.49), 0.95))
    for c in list(ground.users_collection):
        c.objects.unlink(ground)
    stage.objects.link(ground)

    # Daylight sky + sun at 35 deg elevation, raking across front slabs from front-left!
    w = sc.world = bpy.data.worlds.new('ReviewSky')
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    bg.inputs['Color'].default_value = (0.54, 0.57, 0.62, 1.0)
    bg.inputs['Strength'].default_value = 0.40

    sun_data = bpy.data.lights.new('Sun', 'SUN')
    sun_data.energy = 3.2
    sun_data.angle = math.radians(2.2)
    sun = bpy.data.objects.new('Sun', sun_data)
    elev = math.radians(35.0)
    # Rays travel toward (+X, +Y, -Z) (sun sits in front-left sky, raking across -Y slabs!)
    azim = math.radians(34.0)
    sun_dir = Vector((math.cos(elev) * math.cos(azim), math.cos(elev) * math.sin(azim), -math.sin(elev)))
    sun.rotation_euler = sun_dir.to_track_quat('-Z', 'Y').to_euler()
    stage.objects.link(sun)

    cam_data = bpy.data.cameras.new('ReviewCam')
    cam = bpy.data.objects.new('ReviewCam', cam_data)
    stage.objects.link(cam)
    sc.camera = cam

    all_bvh = build_combined_bvh(model_objs)

    def hit_z(x, y):
        loc, _, _, _ = all_bvh.ray_cast(Vector((x, y, 5.0)), Vector((0.0, 0.0, -1.0)), 10.0)
        return float(loc.z) if loc is not None else 0.0

    fig = make_figure(stage, (7.6, 0.0, 0.0))

    def shoot(filename, loc, target, res=(1100, 740), lens=45.0, ortho=None, up='Y'):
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

    # 1. 01-low.png: 2 m high, 20 m away (keep 1.75 m figure cleanly inside right margin)
    fig.location = (6.85, -0.4, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('01-low.png', (0.0, -20.0, 2.0), (0.35, 0.0, 0.40), res=(1100, 700), lens=44.0)

    # 2. 02-close.png: 1.6 m high, 4 m outside the bend, matching tyndall-1975-fig46b-upheaval.jpg!
    #    Camera at (3.6, -9.4, 1.60) (r = 10.07 m -> 4.0 m outside 6.0 m bend!) looking obliquely
    #    across all 5-6 hero slabs sweeping from upper-left (figure standing right beside slab 10!)
    #    to right edge, with stepped cracked low slabs in lower foreground and rough dirt behind lips!
    fig.location = (-5.75, -3.75, 0.0)
    fig.rotation_euler = (0.0, 0.0, math.radians(-50))
    shoot('02-close.png', (3.6, -9.4, 1.60), (-1.5, -4.6, 0.44), res=(1080, 760), lens=35.0)

    # 3. 03-rim.png: standing on the near lip, aimed across at the far buckled plates, spilled earth & figure!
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

    # 7. 07-close-notch.png: 1.6 m high, 3 m outside Notch 1 (~36 deg, bend ~6.1 m -> camera at r ~ 9.1 m)
    #    showing missing-plate dirt rim, flanking thick broken slab ends, spilled rubble group & visible 1.75 m figure!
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

    # 4. 04-heli.png: 45 degrees, 40 m
    fig.location = (7.5, -0.5, 0.0)
    fig.rotation_euler = (0.0, 0.0, math.radians(-35))
    d45 = 40.0 * math.cos(math.radians(45.0))
    shoot('04-heli.png', (d45 * 0.52, -d45 * 0.85, d45), (0.0, 0.0, 0.25), res=(1100, 740), lens=50.0)

    # 5. 05-top.png: overhead
    fig.location = (7.5, -0.5, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('05-top.png', (0.0, 0.0, 26.0), (0.0, 0.0, 0.0), res=(1020, 1020), ortho=19.2, up='Y')

    # 6. 06-section.png: cross-section through Y=0 with Z=0 ground datum (cap sliced concrete slabs!)
    for o in model_objs:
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
        # Cap closed concrete slabs on the Y=0 cut plane so they show solid light-grey concrete cross-sections!
        if o != earth_obj:
            cut_edges = [e for e in bm.edges if len(e.link_faces) == 1 and abs(e.verts[0].co.y) < 1e-3 and abs(e.verts[1].co.y) < 1e-3]
            if cut_edges:
                bmesh.ops.edgeloop_fill(bm, edges=cut_edges)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.transform(c.matrix_world.inverted())
        bm.to_mesh(c.data)
        bm.free()
        o.hide_render = True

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
        fill_obj.data.materials.append(make_flat_mat('sec_fill', (0.18, 0.15, 0.13), 0.98))
        stage.objects.link(fill_obj)

    datum_mesh = bpy.data.meshes.new('GroundDatum')
    datum_mesh.from_pydata(
        [(-8.8, -0.018, -0.014), (8.8, -0.018, -0.014), (8.8, -0.018, 0.014), (-8.8, -0.018, 0.014)],
        [], [(0, 1, 2, 3)],
    )
    datum_obj = bpy.data.objects.new('GroundDatum', datum_mesh)
    datum_obj.data.materials.append(make_flat_mat('datum_line', (0.85, 0.85, 0.85), 0.90))
    stage.objects.link(datum_obj)

    ground.hide_render = True
    fig.location = (7.4, 0.15, 0.0)
    fig.rotation_euler = (0.0, 0.0, 0.0)
    shoot('06-section.png', (0.0, -24.0, 0.50), (0.2, 0.0, 0.45), res=(1260, 440), ortho=17.4)

    ref_46b = a.dir / 'references' / 'tyndall-1975-fig46b-upheaval.jpg'
    ref_46c = a.dir / 'references' / 'tyndall-1975-fig46c-upheaval.jpg'
    compose_sheet(out, ref_46b, ref_46c)
    print(f'SHAPE RESULT PASS 8 pictures in {out}')


if __name__ == '__main__':
    main()

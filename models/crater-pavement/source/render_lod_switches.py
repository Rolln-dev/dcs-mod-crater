"""Render real-distance switches and validate overhead colour on Kobuleti pavement (Cycles CPU)."""
import math
from pathlib import Path
import subprocess
import sys
import time

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_lods as B
from build_lods import A, Look

R = B.dirt_script('render_lod_switches')
R.RIM_PROJ_R = 9.2
R.RIM_PROJ_Z = (0., 1.20)
CLOSE_RES = (630, 400)
TOP_RES = (252, 252)


def setup(a, approved=False):
    """Open a draw blend and reuse the calibrated approved-look runway and light."""
    bpy.ops.wm.open_mainfile(filepath=str(a.textured if approved else a.lods))
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    sc.cycles.device = 'CPU'
    sc.render.threads_mode, sc.render.threads = 'FIXED', 4
    sc.cycles.samples = 8
    sc.cycles.use_denoising = True
    sc.cycles.seed = 0
    sc.cycles.max_bounces = 3
    sc.cycles.transparent_max_bounces = 8
    sc.view_settings.view_transform = 'Standard'
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = 'PNG'
    sc.render.image_settings.color_mode = 'RGB'
    sc.render.image_settings.color_depth = '8'
    sc.render.film_transparent = False
    out = a.build / 'lods_ground.png'
    avg = tuple(map(float, out.with_suffix('.rgb').read_text().split()))
    stage = B.D.ensure_collection('RenderStage')
    ground = bpy.data.objects.new('DCSGround', B.mesh_from('Runway', [(-2000, -2000, 0), (2000, -2000, 0),
                                                                       (2000, 2000, 0), (-2000, 2000, 0)], [(0, 1, 2, 3)]))
    stage.objects.link(ground)
    ground.data.materials.append(Look.unrepeated_ground_material('dcs_runway', out, avg))
    w = sc.world = bpy.data.worlds.new('CaucasusSky')
    bg = next(n for n in w.node_tree.nodes if n.type == 'BACKGROUND')
    sun = bpy.data.objects.new('Sun', bpy.data.lights.new('Sun', 'SUN'))
    stage.objects.link(sun)
    Look.configure_june_noon_light(sun, bg, elev_deg=65., azim_deg=34.)
    cam = bpy.data.objects.new('LodCam', bpy.data.cameras.new('LodCam'))
    stage.objects.link(cam)
    sc.camera = cam
    cam.data.clip_end = 3000.
    # R.crater_crop projects using the actual render dimensions, so set them before each call.
    return sc, cam


def crop(sc, cam, dist, res):
    """Return the kept pixel box at the actual perspective camera distance."""
    loc, target = R.far_view(dist)
    sc.render.resolution_x, sc.render.resolution_y = res
    cam.data.type, cam.data.lens = 'PERSP', R.LENS_60
    R.aim(sc, cam, loc, target)
    return loc, target, R.crater_crop(sc, cam, res)


def render_group(a, out, group):
    """Render one independent batch without exceeding four threads."""
    sc, cam = setup(a)
    for i in ((0, 1) if group == 'main' else (2, 3)):
        name = B.NAMES[i]
        R.show_only(sc, [name])
        loc, target, box = crop(sc, cam, 20., CLOSE_RES)
        R.shoot(sc, cam, f'closeup-lod{i}.png', out, loc, target, res=CLOSE_RES, box=box)
        R.shoot(sc, cam, f'top-lod{i}.png', out, (0, 0, 26), (0, 0, 0), res=TOP_RES, ortho=19.2)
    for index in ((0, 2) if group == 'main' else (1,)):
        dist, before, after, file = R.SWITCHES[index]
        loc, target, box = crop(sc, cam, dist, R.RES)
        for side, name in (('before', before), ('after', after)):
            R.show_only(sc, [name])
            R.shoot(sc, cam, file.replace('.png', f'-{side}.png'), out, loc, target, box=box)
        R.compose_switch(out, file, f'LOD {index}', f'LOD {index+1}', box)
    if group == 'main':
        R.show_only(sc, [B.NAMES[0], 'COLLISION'])
        ghost, red = R.gray_translucent(), R.red_collision()
        for o in bpy.data.collections[B.NAMES[0]].objects:
            if o.name.startswith(B.SHEET):
                o.hide_render = True
            else:
                o.data.materials[0] = ghost
                o.visible_shadow = False
        for o in bpy.data.collections['COLLISION'].objects:
            o.data.materials.append(red)
            o.visible_shadow = False
        R.shoot(sc, cam, 'collision-top.png', out, (0, 0, 26), (0, 0, 0), res=(410, 410), ortho=17.4)
        loc = Vector((.52, -.85, 1.)).normalized() * 27.
        R.shoot(sc, cam, 'collision-45deg.png', out, loc, (0, 0, .2), res=(560, 400), lens=45.)
    else:
        sc, cam = setup(a, approved=True)
        loc, target, box = crop(sc, cam, 20., CLOSE_RES)
        R.shoot(sc, cam, 'closeup-approved-unjoined.png', out, loc, target, res=CLOSE_RES, box=box)


def measure(a, out):
    """Compare rendered sRGB pixel means (not texture samples) inside the 9 m disk."""
    code = '''
from pathlib import Path
from PIL import Image
import numpy as np
import sys
out = Path(sys.argv[1])
a = [np.asarray(Image.open(out / f'top-lod{i}.png').convert('RGB'), dtype=float) for i in range(4)]
n = a[0].shape[0]
x = (np.arange(n) + .5 - n / 2.) * (19.2 / n)
disk = x[:, None]**2 + x[None, :]**2 <= 9.**2
mean = np.array([im[disk].mean(axis=0) for im in a])
for i in range(4):
    print(f'COLOUR LOD{i} mean {mean[i].round(2)}; max channel delta {abs(mean[i]-mean[0]).max():.2f}/255')
joined = np.asarray(Image.open(out / 'closeup-lod0.png').convert('RGB'), dtype=float)
unjoined = np.asarray(Image.open(out / 'closeup-approved-unjoined.png').convert('RGB'), dtype=float)
print(f'JOINED vs approved image: mean absolute channel delta {abs(joined-unjoined).mean():.3f}/255')
sys.exit(int(abs(mean-mean[0]).max() > 6))
'''
    return subprocess.run(['python', '-B', '-c', code, str(out)], check=False).returncode


def main():
    """Split the kept pixels between two Blender processes and check the final pictures."""
    t = time.monotonic()
    a = A.load()
    out = a.reviews / 'lods'
    out.mkdir(exist_ok=True, parents=True)
    args = A.args()[1:]
    if args == ['worker']:
        render_group(a, out, 'worker')
        print('LOD-LOOK WORKER RESULT PASS', flush=True)
        return
    ground = a.build / 'lods_ground.png'
    src = a.dir.parent.parent / '.scratch/bomb-craters/research/11-pavement/work/pics/Kob_rwy_top.png'
    avg = Look.prepare_dcs_ground_crop(src, ground)
    ground.with_suffix('.rgb').write_text(' '.join(map(str, avg)))
    with (a.build / 'lods-look-worker.log').open('w', encoding='utf8') as log:
        worker = subprocess.Popen([bpy.app.binary_path, '-b', '-t', '4', '--factory-startup', '--python-exit-code', '1',
                                   '--python', str(Path(__file__).resolve()), '--', str(a.dir), 'worker'], stdout=log, stderr=log)
        try:
            render_group(a, out, 'main')
        finally:
            status = worker.wait()
    transcript = (a.build / 'lods-look-worker.log').read_text(errors='replace')
    for line in transcript.splitlines():
        if line.startswith('RENDER '):
            print(line)
    if status or 'LOD-LOOK WORKER RESULT PASS' not in transcript:
        raise SystemExit('LOD-LOOK RESULT FAIL: worker did not complete; see build/lods-look-worker.log')
    status = measure(a, out)
    print(f'LOD-LOOK RESULT {"FAIL: overhead colour" if status else "PASS"} ({time.monotonic()-t:.1f}s)')
    sys.exit(bool(status))


if __name__ == '__main__':
    main()

"""Paint of the wide thrown earth: a closed patch that breaks up into streaks and crumbs, from noise. numpy only.

Used by wide_earth.py. The colour is that of the paler crater at its toe, so rim and earth run into each other.
"""
import math

import numpy as np

EDGE_R = 10.2          # where the closed patch ends on average, metres from the centre
HARD_R = 15.1          # nothing beyond
LONG_SIDE = 0.17       # one side reaches this much further, the other as much less


def noise(rng, shape, cells):
    """Smooth random field, mean 0 and spread 1; <cells> = feature size in pixels per axis. Wraps around."""
    f = np.fft.rfft2(rng.standard_normal(shape).astype(np.float32))
    ky, kx = np.fft.fftfreq(shape[0])[:, None], np.fft.rfftfreq(shape[1])[None, :]
    f *= np.exp(-2.0 * (np.pi ** 2) * ((ky * cells[0] / 2.4) ** 2 + (kx * cells[1] / 2.4) ** 2))
    n = np.fft.irfft2(f, shape).astype(np.float32)
    return (n - n.mean()) / n.std()


def polar(field, theta, r, r0, r1):
    """Read a (angle, radius) field at each pixel, linear in between, wrapping in angle."""
    na, nr = field.shape
    u = np.mod(theta, math.tau) / math.tau * na
    v = np.clip((r - r0) / (r1 - r0), 0.0, 1.0) * (nr - 1.001)
    i, j = u.astype(np.int32), v.astype(np.int32)
    fu, fv = (u - i).astype(np.float32), (v - j).astype(np.float32)
    i, i2 = i % na, (i + 1) % na
    return ((field[i, j] * (1 - fu) + field[i2, j] * fu) * (1 - fv)
            + (field[i, j + 1] * (1 - fu) + field[i2, j + 1] * fu) * fv)


def step(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def paint_sheet(size, extent, toe_of, toe_rgb, seed):
    """RGBA uint8 (size, size); toe_of(theta) gives the crater's toe radius, toe_rgb its colour there."""
    rng = np.random.default_rng(seed)
    pxm = size / extent
    c = ((np.arange(size) + 0.5) / pxm - extent / 2.0).astype(np.float32)
    x, y = np.meshgrid(c, c)
    r, theta = np.hypot(x, y), np.arctan2(y, x)
    toe = toe_of(theta).astype(np.float32)

    def metres(cell):
        return noise(rng, (size, size), (cell * pxm, cell * pxm))
    big, mid, small, grain = metres(2.6), metres(0.8), metres(0.28), metres(0.07)

    # streaks: long outwards, narrow across, slightly bent
    bent = theta + 0.035 * metres(3.5) * step(6.0, 12.0, r)
    broad = polar(noise(rng, (2048, 256), (2048 / 26, 150)), bent, r, 5.0, 15.5)
    narrow = polar(noise(rng, (2048, 256), (2048 / 85, 95)), bent, r, 5.0, 15.5)
    fine = polar(noise(rng, (4096, 256), (4096 / 240, 60)), bent, r, 5.0, 15.5)
    streak = 0.62 * broad + 0.62 * narrow + 0.38 * fine

    side = 1.0 + LONG_SIDE * np.cos(theta - rng.uniform(0, math.tau))
    out = (r - toe) / (EDGE_R * side - toe)                       # 0 at the toe, 1 at the usual end of the closed patch
    loose = step(0.35, 1.1, out)
    cover = 1.12 - out + loose * (0.36 * streak + 0.13 * mid + 0.13 * small + 0.05 * grain)
    crumbs = small + 0.5 * grain + 0.35 * streak - (1.55 + 1.5 * np.maximum(out - 1.0, 0.0))   # single lumps further out
    solid = np.maximum(step(0.0, 0.16, cover), step(0.0, 0.35, crumbs) * step(0.6, 1.0, out))
    thin = 1.0 - 0.22 * step(0.8, 1.7, out)
    alpha = solid * thin * step(HARD_R, HARD_R - 0.5, r) * (r >= toe - 0.56)

    # lumpy earth: tops paler, hollows darker, no baked sun
    lumps = 0.45 * mid + 0.55 * small + 0.40 * grain + 0.28 * fine * step(0.05, 0.5, out)
    bright = np.clip(1.0 + 0.105 * lumps + 0.045 * big, 0.66, 1.30) * (1.0 + 0.06 * step(0.0, 0.8, out))
    red = np.clip(0.5 + 0.30 * big + 0.12 * mid, 0.0, 1.0)[..., None]   # some patches a little redder and darker
    tint = np.array([1.03, 1.02, 1.03]) * (1 - red) + np.array([0.99, 0.94, 0.88]) * red
    rgb = np.asarray(toe_rgb, np.float32) * bright[..., None] * tint
    return np.dstack([np.clip(rgb, 0, 235), np.clip(alpha, 0, 1) * 255.0]).round().astype(np.uint8)

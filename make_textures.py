"""
Procedurally generate tiling material textures with Pillow (already a dependency
of ursina, so no extra download). Run once:

    .venv\\Scripts\\python.exe make_textures.py

Writes 64x64 PNGs to ./textures/.
"""

import math
import os
import random

from PIL import Image

random.seed(123)
OUT = os.path.join(os.path.dirname(__file__), "textures")
os.makedirs(OUT, exist_ok=True)
S = 64


def smooth(octaves=4):
    """Tileable smooth noise in 0..1 (wrap-around box blur)."""
    g = [[random.random() for _ in range(S)] for _ in range(S)]
    for _ in range(octaves):
        ng = [[0.0] * S for _ in range(S)]
        for y in range(S):
            for x in range(S):
                s = 0.0
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        s += g[(y + dy) % S][(x + dx) % S]
                ng[y][x] = s / 9.0
        g = ng
    lo = min(min(r) for r in g)
    hi = max(max(r) for r in g)
    rng = (hi - lo) or 1.0
    return [[(v - lo) / rng for v in r] for r in g]


def lerp(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make(name, fn):
    img = Image.new("RGB", (S, S))
    px = img.load()
    fn(px)
    img.save(os.path.join(OUT, name))
    print("wrote", name)


def ground(px):
    n, grass = smooth(3), smooth(4)
    for y in range(S):
        for x in range(S):
            c = lerp((196, 176, 120), (224, 208, 162), n[y][x])
            if grass[y][x] > 0.74:                       # patches of grass
                c = lerp((74, 132, 56), (104, 168, 74), grass[y][x])
            px[x, y] = c


def sandstone(px):
    n = smooth(3)
    for y in range(S):
        for x in range(S):
            c = lerp((202, 176, 132), (228, 206, 166), n[y][x])
            if y % 16 == 0 or (x + (y // 16) * 8) % 32 == 0:   # mortar lines
                c = lerp(c, (150, 128, 92), 0.6)
            px[x, y] = c


def water(px):
    n = smooth(2)
    for y in range(S):
        for x in range(S):
            ripple = (math.sin(x / S * 2 * math.pi * 3)
                      + math.sin(y / S * 2 * math.pi * 2 + x * 0.25)) * 0.25
            v = 0.5 + ripple + (n[y][x] - 0.5) * 0.5
            px[x, y] = lerp((18, 64, 140), (96, 170, 226), v)


def waterfall(px):
    n = smooth(2)
    cols = [random.uniform(0.3, 0.9) for _ in range(S)]
    for y in range(S):
        for x in range(S):
            v = cols[x] * 0.6 + n[y][x] * 0.4
            px[x, y] = lerp((150, 192, 232), (236, 248, 255), v)


def lava(px):
    n = smooth(2)
    for y in range(S):
        for x in range(S):
            v = n[y][x]
            if v < 0.5:
                px[x, y] = lerp((36, 8, 4), (128, 28, 8), v * 2)
            else:
                px[x, y] = lerp((232, 92, 18), (255, 226, 120), (v - 0.5) * 2)


def rock(px):
    n = smooth(3)
    for y in range(S):
        for x in range(S):
            px[x, y] = lerp((78, 76, 82), (132, 130, 138), n[y][x])


def bark(px):
    n = smooth(3)
    for y in range(S):
        for x in range(S):
            c = lerp((74, 48, 26), (116, 80, 48), n[y][x])
            if x % 9 < 1:
                c = lerp(c, (50, 32, 18), 0.7)
            px[x, y] = c


def leaves(px):
    n = smooth(3)
    for y in range(S):
        for x in range(S):
            c = lerp((26, 92, 30), (72, 152, 58), n[y][x])
            if n[y][x] > 0.85:
                c = lerp(c, (140, 196, 90), 0.6)
            px[x, y] = c


if __name__ == "__main__":
    make("ground.png", ground)
    make("sandstone.png", sandstone)
    make("water.png", water)
    make("waterfall.png", waterfall)
    make("lava.png", lava)
    make("rock.png", rock)
    make("bark.png", bark)
    make("leaves.png", leaves)
    print("done")

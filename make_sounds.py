"""
Procedurally generate the game's sound effects as 16-bit mono WAV files.

Uses only the Python standard library (the `wave` module), so it needs no
downloads and no third-party audio assets. Run once:

    .venv\\Scripts\\python.exe make_sounds.py

Files are written to ./sounds/.
"""

import math
import os
import random
import struct
import wave

SR = 22050  # sample rate
OUT = os.path.join(os.path.dirname(__file__), "sounds")
os.makedirs(OUT, exist_ok=True)


def save(name, samples):
    path = os.path.join(OUT, name)
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        data = bytearray()
        for s in samples:
            s = max(-1.0, min(1.0, s))
            data += struct.pack("<h", int(s * 32767))
        w.writeframes(bytes(data))
    print("wrote", path)


def env(i, n, attack=0.01):
    """Simple attack/decay envelope, 0..1."""
    t = i / n
    a = min(1.0, t / attack) if attack > 0 else 1.0
    return a * (1.0 - t) ** 1.5


def gunshot():
    n = int(SR * 0.28)
    out = []
    for i in range(n):
        e = env(i, n, 0.002)
        noise = random.uniform(-1, 1)
        thump = math.sin(2 * math.pi * 80 * i / SR) * 0.6
        out.append((noise * 0.9 + thump) * e)
    return out


def knife_swish():
    n = int(SR * 0.18)
    out = []
    for i in range(n):
        e = env(i, n, 0.02)
        # rising filtered noise -> a "swoosh"
        f = 600 + 3000 * (i / n)
        tone = math.sin(2 * math.pi * f * i / SR)
        noise = random.uniform(-1, 1) * 0.5
        out.append((tone * 0.4 + noise) * e * 0.8)
    return out


def player_hurt():
    n = int(SR * 0.30)
    out = []
    for i in range(n):
        e = env(i, n, 0.005)
        f = 360 - 200 * (i / n)  # descending groan
        out.append(math.sin(2 * math.pi * f * i / SR) * e)
    return out


def sheep_baa():
    n = int(SR * 0.45)
    out = []
    for i in range(n):
        e = env(i, n, 0.03)
        vib = 1 + 0.06 * math.sin(2 * math.pi * 14 * i / SR)  # bleat wobble
        f = 300 * vib * (1 - 0.25 * (i / n))
        s = math.sin(2 * math.pi * f * i / SR)
        s += 0.3 * math.sin(2 * math.pi * f * 2 * i / SR)  # harmonic
        out.append(s * e * 0.8)
    return out


def hunter_growl():
    n = int(SR * 0.35)
    out = []
    for i in range(n):
        e = env(i, n, 0.01)
        f = 110 - 30 * (i / n)
        saw = (2 * ((f * i / SR) % 1.0) - 1)  # buzzy sawtooth
        out.append(saw * e * 0.9)
    return out


def weapon_switch():
    n = int(SR * 0.08)
    out = []
    for i in range(n):
        e = env(i, n, 0.001)
        click = math.sin(2 * math.pi * 1200 * i / SR)
        out.append(click * e * 0.6)
    return out


def bow_twang():
    n = int(SR * 0.22)
    out = []
    for i in range(n):
        e = env(i, n, 0.004)
        f = 420 - 180 * (i / n)            # descending pluck
        s = math.sin(2 * math.pi * f * i / SR)
        s += 0.3 * math.sin(2 * math.pi * f * 3 * i / SR)
        out.append(s * e * 0.8)
    return out


def explosion():
    n = int(SR * 0.6)
    out = []
    for i in range(n):
        e = env(i, n, 0.002)
        boom = math.sin(2 * math.pi * 55 * i / SR) * 0.7
        noise = random.uniform(-1, 1)
        out.append((noise * 0.8 + boom) * e)
    return out


if __name__ == "__main__":
    save("gunshot.wav", gunshot())
    save("knife.wav", knife_swish())
    save("hurt.wav", player_hurt())
    save("sheep.wav", sheep_baa())
    save("hunter.wav", hunter_growl())
    save("switch.wav", weapon_switch())
    save("bow.wav", bow_twang())
    save("explosion.wav", explosion())
    print("done")

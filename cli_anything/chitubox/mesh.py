"""Exact model transforms on STL files (scale / rotate / move / drop-to-bed) before import.

CHITUBOX's transform panel is not reachable through UI Automation, so instead of
typing numbers into it we write a transformed copy of the STL and open that.
Pure Python (binary + ASCII STL), no numpy needed.
"""
from __future__ import annotations

import math
import struct
from pathlib import Path


def read_stl(path) -> list[tuple]:
    data = Path(path).read_bytes()
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if 84 + n * 50 == len(data):
            tris = []
            for i in range(n):
                v = struct.unpack_from("<12f", data, 84 + i * 50)
                tris.append((v[3:6], v[6:9], v[9:12]))
            return tris
    # ASCII
    tris, cur = [], []
    for line in data.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if parts and parts[0] == "vertex":
            cur.append(tuple(float(x) for x in parts[1:4]))
            if len(cur) == 3:
                tris.append(tuple(cur))
                cur = []
    if not tris:
        raise ValueError(f"{path}: not a readable STL")
    return tris


def write_stl(path, tris):
    with open(path, "wb") as f:
        f.write(b"chitubox-cli transformed".ljust(80, b"\0"))
        f.write(struct.pack("<I", len(tris)))
        for a, b, c in tris:
            ux, uy, uz = (b[i] - a[i] for i in range(3))
            vx, vy, vz = (c[i] - a[i] for i in range(3))
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            f.write(struct.pack("<12fH", nx / ln, ny / ln, nz / ln, *a, *b, *c, 0))


def bounds(tris):
    xs = [v[0] for t in tris for v in t]
    ys = [v[1] for t in tris for v in t]
    zs = [v[2] for t in tris for v in t]
    return [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]


def _rot(axis, deg):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    if axis == "x":
        return lambda x, y, z: (x, c * y - s * z, s * y + c * z)
    if axis == "y":
        return lambda x, y, z: (c * x + s * z, y, -s * x + c * z)
    return lambda x, y, z: (c * x - s * y, s * x + c * y, z)


def transform(tris, scale=(1, 1, 1), rotate=(0, 0, 0), move=(0, 0, 0), center=True, drop=True):
    """Scale about the centre, rotate X then Y then Z (degrees), centre on XY origin,
    drop to Z=0, then move."""
    lo, hi = bounds(tris)
    cx, cy, cz = ((lo[i] + hi[i]) / 2 for i in range(3))
    fns = [_rot(ax, d) for ax, d in zip("xyz", rotate) if d]

    def f(v):
        x, y, z = ((v[0] - cx) * scale[0], (v[1] - cy) * scale[1], (v[2] - cz) * scale[2])
        for fn in fns:
            x, y, z = fn(x, y, z)
        return (x, y, z)

    out = [tuple(f(v) for v in t) for t in tris]
    if any(s < 0 for s in scale) and (sum(1 for s in scale if s < 0) % 2):  # mirrored: fix winding
        out = [(a, c, b) for a, b, c in out]
    lo, hi = bounds(out)
    dx = -(lo[0] + hi[0]) / 2 if center else cx - (lo[0] + hi[0]) / 2
    dy = -(lo[1] + hi[1]) / 2 if center else cy - (lo[1] + hi[1]) / 2
    dz = -lo[2] if drop else cz - (lo[2] + hi[2]) / 2
    return [tuple((v[0] + dx + move[0], v[1] + dy + move[1], v[2] + dz + move[2]) for v in t) for t in out]


def info(tris) -> dict:
    lo, hi = bounds(tris)
    vol = 0.0
    for a, b, c in tris:
        vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
    return dict(triangles=len(tris), size_mm=[round(hi[i] - lo[i], 3) for i in range(3)],
                min=[round(x, 3) for x in lo], max=[round(x, 3) for x in hi], volume_ml=round(abs(vol) / 1000, 3))

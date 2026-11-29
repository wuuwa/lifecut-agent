#!/usr/bin/env python3
"""Convert D2 Pro's normalized triangle OBJ to indexed glTF and a front-view fallback."""

import json
import math
from pathlib import Path
import struct
import zlib

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "frontend/proto/shared/human-body.obj"
OUTPUT = ROOT / "frontend/public/models"


def read_mesh():
    vertices, faces = [], []
    for line in SOURCE.read_text().splitlines():
        kind, *fields = line.split()
        if kind == "v":
            vertices.append(tuple(map(float, fields)))
        elif kind == "f":
            face = [int(value.split("/")[0]) - 1 for value in fields]
            faces.extend((face[0], face[i], face[i + 1]) for i in range(1, len(face) - 1))
    return vertices, faces


def normals_for(vertices, faces):
    normals = [[0.0, 0.0, 0.0] for _ in vertices]
    for i, j, k in faces:
        a, b, c = vertices[i], vertices[j], vertices[k]
        u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
        normal = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        for index in (i, j, k):
            for axis, value in enumerate(normal):
                normals[index][axis] += value
    return [tuple(x / size for x in normal) if (size := math.hypot(*normal)) else (0, 0, 1) for normal in normals]


def write_glb(vertices, normals, faces):
    positions = b"".join(struct.pack("<3f", *p) for p in vertices)
    directions = b"".join(struct.pack("<3f", *n) for n in normals)
    indices = b"".join(struct.pack("<3H", *f) for f in faces)
    binary = positions + directions + indices
    bounds = list(zip(*vertices))
    layout = {
        "asset": {"version": "2.0", "generator": "LifeCut D2 Pro OBJ converter"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "MakeHuman D2 Pro"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(positions), "target": 34962},
            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(directions), "target": 34962},
            {"buffer": 0, "byteOffset": len(positions) + len(directions), "byteLength": len(indices), "target": 34963},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(vertices), "type": "VEC3",
             "min": [min(c) for c in bounds], "max": [max(c) for c in bounds]},
            {"bufferView": 1, "componentType": 5126, "count": len(vertices), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5123, "count": 3 * len(faces), "type": "SCALAR"},
        ],
    }
    meta = json.dumps(layout, separators=(",", ":")).encode()
    meta += b" " * (-len(meta) % 4)
    binary += b"\0" * (-len(binary) % 4)
    chunks = struct.pack("<I4s", len(meta), b"JSON") + meta + struct.pack("<I4s", len(binary), b"BIN\0") + binary
    (OUTPUT / "makehuman-d2.glb").write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks)


def write_fallback(vertices, normals, faces):
    width, height, scale = 444, 670, 184
    points = [(width / 2 + x * scale, height / 2 - y * scale, z) for x, y, z in vertices]
    depth = [-math.inf] * (width * height)
    pixels = bytearray(width * height * 4)
    palette = [(35, 19, 79), (98, 22, 118), (200, 40, 56), (248, 118, 34), (255, 220, 126)]
    for ia, ib, ic in faces:
        a, b, c = points[ia], points[ib], points[ic]
        denom = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(denom) < 1e-8:
            continue
        for y in range(max(0, math.floor(min(a[1], b[1], c[1]))), min(height, math.ceil(max(a[1], b[1], c[1])))):
            py = y + 0.5
            for x in range(max(0, math.floor(min(a[0], b[0], c[0]))), min(width, math.ceil(max(a[0], b[0], c[0])))):
                px = x + 0.5
                u = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / denom
                v = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / denom
                w = 1 - u - v
                if min(u, v, w) < 0:
                    continue
                z, idx = a[2] * u + b[2] * v + c[2] * w, y * width + x
                if z <= depth[idx]:
                    continue
                depth[idx] = z
                mx, my = (px - width / 2) / scale, (height / 2 - py) / scale
                heat = .13 + .7 * math.exp(-(2.2 * mx) ** 2 - ((my - .56) * 1.25) ** 2)
                heat += .36 * math.exp(-(3.8 * mx) ** 2 - ((my - 1.39) * 2.8) ** 2)
                mix = min(3.99, heat * 4)
                left, delta = int(mix), mix % 1
                nz = max(0, normals[ia][2] * u + normals[ib][2] * v + normals[ic][2] * w)
                shade = .64 + .36 * nz
                edge = (1 - nz) ** 3
                tint = [int(min(255, shade * (a * (1 - delta) + b * delta) + edge * rim))
                        for a, b, rim in zip(palette[left], palette[left + 1], (102, 38, 20))]
                pixels[idx * 4:idx * 4 + 4] = bytes([*tint, 255])

    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    rows = b"".join(b"\0" + pixels[i:i + width * 4] for i in range(0, len(pixels), width * 4))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0))
    (OUTPUT / "makehuman-d2-front.png").write_bytes(png + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    OUTPUT.mkdir(parents=True, exist_ok=True)
    vertices, faces = read_mesh()
    normals = normals_for(vertices, faces)
    write_glb(vertices, normals, faces)
    write_fallback(vertices, normals, faces)
    print(f"{len(vertices)} vertices, {len(faces)} triangles, { (OUTPUT / 'makehuman-d2.glb').stat().st_size } bytes GLB")

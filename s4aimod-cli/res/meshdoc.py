"""Neutral mesh (JSON): what the codecs, the CLI and the Blender scripts exchange.

See «Neutral mesh» in `.claude/docs/knowledge/knowledge-meshes.md`.
"""

import math

from ..core.errors import S4Error

FORMAT, VERSION = "s4aimod-mesh", 1


def new(kind, key, groups, lod=None, state=None):
    return {"format": FORMAT, "version": VERSION, "kind": kind, "key": key, "lod": lod, "state": state,
            "groups": groups}


def _numbers(values, size, what):
    if (not isinstance(values, list) or len(values) != size
            or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in values)):
        raise S4Error("BAD_VALUE", f"malla: {what} no válido", expected=size)


def _is_index(x, limit):
    return isinstance(x, int) and not isinstance(x, bool) and 0 <= x < limit


def validate_group(g):
    if not isinstance(g, dict) or not _is_index(g.get("index"), 1 << 16):
        raise S4Error("BAD_VALUE", "malla: grupo sin `index`")
    name = f"grupo {g['index']}"
    positions = g.get("positions")
    if not isinstance(positions, list) or len(positions) % 3:
        raise S4Error("BAD_VALUE", f"malla: {name}: posiciones no válidas")
    n = len(positions) // 3
    _numbers(positions, 3 * n, f"{name}: posiciones")
    if g.get("normals") is not None:
        _numbers(g["normals"], 3 * n, f"{name}: normales")
    for field, width in (("uvs", 2), ("colors", 4)):
        if not isinstance(g.get(field), list):
            raise S4Error("BAD_VALUE", f"malla: {name}: falta `{field}`")
        for i, layer in enumerate(g[field]):
            _numbers(layer, width * n, f"{name}: {field}[{i}]")
    bones, weights = g.get("bones"), g.get("weights")
    if not isinstance(bones, list) or not all(isinstance(b, str) for b in bones):
        raise S4Error("BAD_VALUE", f"malla: {name}: huesos no válidos")
    if weights is not None:
        if not isinstance(weights, list) or len(weights) != n:
            raise S4Error("BAD_VALUE", f"malla: {name}: pesos no válidos", expected=n)
        for w in weights:
            if (not isinstance(w, list)
                    or not all(isinstance(p, list) and len(p) == 2 and _is_index(p[0], len(bones)) for p in w)):
                raise S4Error("BAD_VALUE", f"malla: {name}: peso con un hueso que no existe")
            _numbers([p[1] for p in w], len(w), f"{name}: pesos")
    tris = g.get("triangles")
    if not isinstance(tris, list) or len(tris) % 3 or not all(_is_index(i, n) for i in tris):
        raise S4Error("BAD_VALUE", f"malla: {name}: triángulos no válidos")


def validate(doc):
    """Checks a neutral mesh coming from outside and returns it."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("groups"), list):
        raise S4Error("BAD_VALUE", "no es una malla de s4aimod-cli")
    if doc.get("version") != VERSION:
        raise S4Error("UNSUPPORTED", "versión de malla no compatible", version=doc.get("version"))
    for g in doc["groups"]:
        validate_group(g)
    seen = [g["index"] for g in doc["groups"]]
    if len(set(seen)) != len(seen):
        raise S4Error("BAD_VALUE", "malla: dos grupos con el mismo `index`", index=seen)
    return doc


def bounds(positions):
    """(min x, y, z, max x, y, z); zeros if there are no vertices."""
    if not positions:
        return (0.0,) * 6
    axes = [positions[i::3] for i in range(3)]
    return tuple(map(min, axes)) + tuple(map(max, axes))


def _corner(g, v):
    w = {}
    for b, x in (g["weights"][v] if g.get("weights") else ()):
        if x > 0:
            w[g["bones"][b].lower()] = w.get(g["bones"][b].lower(), 0) + x
    return w


def same_geometry(a, b, pos=1e-4, uv=1e-4, normal=4e-3, other=1.9e-3):
    """Do two groups say the same, triangle by triangle? How the vertices are numbered does not matter.

    Colors, weights and normals are stored in bytes: the tolerances do not reach half a step.
    If the triangle order changes it gives False: it only costs re-encoding a group that did not need it.
    """
    if len(a["triangles"]) != len(b["triangles"]) or len(a["uvs"]) != len(b["uvs"]) \
            or len(a["colors"]) != len(b["colors"]):
        return False

    def near(x, y, i, j, width, tol):
        return all(abs(x[width * i + k] - y[width * j + k]) <= tol for k in range(width))

    done = set()
    for i, j in zip(a["triangles"], b["triangles"]):
        if (i, j) in done:
            continue
        done.add((i, j))
        if not near(a["positions"], b["positions"], i, j, 3, pos):
            return False
        if a.get("normals") and b.get("normals") and not near(a["normals"], b["normals"], i, j, 3, normal):
            return False
        if not all(near(x, y, i, j, 2, uv) for x, y in zip(a["uvs"], b["uvs"])):
            return False
        if not all(near(x, y, i, j, 4, other) for x, y in zip(a["colors"], b["colors"])):
            return False
        wa, wb = _corner(a, i), _corner(b, j)
        if any(abs(wa.get(k, 0) - wb.get(k, 0)) > other for k in set(wa) | set(wb)):
            return False
    return True


def tangents(g):
    """Per-vertex tangent (x, y, z, sign) from the first UV layer; flat list of 4n."""
    n, p, t = len(g["positions"]) // 3, g["positions"], g["triangles"]
    uv, normals = g["uvs"][0] if g["uvs"] else None, g.get("normals")
    tan, bit = [0.0] * (3 * n), [0.0] * (3 * n)
    for i in range(0, len(t) if uv else 0, 3):
        a, b, c = t[i:i + 3]
        e1 = [p[3 * b + k] - p[3 * a + k] for k in range(3)]
        e2 = [p[3 * c + k] - p[3 * a + k] for k in range(3)]
        u1, v1 = uv[2 * b] - uv[2 * a], uv[2 * b + 1] - uv[2 * a + 1]
        u2, v2 = uv[2 * c] - uv[2 * a], uv[2 * c + 1] - uv[2 * a + 1]
        det = u1 * v2 - u2 * v1
        if abs(det) < 1e-12:
            continue
        for k in range(3):
            dt, db = (e1[k] * v2 - e2[k] * v1) / det, (e2[k] * u1 - e1[k] * u2) / det
            for x in (a, b, c):
                tan[3 * x + k] += dt
                bit[3 * x + k] += db
    out = []
    for i in range(n):
        N = normals[3 * i:3 * i + 3] if normals else [0.0, 1.0, 0.0]
        T = tan[3 * i:3 * i + 3]
        d = sum(x * y for x, y in zip(N, T))
        T = [x - y * d for x, y in zip(T, N)]
        size = math.sqrt(sum(x * x for x in T))
        if size < 1e-9:  # without usable UV: any perpendicular to the normal
            T = [N[1], -N[0], 0.0] if abs(N[2]) < 0.9 else [0.0, N[2], -N[1]]
            size = math.sqrt(sum(x * x for x in T)) or 1.0
        T = [x / size for x in T]
        cross = [N[1] * T[2] - N[2] * T[1], N[2] * T[0] - N[0] * T[2], N[0] * T[1] - N[1] * T[0]]
        out += T + [-1.0 if sum(x * y for x, y in zip(cross, bit[3 * i:3 * i + 3])) < 0 else 1.0]
    return out

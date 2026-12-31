"""Preview of a sim, without opening the game: meshes, sculpts, sliders, skin, hair and clothing → PNG image.

The formats and the order in which they are applied are in `.claude/skills/s4modder/sims.md`.
"""

import collections
import itertools
import math
import struct
import zlib

from ..core.binary import Reader
from ..core.dbpf import Key
from ..core.errors import S4Error
from ..core.hashing import fnv64
from ..core.types import CASP, DST, LRLE, RLE2
from ..res import casp, geom
from ..res.rcol import Rcol
from . import dmap, paint
from .sim import AGES, GENDERS

RIG, BOND, BGEO, SCULPT, MODIFIER, GEOM = 0x8EAF13DE, 0x0355E0A6, 0x067CAA11, 0x9D1AB874, 0xC5F6763E, 0x015A1849
TONE, PELT, REGIONS, DDS = 0x0354796A, 0x26AF8338, 0xAC16FBEC, 0xB6C8B6A0
HEAD, EARS = 3, 60                                  # body_type; ears are only a separate part on animals
VIEWS = {"head": {"front": 0, "three_quarter": 40, "profile": 90},
         "body": {"front": 0, "three_quarter": 40, "profile": 90, "back": 180}}
# What is drawn with its own mesh and what is painted on the skin; some parts do both.
WORN = {casp.BODY_TYPES.index(n) for n in ("Hat", "Hair", "Earrings", "Glasses", "LipRingLeft", "LipRingRight",
        "NoseRingLeft", "NoseRingRight", "BrowRingLeft", "BrowRingRight", "FacialHair", "Eyelashes", "HairMane",
        "HairForelock", "Horn", "HeadDeco")}
PAINTED = {i for i, n in enumerate(casp.BODY_TYPES) if n.startswith(("SkinDetail", "Occult")) or n in (
           "Hair", "Head", "FacialHair", "Lipstick", "Eyeshadow", "Eyeliner", "Blush", "Facepaint", "Eyebrows",
           "Eyecolor", "Eyelashes", "SkinOverlay", "Ears", "EyecolorSecondary", "Acne", "ScarFace", "BirthmarkFace",
           "MoleFace", "BirthmarkOccult", "TattooHead")}
_MODES = {2: "multiply", 3: "overlay"}              # composition_method; the rest are simply blended
_WHOLE_FACE = 3                                     # sculpt region whose relief covers the whole head
BACKGROUND = 40
MAPS = ("normal", "specular", "roughness", "emission")
_SHADES = (0.125, 0.625, 0.875, 0.375)              # minimum opacity of each of the 4 samples of a pixel
_AMBIENT, _DIRECT = 0.6, 0.5
_LIGHT = (-0.35, 0.45, 0.82)
_YOUNG = {"child": "cu", "toddler": "pu", "infant": "iu", "baby": "bu"}
# Maps of the slim build whose name is not known.
_LEAN = {"ad": 0xE82BAF37D3AA43DD, "ac": 0x934DA30434709AEC, "al": 0xA1B87E0E58289885,
         "ax": 0x48D617C237154469}
_ANIMALS = {"dog": ("ad", "cd"), "cat": ("ac", "cc"), "small_dog": ("al", "cd"), "fox": ("ax", "ax"), "horse": ("ah", "ch")}
_IDENTITY = (0.0, 0.0, 0.0, 1.0)

Bone = collections.namedtuple("Bone", "name parent position rotation scale label", defaults=("",))
# bone of the already deformed skeleton; `matrix` is its world matrix (may carry scale)
Joint = collections.namedtuple("Joint", "name label parent matrix")
Blend = collections.namedtuple("Blend", "shape pose map region relief")
# keys of BGEO, BOND and DMAP (or None) and, in sculpts, the region and the relief texture (or 0)
Surface = collections.namedtuple("Surface", "mesh positions normals paint clear name image maps", defaults=("", None, None))
# `paint`: (u, v) → (r, g, b, a); `clear`: whether transparency must be checked; `name`: part type; `image`: the
# `paint.Skin` or `paint.Texture` `paint` comes from (None if a flat color); `maps`: {MAPS: image} of those it has,
# and None if they have not been requested
Figure = collections.namedtuple("Figure", "surfaces notes joints")


# ---------------------------------------------------------------- formats

def rig_name(age, species):
    if species in _ANIMALS:
        return _ANIMALS[species][age == "child"] + "Rig"
    return _YOUNG.get(age, "au") + "Rig"


def build_maps(age, gender, species):
    """Instances of the maps of each build, in the order of `physique`. The game does not have them all."""
    prefix = rig_name(age, species)[:2]
    if prefix == "au":
        prefix = ("e" if age == "elder" else "y") + gender[0]
    out = [fnv64(f"{prefix}body_{name}_Shape") for name in dmap.BUILDS]
    if prefix in _LEAN:
        out[dmap.BUILDS.index("Lean")] = _LEAN[prefix]
    return out


def rig(data):
    """[Bone]; `name` is the hash of the name, `label` the name and `parent`, the position of the parent (-1 at the root)."""
    r = Reader(data, what="esqueleto")
    major, minor, count = r.unpack("3I")
    if (major, minor) != (3, 1):
        raise S4Error("UNSUPPORTED", "versión de esqueleto no soportada", version=[major, minor])
    out = []
    for i in range(count):
        v = r.unpack("10f")
        label = r.take(r.u32()).decode("utf-8", "replace")
        _, parent, name, _ = r.unpack("iiII")
        if not -1 <= parent < i:
            raise S4Error("BAD_FORMAT", "esqueleto: hueso antes que su padre", bone=i)
        out.append(Bone(name, parent, v[:3], v[3:7], v[7:], label))
    return out


def _chunk(data, what):
    c = Rcol.parse(data)
    if len(c.chunks) != 1:
        raise S4Error("BAD_FORMAT", f"{what}: se esperaba un solo bloque")
    return c, Reader(c.chunks[0], what=what)


def bond(data):
    """{bone: (displacement, scale, rotation)} with weight 1. Everything is increments: scale starts from 1, and the
    rotation has had the identity subtracted."""
    r = _chunk(data, "BOND")[1]
    version, count = r.unpack("2I")
    if version != 1:
        raise S4Error("UNSUPPORTED", "versión de BOND no soportada", version=version)
    out = {}
    for _ in range(count):
        name, *v = r.unpack("I10f")
        q = _IDENTITY
        if any(v[6:9]):
            q = (v[6], v[7], v[8], 1 + v[9])
            size = math.sqrt(sum(x * x for x in q))
            q = tuple(x / size for x in q)
        out[name] = (tuple(v[:3]), tuple(v[3:6]), q)
    return out


def bgeo(data):
    """{vertex ID: displacement in meters}, of all levels of detail."""
    r = _chunk(data, "BGEO")[1]
    tag, version, n_lods, n_entries, n_vectors = r.unpack("4s4I")
    if tag != b"BGEO" or version != 0x600:
        raise S4Error("UNSUPPORTED", "BGEO no soportado", version=version)
    lods = [r.unpack("3I") for _ in range(n_lods)]
    entries = struct.unpack(f"<{n_entries}h", r.take(2 * n_entries))
    vectors = r.take(6 * n_vectors)
    if sum(n for _, n, _ in lods) != n_entries or sum(n for _, _, n in lods) != n_vectors:
        raise S4Error("BAD_FORMAT", "BGEO: los niveles no suman las entradas o los vectores")
    # the skip accumulates from one level to the next, but the index is relative to the vectors of its level
    places = zip(itertools.accumulate(e >> 2 for e in entries), entries)
    out, first = {}, 0
    for base, n, count in lods:
        for vertex, (at, e) in enumerate(itertools.islice(places, n), base):
            if e & 1:
                if not 0 <= at < count:
                    raise S4Error("BAD_FORMAT", "BGEO: vector fuera de su nivel", vertex=vertex)
                x, y, z = struct.unpack_from("<3H", vectors, 6 * (first + at))
                out[vertex] = (x - 0x8000) / 8000, (y - 0x8000) / 8000, (z - 0x8000) / 8000
        first += count
    return out


def blend(data, sculpt=False):
    """What a `sim_modifier` or, with `sculpt`, a sculpt moves."""
    c, r = _chunk(data, "esculpido" if sculpt else "sim_modifier")
    version = r.u32()
    if version != (176 if sculpt else 144):
        raise S4Error("UNSUPPORTED", f"{r.what} de versión no soportada", version=version)

    def key():
        instance, type_, group = r.unpack("QII")
        return Key(type_, group, instance) if instance else None
    _, region, _ = r.unpack("3I")                   # ages and sexes, region and subregion
    relief = 0
    shape = c.resolve(r.u32())
    if sculpt:
        relief = r.unpack("QII")[0]
        r.take(2 * 16 + 1)                          # shine and normals
        maps, pose = [key(), key()], key()      # the second map is a normal map
    else:
        pose, maps = key(), [key(), key()]
    return Blend(shape if isinstance(shape, Key) else None, pose, maps[0], region, relief)


def regions(data):
    """[(region, layer, {meshes})] of a region map: which part of the body each mesh of a part covers."""
    r = _chunk(data, "mapa de regiones")[1]
    version, count = r.unpack("2I")
    if version != 1:
        raise S4Error("UNSUPPORTED", "versión de mapa de regiones no soportada", version=version)
    out = []
    for _ in range(count):
        region, layer, _, n = r.unpack("IfBI")
        out.append((region, layer, {Key(t, g, i) for i, t, g in (r.unpack("QII") for _ in range(n))}))
    return out


def visible(parts):
    """Meshes that are seen. `parts`: [({key: mesh}, regions or None)]; in each region the highest layer wins."""
    out, rows = [], []
    for order, (meshes, table) in enumerate(parts):
        for key, mesh in meshes.items():
            mine = [(region, layer) for region, layer, keys in table or () if key in keys]
            zones = {region for region, _ in mine if region}
            if zones:
                rows.append((-max(layer for _, layer in mine), order, len(rows), zones, mesh))
            else:
                out.append((order, mesh))
    taken = {}
    for _, order, _, zones, mesh in sorted(rows, key=lambda row: row[:3]):
        if all(taken.get(z, order) == order for z in zones):        # the meshes of the same part do not hide each other
            taken.update(dict.fromkeys(zones, order))
            out.append((order, mesh))
    return out


# ---------------------------------------------------------------- deformation
# The matrices are 3×4: three rows of four.

def _matrix(t, q, s):
    x, y, z, w = q
    return ((1 - 2 * (y * y + z * z)) * s[0], 2 * (x * y - z * w) * s[1], 2 * (x * z + y * w) * s[2], t[0],
            2 * (x * y + z * w) * s[0], (1 - 2 * (x * x + z * z)) * s[1], 2 * (y * z - x * w) * s[2], t[1],
            2 * (x * z - y * w) * s[0], 2 * (y * z + x * w) * s[1], (1 - 2 * (x * x + y * y)) * s[2], t[2])


def _mul(a, b):
    return tuple(a[r] * b[c] + a[r + 1] * b[4 + c] + a[r + 2] * b[8 + c] + (a[r + 3] if c == 3 else 0.0)
                 for r in (0, 4, 8) for c in range(4))


def _inverse(m):
    a, b, c, x, d, e, f, y, g, h, i, z = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-12:
        raise S4Error("BAD_FORMAT", "esqueleto con un hueso de tamaño cero")
    n = [v / det for v in (e * i - f * h, c * h - b * i, b * f - c * e, f * g - d * i, a * i - c * g, c * d - a * f,
                           d * h - e * g, b * g - a * h, a * e - b * d)]
    return tuple(v for r in (0, 3, 6)
                 for v in (n[r], n[r + 1], n[r + 2], -(n[r] * x + n[r + 1] * y + n[r + 2] * z)))


def _turn(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def _part(q, weight):
    """The rotation `q` multiplied by a weight."""
    size = math.sqrt(q[0] ** 2 + q[1] ** 2 + q[2] ** 2)
    if not size:
        return _IDENTITY
    half = math.atan2(size, q[3]) * weight
    k = math.sin(half) / size
    return q[0] * k, q[1] * k, q[2] * k, math.cos(half)


def _skin(bones, poses):
    """({bone: matrix that takes a vertex from the rest pose to the changed one, only of those that move},
    [Joint] of all, with the changed pose)."""
    moved = {}
    for weight, pose in poses:
        for name, (t, s, q) in pose.items():
            t0, s0, q0 = moved.get(name, ((0.0,) * 3, (1.0,) * 3, _IDENTITY))
            moved[name] = (tuple(a + weight * b for a, b in zip(t0, t)),
                           tuple(a * (1 + weight * b) for a, b in zip(s0, s)), _turn(q0, _part(q, weight)))
    out, world, joints = {}, [], []
    for b in bones:
        old = new = _matrix(b.position, b.rotation, b.scale)
        if b.name in moved:
            t, s, q = moved[b.name]
            new = _matrix([x + y for x, y in zip(b.position, t)], _turn(b.rotation, q),
                          [x * y for x, y in zip(b.scale, s)])
        changed = b.name in moved
        if b.parent >= 0:
            old_parent, new_parent, parent_changed = world[b.parent]
            old, new = _mul(old_parent, old), _mul(new_parent, new)     # children also inherit the scale
            changed = changed or parent_changed
        world.append((old, new, changed))
        joints.append(Joint(b.name, b.label, b.parent, new))
        if changed:
            out[b.name] = _mul(new, _inverse(old))
    return out, joints


class Mesh:
    """A mesh: positions, triangles and which vertices are the same point (texture seams)."""

    def __init__(self, data):
        g = geom._Geom(data)
        flat = g.flat(g.rows, geom.POSITION, 0, 3)
        self.positions = [tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)]
        t = g.triangles
        self.triangles = [tuple(t[i:i + 3]) for i in range(0, len(t), 3)]
        uv = g.flat(g.rows, geom.UV, 0, 2) if geom.UV in g.fields else [0.0] * (2 * len(g.rows))
        self.uv = list(zip(uv[::2], uv[1::2]))
        # Deformation maps are looked up with the second UV layer; the color says how much the vertex follows the skirt.
        flat = g.flat(g.rows, geom.UV, 1, 2) if len(g.fields.get(geom.UV, ())) > 1 else ()
        self.places = list(zip(flat[::2], flat[1::2])) or None
        color = g.fields.get(geom.COLOR)
        self.skirt = [min(1.0, (row[color[0]] & 255) / 63) for row in g.rows] if color else [0.0] * len(g.rows)
        ids = g.fields.get(geom.VERTEX_ID)
        self.ids = [row[ids[0]] for row in g.rows] if ids else [None] * len(g.rows)
        names = [int(b, 16) for b in g.bones]
        self.weights = ([[(names[b], w / 255) for b, w in g.weights(row).items()] for row in g.rows]
                        if geom.WEIGHTS in g.fields else [[]] * len(g.rows))
        first = {}
        self.points = [first.setdefault(tuple(round(x, 5) for x in p), i) for i, p in enumerate(self.positions)]

    def moves(self, maps):
        """How much the `maps` move each vertex: [(weight, dmap.Map)]."""
        if not maps or not self.places:
            return [(0.0, 0.0, 0.0)] * len(self.positions)
        known = {}
        for at in set(zip(self.places, self.skirt)):
            x = y = z = 0.0
            for weight, m in maps:
                a, b, c = m.at(*at[0], at[1])
                x, y, z = x + weight * a, y + weight * b, z + weight * c
            known[at] = x, y, z
        return [known[at] for at in zip(self.places, self.skirt)]

    def deform(self, shapes, moves, skin):
        """Positions with the BGEO `shapes` ([(weight, {ID: displacement})]), what `moves` gives and, afterwards, the
        bones."""
        out = []
        for (x, y, z), (mx, my, mz), ident, weights in zip(self.positions, moves, self.ids, self.weights):
            x, y, z = x + mx, y + my, z + mz
            for weight, shape in shapes:
                d = shape.get(ident)
                if d:
                    x, y, z = x + weight * d[0], y + weight * d[1], z + weight * d[2]
            nx, ny, nz = x, y, z
            for bone, w in weights:
                m = skin.get(bone)
                if m:
                    nx += w * (m[0] * x + m[1] * y + m[2] * z + m[3] - x)
                    ny += w * (m[4] * x + m[5] * y + m[6] * z + m[7] - y)
                    nz += w * (m[8] * x + m[9] * y + m[10] * z + m[11] - z)
            out.append((nx, ny, nz))
        return out

    def normals(self, positions):
        total = [[0.0, 0.0, 0.0] for _ in positions]
        for i, j, k in self.triangles:
            a, b, c = positions[i], positions[j], positions[k]
            ux, uy, uz, vx, vy, vz = (b[0] - a[0], b[1] - a[1], b[2] - a[2], c[0] - a[0], c[1] - a[1], c[2] - a[2])
            n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
            for p in (i, j, k):
                t = total[self.points[p]]
                t[0] += n[0]
                t[1] += n[1]
                t[2] += n[2]
        out = []
        for p in self.points:
            x, y, z = total[p]
            size = math.sqrt(x * x + y * y + z * z) or 1.0
            out.append((x / size, y / size, z / size))
        return out


def _join(meshes, moves):
    """Equalizes what vertices at the same spot move, also across meshes: the map reads them on different
    sides of a seam and, without this, cracks would open."""
    places = [[tuple(round(v, 5) for v in p) for p in m.positions] for m in meshes]
    same = {}
    for keys, ways in zip(places, moves):
        for key, way in zip(keys, ways):
            same.setdefault(key, set()).add(way)
    mean = {key: tuple(sum(v) / len(ways) for v in zip(*ways)) for key, ways in same.items()}
    return [[mean[key] for key in keys] for keys in places]


def deform(meshes, bones, blends):
    """([(mesh, positions, normals)], [Joint]) with `blends`: [(weight, BGEO or None, DMAP or None, BOND or None)]."""
    shapes = [(w, shape) for w, shape, _, _ in blends if shape and w]
    maps = [(w, m) for w, _, m, _ in blends if m and w]
    skin, joints = _skin(bones, [(w, pose) for w, _, _, pose in blends if pose and w])
    moves = [m.moves(maps) for m in meshes]
    if maps:
        moves = _join(meshes, moves)
    out = []
    for m, ways in zip(meshes, moves):
        positions = m.deform(shapes, ways, skin)
        out.append((m, positions, m.normals(positions)))
    return out, joints


# ---------------------------------------------------------------- drawing

def _fill(depth, owner, width, height, number, plane, a, b, c, paint):
    """Marks with `number` the points where the triangle is the closest thing. `plane` is what `_plane` gives: depth,
    light, u and v. With `paint`, points that are too transparent do not count."""
    z0, zx, zy = plane[0]
    top, bottom = min(a[1], b[1], c[1]), max(a[1], b[1], c[1])
    edges = ((a, b), (b, c), (c, a))
    for y in range(max(0, math.ceil(top)), min(height - 1, math.floor(bottom)) + 1):
        left, right = float("inf"), float("-inf")
        for p, q in edges:
            if p[1] == q[1]:
                xs = (p[0], q[0]) if p[1] == y else ()
            elif min(p[1], q[1]) <= y <= max(p[1], q[1]):
                xs = (p[0] + (q[0] - p[0]) * (y - p[1]) / (q[1] - p[1]),)
            else:
                xs = ()
            for x in xs:
                left, right = min(left, x), max(right, x)
        if left > right:
            continue
        x0, x1 = max(0, math.ceil(left - 1e-9)), min(width - 1, math.floor(right + 1e-9))
        z, row = z0 + x0 * zx + y * zy, y * width
        for x in range(x0, x1 + 1):
            if z > depth[row + x]:
                if paint:
                    (u, ux, uy), (v, vx, vy) = plane[2:]
                    if paint(u + x * ux + y * uy, v + x * vx + y * vy)[3] <= 255 * _SHADES[(y & 1) * 2 + (x & 1)]:
                        z += zx
                        continue
                depth[row + x] = z
                owner[row + x] = number
            z += zx


def _plane(a, b, c):
    """[(value at the origin, variation per x, variation per y)] of what the corners carry after x and y; None if the
    triangle has no area or faces away (the image y goes down)."""
    abx, aby, acx, acy = b[0] - a[0], b[1] - a[1], c[0] - a[0], c[1] - a[1]
    area = abx * acy - aby * acx
    if area >= 0:
        return None
    out = []
    for p, q, r in zip(a[2:], b[2:], c[2:]):
        dx = ((q - p) * acy - (r - p) * aby) / area
        dy = ((r - p) * abx - (q - p) * acx) / area
        out.append((p - a[0] * dx - a[1] * dy, dx, dy))
    return out


def _view(surfaces, angle, width, height, center, scale):
    """RGB rows of a view; drawn at double size and reduced to smooth the edges."""
    big, tall = 2 * width, 2 * height
    depth, owner = [float("-inf")] * (big * tall), [-1] * (big * tall)
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    norm = math.sqrt(sum(v * v for v in _LIGHT))
    lx, ly, lz = (v / norm for v in _LIGHT)
    drawn = []
    for s in sorted(surfaces, key=lambda s: s.clear):       # opaque first: saves looking up hidden textures
        corners = []
        for (x, y, z), (nx, ny, nz), uv in zip(s.positions, s.normals, s.mesh.uv):
            x, y, z = x - center[0], y - center[1], z - center[2]
            light = (nx * cos + nz * sin) * lx + ny * ly + (nz * cos - nx * sin) * lz
            corners.append((width + (x * cos + z * sin) * 2 * scale, height - y * 2 * scale,
                            (z * cos - x * sin) * 2 * scale, _AMBIENT + _DIRECT * max(0.0, light)) + uv)
        for i, j, k in s.mesh.triangles:
            plane = _plane(corners[i], corners[j], corners[k])
            if plane:
                _fill(depth, owner, big, tall, len(drawn), plane, corners[i], corners[j], corners[k],
                      s.clear and s.paint)
                drawn.append((plane[1:], s.paint))

    def color(i):
        n = owner[i]
        if n < 0:
            return BACKGROUND, BACKGROUND, BACKGROUND
        y, x = divmod(i, big)
        ((l, l_x, l_y), (u, ux, uy), (v, vx, vy)), paint_ = drawn[n]
        light = l + x * l_x + y * l_y
        r, g, b, _ = paint_(u + x * ux + y * uy, v + x * vx + y * vy)
        return min(255.0, r * light), min(255.0, g * light), min(255.0, b * light)
    rows, empty = [], bytes((BACKGROUND,) * 3)
    for y in range(0, big * tall, 2 * big):
        row = []
        for i in range(y, y + big, 2):
            four = i, i + 1, i + big, i + big + 1
            if all(owner[p] < 0 for p in four):
                row.append(empty)
            else:
                row.append(bytes(int(sum(c) / 4) for c in zip(*map(color, four))))
        rows.append(b"".join(row))
    return rows


def render(figures, size, angles, square=True):
    """(PNG, width, height) with one row per figure (list of `Surface`) and one column per angle, at the same scale.

    Each view is a square of side `size`; if not `square`, `size` is the height and the width adjusts to the figure.
    """
    solid = [p for surfaces in figures for s in surfaces if not s.clear for p in s.positions]
    if not solid:
        raise S4Error("BAD_FORMAT", "el sim no tiene vértices")
    floor = min(p[1] for p in solid)                # long hair is cut where the neck ends
    points = solid + [p for surfaces in figures for s in surfaces if s.clear for p in s.positions if p[1] >= floor]
    low, high = [min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)]
    center = [(a + b) / 2 for a, b in zip(low, high)]
    wide = math.hypot(high[0] - low[0], high[2] - low[2])
    tall = high[1] - low[1]
    if square:
        width, scale = size, 0.94 * size / (max(tall, wide) or 1.0)
    else:
        reach = 2 * max(abs((p[0] - center[0]) * math.cos(a) + (p[2] - center[2]) * math.sin(a))
                        for a in map(math.radians, angles) for p in points)
        scale = 0.94 * size / (tall or 1.0)
        width = min(2 * size, max(16, math.ceil(reach * scale + 0.06 * size)))
        scale = min(scale, 0.94 * width / (reach or 1.0))
    rows = []
    for surfaces in figures:
        rows += [b"".join(line) for line in zip(*(_view(surfaces, a, width, size, center, scale) for a in angles))]
    return png(rows), len(rows[0]) // 3, len(rows)


def png(rows, alpha=False):
    """8-bit color PNG; with `alpha`, the rows are RGBA."""
    def part(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    head = struct.pack(">2I5B", len(rows[0]) // (4 if alpha else 3), len(rows), 8, 6 if alpha else 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", head)
            + part(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows), 9)) + part(b"IEND", b""))


# ---------------------------------------------------------------- from a sim to its surfaces

def _frame(texture, color, kind, animal):
    """A normal or light map placed like its color texture, because it often only brings a piece of it."""
    w, h = texture.width, texture.height
    if color and w * color.height == h * color.width:
        return texture
    width, height = (2048, 1024) if animal else (1024, 2048)
    if w * height == h * width:
        return texture
    while w > width or h > height:                  # mod textures, higher resolution
        width, height = 2 * width, 2 * height
    if animal:
        corner = width - w, 0
    elif 2 * w == width and 8 * h == height:        # the hat strip
        corner = w, h
    else:
        corner = 0, 0 if kind in WORN else height - h
    return paint.Placed(texture, corner, width, height)


def _link(part, name):
    link = part["links"].get(name)
    return Key.parse(link).instance if link else 0


class Loader:
    """Reads from the game what each sim needs, without repeating. `read(type, instances)` returns {Key: bytes}."""

    def __init__(self, read):
        self._read, self._cache = read, {}

    def _many(self, type_, instances, parse):
        """{instance: read resource} of those that exist."""
        new = {i for i in instances if (type_, i) not in self._cache}
        found = {k.instance: v for k, v in self._read(type_, sorted(new)).items()} if new else {}
        for i in new:
            self._cache[type_, i] = parse(found[i]) if i in found else None
        return {i: self._cache[type_, i] for i in instances if self._cache[type_, i] is not None}

    def _soft(self, type_, instances, parse, notes):
        """Like `_many`, but what is missing or cannot be read is noted instead of failing: it is only appearance."""
        def careful(data):
            try:
                return parse(data)
            except (S4Error, struct.error, IndexError):
                return None
        found = self._many(type_, [i for i in instances if i], careful)
        notes["looks"] += [f"0x{i:016X}" for i in instances if i and i not in found]
        return found

    def _textures(self, instances, notes):
        """{instance: texture}. If there are LRLE and RLE2, the LRLE counts: the other is from old game versions."""
        out, left = {}, {i for i in instances if i}
        for type_ in (LRLE, RLE2, DST, DDS):
            out.update(self._soft(type_, sorted(left), paint.Texture, {"looks": []}))
            left -= set(out)
        notes["looks"] += [f"0x{i:016X}" for i in sorted(left)]
        return out

    def _maps(self, doc, parts, painted, notes):
        """{body_type or None (the skin): {MAPS: image}}. On the skin, each part hides the maps of those below."""
        links = {(kind, name): Key.parse(link) for kind, part in parts.items()
                 for name in ("normal_map", "specular_map", "emission")
                 for link in [part["links"].get(name)] if link}
        by_type, found = {}, {}
        for key in links.values():
            if key.instance:
                by_type.setdefault(key.type, set()).add(key.instance)
        for type_, instances in by_type.items():
            read = self._soft(type_, sorted(instances), lambda d: paint.Texture(d, whole=True), notes)
            found.update(((type_, i), t) for i, t in read.items())
        colors = self._textures({_link(p, "diffuse") for p in parts.values()}, {"looks": []})
        animal = doc["species"] != "human"

        def get(kind, name):
            key = links.get((kind, name))
            texture = found.get((key.type, key.instance)) if key else None
            if texture and name != "specular_map":  # the shine one always spans the whole texture
                texture = _frame(texture, colors.get(_link(parts[kind], "diffuse")), kind, animal)
            return texture

        def looks(name, neutral, layers, size):
            image = paint.Layers(neutral, layers, *size, light=name == "emission")
            if name == "normal_map":
                return {"normal": paint.Look(image, paint.normal)}
            if name == "emission":
                return {"emission": paint.Look(image, paint.glow)}
            return {"specular": paint.Look(image, paint.specular), "roughness": paint.Look(image, paint.roughness)}

        out = {kind: {} for kind in [None, *parts]}
        whole = (2048, 1024) if animal else (1024, 2048)
        order = [kind for _, kind in sorted((p["sort_layer"], kind) for kind, p in parts.items() if kind in painted)]
        for name, neutral in (("normal_map", paint.FLAT), ("specular_map", paint.DULL), ("emission", paint.DULL)):
            for kind in parts:
                texture = get(kind, name) if kind in WORN else None
                if texture:
                    out[kind].update(looks(name, neutral, [(texture, True)], (texture.width, texture.height)))
            layers = [(get(kind, name), colors.get(_link(parts[kind], "diffuse"))) for kind in order
                      if (kind, name) in links or parts[kind]["composition_method"] not in _MODES]
            if any(texture for texture, _ in layers):
                size = tuple(v // 2 for v in whole) if name == "specular_map" else whole
                out[None].update(looks(name, neutral, layers, size))
        return out

    def _meshes(self, instance, part, needed):
        """{key: mesh} of the highest detail of a part."""
        best = min((lod["level"] for lod in part["lods"]), default=0)
        keys = list(dict.fromkeys(Key.parse(m) for lod in part["lods"] if lod["level"] == best for m in lod["meshes"]))
        if ("meshes", instance) not in self._cache:
            found = self._read(GEOM, sorted({k.instance for k in keys})) if keys else {}
            if needed and (not keys or any(k not in found for k in keys)):
                raise S4Error("ITEM_NOT_FOUND", f"faltan mallas de la cabeza {part['name']}", name=part["name"])
            self._cache["meshes", instance] = {k: Mesh(found[k]) for k in keys if k in found}
        return self._cache["meshes", instance]

    def _skin(self, doc, parts, painted, sculpts, notes):
        """The `paint.Skin` of a sim. `parts`: {body_type: CASP}; `painted`: which types go on it; `sculpts`:
        [Blend]."""
        age = next((k for k, v in AGES.items() if v == doc["age"]), 0)
        gender = next((k for k, v in GENDERS.items() if v == doc["gender"]), 0)
        ident = int(doc["skin_tone"], 16)
        tone = self._soft(TONE, [ident], paint.tone, notes).get(ident)
        base = tone.texture if tone else 0
        coats = [(int(p["id"], 16), int(p["color"][1:], 16)) for p in doc.get("pelt", ())]
        masks = self._soft(PELT, [i for i, _ in coats], paint.pelt, notes)
        coats = [(masks[i], (c >> 16 & 255, c >> 8 & 255, c & 255)) for i, c in coats if i in masks]
        reliefs = [t for _, t in sorted((s.region != _WHOLE_FACE, s.relief) for s in sculpts if s.relief)]
        layers = [(t, "over") for flags, t in (tone.overlays if tone else ()) if flags & age and flags & gender]
        for _, kind in sorted((p["sort_layer"], kind) for kind, p in parts.items() if kind in painted):
            part = parts[kind]
            layers.append((_link(part, "shadow"), "multiply"))
            layers.append((_link(part, "diffuse"), _MODES.get(part["composition_method"], "over")))
        found = self._textures([base] + reliefs + [t for t, _ in coats + layers], notes)
        shape = (1024, 2048, paint.NEUTRAL) if doc["species"] == "human" else (2048, 1024, paint.ANIMAL)
        return paint.Skin(found.get(base) or paint.NEUTRAL, [(found[t], c) for t, c in coats if t in found],
                          [found[t] for t in reliefs if t in found], [(found[t], m) for t, m in layers if t in found],
                          *shape, shift=doc["skin_tone_shift"])

    def figure(self, doc, scales, body=False, details=False):
        """`Figure` of a sim from `sim.read`: [Surface], {"missing" | "maps" | "looks": [keys]} and [Joint].

        Only the head or, with `body`, the whole sim with its first outfit. `scales`: {modifier: tuning factor}.
        `missing` are the features not found; `maps`, the deformation maps that are missing or cannot be read,
        and `looks`, what is missing from skin, hair and clothing. With `details`, each surface carries its maps.
        """
        worn = {p["body_type"]: int(p["id"], 16) for o in doc["outfits"][:1] for p in o["parts"] or ()}
        if HEAD not in worn:
            raise S4Error("UNSUPPORTED", "el sim no lleva una pieza de cabeza (los recién nacidos no la tienen)",
                          id=doc["id"])
        notes = {"missing": [], "maps": [], "looks": []}
        if not body:
            worn = {kind: i for kind, i in worn.items() if kind in WORN | PAINTED}

        def read_part(data):
            c = casp.Casp(data)
            flags = c.f["exclude_part_flags"]
            flags = flags if isinstance(flags, list) else [flags]
            hides = {64 * i + b for i, v in enumerate(flags) for b in range(64) if v >> b & 1}
            return {**c.as_dict(), "composition_method": c.f["composition_method"], "hides": hides}
        found = self._many(CASP, [worn[HEAD]], read_part)
        if not found:
            raise S4Error("ITEM_NOT_FOUND", f"la cabeza del sim no está en el índice: 0x{worn[HEAD]:016X}",
                          id=f"0x{worn[HEAD]:016X}", hint="ejecuta `s4aimod-cli index build`")
        found = self._soft(CASP, list(worn.values()), read_part, notes)
        parts = {kind: found[i] for kind, i in worn.items() if i in found}
        hidden = set().union(*(p["hides"] for p in parts.values())) - {HEAD}       # a helmet removes the hair, the hoop earrings…
        parts = {kind: p for kind, p in parts.items() if kind not in hidden}
        name = rig_name(doc["age"], doc["species"])
        bones = self._many(RIG, [fnv64(name)], rig).get(fnv64(name))
        if bones is None:
            raise S4Error("ITEM_NOT_FOUND", f"falta el esqueleto {name}", name=name)

        used, reliefs = [], []
        amounts = {int(k, 16): a for where in ("face", "body") for k, a in doc[where]["modifiers"].items()}
        sculpts = dict.fromkeys((int(k, 16) for w in ("face", "body") for k in doc[w].get("sculpts", ())), 1.0)
        for type_, wanted in ((SCULPT, sculpts), (MODIFIER, amounts)):
            found = self._many(type_, list(wanted), lambda d, t=type_: blend(d, t == SCULPT))
            for key, amount in wanted.items():
                weight = amount if type_ == SCULPT else amount * scales.get(key, 1.0)
                if key not in found:
                    notes["missing"].append(f"0x{key:016X}")
                elif weight:
                    used.append((f"0x{key:016X}", weight, found[key]))
                    reliefs.append(found[key])
        shapes = self._many(BGEO, [b.shape.instance for _, _, b in used if b.shape], bgeo)
        poses = self._many(BOND, [b.pose.instance for _, _, b in used if b.pose], bond)
        lost = {"looks": []}
        maps = self._soft(dmap.DMAP, [b.map.instance for _, _, b in used if b.map], dmap.Map, lost)
        builds = dict(zip(build_maps(doc["age"], doc["gender"], doc["species"]), doc["physique"]))
        found = self._many(dmap.DMAP, [i for i, weight in builds.items() if weight], dmap.Map)
        blends = [(builds[i], None, m, None) for i, m in found.items()]
        notes["maps"] = list(dict.fromkeys(lost["looks"]))
        for key, weight, b in used:
            shape = shapes.get(b.shape.instance) if b.shape else None
            pose = poses.get(b.pose.instance) if b.pose else None
            if b.shape and shape is None or b.pose and pose is None:
                notes["missing"].append(key)
            blends.append((weight, shape, maps.get(b.map.instance) if b.map else None, pose))

        kinds = [kind for kind in parts if body or kind in WORN or kind in (HEAD, EARS)]
        tables = self._soft(REGIONS, [_link(parts[k], "region_map") for k in kinds], regions, notes)
        shown = visible([(self._meshes(worn[k], parts[k], k in (HEAD, EARS)), tables.get(_link(parts[k], "region_map")))
                         for k in kinds])
        skin = self._skin(doc, parts, set(parts) - WORN | PAINTED, reliefs, notes)
        own = self._textures([_link(parts[k], "diffuse") for k in kinds if k in WORN and parts[k]["lods"]], notes)
        extra = self._maps(doc, parts, set(parts) - WORN | PAINTED, notes) if details else {}
        out = []
        deformed, joints = deform([m for _, m in shown], bones, blends)
        for (order, _), (mesh, positions, normals) in zip(shown, deformed):
            kind = kinds[order]
            label = casp.BODY_TYPES[kind] if 0 <= kind < len(casp.BODY_TYPES) else str(kind)
            if kind in WORN:
                image = own.get(_link(parts[kind], "diffuse"))
                color = image.at if image else paint.plain(paint.NEUTRAL)
            else:
                image, color = skin, skin.at
            out.append(Surface(mesh, positions, normals, color, kind in WORN, label, image,
                               extra.get(kind if kind in WORN else None)))
        notes["looks"] = list(dict.fromkeys(notes["looks"]))
        return Figure(out, notes, joints)

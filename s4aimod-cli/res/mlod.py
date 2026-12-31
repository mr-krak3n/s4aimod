"""Object meshes: MODL and MLOD resources ↔ neutral mesh.

Format and rules in `.claude/docs/knowledge/knowledge-meshes.md`.
"""

import collections
import itertools
import struct

from ..core.binary import Reader
from ..core.dbpf import Key
from ..core.errors import S4Error
from ..core.hashing import fnv32
from . import meshdoc
from .rcol import Rcol

UV_SCALES, POS_SCALE = fnv32("uvScales"), fnv32("posScale")

POSITION, NORMAL, UV, BONES, WEIGHTS, TANGENT, COLOR = range(7)
FLOAT2, FLOAT3, UBYTE4, SHORT2, SHORT4, UBYTE4N = 1, 2, 4, 6, 7, 8
CODES = {FLOAT2: "2f", FLOAT3: "3f", UBYTE4: "4B", SHORT2: "2h", SHORT4: "3hH", UBYTE4N: "4B"}
# accepted formats by usage
ALLOWED = {POSITION: (FLOAT3, SHORT4), NORMAL: (FLOAT3, UBYTE4N), UV: (FLOAT2, SHORT2), BONES: (UBYTE4,),
           WEIGHTS: (UBYTE4N,), TANGENT: (UBYTE4N,), COLOR: (UBYTE4N,)}


def _bad(message, **details):
    return S4Error("BAD_FORMAT", "mesh: " + message, **details)


class _Mesh:
    """Record of a mesh within an MLOD; `at` keeps where each field that can be rewritten is."""

    def __init__(self, r, version, chunk, index):
        size = r.u32()
        end = r.pos + size
        self.chunk, self.index, self.version, self.at = chunk, index, version, {}
        self.name, self.mat, self.vrtf, self.vbuf, self.ibuf, flags = r.unpack("6I")
        self.flags = flags >> 8
        if flags & 0xFF != 3:
            raise S4Error("UNSUPPORTED", "mesh: unsupported primitive type", primitive=flags & 0xFF)
        self.at["so"] = r.pos
        self.so, start_vertex, self.si, min_index, self.vc, self.pc = r.unpack("6I")
        if start_vertex or min_index:
            raise S4Error("UNSUPPORTED", "mesh: start_vertex or min_vertex_index other than 0")
        self.at["bounds"] = r.pos
        self.bounds = r.unpack("6f")
        self.skin = r.u32()
        self.bones = [r.u32() for _ in range(r.u32())]
        self.scale = r.u32()
        self.states = []
        for _ in range(r.u32()):
            at = r.pos
            _, si, mvi, vc, pc = r.unpack("5I")
            self.states.append({"at": at, "si": si, "mvi": mvi, "vc": vc, "pc": pc})
        r.take(24)
        if version >= 0x206 and self.flags & 0x4000:
            self.at["bone_bounds"] = r.pos
            r.take(24 * len(self.bones))
        if r.pos > end:
            raise _bad("mesh record longer than declared")
        r.take(end - r.pos)


class _Scene:
    """The RCOL with all the meshes of all its MLODs."""

    def __init__(self, data):
        self.rcol = Rcol.parse(data)
        self.mlods, self.modl, self._ibufs, self._matds, self._segments = {}, None, {}, {}, {}
        for i, c in enumerate(self.rcol.chunks):
            if c[:4] == b"MODL":
                self.modl = i
            elif c[:4] == b"MLOD":
                r = Reader(c, 4, "MLOD")
                version, n = r.unpack("II")
                if version not in (0x205, 0x206):
                    raise S4Error("UNSUPPORTED", "unsupported MLOD version", version=version)
                self.mlods[i] = [_Mesh(r, version, i, k) for k in range(n)]
        if self.modl is None and not self.mlods:
            raise _bad("the resource is neither a MODL nor an MLOD")
        self.meshes = [m for meshes in self.mlods.values() for m in meshes]

    def chunk(self, ref, what):
        i = self.rcol.resolve(ref)
        if not isinstance(i, int):
            raise S4Error("UNSUPPORTED", f"mesh: {what} null or outside the resource")
        return i

    # ---- MODL

    def lods(self):
        c = self.rcol.chunks[self.modl]
        r = Reader(c, 4, "MODL")
        version, n = r.unpack("II")
        if version != 0x300:
            raise S4Error("UNSUPPORTED", "unsupported MODL version", version=version)
        r.take(24)
        extra = r.u32()
        r.take(24 * extra + 16)
        out = []
        for _ in range(n):
            ref, _, lod, shadow, min_z, max_z = r.unpack("IIHHff")
            out.append({"lod": lod, "shadow": bool(shadow), "target": self.rcol.resolve(ref),
                        "min_z": min_z, "max_z": max_z})
        return out

    def select(self, lod):
        """(MLOD chunk, LOD number or None)."""
        if self.modl is None:
            return next(iter(self.mlods)), None
        lods = [e for e in self.lods() if e["target"] is not None]
        if lod is None:
            found = [e for e in lods if isinstance(e["target"], int)] or lods
        else:
            found = sorted((e for e in lods if e["lod"] == lod), key=lambda e: e["shadow"])
            if not found:
                raise S4Error("ITEM_NOT_FOUND", "the MODL does not have that LOD", lod=lod,
                              lods=sorted({e["lod"] for e in lods}))
        if not found:
            raise _bad("MODL without LOD")
        target = found[0]["target"]
        if not isinstance(target, int):
            raise S4Error("UNSUPPORTED", "the LOD is in a separate MLOD; open it by its key", key=str(target))
        if target not in self.mlods:
            raise _bad("the LOD does not point to an MLOD")
        return target, found[0]["lod"]

    # ---- buffers

    def vbuf(self, m):
        return self.chunk(m.vbuf, "VBUF")

    def total_vertices(self, m):
        return max([m.vc] + [s["mvi"] + s["vc"] for s in m.states])

    def layout(self, m):
        """(vertex size, {(usage, index): (format, position)})."""
        if m.vrtf:
            r = Reader(self.rcol.chunks[self.chunk(m.vrtf, "VRTF")], 4, "VRTF")
            _, stride, n, _ = r.unpack("4I")
            elements = {}
            for _ in range(n):
                usage, index, fmt, off = r.take(4)
                if fmt not in ALLOWED.get(usage, ()) or off + struct.calcsize("<" + CODES[fmt]) > stride:
                    raise S4Error("UNSUPPORTED", "mesh: unsupported vertex format", usage=usage, format=fmt)
                elements[usage, index] = fmt, off
        elif m.flags & 0x10:
            stride, elements = 8, {(POSITION, 0): (SHORT4, 0)}
        elif m.flags & 0x8:
            stride, elements = 16, {(POSITION, 0): (SHORT4, 0), (UV, 0): (SHORT2, 8)}
        else:  # floating-point vertices: the size is only given by the swizzle info
            stride = next((s[1] for s in self.segments(self.vbuf(m))[1] if s[3] == m.so), 0)
            if stride not in (32, 36, 44):
                raise S4Error("UNSUPPORTED", "mesh: vertices without declaration of an unknown size", stride=stride)
            elements = {(POSITION, 0): (FLOAT3, 0), (NORMAL, 0): (FLOAT3, 12),
                        (UV, 0): (FLOAT2, 28 if stride == 36 else 24)}
        if (POSITION, 0) not in elements:
            raise S4Error("UNSUPPORTED", "mesh: vertices without position")
        return stride, elements

    def records(self, m, count=None):
        """Bytes of the first `count` vertices of the mesh."""
        stride = self.layout(m)[0]
        count = self.total_vertices(m) if count is None else count
        return Reader(self.rcol.chunks[self.vbuf(m)], 16 + m.so, "VBUF").take(stride * count)

    def segments(self, vbuf):
        """(swizzle info chunk, [[entry position, size, count, start]])."""
        if vbuf not in self._segments:
            chunk = self.rcol.chunks[vbuf]
            i = self.chunk(Reader(chunk, 12, "VBUF").u32(), "swizzle info")
            r = Reader(self.rcol.chunks[i], 0, "swizzle info")
            out = []
            for _ in range(r.u32()):
                at = r.pos
                stride, count, pos = r.unpack("3I")
                r.take(stride // 4 * 4)
                out.append([at, stride, count, pos])
            self._segments[vbuf] = i, out
        return self._segments[vbuf]

    def indices(self, ibuf):
        """Absolute indices of the whole buffer (the differences accumulate from beginning to end)."""
        if ibuf not in self._ibufs:
            c = self.rcol.chunks[ibuf]
            flags = Reader(c, 8, "IBUF").u32()
            code, mask = ("I", 0xFFFFFFFF) if flags & 2 else ("H", 0xFFFF)
            values = struct.unpack(f"<{(len(c) - 16) // struct.calcsize(code)}{code}", c[16:])
            if flags & 1:
                values = [v & mask for v in itertools.accumulate(values)]
            self._ibufs[ibuf] = list(values)
        return self._ibufs[ibuf]

    def triangles(self, m, si=None, pc=None):
        si, pc = (m.si, m.pc) if si is None else (si, pc)
        values = self.indices(self.chunk(m.ibuf, "IBUF"))
        if si + 3 * pc > len(values):
            raise _bad("indexes outside the IBUF", group=m.index)
        return values[si:si + 3 * pc]

    # ---- materials

    def matd_params(self, i):
        """{hash: (position of the data in the chunk, floats)} of a MATD."""
        if i not in self._matds:
            c = self.rcol.chunks[i]
            if c[:4] != b"MATD" or c[28:32] != b"MTRL":
                raise S4Error("UNSUPPORTED", "mesh: unrecognized material")
            r = Reader(c, 40, "MATD")
            out = {}
            for _ in range(r.u32()):
                name, kind, count, off = r.unpack("4I")
                if kind == 1:
                    out[name] = 28 + off, Reader(c, 28 + off, "MATD").unpack(f"{count}f") if count > 1 else ()
            self._matds[i] = out
        return self._matds[i]

    def materials(self, m):
        """(MATD chunks of the mesh, whether any is external)."""
        i = self.rcol.resolve(m.mat)
        if i is None:
            return [], False
        if not isinstance(i, int):
            return [], True
        if self.rcol.chunks[i][:4] != b"MTST":
            return [i], False
        r = Reader(self.rcol.chunks[i], 16, "MTST")
        found, external = [], False
        for _ in range(r.u32()):
            x = self.rcol.resolve(r.unpack("3I")[0])
            if isinstance(x, int):
                found.append(x)
            elif x is not None:
                external = True
        return found, external

    def uv_scales(self, m):
        """The 4 `uvScales` floats of the first material that has them (zeros if none)."""
        for i in self.materials(m)[0]:
            values = self.matd_params(i).get(UV_SCALES, (0, ()))[1]
            if len(values) == 4:
                return list(values)
        return [0.0] * 4

    def pos_scale(self, m):
        """The first 3 floats of `posScale`, or None."""
        i = self.rcol.resolve(m.scale)
        if not isinstance(i, int):
            return None
        values = self.matd_params(i).get(POS_SCALE, (0, ()))[1]
        return list(values[:3]) if len(values) >= 3 else None


def _uv_slot(scales, layer):
    """Which pair of `uvScales` a layer uses."""
    k = 2 * layer
    return k if k < 4 and scales[k] and scales[k + 1] else 0


def _uv_scale(scales, layer):
    k = _uv_slot(scales, layer)
    return scales[k] or 1 / 32767, scales[k + 1] or 1 / 32767


def _column(records, stride, element):
    fmt, off = element
    rest = stride - off - struct.calcsize("<" + CODES[fmt])
    return list(struct.iter_unpack(f"<{off}x{CODES[fmt]}{rest}x", records))


def _put(records, stride, element, values, first=0):
    pack = struct.Struct("<" + CODES[element[0]]).pack_into
    for k, v in enumerate(values, first):
        pack(records, k * stride + element[1], *v)


def _layers(elements, usage):
    return [elements[k] for k in sorted(elements) if k[0] == usage]


def _positions(scene, m, records, stride, element):
    values = _column(records, stride, element)
    if element[0] == FLOAT3:
        return values
    scale = scene.pos_scale(m)
    if scale is None and any(v[3] <= 1 for v in values):
        raise S4Error("UNSUPPORTED", "mesh: positions without scale", group=m.index)
    return [(x / w, y / w, z / w) if w > 1 else (x * scale[0], y * scale[1], z * scale[2]) for x, y, z, w in values]


def _uvs(scales, layer, records, stride, element):
    values = _column(records, stride, element)
    if element[0] == FLOAT2:
        return values
    su, sv = _uv_scale(scales, layer)
    return [(u * su, v * sv) for u, v in values]


def _bounds(points):
    return meshdoc.bounds(list(itertools.chain.from_iterable(points)))


def _used(triangles):
    return max(triangles) + 1 if triangles else 0


def _shares(scene, m):
    """Does any state use vertices or indices of the base geometry?"""
    n = _used(scene.triangles(m))
    return any(min(scene.triangles(m, s["si"], s["pc"])) < n or s["si"] < m.si + 3 * m.pc
               for s in m.states if s["pc"])


def _vertex_count(scene, m):
    """How many vertices the neutral group of the mesh has."""
    return scene.total_vertices(m) if _shares(scene, m) else _used(scene.triangles(m))


def _group(scene, m):
    """Neutral group: the base triangles and their vertices.

    If any state shares vertices with the base, all those of the mesh go, also those only used by
    a state, so that they can be moved.
    """
    stride, elements = scene.layout(m)
    triangles = scene.triangles(m)
    n = _vertex_count(scene, m)
    if max(n, _used(triangles)) > m.vc:
        raise _bad("index greater than the number of vertices", group=m.index)
    records = scene.records(m, n)
    flat = itertools.chain.from_iterable

    positions = list(flat(_positions(scene, m, records, stride, elements[POSITION, 0])))
    normals = None
    if (NORMAL, 0) in elements:
        element = elements[NORMAL, 0]
        values = _column(records, stride, element)
        if element[0] == UBYTE4N:
            normals = [(b - 128) / 127 for v in values for b in v[:3]]
        else:
            normals = list(flat(values))
    scales = scene.uv_scales(m)
    uvs = [list(flat(_uvs(scales, i, records, stride, e))) for i, e in enumerate(_layers(elements, UV))]
    colors = [[b / 255 for v in _column(records, stride, e) for b in v] for e in _layers(elements, COLOR)]
    weights = None
    if (BONES, 0) in elements and (WEIGHTS, 0) in elements:
        weights = [[[b, w / 255] for b, w in zip(index, weight) if w]
                   for index, weight in zip(_column(records, stride, elements[BONES, 0]),
                                            _column(records, stride, elements[WEIGHTS, 0]))]
        if any(b >= len(m.bones) for v in weights for b, _ in v):
            raise _bad("a vertex uses a bone the mesh does not have", group=m.index)
    return {"index": m.index, "name": f"0x{m.name:08X}", "positions": positions, "normals": normals, "uvs": uvs,
            "colors": colors, "bones": [f"0x{b:08X}" for b in m.bones], "weights": weights, "triangles": triangles}


def _locked(scene, m):
    """Reason why nothing of the mesh can be edited, or None."""
    stride, elements = scene.layout(m)
    if any(usage in (POSITION, NORMAL, TANGENT) and index for usage, index in elements):
        return "it has several positions per vertex (deformations)"
    if not m.vrtf and not m.flags & 0x18 and stride != 32:
        return "its vertices have an unidentified format"
    if _layers(elements, UV) and scene.materials(m) == ([], True):
        return "its material is external and the UV scale is unknown"
    total = scene.total_vertices(m)
    vbuf = scene.vbuf(m)
    segments = scene.segments(vbuf)[1]
    if [s[1:] for s in segments if s[3] == m.so] != [[stride, total, m.so]]:
        return "the swizzle info does not match the mesh"
    if any(o is not m and o.so == m.so and scene.vbuf(o) == vbuf for o in scene.meshes):
        return "it shares its vertices with another mesh"
    return None


def _fixed(scene, m):
    """Reason why the topology of an editable mesh cannot be changed, or None."""
    if _shares(scene, m):
        return "its states share vertices with the base geometry"
    ibuf = scene.chunk(m.ibuf, "IBUF")
    start, end = _index_range(m)
    for o in scene.meshes:
        if o is not m and scene.chunk(o.ibuf, "IBUF") == ibuf:
            a, b = _index_range(o)
            if a < end and start < b:
                return "it shares its indexes with another mesh"
    return None


def _index_range(m):
    ranges = [(m.si, m.si + 3 * m.pc)] + [(s["si"], s["si"] + 3 * s["pc"]) for s in m.states if s["pc"]]
    return min(a for a, _ in ranges), max(b for _, b in ranges)


# ---- API


def info(data, lod=None):
    """Summary of each mesh of the LOD.

    `vertices` are those that `to_doc` carries. `editable`: "full" (also the topology), "vertices" (same
    number of vertices and same `triangles`: positions, UVs, normals, colors and weights) or "none".
    """
    scene = _Scene(data)
    chunk, lod = scene.select(lod)
    groups = []
    for m in scene.mlods[chunk]:
        _, elements = scene.layout(m)
        matds = scene.materials(m)[0]
        role = "model" if m.vrtf else "sun_shadow" if m.flags & 0x10 else "drop_shadow" if m.flags & 8 else "other"
        groups.append({
            "index": m.index, "name": f"0x{m.name:08X}", "vertices": _vertex_count(scene, m),
            "triangles": m.pc, "uvs": len(_layers(elements, UV)), "colors": len(_layers(elements, COLOR)),
            "bones": len(m.bones), "bounds": list(m.bounds), "role": role,
            "shader": "0x%08X" % Reader(scene.rcol.chunks[matds[0]], 12, "MATD").u32() if matds else None,
            "states": len(m.states), 
            "editable": "none" if _locked(scene, m) else "vertices" if _fixed(scene, m) else "full"})
    out = {"type": "MLOD" if scene.modl is None else "MODL", "lod": lod, "groups": groups}
    if scene.modl is not None:
        out["lods"] = [{"lod": e["lod"], "shadow": e["shadow"], "embedded": isinstance(e["target"], int),
                        "key": str(e["target"]) if isinstance(e["target"], Key) else None,
                        "min_z": e["min_z"], "max_z": e["max_z"]} for e in scene.lods()]
    return out


def to_doc(data, key, lod=None):
    scene = _Scene(data)
    chunk, lod = scene.select(lod)
    return meshdoc.new("object", key, [_group(scene, m) for m in scene.mlods[chunk]], lod=lod)


def from_doc(data, doc, lod=None):
    meshdoc.validate(doc)
    if doc.get("kind") != "object" or doc.get("state") is not None:
        raise S4Error("BAD_VALUE", "the mesh is not the base geometry of an object")
    scene = _Scene(data)
    meshes = scene.mlods[scene.select(lod)[0]]
    edits = []
    for g in doc["groups"]:
        if g["index"] >= len(meshes):
            raise S4Error("ITEM_NOT_FOUND", "the resource does not have that group", group=g["index"], groups=len(meshes))
        m = meshes[g["index"]]
        old = _group(scene, m)
        n = len(old["positions"]) // 3
        in_place = len(g["positions"]) // 3 == n and g["triangles"] == old["triangles"]
        if in_place:  # vertex by vertex, also those that do not appear in any base triangle
            every = list(range(n))
            same = meshdoc.same_geometry(dict(old, triangles=every), dict(g, triangles=every))
        else:
            same = meshdoc.same_geometry(old, g)
        if same:
            continue
        reason = _locked(scene, m)
        if reason:
            raise S4Error("UNSUPPORTED", f"group {m.index} cannot be edited: {reason}", group=m.index)
        reason = None if in_place else _fixed(scene, m)
        if reason:
            raise S4Error("UNSUPPORTED", f"group {m.index} does not allow topology changes: {reason}. In this "
                          "mesh you can only move vertices or change UVs, normals, colors and weights",
                          group=m.index)
        edits.append((m, old, g, in_place))
    if not edits:
        return data, []

    pending = {m: _encode(scene, m, old, g, in_place) for m, old, g, in_place in edits}
    _fit_positions(scene, pending)
    _fit_uvs(scene, pending)
    _write(scene, pending)
    changes = [{"group": m.index, "vertices": [len(old["positions"]) // 3, len(g["positions"]) // 3],
                "triangles": [len(old["triangles"]) // 3, len(g["triangles"]) // 3]} for m, old, g, _ in edits]
    return scene.rcol.pack(), changes


# ---- writing


class _Pending:
    """Vertices of a mesh that is going to be rewritten.

    `records` are the bytes; `positions` and `uvs` go separately as floats because their encoding depends
    on the scale, which is not decided until knowing which meshes share it.
    """

    def __init__(self, scene, m):
        self.stride, self.elements = scene.layout(m)
        self.records = bytearray(scene.records(m))
        self.positions = _positions(scene, m, self.records, self.stride, self.elements[POSITION, 0])
        scales = scene.uv_scales(m)
        self.uvs = [_uvs(scales, i, self.records, self.stride, e)
                    for i, e in enumerate(_layers(self.elements, UV))]
        fmt, off = self.elements[POSITION, 0]
        self.w = struct.unpack_from("<H", self.records, off + 6)[0] if fmt == SHORT4 and self.records else 0
        self.edited = False
        self.triangles = None  # new base indices; None if the topology does not change


def _byte(x):
    return 0 if x < 0 else 255 if x > 255 else int(x + 0.5)


def _quads(flat, width, convert):
    return [tuple(map(convert, flat[i:i + width])) for i in range(0, len(flat), width)]


def _weights(scene, m, g, n):
    """(bone indices, weights) per vertex, in bytes."""
    bones = {}
    for i, b in enumerate(m.bones):
        bones.setdefault(f"0x{b:08x}", i)
    names = [b.lower() for b in g["bones"]]
    totals = []
    for v in g["weights"] or [[]] * n:
        total = {}
        for b, x in v:
            if x > 0:
                if names[b] not in bones:
                    raise S4Error("BAD_VALUE", f"group {m.index}: the mesh does not have bone {g['bones'][b]}",
                                  group=m.index, bone=g["bones"][b])
                total[bones[names[b]]] = total.get(bones[names[b]], 0) + x
        totals.append(total)
    empty = sum(1 for t in totals if not t)
    if empty == n and m.bones:
        totals = [{0: 1.0}] * n
    elif empty:
        raise S4Error("BAD_VALUE", f"group {m.index}: there are {empty} vertices without weight", group=m.index, vertices=empty)
    indices, weights = [], []
    for total in totals:
        top = sorted(total.items(), key=lambda p: -p[1])[:4]
        size = sum(x for _, x in top)
        values = [_byte(x * 255 / size) for _, x in top]
        values[0] += 255 - sum(values)
        pad = [0] * (4 - len(top))
        indices.append(tuple([b for b, _ in top] + pad))
        weights.append(tuple(values + pad))
    return indices, weights


def _encode(scene, m, old, g, in_place):
    """New vertices of an edited mesh: those of the document and after them those of states not in it.

    With `in_place` the topology does not change and neither the IBUF nor the states are touched.
    """
    p = _Pending(scene, m)
    stride, elements = p.stride, p.elements
    n, n_old = len(g["positions"]) // 3, len(old["positions"]) // 3
    states = len(p.positions) - n_old
    if not n or not g["triangles"]:
        raise S4Error("BAD_VALUE", f"group {m.index}: cannot be left empty", group=m.index)
    if n + states > 65535:
        raise S4Error("BAD_VALUE", f"group {m.index}: more than 65535 vertices", group=m.index, vertices=n + states)

    # each new vertex starts from the bytes of the original at its same position, so what is not edited is kept
    base = p.records[:n_old * stride]
    if not base:
        base = bytearray(stride)
    last = base[-stride:]
    base = base[:n * stride] + last * max(0, n - len(base) // stride)
    state_positions = p.positions[n_old:]
    state_uvs = [layer[n_old:] for layer in p.uvs]
    p.records = base + p.records[n_old * stride:]
    p.positions = _quads(g["positions"], 3, float) + state_positions

    if p.uvs and not g["uvs"]:
        raise S4Error("BAD_VALUE", f"group {m.index}: the UVs are missing", group=m.index)
    color_elements = _layers(elements, COLOR)
    if len(g["uvs"]) > len(p.uvs) or len(g["colors"]) > len(color_elements):
        raise S4Error("UNSUPPORTED", f"group {m.index}: the mesh does not allow more UV or color layers",
                      group=m.index, uvs=len(p.uvs), colors=len(color_elements))
    p.uvs = [_quads(g["uvs"][i if i < len(g["uvs"]) else 0], 2, float) + state_uvs[i] for i in range(len(p.uvs))]
    for i, element in enumerate(color_elements):
        if i < len(g["colors"]):
            values = _quads(g["colors"][i], 4, lambda x: _byte(x * 255))
        else:
            common = collections.Counter(_quads(old["colors"][i], 4, lambda x: _byte(x * 255))).most_common(1)
            values = [common[0][0] if common else (255,) * 4] * n
        _put(p.records, stride, element, values)

    needs_normals = (NORMAL, 0) in elements or (TANGENT, 0) in elements
    if needs_normals and g.get("normals") is None:
        raise S4Error("BAD_VALUE", f"group {m.index}: the normals are missing", group=m.index)
    if (NORMAL, 0) in elements:
        element = elements[NORMAL, 0]
        if element[0] == UBYTE4N:
            values = [v + (128,) for v in _quads(g["normals"], 3, lambda x: _byte(x * 127 + 128))]
        else:
            values = _quads(g["normals"], 3, float)
        _put(p.records, stride, element, values)
    if (TANGENT, 0) in elements:
        t = meshdoc.tangents(g)
        loose = set(range(n)).difference(g["triangles"])  # only of states: its tangent comes from them
        if loose and in_place:
            states = [i for s in m.states for i in scene.triangles(m, s["si"], s["pc"])]
            other = meshdoc.tangents(dict(g, triangles=states))
            for i in loose:
                t[4 * i:4 * i + 4] = other[4 * i:4 * i + 4]
        # the game stores the sign the other way round from `meshdoc.tangents`
        values = [tuple(_byte(x * 127 + 128) for x in t[i:i + 3]) + (1 if t[i + 3] > 0 else 255,)
                  for i in range(0, len(t), 4)]
        _put(p.records, stride, elements[TANGENT, 0], values)
    if (BONES, 0) in elements and (WEIGHTS, 0) in elements:
        indices, weights = _weights(scene, m, g, n)
        _put(p.records, stride, elements[BONES, 0], indices)
        _put(p.records, stride, elements[WEIGHTS, 0], weights)
    p.edited = True
    p.triangles = None if in_place else g["triangles"]
    return p


def _set_floats(scene, matd, name, first, values):
    offset = scene.matd_params(matd)[name][0] + 4 * first
    c = bytearray(scene.rcol.chunks[matd])
    struct.pack_into(f"<{len(values)}f", c, offset, *values)
    scene.rcol.chunks[matd] = bytes(c)
    del scene._matds[matd]


def _f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _fit_positions(scene, pending):
    """Encodes the positions; if they do not fit, changes `posScale` and `w` in all the meshes that share it."""
    groups = {}
    for m, p in pending.items():
        if p.elements[POSITION, 0][0] == FLOAT3:
            _put(p.records, p.stride, p.elements[POSITION, 0], p.positions)
        else:
            groups.setdefault(scene.rcol.resolve(m.scale), []).append(m)
    for scale_chunk, edited in groups.items():
        def fits(m):
            p = pending[m]
            factor = (p.w,) * 3 if p.w > 1 else tuple(1 / s if s else 0 for s in scene.pos_scale(m) or (0,) * 3)
            if not all(factor):
                return False
            return all(-32768.5 < x * factor[i] < 32767.5 for v in p.positions for i, x in enumerate(v))

        rescale = not all(fits(m) for m in edited)
        if rescale:
            if not isinstance(scale_chunk, int) or scene.pos_scale(edited[0]) is None:
                raise S4Error("UNSUPPORTED", "mesh: the positions do not fit and there is no scale to change")
            for m in scene.meshes:
                if (m not in pending and scene.rcol.resolve(m.scale) == scale_chunk
                        and scene.layout(m)[1][POSITION, 0][0] == SHORT4):
                    pending[m] = _Pending(scene, m)
                    edited.append(m)
            largest = max(abs(x) for m in edited for v in pending[m].positions for x in v)
            scale = _f32(largest / 32767)
            _set_floats(scene, scale_chunk, POS_SCALE, 0, (scale,) * 3)
            w = min(65535, int(1 / scale))
        for m in edited:
            p = pending[m]
            if rescale:
                p.w = w
            if p.w > 1:
                factor = (p.w,) * 3
            else:
                factor = tuple(1 / s for s in scene.pos_scale(m))
            fx, fy, fz = factor
            values = [(max(-32768, min(32767, round(x * fx))), max(-32768, min(32767, round(y * fy))),
                       max(-32768, min(32767, round(z * fz))), p.w) for x, y, z in p.positions]
            _put(p.records, p.stride, p.elements[POSITION, 0], values)


def _fit_uvs(scene, pending):
    """Encodes the UVs; if they do not fit, changes `uvScales` and re-encodes the meshes that use the same material."""
    done = set()
    for m in list(pending):
        if m in done:
            continue
        # meshes and MATDs joined by the material, directly or indirectly
        matds, external = scene.materials(m)
        matds, users, grown = set(matds), [m], True
        while grown:
            grown = False
            for o in scene.meshes:
                found, has_external = scene.materials(o)
                if o not in users and matds.intersection(found):
                    users.append(o)
                    matds.update(found)
                    external = external or has_external
                    grown = True
        done.update(users)
        edited = [u for u in users if u in pending]
        scales = scene.uv_scales(m)
        largest = {}  # pair of uvScales -> max |uv| that does not fit in it
        for u in edited:
            p = pending[u]
            own = scene.uv_scales(u)
            for i, element in enumerate(_layers(p.elements, UV)):
                if element[0] == SHORT2:
                    su, sv = _uv_scale(own, i)
                    if not all(-32768.5 < a / su < 32767.5 and -32768.5 < b / sv < 32767.5 for a, b in p.uvs[i]):
                        largest[_uv_slot(own, i)] = 0.0
        if largest:
            present = {tuple(scene.matd_params(i)[UV_SCALES][1]) for i in matds
                       if UV_SCALES in scene.matd_params(i)}
            if external or len(present) != 1 or len(next(iter(present))) != 4:
                raise S4Error("UNSUPPORTED", "mesh: the UVs do not fit and the material scale cannot be changed",
                              group=m.index)
            for u in users:
                if u not in pending:
                    pending[u] = _Pending(scene, u)
            for u in users:
                for i, layer in enumerate(pending[u].uvs):
                    slot = _uv_slot(scales, i)
                    if slot in largest:
                        largest[slot] = max([largest[slot]] + [abs(x) for v in layer for x in v])
            for slot, value in largest.items():
                for i in matds:
                    if UV_SCALES in scene.matd_params(i):
                        _set_floats(scene, i, UV_SCALES, slot, (_f32(value / 32767),) * 2)
            edited = users
        for u in edited:
            p = pending[u]
            own = scene.uv_scales(u)
            for i, element in enumerate(_layers(p.elements, UV)):
                if element[0] == FLOAT2:
                    _put(p.records, p.stride, element, p.uvs[i])
                else:
                    su, sv = _uv_scale(own, i)
                    _put(p.records, p.stride, element,
                         [(max(-32768, min(32767, round(a / su))), max(-32768, min(32767, round(b / sv))))
                          for a, b in p.uvs[i]])


def _patch(chunks, i, offset, fmt, *values):
    c = bytearray(chunks[i])
    struct.pack_into(fmt, c, offset, *values)
    chunks[i] = bytes(c)


def _write(scene, pending):
    """Places the new buffers and fixes offsets, indices, bounds and swizzle info."""
    chunks = scene.rcol.chunks
    vbufs, ibufs = {}, {}
    for m in scene.meshes:
        vbufs.setdefault(scene.vbuf(m), []).append(m)
        ibufs.setdefault(scene.chunk(m.ibuf, "IBUF"), []).append(m)

    for vbuf, users in vbufs.items():
        if not any(m in pending for m in users):
            continue
        swizzle, segments = scene.segments(vbuf)
        old = chunks[vbuf]
        by_pos = {m.so: m for m in users if m in pending}
        if len(by_pos) != sum(1 for m in users if m in pending):
            raise S4Error("UNSUPPORTED", "mesh: two meshes share their vertices")
        parts, pos, moved, end = [old[:16]], 0, {}, 0
        for at, stride, count, start in sorted(segments, key=lambda s: s[3]):
            if start != end:
                raise S4Error("UNSUPPORTED", "mesh: the swizzle info does not cover the VBUF continuously")
            end = start + stride * count
            m = by_pos.get(start)
            body = bytes(pending[m].records) if m else old[16 + start:16 + end]
            if m and (stride != pending[m].stride or count != scene.total_vertices(m)):
                raise S4Error("UNSUPPORTED", "mesh: the swizzle info does not match the mesh")
            moved[start] = pos
            _patch(chunks, swizzle, at + 4, "<II", len(body) // stride, pos)
            parts.append(body)
            pos += len(body)
        parts.append(old[16 + end:])
        chunks[vbuf] = b"".join(parts)
        for m in users:
            if m.so not in moved:
                raise S4Error("UNSUPPORTED", "mesh: a mesh does not match the swizzle info")
            _patch(chunks, m.chunk, m.at["so"], "<I", moved[m.so])

    for ibuf, users in ibufs.items():
        edited = sorted((m for m in users if m in pending and pending[m].triangles is not None), key=lambda m: m.si)
        if not edited:
            continue
        old = scene.indices(ibuf)
        values, done, shifts = [], 0, []
        for m in edited:
            p = pending[m]
            # the base goes first; after it, the state indices, which advance by as much as the vertices grow
            delta = len(p.positions) - scene.total_vertices(m)
            end = m.si + 3 * m.pc
            _, last = _index_range(m)
            rest = list(old[end:last])
            for k in {k for s in m.states if s["pc"] for k in range(s["si"] - end, s["si"] - end + 3 * s["pc"])}:
                rest[k] += delta
            values += old[done:m.si]
            values += p.triangles
            values += rest
            done = last
            shifts.append((end, len(p.triangles) - 3 * m.pc))
        values += old[done:]

        flags = struct.unpack_from("<I", chunks[ibuf], 8)[0]
        code, mask = ("I", 0xFFFFFFFF) if flags & 2 else ("H", 0xFFFF)
        if flags & 1:
            stored = [(b - a) & mask for a, b in zip([0] + values, values)]
        else:
            stored = values
        chunks[ibuf] = chunks[ibuf][:16] + struct.pack(f"<{len(stored)}{code}", *stored)

        def moved_index(si):
            return si + sum(d for end, d in shifts if si >= end)

        for m in users:
            _patch(chunks, m.chunk, m.at["so"] + 8, "<I", moved_index(m.si))
            for s in m.states:
                if s["pc"]:
                    _patch(chunks, m.chunk, s["at"] + 4, "<I", moved_index(s["si"]))

    for m, p in pending.items():
        if not p.edited:  # only re-encoded due to a scale change
            continue
        if p.triangles is not None:
            delta = len(p.positions) - scene.total_vertices(m)
            _patch(chunks, m.chunk, m.at["so"] + 16, "<II", m.vc + delta, len(p.triangles) // 3)
            for s in m.states:
                if s["pc"]:
                    _patch(chunks, m.chunk, s["at"] + 8, "<I", s["mvi"] + delta)
        _write_bounds(scene, m, p)


def _write_bounds(scene, m, p):
    chunks = scene.rcol.chunks
    # from the written bytes, so they match what the game will read
    points = _positions(scene, m, p.records, p.stride, p.elements[POSITION, 0])
    box = _bounds(points)
    _patch(chunks, m.chunk, m.at["bounds"], "<6f", *box)
    if "bone_bounds" in m.at and (BONES, 0) in p.elements and (WEIGHTS, 0) in p.elements:
        per_bone = {}
        for point, index, weight in zip(points, _column(p.records, p.stride, p.elements[BONES, 0]),
                                        _column(p.records, p.stride, p.elements[WEIGHTS, 0])):
            for b, w in zip(index, weight):
                if w:
                    per_bone.setdefault(b, []).append(point)
        for b, found in per_bone.items():
            if b < len(m.bones):
                _patch(chunks, m.chunk, m.at["bone_bounds"] + 24 * b, "<6f", *_bounds(found))
    if scene.modl is not None:
        old = struct.unpack_from("<6f", chunks[scene.modl], 12)
        new = tuple(map(min, old[:3], box[:3])) + tuple(map(max, old[3:], box[3:]))
        if new != old:
            _patch(chunks, scene.modl, 12, "<6f", *new)

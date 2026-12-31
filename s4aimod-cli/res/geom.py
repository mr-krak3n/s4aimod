"""CAS meshes (clothing, hair, bodies): GEOM resource ↔ neutral mesh.

Format and rules in `.claude/docs/knowledge/knowledge-meshes.md`. A GEOM has a single group (index 0).
"""

import collections
import struct

from ..core.binary import Reader
from ..core.errors import S4Error
from . import meshdoc
from .rcol import Rcol

POSITION, NORMAL, UV, BONES, WEIGHTS, TANGENT, COLOR, VERTEX_ID = 1, 2, 3, 4, 5, 6, 7, 10
# (usage, type, bytes) -> struct format
FORMATS = {(POSITION, 1, 12): "3f", (NORMAL, 1, 12): "3f", (UV, 1, 8): "2f", (BONES, 2, 4): "4B",
           (WEIGHTS, 2, 4): "4B", (TANGENT, 1, 12): "3f", (COLOR, 3, 4): "4B", (VERTEX_ID, 4, 4): "I"}
# version -> (whether there are union seams, bytes per slot ray, bytes after the bones)
TAILS = {0xC: (False, 63, 0), 0xD: (True, 63, 0), 0xE: (True, 66, 0), 0xF: (True, 66, 4)}


class _Geom:
    """Split-up GEOM. `rows` are the vertices: a flat tuple with all the fields in a row."""

    def __init__(self, data):
        self.rcol = Rcol.parse(data)
        if len(self.rcol.chunks) != 1 or self.rcol.chunks[0][:4] != b"GEOM":
            raise S4Error("UNSUPPORTED", "not a single-block GEOM")
        self.chunk = c = self.rcol.chunks[0]
        r = Reader(c, 4, "GEOM")
        self.version, key_offset, key_size, shader = r.unpack("4I")
        if self.version not in TAILS:
            raise S4Error("UNSUPPORTED", "unsupported GEOM version", version=self.version)
        if shader:
            r.take(r.u32())
        r.take(8)  # merge group and order
        self.count_at = r.pos
        n, n_formats = r.unpack("2I")

        self.fields = {}  # usage -> position of each layer within the row
        codes, width = [], 0
        for _ in range(n_formats):
            fmt = r.unpack("IIB")
            if fmt not in FORMATS or (fmt[0] in self.fields and fmt[0] not in (UV, COLOR)):
                raise S4Error("UNSUPPORTED", "GEOM: unsupported vertex format", format=list(fmt))
            code = FORMATS[fmt]
            self.fields.setdefault(fmt[0], []).append(width)
            width += int(code[:-1] or 1)
            codes.append(code)
        if POSITION not in self.fields or (BONES in self.fields) != (WEIGHTS in self.fields):
            raise S4Error("UNSUPPORTED", "GEOM: vertices without position, or with bones without weights or the reverse")
        self.vertex = struct.Struct("<" + "".join(codes))
        self.head_size = r.pos
        self.rows = list(self.vertex.iter_unpack(r.take(n * self.vertex.size)))

        submeshes, index_size = r.unpack("IB")
        if submeshes != 1 or index_size != 2:
            raise S4Error("UNSUPPORTED", "GEOM: several submeshes or indexes that are not 16-bit",
                          submeshes=submeshes, index_size=index_size)
        count = r.u32()
        self.triangles = list(struct.unpack(f"<{count}H", r.take(2 * count)))
        if count % 3 or (count and max(self.triangles) >= n):
            raise S4Error("BAD_FORMAT", "GEOM: invalid triangles")
        self._tail(r)
        if r.pos != 12 + key_offset or r.pos + key_size != len(c):
            raise S4Error("BAD_FORMAT", "GEOM: the key list is not where the header says")
        self.keys = c[r.pos:]

    def _tail(self, r):
        """Walks the tail, which is kept as is except for the UV seams."""
        start = r.pos
        has_joins, ray_size, extra = TAILS[self.version]
        self.seams = []  # (vertex, position of its UVs within the tail, how many)
        for _ in range(r.u32()):
            vertex, m = r.unpack("2I")
            if vertex >= len(self.rows):
                raise S4Error("BAD_FORMAT", "GEOM: seam of a vertex that does not exist", vertex=vertex)
            self.seams.append((vertex, r.pos - start, m))
            r.take(8 * m)
        self.joins = r.u32() if has_joins else 0
        r.take(6 * self.joins)
        self.rays = r.u32()
        r.take(ray_size * self.rays)
        n = r.u32()
        self.bones = [f"0x{h:08X}" for h in struct.unpack(f"<{n}I", r.take(4 * n))]
        r.take(extra)
        self.tail = r.data[start:r.pos]

    def flat(self, rows, usage, layer, width):
        at = self.fields[usage][layer]
        return [x for row in rows for x in row[at:at + width]]

    def weights(self, row):
        """{bone position: weight in bytes} of a vertex."""
        i, w = self.fields[BONES][0], self.fields[WEIGHTS][0]
        out = {}
        for bone, x in zip(row[i:i + 4], row[w:w + 4]):
            if x:
                if bone >= len(self.bones):
                    raise S4Error("BAD_FORMAT", "GEOM: weight of a bone that is not in the list", bone=bone)
                out[bone] = out.get(bone, 0) + x
        return out

    def group(self):
        rows = self.rows
        return {
            "index": 0, "name": "geom",
            "positions": self.flat(rows, POSITION, 0, 3),
            "normals": self.flat(rows, NORMAL, 0, 3) if NORMAL in self.fields else None,
            "uvs": [self.flat(rows, UV, i, 2) for i in range(len(self.fields.get(UV, ())))],
            "colors": [[x / 255 for x in self.flat(rows, COLOR, i, 4)]
                       for i in range(len(self.fields.get(COLOR, ())))],
            "bones": list(self.bones),
            "weights": [[[b, x / 255] for b, x in self.weights(row).items()] for row in rows]
                       if WEIGHTS in self.fields else None,
            "triangles": list(self.triangles),
        }


def info(data, lod=None):
    geom = _Geom(data)
    g = geom.group()
    return {"version": geom.version, "groups": [{
        "index": 0, "name": g["name"], "vertices": len(geom.rows), "triangles": len(geom.triangles) // 3,
        "uvs": len(g["uvs"]), "colors": len(g["colors"]), "bones": len(g["bones"]),
        "bounds": list(meshdoc.bounds(g["positions"])),
        "editable": "vertices" if geom.seams or geom.joins or geom.rays else "full"}]}


def to_doc(data, key, lod=None):
    return meshdoc.new("cas", key, [_Geom(data).group()])


def from_doc(data, doc, lod=None):
    meshdoc.validate(doc)
    if doc.get("kind") != "cas" or doc.get("state") is not None:
        raise S4Error("BAD_VALUE", "the mesh is not a CAS mesh")
    for g in doc["groups"]:
        if g["index"]:
            raise S4Error("ITEM_NOT_FOUND", "the resource does not have that group", group=g["index"], groups=1)
    if not doc["groups"]:
        return data, []
    geom = _Geom(data)
    old, new = geom.group(), doc["groups"][0]
    if meshdoc.same_geometry(old, new):
        return data, []
    change = {"group": 0, "vertices": [len(geom.rows), len(new["positions"]) // 3],
              "triangles": [len(geom.triangles) // 3, len(new["triangles"]) // 3]}
    return _encode(geom, old, new), [change]


# ---- writing


def _encode(geom, old, g):
    """New resource with the geometry of group `g`; `old` is the original group of `geom`."""
    n = len(g["positions"]) // 3
    _check(geom, g, n)
    if (n != len(geom.rows) or g["triangles"] != geom.triangles) and (geom.seams or geom.joins or geom.rays):
        raise S4Error("UNSUPPORTED", "this mesh has seams or slot rays that point to its vertices: "
                      "you can only move vertices and change UVs, colors and weights, without adding or removing "
                      "vertices or triangles",
                      uv_seams=len(geom.seams), join_seams=geom.joins, slot_rays=geom.rays)

    # each vertex starts from the row of an original one, so what is not edited is kept (identifier included)
    source = _sources(geom, g, n)
    rows = [list(geom.rows[s]) for s in source]
    try:
        _put(geom, rows, POSITION, 0, 3, g["positions"], 1e-6)
        if NORMAL in geom.fields:
            _put(geom, rows, NORMAL, 0, 3, g["normals"], 1e-3)
        for i in range(len(geom.fields.get(UV, ()))):
            _put(geom, rows, UV, i, 2, g["uvs"][i if i < len(g["uvs"]) else 0], 1e-6)
        _put_colors(geom, rows, g, len(source))
        if WEIGHTS in geom.fields:
            _put_weights(geom, rows, g)
        if TANGENT in geom.fields:
            _put_tangents(geom, rows, old, g["triangles"], source)
        vertices = b"".join([geom.vertex.pack(*row) for row in rows])
    except (OverflowError, struct.error):
        raise S4Error("BAD_VALUE", "mesh: a value does not fit in the resource format") from None

    head = bytearray(geom.chunk[:geom.head_size])
    struct.pack_into("<I", head, geom.count_at, n)
    triangles = g["triangles"]
    body = (vertices + struct.pack("<IBI", 1, 2, len(triangles)) + struct.pack(f"<{len(triangles)}H", *triangles)
            + _seams(geom, rows))
    struct.pack_into("<I", head, 8, len(head) + len(body) - 12)
    geom.rcol.chunks[0] = bytes(head) + body + geom.keys
    return geom.rcol.pack()


def _check(geom, g, n):
    if not n or not g["triangles"]:
        raise S4Error("BAD_VALUE", "group 0: cannot be left empty", group=0)
    if n > 65535:
        raise S4Error("BAD_VALUE", "group 0: more than 65535 vertices", group=0, vertices=n)
    if NORMAL in geom.fields and g.get("normals") is None:
        raise S4Error("BAD_VALUE", "group 0: the normals are missing", group=0)
    uvs, colors = len(geom.fields.get(UV, ())), len(geom.fields.get(COLOR, ()))
    if uvs and not g["uvs"]:
        raise S4Error("BAD_VALUE", "group 0: the UVs are missing", group=0)
    if len(g["uvs"]) > uvs or len(g["colors"]) > colors:
        raise S4Error("UNSUPPORTED", "group 0: the mesh does not allow more UV or color layers",
                      group=0, uvs=uvs, colors=colors)


def _sources(geom, g, n):
    """For each new vertex, the original it comes from."""
    n_old = len(geom.rows)
    if n == n_old:
        return range(n)
    if not n_old:
        raise S4Error("UNSUPPORTED", "GEOM: the original mesh has no vertices")

    p = geom.fields[POSITION][0]
    uv = geom.fields[UV][0] if UV in geom.fields else None

    def key(position, coords):
        return tuple(round(x, 5) for x in position), tuple(round(x, 5) for x in coords)

    exact, near = {}, {}
    for i, row in enumerate(geom.rows):
        k = key(row[p:p + 3], row[uv:uv + 2] if uv is not None else ())
        exact.setdefault(k, []).append(i)
        near.setdefault(k[0], []).append(i)
    source = [None] * n
    for v in range(n):
        k = key(g["positions"][3 * v:3 * v + 3], g["uvs"][0][2 * v:2 * v + 2] if uv is not None else ())
        same = exact.get(k) or near.get(k[0])
        if same:
            source[v] = v if v in same else same[0]
    used = set(source)
    for v in range(min(n, n_old)):  # moved vertex: the one at its same position in the list, if free
        if source[v] is None and v not in used:
            source[v] = v

    # new vertex: that of a neighbor
    neighbours = collections.defaultdict(list)
    t = g["triangles"]
    for i in range(0, len(t), 3):
        a, b, c = t[i:i + 3]
        neighbours[a] += b, c
        neighbours[b] += a, c
        neighbours[c] += a, b
    queue = [v for v in range(n) if source[v] is not None]
    for v in queue:  # the list grows while being walked
        for w in neighbours[v]:
            if source[w] is None:
                source[w] = source[v]
                queue.append(w)
    return [0 if s is None else s for s in source]


def _put(geom, rows, usage, layer, width, values, tolerance):
    """Writes a field into the rows; if it hardly changes, the original bytes are kept."""
    at = geom.fields[usage][layer]
    for v, row in enumerate(rows):
        new = values[width * v:width * v + width]
        if any(abs(a - b) > tolerance for a, b in zip(row[at:at + width], new)):
            row[at:at + width] = new


def _put_colors(geom, rows, g, n):
    for i, at in enumerate(geom.fields.get(COLOR, ())):
        if i < len(g["colors"]):
            values = g["colors"][i]
            for v, row in enumerate(rows):
                row[at:at + 4] = [0 if x < 0 else 255 if x > 1 else int(x * 255 + 0.5)
                                  for x in values[4 * v:4 * v + 4]]
        else:
            common = collections.Counter(row[at:at + 4] for row in geom.rows).most_common(1)[0][0]
            for row in rows:
                row[at:at + 4] = common


def _put_weights(geom, rows, g):
    known = {}
    for i, b in enumerate(geom.bones):
        known.setdefault(b.lower(), i)
    names = [b.lower() for b in g["bones"]]
    totals = []
    for pairs in g["weights"] or [[]] * len(rows):
        total = {}
        for b, x in pairs:
            if x > 0:
                if names[b] not in known:
                    raise S4Error("BAD_VALUE", f"group 0: the mesh does not have bone {g['bones'][b]}",
                                  group=0, bone=g["bones"][b])
                total[known[names[b]]] = total.get(known[names[b]], 0) + x
        totals.append(total)
    empty = sum(1 for t in totals if not t)
    if empty == len(rows) and geom.bones:
        totals = [{0: 1.0}] * len(rows)
    elif empty:
        raise S4Error("BAD_VALUE", f"group 0: there are {empty} vertices without weight", group=0, vertices=empty)

    bi, wi = geom.fields[BONES][0], geom.fields[WEIGHTS][0]
    for row, total in zip(rows, totals):
        before = {}
        for b, x in geom.weights(row).items():
            name = known[geom.bones[b].lower()]
            before[name] = before.get(name, 0) + x / 255
        if before.keys() == total.keys() and all(abs(before[b] - total[b]) < 1e-3 for b in total):
            continue
        indices, weights = _quantize(total)
        row[bi:bi + 4] = indices
        row[wi:wi + 4] = weights


def _quantize(total):
    """The 4 highest-weight bones, in bytes that add up to 255 and from largest to smallest."""
    top = sorted(total.items(), key=lambda p: -p[1])[:4]
    size = sum(x for _, x in top)
    exact = [x * 255 / size for _, x in top]
    values = [int(x) for x in exact]
    for i in sorted(range(len(top)), key=lambda i: values[i] - exact[i])[:255 - sum(values)]:
        values[i] += 1
    pad = [0] * (4 - len(top))
    return [b for b, _ in top] + pad, values + pad


def _put_tangents(geom, rows, old, triangles, source):
    """Recomputes only the tangents that change with the edit; the rest remain the original ones."""
    new = {"positions": geom.flat(rows, POSITION, 0, 3), "triangles": triangles,
           "normals": geom.flat(rows, NORMAL, 0, 3) if NORMAL in geom.fields else None,
           "uvs": [geom.flat(rows, UV, 0, 2)] if UV in geom.fields else []}
    before, after = meshdoc.tangents(old), meshdoc.tangents(new)
    at = geom.fields[TANGENT][0]
    for v, (row, s) in enumerate(zip(rows, source)):
        t = after[4 * v:4 * v + 3]
        if any(abs(a - b) > 1e-4 for a, b in zip(t, before[4 * s:4 * s + 3])):
            row[at:at + 3] = t


def _seams(geom, rows):
    """The tail, with the UV seams up to date.

    Each seam lists, for the vertices at the position of its own, (|u|, v) of the second UV
    layer. The entries that match a vertex whose UVs have changed are updated; a few do not
    correspond to any vertex and stay as they are.
    """
    if not geom.seams or len(geom.fields.get(UV, ())) < 2:
        return geom.tail
    uv, p = geom.fields[UV][1], geom.fields[POSITION][0]
    changed = {i for i, (a, b) in enumerate(zip(geom.rows, rows)) if list(a[uv:uv + 2]) != b[uv:uv + 2]}
    if not changed:
        return geom.tail

    together = collections.defaultdict(list)
    for i, row in enumerate(geom.rows):
        together[row[p:p + 3]].append(i)
    tail = bytearray(geom.tail)
    for vertex, offset, m in geom.seams:
        here = together[geom.rows[vertex][p:p + 3]]
        if changed.isdisjoint(here):
            continue
        seen = collections.Counter()
        for k in range(m):
            u, v = struct.unpack_from("<2f", tail, offset + 8 * k)
            distance = [(max(abs(abs(geom.rows[j][uv]) - u), abs(geom.rows[j][uv + 1] - v)), j) for j in here]
            best = min(distance)[0]
            if best > 2e-3:
                continue
            # vertices with the same UVs: the repeated entries are shared among them in turn
            matches = tuple(j for d, j in distance if d - best < 1e-6)
            j = matches[seen[matches] % len(matches)]
            seen[matches] += 1
            if j in changed:
                struct.pack_into("<2f", tail, offset + 8 * k, abs(rows[j][uv]), rows[j][uv + 1])
    return bytes(tail)

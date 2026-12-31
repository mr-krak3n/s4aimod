"""From a `preview.Figure` to the document that `blender.fbx` converts into FBX, with its textures as PNG.

Coordinates, units and UVs stay as in the game: the Blender script converts them.
"""

import itertools

from . import bake, paint, preview


def _unique(name, taken):
    """`name` or, if already in `taken`, `name.001`, `name.002`…"""
    out, n = name, 0
    while out in taken:
        n += 1
        out = f"{name}.{n:03}"
    taken.add(out)
    return out


def _flat(rows):
    return list(itertools.chain.from_iterable(rows))


def _weights(weights, bones):
    """[[bone index, weight]] of a vertex, with the weights adding up to 1."""
    out = {}
    for name, w in weights:
        if w > 0 and name in bones:
            out[bones[name]] = out.get(bones[name], 0.0) + w
    total = sum(out.values())
    return [[bone, w / total] for bone, w in out.items()]


def _skinned(mesh, bones):
    """The weights of each vertex. Those that only depend on bones the skeleton does not have (in some werewolf
    heads) take those of the nearest one, so they do not lag behind when moving the sim."""
    out = [_weights(w, bones) for w in mesh.weights]
    good = [(p, w) for p, w in zip(mesh.positions, out) if w]
    if good:
        for i, w in enumerate(out):
            if not w:
                x, y, z = mesh.positions[i]
                out[i] = min(good, key=lambda g: (g[0][0] - x) ** 2 + (g[0][1] - y) ** 2 + (g[0][2] - z) ** 2)[1]
    return out


def build(name, fig):
    """(document, {image name: PNG}). Surfaces that come from the same image share a material."""
    # some unseen parts carry a three-vertex filler mesh, far from the body
    surfaces = [s for s in fig.surfaces if len(s.positions) > 3]
    bones = {j.name: i for i, j in enumerate(fig.joints)}
    taken = set()
    skeleton = [{"name": _unique(j.label or f"0x{j.name:08X}", taken), "parent": j.parent, "matrix": list(j.matrix)}
                for j in fig.joints]

    groups = {}                                     # image or flat color -> surfaces
    for s in surfaces:
        key = s.image if s.image is not None else tuple(s.paint(0, 0)[:3])
        groups.setdefault(key, []).append(s)
    materials, images, of, taken = [], {}, {}, set()
    for key, group in groups.items():
        image = group[0].image
        label = _unique("skin" if isinstance(image, paint.Skin) else group[0].name.lower(), taken)
        material = {"name": label, "image": None, "alpha": False, "color": [1.0, 1.0, 1.0]}
        if image is None:
            material["color"] = [v / 255 for v in key]
        else:
            material["image"] = label + ".png"
        blocks = {}                                 # the visible ones, according to the image size
        for kind, source in [("image", image)] * (image is not None) + list((group[0].maps or {}).items()):
            size = source.width, source.height
            if size not in blocks:
                blocks[size] = bake.used(source, [(s.mesh.uv, s.mesh.triangles) for s in group])
            rows, alpha = bake.bake(source, blocks[size])
            if kind == "image":
                material["alpha"] = alpha
            elif kind == "emission" and not any(map(any, rows)):
                continue                            # the light falls where there is no mesh
            else:
                material[kind] = f"{label}_{kind}.png"
            images[material[kind]] = preview.png(rows, alpha)
        of.update((id(s), len(materials)) for s in group)
        materials.append(material)

    taken = set()
    meshes = [{"name": _unique(s.name, taken), "material": of[id(s)],
               "positions": _flat(s.positions), "normals": _flat(s.normals), "uv": _flat(s.mesh.uv),
               "triangles": _flat(s.mesh.triangles), "weights": _skinned(s.mesh, bones)}
              for s in surfaces]
    return {"name": name, "bones": skeleton, "materials": materials, "meshes": meshes}, images

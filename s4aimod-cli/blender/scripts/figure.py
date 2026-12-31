"""Runs INSIDE Blender (3.3 to 4.1): a sim's figure -> FBX with skeleton, weights and textures. Does not import s4aimod.

    blender --background ... --python figure.py -- job.json

The job is that of `scene.py`; "input" is the figure's JSON, with its images in the same folder, and "output",
the FBX. The figure comes in game coordinates and UVs (meters, Y up, V down): they are converted only here.
"""

import json
import os
import sys

import bpy
from io_scene_fbx import export_fbx_bin
from mathutils import Matrix, Vector

SHORT = 0.02        # length of a bone with no children on its axis
MINIMUM = 0.002     # Blender deletes zero-length bones


def to_blender(v):
    return Vector((v[0], -v[2], v[1]))


def linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def frame(m):
    """(position, X, Y, Z axes) in Blender of a game bone. Its axis is the game's X and Blender's Y; the
    scale is removed."""
    columns = [to_blender((m[i], m[4 + i], m[8 + i])) for i in range(3)]
    y = columns[0].normalized()
    z = columns[2] - y * columns[2].dot(y)
    z.normalize()
    return to_blender((m[3], m[7], m[11])), y.cross(z), y, z


def make_armature(name, bones):
    """(object, names Blender has given the bones)."""
    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    frames = [frame(b["matrix"]) for b in bones]
    children = [[] for _ in bones]
    for i, b in enumerate(bones):
        if b["parent"] >= 0:
            children[b["parent"]].append(i)
    bpy.ops.object.mode_set(mode="EDIT")
    made = []
    for i, bone in enumerate(bones):
        head, x, y, z = frames[i]
        # up to the child that best follows the axis, measured along it; among equally aligned ones, the farthest
        along = []
        for c in children[i]:
            way = frames[c][0] - head
            if way.length > MINIMUM and way.dot(y) > 0.7 * way.length:
                along.append((round(way.dot(y) / way.length, 2), way.dot(y)))
        eb = data.edit_bones.new(bone["name"])
        eb.head, eb.tail = (0.0, 0.0, 0.0), (0.0, max(MINIMUM, max(along)[1]) if along else SHORT, 0.0)
        eb.matrix = Matrix(((x[0], y[0], z[0], head[0]), (x[1], y[1], z[1], head[1]), (x[2], y[2], z[2], head[2]),
                            (0.0, 0.0, 0.0, 1.0)))
        made.append(eb)
    for eb, bone in zip(made, bones):
        if bone["parent"] >= 0:
            eb.parent = made[bone["parent"]]
    names = [eb.name for eb in made]
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj, names


def make_material(m, folder, images):
    material = bpy.data.materials.new(m["name"])
    material.use_nodes = True
    tree = material.node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    inputs = shader.inputs
    inputs["Metallic"].default_value = 0.0
    inputs["Roughness"].default_value = 0.8
    # in 4.0 it changes name
    shine = "Specular IOR Level" if "Specular IOR Level" in inputs else "Specular"
    inputs[shine].default_value = 0.2

    def texture(name, y, data=True):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.location = (-600, y)
        if name not in images:
            images[name] = bpy.data.images.load(os.path.join(folder, name))
            if data:                                # it is not a color: read as is
                images[name].colorspace_settings.name = "Non-Color"
        node.image = images[name]
        return node

    if m.get("specular"):
        tree.links.new(texture(m["specular"], 0).outputs["Color"], inputs[shine])
    if m.get("roughness"):
        tree.links.new(texture(m["roughness"], -300).outputs["Color"], inputs["Roughness"])
    if m.get("emission"):
        node = texture(m["emission"], -600, False)
        tree.links.new(node.outputs["Color"], inputs["Emission Color" if "Emission Color" in inputs else "Emission"])
        inputs["Emission Strength"].default_value = 1.0
    if m.get("normal"):
        relief = tree.nodes.new("ShaderNodeNormalMap")
        relief.location = (-300, -900)
        tree.links.new(texture(m["normal"], -900).outputs["Color"], relief.inputs["Color"])
        tree.links.new(relief.outputs["Normal"], inputs["Normal"])
    if m["image"] is None:
        inputs["Base Color"].default_value = [linear(c) for c in m["color"]] + [1.0]
        return material
    node = texture(m["image"], 300, False)
    tree.links.new(node.outputs["Color"], inputs["Base Color"])
    if m["alpha"]:
        tree.links.new(node.outputs["Alpha"], inputs["Alpha"])
        material.blend_method = "HASHED"
    return material


def make_mesh(g, armature, bones, materials):
    p, n, uv, tris = g["positions"], g["normals"], g["uv"], g["triangles"]
    # a triangle that repeats a vertex is not a valid face
    faces = [f for f in (tris[i:i + 3] for i in range(0, len(tris), 3)) if len(set(f)) == 3]
    mesh = bpy.data.meshes.new(g["name"])
    mesh.from_pydata([to_blender(p[i:i + 3]) for i in range(0, len(p), 3)], [], faces)
    mesh.update()
    mesh.materials.append(materials[g["material"]])
    obj = bpy.data.objects.new(g["name"], mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = armature
    obj.modifiers.new("Armature", "ARMATURE").object = armature
    if faces:
        data = []
        for face in faces:
            for v in face:
                data += (uv[2 * v], 1.0 - uv[2 * v + 1])
        mesh.uv_layers.new(name="UVMap", do_init=False).data.foreach_set("uv", data)
        mesh.polygons.foreach_set("use_smooth", [True] * len(faces))
        if hasattr(mesh, "use_auto_smooth"):  # up to 4.0
            mesh.use_auto_smooth = True
        mesh.normals_split_custom_set_from_vertices([to_blender(n[i:i + 3]) for i in range(0, len(n), 3)])
    groups = {}
    for v, pairs in enumerate(g["weights"]):
        for bone, weight in pairs:
            if weight > 0:
                if bone not in groups:
                    groups[bone] = obj.vertex_groups.new(name=bones[bone])
                groups[bone].add((v,), weight, "ADD")


def gen_vid_path(img, scene_data):
    """In place of Blender's, which writes the full temporary path (with the user's name) into the FBX."""
    name = os.path.basename(bpy.path.abspath(img.filepath))
    return name, name


def main():
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as f:
        job = json.load(f)
    with open(job["input"], encoding="utf-8") as f:
        figure = json.load(f)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    armature, bones = make_armature(figure["name"], figure["bones"])
    folder, images = os.path.dirname(job["input"]), {}
    materials = [make_material(m, folder, images) for m in figure["materials"]]
    for g in figure["meshes"]:
        make_mesh(g, armature, bones, materials)
    export_fbx_bin._gen_vid_path = gen_vid_path
    # FBX_SCALE_ALL: the file unit is the meter and no object carries scale 100. Default axes (Y up)
    bpy.ops.export_scene.fbx(filepath=job["output"], object_types={"ARMATURE", "MESH"},
                             apply_scale_options="FBX_SCALE_ALL", mesh_smooth_type="FACE", add_leaf_bones=False,
                             bake_anim=False, path_mode="COPY", embed_textures=True)
    with open(job["result"], "w", encoding="utf-8") as f:
        json.dump({}, f)


main()

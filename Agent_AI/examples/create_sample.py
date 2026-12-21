"""Run in Blender. Procedural practice mesh; no purchased or exhibition models."""
import math
from pathlib import Path
import bpy

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / '확정생물/sample_creature/원본'


def main():
    if OUTPUT.exists():
        print('연습 모델 폴더가 이미 있습니다. 덮어쓰지 않습니다.')
        return
    OUTPUT.mkdir(parents=True)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    # One base map across three slots, just like a shared texture atlas.
    image = bpy.data.images.new('sample_basecolor', width=64, height=64)
    image.generated_color = (.20, .42, .50, 1)
    image.filepath_raw = str(OUTPUT / 'sample_basecolor.png')
    image.file_format = 'PNG'
    image.save()
    materials = []
    for name in ('body', 'fins', 'eyes'):
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        shader = material.node_tree.nodes.get('Principled BSDF')
        shader.inputs['Roughness'].default_value = .5
        texture = material.node_tree.nodes.new('ShaderNodeTexImage')
        texture.image = image
        material.node_tree.links.new(texture.outputs['Color'], shader.inputs['Base Color'])
        materials.append(material)
    parts = []

    def ellipsoid(name, location, scale, material):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, location=location)
        obj = bpy.context.object
        obj.name = name
        obj.scale = scale
        obj.data.materials.append(material)
        parts.append(obj)
        return obj

    body = ellipsoid('body', (0, 0, 0), (1.2, .45, .5), materials[0])
    for side in (-1, 1):
        ellipsoid('eye', (.8, side * .37, .19), (.11, .08, .11), materials[2])
        vertices = []
        faces = []
        for row in range(13):
            u = row / 12
            for column in range(9):
                v = column / 8
                width = .34 + math.sin(math.pi * u) * 1.05 * v
                vertices.append((.85 - 1.8 * u, side * width, .08 * math.sin(math.pi * v)))
        for row in range(12):
            for column in range(8):
                a = row * 9 + column
                faces.append((a, a + 1, a + 10, a + 9))
        mesh = bpy.data.meshes.new('fin')
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        fin = bpy.data.objects.new('fin', mesh)
        bpy.context.collection.objects.link(fin)
        fin.data.materials.append(materials[1])
        parts.append(fin)
    ellipsoid('tail', (-1.4, 0, 0), (.55, .12, .2), materials[1])
    bpy.ops.object.select_all(action='DESELECT')
    for obj in parts:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    body.name = 'PracticeCreature'
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(island_margin=.03)
    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.export_scene.fbx(filepath=str(OUTPUT / 'sample_creature.fbx'), use_selection=True,
                              object_types={'MESH'}, add_leaf_bones=False, bake_anim=False,
                              path_mode='RELATIVE', axis_forward='-Z', axis_up='Y')
    print('연습 모델 생성:', OUTPUT)
    print('앞은 +X, 등은 +Z입니다. 방향 그림을 보고 직접 선택하세요.')


if __name__ == '__main__':
    main()

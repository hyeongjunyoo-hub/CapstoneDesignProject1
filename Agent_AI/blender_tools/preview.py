"""최종 Unreal 연출과 구분되는 무발광 구조 확인 이미지."""

import bpy
from mathutils import Vector, Matrix

from geometry import bounds


def render_previews(source, shell, interior, job, resolution, axes=None):
    low,high=bounds(source)
    center=(low+high)*0.5
    extent=high-low
    diagonal=extent.length
    if axes:
        width='XYZ'.index(axes['width'])
        height='XYZ'.index(axes['height'])
    else:
        depth=min(range(3),key=lambda i:extent[i])
        remaining=[i for i in range(3) if i!=depth]
        height=2 if 2 in remaining else 1
        width=next(i for i in remaining if i!=height)
    right=Vector([int(i==width) for i in range(3)])
    up=Vector([int(i==height) for i in range(3)])
    back=right.cross(up)
    scene=bpy.data.scenes.new('Temporary_Structure_Preview')
    scene.render.engine='CYCLES'
    scene.cycles.device='CPU'
    scene.cycles.samples=12
    scene.cycles.use_denoising=True
    scene.cycles.transparent_max_bounces=32
    scene.render.resolution_x=scene.render.resolution_y=resolution
    scene.render.resolution_percentage=100
    scene.render.threads_mode='FIXED'
    scene.render.threads=4
    scene.render.image_settings.file_format='PNG'
    scene.render.film_transparent=False
    world=bpy.data.worlds.new('Preview_Neutral_World')
    world.use_nodes=True
    scene.world=world
    camera_data=bpy.data.cameras.new('Preview_Camera')
    camera=bpy.data.objects.new('Preview_Camera',camera_data)
    scene.collection.objects.link(camera)
    scene.camera=camera
    camera.data.type='ORTHO'
    camera.data.ortho_scale=max(extent[width],extent[height])*1.25
    for i,(side,power) in enumerate([(back+right*0.5+up*0.7,180),(back-right+up*0.2,100)]):
        data=bpy.data.lights.new(f'Preview_Area_{i}','AREA')
        data.energy=power*diagonal*diagonal
        data.shape='DISK'
        data.size=diagonal
        light=bpy.data.objects.new(data.name,data)
        scene.collection.objects.link(light)
        light.location=center+side.normalized()*diagonal*2
        light.rotation_euler=(center-light.location).to_track_quat('-Z','Y').to_euler()
    clones=[]
    outputs=[]

    def material(original,translucent,is_tissue):
        mat=original.copy() if original else bpy.data.materials.new('Preview_Neutral')
        mat.use_nodes=True
        tree=mat.node_tree
        old_shader=next((n for n in tree.nodes if n.type=='BSDF_PRINCIPLED'),None)
        output=next((n for n in tree.nodes if n.type=='OUTPUT_MATERIAL'),None) or tree.nodes.new('ShaderNodeOutputMaterial')
        shader=tree.nodes.new('ShaderNodeBsdfPrincipled')
        shader.inputs['Roughness'].default_value=0.55
        if old_shader:
            color=old_shader.inputs['Base Color']
            if color.is_linked:
                tree.links.new(color.links[0].from_socket,shader.inputs['Base Color'])
            else:
                shader.inputs['Base Color'].default_value=color.default_value
            if old_shader.inputs['Normal'].is_linked:
                tree.links.new(old_shader.inputs['Normal'].links[0].from_socket,shader.inputs['Normal'])
            for name in ('Roughness','Metallic'):
                slot=old_shader.inputs[name]
                if slot.is_linked:
                    tree.links.new(slot.links[0].from_socket,shader.inputs[name])
                else:
                    shader.inputs[name].default_value=slot.default_value
        else:
            shader.inputs['Base Color'].default_value=(0.35,0.45,0.55,1)
        if translucent and not is_tissue:
            transparent=tree.nodes.new('ShaderNodeBsdfTransparent')
            mix=tree.nodes.new('ShaderNodeMixShader')
            mix.inputs[0].default_value=0.24
            tree.links.new(transparent.outputs[0],mix.inputs[1])
            tree.links.new(shader.outputs[0],mix.inputs[2])
            tree.links.new(mix.outputs[0],output.inputs['Surface'])
        else:
            tree.links.new(shader.outputs[0],output.inputs['Surface'])
        return mat

    cases=[('before_opaque',source,False,0.10,False),
           ('after_opaque',shell,False,0.10,False),
           ('after_angle',shell,False,0.10,True),
           ('translucent_dark',shell+interior,True,0.025,False),
           ('translucent_bright',shell+interior,True,0.65,False)]
    if interior:
        cases.append(('interior_only',interior,False,0.10,False))
    try:
        for name,objects,translucent,background,angled in cases:
            for obj in clones:
                bpy.data.objects.remove(obj,do_unlink=True)
            clones=[]
            for obj in objects:
                clone=obj.copy()
                clone.data=obj.data.copy()
                clone.hide_render=False
                clone.hide_viewport=False
                scene.collection.objects.link(clone)
                for i in range(len(clone.data.materials)):
                    clone.data.materials[i]=material(clone.data.materials[i],translucent,obj in interior)
                if not clone.data.materials:
                    clone.data.materials.append(material(None,translucent,obj in interior))
                clones.append(clone)
            world.node_tree.nodes['Background'].inputs['Color'].default_value=(background,background,background,1)
            world.node_tree.nodes['Background'].inputs['Strength'].default_value=0.8
            direction=(back+right*0.7).normalized() if angled else back
            camera.location=center+direction*diagonal*3
            camera_right=up.cross(direction).normalized()
            camera.rotation_euler=Matrix((camera_right,up,direction)).transposed().to_euler()
            path=job/'previews'/f'{name}.png'
            path.parent.mkdir(parents=True,exist_ok=True)
            scene.render.filepath=str(path)
            bpy.ops.render.render(write_still=True,scene=scene.name)
            outputs.append(path.relative_to(job).as_posix())
    finally:
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.scenes.remove(scene)
    return outputs

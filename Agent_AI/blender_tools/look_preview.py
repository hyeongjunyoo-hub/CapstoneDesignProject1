"""기존 UE 무늬 식의 CPU 마스크를 실제 UV에 올리는 로컬 비교 렌더."""
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector, Matrix

sys.path.insert(0,str(Path(__file__).resolve().parent))
from rig_worker import setup_render, limits


def frac(x):return x-np.floor(x)


def smooth(lo,hi,x):
    t=np.clip((x-lo)/(hi-lo),0,1)
    return t*t*(3-2*t)


def mask_for(look,size=1024):
    u,v=np.meshgrid((np.arange(size,dtype=np.float64)+.5)/size,
                    (np.arange(size,dtype=np.float64)+.5)/size)
    scale=look['scale'];qx=u*scale;qy=v*scale
    mode=look['pattern']
    if mode=='spots':
        cx=np.floor(qx);cy=np.floor(qy)
        rnd=frac(np.sin(cx*127.1+cy*311.7)*43758.5453)
        d=np.hypot(frac(qx)-.5,frac(qy)-.5)
        mask=1-smooth(.16+.10*rnd,.28+.10*rnd,d)
    elif mode=='cells':
        cx=np.floor(qx);cy=np.floor(qy);fx=frac(qx);fy=frac(qy)
        d1=np.full_like(u,10);d2=np.full_like(u,10)
        for y in [-1,0,1]:
            for x in [-1,0,1]:
                hx=cx+x;hy=cy+y
                rx=frac(np.sin(hx*127.1+hy*311.7)*43758.5453)
                ry=frac(np.sin(hx*269.5+hy*183.3)*43758.5453)
                d=np.hypot(x+rx-fx,y+ry-fy)
                closer=d<d1
                d2=np.where(closer,d1,np.minimum(d2,d));d1=np.minimum(d1,d)
        mask=1-smooth(.02,.11,d2-d1)
    elif mode=='rays':
        x=u-.5;y=v-.5
        mask=np.clip(.5+.5*np.cos(np.arctan2(y,x)*scale+np.hypot(x,y)*4),0,1)**10
    elif mode=='waves':
        wave=np.sin((qx+.35*np.sin(qy))*6.2831853)
        mask=np.clip(.5+.5*wave,0,1)**8
    else:raise ValueError('지원하지 않는 무늬')
    result=np.clip(mask*look['strength'],0,1).astype(np.float32)
    if not np.all(np.isfinite(result)):raise ValueError('무늬 수치 오류')
    return result


def linear_color(hex_color):
    values=[int(hex_color[i:i+2],16)/255 for i in (1,3,5)]
    return tuple(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values)+(1,)


def make_material(original,look,folder,regions=None):
    material=original.copy();material.name='M_LookDev_'+look['name'];material.use_fake_user=True
    tree=material.node_tree
    old=next(n for n in tree.nodes if n.type=='BSDF_PRINCIPLED')
    color_input=old.inputs['Base Color']
    if not color_input.is_linked:raise ValueError('원래 색상 맵 연결이 없습니다.')
    source=color_input.links[0].from_socket
    mask=mask_for(look)
    rgba=np.ones((mask.shape[0],mask.shape[1],4),dtype=np.float32)
    rgba[:,:,:3]=mask[:,:,None]
    image=bpy.data.images.new(look['name']+'_PreviewMask',width=mask.shape[1],height=mask.shape[0])
    image.colorspace_settings.name='Non-Color';image.pixels.foreach_set(rgba.ravel())
    image.filepath_raw=str(folder/(look['name']+'_preview_mask.png'));image.file_format='PNG';image.save();image.pack()
    texture=tree.nodes.new('ShaderNodeTexImage');texture.image=image
    uv=tree.nodes.new('ShaderNodeTexCoord');tree.links.new(uv.outputs['UV'],texture.inputs['Vector'])
    flesh_mask=texture.outputs['Color']
    shell_color=None;shell_mask=None
    if regions:
        region_image=bpy.data.images.load(regions['mask'],check_existing=True)
        region_image.colorspace_settings.name='Non-Color';region_image.pack()
        sample=tree.nodes.new('ShaderNodeTexImage');sample.image=region_image
        tree.links.new(uv.outputs['UV'],sample.inputs['Vector']);shell_mask=sample.outputs['Color']
        invert=tree.nodes.new('ShaderNodeMath');invert.operation='SUBTRACT';invert.inputs[0].default_value=1
        tree.links.new(shell_mask,invert.inputs[1])
        restrict=tree.nodes.new('ShaderNodeMath');restrict.operation='MULTIPLY'
        tree.links.new(flesh_mask,restrict.inputs[0]);tree.links.new(invert.outputs[0],restrict.inputs[1]);flesh_mask=restrict.outputs[0]
        shell=tree.nodes.new('ShaderNodeMixRGB');shell.blend_type='MULTIPLY';shell.inputs[0].default_value=1
        tint=linear_color(regions['shell_tints'][look['name']])
        shell.inputs[2].default_value=tuple(.55+.45*c for c in tint[:3])+(1,)
        tree.links.new(source,shell.inputs[1]);shell_color=shell.outputs[0]
    blend=tree.nodes.new('ShaderNodeMixRGB');blend.blend_type='MIX'
    blend.inputs[2].default_value=linear_color(look['color'])
    tree.links.new(flesh_mask,blend.inputs[0]);tree.links.new(source,blend.inputs[1])
    final_color=blend.outputs['Color']
    if shell_color:
        separate=tree.nodes.new('ShaderNodeMixRGB')
        tree.links.new(shell_mask,separate.inputs[0]);tree.links.new(final_color,separate.inputs[1]);tree.links.new(shell_color,separate.inputs[2])
        final_color=separate.outputs[0]
    tree.links.new(final_color,old.inputs['Base Color'])
    glow=tree.nodes.new('ShaderNodeMixRGB');glow.blend_type='MULTIPLY';glow.inputs[0].default_value=1
    glow.inputs[1].default_value=linear_color(look['color']);tree.links.new(flesh_mask,glow.inputs[2])
    tree.links.new(glow.outputs['Color'],old.inputs['Emission Color']);old.inputs['Emission Strength'].default_value=1
    output=next(n for n in tree.nodes if n.type=='OUTPUT_MATERIAL')
    transparent=tree.nodes.new('ShaderNodeBsdfTransparent')
    mix=tree.nodes.new('ShaderNodeMixShader');mix.inputs[0].default_value=.29
    tree.links.new(transparent.outputs[0],mix.inputs[1]);tree.links.new(old.outputs[0],mix.inputs[2])
    return material,old,output,mix


def main(request):
    req=json.loads(request.read_text())
    folder=request.parent
    bpy.ops.wm.open_mainfile(filepath=req['blend'],load_ui=False,use_scripts=False)
    scene=bpy.context.scene
    meshes=[o for o in scene.objects if o.type=='MESH']
    if len(meshes)!=1 or len(meshes[0].material_slots)!=1:raise ValueError('현재 비교는 단일 메시/슬롯용입니다.')
    obj=meshes[0];original=obj.material_slots[0].material
    for arm in [o for o in scene.objects if o.type=='ARMATURE']:
        arm.parent=None;arm.matrix_world=Matrix.Identity(4)
    scene.frame_set(1)
    for other in list(scene.objects):
        if other.type in {'CAMERA','LIGHT'}:bpy.data.objects.remove(other,do_unlink=True)
    camera,center,span=setup_render([obj],700)
    camera.data.ortho_scale=span*.94
    camera.location=center+Vector((1.5,-2.3,1.3)).normalized()*span*3
    camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler()
    scene.cycles.samples=32
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.004,.009,.022,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.65
    records=[]
    materials=[]
    for look in req['looks']:
        material,shader,output,mix=make_material(original,look,folder,req.get('regions'))
        materials.append(material);obj.material_slots[0].link='OBJECT';obj.material_slots[0].material=material
        for style in ['opaque','jelly']:
            material.node_tree.links.new(shader.outputs[0] if style=='opaque' else mix.outputs[0],output.inputs['Surface'])
            scene.render.filepath=str(folder/(look['name']+'_'+style+'.png'))
            bpy.ops.render.render(write_still=True)
        records.append({'name':look['name'],'material':material.name,'mask_range':[0,look['strength']],
                        'images':[look['name']+'_opaque.png',look['name']+'_jelly.png']})
    obj.material_slots[0].material=materials[0]
    scene.render.filepath=''
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'머티리얼_4종_비교.blend'),compress=True)
    (folder/'render_result.json').write_text(json.dumps({'looks':records,'source_modified':False,
         'preview':'Blender UV procedural proxy; HLSL float precision and UE translucency differ',
         'original_rig_replaced':False,'ue_execution':'not_verified'},ensure_ascii=False,indent=2))


if __name__=='__main__':main(Path(sys.argv[sys.argv.index('--')+1]).resolve())

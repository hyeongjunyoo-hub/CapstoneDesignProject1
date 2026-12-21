"""단일 슬롯 모델의 부위 분리 후보. UV 차트 위치는 제안이며 사람 확인 전이다."""
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector, Matrix

sys.path.insert(0,str(Path(__file__).resolve().parent))
from rig_worker import setup_render


def uv_islands(mesh):
    uv=mesh.uv_layers.active.data;parents=list(range(len(mesh.polygons)));edges={}
    def find(i):
        while parents[i]!=i:parents[i]=parents[parents[i]];i=parents[i]
        return i
    for face in mesh.polygons:
        loops=list(face.loop_indices)
        for a,b in zip(loops,loops[1:]+loops[:1]):
            key=tuple(sorted([(mesh.loops[a].vertex_index,tuple(round(float(v),5) for v in uv[a].uv)),
                              (mesh.loops[b].vertex_index,tuple(round(float(v),5) for v in uv[b].uv))]))
            if key in edges:parents[find(face.index)]=find(edges[key])
            else:edges[key]=face.index
    groups={}
    for face in mesh.polygons:groups.setdefault(find(face.index),[]).append(face)
    return list(groups.values())


def emission_material(name,value):
    m=bpy.data.materials.new(name);m.use_nodes=True;tree=m.node_tree;tree.nodes.clear()
    output=tree.nodes.new('ShaderNodeOutputMaterial');emission=tree.nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value=(value,value,value,1)
    tree.links.new(emission.outputs[0],output.inputs[0]);return m


def main(blend,folder):
    bpy.ops.wm.open_mainfile(filepath=str(blend),load_ui=False,use_scripts=False)
    folder.mkdir(parents=True,exist_ok=False)
    scene=bpy.context.scene;scene.frame_set(1)
    obj=next(o for o in scene.objects if o.type=='MESH');mesh=obj.data
    for arm in [o for o in scene.objects if o.type=='ARMATURE']:
        arm.parent=None;arm.matrix_world=Matrix.Identity(4)
    bpy.context.view_layer.update()
    low=min(v.co.z for v in mesh.vertices);high=max(v.co.z for v in mesh.vertices)
    threshold=low+.72*(high-low)
    selected=[]
    for faces in uv_islands(mesh):
        zmin=min(mesh.vertices[v].co.z for f in faces for v in f.vertices)
        if zmin>threshold:selected.extend(f.index for f in faces)
    if not selected or len(selected)>len(mesh.polygons)*.7:raise ValueError('부위 분리 후보를 하나로 정할 수 없습니다.')
    source=obj.material_slots[0].material
    mesh.materials.clear();mesh.materials.append(emission_material('Flesh_Black',0));mesh.materials.append(emission_material('Shell_White',1))
    selected=set(selected)
    for p in mesh.polygons:p.material_index=1 if p.index in selected else 0
    for other in list(scene.objects):
        if other.type in {'CAMERA','LIGHT'}:bpy.data.objects.remove(other,do_unlink=True)
    cam,center,span=setup_render([obj],700);cam.data.ortho_scale=span*.94
    scene.view_settings.view_transform='Standard'
    for name,direction in [('분리_사선',(1.5,-2.3,1.3)),('분리_위',(0,0,1))]:
        cam.location=center+Vector(direction).normalized()*span*3
        cam.rotation_euler=(center-cam.location).to_track_quat('-Z','Y').to_euler()
        scene.render.filepath=str(folder/(name+'.png'));bpy.ops.render.render(write_still=True)
    image=bpy.data.images.new('Shell_Region_Mask',width=2048,height=2048)
    image.colorspace_settings.name='Non-Color'
    for mat in mesh.materials:
        node=mat.node_tree.nodes.new('ShaderNodeTexImage');node.image=image;mat.node_tree.nodes.active=node
    bpy.ops.object.select_all(action='DESELECT');obj.select_set(True);bpy.context.view_layer.objects.active=obj
    bpy.ops.object.bake(type='EMIT',margin=4,use_clear=True)
    image.filepath_raw=str(folder/'shell_mask.png');image.file_format='PNG';image.save()
    record={'schema':1,'status':'region_boundary_pending_user_review','white':'등껍질 후보','black':'살·막·머리·후행 몸 후보',
            'method':'UV 차트의 최저 높이로 만든 분리 제안. 자동 해부학 판정 아님',
            'height_threshold':threshold,'shell_face_count':len(selected),'total_faces':len(mesh.polygons),
            'shell_faces':sorted(selected),'mask':'shell_mask.png','source_blend':str(blend)}
    (folder/'region_proposal.json').write_text(json.dumps(record,ensure_ascii=False,indent=2))


if __name__=='__main__':
    args=sys.argv[sys.argv.index('--')+1:];main(Path(args[0]).resolve(),Path(args[1]).resolve())

"""단일 정적 표면 검사와 명시적으로 선택한 리깅 후보를 만드는 로컬 worker."""
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

import bpy
from bpy_extras import image_utils
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from confirmed_assets import digest, inventory, save, safe_file
from rigging import validate_settings, code_hash, gallery, VIEWS,clip_name_matches
from swim_math import stroke_phase, path_sample
from surface import restrict_image_loading, connect_known_maps
from motion_profiles import make_profile


def vector(label):
    v=Vector((0,0,0));v['XYZ'.index(label[1])]=1 if label[0]=='+' else -1
    return v


def signature(obj):
    mesh=obj.data
    return {'vertices': len(mesh.vertices), 'faces': len(mesh.polygons),
            'topology': hashlib.sha256(repr([tuple(p.vertices) for p in mesh.polygons]).encode()).hexdigest(),
            'uv': [hashlib.sha256(b''.join(struct.pack('ff',*x.uv) for x in uv.data)).hexdigest() for uv in mesh.uv_layers],
            'slots': [m.name if m else None for m in mesh.materials]}


def limits(obj):
    points=[obj.matrix_world@v.co for v in obj.data.vertices]
    lo=Vector(tuple(min(v[k] for v in points) for k in range(3)))
    hi=Vector(tuple(max(v[k] for v in points) for k in range(3)))
    return lo,hi


def setup_render(objects, size=400):
    scene=bpy.context.scene
    scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=8
    scene.cycles.use_denoising=True
    scene.render.threads_mode='FIXED';scene.render.threads=4
    scene.render.resolution_x=size;scene.render.resolution_y=size;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG'
    world=bpy.data.worlds.new('NeutralWorld');world.use_nodes=True;scene.world=world
    world.node_tree.nodes['Background'].inputs['Color'].default_value=(.07,.07,.07,1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value=.7
    lo,hi=limits(objects[0]);center=(lo+hi)*.5;span=(hi-lo).length
    camera_data=bpy.data.cameras.new('PreviewCamera');cam=bpy.data.objects.new('PreviewCamera',camera_data)
    scene.collection.objects.link(cam);scene.camera=cam;cam.data.type='ORTHO';cam.data.ortho_scale=span*1.15
    cam.data.clip_start=max(.00001,span*.0001);cam.data.clip_end=max(100,span*30)
    for i,pos in enumerate([(2,-3,4),(-3,2,1)]):
        data=bpy.data.lights.new('PreviewLight'+str(i),'AREA');data.energy=span*span*100;data.size=span*2
        lamp=bpy.data.objects.new(data.name,data);scene.collection.objects.link(lamp)
        lamp.location=center+Vector(pos)*span;lamp.rotation_euler=(center-lamp.location).to_track_quat('-Z','Y').to_euler()
    return cam,center,span


def render_views(obj, folder):
    cam,center,span=setup_render([obj])
    # 화면의 위쪽은 카메라 로컬 Y. 번호와 실제 방향을 함께 기록한다.
    for number,label in VIEWS.items():
        cam.location=center+vector(label)*span*3
        cam.rotation_euler=(center-cam.location).to_track_quat('-Z','Y').to_euler()
        bpy.context.scene.render.filepath=str(folder/f'view_{number}.png')
        bpy.ops.render.render(write_still=True)
    gallery(folder)


def canonicalize(obj, settings):
    front=vector(settings['front']);up=vector(settings['up']);side=up.cross(front)
    rotation=Matrix((front,side,up)).to_4x4()
    lo,hi=limits(obj);center=(lo+hi)*.5
    transform=rotation@Matrix.Translation(-center)@obj.matrix_world
    obj.data.transform(transform);obj.matrix_world=Matrix.Identity(4)
    return [list(row) for row in transform]


def existing_rig(obj,settings):
    arms=[m.object for m in obj.modifiers if m.type=='ARMATURE' and m.object]
    if len(arms)!=1:raise ValueError('선택 메시의 기존 뼈대를 하나로 정할 수 없습니다.')
    rig=arms[0];name=settings['animation_name']
    actions=[a for a in bpy.data.actions if clip_name_matches(a.name,name)]
    if len(actions)!=1:raise ValueError('기존 애니메이션 이름을 Blender에서 하나로 연결할 수 없습니다: '+name)
    action=actions[0].copy()
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in list(bag.fcurves):
                    if not curve.data_path.startswith('pose.bones['):
                        values=[p.co.y for p in curve.keyframe_points]
                        if values and max(values)-min(values)>1e-6:
                            raise ValueError('기존 클립에 몸 전체 이동이 들어 있습니다. 제자리 클립을 선택하거나 새 유영 후보를 만드세요.')
                        bag.fcurves.remove(curve)
    rig.animation_data_create();rig.animation_data.action=action
    if len(action.slots)!=1:raise ValueError('기존 클립의 뼈대 슬롯을 하나로 정할 수 없습니다.')
    rig.animation_data.action_slot=action.slots[0]
    for track in list(rig.animation_data.nla_tracks):rig.animation_data.nla_tracks.remove(track)
    start,end=action.frame_range
    if end<=start:raise ValueError('재생 길이가 없는 클립입니다.')
    # 선택한 1주기를 24fps/지정 주기로 재타이밍하고 프레임1에 맞춘다.
    frames=round(settings['period']*24)
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in bag.fcurves:
                    for point in curve.keyframe_points:
                        for co in (point.co,point.handle_left,point.handle_right):co.x=1+(co.x-start)/(end-start)*frames
    bpy.context.scene.render.fps=24;bpy.context.scene.frame_set(1)
    lo,hi=limits(obj);front=vector(settings['front']);up=vector(settings['up'])
    transform=Matrix((front,up.cross(front),up)).to_4x4()@Matrix.Translation(-(lo+hi)*.5)
    rig_world=rig.matrix_world.copy();obj_world=obj.matrix_world.copy()
    rig.parent=None;rig.matrix_world=transform@rig_world;obj.matrix_world=transform@obj_world
    return rig,frames,{'bones':len(rig.data.bones),'motion':'existing','source_animation':name,'existing_skin_preserved':True}


def make_rig(obj, settings):
    lo,hi=limits(obj);extent=hi-lo
    if min(extent)<=1e-6: raise ValueError('입체 범위가 부족합니다. 평면의 자동 리깅은 보류합니다.')
    arm=bpy.data.armatures.new('CreatureSkeleton');rig=bpy.data.objects.new('CreatureRig',arm)
    bpy.context.collection.objects.link(rig);bpy.context.view_layer.objects.active=rig;rig.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    root=arm.edit_bones.new('Root');root.head=(0,0,0);root.tail=(0,0,extent.z*.1)
    bones=[]
    for side in [-1,1]:
        for i in range(5):
            x=hi.x-extent.x*(i+.5)/5;y=side*extent.y*.12
            b=arm.edit_bones.new(('FinL' if side==1 else 'FinR')+str(i))
            b.head=(x,y,0);b.tail=(x,y+side*extent.y*.18,0);b.parent=root
            bones.append((b.name,side,i))
    for i in range(4):
        b=arm.edit_bones.new('Tail'+str(i))
        x=-extent.x*(i+1)/10
        b.head=(x,0,0);b.tail=(x-extent.x*.1,0,0);b.parent=root
    bpy.ops.object.mode_set(mode='OBJECT')
    groups={b.name:obj.vertex_groups.new(name=b.name) for b in arm.bones}
    shell_z=lo.z+extent.z*settings['shell_start']
    protected=0
    for vertex in obj.data.vertices:
        x,y,z=vertex.co
        weights={}
        profile=settings.get('membrane_profile')
        if not profile and z>=shell_z:
            protected+=1;weights={'Root':1}
        else:
            lateral=abs(y)/(extent.y*.5)
            fin=max(0,min(1,(lateral-settings['fin_start'])/(1-settings['fin_start'])))
            if profile=='paired_lobes':
                aft=max(0,min(1,(-x/extent.x+.1)*2.2))
                fin=max(fin*.25,aft*min(1,lateral*5))
            elif profile!='wing':
                fin*=max(0,min(1,(shell_z-z)/(extent.z*.12)))
            side=1 if y>=0 else -1
            position=max(0,min(4,(hi.x-x)/extent.x*5-.5))
            a=int(position);b=min(4,a+1);blend=position-a
            prefix='FinL' if side==1 else 'FinR'
            weights[prefix+str(a)]=fin*(1-blend)
            weights[prefix+str(b)]=weights.get(prefix+str(b),0)+fin*blend
            tail=0
            if settings['motion']=='fins_tail' and x<0:
                tail=(1-fin)*min(1,-x/(extent.x*.4))*.65
                index=min(3,int(-x/(extent.x*.5)*4))
                weights['Tail'+str(index)]=tail
            weights['Root']=1-fin-tail
        for name,weight in weights.items():
            if weight>1e-8:groups[name].add([vertex.index],weight,'REPLACE')
    modifier=obj.modifiers.new('CreatureArmature','ARMATURE');modifier.object=rig
    obj.parent=rig
    scene=bpy.context.scene;scene.render.fps=24
    frames=round(settings['period']*24);scene.frame_start=1;scene.frame_end=frames
    for frame in range(1,frames+2):
        seconds=(frame-1)/24
        for name,side,i in bones:
            p=rig.pose.bones[name];p.rotation_mode='XYZ'
            phase=stroke_phase(2*math.pi*seconds/settings['period'],settings.get('rhythm','steady'))
            p.rotation_euler=(side*math.radians(settings['fin_degrees'])*math.sin(phase-i*.55),0,0)
            p.keyframe_insert('rotation_euler',frame=frame,group=name)
        for i in range(4):
            p=rig.pose.bones['Tail'+str(i)];p.rotation_mode='XYZ'
            p.rotation_euler=(0,0,math.radians(settings['tail_degrees'])*math.sin(2*math.pi*seconds/settings['period']-i*.55)*(i+1)/4)
            p.keyframe_insert('rotation_euler',frame=frame,group=p.name)
    action=rig.animation_data.action;action.name='Swim_InPlace'
    # 샘플한 정현파는 선형 보간해 추가 곡선 오버슈트를 피한다.
    for layer in action.layers:
        for strip in layer.strips:
            for channelbag in strip.channelbags:
                for curve in channelbag.fcurves:
                    for key in curve.keyframe_points:key.interpolation='LINEAR'
    return rig,frames,{'bones':len(arm.bones),'protected_root_vertices':protected,'shell_z':shell_z,
                       'weighting':'spatial_candidate_not_anatomical_segmentation'}


def evaluate_checks(obj, rig, frames, before):
    sums=[sum(g.weight for g in v.groups) for v in obj.data.vertices]
    scene=bpy.context.scene
    def positions(frame):
        scene.frame_set(frame);deps=bpy.context.evaluated_depsgraph_get();ev=obj.evaluated_get(deps)
        return [v.co.copy() for v in ev.data.vertices]
    start=positions(1);end=positions(frames+1);middle=positions(max(2,frames//4))
    return {'topology_unchanged':signature(obj)==before,
            'all_vertices_weighted':all(abs(s-1)<1e-5 for s in sums),
            'finite_weights':all(math.isfinite(s) for s in sums),
            'loop_max_distance':max((a-b).length for a,b in zip(start,end)),
            'deformation_max_distance':max((a-b).length for a,b in zip(start,middle)),
            'finite_deformation':all(math.isfinite(x) for p in middle for x in p)}


def export_and_roundtrip(obj, rig, folder, frames):
    scene=bpy.context.scene;scene.frame_set(1);scene.frame_end=frames+1
    bpy.ops.object.select_all(action='DESELECT');obj.select_set(True);rig.select_set(True)
    bpy.context.view_layer.objects.active=rig
    bpy.ops.export_scene.fbx(filepath=str(folder/'rigged.fbx'),use_selection=True,
        object_types={'MESH','ARMATURE'},add_leaf_bones=False,bake_anim=True,
        bake_anim_use_all_bones=True,bake_anim_use_nla_strips=False,bake_anim_use_all_actions=False,
        bake_anim_force_startend_keying=True,bake_anim_step=1,bake_anim_simplify_factor=0,
        use_mesh_modifiers=False,path_mode='RELATIVE',axis_forward='X',axis_up='Z')
    previous=set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(folder/'rigged.fbx'),use_image_search=False,use_anim=True)
    imported=[o for o in bpy.data.objects if o not in previous]
    meshes=[o for o in imported if o.type=='MESH'];arms=[o for o in imported if o.type=='ARMATURE']
    result={'meshes':len(meshes),'armatures':len(arms),'bones':len(arms[0].data.bones) if arms else 0,
            'has_action':bool(arms and arms[0].animation_data and arms[0].animation_data.action),
            'has_skin':bool(meshes and any(m.type=='ARMATURE' for m in meshes[0].modifiers)),
            'uv_layers':len(meshes[0].data.uv_layers) if meshes else 0,
            'vertices':len(meshes[0].data.vertices) if meshes else 0}
    result['normalized_skin']=bool(meshes and all(abs(sum(g.weight for g in v.groups)-1)<1e-4 for v in meshes[0].data.vertices))
    if result['has_action'] and meshes:
        action=arms[0].animation_data.action;start,end=action.frame_range
        result['duration_seconds']=(end-start)/scene.render.fps
        def sample(frame):
            scene.frame_set(math.floor(frame),subframe=frame-math.floor(frame))
            evaluated=meshes[0].evaluated_get(bpy.context.evaluated_depsgraph_get())
            return [v.co.copy() for v in evaluated.data.vertices]
        a,b=sample(start),sample(end)
        result['loop_max_distance']=max((x-y).length for x,y in zip(a,b))
    for o in imported:bpy.data.objects.remove(o,do_unlink=True)
    return result


def preview_motion(obj, rig, settings, folder, frames, allowed):
    scene=bpy.context.scene;scene.frame_set(1)
    cam,center,span=setup_render([obj],320)
    cam.location=center+Vector((1,-2,1.2)).normalized()*span*3
    cam.rotation_euler=(center-cam.location).to_track_quat('-Z','Y').to_euler()
    # 제자리 유영은 별도 1주기, 공간 이동은 같은 주기의 포즈를 실제 시간에 샘플한다.
    for i in range(24):
        scene.frame_set(1+round(i*frames/24));scene.render.filepath=str(folder/f'pose_{i:02}.png')
        bpy.ops.render.render(write_still=True)
    holder=bpy.data.objects.new('TravelPreview',None);scene.collection.objects.link(holder);rig.parent=holder
    radius=span*settings['path_radius']
    total=round(settings['path_seconds']*24)
    samples=[]
    for frame in range(1,total+2):
        t=(frame-1)/24;position,yaw=path_sample(t,settings['period'],radius,settings['path_seconds'],settings.get('travel_profile'))
        holder.location=position;holder.rotation_euler=(0,0,yaw)
        holder.keyframe_insert('location',frame=frame);holder.keyframe_insert('rotation_euler',frame=frame)
        if frame%6==1:samples.append({'seconds':t,'position':list(position),'yaw':yaw})
    # UE의 애니메이션/이동과 동일한 주기를 사용한다.
    action=rig.animation_data.action
    track=rig.animation_data.nla_tracks.new();strip=track.strips.new('Swim_Loop',1,action)
    strip.action_frame_start=1;strip.action_frame_end=frames+1;strip.repeat=total/frames+1
    rig.animation_data.action=None
    scene.frame_end=total
    cam.data.ortho_scale=radius*2+span*2
    cam.location=(0,-radius*.2,radius*3+span);cam.rotation_euler=(Vector((0,0,0))-cam.location).to_track_quat('-Z','Y').to_euler()
    for i in range(72):
        scene.frame_set(1+round(i*total/72));scene.render.filepath=str(folder/f'travel_{i:02}.png')
        bpy.ops.render.render(write_still=True)
    save(folder/'path_samples.json',{'units':'Blender imported units','canonical_forward':'+X',
         'canonical_up':'+Z','settings':settings,'samples':samples,'radius':radius})
    viewer='''<!doctype html><meta charset="utf-8"><title>유영 후보 비교</title><h1>제자리 유영 / 공간 이동</h1><p>저프레임 렌더 미리보기. 정밀 재생은 model.blend(24fps). 언리얼 실행·아트 품질은 미검증.</p><img id="pose" width="400"><img id="travel" width="400"><script>function play(n,count,seconds){let i=0;setInterval(()=>{document.getElementById(n).src=n+'_'+String(i).padStart(2,'0')+'.png';i=(i+1)%count},seconds*1000/count)}play('pose',24,PERIOD);play('travel',72,DURATION)</script>'''.replace('PERIOD',str(settings['period'])).replace('DURATION',str(settings['path_seconds']))
    (folder/'유영_미리보기.html').write_text(viewer,encoding='utf-8')
    scene.frame_set(1)
    packed=[]
    for image in bpy.data.images:
        if image.source!='FILE' or image.name.startswith('UNRESOLVED_'):continue
        name=str(image.filepath).replace('\\','/').rsplit('/',1)[-1]
        matches=[p for p in allowed if p.name.casefold()==name.casefold()]
        if len(matches)!=1:raise ValueError('패킹할 이미지의 승인된 입력을 하나로 정할 수 없습니다: '+name)
        # Cycles가 픽셀 버퍼를 해제할 수 있으므로 has_data로 건너뛰지 않는다.
        image.filepath=str(matches[0]);image.reload();image.pack()
        packed.append({'name':image.name,'packed':bool(image.packed_file)})
    if not all(i['packed'] for i in packed):raise ValueError('Blender 텍스처 패킹 실패')
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'model.blend'),compress=True)
    return packed


def repair_missing_material_inputs(obj, bindings, source, allowed):
    """Use the reviewed slot maps when FBX references unavailable texture placeholders."""
    if not bindings:
        return
    names={p.name.casefold() for p in allowed}
    for slot,binding in zip(obj.material_slots,bindings,strict=True):
        mat=slot.material
        if not mat or not mat.node_tree:
            continue
        images=[n.image for n in mat.node_tree.nodes if n.type=='TEX_IMAGE' and n.image]
        def missing(image):
            return image.name.startswith('UNRESOLVED_') or Path(image.filepath).name.casefold() not in names
        if not any(missing(image) for image in images):
            continue
        if slot.name!=binding['slot']:
            raise ValueError('원본 슬롯과 확인된 맵 슬롯이 다릅니다.')
        nodes=mat.node_tree.nodes
        nodes.clear()
        bs=nodes.new('ShaderNodeBsdfPrincipled')
        output=nodes.new('ShaderNodeOutputMaterial')
        mat.node_tree.links.new(bs.outputs[0],output.inputs['Surface'])
        for role,input_name in [('base','Base Color'),('emission','Emission Color'),('roughness','Roughness'),('metallic','Metallic')]:
            if not binding.get(role):
                continue
            tex=nodes.new('ShaderNodeTexImage')
            tex.image=bpy.data.images.load(str(safe_file(source,binding[role])),check_existing=True)
            if role in ('roughness','metallic'):
                tex.image.colorspace_settings.name='Non-Color'
            mat.node_tree.links.new(tex.outputs['Color'],bs.inputs[input_name])
            if role=='emission':
                bs.inputs['Emission Strength'].default_value=.35
    for image in list(bpy.data.images):
        if image.source=='FILE' and image.users==0:
            bpy.data.images.remove(image)


def main(job):
    req=json.loads(safe_file(job,'request.json').read_text())
    if req['implementation']!=code_hash() or inventory(job/'input')!=req['source_files']:
        raise ValueError('입력·실행 코드가 변경됐습니다.')
    output=job/'result';output.mkdir(exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True);bpy.context.preferences.filepaths.save_version=0
    allowed=[safe_file(job/'input',n) for n in req['source_files'] if n.lower().endswith('.png')]
    previous,unresolved=restrict_image_loading(allowed)
    try:bpy.ops.import_scene.fbx(filepath=str(safe_file(job/'input',req['fbx'])),use_image_search=False,use_anim=True)
    finally:image_utils.load_image=previous
    objects=[o for o in bpy.context.scene.objects if o.type=='MESH']
    matches=[o for o in objects if o.data.name==req.get('mesh_name') or o.name==req.get('mesh_name')]
    if len(objects)==1:obj=objects[0]
    elif len(matches)==1:obj=matches[0]
    else:raise ValueError('선택한 메시를 Blender에서 하나로 연결할 수 없습니다. 원본은 보존합니다.')
    for other in objects:
        if other!=obj:bpy.data.objects.remove(other,do_unlink=True)
    if obj.data.shape_keys or len(obj.data.vertices)>2000000:raise ValueError('지원하지 않는 구조 또는 처리 한도입니다.')
    connect_known_maps([obj],allowed)
    repair_missing_material_inputs(obj,req.get('bindings'),job/'input',allowed)
    before=signature(obj)
    result={'mode':req['mode'],'source_files':req['source_files'],'signature':before,
            'unverified':['해부학적 부위 분리·막/껍질 경계','자기 교차·스킨 아트 품질','Windows Unreal 임포트·재생·손전등 연동'],
            'final_quality':'needs_human_review','ue_execution':'not_verified'}
    if req['mode']=='inspect':
        for other in list(bpy.context.scene.objects):
            if other.type not in {'MESH','ARMATURE'}:bpy.data.objects.remove(other,do_unlink=True)
        render_views(obj,output);result['views']=VIEWS
    else:
        settings=validate_settings(req['settings'])
        if settings['motion']=='existing':rig,frames,stats=existing_rig(obj,settings)
        else:
            world=obj.matrix_world.copy();obj.parent=None;obj.matrix_world=world
            for mod in list(obj.modifiers):
                if mod.type=='ARMATURE':obj.modifiers.remove(mod)
            for group in list(obj.vertex_groups):obj.vertex_groups.remove(group)
            obj.animation_data_clear()
            for arm in list(bpy.context.scene.objects):
                if arm.type=='ARMATURE':bpy.data.objects.remove(arm,do_unlink=True)
            result['canonical_transform']=canonicalize(obj,settings)
            rig,frames,stats=make_profile(obj,settings,limits) if settings['motion'] in {'body_wave','bell_pulse'} else make_rig(obj,settings)
        for other in list(bpy.context.scene.objects):
            if other not in {obj,rig}:bpy.data.objects.remove(other,do_unlink=True)
        result['rig']=stats
        result['checks']=evaluate_checks(obj,rig,frames,before)
        result['roundtrip']=export_and_roundtrip(obj,rig,output,frames)
        result['packed_images']=preview_motion(obj,rig,settings,output,frames,allowed)
        result['textures_self_contained']=all(i['packed'] for i in result['packed_images'])
    (output/'report.md').write_text('# 리깅·유영 후보 검사\n\n자동 품질 승인이 아닙니다. 새 가중치는 선택한 형태별 공간 분포 후보이며 해부학적 부위 분리 검증은 별도입니다. 기존 클립은 명시적 선택 후 뼈대/스킨을 유지합니다.\n\n```json\n'+json.dumps(result,ensure_ascii=False,indent=2)+'\n```',encoding='utf-8')
    save(job/'result.json',result)


if __name__=='__main__':main(Path(sys.argv[sys.argv.index('--')+1]).resolve())

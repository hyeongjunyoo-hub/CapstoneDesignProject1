"""직접 선택한 형태별 공간 가중치 후보. 원본과 기존 리그는 보존한다."""
import math
import bpy
from mathutils import Vector
from swim_math import stroke_phase


def make_profile(obj, settings, limits):
    lo,hi=limits(obj);extent=hi-lo
    if min(extent)<=1e-6:raise ValueError('입체 범위가 부족합니다.')
    mode=settings['motion'];arm=bpy.data.armatures.new('ProfileSkeleton')
    rig=bpy.data.objects.new('ProfileRig',arm);bpy.context.collection.objects.link(rig)
    bpy.context.view_layer.objects.active=rig;rig.select_set(True);bpy.ops.object.mode_set(mode='EDIT')
    root=arm.edit_bones.new('Root');root.head=(0,0,0);root.tail=(0,0,extent.z*.1)
    count=8 if mode=='bell_pulse' else 6
    for i in range(count):
        b=arm.edit_bones.new('Move'+str(i));b.parent=root
        if mode=='bell_pulse':
            a=2*math.pi*i/count;b.head=(hi.x-extent.x*.3,0,0)
            b.tail=(lo.x+extent.x*.3,math.cos(a)*extent.y*.3,math.sin(a)*extent.z*.3)
        else:
            x=hi.x-extent.x*(i+.5)/count;b.head=(x,0,0);b.tail=(x-extent.x*.12,0,0)
    bpy.ops.object.mode_set(mode='OBJECT')
    groups={b.name:obj.vertex_groups.new(name=b.name) for b in arm.bones}
    for v in obj.data.vertices:
        x,y,z=v.co
        if mode=='bell_pulse':
            angle=(math.atan2(z/extent.z,y/extent.y)%(2*math.pi))/(2*math.pi)*count
            a=int(angle);blend=angle-a;weight=min(1,max(.1,(hi.x-x)/extent.x))
        else:
            position=max(0,min(count-1,(hi.x-x)/extent.x*count-.5));a=int(position);blend=position-a
            weight=min(1,max(0,(hi.x-x)/extent.x))**1.4
        weights={'Root':1-weight,'Move'+str(a):weight*(1-blend)}
        key='Move'+str((a+1)%count if mode=='bell_pulse' else min(count-1,a+1))
        weights[key]=weights.get(key,0)+weight*blend
        for name,value in weights.items():
            if value>1e-8:groups[name].add([v.index],value,'REPLACE')
    mod=obj.modifiers.new('CreatureArmature','ARMATURE');mod.object=rig;obj.parent=rig
    scene=bpy.context.scene;scene.render.fps=24;frames=round(settings['period']*24)
    scene.frame_start=1;scene.frame_end=frames
    for frame in range(1,frames+2):
        phase=stroke_phase(2*math.pi*(frame-1)/frames,settings.get('rhythm','steady'))
        for i in range(count):
            p=rig.pose.bones['Move'+str(i)];p.rotation_mode='XYZ'
            if mode=='bell_pulse':
                amount=1-.12*(.5+.5*math.sin(phase));p.scale=(amount,1,amount)
                p.keyframe_insert('scale',frame=frame,group=p.name)
                # Pull the rim towards the propulsion axis during contraction.
                radial=(1-amount)/.12*min(.25,settings['fin_degrees']/100)
                angle=2*math.pi*i/count
                offset=Vector((extent.x*.28,-extent.y*.68*math.cos(angle),-extent.z*.68*math.sin(angle)))*radial
                p.location=p.bone.matrix_local.to_quaternion().inverted()@offset
                p.keyframe_insert('location',frame=frame,group=p.name)
            else:
                p.rotation_euler=(0,0,math.radians(settings['fin_degrees'])*math.sin(phase-i*.6)*(i+1)/count)
                p.keyframe_insert('rotation_euler',frame=frame,group=p.name)
    return rig,frames,{'bones':len(arm.bones),'motion':mode,'weighting':'spatial_candidate_not_anatomical_segmentation'}

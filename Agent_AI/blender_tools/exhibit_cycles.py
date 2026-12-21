"""Revise the accepted exhibit rigs in a separate staging directory inside Blender."""
import array
import math
from pathlib import Path
import sys

import bpy
from io_scene_fbx import encode_bin, parse_fbx
from mathutils import Matrix, Quaternion, Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from exhibit_routes import create_route, measure


def smooth_dumbo(source, target):
    """Filter periodic FBX channels in-place in memory; preserve the original bind and skin."""
    root, version = parse_fbx.parse(str(source))
    objects = next(n for n in root.elems if n.id == b'Objects')
    for curve in (n for n in objects.elems if n.id == b'AnimationCurve'):
        values = next(n for n in curve.elems if n.id == b'KeyValueFloat')
        v = np.asarray(values.props[0], dtype=float)
        if np.ptp(v) < 1e-6:
            continue
        if len(v) != 53 or max(abs(np.diff(v))) > 180:
            raise ValueError('Dumbo source channel differs from the inspected cycle')
        x = v[:-1]
        # Symmetric cyclic low-pass preserves the original ear/arm phase relationship.
        weights = np.exp(-.5*(np.arange(-6, 7)/2.25)**2)
        smoothed = sum(w*np.roll(x, k) for k,w in zip(range(-6, 7), weights/weights.sum()))
        values.props[0] = array.array('f', [*smoothed, smoothed[0]])

    setters = dict(zip('BCZYILFDRSifdlbc', ('bool','char','int8','int16','int32','int64','float32',
                    'float64','bytes','string','int32_array','float32_array','float64_array','int64_array',
                    'bool_array','byte_array')))
    def copy_node(node):
        result = encode_bin.FBXElem(node.id)
        for kind, value in zip(node.props_type, node.props):
            getattr(result, 'add_'+setters[chr(kind)])(value)
        result.elems = [copy_node(e) for e in node.elems]
        return result
    encode_bin.write(str(target), copy_node(root), version)


def load_model(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(path), use_image_search=False)
    mesh, = (o for o in bpy.context.scene.objects if o.type == 'MESH')
    rig, = (o for o in bpy.context.scene.objects if o.type == 'ARMATURE')
    return mesh, rig


def bone_axes(rig, bone):
    return (rig.matrix_world @ bone.bone.matrix_local).to_3x3()


def rotate(rig, bone, axis, angle, frame):
    local_axis = bone_axes(rig,bone).inverted() @ Vector(axis)
    bone.rotation_mode = 'QUATERNION'
    bone.rotation_quaternion = Quaternion(local_axis.normalized(), math.radians(angle))
    bone.keyframe_insert('rotation_quaternion', frame=frame, group=bone.name)


def crawl_feet(mesh):
    names = [f'Paddle_{pair}_{side}' for pair in range(3) for side in ('L','R')]
    groups = [mesh.vertex_groups[n] for n in names]
    points = np.array([mesh.matrix_world @ v.co for v in mesh.data.vertices])
    floor = points[:,2].min()
    # Reuse the six modeled paddles. Give their distal vertices full control in stance.
    bottoms = dict.fromkeys(names, float('inf'))
    for vertex, point in zip(mesh.data.vertices, points):
        if point[2] > floor+.17:
            continue
        weights = {g.group:g.weight for g in vertex.groups}
        side = int(point[1]<0)
        applicable = groups[side::2]
        existing = np.array([weights.get(g.index,0) for g in applicable])
        distance_weights = np.exp(-.5*((point[0]-np.array([-.47,.09,.65]))/.15)**2)
        mix = existing + (1-min(1,existing.sum()))*distance_weights/distance_weights.sum()
        mix /= mix.sum()
        amount = min(1, max(0, (floor+.17-point[2])/.09))
        amount *= min(1, max(0,(abs(point[1])-.045)/.11))
        amount = amount*amount*(3-2*amount)
        if amount == 0:
            continue
        for group_id, weight in weights.items():
            mesh.vertex_groups[group_id].add([vertex.index], weight*(1-amount),'REPLACE')
        for group, contribution in zip(applicable,mix):
            if contribution > 1e-5:
                group.add([vertex.index],amount*contribution,'ADD')
            if amount*contribution > .94:
                bottoms[group.name] = min(bottoms[group.name],point[2])
    if not all(math.isfinite(v) for v in bottoms.values()):
        raise ValueError('Missing distal paddle samples')
    return {name:floor-z-.003 for name,z in bottoms.items()}, np.ptp(points[:,2])


def export_clip(mesh, rig, target):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in (rig,mesh):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.export_scene.fbx(filepath=str(target), use_selection=True, object_types={'MESH','ARMATURE'},
        add_leaf_bones=False, bake_anim_use_nla_strips=False, bake_anim_use_all_actions=False,
        bake_anim_simplify_factor=0, use_mesh_modifiers=False, axis_forward='X', axis_up='Z')


def steady_mantle(target):
    mesh, rig = load_model(target)
    scene = bpy.context.scene
    action = rig.animation_data.action
    start, end = map(round, action.frame_range)
    roots = [p for p in rig.pose.bones if p.parent is None]
    root_world, points = [], []
    body = np.unique([i for poly in mesh.data.polygons if poly.material_index == 0 for i in poly.vertices])
    for frame in range(start,end+1):
        scene.frame_set(frame)
        ev = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        vertices = np.empty(len(ev.data.vertices)*3,np.float32)
        ev.data.vertices.foreach_get('co',vertices)
        m = np.array(ev.matrix_world)
        points.append(vertices.reshape(-1,3)[body] @ m[:3,:3].T + m[:3,3])
        root_world.append([rig.matrix_world @ p.matrix for p in roots])
    points = np.array(points)
    height_order = np.argsort(points[:-1].mean(0)[:,2])
    count = max(3,len(body)//12)
    upper = points[:,height_order[-count:]].mean(1)
    lower = points[:,height_order[:count]].mean(1)
    pivot = (upper+lower)/2
    center = pivot[:-1].mean(0)
    for i,frame in enumerate(range(start,end+1)):
        scene.frame_set(frame)
        axis = Vector(upper[i]-lower[i]).normalized()
        correction = Quaternion().slerp(axis.rotation_difference(Vector((0,0,1))), .9)
        transform = (Matrix.Translation(Vector(.85*center+.15*pivot[i])) @ correction.to_matrix().to_4x4()
                     @ Matrix.Translation(-Vector(pivot[i])))
        for bone, world in zip(roots,root_world[i]):
            bone.rotation_mode = 'QUATERNION'
            bone.matrix = rig.matrix_world.inverted() @ transform @ world
            bone.keyframe_insert('location',frame=frame,group=bone.name)
            bone.keyframe_insert('rotation_quaternion',frame=frame,group=bone.name)
    scene.frame_start, scene.frame_end = start, end
    scene.frame_set(start)
    export_clip(mesh,rig,target)
    return body[height_order[-count:]], body[height_order[:count]]


def bake_cycle(number, source, target):
    if number == 2:
        smooth_dumbo(source, target)
        return steady_mantle(target)
    mesh, rig = load_model(source)
    # The bind pose is the base of the new action; previous animated scale/rotations must be cleared.
    rig.animation_data_clear()
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    scene = bpy.context.scene
    frames = {3:72, 5:36, 8:81}[number]
    scene.frame_start, scene.frame_end, scene.render.fps = 1, 1+frames, 24
    if number == 5:
        floor_offsets, model_height = crawl_feet(mesh)
        stride = measure(create_route(5))['speed_cm_s'][0] * (frames/24) * model_height / 100
    for frame in range(1,frames+2):
        t = (frame-1)/frames
        phase = math.tau*t
        if number == 3:
            for i in range(6):
                u = (i+.5)/6
                angle = (4+20*u)*math.sin(phase-3.9*u)
                rotate(rig,rig.pose.bones[f'Move{i}'],(0,0,1),angle,frame)
        elif number == 8:
            for side, sign in [('L',1),('R',-1)]:
                for i in range(5):
                    # Same vertical displacement on either side; wave travels from front to trailing edge.
                    angle = sign*(-32 + (24+7*i/4)*math.sin(phase-.57*i) + 3*math.sin(2*phase-1.14*i))
                    rotate(rig,rig.pose.bones[f'Fin{side}{i}'],(1,0,0),angle,frame)
        else:
            for pair in range(3):
                for side, side_phase in [('L',0),('R',.5)]:
                    name = f'Paddle_{pair}_{side}'
                    s = (t+side_phase+(pair%2)*.5)%1
                    swing = max(0, (s-.60)/.40)
                    # Constant backward motion in stance cancels forward travel on the floor.
                    dx = stride*(.30-s+swing-math.sin(math.tau*swing)/math.tau)
                    dz = floor_offsets[name]+.085*math.sin(math.pi*swing)**2
                    p = rig.pose.bones[name]
                    p.location = bone_axes(rig,p).inverted() @ Vector((dx,0,dz))
                    p.keyframe_insert('location',frame=frame,group=name)
    rig.animation_data.action.name = {3:'ContinuousBodyWave',5:'SeabedCrawl',8:'RayWingWave'}[number]
    if number == 5:
        # Put the lowest sole on the same reference plane throughout the cycle.
        ground = min((mesh.matrix_world @ v.co).z for v in mesh.data.vertices)
        correction = []
        for frame in range(1,frames+2):
            scene.frame_set(frame)
            ev = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
            coords = np.empty(len(ev.data.vertices)*3,np.float32)
            ev.data.vertices.foreach_get('co',coords)
            zrow = np.array(ev.matrix_world)[2]
            correction.append(ground - (coords.reshape(-1,3) @ zrow[:3]+zrow[3]).min())
        root = rig.pose.bones['Root']
        for frame,dz in enumerate(correction,1):
            root.location = bone_axes(rig,root).inverted() @ Vector((0,0,dz))
            root.keyframe_insert('location',frame=frame,group=root.name)
    scene.frame_set(1)
    export_clip(mesh,rig,target)

if __name__ == '__main__':
    number, source, target = sys.argv[sys.argv.index('--')+1:]
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.exists() or target.suffix.lower() != '.fbx':
        raise ValueError('새 후보 FBX 경로를 지정하세요.')
    bake_cycle(int(number), source, target)

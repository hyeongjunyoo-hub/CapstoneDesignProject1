"""Blender 내부에서만 사용하는 관측·사본 정리·리메시 함수."""

import math

import bpy
import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def activate(obj):
    bpy.ops.object.select_all(action='DESELECT')
    obj.hide_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def bounds(objects):
    points = [obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box]
    if not points:
        raise ValueError('표면 메시가 없습니다.')
    low = Vector([min(p[k] for p in points) for k in range(3)])
    high = Vector([max(p[k] for p in points) for k in range(3)])
    return low, high


def mesh_stats(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    boundary = sum(e.is_boundary for e in bm.edges)
    nonmanifold = sum(len(e.link_faces) > 2 for e in bm.edges)
    winding = sum(e.is_manifold and not e.is_contiguous for e in bm.edges)
    visited = set()
    components = 0
    for v in bm.verts:
        if v in visited:
            continue
        components += 1
        stack = [v]
        visited.add(v)
        while stack:
            at = stack.pop()
            for edge in at.link_edges:
                other = edge.other_vert(at)
                if other not in visited:
                    visited.add(other)
                    stack.append(other)
    bm.free()
    uv = []
    for layer in mesh.uv_layers:
        zero = nonfinite = 0
        for triangle in mesh.loop_triangles:
            a, b, c = [layer.data[i].uv for i in triangle.loops]
            if not all(math.isfinite(t) for p in (a, b, c) for t in p):
                nonfinite += 1
            elif (b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x) == 0:
                zero += 1
        uv.append({'name':layer.name, 'zero_area_triangles':zero, 'nonfinite_triangles':nonfinite,
                   'overlap_stretch_padding':'미검사: 겹침·늘어짐·밉 여백은 실제 텍스처로 확인 필요'})
    low, high = bounds([obj])
    return {'name':obj.name, 'vertices':len(mesh.vertices), 'polygons':len(mesh.polygons),
            'triangles':len(mesh.loop_triangles), 'quads':sum(len(p.vertices)==4 for p in mesh.polygons),
            'boundary_edges':boundary, 'nonmanifold_edges':nonmanifold,
            'inconsistent_winding_edges':winding, 'components_by_vertex_index':components,
            'zero_area_faces':sum(p.area == 0 for p in mesh.polygons), 'uv':uv,
            'materials':[slot.material.name if slot.material else None for slot in obj.material_slots],
            'custom_normals':mesh.has_custom_normals, 'world_bounds':[list(low),list(high)],
            'dimensions':list(high-low), 'location':list(obj.location),
            'rotation':list(obj.rotation_euler), 'scale':list(obj.scale),
            'modifiers':[{'name':m.name,'type':m.type} for m in obj.modifiers]}


def clean_mesh(obj):
    """좌표를 용접하지 않는다. 중복 면은 UV/슬롯/방향까지 동일할 때만 제거한다."""
    mesh = obj.data
    old_normals = [tuple(n.vector) for n in mesh.corner_normals]
    face_normals = {p.index:{mesh.loops[i].vertex_index:old_normals[i] for i in p.loop_indices}
                    for p in mesh.polygons}
    seen = set()
    remove = set()
    duplicate = zero = 0
    for face in mesh.polygons:
        if face.area == 0:
            remove.add(face.index)
            zero += 1
            continue
        corners = []
        for i in face.loop_indices:
            uv = tuple(tuple(layer.data[i].uv) for layer in mesh.uv_layers)
            corners.append((mesh.loops[i].vertex_index, uv, old_normals[i]))
        cycle = min(tuple(corners[j:]+corners[:j]) for j in range(len(corners)))
        key = (face.material_index, face.use_smooth, cycle)
        if key in seen:
            remove.add(face.index)
            duplicate += 1
        else:
            seen.add(key)
    used = {v for edge in mesh.edges for v in edge.vertices}
    loose = [v.index for v in mesh.vertices if v.index not in used]
    changed = bool(remove or loose)
    if changed:
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.verts.ensure_lookup_table()
        face_id = bm.faces.layers.int.new('__capstone_original_face')
        vertex_id = bm.verts.layers.int.new('__capstone_original_vertex')
        for face in bm.faces:
            face[face_id] = face.index
        for vert in bm.verts:
            vert[vertex_id] = vert.index
        bmesh.ops.delete(bm, geom=[bm.faces[i] for i in sorted(remove)], context='FACES_ONLY')
        delete_vertices = [v for v in bm.verts if not v.link_edges and not v.link_faces]
        bmesh.ops.delete(bm, geom=delete_vertices, context='VERTS')
        normals = [face_normals[face[face_id]][loop.vert[vertex_id]] for face in bm.faces for loop in face.loops]
        bm.faces.layers.int.remove(face_id)
        bm.verts.layers.int.remove(vertex_id)
        bm.to_mesh(mesh)
        bm.free()
        if normals and len(normals) == len(mesh.loops):
            mesh.normals_split_custom_set(normals)
        mesh.update()
    return {'changed':changed, 'exact_zero_area_faces_removed':zero,
            'identical_attribute_duplicate_faces_removed':duplicate,
            'initial_isolated_vertices':len(loose),
            'weld_holes_solidify':'실행하지 않음',
            'normal_handling':'삭제 후 남은 면의 코너 법선 유지' if changed else '기존 법선 유지'}


def world_tree(objects):
    vertices = []
    faces = []
    polygon_ids = []
    for obj in objects:
        mesh = obj.data
        mesh.calc_loop_triangles()
        offset = len(vertices)
        vertices.extend(obj.matrix_world @ v.co for v in mesh.vertices)
        for triangle in mesh.loop_triangles:
            faces.append(tuple(offset+i for i in triangle.vertices))
            polygon_ids.append((obj, triangle.polygon_index))
    if not faces:
        raise ValueError('삼각형 표면이 없습니다.')
    return BVHTree.FromPolygons(vertices, faces, all_triangles=True), polygon_ids


def shape_difference(source, result, sample_limit=2048):
    """양방향 샘플 최근접 거리. 합격 기준·완전한 Hausdorff 거리가 아니다."""
    def distances(a, b):
        tree, _ = world_tree(b)
        values = []
        total = sum(len(o.data.vertices) for o in a)
        stride = max(1, math.ceil(total/sample_limit))
        count = 0
        for obj in a:
            for vertex in obj.data.vertices:
                count += 1
                if count % stride:
                    continue
                found = tree.find_nearest(obj.matrix_world @ vertex.co)
                if found and found[0] is not None:
                    values.append(found[3])
        return {'samples':len(values), 'max':max(values,default=0),
                'mean':sum(values)/len(values) if values else None}
    low, high = bounds(source)
    return {'source_to_result':distances(source,result), 'result_to_source':distances(result,source),
            'units':'Blender scene units after FBX import', 'reference_bbox_diagonal':(high-low).length,
            'decision':'사람 확인 필요: 샘플 사이의 얇은 막 손실·전체 교차는 이 거리만으로 판정하지 않음'}


def remesh_object(obj, source, target_faces):
    # 리메시 후보의 사전 조건을 정리한다. 좌표/면을 삭제하지 않고 공유 관계만 분리한다.
    bm=bmesh.new()
    bm.from_mesh(obj.data)
    bad_edges=[edge for edge in bm.edges if len(edge.link_faces)>2]
    split_count=len(bad_edges)
    if bad_edges:
        bmesh.ops.split_edges(bm,edges=bad_edges,use_verts=True)
    inconsistent=sum(edge.is_manifold and not edge.is_contiguous for edge in bm.edges)
    if inconsistent or split_count:
        bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces))
        bm.to_mesh(obj.data)
        obj.data.update()
    bm.free()
    # 서로 떨어진 막/촉수는 각각 처리한다. 작은 조각은 버리거나 합치지 않는다.
    mesh=obj.data
    adjacency=[set() for _ in mesh.vertices]
    for edge in mesh.edges:
        a,b=edge.vertices
        adjacency[a].add(b)
        adjacency[b].add(a)
    groups={}
    component={}
    for vertex in range(len(mesh.vertices)):
        if vertex in component:
            continue
        number=len(groups)
        groups[number]=[]
        stack=[vertex]
        component[vertex]=number
        while stack:
            at=stack.pop()
            for neighbor in adjacency[at]:
                if neighbor not in component:
                    component[neighbor]=number
                    stack.append(neighbor)
    for face in mesh.polygons:
        groups[component[face.vertices[0]]].append(face)
    groups={k:v for k,v in groups.items() if v}
    component_details=[]
    if len(groups)>1:
        all_area=sum(face.area for faces in groups.values() for face in faces)
        pieces=[]
        try:
            for number,faces in groups.items():
                used=sorted({v for face in faces for v in face.vertices})
                mapping={old:new for new,old in enumerate(used)}
                data=bpy.data.meshes.new('Remesh_Component')
                data.from_pydata([mesh.vertices[v].co for v in used],[],
                                 [[mapping[v] for v in face.vertices] for face in faces])
                piece=bpy.data.objects.new('Remesh_Component',data)
                piece.matrix_world=obj.matrix_world.copy()
                bpy.context.scene.collection.objects.link(piece)
                pieces.append(piece)
                requested=max(16,round(target_faces*sum(face.area for face in faces)/max(all_area,1e-30)))
                status='small_component_preserved'
                if len(faces)>=128:
                    print(f'CAPSTONE_COMPONENT {number} faces={len(faces)} target={requested}',flush=True)
                    activate(piece)
                    finished=bpy.ops.object.quadriflow_remesh(use_mesh_symmetry=False,
                        use_preserve_sharp=True,use_preserve_boundary=True,preserve_attributes=False,
                        smooth_normals=True,mode='FACES',target_faces=requested,seed=0)
                    if 'FINISHED' not in finished:
                        raise ValueError(f'연결 부위 {number}의 리메시 실패. 작은 막 삭제/자동 재시도 없음.')
                    status='remeshed_once'
                component_details.append({'component':number,'before_faces':len(faces),
                    'requested_faces':requested,'actual_faces':len(piece.data.polygons),'status':status})
            vertices=[]
            polygons=[]
            for piece in pieces:
                offset=len(vertices)
                vertices.extend(v.co.copy() for v in piece.data.vertices)
                polygons.extend([offset+v for v in face.vertices] for face in piece.data.polygons)
            combined=bpy.data.meshes.new('Outer_Remesh_Combined')
            combined.from_pydata(vertices,[],polygons)
            for slot in source.material_slots:
                combined.materials.append(slot.material)
            for face in combined.polygons:
                face.use_smooth=True
            obj.data=combined
        finally:
            for piece in pieces:
                bpy.data.objects.remove(piece,do_unlink=True)
    activate(obj)
    result = {'FINISHED'} if component_details else bpy.ops.object.quadriflow_remesh(use_mesh_symmetry=False,
            use_preserve_sharp=True, use_preserve_boundary=True, preserve_attributes=True,
            smooth_normals=True, mode='FACES', target_faces=target_faces, seed=0)
    if 'FINISHED' not in result or not obj.data.polygons:
        raise ValueError('사각형 리메시가 완료되지 않았습니다. 자동 Voxel 대체·재시도 없음.')
    # 여러 원본 슬롯의 대응은 최근접 원본 면 기준의 후보 할당이다.
    if len(source.material_slots)>1:
        tree, mapping = world_tree([source])
        obj.data.materials.clear()
        for slot in source.material_slots:
            obj.data.materials.append(slot.material)
        for face in obj.data.polygons:
            nearest = tree.find_nearest(obj.matrix_world @ face.center)
            if nearest and nearest[2] is not None:
                original_obj, original_face = mapping[nearest[2]]
                face.material_index = original_obj.data.polygons[original_face].material_index
    return {'method':'QUADRIFLOW', 'requested_faces':target_faces, 'actual_faces':len(obj.data.polygons),
            'preserve_boundary':True, 'preserve_sharp':True, 'symmetry':False,
            'status':'candidate_created', 'rigging_ready':'미검증',
            'preparation':{'nonmanifold_edges_split':split_count,'inconsistent_edges_before_orientation':inconsistent,
                           'action':'사본의 공유 관계 분리·일관된 방향 계산. 좌표 변경/구멍 메우기 없음',
                           'absolute_inside_outside':'사람 확인 필요'},'components':component_details}

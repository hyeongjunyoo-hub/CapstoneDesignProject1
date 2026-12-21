"""선택 폴더의 이미지에만 접근하고 리메시 후보로 색/수치/법선을 베이크한다."""

import shutil
from pathlib import Path

import bpy
from bpy_extras import image_utils

from geometry import activate, bounds, shape_difference
from storage import snapshot_copy
from texture_roles import known_maps


def restrict_image_loading(paths):
    """FBX의 절대 이미지 경로를 따라가지 않고 명시적으로 복사한 이미지에서만 찾는다."""
    paths = [Path(p).resolve() for p in paths]
    unresolved = []
    original = image_utils.load_image

    def selected_only(imagepath, *args, **kwargs):
        normalized = str(imagepath).replace('\\', '/')
        exact = Path(normalized).resolve()
        if exact in paths:
            return bpy.data.images.load(str(exact), check_existing=True)
        matches = [p for p in paths if p.name.casefold() == normalized.rsplit('/',1)[-1].casefold()]
        if len(matches) == 1:
            return bpy.data.images.load(str(matches[0]), check_existing=True)
        unresolved.append(normalized)
        return bpy.data.images.new('UNRESOLVED_' + normalized.rsplit('/',1)[-1], 1, 1)

    image_utils.load_image = selected_only
    return original, unresolved


def connect_known_maps(objects, paths):
    maps = known_maps(paths)
    connections = []
    for obj in objects:
        if not obj.data.materials:
            mat = bpy.data.materials.new('M_Outer_Neutral_Untextured')
            mat.use_nodes = True
            obj.data.materials.append(mat)
        if len(obj.data.materials) != 1:
            continue
        mat = obj.data.materials[0]
        mat.use_nodes = True
        principled = next((n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED'),None)
        if principled is None:
            continue
        for role, path in maps.items():
            slot = {'color':'Base Color','roughness':'Roughness','metallic':'Metallic'}[role]
            image = bpy.data.images.load(str(path),check_existing=True)
            image.colorspace_settings.name = 'sRGB' if role=='color' else 'Non-Color'
            node = mat.node_tree.nodes.new('ShaderNodeTexImage')
            node.image = image
            mat.node_tree.links.new(node.outputs['Color'],principled.inputs[slot])
            connections.append({'object':obj.name,'role':role,'file':path.name,
                                'basis':'명시적인 파일명. 합본 채널·발광·투명도 추정 안 함'})
    return connections


def preserve_images(job, allowed_images):
    records = []
    allowed = {str(Path(p).resolve()):Path(p) for p in allowed_images}
    for source in allowed.values():
        relative=source.relative_to(job/'input')
        destination=job/'textures/original'/relative
        destination.parent.mkdir(parents=True,exist_ok=True)
        snapshot_copy(source,destination)
        records.append({'file':destination.relative_to(job).as_posix(),
                        'role':'합본 참고 사본. 채널 해석 안 함' if source.name.lower().endswith('_metallic_roughness.png') else '선택한 원본 텍스처 사본',
                        'color_space':'실제 연결/맵 용도에 따라 확인 필요'})
    for i,image in enumerate(list(bpy.data.images)):
        if image.name in {'Render Result','Viewer Node'} or image.name.startswith('UNRESOLVED_'):
            continue
        source = Path(bpy.path.abspath(image.filepath)).resolve() if image.filepath else None
        if source and str(source) in allowed:
            relative = source.relative_to(job/'input')
            destination = job/'textures/original'/relative
            destination.parent.mkdir(parents=True,exist_ok=True)
            snapshot_copy(source,destination)
            image.filepath = '//' + destination.relative_to(job).as_posix()
            record=next(item for item in records if item['file']==destination.relative_to(job).as_posix())
            record.update(color_space=image.colorspace_settings.name,role='기존 이미지, 머티리얼 연결 유지',
                          lighting_or_glow_baked_in='사람 확인 필요')
        elif image.packed_file:
            destination = job/'textures/embedded'/f'{i:03d}.png'
            destination.parent.mkdir(parents=True,exist_ok=True)
            image.filepath_raw = str(destination)
            image.file_format = 'PNG'
            image.save()
            image.filepath = '//' + destination.relative_to(job).as_posix()
            records.append({'file':destination.relative_to(job).as_posix(),
                            'color_space':image.colorspace_settings.name,'role':'FBX에 포함된 이미지 사본'})
    return records


def bake_remesh(source, target, job, index, *, preserve_uv=False, roles=None):
    """새 UV로 색상/수치 베이크. 조명·발광은 색상에 더하지 않는다."""
    has_uv = bool(source.data.uv_layers)
    has_images = any(n.type=='TEX_IMAGE' and n.image and
                     (n.image.packed_file or Path(bpy.path.abspath(n.image.filepath)).is_file()) and
                     not n.image.name.startswith('UNRESOLVED_')
                     for mat in source.data.materials if mat and mat.use_nodes for n in mat.node_tree.nodes)
    color_available=has_uv and has_images
    activate(target)
    if preserve_uv:
        if not target.data.uv_layers:
            raise ValueError('기존 정리본에 보존할 UV0가 없습니다.')
    else:
        for layer in list(target.data.uv_layers):
            target.data.uv_layers.remove(layer)
        target.data.uv_layers.new(name='UV0')
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.smart_project(angle_limit=1.1519173,island_margin=0.02)
        bpy.ops.object.mode_set(mode='OBJECT')
    originals = list(source.data.materials)
    while len(target.data.materials) < max(1,len(originals)):
        target.data.materials.append(None)
    target_mats=[]
    for i in range(len(target.data.materials)):
        mat=(target.data.materials[i].copy() if preserve_uv and target.data.materials[i] else
             originals[i].copy() if not color_available and i<len(originals) and originals[i]
             else bpy.data.materials.new(f'M_Outer_{index:02d}_{i:02d}'))
        mat.name=f'M_Outer_{index:02d}_{i:02d}'
        mat.use_nodes=True
        target.data.materials[i]=mat
        target_mats.append(mat)
    for mat in originals:
        if mat and mat.use_nodes:
            for node in mat.node_tree.nodes:
                if node.type=='TEX_IMAGE' and node.image and not node.image.packed_file:
                    node.image.reload()
    image_sizes=[max(n.image.size) for mat in originals if mat and mat.use_nodes
                 for n in mat.node_tree.nodes if n.type=='TEX_IMAGE' and n.image and max(n.image.size)>0]
    size=min(4096,max(image_sizes,default=1024))
    scene=bpy.context.scene
    scene.render.engine='CYCLES'
    scene.cycles.device='CPU'
    scene.cycles.samples=1
    scene.render.threads_mode='FIXED'
    scene.render.threads=4
    low,high=bounds([source])
    diagonal=(high-low).length
    sampled=shape_difference([source],[target],sample_limit=1024)
    measured=max(sampled['source_to_result']['max'],sampled['result_to_source']['max'])
    cage=min(diagonal*0.05,max(diagonal*0.002,measured*1.2+diagonal*0.001))
    ray_distance=min(diagonal*0.20,max(cage*3,diagonal*0.01))
    records=[]
    old_hide=source.hide_render
    source.hide_render=False
    original_materials=list(source.data.materials)
    try:
        for role in (roles if roles is not None else ['color','roughness','metallic','normal'] if color_available else ['normal']):
            # 원본 Base Color 입력만 쓰고 원본 조명/발광 출력은 더하지 않는다.
            if role!='normal':
                for i,original in enumerate(originals):
                    mat=original.copy() if original else bpy.data.materials.new('NeutralSource')
                    mat.use_nodes=True
                    source.data.materials[i]=mat
                    nodes=mat.node_tree.nodes
                    principled=next((n for n in nodes if n.type=='BSDF_PRINCIPLED'),None)
                    output=next((n for n in nodes if n.type=='OUTPUT_MATERIAL'),None) or nodes.new('ShaderNodeOutputMaterial')
                    emit=nodes.new('ShaderNodeEmission')
                    input_name={'color':'Base Color','roughness':'Roughness','metallic':'Metallic'}[role]
                    if principled:
                        inp=principled.inputs[input_name]
                        if inp.is_linked:
                            mat.node_tree.links.new(inp.links[0].from_socket,emit.inputs['Color'])
                        else:
                            v=inp.default_value
                            emit.inputs['Color'].default_value=tuple(v) if role=='color' else (v,v,v,1)
                    mat.node_tree.links.new(emit.outputs[0],output.inputs['Surface'])
            else:
                for i,original in enumerate(originals):
                    source.data.materials[i]=original
            image=bpy.data.images.new(f'{index:02d}_{role}',width=size,height=size,alpha=False)
            image.colorspace_settings.name='sRGB' if role=='color' else 'Non-Color'
            if role=='normal':
                image.generated_color=(0.5,0.5,1,1)
            for mat in target_mats:
                node=mat.node_tree.nodes.new('ShaderNodeTexImage')
                node.image=image
                mat.node_tree.nodes.active=node
                node.select=True
            activate(target)
            source.hide_set(False)
            source.select_set(True)
            kwargs={'type':'NORMAL' if role=='normal' else 'EMIT','use_selected_to_active':True,
                    'cage_extrusion':cage,'max_ray_distance':ray_distance,'margin':16,
                    'use_clear':role!='normal'}
            if role=='normal':
                kwargs.update(normal_space='TANGENT',normal_r='POS_X',normal_g='NEG_Y',normal_b='POS_Z')
            bpy.ops.object.bake(**kwargs)
            ending={'color':'texture','roughness':'texture_roughness','metallic':'texture_metallic',
                    'normal':'texture_normal_directx'}[role]
            path=job/'textures/baked'/f'surface_{index:02d}_{ending}.png'
            path.parent.mkdir(parents=True,exist_ok=True)
            image.filepath_raw=str(path)
            image.file_format='PNG'
            image.save()
            image.filepath='//'+path.relative_to(job).as_posix()
            if role!='normal':
                for mat in target_mats:
                    shader=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
                    node=mat.node_tree.nodes.new('ShaderNodeTexImage')
                    node.image=image
                    slot={'color':'Base Color','roughness':'Roughness','metallic':'Metallic'}[role]
                    mat.node_tree.links.new(node.outputs['Color'],shader.inputs[slot])
            else:
                # 파일은 Unreal용 DirectX. Blender 확인 화면에서만 Green을 반전한다.
                for mat in target_mats:
                    tree=mat.node_tree
                    shader=next(n for n in tree.nodes if n.type=='BSDF_PRINCIPLED')
                    texture=tree.nodes.new('ShaderNodeTexImage')
                    texture.image=image
                    split=tree.nodes.new('ShaderNodeSeparateXYZ')
                    invert=tree.nodes.new('ShaderNodeMath')
                    invert.operation='SUBTRACT'
                    invert.inputs[0].default_value=1
                    combine=tree.nodes.new('ShaderNodeCombineXYZ')
                    normal=tree.nodes.new('ShaderNodeNormalMap')
                    tree.links.new(texture.outputs['Color'],split.inputs[0])
                    tree.links.new(split.outputs['Y'],invert.inputs[1])
                    tree.links.new(split.outputs['X'],combine.inputs['X'])
                    tree.links.new(invert.outputs[0],combine.inputs['Y'])
                    tree.links.new(split.outputs['Z'],combine.inputs['Z'])
                    tree.links.new(combine.outputs[0],normal.inputs['Color'])
                    tree.links.new(normal.outputs[0],shader.inputs['Normal'])
            records.append({'role':role,'file':path.relative_to(job).as_posix(),'resolution':size,
                            'color_space':'sRGB' if role=='color' else 'linear / Non-Color',
                            'channels':'RGB same scalar' if role in {'roughness','metallic'} else 'RGB',
                            'normal_convention':'DirectX tangent / Green -Y; Blender 확인용 연결에서만 Green 반전' if role=='normal' else None})
    finally:
        for i,original in enumerate(original_materials):
            source.data.materials[i]=original
        source.hide_render=old_hide
        source.hide_set(True)
    return {'status':'baked_candidate' if color_available else 'normal_only_missing_source_color',
            'source_uv':has_uv,'source_images':has_images,'maps':records,
            'color_transfer':'원본 입력에서 전달' if color_available else '미완료: 원본 UV/텍스처 없어 컨셉 색·무늬를 새로 추정하지 않음',
            'uv_method':'existing UV0 unchanged; bake margin 16px' if preserve_uv else 'Smart UV Project; island margin 0.02; bake margin 16px',
            'projection':{'cage_extrusion':cage,'max_ray_distance':ray_distance,
                          'basis':'원본/리메시 양방향 표면 샘플 거리로 설정한 후보. 접힌 막의 투사 품질은 사람 확인 필요',
                          'normal_missed_ray_background':'neutral tangent normal (0.5,0.5,1)'},
            'color_source':'원본 Base Color 입력만. 조명/Emission 출력은 합산하지 않음. 원본 이미지 자체의 구움은 사람 확인 필요',
            'unverified':['접힌 막의 투사 오염·누락','UV 늘어짐·겹침·밉맵 품질','컨셉과의 색/무늬 일치']}


def prepare_existing_surface(source, target, job, index, allowed):
    """면/정점/UV를 유지하고 분리 맵은 원본 바이트로 전달한다. Normal만 기하에서 생성한다."""
    import hashlib
    import struct
    if len(source.data.materials) != 1 or not source.data.uv_layers:
        raise ValueError('기존 면 유지 전달은 메시별 슬롯1·유효 UV0이 필요합니다.')
    maps = known_maps(allowed)
    if set(maps) != {'color','roughness','metallic'}:
        raise ValueError('색상/거칠기/금속성 분리 맵을 확인할 수 없습니다. 합본 채널은 추정하지 않습니다.')
    def topology_uv(obj):
        h = hashlib.sha256()
        for v in obj.data.vertices:h.update(struct.pack('<3d',*v.co))
        for p in obj.data.polygons:
            h.update(struct.pack('<I',len(p.vertices)))
            for v in p.vertices:h.update(struct.pack('<I',v))
        for layer in obj.data.uv_layers:
            for uv in layer.data:h.update(struct.pack('<2d',*uv.uv))
        return h.hexdigest()
    before = topology_uv(target)
    transfer = bake_remesh(source,target,job,index,preserve_uv=True,roles=['normal'])
    records = list(transfer['maps'])
    copied=[]
    for role,path in maps.items():
        destination=job/'textures/baked'/path.name
        destination.parent.mkdir(parents=True,exist_ok=True)
        snapshot_copy(path,destination)
        copied.append(destination)
        records.append({'role':role,'file':destination.relative_to(job).as_posix(),
                        'source_file':path.relative_to(job).as_posix(),
                        'transfer':'original_bytes_unchanged','color_space':'sRGB' if role=='color' else 'linear / Non-Color'})
    connect_known_maps([target],copied)
    after=topology_uv(target)
    if before != after:raise ValueError('기존 면/좌표/UV가 변경됐습니다. 결과를 채택하지 마세요.')
    return {**transfer,'status':'existing_uv_maps_preserved','maps':records,
            'geometry_uv_before':before,'geometry_uv_after':after,'remesh':'not_performed',
            'color_transfer':'원본 색상/거칠기/금속성 바이트 그대로 복사. 재투사 없음',
            'normal_note':'기하에서 새로 생성한 DirectX Normal 후보. 원본 Normal 규약 추정 없음. UE 강도 기본0.'}

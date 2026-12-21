"""UE 에디터에서 한 번 실행: 새 리깅 에셋 + 루프 유영 + 자동 이동 Sequence.

Python은 런타임 Tick에 사용하지 않는다. 현재 레벨에 새 Actor만 생성하며 기존
메시·재질·Actor를 덮어쓰지 않는다. 실제 UE 실행 확인 전의 전달 코드다.
"""
import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4


def create_variants(folder,ue,destination,config,textures):
    """기존 고정 UV 무늬 그래프를 재사용하며 관절 유영에 WPO를 더하지 않는다."""
    if not config.get('looks'):return {}
    import runpy
    graph=runpy.run_path(str(Path(folder)/'confirmed_builder.py'))['make_graph']
    tools=ue.AssetToolsHelpers.get_asset_tools();lib=ue.MaterialEditingLibrary
    variants={(look['name'],preview):[] for look in config['looks'] for preview in (False,True)}
    art={}
    anatomy=config.get('anatomical_design')
    artwork=({name:{'RegionDesign':path} for name,path in anatomy['textures'].items()}
             if anatomy else config.get('art_tiles',{}))
    for name,pair in artwork.items():
        art[name]={}
        for role,source in pair.items():
            task=ue.AssetImportTask()
            for k,v in dict(filename=str(Path(folder)/source),destination_path=destination+'/Textures',
                            destination_name=name+'_'+role,automated=True,replace_existing=False,save=False).items():
                task.set_editor_property(k,v)
            tools.import_asset_tasks([task]);paths=task.get_editor_property('imported_object_paths')
            if len(paths)!=1:raise RuntimeError('배색 텍스처 임포트 실패: '+source)
            image=ue.load_asset(paths[0]);image.set_editor_property('srgb',True)
            ue.EditorAssetLibrary.save_loaded_asset(image);art[name][role]=image
    for index,binding in enumerate(config['bindings']):
        role_textures={}
        for role in ['base','emission','opacity','roughness','metallic','shell_region','part_region']:
            source=(config.get('surface_regions') or {}).get('mask') if role=='shell_region' else binding.get(role)
            if not source:continue
            key=(source,role)
            if key not in textures:
                task=ue.AssetImportTask()
                for k,v in {'filename':str(Path(folder)/source),'destination_path':destination+'/Textures',
                    'destination_name':role+'_'+hashlib.sha256(source.encode()).hexdigest()[:12],
                    'automated':True,'replace_existing':False,'save':False}.items():task.set_editor_property(k,v)
                tools.import_asset_tasks([task]);paths=task.get_editor_property('imported_object_paths')
                if len(paths)!=1:raise RuntimeError('무늬용 텍스처 임포트 실패: '+source)
                texture=ue.load_asset(paths[0]);texture.set_editor_property('srgb',role in {'base','emission'})
                if role not in {'base','emission'}:texture.set_editor_property('compression_settings',ue.TextureCompressionSettings.TC_MASKS)
                ue.EditorAssetLibrary.save_loaded_asset(texture);textures[key]=texture
            role_textures[role]=textures[key]
        master=tools.create_asset('M_Patterns_S'+str(index),destination,ue.Material,ue.MaterialFactoryNew())
        if art:role_textures.update(next(iter(art.values())))
        graph_config={'swim':{'mode':'none'},'mesh':config['mesh']}
        if anatomy:graph_config['anatomical_uv']=anatomy['uv_channel']
        graph(ue,master,binding,role_textures,graph_config)
        ue.EditorAssetLibrary.save_loaded_asset(master)
        for look in config['looks']:
            rgb=[int(look['color'][i:i+2],16)/255 for i in (1,3,5)]
            rgb=[c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4 for c in rgb]
            for preview in (False,True):
                name=('MI_LookDev_' if preview else 'MI_')+look['name']+'_S'+str(index)
                instance=tools.create_asset(name,destination,ue.MaterialInstanceConstant,ue.MaterialInstanceConstantFactoryNew())
                lib.set_material_instance_parent(instance,master)
                if look['name'] in art:
                    for role,image in art[look['name']].items():
                        if not lib.set_material_instance_texture_parameter_value(instance,role,image):raise RuntimeError(role)
                    if anatomy:
                        settings={'Reveal':1 if preview else 0,'PatternStrength':1,
                                  'MembraneOpacity':.96 if preview else .25}
                        for key,value in settings.items():
                            if not lib.set_material_instance_scalar_parameter_value(instance,key,value):
                                raise RuntimeError('부위별 재질 설정 실패: '+key)
                        lib.update_material_instance(instance)
                        ue.EditorAssetLibrary.save_loaded_asset(instance)
                        variants[(look['name'],preview)].append(instance)
                        continue
                    if not lib.set_material_instance_scalar_parameter_value(instance,'PigmentAmount',1):raise RuntimeError('PigmentAmount')
                for k,v in {'PatternScale':look['scale'],'PatternMode':['spots','cells','rays','waves','rings','chevrons','lace','bars'].index(look['pattern']),
                            'PatternStrength':look['strength'],'Reveal':1 if preview else 0}.items():
                    if not lib.set_material_instance_scalar_parameter_value(instance,k,v):raise RuntimeError('무늬 파라미터 설정 실패: '+k)
                if not lib.set_material_instance_vector_parameter_value(instance,'PatternColor',ue.LinearColor(*rgb,1)):
                    raise RuntimeError('무늬 색상 설정 실패')
                layout=config.get('placement',{}).get(look['name'])
                if layout:
                    for k,v in {'BodyCenter':layout['offset'],'BodyWidth':layout['width'],'FinScale':look['scale']*layout['ratio'],
                                'FinWidth':layout['fin_width'],'FinCenter':layout['fin_center'],'FinStrength':layout['intensity'],'FinMode':['spots','cells','rays','waves','rings','chevrons','lace','bars'].index(layout['fin'])}.items():
                        if not lib.set_material_instance_scalar_parameter_value(instance,k,v):raise RuntimeError('부위 설정 실패: '+k)
                    values=[int(layout['tint'][i:i+2],16)/255 for i in (1,3,5)]
                    rgb_fin=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values]
                    if not lib.set_material_instance_vector_parameter_value(instance,'FinColor',ue.LinearColor(*rgb_fin,1)):raise RuntimeError('부속지 색상 설정 실패')
                regions=config.get('surface_regions')
                if regions:
                    tint=regions['shell_tints'][look['name']]
                    values=[int(tint[i:i+2],16)/255 for i in (1,3,5)]
                    values=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values]
                    if not lib.set_material_instance_vector_parameter_value(instance,'ShellTint',ue.LinearColor(*values,1)):
                        raise RuntimeError('등껍질 색상 설정 실패')
                lib.update_material_instance(instance);ue.EditorAssetLibrary.save_loaded_asset(instance)
                variants[(look['name'],preview)].append(instance)
    return variants


def checked_bundle(folder):
    folder=Path(folder).resolve()
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    for name,sha in manifest['files'].items():
        path=folder/name
        if (Path(name).is_absolute() or '\\' in name or '..' in Path(name).parts or path.is_symlink()
                or not path.resolve().is_relative_to(folder) or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest()!=sha):
            raise ValueError('전달 파일 변경/누락: '+name)
    return json.loads((folder/'bundle.json').read_text(encoding='utf-8'))


def crawl_floor_levels(ue, actor, selected, origin, route, radius, height):
    """Bake the first static walkable surface underneath the authored path in the editor."""
    levels = []
    for x,y,*_ in route[:-1]:
        px,py = origin.x + radius*x, origin.y + radius*y
        hit = ue.SystemLibrary.line_trace_single_for_objects(
            actor, ue.Vector(px,py,origin.z+height), ue.Vector(px,py,origin.z-4*height),
            [ue.ObjectTypeQuery.OBJECT_TYPE_QUERY1], True, [actor,*selected], ue.DrawDebugTrace.NONE)
        if hit is None:
            levels.append(None)
            continue
        fields = hit.to_tuple()
        levels.append(fields[5].z if fields[0] and not fields[1] and fields[7].z > .65 else None)
    known = [i for i,z in enumerate(levels) if z is not None]
    if not known:
        ue.log_warning('보행 경로에 충돌 바닥이 없어 지정한 중심 Z를 바닥 높이로 사용합니다.')
        return [origin.z]*len(route)
    if len(known) < len(levels):
        ue.log_warning('바닥 충돌이 끊긴 구간은 양 끝의 바닥 높이를 이어서 사용합니다.')
        for left,right in zip(known,known[1:]+[known[0]+len(levels)]):
            for i in range(left+1,right):
                t = (i-left)/(right-left)
                levels[i % len(levels)] = (1-t)*levels[left]+t*levels[right % len(levels)]
    return levels+[levels[0]]


def configure_exhibit(ue, actor, config, subsystem, selected, origin, height_cm, forward_yaw):
    exhibit = config['exhibit_motion']
    motion = actor.get_component_by_class(ue.ExhibitTravelComponent)
    if not motion:
        raise ValueError('기존 생물에 Exhibit Travel 컴포넌트를 먼저 추가하세요.')
    actor.modify()
    motion.modify()
    for key, value in exhibit.items():
        motion.set_editor_property(key, getattr(ue.ExhibitPath, value) if key == 'path_shape' else value)
    motion.set_editor_property('forward_yaw', forward_yaw)
    motion.set_editor_property('foot_offset_cm', height_cm*config['settings'].get('floor_clearance_fraction', 0))
    # Use the level instance, including its translation, rotation and scale.
    rigs = [a for a in subsystem.get_all_level_actors()
            if a.get_class().get_name() == 'NDC_DeepSea_3Wall_C']
    rig = selected[0] if len(selected) == 1 and selected[0] in rigs else (rigs[0] if len(rigs)==1 else None)
    if rig:
        motion.set_editor_property('projection_rig', rig)
    else:
        ue.log_warning('3면 기준 Actor를 특정하지 못해 임시 시점을 사용합니다. Exhibit Motion → Projection Rig에 이 레벨의 nDisplay Actor를 지정하세요.')
    motion.set_editor_property('fallback_view', ue.Transform(location=origin if origin is not None else ue.Vector(0,0,50)))
    motion.preview_start()
    subsystem.set_selected_level_actors([actor])
    ue.log('생물의 ExhibitMotion 컴포넌트에서 Swim Rate, Travel Rate, Path Shape, Wall Width Cm을 조절하세요. 레벨 저장 후 Play로 확인하세요.')
    return motion


def configure_selected_motion(folder, ue):
    config = checked_bundle(folder)
    if not config.get('exhibit_motion') or not hasattr(ue, 'ExhibitTravelComponent'):
        raise ValueError('전시 이동 플러그인과 현재 전달 ZIP을 확인하세요.')
    subsystem = ue.get_editor_subsystem(ue.EditorActorSubsystem)
    selected = list(subsystem.get_selected_level_actors())
    if len(selected) != 1:
        raise ValueError('설정을 적용할 기존 생물 한 마리를 선택하세요.')
    actor = selected[0]
    meshes = actor.get_components_by_class(ue.SkeletalMeshComponent)
    if len(meshes) != 1 or [str(s) for s in meshes[0].get_material_slot_names()] != [b['slot'] for b in config['bindings']]:
        raise ValueError('선택한 생물의 스켈레탈 메시와 전달본 슬롯을 확인하세요.')
    component = meshes[0]
    mesh = component.get_skeletal_mesh_asset()
    if mesh is None:
        raise ValueError('기존 생물의 스켈레탈 메시가 비어 있습니다.')
    height = 2 * mesh.get_bounds().box_extent.z * abs(component.get_world_scale().z)
    with ue.ScopedEditorTransaction('Apply exhibit travel settings'):
        return configure_exhibit(ue, actor, config, subsystem, selected, None, height, 0)


def create(folder, ue, origin=None, radius_cm=None, height_cm=100, forward_yaw=0, look_name=None, preview=False):
    config=checked_bundle(folder)
    # Passing radius_cm explicitly keeps the original world-space sequence workflow.
    exhibit = config.get('exhibit_motion') if radius_cm is None else None
    radius_cm = 300 if radius_cm is None else radius_cm
    swimmer_class = None
    if exhibit:
        swimmer_class = ue.load_class(None, '/Script/CreatureExhibitMotion.ExhibitSwimmer')
        if not swimmer_class:
            raise RuntimeError('먼저 이 ZIP의 Plugins/CreatureExhibitMotion을 프로젝트에 설치·빌드하고 에디터를 다시 여세요. 먼저읽기.html에 Windows 설치 순서가 있습니다.')
    if look_name is not None and look_name not in [x['name'] for x in config.get('looks',[])]:
        raise ValueError('저장된 무늬 이름을 선택하세요.')
    for n,value in [('radius_cm',radius_cm),('height_cm',height_cm),('forward_yaw',forward_yaw)]:
        if type(value) not in {int,float} or not math.isfinite(value):raise ValueError(n+'은 유한한 숫자여야 합니다.')
    if not 20<=radius_cm<=5000 or not 5<=height_cm<=2000:raise ValueError('이동 반경20~5000cm, 생물 높이5~2000cm 범위입니다.')
    required=['EditorActorSubsystem','SkeletalMeshActor','FbxImportUI','MovieScene3DTransformTrack',
              'MovieSceneScriptingDoubleChannel','LevelSequenceFactoryNew','LevelSequenceActor']
    if exhibit:
        required=['EditorActorSubsystem','FbxImportUI','ExhibitTravelComponent','ExhibitPath']
    missing=[name for name in required if not hasattr(ue,name)]
    if missing:raise RuntimeError('Python Editor Script/Sequencer Scripting 플러그인 또는 API 확인 필요: '+', '.join(missing))
    destination='/Game/CreatureAgent/Rigged/'+uuid4().hex
    ue.log('새 후보 생성 경로: '+destination+' (기존 에셋/Actor는 덮어쓰지 않습니다.)')
    tools=ue.AssetToolsHelpers.get_asset_tools()
    task=ue.AssetImportTask()
    task.set_editor_property('filename',str(Path(folder)/'Model/rigged.fbx'))
    task.set_editor_property('destination_path',destination)
    task.set_editor_property('automated',True);task.set_editor_property('replace_existing',False)
    task.set_editor_property('save',True)
    options=ue.FbxImportUI()
    for key,val in {'import_mesh':True,'import_as_skeletal':True,'import_animations':True,
                    'import_materials':False,'import_textures':False,
                    'create_physics_asset':False,
                    'automated_import_should_detect_type':False}.items():options.set_editor_property(key,val)
    options.set_editor_property('mesh_type_to_import',ue.FBXImportType.FBXIT_SKELETAL_MESH)
    task.set_editor_property('options',options)
    tools.import_asset_tasks([task])
    paths=set(task.get_editor_property('imported_object_paths'))
    paths.update(ue.EditorAssetLibrary.list_assets(destination,recursive=True,include_folder=False))
    assets=[ue.load_asset(p) for p in sorted(paths)]
    meshes=[a for a in assets if isinstance(a,ue.SkeletalMesh)]
    animations=[a for a in assets if isinstance(a,ue.AnimSequence) and a.get_editor_property('sequence_length')>0]
    if len(meshes)!=1 or len(animations)!=1:
        raise RuntimeError('새 임포트 결과에서 단일 SkeletalMesh/길이>0 AnimSequence를 찾지 못했습니다. 생성된 새 폴더만 확인하세요: '+destination)
    mesh=meshes[0];animation=animations[0]
    if mesh.get_editor_property('skeleton')!=animation.get_editor_property('skeleton'):
        raise RuntimeError('Skeleton 불일치. Actor 생성은 중단했습니다.')
    mesh_slots=[str(m.get_editor_property('material_slot_name')) for m in mesh.get_editor_property('materials')]
    if mesh_slots != [b['slot'] for b in config['bindings']]:
        raise RuntimeError('새 FBX의 슬롯 이름/순서가 원본과 다릅니다. 재질 자동 연결을 중단했습니다.')
    subsystem=ue.get_editor_subsystem(ue.EditorActorSubsystem)
    selected=list(subsystem.get_selected_level_actors())
    inherited=[]
    if len(selected)==1:
        components=[c for c in selected[0].get_components_by_class(ue.MeshComponent)
                    if c.get_num_materials()==len(mesh_slots)]
        if len(components)==1:
            old=components[0]
            if [str(s) for s in old.get_material_slot_names()]==mesh_slots:
                inherited=[old.get_material(i) for i in range(len(mesh_slots))]
                if any(m is None for m in inherited):inherited=[]
                if origin is None:origin=selected[0].get_actor_location()
    # 원래 UV용 맵 역할은 Agent에서 확인한 값만 사용한다.
    materials=[];imported_textures={}
    for index,binding in enumerate(config['bindings'] if not inherited else []):
        material=tools.create_asset('M_Source_'+str(index),destination,ue.Material,ue.MaterialFactoryNew())
        library=ue.MaterialEditingLibrary
        for role,prop in [('base','MP_BASE_COLOR'),('roughness','MP_ROUGHNESS'),('metallic','MP_METALLIC')]:
            source=binding.get(role)
            if not source:continue
            imp=ue.AssetImportTask();imp.set_editor_property('filename',str(Path(folder)/source))
            imp.set_editor_property('destination_path',destination+'/Textures');imp.set_editor_property('automated',True)
            imp.set_editor_property('replace_existing',False);imp.set_editor_property('save',True)
            tools.import_asset_tasks([imp])
            paths=imp.get_editor_property('imported_object_paths')
            if len(paths)!=1:raise RuntimeError('텍스처 임포트 실패: '+source)
            texture=ue.load_asset(paths[0]);texture.set_editor_property('srgb',role=='base')
            if role!='base':texture.set_editor_property('compression_settings',ue.TextureCompressionSettings.TC_MASKS)
            ue.EditorAssetLibrary.save_loaded_asset(texture)
            imported_textures[(source,role)]=texture
            node=library.create_material_expression(material,ue.MaterialExpressionTextureSample)
            node.set_editor_property('texture',texture)
            node.set_editor_property('sampler_type',ue.MaterialSamplerType.SAMPLERTYPE_COLOR if role=='base' else ue.MaterialSamplerType.SAMPLERTYPE_MASKS)
            library.connect_material_property(node,'RGB' if role=='base' else 'R',getattr(ue.MaterialProperty,prop))
        library.recompile_material(material);ue.EditorAssetLibrary.save_loaded_asset(material);materials.append(material)
    if inherited:materials=inherited
    variants=create_variants(folder,ue,destination,config,imported_textures)
    if config.get('anatomical_design') and look_name is None and not inherited:
        look_name=config['looks'][0]['name']
        preview=True
    if look_name is not None:materials=variants[(look_name,preview)]
    crawl = config['settings'].get('ground_crawl', False)
    location=origin or ue.Vector(0,0,0 if crawl else 200)
    actor=subsystem.spawn_actor_from_class(swimmer_class or ue.SkeletalMeshActor,location)
    if actor is None:raise RuntimeError('새 생물 Actor 생성 실패')
    actor.set_actor_label(config['creature']+'_RiggedSwim')
    component=actor.get_component_by_class(ue.SkeletalMeshComponent)
    component.set_skeletal_mesh_asset(mesh)
    component.set_editor_property('animation_mode',ue.AnimationMode.ANIMATION_SINGLE_NODE)
    play=ue.SingleAnimationPlayData()
    for key,value in {'anim_to_play':animation,'saved_looping':True,'saved_playing':True,
                      'saved_position':0.0,'saved_play_rate':animation.get_editor_property('sequence_length')/config['settings']['period']}.items():play.set_editor_property(key,value)
    component.set_editor_property('animation_data',play)
    for index,material in enumerate(materials):component.set_material(index,material)
    bounds=mesh.get_bounds();current_height=max(.001,bounds.box_extent.z*2)
    scale=height_cm/current_height;actor.set_actor_scale3d(ue.Vector(scale,scale,scale))
    if exhibit:
        motion = configure_exhibit(ue, actor, config, subsystem, selected, origin, height_cm, forward_yaw)
        return {'actor':actor,'motion':motion,'sequence_actor':None,'assets':destination,'looks':variants}
    # 위치·회전은 Sequencer 런타임에서 재생한다. 수동 키 입력은 필요 없다.
    sequence=tools.create_asset('LS_AutoSwim',destination,ue.LevelSequence,ue.LevelSequenceFactoryNew())
    sequence.set_display_rate(ue.FrameRate(24,1))
    period=config['settings']['period'];duration=config['settings']['path_seconds'];frames=round(duration*24)
    sequence.set_playback_start(0);sequence.set_playback_end(frames)
    binding=sequence.add_possessable(actor)
    section=binding.add_track(ue.MovieScene3DTransformTrack).add_section();section.set_range(0,frames)
    channels=section.get_channels_by_type(ue.MovieSceneScriptingDoubleChannel)
    if len(channels)!=9:raise RuntimeError('Transform 채널9개를 확인하지 못했습니다.')
    aspect,lift={'bell_pulse':(.65,.32),'body_wave':(.58,.04),'fins_only':(.78,.10),
                 'fins_tail':(.88,.06)}.get(config['settings'].get('travel_profile'),(1,0))
    route = None
    if config['settings'].get('authored_route'):
        route = json.loads((Path(folder)/'Motion/route.json').read_text(encoding='utf-8'))
        if len(route) != frames+1:
            raise ValueError('공간 이동 키 수와 시퀀스 길이가 다릅니다.')
    floors = crawl_floor_levels(ue,actor,selected,location,route,radius_cm,height_cm) if crawl else None
    for frame in range(frames+1):
        if route is not None:
            x,y,z,roll,pitch,yaw = route[frame]
            world_z = (floors[frame] + height_cm*config['settings']['floor_clearance_fraction']
                       if crawl else location.z+radius_cm*z)
            values = [location.x+radius_cm*x,location.y+radius_cm*y,world_z,
                      roll,pitch,yaw+forward_yaw,scale,scale,scale]
        else:
            seconds=frame/24;phase=2*math.pi*seconds/period
            angle=2*math.pi*(seconds/duration-.3*period/(2*math.pi*duration)*math.sin(phase))
            x,y=math.cos(angle),math.sin(angle)
            yaw=angle+math.pi/2+math.atan2((1-aspect)*x*y,y*y+aspect*x*x)
            values=[location.x+radius_cm*x,location.y+radius_cm*aspect*y,location.z+radius_cm*lift*math.sin(2*angle),
                    0,0,math.degrees(yaw)+forward_yaw,scale,scale,scale]
        if frame == 0 and route is not None:
            actor.set_actor_location_and_rotation(ue.Vector(*values[:3]),
                ue.Rotator(roll=values[3],pitch=values[4],yaw=values[5]),False,True)
        for channel,value in zip(channels,values):
            channel.add_key(ue.FrameNumber(frame),value,interpolation=ue.MovieSceneKeyInterpolation.LINEAR)
    ue.EditorAssetLibrary.save_loaded_asset(sequence)
    player=subsystem.spawn_actor_from_class(ue.LevelSequenceActor,location)
    player.set_actor_label(config['creature']+'_AutoTravel');player.set_sequence(sequence)
    playback=player.get_editor_property('playback_settings')
    playback.set_editor_property('auto_play',True)
    loop=playback.get_editor_property('loop_count');loop.set_editor_property('value',-1)
    playback.set_editor_property('loop_count',loop);player.set_editor_property('playback_settings',playback)
    ue.log('새 리깅 생물과 자동 유영·이동 준비 완료: '+destination)
    ue.log('현재 레벨을 저장하고 Play로 방향·변형·반복·재질을 확인하세요. Windows 실행 결과는 Agent가 미리 확인한 것이 아닙니다.')
    if variants:ue.log('추가 무늬: '+', '.join(x['name'] for x in config['looks'])+' / MI_LookDev_는 전체 비교, MI_는 Reveal=0')
    return {'actor':actor,'sequence_actor':player,'assets':destination,'looks':variants}


if __name__=='__main__':
    import unreal
    create(Path(__file__).resolve().parent,unreal)

"""확정 모델용 새 재질만 생성. 실행은 Windows UE 5.8.3 Editor 전용이다."""
import hashlib
import json
import math
from pathlib import Path
import platform
import re


PATTERN_CODE = r'''
float2 q = UV * Scale;
float mask = 0;
if (Mode < 0.5) {
 float2 cell=floor(q); float2 f=frac(q)-0.5;
 float rnd=frac(sin(dot(cell,float2(127.1,311.7)))*43758.5453);
 mask=1-smoothstep(0.16+0.10*rnd,0.28+0.10*rnd,length(f));
} else if (Mode < 1.5) {
 float2 cell=floor(q), f=frac(q); float d1=10, d2=10;
 for(int y=-1;y<=1;y++) for(int x=-1;x<=1;x++) {
  float2 g=float2(x,y), h=cell+g;
  float2 rnd=frac(sin(float2(dot(h,float2(127.1,311.7)),dot(h,float2(269.5,183.3))))*43758.5453);
  float d=length(g+rnd-f);
  if(d<d1){d2=d1;d1=d;}else{d2=min(d2,d);}
 }
 mask=1-smoothstep(0.02,0.11,d2-d1);
} else if (Mode < 2.5) {
 float2 p=UV-0.5;
 float a=atan2(p.y,p.x);
 mask=pow(saturate(0.5+0.5*cos(a*Scale+length(p)*4)),10);
} else if (Mode < 3.5) {
 float v=sin((q.x+0.35*sin(q.y))*6.2831853);
 mask=pow(saturate(0.5+0.5*v),8);
}
if (Mode >= 3.5) {
 float phase = length((UV-0.5)*Scale);
 if (Mode >= 4.5) phase=q.y+abs(frac(q.x)-0.5);
 mask=pow(0.5+0.5*cos(6.2831853*phase),6);
 if (Mode >= 5.5) mask=pow(saturate(1-abs(sin(q.x*3.14159)*sin(q.y*3.14159))),8);
}
if (Mode >= 6.5) mask=saturate(0.5+2*cos(6.2831853*(q.x+0.45*q.y)));
return saturate(mask*Strength);
'''

SWIM_CODE = r'''
float3 q=(P-Low)/max(High-Low,float3(0.001,0.001,0.001));
float u=(Axis<0.5?q.x:(Axis<1.5?q.y:q.z));
float weight=pow(saturate(Anchor<0.5?u:1-u),2);
float wave=sin(Time*6.2831853*Frequency-u*6.2831853*Cycles);
float3 dir=Axis<0.5?float3(0,1,0):(Axis<1.5?float3(0,0,1):float3(1,0,0));
return dir*wave*weight*Amplitude*max(max(High.x-Low.x,High.y-Low.y),High.z-Low.z);
'''


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()


def checked_bundle(folder):
    folder=Path(folder).resolve()
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    expected=manifest.get('files',{})
    if not isinstance(expected,dict) or not expected:raise ValueError('전달 파일 목록이 없습니다.')
    for name,value in expected.items():
        p=Path(name)
        if p.is_absolute() or '..' in p.parts or '\\' in name or p.as_posix()!=name:
            raise ValueError('안전하지 않은 전달 경로입니다.')
        target=folder/p
        if any(x.is_symlink() for x in [target,*target.parents]):raise ValueError('심볼릭 링크는 허용하지 않습니다.')
        if not target.is_file() or sha(target)!=value:raise ValueError('전달 자료가 변경됐습니다: '+name)
    actual={p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()
            and p.name!='.DS_Store' and p.relative_to(folder).as_posix()!='manifest.json' and '__pycache__' not in p.parts}
    if actual!=set(expected):raise ValueError('전달 묶음의 파일 목록이 바뀌었습니다.')
    config=json.loads((folder/'bundle.json').read_text(encoding='utf-8'))
    if config.get('schema')!=1 or not re.fullmatch('[a-f0-9]{32}',config.get('id','')):raise ValueError('설정 형식이 다릅니다.')
    if config.get('asset_root')!='/Game/CreatureAgent/Confirmed/'+config['id']:raise ValueError('새 에셋 전용 경로가 아닙니다.')
    if config.get('target')!='Windows UE 5.8.3':raise ValueError('대상 환경이 다릅니다.')
    for b in config['bindings']:
        for role in ('base','emission','opacity','roughness','metallic'):
            if b.get(role) and b[role] not in expected:raise ValueError('맵 목록과 다릅니다.')
    return config


def environment(ue):
    version=str(ue.SystemLibrary.get_engine_version())
    if platform.system()!='Windows' or not re.match(r'^5\.8\.3(?:\D|$)',version):
        raise ValueError('이 생성기는 Windows Unreal 5.8.3용입니다: '+version)
    required=['MaterialExpressionCustom','CustomInput','MaterialExpressionTextureSampleParameter2D',
              'MaterialExpressionPreSkinnedLocalPosition','MaterialExpressionTransform',
              'MaterialExpressionTime','MaterialExpressionTextureCoordinate','MaterialExpressionComponentMask']
    missing=[n for n in required if not hasattr(ue,n)]
    if missing:raise ValueError('필요한 에디터 API가 없습니다: '+', '.join(missing))


def make_graph(ue, material, binding, textures, config):
    lib=ue.MaterialEditingLibrary
    def node(kind,**props):
        n=lib.create_material_expression(material,getattr(ue,'MaterialExpression'+kind),0,0)
        if n is None:raise RuntimeError('노드를 생성하지 못했습니다: '+kind)
        for k,v in props.items():n.set_editor_property(k,v)
        return n
    def connect(a,b,key):
        if not lib.connect_material_expressions(a,'',b,key):raise RuntimeError('연결 실패: '+key)
    def op(kind,**inputs):
        n=node(kind)
        for k,v in inputs.items():connect(v,n,k)
        return n
    def scalar(name,value):return node('ScalarParameter',parameter_name=name,default_value=float(value))
    def vector(name,value):return node('VectorParameter',parameter_name=name,default_value=ue.LinearColor(*value,1))
    def custom(code,inputs,output):
        n=node('Custom',code=code,inputs=[ue.CustomInput(input_name=k) for k in inputs],
               output_type=getattr(ue.CustomMaterialOutputType,output))
        for k,v in inputs.items():connect(v,n,k)
        return n
    def prop(n,name):
        if not lib.connect_material_property(n,'',getattr(ue.MaterialProperty,name)):raise RuntimeError('출력 실패: '+name)
    def texture(role,fallback):
        if not binding[role]:return scalar('Default_'+role,fallback)
        sampler=ue.MaterialSamplerType.SAMPLERTYPE_COLOR if role in {'base','emission'} else ue.MaterialSamplerType.SAMPLERTYPE_MASKS
        sample=node('TextureSampleParameter2D',parameter_name=role,texture=textures[role],sampler_type=sampler)
        if role in {'opacity','roughness','metallic'}:
            channel=binding['opacity_channel'] if role=='opacity' else 'R'
            mask=node('ComponentMask',r=True,g=False,b=False,a=False)
            if not lib.connect_material_expressions(sample,channel,mask,'Input'):raise RuntimeError('텍스처 채널 연결 실패')
            return mask
        return sample
    material.set_editor_property('blend_mode',ue.BlendMode.BLEND_TRANSLUCENT)
    material.set_editor_property('shading_model',ue.MaterialShadingModel.MSM_DEFAULT_LIT)
    material.set_editor_property('translucency_lighting_mode',ue.TranslucencyLightingMode.TLM_SURFACE_PER_PIXEL_LIGHTING)
    material.set_editor_property('two_sided',True)
    material.set_editor_property('used_with_skeletal_mesh',True)
    if 'anatomical_uv' in config:
        uv=node('TextureCoordinate',coordinate_index=config['anatomical_uv'])
        pigment=node('TextureSampleParameter2D',parameter_name='RegionDesign',texture=textures['RegionDesign'],
                     sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_COLOR)
        if not (lib.connect_material_expressions(uv,'',pigment,'UVs') or lib.connect_material_expressions(uv,'',pigment,'Coordinates')):
            raise RuntimeError('부위별 무늬 UV 연결 실패')
        weight=node('Multiply')
        if not lib.connect_material_expressions(pigment,'A',weight,'A'):
            raise RuntimeError('부위별 농도 채널 연결 실패')
        connect(scalar('PatternStrength',1),weight,'B')
        base=texture('base',.5)
        layer=custom('return P.rgb*(0.68+0.32*sqrt(saturate(max(B.r,max(B.g,B.b)))));',
                     {'P':pigment,'B':base},'CMOT_FLOAT3')
        prop(op('LinearInterpolate',A=base,B=layer,Alpha=op('Saturate',Input=weight)),'MP_BASE_COLOR')
        reveal=scalar('Reveal',0)
        prop(op('Multiply',A=texture('emission',0),B=op('Multiply',A=reveal,B=scalar('EmissionStrength',1))),'MP_EMISSIVE_COLOR')
        opacity=op('Add',A=scalar('SilhouetteOpacity',.04),B=op('Multiply',A=reveal,B=scalar('MembraneOpacity',.25)))
        prop(op('Multiply',A=texture('opacity',1),B=opacity),'MP_OPACITY')
        prop(texture('roughness',.25),'MP_ROUGHNESS')
        prop(texture('metallic',0),'MP_METALLIC')
        lib.layout_material_expressions(material)
        lib.recompile_material(material)
        return
    uv=node('TextureCoordinate',coordinate_index=0)
    # FBX UVs in UE use the opposite vertical origin to the Blender review atlas.
    texture_uv=uv
    if 'part_region' in textures:
        uv=custom('return float2(UV.x, 1-UV.y);',{'UV':uv},'CMOT_FLOAT2')
    mask=custom(PATTERN_CODE,{'UV':uv,'Scale':scalar('PatternScale',8),'Mode':scalar('PatternMode',0),
        'Strength':scalar('PatternStrength',0.45)},'CMOT_FLOAT1')
    color=vector('PatternColor',[0.3,0.6,0.7]); base=texture('base',0.5)
    part_sample=None
    if 'part_region' in textures:
        part_sample=node('TextureSampleParameter2D',parameter_name='PartRegions',texture=textures['part_region'],sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_MASKS)
        gate=custom('return P.r*saturate(12*(Width*0.5-abs(frac(UV.x+1.5-Center)-0.5)));',
            {'P':part_sample,'UV':uv,'Width':scalar('BodyWidth',.5),'Center':scalar('BodyCenter',.5)},'CMOT_FLOAT1')
        mask=op('Multiply',A=mask,B=gate)
        fin=custom(PATTERN_CODE,{'UV':uv,'Scale':scalar('FinScale',4),'Mode':scalar('FinMode',3),'Strength':scalar('FinStrength',.5)},'CMOT_FLOAT1')
        fin_gate=custom('return P.g*saturate(12*(Width*0.5-abs(frac(UV.y+1.5-Center)-0.5)));',
            {'P':part_sample,'UV':uv,'Width':scalar('FinWidth',.75),'Center':scalar('FinCenter',.5)},'CMOT_FLOAT1')
        fin=op('Multiply',A=fin,B=fin_gate)
        fin_color=vector('FinColor',[.3,.65,.8])
        if 'BodyArt' in textures:
            weight=scalar('PigmentAmount',0)
            def pigment(role,frequency,tint):
                sample=node('TextureSampleParameter2D',parameter_name=role,texture=textures[role],
                            sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_COLOR)
                coord=custom('return float2(UV.x*F/8,1-(1-UV.y)*F/8);',{'UV':texture_uv,'F':frequency},'CMOT_FLOAT2')
                if not (lib.connect_material_expressions(coord,'',sample,'UVs') or lib.connect_material_expressions(coord,'',sample,'Coordinates')):
                    raise RuntimeError('무늬 UV 연결 실패')
                colored=custom('return lerp(P.rgb,T.rgb,0.07);',{'P':sample,'T':tint},'CMOT_FLOAT3')
                return op('LinearInterpolate',A=tint,B=colored,Alpha=weight)
            def coverage(old,gate,amount,channel,floor):
                return custom(f'return lerp(M,0.2*M+0.8*S*lerp(G,P.{channel},{floor}),W);',
                      {'M':old,'G':gate,'S':amount,'W':weight,'P':part_sample},'CMOT_FLOAT1')
            color=pigment('BodyArt',scalar('PatternScale',8),color)
            fin_color=pigment('FinArt',scalar('FinScale',4),fin_color)
            mask=coverage(mask,gate,scalar('PatternStrength',.45),'r',.65)
            fin=coverage(fin,fin_gate,scalar('FinStrength',.5),'g',.55)
    shell_mask=None
    if 'shell_region' in textures:
        sample=node('TextureSampleParameter2D',parameter_name='ShellRegion',texture=textures['shell_region'],sampler_type=ue.MaterialSamplerType.SAMPLERTYPE_MASKS)
        shell_mask=node('ComponentMask',r=True,g=False,b=False,a=False);connect(sample,shell_mask,'Input')
        if part_sample:
            shell_mask=op('Multiply',A=shell_mask,B=custom('return 1-max(P.r,max(P.g,P.b));',{'P':part_sample},'CMOT_FLOAT1'))
        else:mask=op('Multiply',A=mask,B=op('OneMinus',Input=shell_mask))
    base_color=op('LinearInterpolate',A=base,B=color,Alpha=mask)
    if part_sample:base_color=op('LinearInterpolate',A=base_color,B=fin_color,Alpha=fin)
    if shell_mask is not None:
        tint=vector('ShellTint',[1,1,1])
        factor=op('Add',A=scalar('ShellTintFloor',.55),B=op('Multiply',A=tint,B=scalar('ShellTintAmount',.45)))
        shell_color=op('Multiply',A=base,B=factor)
        if 'BodyArt' in textures:
            enamel=custom('return lerp(B.rgb,max(B.r,max(B.g,B.b))*T.rgb,0.83);',
                          {'B':base,'T':tint},'CMOT_FLOAT3')
            shell_color=op('LinearInterpolate',A=shell_color,B=enamel,Alpha=weight)
        base_color=op('LinearInterpolate',A=base_color,B=shell_color,Alpha=shell_mask)
    prop(base_color,'MP_BASE_COLOR')
    reveal=scalar('Reveal',0)
    original_glow=texture('emission',0)
    if part_sample:original_glow=op('Multiply',A=original_glow,B=custom('return P.b;',{'P':part_sample},'CMOT_FLOAT1'))
    glow=original_glow if part_sample else op('Add',A=original_glow,B=op('Multiply',A=color,B=mask))
    prop(op('Multiply',A=glow,B=op('Multiply',A=reveal,B=scalar('EmissionStrength',1))),'MP_EMISSIVE_COLOR')
    # 어두운 실루엣과 드러남은 팀 BP의 Reveal(0~1)에 연결한다. 기존 BP는 수정하지 않는다.
    opacity=op('Add',A=scalar('SilhouetteOpacity',0.04),B=op('Multiply',A=reveal,B=scalar('MembraneOpacity',0.25)))
    prop(op('Multiply',A=texture('opacity',1),B=opacity),'MP_OPACITY')
    prop(texture('roughness',0.25),'MP_ROUGHNESS');prop(texture('metallic',0),'MP_METALLIC')
    swim=config['swim']
    if swim['mode']=='shader':
        lo=config['mesh']['bounds_min'];hi=config['mesh']['bounds_max']
        offset=custom(SWIM_CODE,{'P':node('PreSkinnedLocalPosition'),'Low':vector('BoundsLow',lo),'High':vector('BoundsHigh',hi),
            'Time':node('Time'),'Axis':scalar('SwimAxis','XYZ'.index(swim['axis'])),
            'Anchor':scalar('SwimAnchor',0 if swim['anchor']=='min' else 1),
            'Amplitude':scalar('SwimAmplitude',swim['amplitude']), 'Frequency':scalar('SwimFrequency',swim['frequency']),
            'Cycles':scalar('SwimCycles',swim['cycles'])},'CMOT_FLOAT3')
        world=node('Transform',transform_source_type=ue.MaterialVectorCoordTransformSource.TRANSFORMSOURCE_LOCAL,
                   transform_type=ue.MaterialVectorCoordTransform.TRANSFORM_WORLD)
        connect(offset,world,'Input');prop(world,'MP_WORLD_POSITION_OFFSET')
    lib.layout_material_expressions(material);lib.recompile_material(material)


def create(folder, ue):
    config=checked_bundle(folder);environment(ue)
    root=config['asset_root'];assets=ue.EditorAssetLibrary;lib=ue.MaterialEditingLibrary
    if assets.does_directory_exist(root):raise ValueError('이 출력의 에셋 경로가 이미 있습니다. 기존 에셋을 덮어쓰지 않습니다.')
    tools=ue.AssetToolsHelpers.get_asset_tools();textures={}
    # 동일 바이트를 색상/데이터로 쓰는 경우 임포트 에셋도 역할별로 분리한다.
    for role in ('base','emission','opacity','roughness','metallic'):
        for b in config['bindings']:
            name=b[role]
            if not name or (name,role) in textures:continue
            task=ue.AssetImportTask();task.set_editor_property('filename',str(Path(folder)/name))
            task.set_editor_property('destination_path',root+'/Textures')
            task.set_editor_property('destination_name',role+'_'+hashlib.sha256(name.encode()).hexdigest()[:12])
            task.set_editor_property('automated',True);task.set_editor_property('replace_existing',False)
            task.set_editor_property('save',False);tools.import_asset_tasks([task])
            imported=task.get_editor_property('imported_object_paths')
            if len(imported)!=1:raise RuntimeError('PNG 임포트 실패: '+name)
            tex=assets.load_asset(imported[0]);tex.set_editor_property('srgb',role in {'base','emission'})
            if role not in {'base','emission'}:tex.set_editor_property('compression_settings',ue.TextureCompressionSettings.TC_MASKS)
            assets.save_loaded_asset(tex);textures[(name,role)]=tex
    for slot_index,binding in enumerate(config['bindings']):
        master=tools.create_asset('M_Slot_'+str(slot_index),root,ue.Material,ue.MaterialFactoryNew())
        role_textures={role:textures[(binding[role],role)] for role in ('base','emission','opacity','roughness','metallic') if binding[role]}
        make_graph(ue,master,binding,role_textures,config);assets.save_loaded_asset(master)
        for look in config['looks']:
            for preview in (False,True):
                name=('MI_LookDev_' if preview else 'MI_')+look['name']+'_S'+str(slot_index)
                mi=tools.create_asset(name,root,ue.MaterialInstanceConstant,ue.MaterialInstanceConstantFactoryNew())
                lib.set_material_instance_parent(mi,master)
                for k,v in {'PatternScale':look['scale'],'PatternMode':['spots','cells','rays','waves','rings','chevrons','lace','bars'].index(look['pattern']),
                            'PatternStrength':look['strength'],'Reveal':1 if preview else 0}.items():
                    if not lib.set_material_instance_scalar_parameter_value(mi,k,v):raise RuntimeError('조절값 설정 실패: '+k)
                channels=[int(look['color'][i:i+2],16)/255 for i in (1,3,5)]
                channels=[c/12.92 if c<=0.04045 else ((c+0.055)/1.055)**2.4 for c in channels]
                if not lib.set_material_instance_vector_parameter_value(mi,'PatternColor',ue.LinearColor(*channels,1)):
                    raise RuntimeError('무늬 색 설정 실패')
                lib.update_material_instance(mi);assets.save_loaded_asset(mi)
    ue.log('확정 생물 추가 재질 생성 완료: '+root+' — 모델/씬 미변경. 셰이더 컴파일 오류와 화면은 직접 확인하세요.')
    return root


def apply_to_selected(folder,ue,look_name,mesh_asset_path,preview=False):
    """명시적으로 선택한 Actor 1개에만 연결. 원래 모델/재질 에셋은 수정하지 않는다."""
    config=checked_bundle(folder);environment(ue)
    if look_name not in [x['name'] for x in config['looks']]:raise ValueError('묶음에 없는 무늬입니다.')
    if not isinstance(mesh_asset_path,str) or not mesh_asset_path.startswith('/Game/'):raise ValueError('확인할 UE 메시 에셋 경로가 필요합니다.')
    actors=ue.get_editor_subsystem(ue.EditorActorSubsystem).get_selected_level_actors()
    if len(actors)!=1:raise ValueError('적용할 생물 Actor 하나를 직접 선택하세요.')
    actor=actors[0];components=[]
    for cls,key in ((ue.SkeletalMeshComponent,'skeletal_mesh_asset'),(ue.StaticMeshComponent,'static_mesh')):
        for comp in actor.get_components_by_class(cls):
            mesh=comp.get_editor_property(key)
            if mesh and mesh.get_path_name()==mesh_asset_path:components.append((comp,mesh))
    if len(components)!=1:raise ValueError('선택 Actor와 확인한 메시 에셋이 일치하지 않습니다.')
    comp,mesh=components[0]
    if [str(n) for n in comp.get_material_slot_names()]!=[b['slot'] for b in config['bindings']]:
        raise ValueError('언리얼 슬롯 이름/순서와 등록 FBX가 다릅니다. 적용하지 않았습니다.')
    materials=[]
    for i,b in enumerate(config['bindings']):
        p=config['asset_root']+'/'+('MI_LookDev_' if preview else 'MI_')+look_name+'_S'+str(i)
        material=ue.EditorAssetLibrary.load_asset(p)
        if material is None:raise ValueError('재질을 먼저 생성하세요: '+p)
        materials.append(material)
    swim=config['swim'];animation=None
    if swim['mode']=='existing_animation':
        animation=ue.EditorAssetLibrary.load_asset(swim['asset'])
        if not isinstance(comp,ue.SkeletalMeshComponent) or not isinstance(animation,ue.AnimSequence):raise ValueError('스켈레탈 메시와 AnimationSequence가 필요합니다.')
        if animation.get_play_length()<=0:raise ValueError('길이 0초인 애니메이션은 유영으로 연결하지 않습니다.')
        if animation.get_editor_property('skeleton')!=mesh.get_editor_property('skeleton'):raise ValueError('애니메이션 뼈대가 다릅니다. 자동 리타깃하지 않습니다.')
    bounds=None
    if swim['mode']=='shader':
        # FBX 단위/임포트 축을 그대로 추정하지 않고 실제 UE 메시의 로컬 bounds를 사용한다.
        bounds=mesh.get_bounds()
        origin=bounds.origin;extent=bounds.box_extent
        low=[getattr(origin,k)-getattr(extent,k) for k in ('x','y','z')]
        high=[getattr(origin,k)+getattr(extent,k) for k in ('x','y','z')]
        if not all(math.isfinite(v) for v in [*low,*high]) or max(high[k]-low[k] for k in range(3))<=0:
            raise ValueError('실제 UE 메시의 로컬 범위를 확인하지 못했습니다.')
        bounds=(low,high)
    with ue.ScopedEditorTransaction('CreatureAgent Confirmed Look'):
        comp.modify()
        if bounds:
            for material in materials:
                material.modify()
                for name,values in zip(('BoundsLow','BoundsHigh'),bounds):
                    if not ue.MaterialEditingLibrary.set_material_instance_vector_parameter_value(material,name,ue.LinearColor(*values,1)):
                        raise RuntimeError('실제 UE 유영 범위 설정 실패')
                ue.MaterialEditingLibrary.update_material_instance(material)
        for i,material in enumerate(materials):comp.set_material(i,material)
        if animation:
            comp.set_editor_property('animation_mode',ue.AnimationMode.ANIMATION_SINGLE_NODE)
            comp.set_editor_property('animation_data',ue.SingleAnimationPlayData(anim_to_play=animation,saved_looping=True,saved_playing=True))
    ue.log('선택 Actor에 연결했습니다. 레벨 저장/PIE/유영/부분 드러남 검증은 팀이 진행하세요. Undo로 되돌릴 수 있습니다.')

"""Blender/FBX/텍스처를 한 번만 보관하는 통합 전달 폴더용 UE 진입점."""

import hashlib
import importlib.util
import json
from pathlib import Path
from uuid import uuid4


def verify_delivery(root):
    root=Path(root).resolve()
    metadata=json.loads((root/'전달_목록.json').read_text())
    if metadata.get('schema')!=1 or metadata.get('kind')!='creature-combined-delivery-v1':
        raise ValueError('통합 전달 폴더가 아닙니다.')
    required={'model.blend','model.fbx','report.md','result.json','manifest.json','전달_안내.md',
              '언리얼/prepared_config.json','언리얼/01_check_environment.py','언리얼/02_create_material.py',
              '언리얼/03_import_model_and_assign.py','언리얼/ue_material_builder.py',
              '언리얼/ue_concept_material_builder.py','언리얼/ue_prepared_material_builder.py',
              '언리얼/ue_delivery_builder.py','언리얼/concept_reference.png','언리얼/사용방법.md'}
    files=metadata.get('files',{})
    maps=metadata.get('maps',{})
    if set(maps)!={'color','roughness','metallic','normal'} or not required.issubset(files):
        raise ValueError('모델/편집본/재질/맵 전달 목록을 확인하세요.')
    if any(not str(name).startswith('textures/baked/') or name not in files for name in maps.values()):
        raise ValueError('정리본 UV용 맵 경로를 확인하세요.')
    if [name for name in files if name.lower().endswith('.fbx')]!=['model.fbx']:
        raise ValueError('통합 전달 묶음은 model.fbx 하나만 사용합니다.')
    for name,expected in files.items():
        relative=Path(name);raw=root/relative;path=raw.resolve()
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('전달 목록에 허용하지 않는 경로가 있습니다.')
        if relative.name=='.DS_Store':continue
        if (relative.is_absolute() or not path.is_relative_to(root) or raw.is_symlink() or not path.is_file()
                or any(p.is_symlink() for p in raw.parents if p!=root and p.is_relative_to(root))):
            raise ValueError('전달 폴더 밖의 경로 또는 누락 파일입니다: '+name)
        if path.stat().st_size!=expected['bytes'] or hashlib.sha256(path.read_bytes()).hexdigest()!=expected['sha256']:
            raise ValueError('전달 파일이 변경됐습니다: '+name)
    spec=importlib.util.spec_from_file_location('combined_prepared_builder',root/'언리얼/ue_prepared_material_builder.py')
    builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)
    config=builder.validate_config(json.loads((root/'언리얼/prepared_config.json').read_text()))
    if config['id']!=metadata.get('material_export_id'):
        raise ValueError('다른 재질 묶음의 설정입니다.')
    expected=config['outer_config']['source']['model']
    if {k:expected[k] for k in ('sha256','bytes')}!=files['model.fbx']:
        raise ValueError('재질 설정이 다른 FBX에 대응합니다.')
    for role,name in maps.items():
        expected=config['outer_config']['source']['texture_inputs'][role]
        if {k:expected[k] for k in ('sha256','bytes')}!=files[name]:
            raise ValueError('재질 설정이 다른 UV 맵에 대응합니다: '+role)
    return builder,config,metadata


def run(root,action):
    root=Path(root).resolve()
    report={'kind':'creature-combined-delivery-v1','action':action,'saved_assets':[],
            'status':'started','visual_review':'not_tested','automatic_retries':0}
    try:
        builder,config,metadata=verify_delivery(root)
        import unreal
        report.update(builder.environment_report(unreal,config))
        if not report['ready_for_creation_api']:raise RuntimeError('대상 Windows UE/필수 API 확인 실패')
        if action=='inspect':report['status']='environment_checked_no_assets_created'
        elif action=='create':
            builder.create_assets(unreal,root/'언리얼',config,report,
                                  texture_paths={role:root/path for role,path in metadata['maps'].items()})
        elif action=='import':builder.import_model(unreal,root/'언리얼',config,report,model_path=root/'model.fbx')
        else:raise ValueError('실행 종류 오류')
    except Exception as error:
        report.update(status='failed_needs_human_review',error_type=type(error).__name__,message=str(error))
    target=root/'언리얼'/('result_'+action+'_'+uuid4().hex+'.json')
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('Creature Agent: '+report['status']+' / '+str(target))
    return report

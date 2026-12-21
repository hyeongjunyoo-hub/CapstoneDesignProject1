"""Blender 현재 결과 안에 UE 재질 준비를 합치고 하나의 전달 ZIP을 만든다."""

import importlib.util
import json
from pathlib import Path
import shutil
from uuid import uuid4
import zipfile

from blender_prepare import checked_result, write_json
from pipeline import fingerprint, timestamp
from work_layout import current_result, ensure_layout, publication_lock
from storage import snapshot_copy, optimize_history, finder_metadata

TEMPLATES=Path(__file__).resolve().parents[1]/'unreal_templates'
ARCHIVE_SUFFIX='_전달.zip'


def _verifier(folder):
    spec=importlib.util.spec_from_file_location('combined_delivery_verify',folder/'언리얼/ue_delivery_builder.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def _copy(source,destination):
    destination.parent.mkdir(parents=True,exist_ok=True)
    snapshot_copy(source,destination)
    if fingerprint(source)!=fingerprint(destination):raise ValueError('전달 사본 복사 중 파일 변경')


def publish_combined_delivery(flow,material_folder):
    """원래 Blender 파일은 불변. 완성한 통합 사본만 원자적으로 현재 위치에 배치한다."""
    from prepared_material import builder, prepared_sources
    material_folder=Path(material_folder).resolve()
    material_manifest=json.loads((material_folder/'manifest.json').read_text())
    reference_only=material_manifest.get('kind')=='prepared-reference-v1'
    if reference_only:
        if set(material_manifest.get('files',{}))!={'prepared_config.json','사용방법.md'}:
            raise ValueError('재질 설정 참조 파일 목록이 다릅니다.')
        for name,expected in material_manifest['files'].items():
            raw=material_folder/name
            if raw.is_symlink() or fingerprint(raw)!=expected:raise ValueError('재질 설정이 변경됐습니다.')
        config=builder.validate_config(json.loads((material_folder/'prepared_config.json').read_text()))
    else:config=builder.verify_bundle(material_folder)
    work=flow.folder
    source,profile,maps=prepared_sources(flow)
    if config['outer_config']['source']!=source:
        raise ValueError('현재 모델/컨셉/UV 맵과 다른 재질 묶음입니다.')
    base=work/'Blender_정리'
    archive_name=work.name+ARCHIVE_SUFFIX
    with publication_lock(base):
        current=current_result(work)
        _,_,manifest=checked_result(current)
        expected_model={k:config['outer_config']['source']['model'][k] for k in ('sha256','bytes')}
        if fingerprint(current/'model.fbx')!=expected_model:
            raise ValueError('재질 묶음의 FBX가 현재 Blender 정리본과 다릅니다.')
        stage=base/('.통합전달-'+uuid4().hex)
        stage.mkdir()
        try:
            # 블렌더 작업자가 기록한 출력만 복사. 지난 ZIP/재질이나 사용자 파일을 새 ZIP에 섞지 않는다.
            canonical=[*manifest['outputs'],'manifest.json','result.json']
            for name in canonical:
                if not finder_metadata(name):_copy(current/name,stage/name)
            ue=stage/'언리얼';ue.mkdir()
            for name in ('ue_material_builder.py','ue_concept_material_builder.py',
                         'ue_prepared_material_builder.py','ue_delivery_builder.py'):
                _copy(TEMPLATES/name,ue/name)
            _copy(material_folder/'prepared_config.json',ue/'prepared_config.json')
            _copy(flow.checked(source['concept']) if reference_only else material_folder/'concept_reference.png',ue/'concept_reference.png')
            paths={role:item['path'].relative_to(current).as_posix() for role,item in maps.items()}
            guide=(material_folder/'사용방법.md').read_text()
            guide=guide.replace('prepared_model.fbx','../model.fbx')
            from concept_material import builder as outer_builder
            for role,path in paths.items():guide=guide.replace(outer_builder.MAP_FILES[role],'../'+path)
            guide='''# 통합 폴더의 언리얼 실행 안내

이 하위 폴더만 따로 보내지 마세요. 상위 폴더 전체 또는 상위의 *_전달.zip을 전달합니다.
FBX는 상위 model.fbx 한 개이며, 맵은 상위 textures/baked를 그대로 읽습니다.
아래 01 → 02 → 03 순서로 실행합니다. Blender 편집 파일/보고서/이미지는 상위 폴더에 있습니다.

'''+guide
            (ue/'사용방법.md').write_text(guide,encoding='utf-8')
            digest=fingerprint(ue/'ue_delivery_builder.py')['sha256']
            for name,action in (('01_check_environment.py','inspect'),('02_create_material.py','create'),('03_import_model_and_assign.py','import')):
                (ue/name).write_text('from pathlib import Path\nimport hashlib,runpy\n'
                    'script=Path(__file__).resolve().with_name("ue_delivery_builder.py")\n'
                    'if script.is_symlink() or hashlib.sha256(script.read_bytes()).hexdigest()!='+repr(digest)+': raise ValueError("실행 코드 변경")\n'
                    'runpy.run_path(str(script))["run"](script.parent.parent,'+repr(action)+')\n',encoding='utf-8')
            state=flow.status()
            if source.get('movement'):
                for key,name in (('text','움직임_특성.md'),('data','movement.json')):
                    _copy(flow.checked(source['movement'][key]),stage/'생물_특성'/name)
            _copy(flow.checked(source['structure_report']),stage/'검수/기본구조.json')
            if state.get('report_readable'):
                _copy(flow.checked(state['report_readable']),stage/'검수/기본구조.md')
            for visual in sorted((work/'검수').glob('텍스처_확인_*'),key=lambda p:p.stat().st_mtime,reverse=True):
                receipt=visual/'replacement_receipt.json'
                if not receipt.is_file():continue
                recorded=json.loads(receipt.read_text()).get('after_model',{}).get('entrypoint',{})
                if recorded.get('sha256')==source['model']['sha256']:
                    for path in sorted(visual.rglob('*')):
                        if path.is_file() and not path.is_symlink() and path.suffix.lower() in {'.png','.json'}:
                            _copy(path,stage/'검수/텍스처_확인'/path.relative_to(visual))
                    break
            (stage/'전달_안내.md').write_text(f'''# {work.name} — Blender·FBX·텍스처·언리얼 통합 전달

이 폴더 전체를 보내거나 `{archive_name}` 하나를 보내세요. ZIP 안에는 ZIP 자체를 넣지 않습니다.

| 자료 | 위치 |
|---|---|
| 편집 가능한 Blender | model.blend |
| 사용할 FBX 한 개 | model.fbx |
| FBX/Blender의 텍스처 | textures/ |
| 처리 내역·정점/삼각형·UV·슬롯·규약 | report.md, result.json |
| 불투명·밝고 어두운 배경 무발광 반투명 이미지 | previews/ |
| 현재 모델의 구조 검수 | 검수/기본구조.json |
| AI 움직임 제안이 있는 경우 | 생물_특성/움직임_특성.md (애니메이션 파일 아님) |
| 언리얼 재질 생성·모델 가져오기 | 언리얼/01_check_environment.py → 02_create_material.py → 03_import_model_and_assign.py |

언리얼 실행 코드는 같은 model.fbx와 textures/baked를 읽습니다. 별도의 다른 FBX를 고르지 않습니다.
원본/과거 개발 시험/키/인증 파일은 전달 ZIP에 넣지 않습니다. textures/original은 원본 맵 참고 사본입니다.
Unreal .uasset은 Windows UE5.8.3에서 위 코드를 실행할 때 생성됩니다. 실제 UE 실행/화면/성능은 미검증입니다.
Blender 기술 검사를 수행한 후보이며 최종 팀 품질 승인/리깅/유영/손전등 연결 완료를 뜻하지 않습니다.
{profile.get('normal_note','기존 DirectX Normal은 접힘 투사 얼룩 때문에 기본 강도0입니다. 새 Meshy Normal 방향은 미확인으로 원본 사본만 보존했습니다.')}
상세는 언리얼/사용방법.md와 report.md를 확인하세요.
''',encoding='utf-8')
            files={p.relative_to(stage).as_posix():fingerprint(p) for p in sorted(stage.rglob('*'))
                   if p.is_file() and not finder_metadata(p.relative_to(stage))}
            metadata={'schema':1,'kind':'creature-combined-delivery-v1','created':timestamp(),
                      'work':work.name,'blender_manifest_id':manifest['id'],'material_export_id':config['id'],
                      'maps':paths,'files':files,'quality_decision':'사람 확인 필요','unreal_execution':'not_performed'}
            if reference_only:metadata['export_signature']=material_manifest['export_signature']
            write_json(stage/'전달_목록.json',metadata)
            _verifier(stage).verify_delivery(stage)
            with zipfile.ZipFile(stage/archive_name,'x',zipfile.ZIP_DEFLATED) as stream:
                for name in [*files,'전달_목록.json']:stream.write(stage/name,work.name+'/'+name)
            with zipfile.ZipFile(stage/archive_name) as stream:
                if stream.testzip() is not None:raise ValueError('통합 ZIP 읽기 검사 실패')
            checked_result(stage)
            # 실행 도중 현재 모델이 바뀌면 기존 결과를 건드리지 않는다.
            if prepared_sources(flow)[0]!=source:raise ValueError('통합 중 현재 입력이 바뀌었습니다.')
            archived=base/'실행기록/이전_현재결과'/uuid4().hex
            archived.parent.mkdir(parents=True,exist_ok=True)
            current.rename(archived)
            try:stage.rename(current)
            except BaseException:
                archived.rename(current)
                raise
        except BaseException:
            # 실패 자료도 별도 보존하며 정상 현재 결과를 삭제하지 않는다.
            if stage.exists():
                failed=base/'실행기록/전달_실패'/stage.name.lstrip('.')
                failed.parent.mkdir(parents=True,exist_ok=True)
                stage.rename(failed)
            raise
    ensure_layout(work)
    optimize_history(work)
    return current,current/archive_name

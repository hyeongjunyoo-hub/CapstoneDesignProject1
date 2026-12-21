"""실패 결과를 읽어 변경 범위가 제한된 해결안을 제안하고, 승인된 새 로컬 요청만 실행한다."""
import json
from pathlib import Path

from blender_prepare import checked_result, verify_sources, input_inventory, prepare_job, run_job, find_blender
from pipeline import fingerprint
from texture_roles import known_maps
from work_layout import current_result, index_input_textures, publish_result


def diagnose_recovery(flow):
    current=current_result(flow.folder)
    if not current or not (current/'manifest.json').is_file():return None
    _,_,manifest=checked_result(current)
    path=current/'result.json'
    if fingerprint(path)!=manifest.get('result'):raise ValueError('기록 이후 보고서가 변경돼 자동 진단을 중단했습니다.')
    result=json.loads(path.read_text(encoding='utf-8'))
    failed=[op for op in result.get('operations',[]) if op.get('remesh',{}).get('status')=='failed']
    if not failed:return None
    state=flow.status()
    if manifest.get('context',{}).get('work')!=flow.folder.name:raise ValueError('다른 개체의 결과입니다.')
    selected=state.get('selected');concept=manifest.get('concept')
    if not selected or not concept or concept['sha256'] not in {selected['sha256'],selected.get('source_image',selected)['sha256']}:
        raise ValueError('현재 선택 이미지와 다른 실패 결과입니다. 입력을 다시 선택하세요.')
    before=result.get('before',[])
    polygons=sum(m.get('polygons',0) for m in before);quads=sum(m.get('quads',0) for m in before)
    plan={'kind':'preserve-existing-quad-v1','result':fingerprint(path),'manifest_id':manifest['id'],
          'binding':{k:state.get(k) for k in ('revision','prompt','selected')},
          'facts':{'faces':polygons,'quads':quads,'boundary_edges':sum(m.get('boundary_edges',0) for m in before)},
          'available':False,'blocked':[], 'options':{'mode':'preserve','interior':False,'render':True,'resolution':512},
          'source_files':manifest.get('source_files',[]),'automatic_retries':0}
    if len(before)!=1 or len(failed)!=1 or not quads:
        plan['blocked'].append('이 해결안은 사각면이 있는 단일 표면 모델에만 적용합니다. 추가 구조 분석이 필요합니다.')
    if before and (not before[0].get('uv') or before[0]['uv'][0].get('nonfinite_triangles',0)
                   or len(before[0].get('materials',[]))!=1):
        plan['blocked'].append('현재 UV0·재질 슬롯1 조건을 확인할 수 없습니다.')
    if not verify_sources(manifest):
        plan['blocked'].append('실행 이후 원본 FBX/텍스처가 변경·이동됐습니다. 새 입력을 선택해야 합니다.')
    if not plan['blocked']:
        source=Path(manifest['source_files'][0]['source'])
        model,files=input_inventory(source)
        if {(f['relative'],f['sha256'],f['bytes']) for f in files}!={(f['relative'],f['sha256'],f['bytes']) for f in manifest['source_files']}:
            plan['blocked'].append('입력 폴더의 파일 구성이 바뀌었습니다. 전송/실행 범위를 다시 선택해야 합니다.')
        maps=known_maps([Path(f['source']) for f in files[1:]])
        if set(maps)!={'color','roughness','metallic'}:plan['blocked'].append('대응하는 색상/거칠기/금속성 분리 맵을 확인해야 합니다.')
        plan['model']=str(model)
    expected_errors={op['object']+': 리메시 실패. 정리 사본을 보존했으며 자동 Voxel 대체하지 않음.' for op in failed}
    if any(error not in expected_errors for error in result.get('errors',[])):
        plan['blocked'].append('리메시 외의 수행 오류도 있어 이 해결안으로 자동 처리하지 않습니다.')
    plan['available']=not plan['blocked']
    return plan


def recovery_interactive(flow, *, read=input, write=print, human=None):
    plan=diagnose_recovery(flow)
    if plan is None:
        write('이 결과에 적용할 리메시 실패 해결안이 없습니다. 현재 입력/검수 단계를 확인하세요.');return
    facts=plan['facts']
    write(f"Agent 진단: Blender 사각형 리메시 실패. 입력 {facts['faces']:,}면 중 사각면 {facts['quads']:,}개입니다.")
    write('이미 사각면이 있어도 QuadriFlow 재분할이 성공하는 것은 아닙니다. 구체적인 실패 위치는 아직 확정하지 않았습니다.')
    if not plan['available']:
        for item in plan['blocked']:write('해결 전 확인 필요: '+item)
        write('지원 범위를 넘는 변경이나 반복 실행은 하지 않았습니다.');return
    write('해결 제안: 2만 면 재리메시를 생략하고 현재 면·좌표·UV를 그대로 유지합니다. 목표 면 수를 맞추는 작업은 하지 않습니다.')
    write('색상/거칠기/금속성 맵은 원본 바이트로 연결하고, 기하 Normal 후보만 새로 준비합니다(UE 기본 강도0). 원본 Normal 방향은 추정하지 않습니다.')
    write(f"경계 모서리 {facts['boundary_edges']}개는 유지합니다. 자동 봉합·정점 병합·Voxel·내부 조직 추가는 하지 않습니다.")
    write('원본/선택/기존 검수/API 이력 유지. 새 결과 폴더에서 로컬 실행1회·외부 전송/유료 호출/자동 재시도0회. 결과 채택은 별도 확인입니다.')
    if read('이 해결안을 승인하려면 "확인" (Enter=취소): ').strip()!='확인':
        write('취소했습니다. 새 파일이나 Blender 실행 없이 기존 상태를 유지합니다.');return
    if diagnose_recovery(flow)!=plan:raise ValueError('승인 화면 이후 결과/컨셉/입력이 바뀌었습니다. 진단을 다시 확인하세요.')
    if human:actor,_=human('리메시 실패 대안: 기존 면·UV 유지 및 재질 준비 새 요청 승인')
    else:
        actor=read('작업자 이름: ').strip()
        if not actor:raise ValueError('작업자 이름이 필요합니다.')
    # 이름 입력 중에도 결과가 바뀔 수 있으므로 실행 준비 전에 다시 검증한다.
    if diagnose_recovery(flow)!=plan:raise ValueError('승인 후 입력이 바뀌었습니다. 새 요청을 만들지 않았습니다.')
    executable=find_blender()
    state=flow.status();concept=flow.checked(state['selected'])
    context={'work':flow.folder.name,'source_model':state.get('model',{}).get('entrypoint'),
             'recovery':{'plan':plan,'approval':'explicit_user_confirmation','automatic_retries':0}}
    job=prepare_job(Path(plan['model']),flow.folder/'Blender_정리/실행기록',options=plan['options'],
                    actor=actor,context=context,concept=concept)
    index_input_textures(job,flow.folder)
    run_job(job,executable=executable,progress=write)
    current=publish_result(job,flow.folder)
    from blender_console import show_result
    show_result(current,write)
    write('해결안 수행 결과를 저장했습니다. 최종 확인·등록 전에는 원래 모델을 대신 채택하지 않습니다.')
    return current

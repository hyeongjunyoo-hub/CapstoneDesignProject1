"""저장 상태에 근거한 다음 작업 안내. 이 모듈은 파일/승인/외부 서비스를 변경하지 않는다."""

import json
from pathlib import Path

from blender_prepare import checked_result
from concept import ConceptSession
from local_workflow import discover_model_inputs
from pipeline import fingerprint
from prepared_material import prepared_sources
from storage import verified_generated_archive, finder_metadata


PHASES=('컨셉 정하기','이미지 만들기','이미지 선택','Meshy 모델 준비','Blender 확인','모델 검수','언리얼·전달 ZIP')


def card(phase, action, label, why, *, secondary=None, review_key=None):
    return {'phase':phase,'title':PHASES[phase-1],'action':action,'label':label,'why':why,
            'secondary':secondary,'review_key':review_key}


def next_action(flow, seen=()):
    """완료하지 않은 작업을 추천한다. 파일 존재만으로 품질/전달 완료를 승인하지 않는다."""
    state=flow.status();stage=state['stage']
    if stage in {'generation_failed','generation_running'}:
        return card(2,'generate','이전 요청 확인 후 생성 화면 열기',
                    '실패·중단 이력이 있습니다. 자동 재시도하지 않으며 이전 요청과 비용 상태부터 확인합니다.')
    if not state.get('selected'):
        if stage=='image_review' and state.get('images'):
            return card(3,'select','생성 이미지 확인·선택','이미지가 저장됐습니다. 사용할 후보를 직접 선택하세요.',
                        secondary=('chat','이미지 수정 방향 상의'))
        if stage in {'generation_setup','generation_ready'}:
            return card(2,'generate','이미지 생성 준비·비용 확인','컨셉 확인을 마쳤습니다. 실제 생성 전 전송·비용 확인을 받습니다.')
        if stage in {'draft','concept_review'}:
            try:ConceptSession(flow).latest_draft()
            except ValueError:pass
            else:return card(1,'adopt','AI 제안을 설명문 초안으로 저장','저장 가능한 새 제안이 있습니다. 내용을 확인한 뒤 저장합니다.')
            if state.get('prompt') and stage=='concept_review':
                return card(1,'confirm','저장된 컨셉 확인','설명문이 저장됐습니다. 확인하면 이미지 생성 단계로 이어집니다.',
                            secondary=('chat','컨셉을 더 상의하기'))
            return card(1,'chat','AI와 컨셉 상의하기','원하는 형태·색·무늬를 대화로 정합니다. 새 제안이 생기면 다음 번호를 안내합니다.',
                        secondary=('references','참고 이미지 먼저 선택'))

    current=flow.folder/'Blender_정리/현재_결과'
    if (current/'manifest.json').is_file():
        try:
            model,_,manifest=checked_result(current)
            result_path=current/'result.json'
            if fingerprint(result_path)!=manifest.get('result'):
                raise ValueError('Blender 보고서가 기록 이후 변경됐습니다.')
            result=json.loads(result_path.read_text())
            if manifest.get('context',{}).get('work') not in {None,flow.folder.name}:
                raise ValueError('다른 개체의 Blender 결과입니다.')
            concept=manifest.get('concept')
            if concept and state.get('selected'):
                selected=state['selected'].get('source_image',state['selected'])
                if concept['sha256'] not in {state['selected']['sha256'],selected['sha256']}:
                    return card(5,'blender','현재 컨셉의 Blender 작업 선택','이전 결과와 현재 선택 이미지가 다릅니다. 예전 결과를 자동 채택하지 않습니다.')
        except (ValueError,OSError,KeyError,TypeError) as error:
            return card(5,'files','현재 결과·보존 파일 확인','Blender 결과 확인이 필요합니다: '+str(error),
                        secondary=('blender','원본으로 새 Blender 작업 선택'))
        key=flow.folder.name+':'+fingerprint(result_path)['sha256']
        problems=[*result.get('errors',[]),*result.get('delivery_readiness',{}).get('reasons',[])]
        incomplete=bool(problems) or result.get('delivery_readiness',{}).get('status')=='needs_input'
        if incomplete:
            from blender_recovery import diagnose_recovery
            try:plan=diagnose_recovery(flow)
            except (ValueError,OSError,KeyError,TypeError):plan=None
            if plan and plan['available']:
                return card(5,'recover','Agent 원인 진단·해결안 승인',
                            '이미 사각면인 입력의 재리메시가 실패했습니다. 현재 면·UV 유지 대안을 설명하고 승인 후 한 번 실행합니다.',
                            secondary=('review_blender','기존 실패 결과 보기'))
            reason=('Blender 처리 중 문제가 보고됐습니다. 결과와 오류를 먼저 확인하세요.' if result.get('errors') else
                    '검사 결과는 있지만 언리얼 전달 준비에 보완할 자료가 있습니다. 필요한 항목을 먼저 확인하세요.')
            if key not in seen:
                return card(5,'review_blender','Blender 결과·보완 사항 확인',reason,
                            secondary=('blender','보완할 Blender 작업 선택'),review_key=key)
            return card(5,'blender','보완할 작업 선택','확인한 보완 항목에 맞춰 작업을 고르세요. 검사만 다시 실행하면 같은 보완 안내가 남을 수 있습니다.',
                        secondary=('review_blender','검사 결과 다시 보기'),review_key=key)
        registered=(state.get('model') or {}).get('entrypoint')
        if not registered or {k:registered[k] for k in ('sha256','bytes')}!=fingerprint(model):
            if key not in seen:
                return card(5,'review_blender','Blender 결과·비교 이미지 확인','처리 후보가 준비됐습니다. 형상과 텍스처를 직접 확인한 뒤 채택합니다.',
                            secondary=('blender','다른 설정으로 작업 선택'),review_key=key)
            return card(5,'accept_blender','확인한 결과를 현재 모델로 등록','결과 채택은 별도 확인입니다. 이전 원본·검수 이력은 보존합니다.',
                        secondary=('review_blender','비교 결과 다시 보기'),review_key=key)
        flow.checked(registered)
        if not state.get('report') or stage in {'inspection_ready','inspection_failed','inspection_running'}:
            return card(6,'inspect','등록한 모델 기술 검수','Blender 결과를 현재 모델로 등록했습니다. 이 모델의 검수를 진행합니다.')
        if stage=='changes_requested':
            return card(5,'blender','수정할 Blender 작업 선택','수정 요청이 기록돼 있습니다. 기존 결과를 그대로 전달 완료로 표시하지 않습니다.')
        if stage not in {'team_review','handoff_ready','packaged'}:
            return card(6,'inspection_report','현재 모델 검수 결과 확인','현재 기록을 확인한 뒤 다음 작업을 선택하세요.')
        try:prepared_sources(flow,state)
        except (ValueError,OSError,KeyError,TypeError) as error:
            return card(6,'inspection_report','검수·재질 준비 보완 사항 확인',str(error),
                        secondary=('blender','Blender 보완 작업 선택'))
        archive=current/(flow.folder.name+'_전달.zip')
        if archive.is_file() and (current/'전달_목록.json').is_file():
            return card(7,'delivery','전달 ZIP 확인·위치 보기','전달 ZIP이 있습니다. 현재 모델·자료와 일치하는지 검사한 뒤 전달할 파일을 표시합니다.',
                        secondary=('export','언리얼·ZIP 다시 준비하기'))
        return card(7,'export','언리얼 재질 준비·전달 ZIP 만들기','등록 모델의 기술 검수가 저장됐습니다. 내보낼 자료를 확인한 뒤 통합 ZIP을 준비합니다.',
                    secondary=('inspection_report','검수 결과 다시 보기'))

    try:inputs=discover_model_inputs(flow.folder)
    except ValueError as error:
        return card(4,'blender','FBX 경로 직접 선택',str(error))
    if inputs or state.get('model'):
        return card(5,'blender','Blender 검사·정리 작업 선택','FBX가 준비됐습니다. 이미 Quad 모델이면 검사부터 고를 수 있으며 실행 설정을 먼저 확인합니다.')
    return card(4,'model_input','Meshy 입력 폴더 확인·FBX 선택',
                'Meshy에서 모델과 텍스처를 다운로드한 뒤 이 개체 폴더에 넣으세요. 준비되면 1을 눌러 파일을 선택합니다.',
                secondary=('meshy','선택 이미지·Meshy 요청문 보기'))


def checked_delivery(flow):
    """수동 수정/다른 컨셉/현재 모델과 다른 ZIP을 완료로 안내하지 않는다. 사용자 코드 실행 없음."""
    source,_,_=prepared_sources(flow)
    current=flow.folder/'Blender_정리/현재_결과'
    _,_,manifest=checked_result(current)
    index=json.loads((current/'전달_목록.json').read_text())
    config=json.loads((current/'언리얼/prepared_config.json').read_text())
    if config.get('outer_config',{}).get('source')!=source:
        raise ValueError('현재 선택·모델·검수와 다른 전달 ZIP입니다. 자료를 확인한 뒤 새로 내보내세요.')
    for relative,expected in index.get('files',{}).items():
        if Path(relative).is_absolute() or '..' in Path(relative).parts:
            raise ValueError('전달 목록에 허용하지 않는 경로가 있습니다.')
        if finder_metadata(relative):continue
        raw=current/relative
        if raw.is_symlink() or not raw.resolve().is_relative_to(current.resolve()) or fingerprint(raw)!=expected:
            raise ValueError('전달 자료가 기록 이후 변경됐습니다: '+relative)
    archive=current/(flow.folder.name+'_전달.zip')
    if not verified_generated_archive(archive,index,flow.folder.name,manifest):
        raise ValueError('ZIP 내용이 기록과 다릅니다. 기존 파일을 보존했으며 완료로 표시하지 않았습니다.')
    return archive

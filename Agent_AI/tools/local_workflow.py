"""로컬 제작 요청을 대화 호출 전에 구분하고, 미등록 FBX의 위치만 찾는다."""

import os
import json
from pathlib import Path
import re
import unicodedata


EXCLUDED = {'흐름', 'Blender_정리', '반환모델_원본', '검수', '팀전달', '머티리얼_내보내기',
            '이미지_원본', '이미지_수정본', '3D입력_원본', '참고_원본', 'Meshy_요청',
            'Blender_현재', '입력_현재', '__pycache__'}


def discover_model_inputs(work):
    """출력/이력/심볼릭 링크를 제외한 개체 폴더의 FBX. 등록·복사·내용 전송 없음."""
    work = Path(work).resolve()
    found = []
    visited = 0
    for directory, folders, files in os.walk(work, followlinks=False):
        base = Path(directory)
        depth = len(base.relative_to(work).parts)
        folders[:] = sorted(name for name in folders if depth < 4 and name not in EXCLUDED
                            and not name.startswith('.') and not (base/name).is_symlink())
        for name in sorted(files):
            visited += 1
            if visited > 4096:
                raise ValueError('입력 폴더의 파일이 많습니다. 사용할 FBX 경로를 직접 선택하세요.')
            path = base/name
            if path.suffix.lower() == '.fbx' and not path.is_symlink() and path.is_file():
                found.append(path)
    return found


def local_intent(text):
    """실행 설정 화면까지만 연결한다. 이 분류만으로 Blender 작업을 시작하지 않는다."""
    value = unicodedata.normalize('NFKC', text).lower().strip().lstrip('/').strip()
    compact = re.sub(r'\s+', '', value)
    if re.search(r'하지[는도]?마|하지말|안할|안해|보류|취소|나중에|중지|실행하지', compact):
        return None
    operation = re.search(r'리토폴(?:로지)?|리메[시쉬]|retopolog|remesh|메[시쉬](?:검사|정리)', compact)
    blender = '블렌더' in compact or 'blender' in compact
    explanation = re.search(r'무엇|뭐야|뭔지|차이|개념|원리|설명만', compact)
    action = re.search(r'해줘|해주세요|해줄|진행|실행|해야|하자|시작|정리해|검사해|부탁', compact)
    if not explanation and (operation or (blender and re.search(r'검사|정리', compact))) and action:
        return 'prepare_blender'
    arrived = re.search(r'넣었|넣어두|넣어놨|다운받았|다운로드했|가져왔|준비했|제작해서|생성해서|저장했', compact)
    if arrived and re.search(r'fbx|텍스[처쳐]|모델|메[시쉬]', compact) and re.search(r'폴더|경로|파일', compact):
        return 'model_arrived'
    if blender and not explanation and re.search(r'연결|설치|가능|지원|자동', compact):
        return 'local_status'
    if re.search(r'다음(?:은|단계|에뭘)|어디까지|현재(?:상태|진행)', compact):
        return 'local_status'
    return None


def next_step(work, state):
    current = Path(work)/'Blender_정리/현재_결과'
    prepared = (current/'model.fbx').is_file() and (current/'result.json').is_file()
    if prepared:
        try:
            result=json.loads((current/'result.json').read_text())
        except (ValueError,OSError):
            return '4 → 6에서 현재 Blender 보고서를 확인하세요. 보고서를 읽지 못해 다음 단계로 자동 안내하지 않았습니다.'
        if result.get('errors') or result.get('delivery_readiness',{}).get('status')=='needs_input':
            return '4 → 6에서 Blender 검사 결과·보완 항목 확인 → 4 → 5에서 필요한 정리/리메시 선택. 현재 결과를 전달 완료로 처리하지 않습니다.'
    if prepared and not state.get('model'):
        return 'Blender 결과가 있습니다. 4 → 6 결과 확인 → 4 → 7 직접 확인한 결과 등록 → 4 → 1 검수 → 5 → 1 언리얼·전달 ZIP'
    if not state.get('model') and discover_model_inputs(work):
        return '미등록 FBX가 있습니다. 4에서 Blender 검사·리메시 → 결과 직접 확인·등록 → 검수 → 언리얼·전달 ZIP'
    if state.get('model') and not prepared:
        return '4 → 5 Blender 검사·리메시 → 4 → 6 결과 확인·7 등록 → 4 → 1 검수 → 5 → 1 언리얼·전달 ZIP'
    return None

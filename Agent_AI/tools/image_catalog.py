"""현재 개체의 생성 이력에서 후보와 당시 컨셉을 복구한다. 조회는 상태를 바꾸지 않는다."""

from copy import deepcopy


CONTEXT_KEYS = ('revision', 'prompt', 'references', 'reference_consent', 'concept_confirmation')


def context_of(state):
    return {key: deepcopy(state[key]) for key in CONTEXT_KEYS if key in state}


def image_catalog(flow, state=None):
    state = flow.status() if state is None else state
    groups = []
    context = {'revision': 0, 'references': []}
    images = []

    def group():
        if images:
            groups.append({'context': deepcopy(context), 'images': deepcopy(images)})

    for event in state.get('history', []):
        kind = event.get('event'); data = event.get('details', {})
        if kind in {'draft_saved', 'references_selected', 'references_reused', 'design_reopened'}:
            group(); images = []
            context['revision'] = context.get('revision', 0) + 1
            context.pop('concept_confirmation', None)
            if kind == 'draft_saved':
                context['prompt'] = deepcopy(data.get('prompt'))
            elif kind in {'references_selected', 'references_reused'}:
                context['references'] = deepcopy(data.get('references', []))
                context['reference_consent'] = deepcopy(data.get('consent'))
            else:
                context.pop('prompt', None)
        elif kind == 'concept_confirmed':
            context['concept_confirmation'] = deepcopy(data)
        elif kind == 'generation_started':
            context['revision'] = data.get('revision', context.get('revision', 0))
            if data.get('source_context'):
                context = deepcopy(data['source_context'])
        elif kind in {'image_ready_for_human', 'modeling_image_requires_human'}:
            if isinstance(data, dict) and data.get('path'):
                images.append(deepcopy(data))
        elif kind == 'historical_image_selected':
            group()
            context = deepcopy(data['active_context'])
            images = deepcopy(data['images'])
    group()

    # 현재 후보가 먼저 나온다. 이전 UI의 1번은 유지하고 과거 후보를 뒤에 붙인다.
    groups.insert(0, {'context': context_of(state), 'images': state.get('images', [])})
    candidates = []; seen = set()
    for group in groups:
        for image in group['images']:
            if image.get('path') in seen:
                continue
            seen.add(image.get('path'))
            item = {'image': image, 'context': group['context'], 'images': group['images'],
                    'historical': image not in state.get('images', []), 'problem': None}
            try:
                flow.checked(image)
                ctx = item['context']
                if not ctx.get('prompt') or not ctx.get('concept_confirmation'):
                    raise ValueError('생성 당시 확정 컨셉 기록을 확인할 수 없습니다.')
                flow.checked(ctx['prompt'])
                flow.reference_scope(ctx)
                for reference in ctx.get('references', []):
                    flow.checked(reference['artifact'])
                if image.get('source_image'):
                    flow.checked(image['source_image'])
                    if image['source_image'] not in group['images']:
                        raise ValueError('회색 이미지의 컬러 원본 연결을 확인할 수 없습니다.')
            except (ValueError, OSError, KeyError, TypeError) as error:
                item['problem'] = str(error)
            candidates.append(item)

    # 파일만 존재하고 이력에 없는 자료는 숨기지 않되, 출처를 추정해 채택하지 않는다.
    for directory in ('이미지_원본', '3D입력_원본'):
        for path in sorted((flow.folder / directory).glob('*/*')):
            if not path.is_file() or path.is_symlink() or path.suffix.lower() not in {'.png','.jpg','.jpeg','.webp'}:
                continue
            relative = str(path.relative_to(flow.folder))
            if relative in seen:
                continue
            seen.add(relative)
            candidates.append({'image': flow.artifact(path), 'historical': True, 'context': {}, 'images': [],
                               'problem': '생성 당시 컨셉 연결 이력이 없는 파일입니다. 출처 확인 전 선택할 수 없습니다.'})
    return candidates

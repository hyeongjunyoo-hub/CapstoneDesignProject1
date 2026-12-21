"""확정 설명문 기반 움직임 제안. 애니메이션/실제 생태/리깅 완료와 구분한다."""
import json
from uuid import uuid4

from concept import ConceptSession
from pipeline import timestamp


def movement_source(flow):
    state = flow.status()
    if not state.get('selected') or not state.get('prompt'):
        raise ValueError('이미지를 먼저 확인·선택하세요.')
    flow.checked(state['selected']);flow.checked(state['prompt'])
    return {'selected': state['selected'], 'prompt': state['prompt'], 'revision':state['revision']}


def current_movement(flow):
    source = movement_source(flow)
    item = flow.status().get('movement')
    if not item:return None
    data = json.loads(flow.checked(item['data']).read_text(encoding='utf-8'))
    flow.checked(item['text'])
    return item if data['source'] == source else None


def generate_movement(flow, client):
    existing = current_movement(flow)
    if existing:return existing
    source = movement_source(flow)
    turn = ConceptSession(flow, client).ask(
        '확정된 생물 컨셉에 맞는 움직임 특성을 간단한 한국어로 제안해 줘. '
        '어느 부위가 어떻게 움직여 유영하는지, 느린 이완/수축과 쉬는 모습을 설명해 줘. '
        '현재 선택 이미지의 실제 시각 분석이 아니라 함께 전달된 확정 설명문을 기준으로 해 줘.', purpose='movement')
    if turn.get('response_mode') == 'text_only':
        raise ValueError('움직임 답변 형식을 확인하지 못했습니다. 다시 요청하기 전 기록을 확인하세요.')
    with flow.edit() as state:
        if {'selected':state.get('selected'),'prompt':state.get('prompt'),'revision':state['revision']} != source:
            raise ValueError('요청 중 컨셉/이미지가 바뀌어 현재 움직임으로 연결하지 않았습니다. 대화는 보존했습니다.')
        folder = flow.folder / '움직임_특성' / uuid4().hex
        folder.mkdir(parents=True)
        text = folder / '움직임_특성.md';data = folder / 'movement.json'
        proposal = turn['answer']['reply'].strip()
        text.write_text(f'# {flow.folder.name} — 움직임 특성\n\n{proposal}\n\n'
                        'AI가 컨셉 설명문을 바탕으로 만든 연출 제안입니다. 생성 이미지 직접 분석·실제 생태 검증·'
                        '리깅/애니메이션 구현 결과가 아닙니다. 최종 움직임은 팀이 확인·수정합니다.\n', encoding='utf-8')
        data.write_text(json.dumps({'source':source,'proposal':proposal,'turn_id':turn['id'],
                                   'call_id':turn['call_id'],'at':timestamp(),'status':'ai_proposal',
                                   'basis':'confirmed_concept_text','animation':'not_implemented'},ensure_ascii=False,indent=2),encoding='utf-8')
        state['movement'] = {'text':flow.artifact(text),'data':flow.artifact(data)}
        flow.save(state,'movement_proposed',state['movement'])
        return state['movement']

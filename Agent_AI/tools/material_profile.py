"""Blender 실제 결과에서 후속 재질 전달 가능 여부를 판독한다. 품질 승인 아님."""


def connect_material_stage(result):
    reasons=[]
    outer=result.get('after',[]);tissue=result.get('interior_meshes',[])
    if len(outer)!=1 or len(outer[0].get('materials',[]))!=1:
        reasons.append('현재 재질 연결은 외피 메시1개·외피 슬롯1개를 지원합니다. 다중 부위/슬롯은 사람의 재질 구분이 필요합니다.')
    if len(tissue)>1 or any(len(o.get('materials',[]))!=1 for o in tissue):
        reasons.append('내부 조직의 메시/슬롯 구분을 확인하세요.')
    if outer and (not outer[0].get('uv') or outer[0]['uv'][0].get('nonfinite_triangles',0)):
        reasons.append('외피 UV0이 필요합니다. Blender 리메시·텍스처 전달을 먼저 실행하세요.')
    maps={}
    for item in result.get('textures',[]):
        role=item.get('role')
        if role in {'color','roughness','metallic','normal'} and item.get('file','').startswith('textures/baked/'):
            if role in maps:reasons.append('같은 용도의 맵이 여러 개여서 자동 연결하지 않았습니다: '+role)
            maps[role]=item
    if set(maps)!={'color','roughness','metallic','normal'}:
        reasons.append('결과 UV용 재질 맵 준비가 완료되지 않았습니다. 리메시 실패가 있으면 그 원인을 먼저 해결해야 하며, 이 안내만으로 입력 텍스처 누락을 뜻하지 않습니다. 없는 무늬/합본 채널은 추정하지 않습니다.')
    if 'normal' in maps and not (maps['normal'].get('normal_convention') or '').startswith('DirectX tangent / Green -Y'):
        reasons.append('Normal 규약을 확인하지 못했습니다.')
    if result.get('errors'):reasons.append('Blender 수행 오류가 남아 있습니다. 보고서를 확인하고 수정한 새 요청으로 진행하세요.')
    checks=result.get('roundtrip',{}).get('checks',{})
    if not checks or not all(checks.values()):reasons.append('FBX 재임포트 검사 결과를 확인하세요.')
    result['delivery_readiness']={'status':'needs_input' if reasons else 'ready_after_human_check',
        'reasons':reasons,'quality_decision':'사람 확인 필요',
        'next':'입력/보고서 보완 후 새 요청' if reasons else '결과 확인 → 작업4→7 등록 → 4→1 검수 → 5→1 재질·통합ZIP'}
    if not reasons:
        result['material_profile']={'kind':'prepared-outer-and-tissue-v1',
            'outer':outer[0]['name'],'outer_slot':outer[0]['materials'][0],
            'tissue':tissue[0]['name'] if tissue else None,
            'tissue_slot':tissue[0]['materials'][0] if tissue else None,
            'tissue_color':result['options'].get('tissue_color','#d3b395'),'normal_strength':0.0,
            'normal_note':'새로 베이크한 기하 Normal은 투사 품질 비교 전 기본 강도0. 필요하면 0~1로 비교하세요.',
            'uv_layout_quality':'rendered_candidate_not_full_uv_audit'}
    return result['delivery_readiness']

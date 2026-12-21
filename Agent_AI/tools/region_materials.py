"""모델에 연결된 부위 마스크의 지문·사용자 경계 확인을 관리한다."""
import re
from confirmed_assets import safe_file,digest,save
from pipeline import timestamp


def checked_regions(creature, require_approved=True):
    data=creature.checked();regions=data.get('surface_regions')
    if regions is None:return None
    if regions.get('source_fbx_sha256')!=data['files'][data['fbx']]:raise ValueError('부위 마스크와 현재 모델이 다릅니다.')
    path=safe_file(creature.folder,regions['mask'])
    if digest(path)!=regions['mask_sha256']:raise ValueError('부위 마스크가 변경됐습니다.')
    if set(regions['shell_tints'])!={x['name'] for x in data['looks']}:
        raise ValueError('부위별 색상과 현재 무늬의 연결이 다릅니다.')
    if any(not re.fullmatch('#[0-9A-Fa-f]{6}',c) for c in regions['shell_tints'].values()):raise ValueError('등껍질 색상 형식 오류')
    if require_approved and not regions.get('approved_by'):
        raise ValueError('등껍질/살 경계를 먼저 확인하세요: 무늬 메뉴5 부위 분리 확인')
    return regions


def approve_regions(creature,actor):
    if not actor.strip():raise ValueError('확인자가 필요합니다.')
    regions=checked_regions(creature,False)
    if regions is None:raise ValueError('분리 마스크 후보가 없습니다.')
    regions=dict(regions,approved_by=actor,approved_at=timestamp())
    data=creature.checked();data['surface_regions']=regions
    data['approvals'].append({'at':timestamp(),'actor':actor,'setting':'surface_regions',
                             'value':{'mask_sha256':regions['mask_sha256'],'scope':'등껍질/살 경계 확인'}})
    save(creature.path,data)

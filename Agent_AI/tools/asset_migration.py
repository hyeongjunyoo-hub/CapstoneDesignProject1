"""사용자 요청으로 실행하는 원본 이동/추가 무늬 초기화. 원본 바이트와 과거 선택은 보존한다."""
import json
import sys
from pathlib import Path
from uuid import uuid4

from asset_layout import named_child
from confirmed_assets import ConfirmedCreature, digest, inventory, save
from pipeline import timestamp
from storage import snapshot_copy


def migration_plan(root):
    root=Path(root).resolve();moves=[];records=[]
    legacy=root.parent/'DeepSea_Creatures'
    if legacy.is_dir():
        if legacy.is_symlink():raise ValueError('원본 루트 링크는 이동하지 않습니다.')
        for source in sorted(legacy.iterdir()):
            if not source.is_dir():
                if source.name!='.DS_Store':raise ValueError('예상하지 않은 원본 루트 파일입니다: '+str(source))
                continue
            creature=ConfirmedCreature(root,source.name);data=creature.checked()
            if Path(data['source']).resolve()!=source.resolve():raise ValueError('등록 원본과 이동 대상이 다릅니다.')
            target=creature.folder/'원본'
            moves.append({'source':str(source),'target':str(target),'files':inventory(source)})
            records.append({'path':str(creature.path),'before_sha256':digest(creature.path),
                            'before':data,'new_source':str(target)})
    references=named_child(root.parent,'생물레퍼런스이미지')
    if references.is_dir():moves.append({'source':str(references),'target':str(root/'생물레퍼런스이미지'),'files':inventory(references)})
    old=named_child(root.parent,'그림')
    if old.is_dir():moves.append({'source':str(old),'target':str(root/'보관/이전_그림'),'files':inventory(old)})
    for item in moves:
        target=Path(item['target'])
        if not target.resolve().is_relative_to(root) or any(p.is_symlink() for p in [target,*target.parents]):
            raise ValueError('대상 경로가 Agent 폴더 밖이거나 링크입니다.')
        if Path(item['target']).exists() or Path(item['target']).is_symlink():
            raise ValueError('대상 폴더가 이미 있습니다. 자동 병합하지 않습니다: '+item['target'])
    return {'moves':moves,'records':records}


def migrate_assets(root):
    root=Path(root).resolve();plan=migration_plan(root)
    if not plan['moves']:return {'status':'already_consolidated','moves':[]}
    folder=root/'검증/자료통합_실행기록'/uuid4().hex;folder.mkdir(parents=True)
    save(folder/'plan.json',plan)
    originals={r['path']:Path(r['path']).read_bytes() for r in plan['records']}
    moved=[]
    try:
        # 모든 지문과 목적지를 다시 확인한 뒤 이동한다. 복사·심볼릭 링크로 외부 의존을 남기지 않는다.
        for item in plan['moves']:
            if inventory(item['source'])!=item['files'] or Path(item['target']).exists():raise ValueError('계획 이후 파일/대상 경로가 바뀌었습니다.')
        for r in plan['records']:
            if digest(r['path'])!=r['before_sha256']:raise ValueError('등록 상태가 변경됐습니다. 실행 중인 Agent를 종료하세요.')
        for item in plan['moves']:
            target=Path(item['target']);target.parent.mkdir(parents=True,exist_ok=True)
            Path(item['source']).rename(target);moved.append(item)
            if inventory(target)!=item['files']:raise ValueError('이동 후 파일 지문이 다릅니다.')
        for r in plan['records']:
            if digest(r['path'])!=r['before_sha256']:raise ValueError('이동 중 등록 상태가 변경됐습니다.')
            data=r['before'];previous=data['source'];data['source']=r['new_source']
            data.setdefault('location_history',[]).append({'at':timestamp(),'previous':previous,
                'current':r['new_source'],'reason':'사용자 요청: Agent_AI 안으로 확정 원본 이동'})
            save(r['path'],data)
        for r in plan['records']:ConfirmedCreature(root,r['before']['id']).checked()
        # 외부 루트에 남은 Finder 표시 파일만 보관해 옛 폴더를 없앤다.
        legacy=root.parent/'DeepSea_Creatures'
        if legacy.is_dir():
            if any(p.name!='.DS_Store' for p in legacy.iterdir()):raise ValueError('원본 루트에 새 파일이 생겼습니다.')
            target=folder/'옛_원본루트_표시정보';legacy.rename(target)
        result={'status':'completed','at':timestamp(),'moves':plan['moves'],'records_updated':len(plan['records'])}
        save(folder/'result.json',result);return result
    except Exception:
        for item in reversed(moved):
            target=Path(item['target']);source=Path(item['source'])
            source.parent.mkdir(parents=True,exist_ok=True)
            if target.exists() and not source.exists():target.rename(source)
        for name,raw in originals.items():
            p=Path(name);temporary=p.with_name('.restore-'+uuid4().hex);temporary.write_bytes(raw);temporary.replace(p)
        save(folder/'failure.json',{'status':'rolled_back','at':timestamp()})
        raise


def reset_additional_looks(creature, *, expected_sha256):
    data=creature.checked()
    if digest(creature.path)!=expected_sha256:raise ValueError('초기화 확인 후 설정이 바뀌었습니다.')
    if data['exports']:raise ValueError('전달 ZIP이 있어 범위를 다시 확인해야 합니다. 자동 삭제하지 않습니다.')
    if not data['looks']:return None
    proposals=creature.folder/'제안기록'
    files=list(proposals.iterdir()) if proposals.exists() else []
    if any(p.is_symlink() or not p.is_file() or p.suffix!='.json' for p in files):
        raise ValueError('새 무늬 제안 외 파일이 있어 초기화 범위를 확인해야 합니다.')
    for p in files:
        if json.loads(p.read_text(encoding='utf-8')).get('status') not in {'proposed','failed','started'}:
            raise ValueError('알 수 없는 제안 기록은 이동하지 않습니다.')
    folder=creature.folder/'.이력/추가무늬_초기화'/uuid4().hex;folder.mkdir(parents=True)
    save(folder/'등록_초기화전.json',data)
    moved=[]
    try:
        for p in files:
            destination=folder/p.name;p.rename(destination);moved.append((p,destination))
        data['looks']=[]
        data.setdefault('look_resets',[]).append({'at':timestamp(),'requested_by':'이기욱','executed_by':'Codex',
            'scope':'추가 무늬 설정/제안만 초기화; 원본·기존 승인/사용량 보존',
            'previous':str((folder/'등록_초기화전.json').relative_to(creature.folder))})
        save(creature.path,data)
        if proposals.is_dir() and not any(proposals.iterdir()):proposals.rmdir()
        return folder
    except Exception:
        for source,target in moved:target.rename(source)
        raise


def share_payload_duplicates(roots, *, dry_run=False):
    """원본/출력 경로와 바이트는 유지하고 동일 payload만 독립적인 APFS COW로 공유한다."""
    if sys.platform!='darwin':return {'supported':False,'shared_files':0,'shared_logical_bytes':0}
    groups={};items=[];skipped=[]
    extensions={'.fbx','.blend','.blend1','.blend2','.png','.jpg','.jpeg','.zip','.glb','.obj'}
    for root in roots:
        for path in sorted(Path(root).rglob('*')):
            if not path.is_file() or path.is_symlink() or path.suffix.lower() not in extensions or path.stat().st_size<65536:continue
            expected={'sha256':digest(path),'bytes':path.stat().st_size};key=(expected['sha256'],expected['bytes'])
            if key not in groups:groups[key]=path;continue
            original=groups[key]
            if original.resolve()==path.resolve():continue
            if dry_run:items.append({'path':str(path),'same_as':str(original),'bytes':expected['bytes']});continue
            try:result=snapshot_copy(original,path,expected=expected,preserve_existing_metadata=True)
            except (ValueError,OSError):skipped.append(str(path));continue
            if result['cloned']:items.append({'path':str(path),'same_as':str(original),'bytes':expected['bytes']})
    return {'supported':True,'dry_run':dry_run,'shared_files':len(items),'shared_logical_bytes':sum(x['bytes'] for x in items),
            'items':items,'skipped':skipped,'physical_bytes_freed':'not_measured'}

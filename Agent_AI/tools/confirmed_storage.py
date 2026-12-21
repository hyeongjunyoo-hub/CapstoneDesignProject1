"""검증된 자동 전달 캐시만 정리. 원본·편집본·수정본·미등록 자료는 보존."""
import json,hashlib,zipfile,shutil,re
from pathlib import Path
from confirmed_assets import safe_file,digest,inventory,save
from pipeline import timestamp


def extracted_folder(zip_path, record):
    name = record.get('cache_folder')
    if name is None:
        return zip_path.with_suffix('')
    if not isinstance(name, str) or re.fullmatch(r'rig_[a-f0-9]{32}', name) is None:
        raise ValueError('전달 폴더 이름을 확인하세요.')
    return zip_path.parent / name


def verified_zip(creature,record):
    path=safe_file(creature.folder,record['zip'])
    if digest(path)!=record['zip_sha256']:raise ValueError('기존 ZIP이 변경됐습니다.')
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or 'manifest.json' not in names:raise ValueError('ZIP 항목 오류')
        for name in names:
            p=Path(name)
            if p.is_absolute() or '..' in p.parts or '\\' in name or p.as_posix()!=name:raise ValueError('안전하지 않은 ZIP 경로')
        manifest=z.read('manifest.json')
        if hashlib.sha256(manifest).hexdigest()!=record['manifest_sha256']:raise ValueError('전달 목록 변경')
        expected={**json.loads(manifest)['files'],'manifest.json':record['manifest_sha256']}
        if set(names)!=set(expected):raise ValueError('ZIP 항목 변경')
        for name,sha in expected.items():
            if hashlib.sha256(z.read(name)).hexdigest()!=sha:raise ValueError('ZIP 내용 변경')
    folder=extracted_folder(path,record)
    if folder.exists():
        if inventory(folder)!=expected:raise ValueError('전달 폴더 수정본은 보존합니다.')
    elif not record.get('cache_pruned'):raise ValueError('전달 폴더가 누락됐습니다.')
    return path


def policy(creature):
    path=creature.folder/'용량관리.json'
    value=json.loads(path.read_text()) if path.exists() else {'keep_zips':2,'pinned':[]}
    if type(value.get('keep_zips')) is not int or not 1<=value['keep_zips']<=20 or not isinstance(value.get('pinned'),list):raise ValueError('용량관리 설정 형식 오류')
    return value


def optimize(creature,current=None,dry_run=False):
    path=creature.folder/'리깅_전달기록.json';records=json.loads(path.read_text()) if path.exists() else {}
    config=policy(creature);items=[];skipped=[];removed=0
    ordered=sorted(records,key=lambda k:records[k].get('created_at',''),reverse=True)
    keep=set(ordered[:config['keep_zips']]);pins=set(config['pinned'])
    for key in ordered:
        record=records[key]
        try:p=verified_zip(creature,record)
        except (ValueError,OSError,zipfile.BadZipFile,KeyError):skipped.append(record.get('zip',key));continue
        if current and p.resolve()==Path(current).resolve():continue
        if record['zip'] in pins:continue
        folder=extracted_folder(p,record)
        # 압축 해제본은 검증된 ZIP에서 복원할 수 있는 자동 캐시다.
        if folder.exists():
            size=sum(f.stat().st_size for f in folder.rglob('*') if f.is_file());removed+=size
            items.append({'kind':'extracted_cache','path':str(folder),'bytes':size})
            if not dry_run:shutil.rmtree(folder);record['cache_pruned']=True
        # 이 정책 도입 이후의 자동 출력만 최근 N개 유지. 이전 전달본은 ZIP 보존.
        if record.get('managed') and key not in keep:
            size=p.stat().st_size;removed+=size;items.append({'kind':'old_generated_zip','path':str(p),'bytes':size})
            if not dry_run:
                p.unlink();records.pop(key)
    result={'at':timestamp(),'dry_run':dry_run,'removed_logical_bytes':removed,'items':items,'preserved_modified_or_missing':skipped}
    preview_result=optimize_preview_caches(creature,dry_run=dry_run)
    result['items']+=preview_result['items'];result['removed_logical_bytes']+=preview_result['bytes']
    material_result=optimize_material_previews(creature,dry_run=dry_run)
    result['items']+=material_result['items'];result['removed_logical_bytes']+=material_result['bytes']
    if not dry_run:
        save(path,records);save(creature.folder/'용량관리_최근결과.json',result)
    return result


def optimize_preview_caches(creature,dry_run=False):
    import re
    from rigging import checked
    jobs=[];items=[];size=0
    for job in (creature.folder/'리깅_유영').glob('*'):
        if not job.is_dir() or not (job/'request.json').is_file():continue
        try:
            req,_=checked(job)
            if req['mode']=='rig':jobs.append(job)
        except (ValueError,OSError,KeyError):continue
    jobs.sort(key=lambda p:(p/'request.json').stat().st_mtime,reverse=True)
    for job in jobs[2:]:
        if (job/'preview_cache_pruned.json').exists():continue
        req,result=checked(job)
        safe_file(job/'result','model.blend');safe_file(job/'result','rigged.fbx')
        execution=json.loads((job/'execution.json').read_text())
        files={n:sha for n,sha in execution['files'].items() if re.fullmatch(r'(?:pose_\d{2}\.png|travel_\d{2}\.png|유영_미리보기\.html)',n)}
        for name in files:
            p=safe_file(job/'result',name);count=p.stat().st_size;size+=count
            items.append({'kind':'old_rig_preview_frame','path':str(p),'bytes':count})
        if files and not dry_run:
            save(job/'preview_cache_pruned.json',{'execution_sha256':digest(job/'execution.json'),'files':files,'at':timestamp()})
            for name in files:safe_file(job/'result',name).unlink()
            checked(job)
    return {'items':items,'bytes':size}


def optimize_material_previews(creature,dry_run=False):
    pointer=creature.folder/'비교후보/현재_머티리얼.json'
    active=json.loads(pointer.read_text())['folder'] if pointer.exists() else None
    candidates=[];items=[];size=0
    for folder in (creature.folder/'비교후보').glob('auto_*'):
        try:
            request_path=safe_file(folder,'request.json');request=json.loads(request_path.read_text())
            key=hashlib.sha256(json.dumps(request,sort_keys=True).encode()).hexdigest()[:32]
            if folder.name!='auto_'+key:continue
            record=json.loads(safe_file(folder,'execution.json').read_text())
            if record.get('status')!='complete' or record.get('cache_pruned'):continue
            if not record.get('gallery_sha256') or digest(safe_file(folder,'비교.html'))!=record['gallery_sha256']:continue
            if {p.name for p in folder.iterdir()}-{'images','request.json','execution.json','비교.html','render.log'}:continue
            if inventory(folder/'images')!=record['files']:continue
            # 이미지 폴더에 수동 자료가 하나라도 있으면 건너뛴다.
            expected={look['name']+'_'+mode+'.png' for look in request['looks'] for mode in ('opaque','jelly')}
            if set(record['files'])!=expected:continue
            candidates.append((folder,record))
        except (ValueError,OSError,KeyError):continue
    candidates.sort(key=lambda item:(item[0]/'request.json').stat().st_mtime,reverse=True)
    for folder,record in candidates[2:]:
        if folder.relative_to(creature.folder).as_posix()==active:continue
        count=sum(p.stat().st_size for p in (folder/'images').iterdir());size+=count
        items.append({'kind':'old_material_preview_cache','path':str(folder/'images'),'bytes':count})
        if not dry_run:
            # 실패 요청이 아니라 완료된 재생성 가능 캐시임을 남긴다.
            record['cache_pruned']=True;save(folder/'execution.json',record);shutil.rmtree(folder/'images')
    return {'items':items,'bytes':size}


def storage_menu(app,creature):
    app.write('용량 관리: 원본/리깅 편집본/검수/수정 파일 유지. 검증된 전달 캐시 및 최근 N개 밖의 신규 자동 ZIP만 정리합니다.')
    app.write('1 정리 예상 보기  2 지금 정리  3 자동 ZIP 유지 개수 설정  4 현재 ZIP 보존 고정  0 돌아가기')
    choice=app.ask('선택:')
    from rigging import latest
    from rig_delivery_status import current_rig_zip
    candidate=latest(creature,'rig');current=current_rig_zip(creature,candidate[0]) if candidate else None
    if choice in {'1','2'}:
        result=optimize(creature,current,dry_run=choice=='1')
        app.write(f'정리 대상 {len(result["items"])}개 / 논리 용량 {result["removed_logical_bytes"]/1048576:.1f}MiB / 수정·누락 보호 {len(result["preserved_modified_or_missing"])}건')
    elif choice=='3':
        count=app.ask('자동 ZIP 유지 개수1~20 (Enter=취소):')
        if not count:return
        if not count.isdigit() or not 1<=int(count)<=20:raise ValueError('1~20을 입력하세요.')
        config=policy(creature);config['keep_zips']=int(count);save(creature.folder/'용량관리.json',config)
    elif choice=='4':
        if not current:raise ValueError('현재 완료된 ZIP이 없습니다.')
        config=policy(creature);relative=current.relative_to(creature.folder).as_posix()
        if relative not in config['pinned']:config['pinned'].append(relative)
        save(creature.folder/'용량관리.json',config);app.write('현재 ZIP을 자동 정리에서 보호했습니다.')

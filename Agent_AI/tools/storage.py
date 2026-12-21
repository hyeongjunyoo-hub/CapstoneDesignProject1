"""작업별 저장 최적화. 원본/등록 자료는 보존하고 검증된 과거 자동 출력만 경량화."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
from uuid import uuid4


def digest(path):
    path=Path(path);h=hashlib.sha256()
    with path.open('rb') as stream:
        while data:=stream.read(1024*1024):h.update(data)
    return {'sha256':h.hexdigest(),'bytes':path.stat().st_size}


def snapshot_copy(source,destination,*,expected=None,preserve_existing_metadata=False):
    """APFSでは独立編集可能なCOW複製。ハードリンクを使わず原本への編集波及を防ぐ。"""
    source=Path(source);destination=Path(destination)
    if source.resolve()==destination.resolve():return {'path':str(destination),'cloned':False}
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.with_name('.snapshot-'+uuid4().hex)
    try:
        cloned=False
        if sys.platform=='darwin' and source.stat().st_size>=65536:
            cloned=subprocess.run(['/bin/cp','-c','-p',str(source),str(temporary)],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
        if not cloned:
            temporary.unlink(missing_ok=True)
            shutil.copy2(source,temporary)
        if expected is not None and (digest(temporary)!=expected or digest(source)!=expected):
            raise ValueError('복제 중 내용이 변경됐습니다. 기존 파일은 유지했습니다.')
        if preserve_existing_metadata and destination.exists():
            shutil.copystat(destination,temporary)
            if hasattr(os,'listxattr'):
                original={k:os.getxattr(destination,k) for k in os.listxattr(destination)}
                for key in os.listxattr(temporary):
                    if key not in original:os.removexattr(temporary,key)
                for key,value in original.items():os.setxattr(temporary,key,value)
        temporary.replace(destination)
    finally:temporary.unlink(missing_ok=True)
    return {'path':str(destination),'cloned':cloned}


def state_artifacts(work):
    """과거 이력을 포함한 실제 Workflow artifact를 모두 보호한다."""
    path=work/'흐름/state.json';protected={}
    def visit(value):
        if isinstance(value,dict):
            if all(k in value for k in ('path','sha256','bytes')):
                p=(work/value['path']).resolve()
                if p.is_relative_to(work):protected[p]={k:value[k] for k in ('sha256','bytes')}
            for item in value.values():visit(item)
        elif isinstance(value,list):
            for item in value:visit(item)
    if path.is_file():visit(json.loads(path.read_text()))
    return protected


def finder_metadata(name):
    """정확히 .DS_Store인 안전한 상대 파일명만 표시 메타데이터로 취급한다."""
    path=Path(name)
    return not path.is_absolute() and '..' not in path.parts and path.name=='.DS_Store'


def verified_generated_archive(path,index,work_name,manifest):
    """과거 ZIP의 모든 항목이 당시 기록과 일치할 때만 자동 캐시로 분류한다."""
    if index.get('work')!=work_name or index.get('files',{}).get('model.fbx')!=manifest.get('outputs',{}).get('model.fbx'):
        return False
    files=index.get('files',{})
    if any(Path(n).is_absolute() or '..' in Path(n).parts for n in files):return False
    prefix=work_name+'/'
    try:
        with zipfile.ZipFile(path) as stream:
            if set(stream.namelist())!={prefix+n for n in [*files,'전달_목록.json']}:return False
            if json.loads(stream.read(prefix+'전달_목록.json'))!=index:return False
            for name,expected in files.items():
                h=hashlib.sha256();size=0
                with stream.open(prefix+name) as source:
                    while data:=source.read(1024*1024):h.update(data);size+=len(data)
                if {'sha256':h.hexdigest(),'bytes':size}!=expected:return False
    except (ValueError,OSError,zipfile.BadZipFile,KeyError):return False
    return True


def optimize_history(work,*,dry_run=False,compact_legacy=False):
    """완료된 실행의 변조 없는 자동 출력만 제거. 현재본·원본·state artifact는 제외."""
    work=Path(work).resolve();current=work/'Blender_정리/현재_결과'
    if not (current/'manifest.json').is_file():return {'removed_bytes':0,'removed_files':0,'items':[]}
    from blender_prepare import checked_result
    checked_result(current)
    current_manifest=json.loads((current/'manifest.json').read_text())
    current_source=Path(current_manifest.get('published_from',str(current))).resolve()
    protected=state_artifacts(work)
    # 원본 사본으로 남길 위치. 중복 입력은 이곳과 정확히 같은 바이트일 때만 정리한다.
    originals={}
    for base in (work/'반환모델_원본',work/'텍스처',work/'이미지_원본',work/'이미지_수정본'):
        if base.is_dir():
            for p in base.rglob('*'):
                if p.is_file() and not p.is_symlink():originals.setdefault(tuple(digest(p).values()),p.resolve())
    items=[];changed=[];base=work/'Blender_정리/실행기록'
    for manifest_path in sorted(base.rglob('manifest.json')):
        if manifest_path.is_symlink():continue
        folder=manifest_path.parent.resolve()
        if not folder.is_relative_to(base.resolve()):continue
        manifest=json.loads(manifest_path.read_text())
        if manifest.get('schema')!='capstone-blender-job-v1' or manifest.get('status')!='needs_review':continue
        candidates={}
        for name,expected in manifest.get('outputs',{}).items():
            if folder!=current_source and (name in {'model.blend','model.fbx'} or name.startswith(('textures/','previews/'))):
                candidates[name]=(expected,'obsolete_generated_output',None)
        # 입력 중 원본과 동일한 것, 혹은 명시적 target 정리본 스냅샷만 경량화.
        for source in manifest.get('source_files',[]):
            relative=source['relative'];expected={k:source[k] for k in ('sha256','bytes')}
            name=relative if relative.startswith('target/') else 'input/'+relative
            same=originals.get(tuple(expected.values()))
            if relative.startswith('target/') or same:
                candidates[name]=(expected,'derived_target_snapshot' if relative.startswith('target/') else 'duplicate_input',str(same) if same else None)
        concept=manifest.get('concept')
        if concept:
            same=originals.get((concept['sha256'],concept['bytes']))
            if same:candidates[concept['copy']]=({k:concept[k] for k in ('sha256','bytes')},'duplicate_concept',str(same))
        archive=folder/(work.name+'_전달.zip');index_path=folder/'전달_목록.json'
        if archive.is_file() and index_path.is_file() and verified_generated_archive(archive,json.loads(index_path.read_text()),work.name,manifest):
            candidates[archive.name]=(digest(archive),'obsolete_generated_archive',None)
        # 현재 입력 바로가기가 이 작업을 가리키면 보존 원본 폴더로 연결한다.
        link=work/'텍스처/입력_현재'
        if link.is_symlink() and link.resolve()==folder/'input':
            inputs=[s for s in manifest.get('source_files',[]) if not s['relative'].startswith('target/')]
            first=inputs[0] if inputs else None
            original=originals.get((first['sha256'],first['bytes'])) if first else None
            valid=bool(original) and all((original.parent/s['relative']).is_file() and digest(original.parent/s['relative'])=={k:s[k] for k in ('sha256','bytes')} for s in inputs)
            if valid and not dry_run:
                link.unlink();link.symlink_to(os.path.relpath(original.parent,link.parent),target_is_directory=True)
            elif not valid:
                candidates={name:value for name,value in candidates.items() if not name.startswith('input/')}
        removed={}
        for name,(expected,reason,same) in candidates.items():
            raw=folder/name;path=raw.resolve()
            if (Path(name).is_absolute() or not path.is_relative_to(folder) or raw.is_symlink()
                    or not path.is_file() or path in protected):continue
            observed=digest(path)
            if observed!=expected:
                changed.append(str(path.relative_to(work)));continue
            item={'path':str(path.relative_to(work)),**observed,'reason':reason,'original_retained_at':same}
            items.append(item);removed[name]=item
            if not dry_run:path.unlink()
        outputs=manifest.get('outputs',{})
        complete=bool(outputs) and all(not Path(name).is_absolute() and (folder/name).resolve().is_relative_to(folder)
            and (folder/name).is_file() and digest(folder/name)==expected for name,expected in outputs.items())
        normalize=manifest.get('storage_status')=='metadata_only' and complete
        if (removed or normalize) and not dry_run:
            # 처리 이력 원본은 작은 JSON으로 보존하고 보관 상태만 명시한다.
            original=folder/'manifest.before_storage_optimization.json'
            if not original.exists():shutil.copy2(manifest_path,original)
            manifest['storage_status']='outputs_preserved_inputs_compacted' if complete else 'metadata_only'
            manifest.setdefault('compacted_files',{}).update(removed)
            manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
            for directory in sorted([p for p in folder.rglob('*') if p.is_dir() and not p.is_symlink()],key=lambda p:len(p.parts),reverse=True):
                if not any(directory.iterdir()):directory.rmdir()
    if compact_legacy:
        state_path=work/'흐름/state.json'
        state=json.loads(state_path.read_text()) if state_path.is_file() else {}
        for exported in state.get('material_exports',[]):
            if not exported.get('archive') or not exported.get('manifest'):continue
            archive=(work/exported['archive']['path']).resolve()
            manifest_path=(work/exported['manifest']['path']).resolve();folder=manifest_path.parent
            if not folder.is_relative_to(work/'머티리얼_내보내기') or not archive.is_file():continue
            if digest(archive)!={k:exported['archive'][k] for k in ('sha256','bytes')}:continue
            if digest(manifest_path)!={k:exported['manifest'][k] for k in ('sha256','bytes')}:continue
            data=json.loads(manifest_path.read_text());removed={}
            with zipfile.ZipFile(archive) as stream:
                for name,expected in data.get('files',{}).items():
                    path=(folder/name).resolve()
                    if (not path.is_relative_to(folder) or not path.is_file() or path in protected
                            or Path(name).suffix.lower() not in {'.fbx','.png'}):continue
                    observed=digest(path)
                    if observed['sha256']!=expected:continue
                    try:stored=hashlib.sha256(stream.read(folder.name+'/'+name)).hexdigest()
                    except KeyError:continue
                    if stored!=expected:continue
                    item={'path':str(path.relative_to(work)),**observed,'reason':'legacy_payload_kept_in_zip',
                          'original_retained_at':str(archive.relative_to(work))}
                    items.append(item);removed[name]=item
                    if not dry_run:path.unlink()
            if removed and not dry_run:
                (folder/'storage_status.json').write_text(json.dumps({'storage_status':'zip_only',
                    'archive':str(archive.relative_to(work)),'compacted_files':removed},ensure_ascii=False,indent=2)+'\n')
    return {'removed_bytes':sum(i['bytes'] for i in items),'removed_files':len(items),
            'items':items,'modified_files_preserved':changed,'dry_run':dry_run}


def hide_technical_history(work):
    """Finder에서는 기술 이력을 숨기되 기존 경로·내용·접근 방법은 유지한다."""
    if not hasattr(os,'chflags'):return
    for name in ('흐름','머티리얼_내보내기','Blender_정리/실행기록'):
        path=Path(work)/name
        if path.is_dir() and not path.is_symlink():
            os.chflags(path,path.stat().st_flags|0x8000) # macOS UF_HIDDEN


def share_identical_data(work):
    """APFS에서 내용이 같은 파일의 디스크 데이터만 공유. 각 파일의 편집은 독립적."""
    work=Path(work).resolve()
    if sys.platform!='darwin':return {'shared_files':0,'shared_logical_bytes':0,'supported':False}
    groups={};shared=[]
    for p in sorted(work.rglob('*')):
        if not p.is_file() or p.is_symlink() or p.stat().st_size<65536:continue
        observed=digest(p);key=(observed['sha256'],observed['bytes'])
        if key not in groups:groups[key]=p;continue
        try:result=snapshot_copy(groups[key],p,expected=observed,preserve_existing_metadata=True)
        except OSError:continue # 파일 메타데이터 보존이 불가능하면 원래 파일 유지.
        if result['cloned']:shared.append({'path':str(p.relative_to(work)),**observed})
    return {'shared_files':len(shared),'shared_logical_bytes':sum(p['bytes'] for p in shared),
            'supported':True,'note':'APFS COW 데이터 공유; 실제 회수된 물리 바이트의 계측값은 아님','items':shared}

"""Blender 로컬 작업의 입력 보존·실행·결과 확인. API/인증/제작 상태는 변경하지 않는다."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from uuid import uuid4

from pipeline import fingerprint, human_record, timestamp
from storage import snapshot_copy, finder_metadata


ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "blender_tools/worker.py"
SCHEMA = "capstone-blender-job-v1"
TEXTURES = {".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".exr", ".bmp"}
MAX_BYTES = 512 * 1024 * 1024


def execution_code_files():
    paths=list(WORKER.parent.glob('*.py'))
    paths.extend(ROOT/'tools'/name for name in ('blender_prepare.py','material_profile.py','texture_roles.py','storage.py'))
    return {p.relative_to(ROOT).as_posix():fingerprint(p) for p in sorted(paths)}


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    temporary.replace(path)


def find_blender(path=None):
    candidates = [Path(path).expanduser()] if path else [
        Path("/Applications/Blender.app/Contents/MacOS/Blender"),
        Path.home() / "Applications/Blender.app/Contents/MacOS/Blender"]
    if not path and shutil.which("blender"):
        candidates.append(Path(shutil.which("blender")))
    for candidate in candidates:
        if candidate.is_dir() and candidate.suffix == ".app":
            candidate = candidate / "Contents/MacOS/Blender"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
    raise ValueError("Blender 실행 파일을 찾지 못했습니다. 설치 경로를 지정하세요.")


def worker_command(executable, *arguments):
    return [str(find_blender(executable)), "--background", "--factory-startup", "--disable-autoexec",
            "--python-exit-code", "1", "--python", str(WORKER), "--", *map(str, arguments)]


def isolated_environment():
    # 이미지 API 키·구독 인증·사용자 Python 시작 설정을 Blender에 전달하지 않는다.
    allowed = {key: os.environ[key] for key in ("HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT")
               if key in os.environ}
    allowed["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    allowed["PYTHONNOUSERSITE"] = "1"
    return allowed


def select_input(location):
    location = Path(location).expanduser()
    if location.is_symlink():
        raise ValueError("바로가기 대신 실제 모델 폴더 또는 FBX 파일을 선택하세요.")
    location = location.resolve()
    if location.is_dir():
        models = [p for p in location.iterdir() if p.is_file() and p.suffix.lower() == ".fbx"]
        if len(models) != 1:
            raise ValueError("폴더의 FBX를 하나로 정할 수 없습니다. 사용할 FBX 경로를 직접 선택하세요.")
        location = models[0]
    if location.suffix.lower() != ".fbx" or not location.is_file() or location.is_symlink():
        raise ValueError("실제 FBX 파일 또는 FBX가 한 개 있는 폴더를 선택하세요.")
    if not 0 < location.stat().st_size <= MAX_BYTES:
        raise ValueError("FBX 크기를 확인하세요. 512MB는 처리 제한이며 품질 기준이 아닙니다.")
    return location


def input_inventory(location):
    model = select_input(location)
    base = model.parent
    files = [model]
    for path in sorted(base.rglob("*")):
        if path.suffix.lower() not in TEXTURES or not path.is_file():
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(base):
            raise ValueError("선택 폴더 밖을 가리키는 텍스처가 있습니다. 실제 파일 사본을 넣어주세요.")
        files.append(path)
    if len(files) > 256 or sum(p.stat().st_size for p in files) > MAX_BYTES:
        raise ValueError("입력 파일이 처리 제한(256개/총 512MB)을 넘습니다. 필요한 파일만 모아 선택하세요.")
    return model, [{"source": str(p), "relative": p.relative_to(base).as_posix(),
                    **fingerprint(p)} for p in files]


def validate_options(options):
    allowed = {"mode", "target_faces", "interior", "render", "resolution", "interior_width",
               "interior_height", "interior_depth", "branch_count", "axis", "tissue_color", "branch_seed"}
    if set(options) - allowed:
        raise ValueError("알 수 없는 Blender 설정이 있습니다.")
    value = {"mode": "inspect", "target_faces": 20000, "interior": False, "render": True,
             "resolution": 512, "interior_width": 0.40, "interior_height": 0.65,
             "interior_depth": 0.50, "branch_count": 10, "axis": "AUTO",
             "tissue_color":"#d3b395", "branch_seed":23, **options}
    if value["mode"] not in {"inspect", "clean", "remesh", "texture_transfer", "preserve"}:
        raise ValueError("검사/정리/리메시 중 작업을 선택하세요.")
    for name, low, high in (("target_faces", 100, 200000), ("resolution", 128, 2048),
                            ("branch_count", 1, 24), ("branch_seed", 0, 999999)):
        if type(value[name]) is not int or not low <= value[name] <= high:
            raise ValueError(f"{name} 설정이 실행 범위를 벗어났습니다. 품질 판정 기준은 아닙니다.")
    for name in ("interior", "render"):
        if type(value[name]) is not bool:
            raise ValueError("Blender 실행 설정을 확인하세요.")
    for name in ("interior_width", "interior_height", "interior_depth"):
        if type(value[name]) not in (int, float) or not 0.05 <= value[name] <= 0.95:
            raise ValueError("내부 조직 배치 비율은 0.05~0.95 사이로 지정하세요.")
    if value["axis"] not in {"AUTO", "XY", "XZ", "YZ"}:
        raise ValueError("내부 조직 배치 축은 AUTO/XY/XZ/YZ 중 선택하세요.")
    if not isinstance(value['tissue_color'],str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',value['tissue_color']):
        raise ValueError('조직 색은 #d3b395와 같은 6자리 색상 코드로 입력하세요.')
    return value


def prepare_job(location, output_base, *, options, actor, context=None, concept=None):
    options = validate_options(options)
    model, files = input_inventory(location)
    output_base = Path(output_base).resolve()
    if output_base == model.parent or output_base.is_relative_to(model.parent):
        raise ValueError("결과는 원본 모델 폴더 밖에 저장하세요.")
    job = output_base / uuid4().hex
    job.mkdir(parents=True, exist_ok=False)
    manifest = {"schema": SCHEMA, "id": job.name, "created": timestamp(), "status": "preparing",
                "actor": human_record(actor, "선택한 모델의 Blender 사본 처리 확인"),
                "options": options, "automatic_retries": 0, "source_files": files,
                "context": context or {}, "quality_decision": "사람 확인 필요"}
    manifest["code_files"] = execution_code_files()
    write_json(job / "manifest.json", manifest)
    try:
        for item in files:
            source = Path(item["source"])
            target = job / "input" / item["relative"]
            target.parent.mkdir(parents=True, exist_ok=True)
            snapshot_copy(source, target)
            if fingerprint(target) != {k: item[k] for k in ("sha256", "bytes")}:
                raise ValueError("입력 복사 중 파일이 변경됐습니다. 자동 실행하지 않습니다.")
        request = {"schema": SCHEMA, "job": str(job), "input": "input/" + files[0]["relative"],
                   "options": options, "allowed_images": ["input/" + f["relative"] for f in files[1:]]}
        if concept:
            concept = Path(concept).resolve()
            if not concept.is_file() or concept.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
                raise ValueError("컨셉은 실제 PNG/JPG 파일을 선택하세요.")
            target = job / ("concept" + concept.suffix.lower())
            snapshot_copy(concept, target)
            manifest["concept"] = {"source": str(concept), "copy": target.name, **fingerprint(target)}
        write_json(job / "request.json", request)
        manifest["status"] = "ready"
    except BaseException:
        manifest["status"] = "preparation_failed"
        write_json(job / "manifest.json", manifest)
        raise
    write_json(job / "manifest.json", manifest)
    return job


def prepare_texture_job(location, target_bundle, output_base, *, actor, context=None, concept=None, resolution=768):
    """검증된 정리본의 형태/UV/조직을 보존하는 텍스처 전달 요청. 원본에 쓰지 않는다."""
    target_bundle=Path(target_bundle).resolve()
    _,_,target_manifest=checked_result(target_bundle)
    if target_manifest.get('context',{}).get('work') != (context or {}).get('work'):
        raise ValueError('같은 개체의 정리본만 텍스처 전달 대상으로 선택하세요.')
    job=prepare_job(location,output_base,options={'mode':'texture_transfer','render':True,'resolution':resolution},
                    actor=actor,context=context,concept=concept)
    manifest=json.loads((job/'manifest.json').read_text())
    try:
        target_files=['model.blend',*[name for name in target_manifest['outputs'] if name.startswith('textures/')]]
        for name in target_files:
            source=target_bundle/name
            destination=job/'target'/name
            destination.parent.mkdir(parents=True,exist_ok=True)
            snapshot_copy(source,destination)
            expected=fingerprint(source)
            if fingerprint(destination)!=expected:
                raise ValueError('정리본 복사 중 파일이 바뀌었습니다.')
            manifest['source_files'].append({'source':str(source),'relative':'target/'+name,**expected})
        request=json.loads((job/'request.json').read_text())
        request['target_bundle']='target'
        request['target_result']=json.loads((target_bundle/'result.json').read_text())
        request['target_manifest_id']=target_manifest['id']
        write_json(job/'request.json',request)
        manifest['target_manifest_id']=target_manifest['id']
        write_json(job/'manifest.json',manifest)
    except BaseException:
        manifest['status']='preparation_failed'
        write_json(job/'manifest.json',manifest)
        raise
    return job


def verify_sources(manifest):
    return all(Path(item["source"]).is_file() and
               fingerprint(item["source"]) == {k: item[k] for k in ("sha256", "bytes")}
               for item in manifest["source_files"])


def reusable_result(location,work,*,options,concept=None):
    current=Path(work).resolve()/'Blender_정리/현재_결과'
    if not (current/'manifest.json').is_file():return None
    try:model,_,manifest=checked_result(current)
    except ValueError:return None
    if manifest['options']!=validate_options(options):return None
    if manifest.get('code_files')!=execution_code_files():return None
    if (fingerprint(concept) if concept else None)!=(
        {k:manifest['concept'][k] for k in ('sha256','bytes')} if manifest.get('concept') else None):return None
    result=json.loads((current/'result.json').read_text())
    if result.get('errors'):return None
    _,inputs=input_inventory(location)
    def key(item):return (item['relative'],item['sha256'],item['bytes'])
    original=[i for i in manifest['source_files'] if not i['relative'].startswith('target/')]
    if [key(i) for i in inputs]==[key(i) for i in original]:return current
    # 이미 등록한 정리본을 같은 설정으로 다시 실행하는 경우도 결과를 재사용한다.
    if {k:inputs[0][k] for k in ('sha256','bytes')}==fingerprint(model):
        images={name:expected for name,expected in manifest['outputs'].items() if name.startswith('textures/') and Path(name).suffix.lower() in TEXTURES}
        chosen={i['relative']:{k:i[k] for k in ('sha256','bytes')} for i in inputs[1:]}
        extra={name:expected for name,expected in chosen.items() if not name.startswith('textures/')}
        if images=={name:expected for name,expected in chosen.items() if name.startswith('textures/')} and all(
                name.startswith('previews/') and manifest['outputs'].get(name)==expected for name,expected in extra.items()):
            return current
    return None


def finish_job(job):
    job = Path(job).resolve()
    manifest = json.loads((job / "manifest.json").read_text())
    result_file = job / "result.json"
    if not result_file.is_file() or result_file.is_symlink():
        raise ValueError("Blender 결과 보고서가 없습니다. 성공으로 처리하지 않았습니다.")
    result = json.loads(result_file.read_text())
    if result.get("schema") != SCHEMA or result.get("job_id") != job.name:
        raise ValueError("Blender 결과의 작업 식별값이 다릅니다.")
    if result.get("status") not in {"completed", "needs_review"}:
        raise ValueError("Blender가 작업을 완료하지 못했습니다. 원본은 유지했습니다.")
    if not verify_sources(manifest):
        raise ValueError("실행 중 원본 파일이 변경됐습니다. 결과를 확정하지 않았습니다.")
    outputs = {}
    for item in result.get("outputs", []):
        relative = Path(item)
        raw = job / relative
        path = raw.resolve()
        if relative.is_absolute() or not path.is_relative_to(job) or raw.is_symlink() or not path.is_file() or any(
            parent.is_symlink() for parent in raw.parents if parent != job and parent.is_relative_to(job)
        ):
            raise ValueError("결과 묶음 밖의 파일이 지정됐습니다.")
        outputs[relative.as_posix()] = fingerprint(path)
    if not {"model.blend", "model.fbx", "report.md"}.issubset(outputs):
        raise ValueError("Blender/FBX/보고서 중 필요한 결과 파일이 없습니다.")
    manifest.update(status="needs_review", finished=timestamp(), outputs=outputs,
                    original_preserved=True, executed_code=result.get('code_files'), result=fingerprint(result_file))
    write_json(job / "manifest.json", manifest)
    return result


def run_job(job, *, executable=None, timeout=1800, progress=None):
    job = Path(job).resolve()
    manifest = json.loads((job / "manifest.json").read_text())
    if manifest["status"] != "ready":
        raise ValueError("이미 실행했거나 중단된 작업입니다. 자동 재실행하지 않습니다. 새 요청을 만드세요.")
    if not verify_sources(manifest):
        raise ValueError("원본 파일이 변경됐습니다. 입력부터 다시 확인하세요.")
    manifest.update(status="running", started=timestamp())
    write_json(job / "manifest.json", manifest)
    process = None
    started = time.monotonic()
    try:
        with (job / "blender.log").open("xb") as log:
            process = subprocess.Popen(worker_command(executable, "--request", job / "request.json"),
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       env=isolated_environment())
            next_update = started
            while process.poll() is None:
                now = time.monotonic()
                if now - started > timeout:
                    raise TimeoutError("Blender 처리 시간이 초과됐습니다. 자동 재시도하지 않습니다.")
                if progress and now >= next_update:
                    progress(f"Blender 처리 중 ({int(now-started)}초). 결과는 별도 폴더에 저장합니다.")
                    next_update = now + 15
                time.sleep(0.2)
        if process.returncode != 0:
            raise RuntimeError(f"Blender 종료 코드 {process.returncode}. 원본을 유지했습니다. blender.log를 확인하세요.")
        return finish_job(job)
    except BaseException as error:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        manifest["status"] = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
        manifest["failure_type"] = type(error).__name__
        manifest["finished"] = timestamp()
        write_json(job / "manifest.json", manifest)
        raise


def checked_result(job):
    """사람의 명시적 결과 등록 전에 묶음 변조·누락을 확인한다."""
    job=Path(job).resolve()
    manifest=json.loads((job/'manifest.json').read_text())
    if manifest.get('storage_status')=='metadata_only':
        raise ValueError('이전 자동 출력은 용량 최적화로 경량 보관됐습니다. 현재_결과를 사용하거나 보존한 원본으로 새 요청을 만드세요.')
    if manifest.get('schema')!=SCHEMA or manifest.get('status')!='needs_review':
        raise ValueError('완료 후 사람 확인 대기인 Blender 묶음을 선택하세요.')
    files=[]
    for relative,expected in manifest.get('outputs',{}).items():
        if Path(relative).is_absolute() or '..' in Path(relative).parts:
            raise ValueError('결과 묶음 밖의 경로입니다.')
        if finder_metadata(relative):continue
        raw=job/relative
        path=raw.resolve()
        if Path(relative).is_absolute() or not path.is_relative_to(job) or raw.is_symlink() or not path.is_file():
            raise ValueError('묶음 밖 경로 또는 없는 결과 파일입니다.')
        if fingerprint(path)!=expected:
            raise ValueError('Blender 결과 파일이 기록 이후 변경됐습니다. 자동 등록하지 않습니다.')
        files.append(path)
    model=job/'model.fbx'
    if model not in files:
        raise ValueError('등록할 FBX가 없습니다.')
    return model,[p for p in files if p!=model],manifest

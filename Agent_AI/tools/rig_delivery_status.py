"""독립 전달 기록과 현재 입력을 대조하는 읽기 전용 완료 확인."""
import hashlib
import json
from pathlib import Path
import zipfile

from confirmed_assets import digest, inventory, safe_file, validate_bindings, validate_looks
from region_materials import checked_regions
from rigging import checked, technical_ready
from rig_delivery import delivery_fingerprint
from anatomical_delivery import delivery_art


def current_rig_zip(creature, job):
    job=Path(job).resolve();data=creature.checked();req,result=checked(job)
    if req['creature']!=data['id'] or req['source_files']!=data['files']:
        raise ValueError('현재 확정 생물과 다른 리깅 후보입니다.')
    if not technical_ready(result):raise ValueError('기술 검사 보완이 남아 있습니다.')
    review=json.loads(safe_file(job,'review.json').read_text())
    if not review.get('actor') or review.get('execution_sha256')!=digest(job/'execution.json'):
        raise ValueError('현재 후보를 직접 확인·채택하세요.')
    validate_bindings(data,data['bindings'])
    if data['looks']:validate_looks(data['looks'])
    regions=checked_regions(creature)
    art,previews=delivery_art(creature,data,job)
    fingerprint=delivery_fingerprint(data,job,regions,previews,art)
    index=creature.folder/'리깅_전달기록.json'
    records=json.loads(index.read_text()) if index.exists() else {}
    record=records.get(fingerprint)
    if record is None:return None
    from confirmed_storage import verified_zip
    return verified_zip(creature,record)

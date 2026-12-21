"""확인된 PNG 전송 데이터를 검사한다. JPEG 입력 준비는 reference_prepare가 담당한다."""

import base64
import hashlib
from pathlib import Path
import struct
import zlib


MAX_REFERENCES = 3
MAX_REFERENCE_BYTES = 4 * 1024 * 1024


def inspect_reference(path):
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() != ".png" or path.name.lower().startswith("ref_image_"):
        raise ValueError("참고 이미지는 PNG만 지원합니다. JPG/JPEG는 실제 PNG로 변환한 별도 사본을 선택하세요. 삭제된 ref_image 자료는 사용하지 않습니다.")
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_REFERENCE_BYTES:
        raise ValueError("참고 PNG는 실제 파일이며 장당 4MB 이하여야 합니다. 원본을 자동 수정하지 않습니다.")
    raw = path.read_bytes()
    width, height = validate_reference(raw)
    return {"path": path, "raw": raw, "width": width, "height": height,
            "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def validate_reference(raw):
    if raw.startswith(b'\xff\xd8\xff'):
        raise ValueError('파일 내용이 JPEG 형식입니다. 이름의 확장자만 .png로 바꿔도 PNG가 되지 않습니다. 실제 PNG로 변환한 별도 사본을 선택하세요.')
    if len(raw) > MAX_REFERENCE_BYTES or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("참고 이미지가 지원하는 PNG 형식이 아닙니다.")
    position, dimensions, data_seen = 8, None, False
    while position + 12 <= len(raw):
        size = struct.unpack(">I", raw[position:position + 4])[0]
        kind = raw[position + 4:position + 8]
        end = position + 12 + size
        if end > len(raw):
            break
        data = raw[position + 8:end - 4]
        if zlib.crc32(kind + data) & 0xffffffff != struct.unpack(">I", raw[end - 4:end])[0]:
            break
        if dimensions is None:
            if kind != b"IHDR" or size != 13:
                break
            width, height = struct.unpack(">II", data[:8])
            if not (1 <= width <= 4096 and 1 <= height <= 4096 and width * height <= 4 * 1024 * 1024):
                raise ValueError("첫 시험의 참고 PNG는 4096px 이내·총 4메가픽셀 이하여야 합니다. 원본을 자동 축소하지 않습니다.")
            dimensions = width, height
        elif kind == b"IHDR" or kind == b"acTL":
            break
        if kind == b"IDAT":
            data_seen = data_seen or bool(data)
        if kind == b"IEND":
            if size == 0 and dimensions is not None and data_seen and end == len(raw):
                return dimensions
            break
        position = end
    raise ValueError("참고 PNG의 구조를 확인할 수 없습니다. 파일을 보내지 않았습니다.")


def data_url(path, artifact):
    image = inspect_reference(path)
    if image["sha256"] != artifact["sha256"] or image["bytes"] != artifact["bytes"]:
        raise ValueError("선택 이후 참고 파일이 바뀌었습니다. 프로그램 안에서 다시 선택·확인하세요.")
    return "data:image/png;base64," + base64.b64encode(image["raw"]).decode("ascii")

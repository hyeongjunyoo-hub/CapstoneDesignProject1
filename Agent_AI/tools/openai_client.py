"""승인된 모델만 호출하는 OpenAI 연결부. 표준 라이브러리, 자동 재시도 0회."""

import base64
import binascii
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import struct
import ssl
import urllib.error
import urllib.request
import zlib
from uuid import uuid4

from pipeline import SafeToolError
from trial import APPROVAL, money


CHAT_OUTPUT_TOKENS = 2400
CHAT_INPUT_BYTES = 30000
IMAGE_PROMPT_BYTES = 8192
MAX_RESPONSE_BYTES = 40 * 1024 * 1024
MAX_ERROR_BYTES = 16384

ERROR_TYPES = {"invalid_request_error", "authentication_error", "permission_error", "rate_limit_error",
               "server_error", "insufficient_quota", "image_generation_user_error"}
ERROR_CODES = {"invalid_request_error", "invalid_value", "invalid_parameter", "unknown_parameter",
               "unsupported_parameter", "unsupported_value", "missing_required_parameter",
               "invalid_image", "invalid_image_format", "invalid_base64_image", "image_parse_error",
               "image_too_large", "image_file_too_large", "unsupported_image", "invalid_image_url",
               "invalid_api_key", "model_not_found", "insufficient_quota", "rate_limit_exceeded",
               "billing_hard_limit_reached", "content_policy_violation", "moderation_blocked",
               "organization_verification_required"}
ERROR_REASONS = {"multipart_required", "transparent_background_unsupported", "image_field_required",
                 "image_decode_failed", "unrecognized_response"}
PARAM_PATTERN = re.compile(r"(?:background|model|image|images|output_format|quality|size|n|prompt|input_fidelity|mask|response_format)"
                           r"(?:(?:\[\d{1,2}\]|\.\d{1,2})?(?:\.(?:image_url|file_id))?)?")


def safe_request_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,96}", value) else None


def safe_error_details(value):
    """알려진 진단 식별자만 남긴다. 서버 원문·키·요청 내용은 반환하지 않는다."""
    if not isinstance(value, dict):
        return {}
    details = {}
    for name, allowed in (("type", ERROR_TYPES), ("code", ERROR_CODES), ("reason", ERROR_REASONS)):
        if isinstance(value.get(name), str) and value[name] in allowed:
            details[name] = value[name]
    param = value.get("param")
    if isinstance(param, str) and PARAM_PATTERN.fullmatch(param):
        details["param"] = param
    return details


def read_error_details(error):
    try:
        raw = error.read(MAX_ERROR_BYTES + 1)
        if len(raw) > MAX_ERROR_BYTES:
            return {}
        body = json.loads(raw)
        entry = body.get("error") if isinstance(body, dict) else None
        if not isinstance(entry, dict):
            return {}
        details = safe_error_details(entry)
        message = entry.get("message", "")
        message = message.lower() if isinstance(message, str) else ""
        # 응답 문장은 보관하지 않고 알려진 경우에만 고정 식별자로 분류한다.
        if "multipart" in message:
            details["reason"] = "multipart_required"
        elif "transparent" in message and ("not support" in message or "unsupported" in message):
            details["reason"] = "transparent_background_unsupported"
        elif "image" in message and ("missing required" in message or "image is required" in message):
            details["reason"] = "image_field_required"
        elif "image" in message and ("decode" in message or "parse" in message):
            details["reason"] = "image_decode_failed"
        return details
    except (OSError, ValueError, TypeError, AttributeError, UnicodeError):
        return {}
    finally:
        error.close()


class APIError(SafeToolError):
    def __init__(self, code, message, *, details=None, request_id=None):
        super().__init__(message)
        self.code = code
        self.details = safe_error_details(details)
        self.request_id = safe_request_id(request_id)


def reject_secret(text, credentials):
    values = credentials.secret_values() if hasattr(credentials, "secret_values") else (
        [credentials.api_key()] if credentials.registered else [])
    if any(value in text for value in values) or re.search(r"\bsk-[A-Za-z0-9_-]{12,}|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", text):
        raise ValueError("입력 내용에 API 키로 보이는 문자열이 있습니다. 저장·전송하지 않습니다. API 설정의 숨김 입력을 사용하세요.")


def safe_usage(value):
    if not isinstance(value, dict):
        return None
    result = {}
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        if type(value.get(name)) is int and value[name] >= 0:
            result[name] = value[name]
    for name in ("input_tokens_details", "output_tokens_details"):
        if isinstance(value.get(name), dict):
            result[name] = {key: count for key, count in value[name].items()
                            if key in {"text_tokens", "image_tokens", "cached_tokens", "cache_write_tokens", "reasoning_tokens"}
                            and type(count) is int and count >= 0}
    return result or None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, newurl):
        raise APIError("redirect", "API가 다른 주소로 이동을 요청했습니다. 인증 정보 보호를 위해 중단했습니다.")


def image_edit_upload(payload):
    """선택 PNG 바이트를 공식 multipart 파일 필드로 보낸다. 이미지 수정은 하지 않는다."""
    if not isinstance(payload.get("images"), list) or not 1 <= len(payload["images"]) <= 3:
        raise ValueError("편집 요청에 선택한 PNG가 필요합니다.")
    boundary = "CreatureAgent" + uuid4().hex
    parts = []
    for name, value in payload.items():
        if name == "images":
            continue
        if name not in {"model", "prompt", "n", "quality", "size", "output_format", "background"}:
            raise ValueError("지원하지 않는 이미지 편집 입력입니다.")
        if not isinstance(value, (str, int)):
            raise ValueError("이미지 편집 설정 형식을 확인하세요.")
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n' +
                      str(value) + "\r\n").encode("utf-8"))
    from references import validate_reference
    for index, item in enumerate(payload["images"], 1):
        url = item.get("image_url", "") if isinstance(item, dict) else ""
        if not isinstance(url, str) or not url.startswith("data:image/png;base64,"):
            raise ValueError("선택된 PNG 원본만 파일 업로드할 수 있습니다.")
        try:
            raw = base64.b64decode(url.split(",", 1)[1], validate=True)
        except binascii.Error:
            raise ValueError("PNG 전송 입력을 해석하지 못했습니다.") from None
        validate_reference(raw)
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="image[]"; '
                      f'filename="reference_{index}.png"\r\nContent-Type: image/png\r\n\r\n').encode("ascii"))
        parts.extend((raw, b"\r\n"))
    parts.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def http_post(endpoint, payload, key, timeout):
    if endpoint == "images/edits":
        data, content_type = image_edit_upload(payload)
    else:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"
    request = urllib.request.Request("https://api.openai.com/v1/" + endpoint,
        data=data, method="POST",
        headers={"Authorization": "Bearer " + key, "Content-Type": content_type})
    try:
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            context = ssl.create_default_context()
        with urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context)).open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise APIError("response_size", "API 응답이 보관 한도를 넘었습니다. 자동 재요청하지 않습니다.")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError
            request_id = response.headers.get("x-request-id", "")
            return result, request_id
    except urllib.error.HTTPError as error:
        details = read_error_details(error)
        request_id = safe_request_id(error.headers.get("x-request-id", "")) if error.headers else None
        messages = {
            400: "요청 형식 또는 모델 설정을 확인해야 합니다.",
            401: "API 키 인증에 실패했습니다. 키를 다시 발급하거나 API 설정에서 교체하세요.",
            403: "이 키의 프로젝트에서 모델 사용 권한·조직 인증 여부를 확인하세요.",
            404: "선택한 모델에 접근할 수 없습니다. 프로젝트의 모델 접근 권한을 확인하세요.",
            429: "API 잔액·결제 설정 또는 사용 속도 한도를 확인하세요. ChatGPT 구독과 API 요금은 별도입니다.",
        }
        message = f"OpenAI 응답 {error.code}: " + messages.get(error.code, "서비스 응답 오류입니다. 완료·과금 상태를 확인하세요.")
        if details:
            message += " [서버 진단: " + ", ".join(f"{name}={value}" for name, value in details.items()) + "]"
        if details.get("reason") == "transparent_background_unsupported":
            message += " 투명 배경이 거절됐습니다. 배경·모델을 자동 변경하거나 재호출하지 않았습니다."
        raise APIError(f"http_{error.code}", message, details=details, request_id=request_id) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise APIError("network", "API 응답을 확인하지 못했습니다. 인터넷·인증서와 OpenAI 사용 내역을 확인하세요. 자동 재시도하지 않았습니다.") from None
    except (ValueError, UnicodeError):
        raise APIError("invalid_json", "API 응답을 해석하지 못했습니다. 자동 재요청하지 않습니다.") from None


def http_get_image_model(model, key, timeout=25):
    """승인 이미지 모델 정보만 조회한다. 생성 지시문·이미지는 보내지 않는다."""
    if model != APPROVAL["image_model"]:
        raise ValueError("승인된 이미지 모델의 연결 확인만 지원합니다.")
    request = urllib.request.Request("https://api.openai.com/v1/models/" + model, method="GET",
                                     headers={"Authorization": "Bearer " + key})
    try:
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            context = ssl.create_default_context()
        with urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context)).open(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError
            return json.loads(raw)
    except urllib.error.HTTPError as error:
        messages = {401: "현재 이미지 API 키 인증이 거부됐습니다. API 설정 5번에서 올바른 키로 교체하세요.",
                    403: "이 키로 모델 정보를 읽을 권한이 없습니다. API 키의 Models 읽기 권한과 프로젝트 접근을 확인하세요. 이미지 생성 권한을 확인한 결과는 아닙니다.",
                    404: "승인된 이미지 모델 정보를 읽지 못했습니다. 프로젝트 접근을 확인하세요. 모델을 자동 변경하지 않습니다."}
        raise APIError("model_check_http_" + str(error.code), messages.get(error.code, "이미지 모델 연결 확인에 실패했습니다.") +
                       " 이미지 생성 요청은 보내지 않았습니다.") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, UnicodeError):
        raise APIError("model_check_failed", "이미지 모델 연결을 확인하지 못했습니다. 생성 요청·자동 재시도는 하지 않았습니다.") from None


class OpenAIClient:
    def __init__(self, credentials, budget, transport=None):
        self.credentials = credentials
        self.budget = budget
        self.mode = budget.mode
        if transport is not None and self.mode != "demo":
            raise ValueError("실제 모드에 모의 통신을 연결할 수 없습니다.")
        if transport is None and self.mode == "demo":
            raise ValueError("모의 모드에는 외부 통신 대신 시험 도구가 필요합니다.")
        self.transport = http_post if transport is None else transport

    def check_image_access(self):
        key = self.credentials.api_key()
        try:
            if self.mode == "demo":
                result, _ = self.transport("models/" + APPROVAL["image_model"], {}, key, 25)
            else:
                result = http_get_image_model(APPROVAL["image_model"], key)
            if not isinstance(result, dict) or result.get("object") != "model" or result.get("id") != APPROVAL["image_model"]:
                raise APIError("model_check_response", "승인 이미지 모델의 연결 응답을 확인하지 못했습니다. 이미지 생성은 하지 않았습니다.")
        except Exception as error:
            self.credentials.verified = False
            if isinstance(error, APIError):
                raise
            raise APIError("model_check_failed", "이미지 모델 연결 확인에 실패했습니다. 이미지 생성·자동 재시도는 하지 않았습니다.") from None
        self.credentials.verified = True
        return {"model": APPROVAL["image_model"], "model_read_access": "confirmed", "generation": "not_requested"}

    def prepare(self, kind, payload, *, reference_scope=None):
        self.credentials.api_key()
        body = json.dumps(payload, ensure_ascii=False)
        reject_secret(body, self.credentials)
        if kind == "chat":
            if (set(payload) != {"model", "instructions", "input", "store", "max_output_tokens", "reasoning", "service_tier", "text"}
                or payload.get("store") is not False or payload.get("service_tier") != "default"
                or payload.get("reasoning") != {"effort": "low"} or not isinstance(payload.get("instructions"), str)
                or not isinstance(payload.get("input"), list) or not payload["input"]
                or any(not isinstance(item, dict) or set(item) != {"role", "content"}
                       or item["role"] not in {"user", "assistant"} or not isinstance(item["content"], str)
                       for item in payload["input"])):
                raise ValueError("첫 시험은 텍스트 대화만 허용합니다. 도구·파일·이미지 입력은 전송하지 않습니다.")
            if payload.get("model") != APPROVAL["chat_model"] or payload.get("max_output_tokens") != CHAT_OUTPUT_TOKENS:
                raise ValueError("승인된 대화 모델·출력 한도와 다릅니다.")
            size = len(body.encode("utf-8"))
            if size > CHAT_INPUT_BYTES:
                raise ValueError("대화 입력·이전 기록이 첫 시험의 길이 한도를 넘습니다. 전송하지 않았습니다.")
            # UTF-8 바이트를 토큰 수보다 넉넉한 출발값으로 사용한다. 캐시 쓰기 가격까지 여유를 둔다.
            estimate = (Decimal(size + 2048) * Decimal("2.5") + CHAT_OUTPUT_TOKENS * Decimal("10")) / 1000000
        elif kind == "image":
            expected = {"model", "prompt", "n", "quality", "size", "output_format"}
            if "background" in payload:
                expected.add("background")
                if payload["background"] not in {"transparent", "opaque"}:
                    raise ValueError("지원하는 이미지 배경 설정을 확인하세요.")
            if reference_scope is not None:
                expected.add("images")
                if (not isinstance(reference_scope, dict) or reference_scope.get("kind") != "saved_prompt_and_selected_references"
                        or not 1 <= len(reference_scope.get("references", [])) <= 3
                        or len(payload.get("images", [])) != len(reference_scope["references"])):
                    raise ValueError("참고 파일 전송 확인이 필요합니다.")
                from references import validate_reference
                for item, selected in zip(payload["images"], reference_scope["references"]):
                    if (not isinstance(item, dict) or set(item) != {"image_url"}
                            or not isinstance(item["image_url"], str) or not item["image_url"].startswith("data:image/png;base64,")):
                        raise ValueError("선택한 PNG 원본만 보낼 수 있습니다.")
                    try:
                        raw = base64.b64decode(item["image_url"].split(",", 1)[1], validate=True)
                        validate_reference(raw)
                    except (ValueError, binascii.Error):
                        raise ValueError("참고 이미지의 PNG 입력을 확인하세요.") from None
                    if (hashlib.sha256(raw).hexdigest() != selected["artifact"]["sha256"]
                            or len(raw) != selected["artifact"]["bytes"]):
                        raise ValueError("전송 입력이 선택한 참고 파일과 다릅니다.")
                consent = reference_scope.get("consent", {})
                if (consent.get("recipient") != "OpenAI" or "image_api_edit" not in consent.get("uses", [])
                        or consent.get("file_hashes") != [r["artifact"]["sha256"] for r in reference_scope["references"]]):
                    raise ValueError("선택한 파일의 외부 전송 동의가 필요합니다.")
            if set(payload) != expected or not isinstance(payload.get("prompt"), str):
                raise ValueError("첫 이미지 시험은 지시문 텍스트만 허용합니다.")
            if any(payload.get(key) != value for key, value in {
                "model": APPROVAL["image_model"], "quality": "high", "size": "1024x1024", "n": 1,
                "output_format": "png"}.items()):
                raise ValueError("승인된 이미지 모델·설정과 다릅니다.")
            size = len(payload["prompt"].encode("utf-8"))
            if not size or size > IMAGE_PROMPT_BYTES:
                raise ValueError("이미지 지시문은 첫 시험에서 UTF-8 기준 8192바이트 이내로 입력하세요.")
            estimate = Decimal("0.211") + Decimal(size + 512) * Decimal("2.5") / 1000000
            if reference_scope is not None:
                # 초기 측정 전의 예약 여유분이며 실제 가격 계산·청구 상한을 뜻하지 않는다.
                estimate = max(estimate, Decimal("0.50"))
        else:
            raise ValueError("승인되지 않은 API 요청입니다.")
        estimate = money(estimate)
        self.budget.check(kind, estimate)
        return body, estimate

    def request(self, kind, payload, job, *, reference_scope=None):
        body, estimate = self.prepare(kind, payload, reference_scope=reference_scope)
        identifier = self.budget.reserve(kind, estimate, job, hashlib.sha256(body.encode("utf-8")).hexdigest(),
                                         input_scope=reference_scope)
        try:
            endpoint = "responses" if kind == "chat" else ("images/edits" if reference_scope is not None else "images/generations")
            result, request_id = self.transport(endpoint, payload, self.credentials.api_key(), 300 if kind == "image" else 120)
            if not isinstance(result, dict):
                raise APIError("invalid_response", "API 응답 형식을 확인할 수 없습니다.")
        except Exception as error:
            code = error.code if isinstance(error, APIError) else "transport_error"
            details = safe_error_details(error.details) if isinstance(error, APIError) else {}
            request_id = error.request_id if isinstance(error, APIError) else None
            self.budget.finish(identifier, status="needs_review", error_code=code,
                               error_details=details, request_id=request_id)
            if isinstance(error, APIError):
                raise
            raise APIError(code, "API 실행을 완료하지 못했습니다. 실제 사용 내역을 확인하세요. 자동 재시도하지 않았습니다.") from None
        self.credentials.verified = True
        request_id = safe_request_id(request_id)
        self.budget.finish(identifier, status="received", usage=safe_usage(result.get("usage")), request_id=request_id)
        return result, identifier


def validate_png(raw):
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("API 결과가 요청한 PNG 형식이 아닙니다.")
    position, data_seen, header_seen = 8, False, False
    while position + 12 <= len(raw):
        size = struct.unpack(">I", raw[position:position + 4])[0]
        chunk_type = raw[position + 4:position + 8]
        end = position + 12 + size
        if end > len(raw):
            break
        chunk = raw[position + 8:position + 8 + size]
        crc = struct.unpack(">I", raw[end - 4:end])[0]
        if zlib.crc32(chunk_type + chunk) & 0xffffffff != crc:
            break
        if not header_seen:
            if chunk_type != b"IHDR" or len(chunk) != 13 or struct.unpack(">II", chunk[:8]) != (1024, 1024):
                break
            header_seen = True
        if chunk_type == b"IDAT":
            data_seen = data_seen or bool(chunk)
        if chunk_type == b"IEND":
            if size == 0 and header_seen and data_seen and end == len(raw):
                return
            break
        position = end
    raise ValueError("PNG 결과의 크기·구조를 확인할 수 없습니다. 자동 재생성하지 않습니다.")


class OpenAIImageTool:
    def __init__(self, client, flow=None):
        self.client = client
        self.mode = client.mode
        self.tool_id = "openai:gpt-image-2:high:1024x1024"
        state = flow.status() if flow is not None else {}
        self.input_scope = flow.reference_scope(state) if flow is not None else "saved_prompt_only"
        self.reference_files = [(flow.checked(item["artifact"]), item) for item in state.get("references", [])]
        if self.reference_files:
            self.tool_id += ":references"

    def payload(self, prompt):
        payload = {"model": APPROVAL["image_model"], "prompt": prompt, "n": 1,
                   "quality": "high", "size": "1024x1024", "output_format": "png"}
        if self.reference_files:
            from references import data_url
            roles = "\n".join(f"Reference {i}: {item['purpose']}" for i, (_, item) in enumerate(self.reference_files, 1))
            payload["prompt"] += "\n\nUser-selected reference roles (visual design context):\n" + roles
            payload["images"] = [{"image_url": data_url(path, item["artifact"])} for path, item in self.reference_files]
        return payload

    def scope(self):
        return self.input_scope if self.reference_files else None

    def preflight(self, prompt):
        return self.client.prepare("image", self.payload(prompt), reference_scope=self.scope())

    def generate(self, *, prompt, output_dir):
        result, _ = self.client.request("image", self.payload(prompt), Path(output_dir).parents[1].name,
                                        reference_scope=self.scope())
        try:
            images = result["data"]
            if not isinstance(images, list) or len(images) != 1:
                raise ValueError
            raw = base64.b64decode(images[0]["b64_json"], validate=True)
            validate_png(raw)
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise APIError("invalid_image", "API 결과를 요청한 크기의 PNG로 확인하지 못했습니다. 사용 내역을 기록했고 자동 재생성하지 않았습니다.") from None
        target = Path(output_dir) / "candidate.png"
        with target.open("xb") as stream:
            stream.write(raw)
        return [target]

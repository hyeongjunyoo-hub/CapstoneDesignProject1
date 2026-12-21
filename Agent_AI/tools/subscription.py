"""공식 Sign in with ChatGPT와 구독 대화. 인증값은 실행 중 메모리에만 둔다."""

import base64
from contextlib import contextmanager
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import secrets
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4
import webbrowser

from openai_client import APIError, NoRedirect, reject_secret, safe_usage
from pipeline import timestamp
from trial import APPROVAL, write_json


ISSUER = "https://auth.openai.com"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
JWKS_URL = ISSUER + "/.well-known/jwks.json"
DISCOVERY_URL = ISSUER + "/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
# 첫 버전은 재실행·만료 후 직접 로그인한다. 장기 갱신 토큰 권한은 요청하지 않는다.
SCOPES = "openid profile email resource.invoke chatgpt.tokens.use.direct"
APP_NAME = "0.001% Creature Studio"


def tls_context():
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def opener():
    return urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=tls_context()))


def auth_json(url, form=None):
    if url not in {TOKEN_URL, JWKS_URL, DISCOVERY_URL}:
        raise ValueError("허용된 인증 주소가 아닙니다.")
    request = urllib.request.Request(url,
        data=None if form is None else urllib.parse.urlencode(form).encode("ascii"),
        headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with opener().open(request, timeout=25) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except urllib.error.HTTPError as error:
        raise APIError("login_http", f"구독 로그인 서버 응답 {error.code}. 다시 로그인하세요. API 대화로 전환하지 않습니다.") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise APIError("login_network", "구독 로그인 응답을 확인하지 못했습니다. 인터넷·인증서를 확인하고 다시 로그인하세요.") from None


def validate_identity(token, client_id, nonce, *, fetch=None):
    fetch = auth_json if fetch is None else fetch
    try:
        import jwt
    except ImportError:
        raise APIError("login_dependency", "구독 로그인에 필요한 라이브러리가 없습니다. README의 설치 안내를 확인하세요.") from None
    try:
        discovery = fetch(DISCOVERY_URL)
        if (discovery.get("issuer") != ISSUER or discovery.get("jwks_uri") != JWKS_URL
                or discovery.get("token_endpoint") != TOKEN_URL):
            raise ValueError
        if not isinstance(token, str) or len(token) > 32768:
            raise ValueError
        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg")
        if algorithm not in {"RS256", "ES256"} or not isinstance(header.get("kid"), str):
            raise ValueError
        matches = [key for key in fetch(JWKS_URL).get("keys", [])
                   if key.get("kid") == header["kid"] and key.get("use", "sig") == "sig"
                   and key.get("alg", algorithm) == algorithm]
        if len(matches) != 1:
            raise ValueError
        key = jwt.PyJWK.from_dict(matches[0]).key
        claims = jwt.decode(token, key, algorithms=[algorithm], audience=client_id, issuer=ISSUER,
            leeway=5, options={"require": ["sub", "exp", "iat", "iss", "aud", "nonce"]})
        if (not isinstance(claims["sub"], str) or not claims["sub"]
                or not isinstance(claims["nonce"], str) or not secrets.compare_digest(claims["nonce"], nonce)):
            raise ValueError
        if claims.get("azp", client_id) != client_id or (isinstance(claims["aud"], list)
                and len(claims["aud"]) > 1 and claims.get("azp") != client_id):
            raise ValueError
        return claims["sub"]
    except Exception:
        raise APIError("login_identity", "로그인 서명·계정·유효기간을 확인하지 못했습니다. 인증값을 사용하지 않았습니다.") from None


class SubscriptionCredentials:
    def __init__(self):
        self.clear()

    def __repr__(self):
        return f"SubscriptionCredentials(registered={self.registered})"

    def clear(self):
        self._access = None
        self._id_token = None
        self.expires_at = 0
        self.client_id = None
        self.subject = None

    @property
    def registered(self):
        return self._access is not None and time.time() < self.expires_at - 10

    def secret_values(self):
        return [value for value in (self._access, self._id_token) if value]

    def api_key(self):
        if not self.registered:
            raise ValueError("구독 로그인이 필요하거나 만료됐습니다. ChatGPT 로그인 메뉴에서 연결하세요.")
        return self._access

    def accept(self, tokens, client_id, nonce, expected_subject=None, *, verify=None):
        verify = validate_identity if verify is None else verify
        if (not isinstance(tokens.get("access_token"), str) or not tokens["access_token"]
                or not tokens["access_token"].isascii()
                or any(c.isspace() for c in tokens["access_token"])
                or tokens.get("token_type", "").lower() != "bearer"
                or type(tokens.get("expires_in")) is not int or not 10 < tokens["expires_in"] <= 86400
                or not isinstance(tokens.get("scope"), str)
                or not {"resource.invoke", "chatgpt.tokens.use.direct"}.issubset(tokens["scope"].split())):
            raise APIError("login_permission", "ChatGPT 구독 사용 권한이 승인되지 않았습니다. 로그인 동의와 계정의 지원 여부를 확인하세요.")
        subject = verify(tokens.get("id_token"), client_id, nonce)
        if expected_subject is not None and subject != expected_subject:
            raise APIError("login_account", "선택한 등록과 다른 계정입니다. 기존 연결을 유지합니다. 다른 계정은 새 등록으로 추가하세요.")
        self._access, self._id_token = tokens["access_token"], tokens["id_token"]
        self.expires_at = time.time() + tokens["expires_in"]
        self.client_id, self.subject = client_id, subject


class ChatGPTLogin:
    def __init__(self, root, credentials=None):
        self.path = Path(root) / "설정/chatgpt_registration.json"
        self.credentials = credentials if credentials is not None else SubscriptionCredentials()

    def metadata(self):
        if not self.path.exists():
            return {"version": 1, "host_id": "urn:uuid:" + str(uuid4()), "profiles": []}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if (value["version"] != 1 or not re.fullmatch(r"urn:uuid:[0-9a-f-]{36}", value["host_id"])
                    or not isinstance(value["profiles"], list)
                    or any(not re.fullmatch(r"[A-Za-z0-9_-]{4,160}", p["client_id"])
                           or p["client_id"] == "dynamic_agent_client" for p in value["profiles"])):
                raise ValueError
            return value
        except (OSError, ValueError, KeyError, TypeError):
            raise ValueError("ChatGPT 등록 기록을 확인하세요. 자동으로 새 등록을 만들지 않습니다.") from None

    def save(self, metadata):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, metadata)

    def sign_in(self, read=input, write=print, *, browser=webbrowser.open, auto_select_single=False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("다른 Agent 창에서 구독 로그인이 진행 중입니다. 그 창에서 완료하거나 취소한 뒤 진행하세요.") from None
            return self._sign_in(read, write, browser=browser, auto_select_single=auto_select_single)

    def _sign_in(self, read, write, *, browser, auto_select_single=False):
        # 암호 검증이 가능한지 브라우저를 열기 전에 확인한다.
        try:
            import jwt
            import cryptography
        except ImportError:
            raise APIError("login_dependency", "구독 로그인 라이브러리를 설치한 실행 환경으로 시작하세요. README를 확인하세요.") from None
        metadata = self.metadata()
        self.save(metadata)  # 호스트 ID는 최초 인가 전부터 고정해 재사용한다.
        profile = None
        if auto_select_single and len(metadata["profiles"]) == 1:
            profile = metadata["profiles"][0]
            write("저장된 ChatGPT 연결 1로 로그인합니다. 계정 변경은 로그인 후 4번 메뉴에서 할 수 있습니다.")
        elif metadata["profiles"]:
            for index, item in enumerate(metadata["profiles"], 1):
                write(f"{index}. 이 기기에서 등록한 ChatGPT 연결 {index}")
            choice = read("기존 연결 번호 / 새 계정·워크스페이스는 '새로' / Enter 취소: ").strip()
            if not choice:
                return False
            if choice != "새로":
                if not choice.isdigit() or not 1 <= int(choice) <= len(metadata["profiles"]):
                    raise ValueError("표시된 연결 번호를 선택하세요.")
                profile = metadata["profiles"][int(choice) - 1]
        state, nonce, verifier = (secrets.token_urlsafe(40) for _ in range(3))
        received = {}

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != "/auth/callback":
                    self.send_error(404)
                    return
                try:
                    expected_host = f"127.0.0.1:{self.server.server_port}"
                    if self.headers.get("Host") != expected_host or len(self.path) > 16384:
                        raise ValueError
                    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
                    if any(len(values) != 1 for values in query.values()):
                        raise ValueError
                    if not secrets.compare_digest(query.get("state", [""])[0], state):
                        raise ValueError
                    if query.get("error") or not query.get("code", [""])[0]:
                        received["error"] = "cancelled"
                    else:
                        received.update(code=query["code"][0], client_id=query.get("client_id", [None])[0])
                    message = "응답을 받았습니다. Agent 터미널로 돌아가 로그인 확인 결과를 확인하세요."
                    self.send_response(200)
                except (ValueError, TypeError):
                    received["error"] = "invalid_callback"
                    message = "로그인 응답을 확인하지 못했습니다. Agent로 돌아가세요."
                    self.send_response(400)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(message.encode("utf-8"))

        with HTTPServer(("127.0.0.1", 0), Callback) as server:
            redirect = f"http://127.0.0.1:{server.server_port}/auth/callback"
            params = {"client_id": profile["client_id"] if profile else "dynamic_agent_client",
                "ext_agent_host_id": metadata["host_id"], "response_type": "code", "redirect_uri": redirect,
                "scope": SCOPES, "resource": RESOURCE, "state": state, "nonce": nonce,
                "code_challenge_method": "S256", "code_challenge": base64.urlsafe_b64encode(
                    hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")}
            if profile is None:
                params["agent_name_hint"] = APP_NAME
            write("공식 ChatGPT 로그인 창을 엽니다. 계정과 구독 사용 동의를 확인하세요. 취소는 Ctrl+C입니다.")
            if not browser(ISSUER + "/api/accounts/authorize?" + urllib.parse.urlencode(params)):
                raise APIError("login_browser", "기본 브라우저를 열지 못했습니다. 브라우저 설정을 확인한 뒤 로그인 메뉴를 다시 선택하세요.")
            server.timeout = 1
            deadline = time.monotonic() + 300
            while not received and time.monotonic() < deadline:
                server.handle_request()
        if not received or received.get("error"):
            raise APIError("login_callback", "로그인이 취소됐거나 응답을 확인하지 못했습니다. 기존 연결은 유지합니다.")
        client_id = received.get("client_id") or (profile["client_id"] if profile else None)
        if (not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,160}", client_id)
                or client_id == "dynamic_agent_client" or (profile and client_id != profile["client_id"])):
            raise APIError("login_client", "발급된 앱 등록을 확인하지 못했습니다. 로그인 응답을 사용하지 않습니다.")
        if profile is None:
            profile = {"client_id": client_id, "subject": None}
            metadata["profiles"].append(profile)
            self.save(metadata)  # 코드가 만료돼도 발급된 클라이언트 ID로 재로그인한다.
        tokens = auth_json(TOKEN_URL, {"grant_type": "authorization_code", "client_id": client_id,
            "code": received["code"], "code_verifier": verifier, "redirect_uri": redirect, "resource": RESOURCE})
        self.credentials.accept(tokens, client_id, nonce, profile.get("subject"))
        profile["subject"] = self.credentials.subject
        self.save(metadata)  # 인증 토큰·코드·이메일은 이 파일에 넣지 않는다.
        write("ChatGPT 구독 사용 권한과 로그인 서명을 확인했습니다. 모델 사용 가능 여부는 첫 대화 응답으로 확인합니다.")
        return True


def stream_response(payload, token):
    request = urllib.request.Request(RESOURCE + "/responses", method="POST",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json", "Accept": "text/event-stream"})
    try:
        with opener().open(request, timeout=180) as response:
            total, event_data, done_messages, done_texts = 0, [], {}, {}
            for line in response:
                total += len(line)
                if total > 10 * 1024 * 1024:
                    raise APIError("subscription_size", "구독 응답이 수신 한도를 넘었습니다. 자동 재시도하지 않습니다.")
                line = line.decode("utf-8").rstrip("\r\n")
                if line.startswith("data:"):
                    event_data.append(line[5:].lstrip())
                elif not line and event_data:
                    raw = "\n".join(event_data)
                    event_data = []
                    if raw == "[DONE]":
                        break
                    event = json.loads(raw)
                    if not isinstance(event, dict):
                        raise ValueError
                    if event.get("type") in {"error", "response.failed", "response.incomplete"}:
                        raise APIError("subscription_failed", "구독 대화를 완료하지 못했습니다. 계정의 사용 한도·모델 접근·구독 연결을 확인하세요. API 대화로 전환하지 않습니다.")
                    index = event.get("output_index")
                    if type(index) is int and index >= 0:
                        item = event.get("item")
                        if (event.get("type") == "response.output_item.done" and isinstance(item, dict)
                                and item.get("type") == "message" and item.get("status") in {None, "completed"}):
                            done_messages[index] = item
                        content_index = event.get("content_index")
                        if (event.get("type") == "response.output_text.done" and type(content_index) is int
                                and content_index >= 0 and isinstance(event.get("text"), str)):
                            done_texts.setdefault(index, {})[content_index] = event["text"]
                    if event.get("type") == "response.completed":
                        result = event.get("response")
                        if not isinstance(result, dict) or result.get("status") != "completed":
                            raise ValueError
                        output = result.get("output", [])
                        if not isinstance(output, list):
                            raise ValueError
                        # 완료 응답이 글을 생략한 경우, 같은 스트림에서 '완료'로 받은 메시지만 사용한다.
                        # delta 글만 받았거나 response.completed가 없으면 정상 답변으로 만들지 않는다.
                        if not any(isinstance(item, dict) and item.get("type") == "message" for item in output):
                            recovered = []
                            for output_index in sorted(set(done_messages) | set(done_texts)):
                                if output_index in done_messages:
                                    recovered.append(done_messages[output_index])
                                else:
                                    parts = done_texts[output_index]
                                    recovered.append({"type": "message", "role": "assistant", "status": "completed",
                                        "content": [{"type": "output_text", "text": parts[part_index]} for part_index in sorted(parts)]})
                            if recovered:
                                result = {**result, "output": [*output, *recovered]}
                        return result
    except urllib.error.HTTPError as error:
        raise APIError("subscription_http", f"구독 대화 서버 응답 {error.code}. 로그인·계정 한도·승인 모델 접근을 확인하세요. API 대화로 전환하지 않습니다.") from None
    except (urllib.error.URLError, OSError, ValueError, UnicodeError):
        raise APIError("subscription_network", "구독 대화 응답을 확인하지 못했습니다. 자동 재시도하지 않았습니다.") from None
    raise APIError("subscription_incomplete", "구독 응답이 완료되기 전에 끝났습니다. 자동 재시도하지 않았습니다.")


class SubscriptionClient:
    subscription = True

    def __init__(self, root, credentials, mode="production", transport=None):
        if mode not in {"production", "demo"} or (transport is not None and mode != "demo"):
            raise ValueError("실사용 구독 대화에 모의 통신을 넣을 수 없습니다.")
        if transport is None and mode == "demo":
            raise ValueError("모의 구독 대화에는 시험 통신이 필요합니다.")
        self.credentials, self.mode = credentials, mode
        self.path = Path(root) / "실행기록/chatgpt_usage_v1.json"
        self.transport = stream_response if transport is None else transport

    @contextmanager
    def edit_record(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.path.exists():
                record = json.loads(self.path.read_text(encoding="utf-8"))
                if record.get("mode") != self.mode or not isinstance(record.get("calls"), list):
                    raise ValueError("구독 사용 기록의 실행 모드·형식이 다릅니다. 자동 초기화하지 않습니다.")
            else:
                record = {"version": 1, "mode": self.mode, "calls": []}
            yield record

    def finish(self, identifier, **changes):
        with self.edit_record() as record:
            call = next(item for item in record["calls"] if item["id"] == identifier)
            call.update(**changes)
            write_json(self.path, record)

    def prepare(self, kind, payload):
        self.credentials.api_key()
        if (kind != "chat" or set(payload) != {"model", "instructions", "input", "store", "stream", "reasoning", "text"}
                or payload.get("model") != APPROVAL["chat_model"] or payload.get("store") is not False
                or payload.get("stream") is not True or not isinstance(payload.get("input"), list)
                or not isinstance(payload.get("instructions"), str)):
            raise ValueError("승인한 구독 대화 설정과 다릅니다. API 대화로 바꾸지 않습니다.")
        body = json.dumps(payload, ensure_ascii=False)
        reject_secret(body, self.credentials)
        text_bytes = len(payload["instructions"].encode("utf-8"))
        for item in payload["input"]:
            if not isinstance(item, dict) or set(item) != {"role", "content"} or item["role"] not in {"user", "assistant"}:
                raise ValueError("구독 대화 입력의 역할·내용을 확인하세요.")
            if isinstance(item["content"], str):
                text_bytes += len(item["content"].encode("utf-8"))
            elif isinstance(item["content"], list):
                for part in item["content"]:
                    if not isinstance(part, dict):
                        raise ValueError("구독 대화 입력 형식을 확인하세요.")
                    if part.get("type") == "input_text" and set(part) == {"type", "text"} and isinstance(part["text"], str):
                        text_bytes += len(part["text"].encode("utf-8"))
                    elif not (part.get("type") == "input_image" and set(part) == {"type", "image_url"}
                              and isinstance(part["image_url"], str) and part["image_url"].startswith("data:image/png;base64,")):
                        raise ValueError("구독 대화에는 텍스트와 선택한 PNG만 보낼 수 있습니다.")
            else:
                raise ValueError("구독 대화 입력 형식을 확인하세요.")
        if text_bytes > 30000:
            raise ValueError("대화 기록이 첫 버전의 텍스트 길이 한도를 넘습니다. 내용을 자동 삭제하거나 추가 호출하지 않습니다.")
        if len(body.encode("utf-8")) > 18 * 1024 * 1024:
            raise ValueError("대화와 선택한 참고 이미지의 전송 크기가 너무 큽니다.")
        return body

    def request(self, kind, payload, job):
        self.prepare(kind, payload)
        call = {"id": uuid4().hex, "job": job, "at": timestamp(), "status": "started", "route": "chatgpt_subscription"}
        with self.edit_record() as record:
            record["calls"].append(call)
            write_json(self.path, record)
        try:
            result = self.transport(payload, self.credentials.api_key())
            if not isinstance(result, dict) or result.get("status") != "completed":
                raise APIError("subscription_incomplete", "구독 대화를 완료하지 못했습니다. 자동 재시도하지 않습니다.")
        except BaseException as error:
            self.finish(call["id"], status="interrupted" if isinstance(error, (KeyboardInterrupt, SystemExit)) else "failed",
                        error_code=error.code if isinstance(error, APIError) else "subscription_error")
            if isinstance(error, (APIError, KeyboardInterrupt, SystemExit)):
                raise
            raise APIError("subscription_error", "구독 대화 실행을 완료하지 못했습니다. API로 대체하거나 재시도하지 않았습니다.") from None
        self.finish(call["id"], status="completed", usage=safe_usage(result.get("usage")), finished_at=timestamp())
        return result, call["id"]

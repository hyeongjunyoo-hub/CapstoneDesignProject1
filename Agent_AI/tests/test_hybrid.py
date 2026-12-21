"""구독과 이미지 API의 분리, 파일 전송 확인, 서명 검증을 외부 요청 없이 시험한다."""

from copy import deepcopy
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp, ROOT
from concept import ConceptSession
from credentials import Credentials
from openai_client import APIError, OpenAIClient, OpenAIImageTool
from pipeline import Workflow
from references import inspect_reference
from subscription import (ChatGPTLogin, SubscriptionClient, SubscriptionCredentials, validate_identity,
                          stream_response, ISSUER, TOKEN_URL, JWKS_URL, DISCOVERY_URL)
from trial import TrialBudget
from workspace import initialize
from test_openai import FakeTransport, png_fixture


def tokens():
    return {"access_token": "FAKE_SUBSCRIPTION_ACCESS_SECRET", "id_token": "FAKE_ID_TOKEN_SECRET",
            "refresh_token": "FAKE_REFRESH_SECRET", "token_type": "Bearer", "expires_in": 3600,
            "scope": "openid resource.invoke chatgpt.tokens.use.direct"}


def signed_in():
    credentials = SubscriptionCredentials()
    credentials.accept(tokens(), "oaiapp_demo", "nonce", verify=lambda *args: "sub_demo")
    return credentials


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "양식").mkdir()
        shutil.copy2(ROOT / "양식/생물_작업기록.md", self.root / "양식/생물_작업기록.md")
        initialize("test_001", root=self.root)
        self.flow = Workflow(self.root / "작업/test_001", mode="demo")
        self.flow.draft("모의 컨셉: 넓은 지느러미와 부드러운 몸, 내부 색과 무늬")
        self.source = self.root / "reference.png"
        self.source.write_bytes(png_fixture())
        self.api_credentials = Credentials({"OPENAI_API_KEY": "sk-fake-private-key-123456"})
        self.budget = TrialBudget(self.root, mode="demo")
        self.transport = FakeTransport()
        self.api = OpenAIClient(self.api_credentials, self.budget, transport=self.transport)
        self.credentials = signed_in()
        self.sub_calls = []

        def subscription_transport(payload, token):
            self.sub_calls.append((deepcopy(payload), token))
            return {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text",
                    "text": json.dumps(self.transport.answer, ensure_ascii=False)}]}],
                    "usage": {"input_tokens": 120, "output_tokens": 50, "secret": token}}

        self.sub = SubscriptionClient(self.root, self.credentials, mode="demo", transport=subscription_transport)

    def tearDown(self):
        self.temp.cleanup()

    def select(self):
        self.flow.set_references([(self.source, "형태와 발광 무늬만 참고. 배경 제외")],
                                 "모의 사용자", "선택한 PNG만 OpenAI의 구독 대화와 이미지 API 전송 확인")

    def ready(self, tool):
        self.flow.confirm_concept("모의 사용자", "모의 컨셉을 읽고 확인")
        self.flow.authorize_generation(tool.tool_id, 2, "1", "모의 사용자", "시험 범위 확인")

    def test_subscription_sees_only_confirmed_references_without_paid_chat_calls(self):
        self.select()
        (self.root / "not_selected.png").write_text("PRIVATE_FILE_MUST_NOT_BE_SENT")
        self.api_credentials.clear()
        turn = ConceptSession(self.flow, self.sub).ask("무늬·색상을 참고해 초안을 제안해 줘")
        payload, credential = self.sub_calls[0]
        self.assertEqual(credential, tokens()["access_token"])
        self.assertTrue(payload["stream"])
        self.assertFalse(payload["store"])
        self.assertNotIn("max_output_tokens", payload)
        self.assertNotIn("service_tier", payload)
        self.assertIn("input_image", json.dumps(payload))
        self.assertNotIn("PRIVATE_FILE_MUST_NOT_BE_SENT", json.dumps(payload))
        self.assertEqual(self.budget.status()["counts"], {"chat": 0, "image": 0})
        self.assertFalse(self.budget.path.exists())
        self.assertEqual(turn["route"], "chatgpt_subscription")
        records = "\n".join(path.read_text() for path in self.root.rglob("*.json"))
        for secret in (tokens()["access_token"], tokens()["id_token"], tokens()["refresh_token"]):
            self.assertNotIn(secret, records)
        self.assertNotIn("data:image", records)
        original = self.flow.checked(self.flow.status()["prompt"])
        ConceptSession(self.flow).adopt()
        self.assertTrue(original.exists())
        self.assertEqual(self.flow.status()["stage"], "concept_review")
        self.assertNotIn("concept_confirmation", self.flow.status())

    def test_reference_edits_keep_originals_and_cumulative_cost_without_old_block(self):
        self.select()
        originals = []
        for prompt in (None, "같은 몸 형태에서 무늬와 색상만 모의 수정"):
            if prompt:
                self.flow.draft(prompt)
            tool = OpenAIImageTool(self.api, self.flow)
            self.ready(tool)
            tool.preflight(self.flow.checked(self.flow.status()["prompt"]).read_text())
            self.flow.generate(tool)
            originals.append(self.flow.checked(self.flow.status()["images"][0]))
        self.assertEqual([call[0] for call in self.transport.calls], ["images/edits", "images/edits"])
        self.assertEqual(self.budget.status()["reserved_usd"], "1.000000")
        self.assertEqual(self.budget.status()["counts"], {"chat": 0, "image": 2})
        self.assertTrue(all(path.read_bytes() == png_fixture() for path in originals))
        tool.preflight("third request is permitted by the new image policy")
        record = self.budget.status()["calls"][0]
        self.assertEqual(record["input_scope"]["consent"]["recipient"], "OpenAI")
        self.assertNotIn("data:image", self.budget.path.read_text())

    def test_reference_payload_without_consent_or_with_changed_hash_is_blocked(self):
        self.select()
        tool = OpenAIImageTool(self.api, self.flow)
        payload = tool.payload("fixture")
        with self.assertRaises(ValueError):
            self.api.prepare("image", payload)
        scope = deepcopy(tool.input_scope)
        scope["consent"]["file_hashes"] = []
        with self.assertRaises(ValueError):
            self.api.prepare("image", payload, reference_scope=scope)
        scope = deepcopy(tool.input_scope)
        scope["references"][0]["artifact"]["sha256"] = "changed"
        with self.assertRaises(ValueError):
            self.api.prepare("image", payload, reference_scope=scope)
        self.assertEqual(self.transport.calls, [])
        self.assertFalse(self.budget.path.exists())

    def test_reference_changes_revoke_approval_and_stale_ai_draft(self):
        self.select()
        ConceptSession(self.flow, self.sub).ask("모의 초안")
        old_tool = OpenAIImageTool(self.api, self.flow)
        self.ready(old_tool)
        first_copy = self.flow.checked(self.flow.status()["references"][0]["artifact"])
        self.select()
        state = self.flow.status()
        self.assertNotIn("generation_permission", state)
        self.assertNotIn("concept_confirmation", state)
        self.assertTrue(first_copy.exists())
        with self.assertRaisesRegex(ValueError, "컨셉이 바뀌었습니다"):
            ConceptSession(self.flow).adopt()
        self.ready(OpenAIImageTool(self.api, self.flow))
        with self.assertRaisesRegex(ValueError, "전송 범위"):
            self.flow.generate(old_tool)
        self.assertEqual(self.transport.calls, [])

    def test_source_original_is_preserved_and_changed_copy_blocks_before_call(self):
        self.select()
        tool = OpenAIImageTool(self.api, self.flow)
        self.source.write_text("original changed by a human after selection")
        tool.preflight("use the confirmed original copy")
        self.flow.checked(self.flow.status()["references"][0]["artifact"]).write_text("changed copy")
        with self.assertRaises(ValueError):
            tool.preflight("must not call")
        self.assertEqual(self.transport.calls, [])
        self.assertFalse(self.budget.path.exists())

    def test_cancel_selection_is_local_and_keeps_state(self):
        before = (self.flow.control / "state.json").read_bytes()
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: "", write=lambda _: None,
                         credentials=self.api_credentials, api_client=self.api, subscription_client=self.sub)
        app.choose_references(self.flow)
        self.assertEqual(before, (self.flow.control / "state.json").read_bytes())
        self.assertFalse((self.flow.folder / "참고_원본").exists())
        self.assertEqual(self.transport.calls, [])

    def test_non_png_and_removed_reference_names_are_rejected(self):
        for name, content in [("invalid.png", b"not an image"), ("ref_image_old.png", png_fixture()), ("file.jpg", png_fixture())]:
            path = self.root / name
            path.write_bytes(content)
            with self.assertRaises(ValueError):
                inspect_reference(path)

    def test_jpeg_disguised_as_png_explains_real_format_without_modifying_file(self):
        path=self.root/'renamed.png';data=b'\xff\xd8\xff\xe0JPEG fixture';path.write_bytes(data)
        with self.assertRaisesRegex(ValueError,'JPEG 형식'):inspect_reference(path)
        self.assertEqual(path.read_bytes(),data)

    def test_manual_reference_rejects_each_bad_path_immediately_and_accepts_quoted_png(self):
        import shlex
        jpg=self.root/'bad.jpg';jpg.write_bytes(b'\xff\xd8\xffJPEG fixture')
        disguised=self.root/'bad.png';disguised.write_bytes(jpg.read_bytes())
        good=self.root/'새 참고 이미지.png';good.write_bytes(png_fixture())
        answers=iter(['경로',str(jpg),str(disguised),shlex.quote(str(good)),str(good),'','형태만 참고',''])
        output=[];prompts=[];before=(self.flow.control/'state.json').read_bytes()
        def read(prompt):prompts.append(prompt);return next(answers)
        app=ConsoleApp(root=self.root,mode='demo',read=read,write=output.append,
                       credentials=self.api_credentials,api_client=self.api,subscription_client=self.sub)
        app.choose_references(self.flow)
        self.assertEqual(sum('추가하지 않았습니다' in line for line in output),2)
        self.assertTrue(any('JPEG' in line for line in output))
        self.assertTrue(any('이미 추가한 파일' in line for line in output))
        self.assertEqual(sum('참고할 요소와 피할 요소' in prompt for prompt in prompts),1)
        self.assertEqual((self.flow.control/'state.json').read_bytes(),before)
        self.assertFalse(self.transport.calls)

    def test_no_valid_manual_png_keeps_existing_reference_selection(self):
        self.select();before=(self.flow.control/'state.json').read_bytes()
        bad=self.root/'renamed.png';bad.write_bytes(b'\xff\xd8\xffJPEG fixture')
        answers=iter(['경로',str(bad),'']);output=[]
        app=ConsoleApp(root=self.root,mode='demo',read=lambda _:next(answers),write=output.append,
                       credentials=self.api_credentials,api_client=self.api,subscription_client=self.sub)
        app.choose_references(self.flow)
        self.assertEqual((self.flow.control/'state.json').read_bytes(),before)
        self.assertTrue(any('기존 참고 선택을 유지' in line for line in output))
        self.assertFalse(self.transport.calls)

    def test_signed_in_production_failure_never_falls_back_to_paid_chat(self):
        initialize("prod_001", root=self.root)
        flow = Workflow(self.root / "작업/prod_001")
        sub = SubscriptionClient(self.root, self.credentials)
        app = ConsoleApp(root=self.root, read=lambda _: "모의 요청", write=lambda _: None,
            credentials=self.api_credentials, subscription_client=sub, login=ChatGPTLogin(self.root, self.credentials))
        with patch.object(sub, "transport", side_effect=RuntimeError("DO_NOT_LOG " + tokens()["access_token"])):
            with patch.object(app.api_client, "request") as paid:
                with self.assertRaises(APIError):
                    app.chat(flow)
        paid.assert_not_called()
        self.assertFalse(self.budget.path.exists())
        self.assertNotIn("DO_NOT_LOG", sub.path.read_text())

    def test_hybrid_console_selects_in_chat_then_adopts_confirms_and_generates(self):
        answers = iter(["/참고", "경로", str(self.source), "", "무늬·색상만 참고", "확인", "모의 사용자",
                        "생물과 무늬의 모의 제안", "/초안", "확인", "/확정", "확인",
                        "/생성", "1", "확인", "/돌아가기"])
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: next(answers), write=lambda _: None,
                         credentials=self.api_credentials, api_client=self.api, subscription_client=self.sub)
        app.chat(self.flow)
        self.assertEqual(len(self.sub_calls), 1)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.flow.status()["stage"], "image_review")
        self.assertEqual(self.budget.status()["counts"], {"chat": 0, "image": 1})
        self.assertEqual(self.flow.status()["reference_consent"]["human"]["actor"], "모의 사용자")
        self.assertEqual(self.flow.status()["concept_confirmation"]["actor"], "모의 사용자")
        self.assertIn("참고 파일·용도의 외부 전송 범위 확인", self.flow.status()["reference_consent"]["human"]["evidence"])
        self.assertIn("생성 설명문·참고 파일 확인", self.flow.status()["concept_confirmation"]["evidence"])


class IdentityAndStreamTests(unittest.TestCase):
    def test_real_signature_issuer_audience_expiration_and_nonce_are_verified(self):
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        jwk.update(kid="demo-key", use="sig", alg="RS256")
        def fetch(url):
            if url == DISCOVERY_URL:
                return {"issuer": ISSUER, "jwks_uri": JWKS_URL, "token_endpoint": TOKEN_URL}
            self.assertEqual(url, JWKS_URL)
            return {"keys": [jwk]}
        claims = {"iss": ISSUER, "sub": "sub_demo", "aud": "oaiapp_demo", "nonce": "nonce",
                  "iat": int(time.time()), "exp": int(time.time()) + 3600}
        def encode(value):
            return jwt.encode(value, key, algorithm="RS256", headers={"kid": "demo-key"})
        self.assertEqual(validate_identity(encode(claims), "oaiapp_demo", "nonce", fetch=fetch), "sub_demo")
        for change in ({"iss": "https://invalid.example"}, {"aud": "wrong-client"},
                       {"exp": int(time.time()) - 60}, {"nonce": "wrong-nonce"}):
            with self.subTest(change=change):
                with self.assertRaises(APIError):
                    validate_identity(encode({**claims, **change}), "oaiapp_demo", "nonce", fetch=fetch)
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        forged = jwt.encode(claims, other, algorithm="RS256", headers={"kid": "demo-key"})
        with self.assertRaises(APIError):
            validate_identity(forged, "oaiapp_demo", "nonce", fetch=fetch)

    def test_permission_and_identity_mismatch_leave_existing_credentials_unchanged(self):
        credentials = signed_in()
        original = credentials.api_key()
        with self.assertRaises(APIError):
            credentials.accept({**tokens(), "scope": "openid profile"}, "oaiapp_demo", "nonce")
        with self.assertRaises(APIError):
            credentials.accept(tokens(), "oaiapp_demo", "nonce", "sub_demo", verify=lambda *args: "other_subject")
        self.assertEqual(credentials.api_key(), original)
        self.assertNotIn(original, repr(credentials))
        credentials.clear()
        self.assertFalse(credentials.registered)

    def test_sse_requires_completed_event_and_sanitizes_terminal_errors(self):
        complete = {"type": "response.completed", "response": {"status": "completed", "output": []}}
        class Opener:
            def __init__(self, data):
                self.data = data
            def open(inner, request, timeout):
                self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
                self.assertEqual(request.get_header("Authorization"), "Bearer FAKE_TOKEN")
                return io.BytesIO(inner.data)
        for event, success in [(complete, True), ({"type": "response.failed", "error": "PRIVATE_ERROR"}, False),
                               ({"type": "response.output_text.delta", "delta": "unfinished"}, False)]:
            data = ("data: " + json.dumps(event) + "\n\n").encode()
            with patch("subscription.opener", return_value=Opener(data)):
                if success:
                    self.assertEqual(stream_response({}, "FAKE_TOKEN")["status"], "completed")
                else:
                    with self.assertRaises(APIError) as error:
                        stream_response({}, "FAKE_TOKEN")
                    self.assertNotIn("PRIVATE_ERROR", str(error.exception))

    def test_login_reuses_host_and_issued_client_without_saving_tokens(self):
        with tempfile.TemporaryDirectory() as temporary:
            captured = []
            class Server:
                def __init__(inner, address, handler):
                    self.assertEqual(address, ("127.0.0.1", 0))
                    inner.server_port, inner.handler = 38001, handler
                def __enter__(inner):
                    return inner
                def __exit__(inner, *args):
                    pass
                def handle_request(inner):
                    callback = inner.handler.__new__(inner.handler)
                    query = urllib.parse.urlencode({"state": captured[-1]["state"][0], "code": "PRIVATE_CODE", "client_id": "oaiapp_demo"})
                    callback.path = "/auth/callback?" + query
                    callback.headers = {"Host": "127.0.0.1:38001"}
                    callback.server, callback.wfile = inner, io.BytesIO()
                    callback.send_response = lambda *args: None
                    callback.send_header = lambda *args: None
                    callback.end_headers = lambda: None
                    callback.do_GET()
            def browser(url):
                self.assertTrue(url.startswith(ISSUER + "/api/accounts/authorize?"))
                captured.append(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query))
                return True
            def exchange(url, form=None):
                self.assertEqual(url, TOKEN_URL)
                self.assertEqual(form["client_id"], "oaiapp_demo")
                self.assertEqual(form["redirect_uri"], "http://127.0.0.1:38001/auth/callback")
                self.assertNotIn("client_secret", form)
                return tokens()
            login = ChatGPTLogin(Path(temporary))
            with patch("subscription.HTTPServer", Server), patch("subscription.auth_json", side_effect=exchange), patch("subscription.validate_identity", return_value="sub_demo"):
                login.sign_in(read=lambda _: "1", write=lambda _: None, browser=browser)
                login.credentials.clear()
                login.sign_in(read=lambda _: self.fail("연결이 1개면 시작 시 번호를 묻지 않아야 합니다."),
                              write=lambda _: None, browser=browser, auto_select_single=True)
            self.assertEqual(captured[0]["client_id"], ["dynamic_agent_client"])
            self.assertEqual(captured[1]["client_id"], ["oaiapp_demo"])
            self.assertEqual(captured[0]["ext_agent_host_id"], captured[1]["ext_agent_host_id"])
            self.assertNotEqual(captured[0]["state"], captured[1]["state"])
            self.assertIn("agent_name_hint", captured[0])
            self.assertNotIn("agent_name_hint", captured[1])
            saved = login.path.read_text()
            for secret in ("PRIVATE_CODE", *[tokens()[name] for name in ("access_token", "id_token", "refresh_token")]):
                self.assertNotIn(secret, saved)

    def test_wrong_callback_state_cannot_exchange_a_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            class Server:
                server_port = 38002
                def __init__(inner, address, handler):
                    inner.handler = handler
                def __enter__(inner):
                    return inner
                def __exit__(inner, *args):
                    pass
                def handle_request(inner):
                    callback = inner.handler.__new__(inner.handler)
                    callback.path = "/auth/callback?state=wrong&code=DO_NOT_EXCHANGE&client_id=oaiapp_demo"
                    callback.headers = {"Host": "127.0.0.1:38002"}
                    callback.server, callback.wfile = inner, io.BytesIO()
                    callback.send_response = lambda *args: None
                    callback.send_header = lambda *args: None
                    callback.end_headers = lambda: None
                    callback.do_GET()
            login = ChatGPTLogin(Path(temporary))
            with patch("subscription.HTTPServer", Server), patch("subscription.auth_json") as exchange:
                with self.assertRaises(APIError):
                    login.sign_in(write=lambda _: None, browser=lambda _: True)
            exchange.assert_not_called()
            self.assertFalse(login.credentials.registered)
            self.assertEqual(login.metadata()["profiles"], [])


if __name__ == "__main__":
    unittest.main()

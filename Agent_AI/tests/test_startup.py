"""자동 시작 흐름을 모의 로그인·가짜 키체인으로만 확인한다."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials
from keychain import MacKeychain
from subscription import ChatGPTLogin
from test_hybrid import signed_in, tokens
from test_keychain import FakeAPI, FAKE


class Login:
    def __init__(self, fail=None, active=False):
        self.credentials = signed_in()
        if not active:
            self.credentials.clear()
        self.calls = []
        self.fail = fail

    def sign_in(self, read, write, **options):
        self.calls.append(options)
        if self.fail:
            raise self.fail
        self.credentials.accept(tokens(), "oaiapp_demo", "nonce", verify=lambda *args: "sub_demo")
        return True


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = []
        self.api = FakeAPI()
        self.store = MacKeychain(self.api)

    def tearDown(self):
        self.temp.cleanup()

    def app(self, *, login=None, secret=lambda _: "", credentials=None, **options):
        return ConsoleApp(root=self.root, credentials=Credentials({}) if credentials is None else credentials,
                          login=Login() if login is None else login, key_store=self.store,
                          read=lambda _: "0", secret_read=secret, write=self.output.append,
                          startup_connect=True, **options)

    def test_startup_logs_in_once_then_restores_saved_key_without_secret_prompt(self):
        self.store.set(FAKE)
        login = Login()
        app = self.app(login=login, secret=lambda _: self.fail("저장된 키를 다시 입력하면 안 됩니다."))
        with patch.object(app.api_client, "request") as request:
            app.run()
        self.assertEqual(login.calls, [{"auto_select_single": True}])
        request.assert_not_called()
        self.assertIn("Mac 키체인에서 이미지 API 키를 불러왔습니다", "\n".join(self.output))
        self.assertFalse(app.credentials.registered)
        self.assertEqual(self.store.get(), FAKE)

    def test_missing_key_prompts_once_saves_without_api_request_or_key_display(self):
        prompts = []
        app = self.app(secret=lambda prompt: prompts.append(prompt) or FAKE)
        with patch.object(app.api_client, "request") as request:
            app.run()
        self.assertEqual(len(prompts), 1)
        self.assertEqual(self.store.get(), FAKE)
        request.assert_not_called()
        self.assertNotIn(FAKE, "\n".join(self.output))
        self.assertFalse((self.root / "실행기록/openai_trial_v1.json").exists())

    def test_empty_or_invalid_initial_key_does_not_crash_or_store(self):
        for value in ("", "bad\nkey"):
            app = self.app(secret=lambda _: value)
            app.run()
            self.assertIsNone(self.store.get())
        self.assertIn("구독 대화는 계속할 수 있고", "\n".join(self.output))

    def test_cancelled_or_failed_login_does_not_fall_back_to_api(self):
        for error in (KeyboardInterrupt(), RuntimeError("모의 로그인 실패")):
            app = self.app(login=Login(fail=error))
            with patch.object(app.api_client, "request") as request:
                app.run()
            request.assert_not_called()
        self.assertIn("시작 로그인을 취소", "\n".join(self.output))

    def test_active_login_and_environment_key_do_not_prompt_or_read_store(self):
        login = Login(active=True)
        app = self.app(login=login, credentials=Credentials({"OPENAI_API_KEY": FAKE}),
                       secret=lambda _: self.fail("환경 변수 키를 다시 입력하면 안 됩니다."))
        app.run()
        self.assertEqual(login.calls, [])
        self.assertEqual(self.api.calls, [])

    def test_keychain_denial_does_not_create_plaintext_or_automatically_retry(self):
        self.api.denied = True
        app = self.app(secret=lambda _: self.fail("잠금 오류 후 자동 저장을 시도하면 안 됩니다."))
        app.run()
        self.assertEqual(len(self.api.calls), 1)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertIn("저장 키를 불러오지 못했습니다", "\n".join(self.output))

    def test_multiple_connections_still_require_account_choice(self):
        login = ChatGPTLogin(self.root)
        login.save({"version": 1, "host_id": "urn:uuid:00000000-0000-0000-0000-000000000001",
                    "profiles": [{"client_id": "oaiapp_one", "subject": "first"}, {"client_id": "oaiapp_two", "subject": "second"}]})
        prompts = []
        with patch("subscription.webbrowser.open") as browser:
            self.assertFalse(login.sign_in(read=lambda prompt: prompts.append(prompt) or "", write=lambda _: None,
                                           browser=browser, auto_select_single=True))
        self.assertEqual(len(prompts), 1)
        browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()

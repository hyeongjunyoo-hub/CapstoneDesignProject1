"""가짜 저장소와 키만 사용한다. 실제 키체인 항목을 조회·생성·수정·삭제하지 않는다."""

import ctypes as C
from pathlib import Path
import platform
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials
from keychain import ACCOUNT, SERVICE, NOT_FOUND, KeychainError, MacKeychain, _SecurityAPI


FAKE = "sk-fake-keychain-fixture-only"
TEAM = "sk-fake-team-fixture-only"


class FakeAPI:
    def __init__(self):
        self.value, self.calls, self.denied = None, [], False

    def copy(self, service, account):
        self.calls.append(("copy", service, account))
        if self.denied:
            return -25308, None
        return (NOT_FOUND, None) if self.value is None else (0, self.value)

    def update(self, service, account, value):
        self.calls.append(("update", service, account))
        if self.denied:
            return -25293
        if self.value is None:
            return NOT_FOUND
        self.value = value
        return 0

    def add(self, service, account, value):
        self.calls.append(("add", service, account))
        self.value = value
        return 0

    def delete(self, service, account):
        self.calls.append(("delete", service, account))
        if self.denied:
            return -128
        if self.value is None:
            return NOT_FOUND
        self.value = None
        return 0


class KeychainTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeAPI()
        self.store = MacKeychain(self.api)

    def test_add_restore_update_and_delete_use_only_project_entry(self):
        self.assertIsNone(self.store.get())
        self.store.set(FAKE)
        self.assertEqual(self.store.get(), FAKE)
        self.store.set(TEAM)
        self.assertEqual(self.store.get(), TEAM)
        self.store.delete()
        self.assertIsNone(self.store.get())
        self.assertTrue(all(service == SERVICE and account == ACCOUNT for _, service, account in self.api.calls))
        self.assertEqual([name for name, _, _ in self.api.calls].count("add"), 1)
        self.assertEqual([name for name, _, _ in self.api.calls].count("delete"), 1)

    def test_failed_replacement_or_delete_preserves_saved_key(self):
        self.store.set(FAKE)
        self.api.denied = True
        for action in (lambda: self.store.set(TEAM), self.store.delete, self.store.get):
            with self.assertRaises(KeychainError) as error:
                action()
            self.assertNotIn(FAKE, str(error.exception))
            self.assertNotIn(TEAM, str(error.exception))
        self.assertEqual(self.api.value, FAKE.encode())
        self.assertNotIn("delete", [name for name, _, _ in self.api.calls[:-2]])

    def test_invalid_values_do_not_touch_store(self):
        for value in ("", "한글", "sk-fake\nsecond", "sk-fake\x00", "x" * 8193):
            with self.assertRaises(ValueError):
                self.store.set(value)
        self.assertEqual(self.api.calls, [])

    def test_saved_key_survives_memory_clear_and_load_is_unverified(self):
        first = Credentials({})
        first.set_key(FAKE)
        first.remember(self.store)
        first.clear()
        self.assertEqual(self.store.get(), FAKE)
        second = Credentials({})
        self.assertTrue(second.load_saved(self.store))
        self.assertEqual(second.api_key(), FAKE)
        self.assertFalse(second.verified)
        self.assertNotIn(FAKE, repr(second))

    def test_environment_key_takes_precedence_without_reading_saved_key(self):
        credentials = Credentials({"OPENAI_API_KEY": TEAM})
        self.assertFalse(credentials.load_saved(self.store))
        self.assertEqual(credentials.api_key(), TEAM)
        self.assertEqual(self.api.calls, [])

    def test_menu_hidden_save_next_launch_restore_and_delete_have_no_plain_files(self):
        output = []
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            answers = iter(["3", "5", "0", "0"])
            first = ConsoleApp(root=root, mode="demo", key_store=self.store, credentials=Credentials({}),
                               read=lambda _: next(answers), secret_read=lambda _: FAKE, write=output.append)
            first.run()
            self.assertFalse(first.credentials.registered)
            self.assertEqual(self.store.get(), FAKE)
            second = ConsoleApp(root=root, mode="demo", key_store=self.store, credentials=Credentials({}),
                                read=lambda _: "0", write=output.append)
            second.run()
            self.assertIn("Mac 키체인에서 이미지 API 키를 불러왔습니다", "\n".join(output))
            answers = iter(["6", "0"])
            second.read = lambda _: next(answers)
            second.api_settings()
            self.assertIsNone(self.store.get())
            self.assertEqual(list(root.iterdir()), [])
        self.assertNotIn(FAKE, "\n".join(output))

    def test_save_existing_key_and_clearing_memory_does_not_delete_saved_key(self):
        credentials = Credentials({})
        credentials.set_key(FAKE)
        answers = iter(["5", "2", "0"])
        app = ConsoleApp(mode="demo", credentials=credentials, key_store=self.store,
                         read=lambda _: next(answers), secret_read=lambda _: "", write=lambda _: None)
        app.api_settings()
        self.assertFalse(credentials.registered)
        self.assertEqual(self.store.get(), FAKE)

    def test_startup_denial_keeps_program_usable_and_save_error_keeps_memory_key(self):
        self.api.denied = True
        output = []
        app = ConsoleApp(mode="demo", credentials=Credentials({}), key_store=self.store,
                         read=lambda _: "0", write=output.append)
        app.run()
        self.assertIn("저장 키를 불러오지 못했습니다", "\n".join(output))
        answers = iter(["5"])
        app.read = lambda _: next(answers)
        app.secret_read = lambda _: FAKE
        with self.assertRaises(KeychainError):
            app.api_settings()
        self.assertEqual(app.credentials.api_key(), FAKE)

    def test_empty_input_without_current_key_and_missing_backend_do_not_store(self):
        answers = iter(["5", "0"])
        app = ConsoleApp(mode="demo", credentials=Credentials({}), key_store=self.store,
                         read=lambda _: next(answers), secret_read=lambda _: "", write=lambda _: None)
        app.api_settings()
        self.assertEqual(self.api.calls, [])
        answers = iter(["5", "6", "0"])
        app.key_store, app.read = None, lambda _: next(answers)
        app.api_settings()
        self.assertEqual(self.api.calls, [])

    @unittest.skipUnless(platform.system() == "Darwin", "Mac 네이티브 프레임워크 준비 확인")
    def test_native_dictionary_bridge_without_any_keychain_item_call(self):
        api = _SecurityAPI()
        # CF 객체 준비만 검사한다. SecItem* 함수를 호출하지 않으므로 사용자 키체인에는 접근하지 않는다.
        api.cf.CFDictionaryGetCount.argtypes = [C.c_void_p]
        api.cf.CFDictionaryGetCount.restype = C.c_long
        with api.objects() as (string, data, dictionary):
            query = api.query("fixture.not.a.real.query", "fixture", string)
            query.append(("kSecValueData", data(FAKE.encode())))
            pointer = dictionary(query)
            self.assertEqual(api.cf.CFDictionaryGetCount(pointer), 4)


if __name__ == "__main__":
    unittest.main()

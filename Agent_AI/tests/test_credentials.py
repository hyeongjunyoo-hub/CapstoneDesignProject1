"""가짜 키로 입력·교체·취소·비노출을 확인한다. 외부 요청은 없다."""

import getpass
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials, read_hidden_key


class CredentialsTests(unittest.TestCase):
    def test_environment_replace_clear_and_representation(self):
        credentials = Credentials({"OPENAI_API_KEY": "sk-fake-environment"})
        self.assertTrue(credentials.registered)
        self.assertEqual(credentials.source, "환경 변수")
        self.assertNotIn("sk-fake", repr(credentials))
        credentials.set_key("sk-fake-team")
        self.assertEqual(credentials.api_key(), "sk-fake-team")
        credentials.clear()
        self.assertFalse(credentials.registered)
        with self.assertRaises(ValueError):
            credentials.api_key()

    def test_invalid_input_does_not_replace_or_disclose_previous_key(self):
        credentials = Credentials({})
        credentials.set_key("sk-fake-original")
        for invalid in ["", "\t", "sk-invalid\nsecond", "sk-invalid\x00", "한글"]:
            with self.assertRaises(ValueError) as caught:
                credentials.set_key(invalid)
            self.assertNotIn("sk-", str(caught.exception))
            self.assertEqual(credentials.api_key(), "sk-fake-original")

    def test_hidden_input_never_falls_back_to_visible_input(self):
        def unsupported(prompt):
            warnings.warn("unsupported", getpass.GetPassWarning)
            self.fail("숨김을 지원하지 않는 창에서 입력을 진행하면 안 됩니다.")

        with patch("credentials.getpass.getpass", side_effect=unsupported):
            with self.assertRaisesRegex(RuntimeError, "VS Code"):
                read_hidden_key("fixture prompt")

    def test_menu_accepts_replaces_and_cancels_without_writing_key(self):
        answers = iter(["3", "1", "1", "1", "0", "0"])
        secrets = iter(["sk-fake-personal", "sk-fake-team", ""])
        credentials = Credentials({})
        output = []
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            app = ConsoleApp(root=root, read=lambda _: next(answers), write=output.append,
                             secret_read=lambda _: next(secrets), credentials=credentials)
            app.run()
            self.assertFalse(credentials.registered)
            self.assertEqual(list(root.iterdir()), [])
        displayed = "\n".join(output)
        self.assertNotIn("sk-fake", displayed)
        self.assertIn("입력을 취소", displayed)
        self.assertIn("외부 확인 요청이나 유료 호출은 하지 않았습니다", displayed)

    def test_eof_preserves_key_until_program_exit_then_clears(self):
        credentials = Credentials({"OPENAI_API_KEY": "sk-fake-existing"})
        app = ConsoleApp(credentials=credentials, read=lambda _: "1",
                         secret_read=lambda _: (_ for _ in ()).throw(EOFError()), write=lambda _: None)
        with self.assertRaises(EOFError):
            app.api_settings()
        self.assertTrue(credentials.registered)
        app.read = lambda _: (_ for _ in ()).throw(EOFError())
        app.run()
        self.assertFalse(credentials.registered)


if __name__ == "__main__":
    unittest.main()

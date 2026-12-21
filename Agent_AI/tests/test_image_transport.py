"""네트워크 대신 실제 HTTP 요청 바이트·서버 오류 진단을 시험한다."""

import base64
from email import policy
from email.parser import BytesParser
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from credentials import Credentials
from openai_client import APIError, MAX_ERROR_BYTES, OpenAIClient, http_post, image_edit_upload
from test_openai import png_fixture
from trial import TrialBudget


class ImageTransportTests(unittest.TestCase):
    def setUp(self):
        self.key = "sk-fake-only-transport-fixture"
        self.raw = png_fixture()
        self.payload = {"model": "gpt-image-2", "prompt": "회색 형태를 유지하고 배경만 투명하게",
                        "n": 1, "quality": "high", "size": "1024x1024", "output_format": "png",
                        "background": "transparent", "images": [
                            {"image_url": "data:image/png;base64," + base64.b64encode(self.raw).decode()}]}
        self.requests = []

    def opener(self, error_body=None, status=400):
        outer = self
        class Opener:
            def open(self, request, timeout):
                outer.requests.append(request)
                if error_body is not None:
                    raise urllib.error.HTTPError(request.full_url, status, "PRIVATE_ERROR_TITLE", {
                        "x-request-id": "req_demo_failed_edit"}, io.BytesIO(error_body))
                response = io.BytesIO(b'{"data":[]}')
                response.headers = {"x-request-id": "req_demo_edit"}
                return response
        return Opener()

    def decoded_parts(self, request):
        message = BytesParser(policy=policy.default).parsebytes(
            ("Content-Type: " + request.get_header("Content-type") + "\r\nMIME-Version: 1.0\r\n\r\n").encode()
            + request.data)
        self.assertTrue(message.is_multipart())
        return list(message.iter_parts())

    def test_edit_wire_contains_original_png_file_and_approved_fields_once(self):
        with patch("openai_client.urllib.request.build_opener", return_value=self.opener()):
            http_post("images/edits", self.payload, self.key, 300)
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/images/edits")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + self.key)
        parts = self.decoded_parts(request)
        fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True).decode()
                  for p in parts if not p.get_filename()}
        files = [p for p in parts if p.get_filename()]
        self.assertEqual(fields, {k: str(v) for k, v in self.payload.items() if k != "images"})
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].get_param("name", header="content-disposition"), "image[]")
        self.assertEqual(files[0].get_content_type(), "image/png")
        self.assertEqual(files[0].get_payload(decode=True), self.raw)
        self.assertEqual(files[0].get_filename(), "reference_1.png")
        self.assertNotIn(self.key.encode(), request.data)
        self.assertNotIn(b"data:image/png;base64,", request.data)

    def test_multiple_images_are_repeated_file_parts_not_json_or_local_paths(self):
        payload = {**self.payload, "images": self.payload["images"] * 2}
        with patch("openai_client.urllib.request.build_opener", return_value=self.opener()):
            http_post("images/edits", payload, self.key, 300)
        files = [p for p in self.decoded_parts(self.requests[0]) if p.get_filename()]
        self.assertEqual([p.get_filename() for p in files], ["reference_1.png", "reference_2.png"])
        self.assertTrue(all(p.get_payload(decode=True) == self.raw for p in files))

    def test_text_generation_request_remains_json(self):
        payload = {k: v for k, v in self.payload.items() if k != "images"}
        with patch("openai_client.urllib.request.build_opener", return_value=self.opener()):
            http_post("images/generations", payload, self.key, 300)
        self.assertEqual(self.requests[0].get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(self.requests[0].data), payload)

    def test_bad_png_is_blocked_before_http_request(self):
        payload = {**self.payload, "images": [{"image_url": "data:image/png;base64," + base64.b64encode(b"invalid").decode()}]}
        with patch("openai_client.urllib.request.build_opener", return_value=self.opener()):
            with self.assertRaises(ValueError):
                http_post("images/edits", payload, self.key, 300)
        self.assertEqual(self.requests, [])

    def test_400_identifiers_are_visible_but_message_secret_and_unknown_fields_are_removed(self):
        body = json.dumps({"error": {"type": "invalid_request_error", "code": "unsupported_value",
            "param": "background", "message": "Transparent background is not supported. PRIVATE " + self.key,
            "api_key": self.key, "prompt": "PRIVATE_USER_PROMPT"}}).encode()
        with patch("openai_client.urllib.request.build_opener", return_value=self.opener(body)):
            with self.assertRaises(APIError) as caught:
                http_post("images/edits", self.payload, self.key, 300)
        error = caught.exception
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(error.details, {"type": "invalid_request_error", "code": "unsupported_value",
            "param": "background", "reason": "transparent_background_unsupported"})
        self.assertEqual(error.request_id, "req_demo_failed_edit")
        self.assertIn("background", str(error))
        self.assertNotIn(self.key, str(error))
        self.assertNotIn("PRIVATE", str(error))
        self.assertNotIn("PRIVATE", json.dumps(error.details))

    def test_malformed_oversized_and_untrusted_diagnostics_never_echo_response(self):
        bodies = [b"PRIVATE_HTML " + self.key.encode(), b"X" * (MAX_ERROR_BYTES + 1),
                  json.dumps({"error": {"type": self.key, "code": self.key, "param": self.key,
                                        "message": "PRIVATE " + self.key}}).encode()]
        for body in bodies:
            with self.subTest(length=len(body)):
                with patch("openai_client.urllib.request.build_opener", return_value=self.opener(body)):
                    with self.assertRaises(APIError) as caught:
                        http_post("images/edits", self.payload, self.key, 300)
                self.assertEqual(caught.exception.details, {})
                self.assertNotIn(self.key, str(caught.exception))
                self.assertNotIn("PRIVATE", str(caught.exception))

    def test_multipart_failure_reason_is_classified_without_preserving_server_sentence(self):
        body = json.dumps({"error": {"type": "invalid_request_error", "code": "invalid_request_error",
            "param": "images", "message": "Use multipart/form-data PRIVATE BODY " + self.key}}).encode()
        with patch("openai_client.urllib.request.build_opener", return_value=self.opener(body)):
            with self.assertRaises(APIError) as caught:
                http_post("images/edits", self.payload, self.key, 300)
        self.assertEqual(caught.exception.details["reason"], "multipart_required")
        self.assertNotIn("PRIVATE", str(caught.exception))

    def test_error_details_and_request_id_survive_restart_without_repeating_http(self):
        with tempfile.TemporaryDirectory() as folder:
            budget = TrialBudget(Path(folder), mode="demo")
            credentials = Credentials({"OPENAI_API_KEY": self.key})
            client = OpenAIClient(credentials, budget, transport=http_post)
            digest = hashlib.sha256(self.raw).hexdigest()
            scope = {"kind": "saved_prompt_and_selected_references", "references": [
                {"artifact": {"sha256": digest, "bytes": len(self.raw)}}],
                "consent": {"recipient": "OpenAI", "uses": ["image_api_edit"], "file_hashes": [digest]}}
            body = json.dumps({"error": {"type": "invalid_request_error", "code": "unknown_parameter",
                "param": "images", "message": "PRIVATE PROMPT " + self.key}}).encode()
            with patch("openai_client.urllib.request.build_opener", return_value=self.opener(body)):
                with self.assertRaises(APIError):
                    client.request("image", self.payload, "demo_job", reference_scope=scope)
            status = TrialBudget(Path(folder), mode="demo").status()
            record = status["calls"][0]
            self.assertEqual(record["error_details"]["param"], "images")
            self.assertEqual(record["request_id"], "req_demo_failed_edit")
            self.assertEqual(record["status"], "needs_review")
            with self.assertRaisesRegex(ValueError, "완료·과금"):
                client.request("image", self.payload, "demo_job", reference_scope=scope)
            self.assertEqual(len(self.requests), 1)
            stored = budget.path.read_text()
            self.assertNotIn(self.key, stored)
            self.assertNotIn("PRIVATE", stored)
            self.assertNotIn("data:image", stored)


if __name__ == "__main__":
    unittest.main()

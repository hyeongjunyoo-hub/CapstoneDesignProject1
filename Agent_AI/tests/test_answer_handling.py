"""완료 응답 형식 차이·실패 질문 재사용을 네트워크 없이 검증한다."""

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from concept import AnswerFormatError, ConceptSession, parse_answer
from openai_client import APIError
from pipeline import Workflow
from subscription import SubscriptionClient, stream_response
from test_hybrid import signed_in


def result(text):
    return {"status": "completed", "output": [{"type": "message", "status": "completed",
            "content": [{"type": "output_text", "text": text}]}]}


ANSWER = {"reply": "형태를 더 구체화해 봅시다.", "draft_prompt": "A fictional deep sea creature.", "questions": ["몸통은 어떤 모양인가요?"]}


class AnswerHandlingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.flow = Workflow(self.root, mode="demo")
        self.flow.draft("실제 제작이 아닌 모의 형식 시험")
        self.credentials = signed_in()
        self.responses, self.calls = [], []

        def transport(payload, token):
            self.calls.append(payload)
            return self.responses.pop(0)

        self.client = SubscriptionClient(self.root, self.credentials, mode="demo", transport=transport)

    def tearDown(self):
        self.temp.cleanup()

    def test_structured_and_fenced_json_keep_same_draft_without_approval(self):
        text = json.dumps(ANSWER, ensure_ascii=False)
        for supplied, mode in ((text, "structured_json"), ("```json\n" + text + "\n```", "fenced_json")):
            self.responses.append(result(supplied))
            turn = ConceptSession(self.flow, self.client).ask("모의 질문")
            self.assertEqual(turn["answer"], ANSWER)
            self.assertEqual(turn["response_mode"], mode)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.flow.status()["stage"], "concept_review")
        self.assertNotIn("concept_confirmation", self.flow.status())

    def test_plain_text_is_display_only_and_does_not_create_prompt_or_approval(self):
        self.responses.append(result("긴 부속지를 가진 방향으로 제안합니다. 몸통은 어떻게 할까요?"))
        before = self.flow.status()["prompt"]
        session = ConceptSession(self.flow, self.client)
        turn = session.ask("모의 형태 질문")
        self.assertEqual(turn["response_mode"], "text_only")
        self.assertEqual(turn["answer"]["draft_prompt"], "")
        self.assertEqual(turn["answer"]["questions"], [])
        self.assertEqual(self.flow.status()["prompt"], before)
        with self.assertRaises(ValueError):
            session.adopt()
        self.assertEqual(self.flow.status()["attempts"], [])

    def test_bad_json_schema_and_duplicate_keys_are_not_plain_text_success(self):
        bad = ['{"reply": "unfinished', '{"automatically_approved": true}',
               '{"reply":"one","reply":"two","draft_prompt":"","questions":[]}',
               '```json\n{"reply": "unfinished\n```',
               json.dumps({**ANSWER, "questions": [True]})]
        for supplied in bad:
            with self.assertRaises(AnswerFormatError):
                parse_answer(result(supplied), self.credentials)

    def test_reasoning_and_multiple_text_parts_are_read_in_order(self):
        raw = json.dumps(ANSWER)
        payload = result(raw)
        payload["output"].insert(0, {"type": "reasoning", "summary": []})
        payload["output"][1]["content"] = [{"type": "output_text", "text": raw[:20]}, {"type": "output_text", "text": raw[20:]}]
        answer, _, diagnostics = parse_answer(payload, self.credentials)
        self.assertEqual(answer, ANSWER)
        self.assertEqual(diagnostics["text_parts"], 2)

    def test_refusal_missing_or_incomplete_message_is_not_used(self):
        refusal = {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "PRIVATE_REFUSAL"}]}]}
        incomplete = result(json.dumps(ANSWER))
        incomplete["output"][0]["status"] = "incomplete"
        for payload, reason in ((refusal, "refusal"), ({"output": []}, "missing_output_text"), (incomplete, "incomplete_message")):
            with self.assertRaises(AnswerFormatError) as error:
                parse_answer(payload, self.credentials)
            self.assertEqual(error.exception.reason, reason)
            self.assertNotIn("PRIVATE_REFUSAL", json.dumps(error.exception.diagnostics))

    def test_failed_response_keeps_counts_input_and_only_safe_diagnostics(self):
        self.responses.append(result('{"PRIVATE_MALFORMED_ANSWER":'))
        session = ConceptSession(self.flow, self.client)
        with self.assertRaises(APIError):
            session.ask("보존할 모의 질문")
        turn = session.load()["turns"][-1]
        self.assertEqual(turn["user"], "보존할 모의 질문")
        self.assertEqual(turn["response_diagnostics"]["reason"], "invalid_json")
        self.assertEqual(session.retryable_question(), turn["user"])
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("PRIVATE_MALFORMED_ANSWER", session.path.read_text())
        self.assertEqual(json.loads(self.client.path.read_text())["calls"][0]["status"], "completed")
        self.assertFalse((self.root / "실행기록/openai_trial_v1.json").exists())

    def test_reply_containing_credentials_is_never_saved_or_printed(self):
        self.responses.append(result(self.credentials.api_key()))
        session = ConceptSession(self.flow, self.client)
        with self.assertRaises(APIError):
            session.ask("모의 질문")
        self.assertNotIn(self.credentials.api_key(), session.path.read_text())

    def test_explicit_retry_cancel_makes_no_call_and_confirm_makes_exactly_one(self):
        self.responses.append(result('{"bad":'))
        with self.assertRaises(APIError):
            ConceptSession(self.flow, self.client).ask("저장된 모의 질문")
        output = []
        answers = iter(["/재전송", "", "/돌아가기"])
        app = ConsoleApp(root=self.root, mode="demo", read=lambda _: next(answers), write=output.append,
                         subscription_client=self.client)
        app.chat(self.flow)
        self.assertEqual(len(self.calls), 1)
        answers = iter(["/재전송", "확인", "/돌아가기"])
        app.read = lambda _: next(answers)
        self.responses.append(result(json.dumps(ANSWER)))
        app.chat(self.flow)
        self.assertEqual(len(self.calls), 2)
        turns = ConceptSession(self.flow).load()["turns"]
        self.assertEqual([turn["status"] for turn in turns], ["failed", "completed"])
        self.assertEqual(turns[0]["user"], turns[1]["user"])
        self.assertIn("Agent: " + ANSWER["reply"], "\n".join(output))

    def test_changed_concept_blocks_old_question_retry(self):
        self.responses.append(result('{"bad":'))
        with self.assertRaises(APIError):
            ConceptSession(self.flow, self.client).ask("모의 질문")
        self.flow.draft("변경된 모의 컨셉")
        with self.assertRaises(ValueError):
            ConceptSession(self.flow).retryable_question()
        self.assertEqual(len(self.calls), 1)

    def test_completed_stream_can_use_done_items_but_never_delta_only(self):
        message = result(json.dumps(ANSWER))["output"][0]
        completed = {"type": "response.completed", "response": {"status": "completed", "output": []}}
        item_done = {"type": "response.output_item.done", "output_index": 1, "item": message}
        text_done = {"type": "response.output_text.done", "output_index": 1, "content_index": 0, "text": json.dumps(ANSWER)}
        delta = {"type": "response.output_text.delta", "output_index": 1, "content_index": 0, "delta": json.dumps(ANSWER)}
        class Opener:
            def __init__(self, events):
                self.data = "".join("data: " + json.dumps(event) + "\n\n" for event in events).encode()
            def open(self, request, timeout):
                return io.BytesIO(self.data)
        for done in (item_done, text_done):
            with patch("subscription.opener", return_value=Opener([delta, done, completed])):
                received = stream_response({}, "FAKE_TEST_TOKEN")
            self.assertEqual(parse_answer(received, self.credentials)[0], ANSWER)
        with patch("subscription.opener", return_value=Opener([delta, completed])):
            received = stream_response({}, "FAKE_TEST_TOKEN")
        with self.assertRaises(AnswerFormatError):
            parse_answer(received, self.credentials)
        with patch("subscription.opener", return_value=Opener([item_done])):
            with self.assertRaises(APIError):
                stream_response({}, "FAKE_TEST_TOKEN")


if __name__ == "__main__":
    unittest.main()

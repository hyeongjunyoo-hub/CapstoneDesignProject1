"""API 사용 이력과 후속 이미지 정책. 이미지 횟수·비용 차단은 해제됐으며 누계는 보존한다."""

from contextlib import contextmanager
from decimal import Decimal, ROUND_UP
import fcntl
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from pipeline import human_record, timestamp


APPROVAL = {
    "id": "2026-10-23-openai-first-trial",
    "actor": "이기욱",
    "evidence": "제안한 모델·첫 시험 조건으로 진행",
    "chat_model": "gpt-6.1-sol",
    "image_model": "gpt-image-2",
    "image_quality": "high",
    "image_size": "1024x1024",
    "max_calls": {"chat": 5, "image": 2},
    "budget_usd": "1",
    "automatic_retries": 0,
    "scope": "입력한 글·현재 생성 지시문·해당 작업의 이전 AI 대화 텍스트만. 참고 이미지·모델 파일 제외",
}

# 최초 승인과 누적 기록은 보존하고 후속 변경을 별도로 기록한다.
IMAGE_POLICY = {
    "id": "2026-10-25-image-limits-removed",
    "actor": "이기욱",
    "evidence": "횟수 제한과 $1 차단을 모두 제거",
    "max_calls": None,
    "budget_usd": None,
    "automatic_retries": 0,
}


def money(value):
    return str(Decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_UP))


def write_json(path, value):
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class TrialBudget:
    def __init__(self, root, mode="production"):
        if mode not in {"production", "demo"}:
            raise ValueError("알 수 없는 API 실행 모드입니다.")
        self.mode = mode
        self.path = Path(root).resolve() / "실행기록" / "openai_trial_v1.json"

    def load(self):
        if not self.path.exists():
            return {"version": 1, "mode": self.mode, "approval": APPROVAL, "calls": []}
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state["mode"] != self.mode or state["approval"] != APPROVAL:
                raise ValueError
            if not isinstance(state["calls"], list):
                raise ValueError
            for call in state["calls"]:
                cost = Decimal(call["reserved_usd"])
                if call["kind"] not in APPROVAL["max_calls"] or not cost.is_finite() or cost <= 0:
                    raise ValueError
            return state
        except (ValueError, KeyError, TypeError, ArithmeticError):
            raise ValueError("API 시험 기록이 현재 승인·모드와 맞지 않습니다. 기록을 확인하세요. 자동 초기화하지 않습니다.") from None

    @contextmanager
    def edit(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield self.load()

    @staticmethod
    def summary(state):
        return {
            "counts": {kind: sum(call["kind"] == kind for call in state["calls"])
                       for kind in APPROVAL["max_calls"]},
            "reserved_usd": money(sum((Decimal(call["reserved_usd"]) for call in state["calls"]), Decimal(0))),
            "pending": [call["id"] for call in state["calls"]
                        if call["status"] in {"started", "needs_review"}],
            "calls": state["calls"],
            "image_policy": IMAGE_POLICY,
        }

    def status(self):
        if not self.path.exists():
            return self.summary(self.load())
        with self.edit() as state:
            return self.summary(state)

    def validate(self, state, kind, estimate):
        summary = self.summary(state)
        estimate = Decimal(estimate)
        if not estimate.is_finite() or estimate <= 0 or kind not in APPROVAL["max_calls"]:
            raise ValueError("요청 종류와 예상 비용이 올바르지 않습니다.")
        if summary["pending"]:
            raise ValueError("이전 API 요청의 완료·과금 상태를 먼저 확인하세요. API 설정의 '중단·실패 확인'에서 기록할 수 있습니다.")
        if kind != "image" and summary["counts"][kind] >= APPROVAL["max_calls"][kind]:
            raise ValueError("승인된 첫 시험의 요청 횟수를 모두 사용했습니다. 키 교체·재시작으로 한도를 늘리지 않습니다.")
        if kind == "chat" and Decimal(summary["reserved_usd"]) + estimate > Decimal(APPROVAL["budget_usd"]):
            raise ValueError("이전 방식의 유료 API 대화 시험 예산을 넘습니다. 현재 실사용 대화는 구독을 사용합니다.")

    def check(self, kind, estimate):
        self.validate(self.load(), kind, estimate)

    def reserve(self, kind, estimate, job, request_sha256, *, input_scope=None):
        with self.edit() as state:
            self.validate(state, kind, estimate)
            identifier = uuid4().hex
            state["calls"].append({"id": identifier, "kind": kind, "job": job,
                "at": timestamp(), "status": "started", "reserved_usd": money(estimate),
                "request_sha256": request_sha256})
            if kind == "image":
                state["calls"][-1]["policy"] = dict(IMAGE_POLICY)
            if input_scope is not None:
                state["calls"][-1]["input_scope"] = input_scope
            write_json(self.path, state)
            return identifier

    def finish(self, identifier, *, status, usage=None, request_id=None, error_code=None, error_details=None):
        with self.edit() as state:
            call = next(item for item in state["calls"] if item["id"] == identifier)
            call.update(status=status, finished_at=timestamp())
            if usage is not None:
                call["usage"] = usage
            if request_id:
                call["request_id"] = request_id
            if error_code:
                call["error_code"] = error_code
            if error_details:
                call["error_details"] = dict(error_details)
            # 사용량이 적어도 최초 예상 비용을 돌려주지 않는 보수적 누계다.
            write_json(self.path, state)

    def acknowledge(self, actor, evidence):
        record = human_record(actor, evidence)
        with self.edit() as state:
            for call in state["calls"]:
                if call["status"] in {"started", "needs_review"}:
                    call.update(status="reviewed_unknown", human_review=record)
            write_json(self.path, state)

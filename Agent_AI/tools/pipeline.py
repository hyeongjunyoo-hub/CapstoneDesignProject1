"""제작 프로그램의 공통 흐름. 실제 생성·메시 검사는 별도 도구가 담당한다.

표준 라이브러리만 사용한다. 서비스나 검사 합격 기준을 선택하지 않으며,
도구 연결 전에는 네트워크 호출이나 기술 검사 결과를 만들어 내지 않는다.
"""

import argparse
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from storage import snapshot_copy
from uuid import uuid4
from zoneinfo import ZoneInfo
from typing import Protocol


class SafeToolError(RuntimeError):
    """연결부가 인증값·외부 예외 원문을 제거한 사용자 안내만 담는다."""


class GenerationTool(Protocol):
    """선택한 서비스의 연결부. 출력 위치 안에 이미지 1개를 저장해 경로를 반환한다."""
    mode: str
    tool_id: str

    def generate(self, *, prompt: str, output_dir: Path) -> list[Path]: ...


class InspectionTool(Protocol):
    """검사 도구는 관측값과 미확인 항목만 반환하고 팀의 선별을 대신하지 않는다."""
    mode: str
    tool_id: str

    def inspect(self, *, entrypoint: Path) -> dict: ...


LABELS = {
    "draft": "컨셉 초안 준비",
    "concept_review": "컨셉 확인 대기",
    "generation_setup": "생성 도구·사용 범위 확인 대기",
    "generation_ready": "생성 도구 실행 준비",
    "generation_running": "생성 실행 중 또는 중단 상태 — 자동 재실행 금지",
    "generation_failed": "생성 실패 — 사람 확인 필요",
    "image_review": "이미지 사람 선별 대기",
    "external_3d": "사용자의 외부 3D 변환 대기",
    "inspection_ready": "모델 검수 실행 대기",
    "inspection_running": "검수 실행 중 또는 중단 상태",
    "inspection_failed": "검수 실행 실패",
    "team_review": "검수 결과 사람 확인 대기",
    "changes_requested": "팀 수정 요청",
    "handoff_ready": "팀 전달 자료 정리 준비",
    "packaged": "로컬 전달 자료 준비 — 전시 적용 완료 아님",
}


def timestamp():
    return datetime.now(ZoneInfo("Asia/Seoul")).isoformat()


def fingerprint(path):
    path = Path(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def human_record(actor, evidence):
    if not actor.strip() or not evidence.strip():
        raise ValueError("작업자와 확인한 행동의 기록이 필요합니다.")
    return {"actor": actor.strip(), "evidence": evidence.strip(), "at": timestamp()}


class Workflow:
    """입력 프로그램에서 호출하는 상태 관리·도구 실행기. 자체 LLM은 포함하지 않는다."""

    def __init__(self, folder, mode="production"):
        self.folder = Path(folder).resolve()
        if not self.folder.is_dir():
            raise ValueError("먼저 실제 작업 폴더를 만드세요.")
        if mode not in {"production", "demo"}:
            raise ValueError("알 수 없는 실행 모드입니다.")
        self.mode = mode
        self.control = self.folder / "흐름"
        self.control.mkdir(exist_ok=True)

    @contextmanager
    def edit(self):
        # 재실행·동시 실행이 같은 상태를 덮어쓰지 않도록 직렬화한다.
        with (self.control / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state_file = self.control / "state.json"
            if state_file.exists():
                state = json.loads(state_file.read_text(encoding="utf-8"))
                if state["mode"] != self.mode:
                    raise ValueError("모의 작업과 실제 작업의 모드를 바꿀 수 없습니다.")
            else:
                state = {"version": 1, "mode": self.mode, "stage": "draft", "revision": 0,
                         "images": [], "attempts": [], "history": []}
            yield state

    def save(self, state, event, details=None):
        state["history"].append({"at": timestamp(), "event": event, "details": details or {}})
        content = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
        # 임시 파일을 끝까지 기록한 뒤 상태를 교체해 중간 쓰기 상태를 피한다.
        descriptor, name = tempfile.mkstemp(prefix=".state-", dir=self.control)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.control / "state.json")
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def require(self, state, *stages):
        if state["stage"] not in stages:
            raise ValueError(f"현재 단계에서는 실행할 수 없습니다: {LABELS[state['stage']]}")

    def artifact(self, path):
        path = Path(path).resolve()
        if not path.is_relative_to(self.folder) or not path.is_file():
            raise ValueError("작업 폴더 안의 결과 파일이 필요합니다.")
        return {"path": str(path.relative_to(self.folder)), **fingerprint(path)}

    def checked(self, artifact):
        path = (self.folder / artifact["path"]).resolve()
        if not path.is_relative_to(self.folder) or fingerprint(path) != {
            "sha256": artifact["sha256"], "bytes": artifact["bytes"]
        }:
            raise ValueError("기록 이후 결과 파일이 변경됐습니다. 먼저 원본과 이력을 확인하세요.")
        return path

    def status(self):
        with self.edit() as state:
            return {**state, "stage_label": LABELS[state["stage"]],
                    "tool_connection": "연결 상태는 입력 프로그램의 실행 설정에서 확인"}

    def draft(self, prompt, *, source=None):
        if not prompt.strip():
            raise ValueError("비어 있는 생성 지시문은 저장하지 않습니다.")
        with self.edit() as state:
            self.require(state, "draft", "concept_review", "generation_setup", "generation_ready",
                         "generation_failed", "image_review", "changes_requested")
            state["revision"] += 1
            path = self.control / f"prompt_{state['revision']:03d}.txt"
            with path.open("x", encoding="utf-8") as stream:
                stream.write(prompt)
            state.update(prompt=self.artifact(path), images=[], stage="concept_review")
            for key in ("concept_confirmation", "generation_permission", "selected", "model", "report", "report_readable", "material_assessment", "material_assessment_readable", "meshy_request", "movement", "team"):
                state.pop(key, None)
            self.save(state, "draft_saved", {"prompt": state["prompt"], "source": source})

    def reopen_design(self, actor, evidence):
        """사용자 확인 후 새 협의 시작. 기존 활성 연결 전체를 보관하고 원본/시도는 보존한다."""
        record = human_record(actor, evidence)
        with self.edit() as state:
            if state['stage'] in {'generation_running', 'inspection_running'}:
                raise ValueError('진행 중/중단 작업을 먼저 확인하세요. 새 협의를 시작하지 않았습니다.')
            archive = self.control / ('design_history_' + uuid4().hex + '.json')
            archive.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            for key in ('concept_confirmation','generation_permission','selected','model','report',
                        'report_readable','material_assessment','material_assessment_readable','meshy_request','movement','team','prompt'):
                state.pop(key, None)
            state.update(stage='draft', images=[], revision=state['revision'] + 1)
            self.save(state, 'design_reopened', {'archive':self.artifact(archive),'human':record})

    def confirm_concept(self, actor, evidence):
        record = human_record(actor, evidence)
        with self.edit() as state:
            self.require(state, "concept_review")
            self.checked(state["prompt"])
            state.update(concept_confirmation=record, stage="generation_setup")
            self.save(state, "concept_confirmed", record)

    def set_references(self, selections, actor, evidence, *, expected_sources=None):
        from reference_prepare import ReferencePreparation
        with ReferencePreparation(self.folder) as preparation:
            return self._set_prepared_references(selections,actor,evidence,preparation,expected_sources)

    def _set_prepared_references(self,selections,actor,evidence,preparation,expected_sources):
        from references import MAX_REFERENCES
        record = human_record(actor, evidence)
        if len(selections) > MAX_REFERENCES:
            raise ValueError("첫 시험의 참고 이미지는 최대 3장입니다.")
        if expected_sources is not None and len(expected_sources)!=len(selections):
            raise ValueError('참고 선택 확인 정보를 다시 확인하세요.')
        prepared = []
        for index,(source, purpose) in enumerate(selections):
            if not purpose.strip():
                raise ValueError("각 이미지에서 참고할 요소를 설명하세요.")
            item=preparation.prepare(source);image=item['image']
            observed={'source_sha256':item['source_sha256'],'source_bytes':item['source_bytes'],
                      'png_sha256':image['sha256'],'png_bytes':image['bytes']}
            if expected_sources is not None and observed!=expected_sources[index]:
                raise ValueError('확인 후 참고 원본/PNG가 바뀌었습니다. 다시 선택하세요.')
            prepared.append((item,purpose.strip()))
        if len({item['image']['sha256'] for item,_ in prepared}) != len(prepared):
            raise ValueError("같은 참고 파일을 중복 선택하지 마세요.")
        with self.edit() as state:
            self.require(state, "draft", "concept_review", "generation_setup", "generation_ready",
                         "generation_failed", "image_review", "changes_requested")
            current=state.get('references',[])
            consent={"human":record,"recipient":"OpenAI","uses":["chatgpt_subscription_vision","image_api_edit"],
                     'file_hashes':[item['image']['sha256'] for item,_ in prepared]}
            reused=[(r['artifact']['sha256'],r['purpose']) for r in current]==[(p['image']['sha256'],purpose) for p,purpose in prepared]
            if reused:
                for r in current:self.checked(r['artifact'])
                items=[{**r,'source_name':item['source_name'],'source_format':item['source_format'],
                    'source_sha256':item['source_sha256'],'source_bytes':item['source_bytes'],
                    'converted_to_png':item['converted'],'orientation':item['orientation']}
                    for r,(item,_) in zip(current,prepared)]
            else:
                items = []
                folder = self.folder / "참고_원본" / uuid4().hex
                try:
                    for index, (item, purpose) in enumerate(prepared, 1):
                        image=item['image']
                        if item['converted']:target=image['path']
                        else:
                            folder.mkdir(parents=True,exist_ok=True)
                            target = folder / f"reference_{index}.png"
                            snapshot_copy(image['path'],target,expected={k:image[k] for k in ('sha256','bytes')})
                        items.append({"artifact": self.artifact(target), "purpose": purpose,
                            "source_name":item['source_name'],"width":image['width'],"height":image['height'],
                            'source_format':item['source_format'],'source_sha256':item['source_sha256'],
                            'source_bytes':item['source_bytes'],'converted_to_png':item['converted'],
                            'orientation':item['orientation']})
                except BaseException:
                    if folder.exists():shutil.rmtree(folder)
                    raise
            state["revision"] += 1
            state.update(references=items, reference_consent=consent,
                images=[], stage="concept_review" if "prompt" in state else "draft")
            for key in ("concept_confirmation", "generation_permission", "selected", "model", "report", "report_readable", "material_assessment", "material_assessment_readable", "meshy_request", "movement", "team"):
                state.pop(key, None)
            self.save(state, "references_reused" if reused else "references_selected", {"references": items, "consent": state["reference_consent"]})

    @staticmethod
    def reference_scope(state):
        items = state.get("references", [])
        if not items:
            return "saved_prompt_only"
        consent = state.get("reference_consent", {})
        if (consent.get("recipient") != "OpenAI" or consent.get("uses") !=
                ["chatgpt_subscription_vision", "image_api_edit"]
                or consent.get("file_hashes") != [item["artifact"]["sha256"] for item in items]):
            raise ValueError("참고 파일의 외부 전송 확인을 프로그램에서 다시 기록하세요.")
        return {"kind": "saved_prompt_and_selected_references", "references": items, "consent": consent}

    def authorize_generation(self, tool_id, max_attempts, budget_usd, actor, evidence):
        record = human_record(actor, evidence)
        if max_attempts is None and budget_usd is None:
            budget = None
        else:
            try:
                budget = Decimal(str(budget_usd))
            except InvalidOperation:
                raise ValueError("유효한 시험 예산을 기록하세요.") from None
            if not budget.is_finite() or budget <= 0 or type(max_attempts) is not int or max_attempts < 1:
                raise ValueError("예산과 최대 시도 횟수가 명시되어야 합니다.")
        if not tool_id.strip():
            raise ValueError("사용자가 선택한 서비스·모델의 도구 식별자가 필요합니다.")
        with self.edit() as state:
            self.require(state, "generation_setup")
            self.checked(state["prompt"])
            state["generation_permission"] = {"tool_id": tool_id, "max_attempts": max_attempts,
                "budget_usd": str(budget) if budget is not None else None, "human": record, "revision": state["revision"],
                "input_scope": self.reference_scope(state), "automatic_retries": 0}
            state["stage"] = "generation_ready"
            self.save(state, "generation_authorized", state["generation_permission"])

    def remove_generation_limits(self, actor, evidence):
        """후속 사용자 결정을 적용하되 과거 허가·시도·비용 기록은 보존한다."""
        record = human_record(actor, evidence)
        with self.edit() as state:
            permit = state.get("generation_permission")
            if permit is None or (permit["max_attempts"] is None and permit["budget_usd"] is None):
                return
            previous = dict(permit)
            permit.update(max_attempts=None, budget_usd=None, limits_changed_by=record)
            self.save(state, "generation_limits_removed", {"previous": previous, "human": record})

    def validate_tool(self, tool):
        if getattr(tool, "mode", None) != self.mode:
            raise ValueError("실제 작업에는 모의 도구를, 모의 시험에는 실제 도구를 연결할 수 없습니다.")

    def generate(self, tool: GenerationTool):
        self.validate_tool(tool)
        with self.edit() as state:
            self.require(state, "generation_ready")
            permit = state["generation_permission"]
            if permit["tool_id"] != tool.tool_id or permit["revision"] != state["revision"]:
                raise ValueError("확인된 생성 도구·지시문 범위와 다릅니다.")
            scope = self.reference_scope(state)
            if permit["input_scope"] != scope or getattr(tool, "input_scope", "saved_prompt_only") != scope:
                raise ValueError("확인한 참고 파일·생성 도구의 전송 범위와 다릅니다.")
            attempts = [a for a in state["attempts"] if a["revision"] == state["revision"]]
            if permit["max_attempts"] is not None and len(attempts) >= permit["max_attempts"]:
                raise ValueError("확인된 시도 횟수를 모두 사용했습니다.")
            prompt = self.checked(state["prompt"]).read_text(encoding="utf-8")
            from image_catalog import context_of
            attempt = {"id": uuid4().hex, "revision": state["revision"], "status": "started",
                       "source_context": context_of(state)}
            output = self.folder / "이미지_원본" / attempt["id"]
            output.mkdir(parents=True, exist_ok=False)
            state["attempts"].append(attempt)
            state["stage"] = "generation_running"
            self.save(state, "generation_started", dict(attempt))
            try:
                # 연결 도구는 1회만 호출한다. API의 자체 재시도도 연결 시 비활성화해야 한다.
                paths = list(tool.generate(prompt=prompt, output_dir=output))
                if len(paths) != 1:
                    raise ValueError("생성 도구는 요청당 결과 이미지 1개를 반환해야 합니다.")
                path = Path(paths[0]).resolve()
                if not path.is_relative_to(output.resolve()) or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
                    raise ValueError("생성 결과의 위치 또는 형식이 잘못됐습니다.")
                asset = self.artifact(path)
                if not asset["bytes"]:
                    raise ValueError("빈 이미지 결과입니다.")
                state["images"].append(asset)
            except Exception as error:
                # 외부 예외의 원문은 인증값·요청 본문을 포함할 수 있어 저장하지 않는다.
                attempt.update(status="failed", error_type=type(error).__name__)
                state["stage"] = "generation_failed"
                self.save(state, "generation_failed", dict(attempt))
                if isinstance(error, SafeToolError):
                    raise RuntimeError(str(error)) from None
                raise RuntimeError("생성 도구 실행 실패. 자동 재시도하지 않았습니다.") from None
            attempt["status"] = "completed"
            state["stage"] = "image_review"
            self.save(state, "image_ready_for_human", asset)

    def retry_generation(self, actor, evidence):
        record = human_record(actor, evidence)
        with self.edit() as state:
            self.require(state, "generation_failed", "generation_running", "image_review")
            used = sum(a["revision"] == state["revision"] for a in state["attempts"])
            maximum = state["generation_permission"]["max_attempts"]
            if maximum is not None and used >= maximum:
                raise ValueError("남은 실행 횟수가 없습니다. 자동으로 한도를 늘리지 않습니다.")
            if state["stage"] == "generation_running":
                state["attempts"][-1]["status"] = "interrupted_unknown"
            state["stage"] = "generation_ready"
            self.save(state, "human_requested_another_attempt", record)

    def select_image(self, index, actor, evidence):
        record = human_record(actor, evidence)
        with self.edit() as state:
            self.require(state, "image_review")
            if type(index) is not int or not 0 <= index < len(state["images"]):
                raise ValueError("존재하는 후보 번호를 지정하세요.")
            selected = state["images"][index]
            if (selected.get("purpose") == "meshy_input" and selected.get("requested_background") != "opaque"
                    and selected.get("alpha_check", {}).get("status") != "verified"):
                raise ValueError("3D 입력 이미지의 투명 배경을 확인하지 못했습니다. 원본을 보존했고 자동 재생성하지 않습니다.")
            self.checked(selected)
            state.pop("meshy_request", None)
            state.pop("movement", None)
            state.update(selected=selected, image_selection=record, stage="external_3d")
            self.save(state, "human_selected_image", {"image": selected, "human": record})

    def select_historical_image(self, candidate, actor, evidence, *, expected_revision):
        """확인한 과거 후보를 당시 컨셉에 연결하고 현재 상태와 누계를 보존한다."""
        from image_catalog import image_catalog, context_of
        record = human_record(actor, evidence)
        with self.edit() as state:
            self.require(state, 'image_review')
            if state['revision'] != expected_revision:
                raise ValueError('목록을 표시한 뒤 컨셉이 바뀌었습니다. 목록을 다시 열어 선택하세요.')
            if candidate not in image_catalog(self, state) or not candidate['historical']:
                raise ValueError('후보 목록이 바뀌었습니다. 목록을 다시 열어 선택하세요.')
            if candidate['problem']:
                raise ValueError(candidate['problem'])
            selected = candidate['image']; source = candidate['context']
            if (selected.get('purpose') == 'meshy_input' and selected.get('requested_background') != 'opaque'
                    and selected.get('alpha_check', {}).get('status') != 'verified'):
                raise ValueError('투명 배경 확인이 안 된 이전 결과는 선택할 수 없습니다.')
            archive = self.control / ('design_history_' + uuid4().hex + '.json')
            archive.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            for key in ('prompt','references','reference_consent','concept_confirmation','generation_permission',
                        'selected','model','report','report_readable','material_assessment',
                        'material_assessment_readable','meshy_request','movement','team'):
                state.pop(key, None)
            for key in ('prompt','references','reference_consent','concept_confirmation'):
                if key in source:state[key] = source[key]
            state['revision'] += 1
            state['images'] = ([selected['source_image']] if selected.get('source_image') else []) + [selected]
            state.update(selected=selected, image_selection=record, stage='external_3d')
            self.save(state, 'historical_image_selected', {'image':selected, 'human':record,
                'previous_state':self.artifact(archive), 'source_revision':source.get('revision'),
                'active_context':context_of(state), 'images':state['images']})

    def receive_model(self, entrypoint, companions, service, actor, evidence, *, replace_existing=False):
        record = human_record(actor, evidence)
        entrypoint = Path(entrypoint).resolve()
        files = [entrypoint, *(Path(p).resolve() for p in companions)]
        base = entrypoint.parent
        if not service.strip() or len(set(files)) != len(files) or any(
            not p.is_file() or not p.is_relative_to(base) for p in files
        ):
            raise ValueError("서비스 이름과 실제 모델·부속 파일을 명시하세요. 부속 파일은 모델 폴더 안에 있어야 합니다.")
        with self.edit() as state:
            if replace_existing:
                self.require(state, "external_3d", "inspection_ready", "team_review", "changes_requested",
                             "inspection_failed", "handoff_ready", "packaged")
            else:
                self.require(state, "external_3d", "changes_requested", "inspection_failed")
            if replace_existing and state.get('model'):
                previous=state['model']['files']
                previous_base=Path(state['model']['entrypoint']['path']).parent
                old={str(Path(a['path']).relative_to(previous_base)):{k:a[k] for k in ('sha256','bytes')} for a in previous}
                new={str(p.relative_to(base)):fingerprint(p) for p in files}
                if new==old and all(self.checked(a).is_file() for a in previous):
                    self.save(state,'model_registration_reused',{'human':record,'files_unchanged':True})
                    return {'reused':True}
            folder = self.folder / "반환모델_원본" / uuid4().hex
            folder.mkdir(parents=True)
            artifacts = []
            for source in files:
                target = folder / source.relative_to(base)
                target.parent.mkdir(parents=True, exist_ok=True)
                snapshot_copy(source, target)
                artifacts.append(self.artifact(target))
            if replace_existing and state.get('model'):
                old={key:state[key] for key in ('model','report','report_readable','material_assessment',
                                               'material_assessment_readable','team') if key in state}
                state.setdefault('model_history',[]).append({'previous':old,'replacement_record':record})
            state.update(model={"entrypoint": artifacts[0], "files": artifacts,
                                "service": service, "received": record}, stage="inspection_ready")
            state.pop("report", None)
            state.pop("report_readable", None)
            state.pop("material_assessment", None)
            state.pop("material_assessment_readable", None)
            state.pop("team", None)
            self.save(state, "model_originals_preserved", state["model"])

    def inspect(self, tool: InspectionTool):
        self.validate_tool(tool)
        with self.edit() as state:
            self.require(state, "inspection_ready", "inspection_failed", "inspection_running")
            for asset in state["model"]["files"]:
                self.checked(asset)
            entrypoint = self.checked(state["model"]["entrypoint"])
            state.pop("material_assessment", None)
            state.pop("material_assessment_readable", None)
            state["stage"] = "inspection_running"
            self.save(state, "inspection_started", {"tool_id": tool.tool_id})
            try:
                result = tool.inspect(entrypoint=entrypoint)
                if not isinstance(result, dict) or not isinstance(result.get("observations"), dict) or not isinstance(result.get("unverified"), list):
                    raise ValueError("검수 결과 형식을 확인하세요.")
                result = {"tool_id": tool.tool_id, "mode": self.mode, "observations": result["observations"],
                          "unverified": result["unverified"], "decision": "사람 확인 필요"}
                path = self.folder / "검수" / f"report_{uuid4().hex}.json"
                path.parent.mkdir(exist_ok=True)
                with path.open("x", encoding="utf-8") as stream:
                    json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
                state["report"] = self.artifact(path)
            except Exception as error:
                state["stage"] = "inspection_failed"
                self.save(state, "inspection_failed", {"error_type": type(error).__name__})
                if isinstance(error, SafeToolError):
                    raise RuntimeError(str(error)) from None
                raise RuntimeError("검수 도구 실행 실패. 합격·탈락으로 판정하지 않았습니다.") from None
            state["stage"] = "team_review"
            self.save(state, "inspection_requires_human", state["report"])

    def team_review(self, decision, actor, evidence):
        record = human_record(actor, evidence)
        if decision not in {"prepare_handoff", "changes_requested"}:
            raise ValueError("팀 전달 준비 또는 수정 요청을 명시하세요.")
        with self.edit() as state:
            self.require(state, "team_review")
            self.checked(state["report"])
            state.update(team={"decision": decision, **record},
                         stage="handoff_ready" if decision == "prepare_handoff" else "changes_requested")
            self.save(state, "team_review_recorded", state["team"])

    def handoff(self):
        with self.edit() as state:
            self.require(state, "handoff_ready")
            assets = [state["selected"], state["prompt"], state["report"], *state["model"]["files"]]
            if state.get("report_readable"):
                assets.append(state["report_readable"])
            for key in ("material_assessment", "material_assessment_readable"):
                if state.get(key):
                    assets.append(state[key])
            if state.get("meshy_request"):
                assets.extend(state["meshy_request"].values())
            for asset in assets:
                self.checked(asset)
            folder = self.folder / "팀전달" / uuid4().hex
            folder.mkdir(parents=True)
            for asset in assets:
                source = self.checked(asset)
                target = folder / asset["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                snapshot_copy(source, target)
            summary = {"mode": self.mode, "team_review": state["team"], "artifacts": assets,
                       "generation_tool": state["generation_permission"]["tool_id"],
                       "image_selection": state["image_selection"],
                       "model_source": {"service": state["model"]["service"], "received": state["model"]["received"]},
                       "limitations": ["원본 보존용 전달 묶음", "리깅·유영·언리얼 적용·성능 검증을 뜻하지 않음",
                                       "검수 보고서의 미확인 항목과 팀 수정 의견을 함께 확인할 것"]}
            with (folder / "전달기록.json").open("x", encoding="utf-8") as stream:
                json.dump(summary, stream, ensure_ascii=False, indent=2)
            state.update(package=str(folder.relative_to(self.folder)), stage="packaged")
            self.save(state, "local_handoff_package_prepared", summary)
            return folder


def main():
    parser = argparse.ArgumentParser(description="Codex 제작 흐름 — 실제 API는 아직 미연결")
    parser.add_argument("identifier")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    draft = commands.add_parser("draft")
    draft.add_argument("--prompt-file", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", args.identifier):
        parser.error("유효한 작업 식별자가 필요합니다.")
    base = Path(__file__).resolve().parents[1] / "작업"
    folder = (base / args.identifier).resolve()
    if not folder.is_relative_to(base.resolve()):
        parser.error("작업 폴더 안의 경로가 필요합니다.")
    try:
        flow = Workflow(folder)
        if args.command == "draft":
            flow.draft(args.prompt_file.read_text(encoding="utf-8"))
        print(json.dumps(flow.status(), ensure_ascii=False, indent=2))
    except (ValueError, OSError, RuntimeError) as error:
        parser.exit(1, f"작업 중단: {error}\n")


if __name__ == "__main__":
    main()

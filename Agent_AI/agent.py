"""VS Code 터미널에서 실행하는 생물 제작 Agent. 승인된 첫 OpenAI 시험을 연결한다."""

from pathlib import Path
import os
import json
import math
import re
import shlex
import subprocess
import sys

# 기존 실행 명령을 유지하면서 프로젝트 전용 의존성 환경을 사용한다.
_VENV = Path(__file__).resolve().parent / ".venv/bin/python"
if __name__ == "__main__" and _VENV.exists() and Path(sys.prefix).resolve() != _VENV.parent.parent.resolve():
    os.execv(str(_VENV), [str(_VENV), "-B", str(Path(__file__).resolve()), *sys.argv[1:]])

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
from pipeline import Workflow
from workspace import initialize, list_work
from credentials import Credentials, read_hidden_key
from concept import ConceptSession
from openai_client import OpenAIClient, OpenAIImageTool, reject_secret
from trial import APPROVAL, IMAGE_POLICY, TrialBudget
from subscription import ChatGPTLogin, SubscriptionClient
from references import MAX_REFERENCES
from reference_prepare import ReferencePreparation, EXTENSIONS as REFERENCE_EXTENSIONS
from material_export import default_settings, export_bundle, builder as material_builder
from keychain import KeychainError, system_keychain
from modeling import ModelingImageTool, SHAPE_PROMPT, generate_modeling_input
from pipeline import human_record
from mesh_inspection import LocalMeshInspector, save_readable_report
from material_assessment import save_material_assessment, READY
from meshy_request import save_meshy_request
from concept_material import concept_sources, discover_meshy_maps, folder_model_binding, export_concept_bundle, builder as concept_material_builder
from blender_console import prepare_interactive, latest_result, standalone as blender_standalone
from blender_prepare import checked_result
from work_layout import choose_work, current_result
from prepared_material import has_prepared_material, prepared_sources, export_prepared_bundle
from local_workflow import discover_model_inputs, local_intent, next_step
from guided_workflow import next_action, checked_delivery, card
from terminal_input import enable_editing, read_line, clean_line
from movement import current_movement, generate_movement
from image_catalog import image_catalog
from blender_recovery import recovery_interactive
from confirmed_console import confirmed_menu
from asset_layout import reference_library


ROOT = Path(__file__).resolve().parent


def local_file_path(value, *, allow_directory=False):
    """실제 파일 경로와 터미널에서 붙인 따옴표·이스케이프를 받는다."""
    value = value.strip()
    if not value:
        raise ValueError("파일의 전체 경로를 입력하세요.")
    direct = Path(value).expanduser()
    if direct.is_file() or (allow_directory and direct.is_dir()):
        return direct
    try:
        parts = shlex.split(value)
    except ValueError:
        parts = []
    if len(parts) == 1:
        decoded = Path(parts[0]).expanduser()
        if decoded.is_file() or (allow_directory and decoded.is_dir()):
            return decoded
    raise ValueError(f"파일을 찾을 수 없습니다: {value}\nFinder에서 실제 파일을 선택하고 Option+Command+C로 전체 경로를 복사해 다시 입력하세요.")


class ConsoleApp:
    def __init__(self, root=ROOT, read=None, write=print, generation_tool=None,
                 inspection_tool=None, mode="production", credentials=None,
                 secret_read=read_hidden_key, api_client=None, subscription_client=None, login=None,
                 key_store=None, startup_connect=False, simple_ui=True):
        self.root = Path(root).resolve()
        if read is None:
            enable_editing()
        self.read = read if read is not None else read_line
        self.write = write
        self.generation_tool = generation_tool
        self.inspection_tool = inspection_tool
        if self.inspection_tool is None and mode == "production":
            self.inspection_tool = LocalMeshInspector()
        self.mode = mode
        self.credentials = Credentials() if credentials is None else credentials
        self.secret_read = secret_read
        self.key_store = key_store
        self.startup_connect = startup_connect
        self.actor_name = None
        self.guide_seen = set()
        self.simple_mode = False
        self.simple_ui = simple_ui
        self.login = login if login is not None else ChatGPTLogin(self.root)
        self.subscription_client = subscription_client
        if mode == "production" and self.subscription_client is None:
            self.subscription_client = SubscriptionClient(self.root, self.login.credentials)
        if self.subscription_client is not None and self.subscription_client.mode != mode:
            raise ValueError("구독 대화와 작업의 실행 모드가 다릅니다.")
        if mode == "production" and not getattr(self.subscription_client, "subscription", False):
            raise ValueError("실사용 대화에는 구독 연결만 사용할 수 있습니다. API 대화로 대체하지 않습니다.")
        if api_client is not None and (api_client.mode != mode or api_client.credentials is not self.credentials):
            raise ValueError("API 연결·키·작업 모드를 일치시키세요.")
        self.api_client = api_client
        if self.api_client is None and mode == "production":
            self.api_client = OpenAIClient(self.credentials, TrialBudget(self.root, mode=mode))
        if self.generation_tool is None and self.api_client is not None:
            self.generation_tool = OpenAIImageTool(self.api_client)

    def ask(self, question):
        while True:
            try:return clean_line(self.read(question + " ")).strip()
            except ValueError as error:self.write(str(error))

    def human(self, action):
        """직접 고른 행동을 기록하고 별도 사유·팀 의견 입력은 받지 않는다."""
        actor = self.actor_name
        if actor:
            self.write(f"확인자: {actor} (변경: 6 설정·기록 → 9 작업자 이름)")
        else:
            actor = self.ask("확인한 사람의 이름 (이번 실행에서 한 번 입력):")
        evidence = "프로그램에서 선택·확인: " + action
        if not actor:
            raise ValueError("작업자 이름을 입력하세요. 저장하지 않았습니다.")
        reject_secret(actor + "\n" + evidence, self.credentials)
        reject_secret(actor + "\n" + evidence, self.login.credentials)
        self.actor_name = actor
        return actor, evidence

    def operator_settings(self):
        self.write(f"현재 작업자: {self.actor_name or '아직 입력하지 않음'}")
        actor = self.ask("작업자 이름 입력·변경 (Enter는 취소):")
        if not actor:
            return
        reject_secret(actor, self.credentials)
        reject_secret(actor, self.login.credentials)
        self.actor_name = actor
        self.write(f"이번 실행의 작업자 이름을 {actor}(으)로 설정했습니다. 이전 기록의 이름은 유지합니다.")

    def subscription_settings(self):
        self.write("대화는 ChatGPT 구독 사용 한도에 포함되고 이미지는 별도 API 요금입니다. 유료 API 대화로 전환하지 않습니다.")
        self.write("로그인 인증값은 실행 중 메모리에만 둡니다. 재실행·로그인 만료 후에는 다시 로그인합니다.")
        self.write("1 Continue with ChatGPT — 구독 로그인  2 이번 실행에서 로그아웃  0 돌아가기")
        action = self.ask("선택:")
        if action == "1":
            if self.mode != "production":
                self.write("모의 실행에서는 실제 브라우저 로그인을 열지 않습니다.")
                return
            try:
                self.login.sign_in(self.read, self.write)
            except KeyboardInterrupt:
                self.write("로그인을 취소했습니다. 기존 API 키와 작업 기록은 유지합니다.")
        elif action == "2":
            self.login.credentials.clear()
            self.write("이번 실행의 구독 인증값을 지웠습니다. ChatGPT 계정의 앱 권한 폐기는 계정 설정에서 할 수 있습니다.")
        elif action != "0":
            self.write("메뉴의 번호를 입력하세요.")

    def choose_references(self, flow):
        with ReferencePreparation(flow.folder) as preparation:
            return self._choose_prepared_references(flow,preparation)

    def _choose_prepared_references(self,flow,preparation):
        self.write("형태·무늬·색상·발광 느낌을 참고할 PNG/JPG/JPEG를 최대 3장 선택합니다. 선택하지 않은 파일은 보내지 않습니다.")
        self.write("JPEG는 원본을 보존하고 PNG 사본을 자동 준비·재사용합니다. 원본과 PNG는 장당 4MB·4메가픽셀 이내이며 자동 축소하지 않습니다.")
        directory=reference_library(self.root)
        candidates = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in REFERENCE_EXTENSIONS) if directory.is_dir() else []
        candidates += sorted(p for p in flow.folder.glob("이미지_원본/*/*") if p.is_file() and p.suffix.lower() in REFERENCE_EXTENSIONS)
        candidates += sorted(p for p in flow.folder.glob("3D입력_원본/*/*") if p.is_file() and p.suffix.lower() in REFERENCE_EXTENSIONS)
        candidates = [p for p in candidates if not p.name.lower().startswith("ref_image_")]
        for index, path in enumerate(candidates, 1):
            self.write(f"{index}. {path}")
        self.write("직접 경로를 넣으려면 '경로', 선택을 해제하려면 '해제', 취소는 Enter입니다.")
        choice = self.ask("이미지 번호(예: 1,3):")
        if not choice:
            return
        paths = [];previews={};seen=set()
        if choice == "경로":
            self.write("참고 PNG/JPG/JPEG의 전체 경로를 한 줄씩 입력하고 끝나면 Enter를 누르세요.")
            while value := self.ask("이미지 경로:"):
                try:
                    path = local_file_path(value)
                    item=preparation.prepare(path)
                except (ValueError,OSError) as error:
                    self.write('이 경로는 추가하지 않았습니다: '+str(error))
                    self.write('올바른 PNG/JPG/JPEG 경로를 다시 입력하거나 Enter로 입력을 마치세요.')
                    continue
                if item['image']['sha256'] in seen:
                    self.write('이미 추가한 파일입니다. 한 번만 선택합니다.')
                    continue
                seen.add(item['image']['sha256']);paths.append(path);previews[path.resolve()]=item
                self.write('이미지 형식·크기 확인 완료: '+str(path))
                if len(paths) >= MAX_REFERENCES:
                    break
            if not paths:
                self.write('추가한 유효 이미지가 없어 기존 참고 선택을 유지했습니다.')
                return
        elif choice != "해제":
            try:
                indices = [int(part.strip()) - 1 for part in choice.split(",")]
                if not 1 <= len(indices) <= MAX_REFERENCES or len(set(indices)) != len(indices) or any(not 0 <= i < len(candidates) for i in indices):
                    raise ValueError
                paths = [candidates[i] for i in indices]
            except ValueError:
                raise ValueError("표시된 번호 중 최대 3개를 쉼표로 구분해 입력하세요.") from None
        selections = [];expected=[];seen=set()
        for path in paths:
            try:item=previews.get(path.resolve()) or preparation.prepare(path)
            except (ValueError,OSError) as error:
                self.write(f'{path.name}: 선택하지 않았습니다. {error}');continue
            image=item['image']
            if image['sha256'] in seen:
                self.write('이미 추가한 파일입니다. 한 번만 선택합니다.');continue
            seen.add(image['sha256'])
            self.write(f"선택: {item['source_name']} / {image['width']}×{image['height']} / 전송할 PNG {image['bytes']}바이트")
            if item['converted']:
                self.write('원본 '+item['source_format']+' 보존 · PNG 사본 '+('재사용' if item['reused'] else '자동 준비')+' · 원본 파일은 전송하지 않습니다.')
            purpose = self.ask("이 파일에서 참고할 요소와 피할 요소(형태·무늬·색·재질·발광 등):")
            reject_secret(purpose, self.credentials)
            reject_secret(purpose, self.login.credentials)
            selections.append((item['source_path'], purpose))
            expected.append({'source_sha256':item['source_sha256'],'source_bytes':item['source_bytes'],
                             'png_sha256':image['sha256'],'png_bytes':image['bytes']})
        if choice!='해제' and not selections:
            self.write('유효한 참고 이미지가 없어 기존 선택을 유지했습니다.');return
        if selections:
            self.write("전송 대상: 선택·확인한 PNG 데이터와 설명만 OpenAI의 구독 대화·이미지 생성 API에 보냅니다. JPEG는 준비된 PNG 사본을 사용합니다.")
            self.write("파인튜닝·학습을 실행하지 않습니다. 이미지 API는 입력 비용이 별도로 들며 요청당 예상 $0.50을 예약 기록합니다.")
        self.write("선택을 바꾸면 이전 파일은 보존하고 컨셉 확인·생성 승인을 다시 받습니다. 지금은 외부 전송하지 않습니다.")
        if self.yes("위 파일·용도의 외부 전송 범위를 확인하고 선택을 저장할까요?"):
            flow.set_references(selections, *self.human("표시된 참고 파일·용도의 외부 전송 범위 확인"),expected_sources=expected)
            self.write("참고 선택과 확인을 로컬에 저장했습니다. 실제 대화·생성 요청을 할 때 선택한 파일만 전송합니다.")

    def yes(self, question):
        return self.ask(question + " 계속하려면 '확인', 돌아가려면 Enter:") == "확인"

    def api_settings(self):
        while True:
            verification = "현재 키로 API 응답 수신 이력 있음" if self.credentials.verified else "유효성 확인 전"
            status = (f"등록됨 ({self.credentials.source}, {verification})"
                      if self.credentials.registered else "미등록")
            self.write(f"\nOpenAI API 키: {status}")
            self.write("ChatGPT 구독과 API 사용료는 별도입니다. API 키 발급: https://platform.openai.com/api-keys")
            self.write("키는 숨겨 입력합니다. 코드·일반 파일에는 넣지 않으며, 5번으로 이 Mac 키체인에 기억할 수 있습니다.")
            self.write("종료 시 메모리만 지우고 키체인에 저장한 키는 유지합니다. ChatGPT 구독 로그인은 별개입니다.")
            self.write("1 키 입력·교체  2 이번 실행의 키 지우기  3 사용 현황  4 중단·실패 확인  0 돌아가기")
            self.write("5 API 키를 이 Mac에 기억·교체  6 이 Mac에 저장한 키 삭제")
            action = self.ask("선택:")
            if action == "0":
                return
            if action == "1":
                value = self.secret_read("API 키 (입력은 보이지 않습니다, Enter 취소): ")
                if not value.strip():
                    self.write("입력을 취소했습니다. 기존 설정을 유지합니다.")
                    continue
                self.credentials.set_key(value)
                self.write("이번 실행에서 사용할 키를 등록했습니다. 외부 확인 요청이나 유료 호출은 하지 않았습니다.")
                self.write("다음 실행에도 기억하거나 저장된 팀 키를 교체하려면 5번을 선택하세요.")
            elif action == "2":
                self.credentials.clear()
                self.write("이번 실행의 키를 지웠습니다. 저장 키가 있으면 다음 실행 때 다시 불러옵니다. 영구 삭제는 6번입니다.")
            elif action == "5":
                if self.key_store is None:
                    self.write("이 실행에는 Mac 키체인이 연결되지 않았습니다. 실제 Mac에서 기존 실행 명령으로 시작하세요.")
                    continue
                # 기존 키가 있어도 새 팀 키를 한 번에 입력·저장할 수 있다. Enter는 현재 키 사용이다.
                value = self.secret_read("기억할 API 키 (숨김 입력, Enter는 현재 키 사용): ")
                if value.strip():
                    self.credentials.set_key(value)
                if not self.credentials.registered:
                    self.write("입력한 키가 없어 저장하지 않았습니다.")
                    continue
                self.credentials.remember(self.key_store)
                self.write("이 Mac 키체인에 저장했습니다. 다음 실행부터 자동으로 불러옵니다. 외부 확인 요청이나 유료 호출은 하지 않았습니다.")
            elif action == "6":
                if self.key_store is None:
                    self.write("이 실행에는 Mac 키체인이 연결되지 않았습니다.")
                    continue
                self.key_store.delete()
                self.credentials.clear()
                self.write("이 Agent의 Mac 저장 키와 현재 실행의 키를 지웠습니다. OpenAI 계정의 키 자체를 폐기한 것은 아닙니다.")
            elif action == "3":
                self.trial_status()
            elif action == "4":
                self.review_api_failure()
            else:
                self.write("메뉴의 번호를 입력하세요.")

    def review_api_failure(self):
        self.trial_status()
        if self.api_client is None or not self.api_client.budget.status()["pending"]:
            self.write("확인이 필요한 중단·실패 요청이 없습니다.")
            return None
        self.write("이전 요청은 아직 확인 완료로 기록되지 않았습니다. 확인 화면을 보는 것만으로는 해제되지 않습니다.")
        self.write("OpenAI API 사용 내역에서 이전 요청의 완료·과금 여부를 확인하세요: https://platform.openai.com/usage")
        self.write("기존 사용 횟수·비용 이력은 그대로 남습니다. 새 이미지 요청은 마지막에 따로 확인합니다.")
        if not self.yes("실제 사용 내역을 확인했고 추가 요청을 준비할까요?"):
            self.write("확인을 마치지 않아 새 요청을 보내지 않았습니다. 이미지 만들기에서 다시 진행할 수 있습니다.")
            return None
        record = self.human("이전 API 요청의 사용 내역 확인 완료를 선택")
        self.api_client.budget.acknowledge(*record)
        self.write("이전 실패 확인을 저장했습니다. 아직 새 이미지 요청은 보내지 않았습니다.")
        return record

    def trial_status(self):
        if self.api_client is None:
            self.write("이 실행에는 실제 API 연결이 없습니다.")
            return
        status = self.api_client.budget.status()
        self.write(f"이미지 누적 요청: {status['counts']['image']}회 (실패 포함). 횟수·예상 비용 차단 없음.")
        if status["counts"]["chat"]:
            self.write(f"이전 방식의 유료 대화 {status['counts']['chat']}회도 비용 누계에 포함됩니다. 현재 대화는 구독을 사용합니다.")
        self.write(f"프로그램의 예상·예약 비용 누계: ${status['reserved_usd']}, 자동 재시도 0회")
        self.write("실제 청구 금액·서버 청구 상한은 아닙니다. 키 교체·재시작·다른 작업에도 누계가 유지됩니다.")
        if status["pending"]:
            self.write("중단·실패한 요청의 완료·과금 상태 확인 전에는 새 요청을 차단합니다.")
        for call in status["calls"][-3:]:
            self.write(f"- {call['job']} / {call['kind']} / {call['status']} / 예상 ${call['reserved_usd']}")
            if "error_code" in call:
                self.write(f"  오류 분류: {call['error_code']}")
            if call.get("error_details"):
                self.write("  서버 진단: " + ", ".join(f"{k}={v}" for k, v in call["error_details"].items()))
            if call.get("usage"):
                self.write(f"  API가 보고한 사용량: {call['usage']}")

    def chat(self, flow, *, guided=False):
        client = self.subscription_client if self.mode == "production" or self.subscription_client is not None else self.api_client
        if client is None:
            self.write("이 실행에는 AI 대화가 연결되지 않았습니다.")
            return
        subscription = getattr(client, "subscription", False)
        if subscription and not client.credentials.registered:
            self.write("대화에 사용할 ChatGPT 구독 로그인이 필요합니다. API 키 등록과는 별도입니다.")
            if self.yes("이 프로그램에서 공식 ChatGPT 구독 로그인 메뉴를 열까요?"):
                self.subscription_settings()
            if not client.credentials.registered:
                self.write("구독 로그인 전이므로 대화 요청을 하지 않았습니다. 기존 유료 API 대화로 대체하지 않습니다.")
                return
        client.credentials.api_key()
        self.write("AI와 형태·무늬·색상·발광 느낌을 함께 상의합니다. 글을 입력하고 Enter를 누르면 대화를 요청합니다.")
        self.write("구독 사용 한도가 적용되며 이미지 생성은 별도 API 확인이 필요합니다." if subscription else "모의 API 대화 시험입니다.")
        self.write("전송: 입력한 글·현재 지시문·이전 대화·프로그램 안에서 전송 확인한 참고 이미지만.")
        self.write("원하는 모습을 평소 말로 입력하세요. 명령어를 외울 필요는 없습니다.")
        self.write("1 참고 이미지 변경  2 이 컨셉으로 확정  3 이미지 만들기  4 다음 단계  5 대화 기록  6 이전 대화 제외  0 돌아가기")
        self.write("Enter 전 지운 글은 저장·전송하지 않습니다. Ctrl+U는 현재 입력 줄 지우기입니다.")
        session = ConceptSession(flow, client)
        previous = session.load()["turns"]
        if previous and previous[-1]["status"] == "failed":
            self.write("이전 실패 질문은 보존돼 있습니다. /재전송으로 내용을 확인하고 새 요청 1회를 보낼 수 있습니다.")
        self.show_next_action(flow)
        while True:
            if not subscription:
                self.trial_status()
            text = self.ask("나:")
            if text in {"/돌아가기","0"}:
                return
            if text == '4' or (self.simple_mode and text in {'7','/다음','다음','다음 단계','다음단계'}):
                if guided:return 'next'
                return self.simple_work(flow)
            if text in {'7','/다음','다음','다음 단계','다음단계'}:
                if guided:return 'next'
                return self.guided_work(flow)
            if text == "/기록":
                self.chat_history(flow)
                continue
            if text == '5':
                self.chat_history(flow);continue
            if text == '6':
                self.reset_chat(flow);continue
            if text in {'1','2','3'}:
                {'1':self.simple_references,'2':self.confirm_ai_concept,'3':self.generate}[text](flow)
                self.show_next_action(flow)
                if guided and text == '2' and flow.status().get('concept_confirmation'):return 'next'
                continue
            if text == "/재전송":
                text = session.retryable_question()
                self.write("다시 보낼 질문: " + text)
                self.write("추가 대화 1회를 요청합니다. 이전 실패 이력·사용량은 유지하고 이미지 API는 호출하지 않습니다.")
                if not self.yes("이 질문을 다시 요청할까요?"):
                    continue
            actions = {"/참고": self.choose_references, "/초안": self.adopt_ai_prompt,
                       "/확정": self.confirm_concept, "/생성": self.image_menu,
                       "/3D": self.modeling_image, "/선택": self.select_image,
                       "/메시": self.meshy_request, "/meshy": self.meshy_request,
                       "/메시수정": self.edit_meshy_request,
                       "/설명문": self.prompt, "/움직임": self.movement,
                       "/정리": self.prepare_blender, "/리메시": self.prepare_blender,
                       "/블렌더": self.prepare_blender, "메시 정리해줘": self.prepare_blender,
                       "메시 정리": self.prepare_blender, "리메시해줘": self.prepare_blender,
                       "블렌더로 정리해줘": self.prepare_blender,
                       "/머티리얼": self.export_material}
            if text in actions:
                actions[text](flow)
                self.show_next_action(flow)
                continue
            if not text:
                continue
            if self.local_chat_request(text,flow):
                self.show_next_action(flow)
                continue
            if text.startswith('/'):
                self.write('알 수 없는 명령이라 AI에 보내지 않았습니다. 1 참고 변경 · 2 컨셉 확정 · 4 다음 단계 · 0 돌아가기를 선택하거나 평소 말로 입력하세요.')
                continue
            reject_secret(text, self.credentials)
            self.write("AI 답변을 기다립니다. 중단하면 자동 재호출하지 않습니다.")
            turn = session.ask(text)
            self.write("\nAgent: " + turn["answer"]["reply"])
            if turn.get("response_mode") == "text_only":
                self.write("일반 글 답변으로 표시했습니다. 자동 지시문 초안은 없으며 컨셉 확정·이미지 생성은 하지 않았습니다.")
            for question in turn["answer"]["questions"]:
                self.write("확인할 점: " + question)
            if turn["answer"]["draft_prompt"].strip():
                self.write("컨셉 제안을 준비했습니다. 2를 누르면 내용을 확인하고 확정할 수 있습니다. 초안 저장도 함께 처리합니다.")
            self.write("1 참고 변경  2 컨셉 확정  4 다음 단계  0 돌아가기 / 계속 상의하려면 글을 입력하세요.")
            self.show_next_action(flow)

    def guidance(self,flow):
        try:return next_action(flow,self.guide_seen)
        except (ValueError,OSError,KeyError,TypeError) as error:
            return card(5,'files','작업 파일·기록 확인','현재 자료를 확인해야 합니다: '+str(error))

    def show_next_action(self,flow):
        guide=self.guidance(flow)
        if self.simple_mode:
            self.write('다음: 4 입력 → 제작 순서로 이어가기 / 0 돌아가기')
            return
        self.write(f"현재 {guide['phase']}/7: {guide['title']} — {guide['why']}")
        self.write(f"[추천] 7 입력 → {guide['label']} / 0 돌아가기")

    def reset_chat(self, flow):
        if self.yes('이전 대화를 이후 AI 요청에서 제외할까요? 기록과 현재 컨셉·이미지는 보존합니다.'):
            ConceptSession(flow).reset_context()
            self.write('새 대화 구간을 시작합니다. 현재 컨셉·참고 이미지는 유지하며 과거 대화는 기록에서만 볼 수 있습니다.')

    def simple_references(self, flow):
        if not flow.status().get('references'):
            self.write('1 참고 이미지 선택  2 참고 없이 시작  0 취소')
            choice = self.ask('선택:')
            if choice == '2':
                with flow.edit() as state:
                    state['reference_choice'] = 'without_references'
                    flow.save(state,'references_skipped_by_user')
                return
            if choice != '1':return
        before = flow.status()['revision']
        self.choose_references(flow)
        if flow.status()['revision'] != before:
            ConceptSession(flow).reset_context()
            self.write('바뀐 참고 자료로 새 협의를 시작합니다. 이전 대화는 보존하되 AI 요청에서 제외합니다.')

    def confirm_ai_concept(self, flow):
        session = ConceptSession(flow)
        try:turn = session.latest_draft()
        except ValueError:
            return self.confirm_concept(flow)
        self.write('컨셉 제안:\n' + turn['answer']['reply'])
        self.write('이미지 생성에 사용할 설명문:\n' + turn['answer']['draft_prompt'])
        for item in flow.status().get('references',[]):
            self.write('사용할 참고: '+item['source_name']+' / '+item['purpose'])
        if not self.yes('이 방향으로 컨셉을 확정할까요? 설명문 저장을 함께 처리하며 아직 이미지는 생성하지 않습니다.'):
            return
        record = self.human('AI 컨셉 제안·참고 확인 및 컨셉 확정')
        session.adopt()
        flow.confirm_concept(*record)
        self.write('컨셉을 저장·확정했습니다. 다음은 비용을 확인하고 이미지 1장 만들기입니다.')

    def movement(self, flow):
        item = current_movement(flow)
        if item is None:
            client = self.subscription_client
            if client is None or not client.credentials.registered:
                self.write('움직임 제안에 사용할 구독 로그인이 필요합니다. 이미지 API로 대체하지 않습니다.')
                return
            self.write('확정 설명문으로 AI 움직임 특성을 1회 제안·저장합니다. 구독 대화를 사용하며 이미지 생성 API는 호출하지 않습니다.')
            self.write('생성 이미지 직접 분석이 아닌 컨셉 설명문 기반 제안입니다. 실패해도 자동 재시도하지 않습니다.')
            item = generate_movement(flow, client)
        self.write(flow.checked(item['text']).read_text(encoding='utf-8'))
        self.write('저장 위치: '+str(flow.checked(item['text'])))

    def recover_blender(self, flow):
        return recovery_interactive(flow,read=self.read,write=self.write,human=self.human)

    def simple_guide(self, flow):
        state = flow.status()
        if not state.get('references') and not state.get('reference_choice') and not state.get('prompt') and not state.get('images'):
            return {'action':'references','label':'레퍼런스 이미지 입력','why':'참고할 이미지를 선택하거나 참고 없이 시작할 수 있습니다.'}
        guide = self.guidance(flow)
        if guide['action'] in {'adopt','confirm'}:
            return {**guide,'action':'confirm_ai','label':'컨셉 확정','why':'설명문 저장과 컨셉 확인을 한 화면에서 처리합니다.'}
        if state.get('selected') and not state.get('model'):
            if current_movement(flow) is None:
                return {'action':'movement','label':'생물 움직임 특성 자동 제안·저장','why':'선택한 생물의 컨셉에 맞는 간단한 동작 설명을 AI가 작성합니다.'}
            if not state.get('meshy_request'):
                return {'action':'meshy','label':'3D 생성 프롬프트 작성','why':'선택 이미지와 함께 Meshy에 붙여 넣을 요청문을 준비합니다.'}
        return guide

    def change_design(self, flow):
        self.write('1 레퍼런스 이미지 변경  2 컨셉 수정·변경  3 이전 대화만 제외  4 움직임 특성 보기  0 돌아가기')
        choice = self.ask('선택:')
        if choice in {'1','2'}:
            self.write('기존 원본·모델·검수·시도 기록은 보존하고 새 컨셉을 협의합니다. 현재 모델/이미지는 새 컨셉에서 다시 선택해야 합니다.')
            if not self.yes('이 개체에서 새 협의를 시작할까요?'):return
            flow.reopen_design(*self.human('기존 제작 이력을 보존하고 새 협의 시작'))
            ConceptSession(flow).reset_context()
            if choice == '1':self.simple_references(flow)
            else:self.chat(flow,guided=True)
        elif choice == '3':self.reset_chat(flow)
        elif choice == '4':self.movement(flow)

    def simple_work(self, flow):
        previous = self.simple_mode
        self.simple_mode = True
        try:
            while True:
                try:guide = self.simple_guide(flow)
                except (ValueError,OSError,KeyError,TypeError) as error:
                    guide = {'action':'files','label':'파일·기록 확인','why':str(error)}
                self.write('\n작업: '+flow.folder.name+' / '+flow.status()['stage_label'])
                self.write('참고 이미지 → 컨셉 협의·확정 → 이미지 생성·선택 → 움직임 특성 → 3D 요청문 → 외부 모델 → Blender → 검수 → 언리얼 ZIP')
                self.write('다음: '+guide['label']+' — '+guide['why'])
                self.write('1 다음 단계 진행  2 참고·컨셉 변경  3 작업 폴더 열기  4 고급·설정  0 작업 목록')
                choice = self.ask('선택 (Enter=돌아가기):')
                if choice in {'','0'}:return
                try:
                    if choice == '2':self.change_design(flow);continue
                    if choice == '3':self.open_result_folder(flow);continue
                    if choice == '4':self.work_menu(flow);continue
                    if choice != '1':
                        self.write('표시된 번호를 입력하세요.');continue
                    action = guide['action']
                    actions = {'chat':lambda f:self.chat(f,guided=True), 'confirm_ai':self.confirm_ai_concept,
                               'recover':self.recover_blender,
                               'references':self.simple_references,'movement':self.movement,'generate':self.generate,
                               'select':self.select_image,'meshy':self.meshy_request,
                               'blender':self.prepare_blender,'model_input':self.prepare_blender,
                               'review_blender':lambda f:latest_result(f.folder/'Blender_정리',self.write),
                               'accept_blender':self.accept_blender_result,'inspect':self.inspect,
                               'inspection_report':self.inspection_report,'export':self.export_concept_material,
                               'files':self.open_result_folder}
                    if action == 'delivery':
                        self.write('팀에 보낼 파일: '+str(checked_delivery(flow)))
                        self.write('ZIP 준비 완료입니다. 실제 언리얼 적용·리깅·유영 품질은 팀이 확인합니다.')
                        return
                    actions[action](flow)
                    if action == 'review_blender' and guide.get('review_key'):self.guide_seen.add(guide['review_key'])
                    if action == 'select' and flow.status().get('selected') and not flow.status().get('model'):
                        self.movement(flow)
                except (ValueError,OSError,RuntimeError) as error:
                    self.write('이 단계는 완료되지 않았습니다: '+str(error))
                    self.write('실패 시 자동 재시도하지 않습니다. 다음 작업을 직접 선택하세요.')
        finally:self.simple_mode = previous

    def open_result_folder(self,flow):
        folder=flow.folder/'Blender_정리/현재_결과'
        if not folder.is_dir():folder=flow.folder
        self.write('파일 위치: '+str(folder))
        if sys.platform=='darwin':
            try:subprocess.run(['/usr/bin/open',str(folder)],check=False,timeout=10)
            except (OSError,subprocess.TimeoutExpired):
                self.write('폴더를 자동으로 열지 못했습니다. 위 경로로 Finder에서 확인할 수 있습니다.')

    def guided_work(self,flow):
        """한 작업 후 같은 화면에서 다음 작업을 다시 제시한다. 숫자 선택만으로 승인하지 않는다."""
        while True:
            guide=self.guidance(flow)
            self.write(f"\n{flow.folder.name} 이어하기 — {guide['phase']}/7 {guide['title']}")
            self.write(guide['why'])
            options=[(guide['action'],guide['label'])]
            if guide['secondary']:options.append(guide['secondary'])
            if guide['action']!='files':options.append(('files','작업/결과 폴더 열기'))
            for index,(_,label) in enumerate(options,1):self.write(f'{index} {label}'+(' [추천]' if index==1 else ''))
            self.write('0 작업 메뉴로 돌아가기. 파일 처리·생성·채택은 각 화면에서 다시 확인합니다.')
            choice=self.ask('진행할 번호 (Enter=돌아가기):')
            if choice in {'','0'}:return
            if not choice.isdigit() or not 1<=int(choice)<=len(options):
                self.write('지금 표시된 번호를 입력하세요. 작업은 실행하지 않았습니다.')
                continue
            action=options[int(choice)-1][0]
            try:
                if action=='chat':self.chat(flow,guided=True)
                elif action=='delivery':
                    archive=checked_delivery(flow)
                    self.write('전달 ZIP의 파일·현재 모델 연결을 확인했습니다. 팀에 보낼 파일: '+str(archive))
                    self.write('Windows에서 압축을 풀고 언리얼의 01 → 02 → 03 순서로 실행합니다. 실제 UE 화면·최종 품질 확인은 이후 단계입니다.')
                    return
                else:
                    actions={'adopt':self.adopt_ai_prompt,'confirm':self.confirm_concept,'generate':self.generate,
                             'recover':self.recover_blender,
                             'select':self.select_image,'blender':self.prepare_blender,'model_input':self.prepare_blender,
                             'accept_blender':self.accept_blender_result,'inspect':self.inspect,
                             'inspection_report':self.inspection_report,'export':self.export_concept_material,
                             'references':self.choose_references,'meshy':self.meshy_request,'files':self.open_result_folder,
                             'review_blender':lambda f:latest_result(f.folder/'Blender_정리',self.write)}
                    if action=='model_input':self.write('Meshy FBX·텍스처를 넣을 위치: '+str(flow.folder/'텍스처'))
                    actions[action](flow)
                    if action=='review_blender' and guide['review_key']:self.guide_seen.add(guide['review_key'])
            except (ValueError,OSError,RuntimeError) as error:
                self.write('이 단계는 완료되지 않았습니다: '+str(error))
                self.write('자동 재실행하지 않았습니다. 아래에서 보완 작업 또는 0을 선택하세요.')

    def local_chat_request(self,text,flow):
        intent=local_intent(text)
        if intent is None:return False
        state=flow.status()
        if intent=='local_status':
            self.write('이 프로그램에는 Blender 연결이 구현돼 있습니다. /정리·/리메시 또는 작업 4에서 로컬 실행 화면을 엽니다.')
            self.write(next_step(flow.folder,state) or 'FBX와 텍스처를 준비한 뒤 /정리에서 입력을 선택하세요.')
            self.write('폴더에 파일을 넣는 것과 모델 등록·Blender 처리 완료는 별도입니다. 실제 실행 결과만 완료로 표시합니다.')
            return True
        if intent=='model_arrived':
            inputs=discover_model_inputs(flow.folder)
            if not inputs and not state.get('model'):
                self.write('이 개체 폴더에서 미등록 FBX를 찾지 못했습니다. Blender 화면에서 실제 FBX/다운로드 폴더 경로를 선택하세요.')
            else:
                self.write(f'현재 개체의 미등록 입력 FBX {len(inputs)}개를 찾았습니다. 파일 발견만으로 등록·검사 완료 처리하지 않습니다.')
        self.write('Blender 로컬 작업 화면으로 연결합니다. 방식·입력·설정을 확인한 뒤 실행하며 추가 AI/API 요청은 없습니다.')
        self.prepare_blender(flow)
        return True

    def chat_history(self, flow):
        turns = ConceptSession(flow).load()["turns"]
        if not turns:
            self.write("아직 저장된 AI 대화가 없습니다.")
        for turn in turns:
            self.write(f"\n{turn['at']} / {turn['status']}\n나: {turn['user']}")
            if turn["status"] == "completed":
                self.write("Agent: " + turn["answer"]["reply"])
                for question in turn["answer"]["questions"]:
                    self.write("확인할 점: " + question)
                if turn["answer"]["draft_prompt"]:
                    self.write("지시문 초안 제안:\n" + turn["answer"]["draft_prompt"])
            elif turn.get("response_diagnostics"):
                detail = turn["response_diagnostics"]
                self.write(f"응답 진단: {detail.get('reason', 'unknown')} / 글 조각 {detail.get('text_parts', 0)}개 / {detail.get('text_chars', 0)}자. 원문·인증값은 기록하지 않았습니다.")

    def adopt_ai_prompt(self, flow):
        session = ConceptSession(flow)
        turn = session.latest_draft()
        self.write("AI의 이미지 지시문 제안:\n" + turn["answer"]["draft_prompt"])
        for question in turn["answer"]["questions"]:
            self.write("미정·확인할 점: " + question)
        if self.yes("이 제안을 컨셉 초안으로 저장할까요? 컨셉 확정·이미지 생성은 별도입니다."):
            session.adopt()
            self.write("AI 제안의 출처와 함께 초안을 저장했습니다. 컨셉 확인 대기 상태이며 이미지 생성은 하지 않았습니다.")

    def show_status(self, flow):
        state = flow.status()
        self.write(f"\n작업: {flow.folder.name} / 상태: {state['stage_label']}")
        self.write(f"저장된 후보 {len(state['images'])}개 / 생성 시도 {len(state['attempts'])}회")
        self.write(f"저장 위치: {flow.folder}")
        if self.api_client is not None:
            key_status = "키 등록됨·실제 호출 시 인증 확인" if self.credentials.registered else "API 설정에서 키 입력 필요"
            self.write(f"이미지 API 연결 준비: {key_status}.")
            subscription_status = "로그인됨" if self.login.credentials.registered else "로그인 필요"
            inspection = "로컬 FBX 구조 검사 연결됨" if self.inspection_tool is not None else "메시 검사 미연결"
            self.write(f"구독 대화: {subscription_status}. 참고 PNG {len(state.get('references', []))}장 선택됨. {inspection}.")
        else:
            self.write("AI 대화·이미지 생성·메시 검사: 실제 연결 전입니다.")
        if state["stage"] in {"generation_failed", "generation_running"}:
            self.generation_recovery_hint(state)
        return state

    def generation_recovery_hint(self, state):
        if state.get("concept_confirmation"):
            self.write("컨셉 확인은 이미 완료돼 있습니다. 작업 메뉴 4번에서 다시 확인할 필요가 없습니다.")
        if self.api_client is not None:
            budget = self.api_client.budget.status()
            if budget["pending"]:
                if any(call["id"] in budget["pending"] and call.get("kind") == "image" and call.get("error_code") == "http_401" for call in budget["calls"]):
                    self.write("이전 이미지 요청은 401 키 인증 거부로 실패했습니다. 현재 등록한 키의 인증 성공은 아직 확인 전입니다.")
                self.write("다음 단계: 작업 메뉴 2 ‘이미지 만들기’. 안에서 이전 실패 확인 → 이번 요청 확인을 이어갑니다.")
                self.write("별도 확인은 6 ‘설정·기록’ → 1 ‘API 설정’ → 4 ‘중단·실패 확인’입니다. 실패·사용량은 유지합니다.")
                return
        self.write("다음 단계: 작업 메뉴 2 ‘이미지 만들기’에서 이전 실행 상태를 확인해 추가 요청합니다. 자동 재생성하지 않습니다.")

    def prompt(self, flow):
        state = flow.status()
        if "prompt" not in state:
            self.write("아직 입력한 컨셉이 없습니다.")
        else:
            self.write("\n저장된 생성 지시문:\n" + flow.checked(state["prompt"]).read_text(encoding="utf-8"))

    def edit_concept(self, flow):
        self.write("컨셉 내용을 직접 입력합니다. AI가 새로 작성한 답변이 아닙니다.")
        self.write("여러 줄 입력 후 /저장, 입력을 버리고 돌아가려면 /취소를 입력하세요.")
        self.write("형태·움직일 부위·참고 이미지의 원하는 요소·피할 요소를 자유롭게 적어 주세요.")
        lines = []
        while True:
            line = self.read("> ")
            if line.strip() == "/취소":
                self.write("입력을 취소했습니다. 이전 기록을 유지합니다.")
                return
            if line.strip() == "/저장":
                break
            lines.append(line)
        content = "\n".join(lines).strip()
        if not content:
            raise ValueError("컨셉이 비어 있어 저장하지 않았습니다.")
        reject_secret(content, self.credentials)
        prompt = ("사용자가 입력한 생물 컨셉 초안:\n" + content +
                  "\n\n공통 제작 기준: 생물처럼 느껴지되 특정 종이 바로 떠오르지 않는 방향. "
                  "반투명 막·젤리 재질. 움직일 부위를 고려한다. "
                  "무늬·색상의 전시 변주는 언리얼에서 처리한다. "
                  "현재 문서는 초안이며 외부 생성·학습을 실행한 것이 아니다.\n")
        flow.draft(prompt)
        self.write("컨셉 초안을 저장했습니다. 이전 지시문 파일은 보존했고 컨셉 확인 대기로 이동했습니다.")

    def confirm_concept(self, flow):
        state = flow.status()
        if state["stage"] != "concept_review":
            if state.get("concept_confirmation") and state.get("prompt"):
                flow.checked(state["prompt"])
                self.write("이 설명문은 이미 컨셉 확인을 마쳤습니다. 다시 확인할 필요가 없습니다.")
                if state["stage"] in {"generation_failed", "generation_running"}:
                    self.generation_recovery_hint(state)
                elif state["stage"] in {"generation_setup", "generation_ready"}:
                    self.write("다음은 작업 메뉴 2 ‘이미지 만들기’입니다. 생성 실행은 별도로 확인합니다.")
                elif state["stage"] == "image_review":
                    self.write("후보 이미지가 있습니다. 작업 메뉴 3에서 확인·선별하세요.")
                else:
                    self.write("현재 제작 단계에 맞는 다음 작업을 진행하세요. 설명문을 바꾸려면 먼저 새 초안을 저장해야 합니다.")
            else:
                self.write("확인할 초안을 먼저 저장하세요. 작업 1 대화의 /초안 또는 6 설정·기록의 4 직접 입력을 사용하세요.")
            return
        self.prompt(flow)
        for item in flow.status().get("references", []):
            self.write(f"함께 보낼 참고 이미지: {item['source_name']} / 참고할 요소: {item['purpose']}")
        if not self.yes("이 초안을 확인하고 생성 준비 단계로 이동할까요?"):
            self.write("확정하지 않고 돌아갑니다.")
            return
        flow.confirm_concept(*self.human("표시된 생성 설명문·참고 파일 확인"))
        self.write("컨셉 확인을 기록했습니다. 실제 생성은 아직 실행하지 않았습니다.")

    def generate(self, flow):
        if self.generation_tool is None:
            self.write("이미지 생성 도구가 아직 연결되지 않았습니다. 서비스·모델·비용 범위를 정한 뒤 연결해야 합니다.")
            self.write("외부 전송·유료 호출·모의 이미지 생성은 하지 않았습니다.")
            return
        state = flow.status()
        reviewed = None
        if isinstance(self.generation_tool, OpenAIImageTool):
            self.generation_tool = OpenAIImageTool(self.generation_tool.client, flow)
        flow.require(state, "generation_setup", "generation_ready", "generation_failed", "generation_running", "image_review")
        if isinstance(self.generation_tool, OpenAIImageTool):
            if self.generation_tool.client.budget.status()["pending"]:
                self.generation_recovery_hint(state)
                self.write("1단계: 이전 실패 확인을 지금 진행합니다. 마치면 이번 이미지 요청의 최종 확인으로 이어집니다.")
                reviewed = self.review_api_failure()
                if reviewed is None:
                    return
            _, estimate = self.generation_tool.preflight(flow.checked(state["prompt"]).read_text(encoding="utf-8"))
            self.write(f"이번 1회 예상·예약 비용: ${estimate} (실제 청구 금액·상한 아님).")
            if not self.simple_mode:self.trial_status()
        if state["stage"] == "generation_setup":
            self.write(f"연결된 도구: {self.generation_tool.tool_id}")
            self.write(f"전송 범위: 저장한 지시문과 전송 확인한 참고 PNG {len(state.get('references', []))}장만.")
            if state.get("references"):
                self.write("참고 입력 비용 측정 전이므로 요청당 예상 $0.50의 여유분을 예약 기록합니다. 실제 청구 금액·상한은 아닙니다.")
            if isinstance(self.generation_tool, OpenAIImageTool):
                count, budget = None, None
                actor, evidence = IMAGE_POLICY["actor"], IMAGE_POLICY["id"] + ": " + IMAGE_POLICY["evidence"]
                self.write("횟수·예상 비용 차단을 해제한 후속 조건을 적용합니다. 요청은 한 번에 1장입니다.")
            else:
                count = int(self.ask("허용할 최대 생성 시도 횟수(실패 포함):"))
                budget = self.ask("합의한 시험 예산(USD):")
                self.write("예산은 기록용이며 실제 서비스의 청구 상한을 강제하지 않습니다.")
                if not self.yes("위 도구·횟수·입력 범위를 기록할까요?"):
                    return
                actor, evidence = self.human("표시된 생성 도구·횟수·입력 범위 확인")
            flow.authorize_generation(self.generation_tool.tool_id, count, budget, actor, evidence)
        if isinstance(self.generation_tool, OpenAIImageTool):
            flow.remove_generation_limits(IMAGE_POLICY["actor"], IMAGE_POLICY["evidence"])
        if flow.status()["stage"] in {"generation_failed", "generation_running", "image_review"}:
            if reviewed is None:
                if not self.yes("이전 결과를 확인했고 이미지 1장을 추가로 요청할까요?"):
                    return
                reviewed = self.human("이전 결과 확인 후 이미지 1장 추가 요청 선택")
            flow.retry_generation(*reviewed)
        if not self.yes("연결을 확인한 뒤 이미지 1장을 요청합니다. 외부 서비스 호출을 실행할까요?"):
            return
        if isinstance(self.generation_tool, OpenAIImageTool):
            self.write("키·이미지 모델 정보 연결을 먼저 확인합니다. 이 조회에는 설명문·참고 이미지를 보내지 않습니다.")
            self.generation_tool.client.check_image_access()
            self.write("모델 정보 조회에 성공했습니다. 실제 생성 권한·품질은 이어지는 이미지 요청에서 확인합니다.")
        self.write("이미지 응답을 기다립니다. 몇 분 걸릴 수 있으며 중단해도 자동 재요청하지 않습니다.")
        flow.generate(self.generation_tool)
        self.write("결과를 저장했습니다. 사람이 후보를 확인·선택해야 합니다.")
        for candidate in flow.status()["images"]:
            self.write(f"후보 이미지: {flow.folder / candidate['path']}")
        if self.simple_mode:
            self.write('다음 화면에서 1을 눌러 이미지를 확인·선택하세요. 이어서 움직임 특성과 3D 요청문을 준비합니다.')
        else:self.write("다음: /선택 또는 작업 3에서 이미지를 고르면 Meshy에 붙일 요청문을 보여줍니다.")

    def meshy_request(self, flow):
        if not flow.status().get("selected"):
            self.write("먼저 /선택 또는 작업 3에서 Meshy에 사용할 이미지를 고르세요.")
            return
        artifacts = save_meshy_request(flow)
        self.write("Meshy에 아래 선택 이미지를 직접 첨부하고 요청문을 붙여 넣으세요.")
        self.write(f"선택 이미지: {flow.checked(flow.status()['selected'])}")
        self.write("목표: 반투명막 안에서 은은하게 빛나는 인상. 실제 발광·무늬는 언리얼에서 적용·확인합니다.")
        self.write("--- Meshy 붙여넣기 내용 시작 ---")
        self.write(flow.checked(artifacts["prompt"]).read_text(encoding="utf-8"))
        self.write("--- Meshy 붙여넣기 내용 끝 ---")
        self.write(f"복사용 텍스트: {flow.checked(artifacts['prompt'])}")
        self.write(f"Quad·FBX 내보내기 안내: {flow.checked(artifacts['guide'])}")
        self.write("원본과 Quad 결과를 따로 보관하고 사용할 FBX는 작업 4에서 등록하세요. 요청문만으로 형상·리깅 품질을 보장하지 않습니다.")
        self.write("이 요청문 기능에는 추가 AI/API 호출이 없습니다. 형태 메모는 /메시수정에서 바꿀 수 있습니다.")

    def edit_meshy_request(self, flow):
        if not flow.status().get("selected"):
            self.write("먼저 /선택 또는 작업 3에서 사용할 이미지를 고르세요.")
            return
        notes = self.ask("Meshy에 전달할 형태 보존·수정 메모 (Enter 취소):")
        if not notes:
            return
        reject_secret(notes, self.credentials)
        save_meshy_request(flow, geometry_notes=notes)
        self.meshy_request(flow)

    def select_image(self, flow):
        state = flow.status()
        candidates = image_catalog(flow, state)
        if state.get("selected") and not state.get("model"):
            self.meshy_request(flow)
            self.write("이미 선택한 이미지의 요청문입니다. 같은 이미지로 진행하면 아래에서 Enter로 돌아가세요.")
        if candidates:
            self.write(f"이 개체의 저장 이미지 {len(candidates)}장입니다. 번호는 이미지의 목록 순번입니다.")
        for index, candidate in enumerate(candidates, 1):
            image = candidate['image']
            label = "컨셉 이미지"
            if image.get("purpose") == "meshy_input":
                if image.get("requested_background") == "opaque":
                    label = "3D용 회색·흰배경 요청 / Meshy에서 배경 제거"
                else:
                    label = "이전 3D용 투명배경"
                    if image.get("alpha_check", {}).get("status") != "verified":
                        label += " / 투명 배경 확인 필요"
            chosen = " [이미 선택됨]" if state.get("selected") == image else ""
            self.write(f"{index}번. [{label}]{chosen} {flow.folder / image['path']}")
            self.write('  '+('이전 컨셉' if candidate['historical'] else '현재 컨셉')+
                       f" / 컨셉 기록 {candidate['context'].get('revision', '미확인')}")
            if candidate['problem']:self.write('  선택 불가: '+candidate['problem'])
        if not candidates:
            self.write("선택할 생성 이미지가 없습니다.")
            return
        choice = self.ask("3D 변환에 쓸 이미지 번호 (보기만 하고 돌아가려면 Enter):")
        if not choice:
            return
        if not choice.isdigit() or not 1 <= int(choice) <= len(candidates):
            raise ValueError("표시된 이미지 번호를 입력하세요.")
        index = int(choice) - 1
        candidate = candidates[index]
        selected = candidate['image']
        if candidate['problem']:
            self.write('선택하지 않았습니다: '+candidate['problem'])
            return
        if state.get("selected") == selected:
            self.write("이 이미지는 이미 선택이 기록되어 있습니다. 다시 확인하거나 이름을 입력할 필요가 없습니다.")
            if state.get("model"):
                self.write("외부 모델 원본도 등록되어 있습니다. 작업 4에서 검수·결과 확인을 진행하세요.")
            else:
                self.write("FBX를 받았다면 작업 4 ‘외부 3D 모델 등록’으로 진행하세요.")
            return
        flow.require(state, "image_review")
        if (selected.get("purpose") == "meshy_input" and selected.get("requested_background") != "opaque"
                and selected.get("alpha_check", {}).get("status") != "verified"):
            self.write("투명 배경을 확인하지 못한 결과입니다. 파일은 보존했으며 자동 재생성하지 않습니다.")
            return
        if candidate['historical']:
            self.write('이전 이미지의 컨셉·당시 참고 자료로 연결합니다. 현재 컨셉과 기존 결과는 이력에 보관합니다.')
            self.write('연결할 설명문: '+str(flow.checked(candidate['context']['prompt'])))
            for reference in candidate['context'].get('references', []):
                self.write('당시 참고: '+reference['source_name']+' / '+reference['purpose'])
        if not self.yes("이 이미지를 외부 3D 변환에 사용할 후보로 선택할까요?"):
            return
        record = self.human(f"3D 변환에 사용할 이미지 {index + 1}번 선택"+
                            (' 및 당시 컨셉·참고 연결' if candidate['historical'] else ''))
        if candidate['historical']:
            flow.select_historical_image(candidate, *record, expected_revision=state['revision'])
            ConceptSession(flow).reset_context()
        else:
            flow.select_image(state['images'].index(selected), *record)
        self.write("선택을 기록했습니다. 외부 3D 사이트 작업은 사용자가 직접 수행합니다.")
        if not self.simple_mode:self.meshy_request(flow)
        if selected.get("requested_background") == "opaque":
            self.write("Meshy에 업로드한 뒤 Remove Background로 흰 배경을 제거하고 3D를 생성하세요.")

    def image_menu(self, flow):
        self.write("1 컨셉 이미지 만들기  2 기존 이미지로 Meshy용 회색·흰배경 이미지 만들기  0 돌아가기")
        action = self.ask("선택:")
        if action == "1":
            if self.generation_tool is None:
                self.generate(flow)
                return
            if flow.status()["stage"] == "concept_review":
                self.confirm_concept(flow)
                if flow.status()["stage"] == "concept_review":
                    return
            if flow.status()["stage"] == "draft":
                self.write("먼저 1 ‘AI와 대화’에서 컨셉을 정하고 /초안으로 저장하세요.")
                return
            self.generate(flow)
        elif action == "2":
            self.modeling_image(flow)
        elif action != "0":
            self.write("표시된 번호를 입력하세요.")

    def modeling_image(self, flow):
        if self.api_client is None:
            self.write("이미지 생성 도구가 아직 연결되지 않았습니다.")
            return
        state = flow.status()
        flow.require(state, "image_review", "external_3d")
        images = state["images"]
        if not images:
            self.write("먼저 컨셉 이미지를 만들어 주세요.")
            return
        if len(images) == 1:
            source = images[0]
        else:
            for index, item in enumerate(images, 1):
                self.write(f"{index}. {flow.folder / item['path']}")
            value = self.ask("형태를 유지할 원본 이미지 번호 (Enter 취소):")
            if not value:
                return
            if not value.isdigit() or not 1 <= int(value) <= len(images):
                raise ValueError("표시된 이미지 번호를 입력하세요.")
            source = images[int(value) - 1]
        source_path = flow.checked(source)
        self.write(f"OpenAI로 보낼 형태 참고 원본 1장: {source_path}")
        self.write("원본 형태를 유지하고 무늬·색·발광을 제거합니다. 불투명 회색 몸체와 단색 흰 배경의 PNG를 요청합니다.")
        self.write("투명 배경 설정을 요청하지 않습니다. 생성한 파일은 사용자가 Meshy에 업로드해 Remove Background로 배경을 제거합니다.")
        self.write("원본 컨셉·색상 방향은 보존하며 3D용 결과는 별도 파일로 저장합니다. 형태 보존과 3D 품질은 사람이 확인합니다.")
        if self.api_client.budget.status()["pending"] and self.review_api_failure() is None:
            return
        estimate_record = human_record("전송 준비", "파일 선택만 확인, 아직 요청 전")
        preview = ModelingImageTool(self.api_client, flow, source, estimate_record)
        _, estimate = self.api_client.prepare("image", preview.payload(SHAPE_PROMPT), reference_scope=preview.scope())
        self.write(f"이번 1회 예상·예약 비용: ${estimate} (입력 포함 여유 추정, 실제 청구 금액·상한 아님). 자동 재시도 0회.")
        if not self.yes("이 원본과 변환 지시문을 OpenAI에 보내 3D 입력 이미지 1장을 만들까요?"):
            return
        actor, evidence = self.human("표시된 원본·변환 지시문으로 3D 입력 이미지 1장 요청 확인")
        record = human_record(actor, evidence)
        tool = ModelingImageTool(self.api_client, flow, source, record)
        self.api_client.check_image_access()
        self.write("3D용 이미지 응답을 기다립니다. 중단해도 자동 재요청하지 않습니다.")
        result = generate_modeling_input(flow, tool, source, record)
        self.write(f"3D 입력 원본: {flow.folder / result['path']}")
        self.write("회색 몸체·원본 형태·흰 배경을 직접 확인한 뒤 3 ‘결과 선택’을 진행하세요. 실제 아트 품질은 자동 판정하지 않았습니다.")
        self.write("다음: Meshy에 PNG 업로드 → Remove Background로 배경 제거 → 3D 생성 → 4 모델 등록.")

    def receive_model(self, flow):
        if flow.status().get("model"):
            return self.model_menu(flow)
        if discover_model_inputs(flow.folder) or current_result(flow.folder):
            self.write('개체 폴더에 준비된 입력/결과가 있습니다. 원본 등록 전에 Blender 작업을 진행할 수 있습니다.')
            self.write('1 Blender 검사·리메시  2 원본 FBX만 등록  6 최근 Blender 결과  7 직접 확인한 Blender 결과 등록  8 다음 단계 안내  0 돌아가기')
            action=self.ask('선택 (Enter=돌아가기):')
            if action=='1':return self.prepare_blender(flow)
            if action=='2':return self.register_model(flow)
            if action=='6':return latest_result(flow.folder/'Blender_정리',self.write)
            if action=='7':return self.accept_blender_result(flow)
            if action=='8':return self.guided_work(flow)
            if action not in {'','0'}:self.write('표시된 번호를 선택하세요.')
            return
        return self.register_model(flow)

    def register_model(self, flow):
        self.write("외부 서비스에서 받은 파일을 원본 사본으로 보관합니다. 메시 검사를 뜻하지 않습니다.")
        entrypoint = local_file_path(self.ask("모델 파일의 전체 경로:"))
        companions = []
        self.write("부속 파일은 모델과 함께 받은 텍스처 이미지·재질 파일 등입니다. FBX만 받았다면 Enter를 누르세요.")
        self.write("추가할 파일이 있으면 각 파일의 전체 경로를 한 줄씩 입력하고 끝나면 Enter를 누르세요.")
        while path := self.ask("부속 파일:"):
            companions.append(local_file_path(path))
        service = self.ask("사용한 외부 3D 서비스:")
        if not self.yes("지정한 파일만 작업 폴더에 복사해 보관할까요?"):
            return
        actor, evidence = self.human("지정한 모델·부속 파일의 원본 사본 보관 확인")
        flow.receive_model(entrypoint, companions, service, actor, evidence)
        self.write("모델·부속 파일 사본을 보관했습니다. 원래 파일은 수정하지 않았습니다.")
        self.write(f"보관한 FBX: {flow.checked(flow.status()['model']['entrypoint'])}")
        self.write("다음: 작업 4 → 1 검수 실행. 보고서는 사람 확인이 필요합니다.")

    def model_menu(self, flow):
        while True:
            state = flow.status()
            self.write(f"보관한 모델: {flow.checked(state['model']['entrypoint'])}")
            self.write("1 로컬 검수 실행·결과  2 저장된 검수 결과 보기  3 모델 보관 위치 보기  0 돌아가기")
            self.write("5 Blender 리메시·내부 조직·비교  6 최근 Blender 결과 보기  7 직접 확인한 Blender 결과 등록")
            self.write('8 [추천] 현재 상태의 다음 단계로 계속')
            if state["stage"] in {"changes_requested", "inspection_failed"}:
                self.write("4 수정한 모델 등록")
            action = self.ask("선택:")
            if action == "0":
                return
            if action == "1":
                self.inspect(flow)
            elif action == "2":
                self.inspection_report(flow)
            elif action == "3":
                for asset in state["model"]["files"]:
                    self.write(str(flow.checked(asset)))
            elif action == "4" and state["stage"] in {"changes_requested", "inspection_failed"}:
                self.register_model(flow)
            elif action == "5":
                self.prepare_blender(flow)
            elif action == "6":
                latest_result(flow.folder / "Blender_정리", self.write)
            elif action == "7":
                self.accept_blender_result(flow)
            elif action == '8':
                return self.guided_work(flow)
            else:
                self.write("표시된 번호를 입력하세요.")

    def prepare_blender(self, flow=None):
        standalone=flow is None
        if flow is None:
            flow=choose_work(root=self.root,read=self.read,write=self.write,mode=self.mode)
            if flow is None:
                return
        result=prepare_interactive(read=self.read, write=self.write, flow=flow,
                                   root=self.root, human=self.human)
        if standalone and result is not None:self.guided_work(flow)
        return result

    def accept_blender_result(self, flow):
        current=current_result(flow.folder)
        value=self.ask("직접 확인한 Blender 결과 폴더"+" (Enter=이 개체의 현재_결과):" if current else
                       "직접 확인한 Blender 결과 폴더 전체 경로:")
        if not value and current is None:
            return
        folder=local_file_path(value,allow_directory=True) if value else current
        model,files,manifest=checked_result(folder)
        if manifest.get('context',{}).get('work') not in {None,flow.folder.name}:
            raise ValueError('다른 개체의 Blender 결과입니다. 해당 개체에서 확인하세요.')
        self.write('이 선택은 개인의 결과 등록 기록이며 팀 합의·최종 품질 통과를 뜻하지 않습니다.')
        self.write('현재 모델·검수 연결은 이력으로 보관하고 새 모델은 검사 대기로 등록합니다.')
        self.write('등록할 FBX: '+str(model))
        if not self.yes('보고서와 실제 이미지를 직접 확인했으며 이 결과를 현재 모델로 등록할까요?'):
            return
        actor,evidence=self.human('직접 확인한 Blender 결과를 현재 모델로 등록 선택')
        runtime_files=[p for p in files if p.relative_to(model.parent).parts[0]=='textures']
        received=flow.receive_model(model,runtime_files,'Blender local preparation',actor,evidence,replace_existing=True)
        if received and received.get('reused'):
            self.write('이미 등록한 동일 모델·텍스처입니다. 기존 등록·검수를 재사용했고 새 사본을 만들지 않았습니다.')
        else:
            self.write('새 모델을 검사 대기로 등록했습니다. 이전 원본·검수는 보관했고 이미지 선택·API 이력은 유지했습니다.')

    def inspection_report(self, flow):
        state = flow.status()
        if not state.get("report"):
            self.write("저장된 검수 보고서가 없습니다. 작업 4 → 1에서 검수를 실행하세요.")
            return
        source = flow.checked(state["report"])
        report = json.loads(source.read_text(encoding="utf-8"))
        readable = save_readable_report(flow)
        assessment = save_material_assessment(flow)
        if assessment:
            self.write(f"재질 사전 판정: {assessment['verdict']}")
            self.write(assessment["conclusion"])
            self.write("기준: 현재 모델 위치 기반 시험 머티리얼. UV가 없어도 탈락시키지 않습니다.")
            if assessment["verdict"] == READY:
                self.write("다음: Windows 언리얼에서 실제 FBX에 시험 머티리얼을 적용해 확인하세요.")
            else:
                for check in assessment["checks"]:
                    if check["status"] != READY:
                        self.write(f"{check['label']}: {check['evidence']} 다음 작업: {check['next_action']}")
        totals = report["observations"].get("totals")
        if totals:
            self.write(f"메시 {totals['meshes']:,}개 / 정점 {totals['vertices']:,}개 / 삼각형 환산 {totals['triangles_if_triangulated']:,}개")
            self.write(f"UV 세트 {totals['uv_sets']:,}개 / 뼈대 {totals['bones']:,}개 / 애니메이션 묶음 {totals['animation_stacks']:,}개")
            for warning in report["observations"].get("warnings", []):
                self.write(f"확인할 사항: {warning}")
        if assessment:
            self.write("언리얼 실제 적용·화면·성능: 미검증. 사전 판정이 최종 전시 적합 판정은 아닙니다.")
            self.write(f"판정 보고서: {flow.checked(flow.status()['material_assessment_readable'])}")
        else:
            self.write("판단: 사람 확인 필요. 현재 머티리얼 판정을 지원하는 구조 보고서가 아닙니다.")
        self.write(f"읽기 쉬운 보고서: {readable}")
        self.write(f"상세 JSON: {source}")
        self.write("두께·자기 교차·실루엣·변형·유영·언리얼 실행은 별도 확인이 필요합니다.")

    def inspect(self, flow):
        if self.inspection_tool is None:
            self.write("실제 메시 검사 도구는 아직 연결되지 않았습니다. 검사·합격·탈락 결과를 만들지 않았습니다.")
            return
        state = flow.status()
        if state.get("report") and state["stage"] in {"team_review", "changes_requested", "handoff_ready", "packaged"}:
            return self.inspection_report(flow)
        if not state.get("model"):
            self.write("먼저 작업 4에서 FBX를 등록하세요.")
            return
        self.write("로컬 FBX 기본 구조를 읽습니다. 외부 전송·API 비용·원본 수정은 없습니다.")
        flow.inspect(self.inspection_tool)
        self.inspection_report(flow)

    def team_review(self, flow):
        state = flow.status()
        if "report" not in state:
            self.write("아직 실제 검수 보고서가 없습니다.")
            return
        self.inspection_report(flow)
        decision = self.ask("모델 검토 결과: 1 전달 준비 / 2 수정 요청 / Enter 취소:")
        if decision not in {"1", "2"}:
            return
        choice = "전달 준비" if decision == "1" else "수정 요청"
        flow.team_review("prepare_handoff" if decision == "1" else "changes_requested", *self.human(f"모델 검토 결과에서 {choice} 선택"))
        self.write("선택한 검토 결과를 기록했습니다. 리깅·유영·언리얼 검증 완료를 뜻하지 않습니다.")

    def export_material(self, flow):
        self.write("Windows Unreal Engine 5.8.3용 파일을 로컬에 내보냅니다. API 사용·비용·언리얼 자동 실행은 없습니다.")
        self.write("1 컨셉 무늬 1종 연결  2 기존 환경 확인 전용  3 이전 줄무늬 시험  0 돌아가기")
        action = self.ask("선택:")
        if action == "0":
            return
        if action == "1":
            return self.export_concept_material(flow)
        if action not in {"2", "3"}:
            raise ValueError("표시된 메뉴 번호를 입력하세요.")
        return self.export_trial_material(flow, "1" if action == "2" else "2")

    def export_concept_material(self, flow):
        if has_prepared_material(flow):
            source,profile,maps=prepared_sources(flow)
            self.write(f"현재 정리본: {flow.checked(source['model'])}")
            self.write('이 정리본의 UV로 전달한 색상·거칠기·금속성·DirectX Normal을 FBX와 함께 내보냅니다.')
            self.write('요청한 내부 조직이 있으면 별도 재질로 연결합니다. Normal 기본 강도0, 발광0. 실제 Windows UE 검증은 필요합니다.')
            for role,item in maps.items():
                self.write(f"{role}: {item['path']} ({item['width']}×{item['height']})")
            if not self.yes('이 정리본 전용 언리얼 머티리얼 묶음을 내보낼까요?'):
                return
            actor,evidence=self.human('현재 정리본 FBX와 전용 UV 맵·외피/조직 재질 내보내기 확인')
            folder,archive=export_prepared_bundle(flow,actor=actor,evidence=evidence,expected_source=source)
            combined=current_result(flow.folder)
            self.write(f'Blender·검수·언리얼을 함께 보낼 ZIP: {combined / (flow.folder.name+"_전달.zip")}')
            self.write(f'설명: {combined / "전달_안내.md"}')
            self.write('01 환경 확인 → 02 재질 생성 → 03 새 모델 가져오기·슬롯 연결 순서입니다. 기존 씬은 바꾸지 않습니다.')
            return
        source = concept_sources(flow)
        self.write(f"무늬 기준 컨셉: {flow.checked(source['concept'])}")
        self.write(f"적용할 FBX: {flow.checked(source['model'])}")
        self.write("Meshy 다운로드 폴더 또는 이 FBX용 BaseColor/Albedo PNG를 선택합니다. 같은 이름의 거칠기·금속성 맵도 함께 찾습니다.")
        self.write("컨셉 전체 그림을 UV 텍스처로 쓰거나 새 무늬·색 램프를 추가하지 않습니다. 합본 맵은 보관하고 채널을 추정하지 않습니다.")
        for warning in [*source['structure_warnings'], *source['loader_warnings']]:
            self.write("기존 구조 확인 사항: " + str(warning))
        value = self.ask("Meshy 다운로드 폴더 또는 색상 PNG 전체 경로 (취소 Enter):")
        if not value:
            return
        path = local_file_path(value, allow_directory=True)
        maps = discover_meshy_maps(path)
        image = maps["color"]
        if image['sha256'] in {source['concept']['sha256'], source['selected']['sha256']}:
            raise ValueError("컨셉 전체 그림 대신 Meshy의 모델용 색상 텍스처를 선택하세요.")
        values = dict(concept_material_builder.VALUES)
        if "roughness" in maps:
            values["Roughness"] = 1.0
        labels = {"color": "색상 → Base Color", "roughness": "거칠기 → Roughness",
                  "metallic": "금속성 → Metallic", "packed_reference": "거칠기·금속성 합본 → 사본 보관"}
        for role, item in maps.items():
            self.write(f"{labels[role]}: {item['path']} ({item['width']}×{item['height']})")
        model_binding = folder_model_binding(source, maps)
        self.write("폴더 FBX와 등록 모델: " + ("파일 내용 일치" if model_binding["status"] == "same_bytes_as_registered_model"
                                             else "폴더에 FBX 없음 — 위 등록 모델용 맵인지 직접 확인"))
        roughness_label = "거칠기 맵 배율" if "roughness" in maps else "거칠기"
        while True:
            self.write(f"1 막 불투명도: {values['MembraneOpacity']}  2 발광 강도: {values['EmissionStrength']}  3 {roughness_label}: {values['Roughness']}")
            self.write("조절 가능한 시험값입니다. 실제 내부 광원·8종 랜덤·손전등 부분 드러남은 미연결입니다.")
            choice = self.ask("조절할 번호 / 값 확인을 마치려면 Enter / 취소 0:")
            if choice == "0":
                return
            if not choice:
                break
            key = {'1': 'MembraneOpacity', '2': 'EmissionStrength', '3': 'Roughness'}.get(choice)
            if key is None:
                self.write("표시된 번호를 입력하세요.")
                continue
            _, low, high = material_builder.SCALARS[key]
            number = float(self.ask(f"{key} ({low}~{high}):"))
            if not math.isfinite(number) or not low <= number <= high:
                raise ValueError("범위 안의 유한한 숫자로 입력하세요. 아직 복사하지 않았습니다.")
            values[key] = number
        self.write("이 텍스처가 선택한 컨셉으로 만든 위 FBX용인지 확인하세요. UV 존재만으로 일치·늘어짐을 판정하지 않습니다.")
        self.write("ZIP에는 선택 컨셉·표시한 맵들의 사본과 생성 코드가 포함됩니다. FBX는 따로 전달합니다.")
        if not self.yes("이 파일·설정으로 컨셉 머티리얼 시험 묶음을 내보낼까요?"):
            return
        actor, evidence = self.human("표시된 컨셉·FBX에 대응하는 Meshy 맵들과 시험 설정 내보내기 확인")
        folder, archive = export_concept_bundle(flow, path, actor=actor, evidence=evidence, scalars=values,
                                               expected_maps=maps, expected_source=source)
        self.write(f"Windows로 옮길 ZIP: {archive}")
        self.write(f"설명: {folder / '사용방법.md'}")
        self.write("01_check_environment.py → 02_create_material.py 순으로 실행하고 MI_Concept_LookDevOnly를 해당 FBX에 적용하세요.")
        self.write("컨셉과 비교해 무늬·색·뒷면·이음새를 확인하세요. 컨셉 재현·최종 전시 품질은 아직 미검증입니다.")

    def export_trial_material(self, flow, action):
        settings = default_settings()
        actor = evidence = ""
        if action == "2":
            self.write("AI 제안 시험값: 반투명 베이스·띠 무늬 1종·8색 램프. 최종 생물 아트와 전시 8종 무늬 확정은 아닙니다.")
            self.write("손전등 부분 드러남·재탐색 변주·나이아가라는 미연결입니다. 전체 드러남 인스턴스는 제작 검토용입니다.")
            controls = [("BandFrequency", "띠의 촘촘함"), ("PatternContrast", "띠 대비"),
                        ("MembraneOpacity", "막 불투명도"), ("PatternOpacity", "무늬 불투명도"),
                        ("EmissionStrength", "발광 강도"), ("Roughness", "표면 거칠기")]
            while True:
                for index, (key, label) in enumerate(controls, 1):
                    self.write(f"{index} {label}: {settings['scalars'][key]}")
                self.write("7 색 램프: " + ", ".join(settings["palette"]))
                self.write("초기 윤곽은 희미한 시험값입니다. PreviewReveal 기본값 0, 제작 미리보기만 1입니다.")
                choice = self.ask("조절할 번호, 설정 검토를 마치려면 Enter, 취소는 0:")
                if not choice:
                    break
                if choice == "0":
                    return
                if choice == "7":
                    colors = [color.strip() for color in self.ask("#RRGGBB 색 8개를 쉼표로 구분(첫 색 #000000):").split(",")]
                    updated = {**settings, "palette": colors}
                elif choice in {str(i) for i in range(1, len(controls) + 1)}:
                    key, label = controls[int(choice) - 1]
                    _, minimum, maximum = material_builder.SCALARS[key]
                    try:
                        value = float(self.ask(f"{label} ({minimum}~{maximum}):"))
                    except ValueError:
                        raise ValueError("숫자로 입력하세요. 아직 내보내지 않았습니다.") from None
                    updated = {**settings, "scalars": {**settings["scalars"], key: value}}
                else:
                    self.write("표시된 번호를 입력하세요.")
                    continue
                material_builder.validate_settings(updated)
                settings = updated
            self.write("새 경로에 머티리얼과 초기·제작 검토용 인스턴스를 만듭니다. 기존 에셋·씬 설정은 덮어쓰지 않습니다.")
            self.write("실제 Windows 실행·컴파일·시각 품질은 아직 미검증입니다. 생성 후 사람이 확인해야 합니다.")
            if not self.yes("이 설정으로 제작 시험용 파일을 내보낼까요?"):
                return
            actor, evidence = self.human("표시된 설정으로 언리얼 제작 시험용 파일 내보내기 확인")
        folder, archive = export_bundle(flow, create_enabled=action == "2", settings=settings, actor=actor, evidence=evidence)
        self.write(f"Windows로 옮길 ZIP: {archive}")
        self.write(f"설명: {folder / '사용방법.md'}")
        self.write("ZIP을 모두 풀고 Windows 언리얼에서 01_check_environment.py부터 실행하세요. 실제 .uasset은 언리얼에서 생성합니다.")

    def settings_menu(self, flow):
        self.write("1 API 키·사용 현황  2 ChatGPT 로그인  3 대화 기록")
        self.write("4 설명문 직접 입력  5 설명문 보기  6 AI 초안 저장  7 컨셉 확인")
        self.write("8 검수·팀 전달  9 작업자 이름  0 돌아가기")
        action = self.ask("선택:")
        actions = {"1": self.api_settings, "2": self.subscription_settings,
                   "3": lambda: self.chat_history(flow), "4": lambda: self.edit_concept(flow),
                   "5": lambda: self.prompt(flow), "6": lambda: self.adopt_ai_prompt(flow),
                   "7": lambda: self.confirm_concept(flow), "9": self.operator_settings}
        if action == "0":
            return
        if action == "8":
            self.write("모델 검수는 작업 4에서 진행할 수 있습니다. 검수 뒤 실제 검토 결과를 선택해 전달 자료를 정리합니다.")
            self.write("1 기술 검수  2 팀 검토 기록  3 전달 자료 정리  0 돌아가기")
            advanced = self.ask("선택:")
            actions = {"1": lambda: self.inspect(flow), "2": lambda: self.team_review(flow),
                       "3": lambda: self.write(f"로컬 전달 자료: {flow.handoff()}")}
            if advanced == "0":
                return
            action = advanced
        if action not in actions:
            self.write("표시된 번호를 입력하세요.")
            return
        actions[action]()

    def work_menu(self, flow):
        while True:
            state = flow.status()
            self.write(f"\n작업: {flow.folder.name} / {state['stage_label']} / 저장 이미지 {len(state['images'])}장")
            self.show_next_action(flow)
            self.write("1 AI와 대화  2 이미지 만들기  3 이미지 선택·Meshy 요청문")
            self.write("4 3D 모델 등록·검수  5 언리얼 머티리얼  6 설정·기록  0 작업 목록")
            action = self.ask("선택:")
            if action == "0":
                return
            actions = {"1": lambda: self.chat(flow), "2": lambda: self.image_menu(flow),
                       "3": lambda: self.select_image(flow), "4": lambda: self.receive_model(flow),
                       "5": lambda: self.export_material(flow), "6": lambda: self.settings_menu(flow),
                       '7':lambda:self.guided_work(flow)}
            if action not in actions:
                self.write("메뉴의 번호를 입력하세요.")
                continue
            try:
                actions[action]()
            except (ValueError, OSError, RuntimeError) as error:
                self.write(f"진행하지 못했습니다: {error}")

    def open_work(self, identifier):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", identifier):
            raise ValueError("작업 식별자는 영문 소문자로 시작하는 48자 이내 영문·숫자·밑줄·하이픈입니다.")
        base = self.root / "작업"
        folder = (base / identifier).resolve()
        if not folder.is_relative_to(base.resolve()) or not (folder / "작업기록.md").is_file():
            raise ValueError("존재하는 작업을 선택하세요.")
        self.write("이 개체의 파일 위치: " + str(folder))
        self.write("이미지·검수·Blender_정리·텍스처는 이 폴더 안에서 확인할 수 있습니다.")
        flow = Workflow(folder, mode=self.mode)
        (self.simple_work if self.simple_ui else self.work_menu)(flow)

    def connect_at_start(self):
        if not self.startup_connect:
            return
        if self.mode != "production":
            self.write("모의 실행에서는 실제 시작 로그인 창을 열지 않습니다.")
            return
        if not self.login.credentials.registered:
            self.write("Continue with ChatGPT — 시작 로그인 창을 바로 엽니다. 브라우저에서 계정·동의를 확인하세요.")
            try:
                self.login.sign_in(self.read, self.write, auto_select_single=True)
                if not self.login.credentials.registered:
                    self.write("시작 로그인을 마치지 않았습니다. 필요하면 4번 메뉴에서 다시 연결하세요.")
            except KeyboardInterrupt:
                self.write("시작 로그인을 취소했습니다. 구독 연결은 4번 메뉴에서 다시 할 수 있습니다.")
            except (ValueError, OSError, RuntimeError) as error:
                self.write(f"시작 로그인을 마치지 못했습니다: {error}")
                self.write("구독 연결은 4번 메뉴에서 다시 할 수 있습니다. 유료 API 대화로 대체하지 않습니다.")

    def prepare_key_at_start(self):
        if self.key_store is not None and not self.credentials.registered:
            try:
                if self.credentials.load_saved(self.key_store):
                    self.write("Mac 키체인에서 이미지 API 키를 불러왔습니다. 등록만으로 유료 요청을 실행하지 않습니다.")
                else:
                    self.write("이 Agent가 Mac에 기억해 둔 이미지 API 키가 없습니다. 최초 1회 입력·저장이 필요합니다.")
            except (KeychainError, ValueError) as error:
                self.write(f"저장 키를 불러오지 못했습니다: {error}")
                self.write("API 설정에서 이번 실행의 키를 숨겨 입력하거나 저장 키를 교체할 수 있습니다.")
                return
        if self.credentials.registered:
            self.write(f"이미지 API 키 준비됨 ({self.credentials.source}). 실제 요청 시 인증을 확인합니다.")
            return
        if not self.startup_connect:
            return
        persistent = self.key_store is not None
        self.write("이미지 API 키는 ChatGPT 로그인과 별개입니다. 이전 실행의 메모리에만 있던 키는 자동 복원할 수 없습니다.")
        self.write("지금 입력하면 이 Mac 키체인에 기억하며, 다음 실행부터 불러옵니다." if persistent else "지금 입력하는 키는 이번 실행에서만 사용합니다.")
        try:
            value = self.secret_read("이미지 API 키 (숨김 입력, Enter는 나중에): ")
            if value.strip():
                self.credentials.set_key(value)
        except (ValueError, RuntimeError) as error:
            self.write(f"시작 API 키 등록을 마치지 못했습니다: {error}")
            self.write("API 설정에서 다시 입력할 수 있습니다.")
            return
        if not value.strip():
            self.write("이미지 API 키 등록을 미뤘습니다. 구독 대화는 계속할 수 있고, 이미지는 API 설정 후 생성합니다.")
            return
        if persistent:
            try:
                self.credentials.remember(self.key_store)
                self.write("이 Mac에 이미지 API 키를 기억했습니다. 다음 실행부터 자동으로 불러옵니다.")
            except KeychainError as error:
                self.write(str(error))
                self.write("이번 실행의 키는 등록돼 있습니다. 기억은 API 설정 5번에서 다시 할 수 있습니다.")
        self.write("키 등록·기억만으로 외부 인증 요청이나 이미지 생성을 하지 않았습니다.")

    def run(self):
        self.write("0.001% — 생물 제작 Agent / 로컬 입력 프로그램")
        if self.api_client is not None:
            self.write("이미지 API 키를 등록할 수 있습니다. 등록만으로 외부 요청·이미지 생성을 실행하지 않습니다.")
            self.write("대화는 ChatGPT 구독 로그인, 이미지는 API 키를 사용합니다. 유료 API 대화로 대체하지 않습니다.")
            self.write("이미지 횟수·예상 비용 차단 없음. 1회 1장·생성 전 확인·자동 재시도 0회. 검수는 로컬 FBX 기본 구조 확인입니다.")
        else:
            self.write("현재 입력·저장·이어하기가 구현됐습니다. AI 대화·이미지 생성·메시 검사 도구는 미연결입니다.")
        try:
            self.connect_at_start()
            self.prepare_key_at_start()
            if self.startup_connect and self.api_client is not None and self.api_client.budget.path.exists():
                if self.api_client.budget.status()["pending"]:
                    self.write("이전 이미지 API 요청의 완료·과금 확인이 남아 있습니다. 새 생성 전 API 설정의 4번에서 확인하세요. 키 교체로 사용량을 초기화하지 않습니다.")
            while True:
                self.write("\n1 새 작업  2 저장한 작업 이어하기  3 API 설정  4 ChatGPT 구독 로그인  5 Blender 로컬 작업  6 확정 생물·머티리얼·유영  0 종료")
                action = self.ask("선택:")
                if action == "0":
                    self.write("종료합니다. 완료한 저장 내용은 다음 실행에서 이어갈 수 있습니다.")
                    return
                try:
                    if action == "1":
                        identifier = self.ask("생물 식별자 / 폴더 이름(영문 예: creature_005):")
                        initialize(identifier, root=self.root)
                        self.open_work(identifier)
                    elif action == "2":
                        jobs = list_work(root=self.root, mode=self.mode)["작업"]
                        for index,job in enumerate(jobs,1):
                            self.write(f"{index}. {job['식별자']}: {job['기록된_단계']}")
                        if not jobs:
                            self.write("저장한 작업이 없습니다.")
                            continue
                        choice=self.ask('이어갈 작업 번호 또는 식별자:')
                        if choice.isdigit():
                            index=int(choice)-1
                            if not 0<=index<len(jobs):raise ValueError('표시된 작업 번호를 입력하세요.')
                            choice=jobs[index]['식별자']
                        self.open_work(choice)
                    elif action == "3":
                        self.api_settings()
                    elif action == "4":
                        self.subscription_settings()
                    elif action == "5":
                        self.prepare_blender()
                    elif action == "6":
                        confirmed_menu(self)
                    else:
                        self.write("메뉴의 번호를 입력하세요.")
                except (ValueError, OSError, RuntimeError) as error:
                    self.write(f"진행하지 못했습니다: {error}")
        except (EOFError, KeyboardInterrupt):
            self.write("\n입력을 종료했습니다. 저장하지 않은 입력은 반영하지 않았고 이전 저장 내용은 유지합니다.")
        finally:
            self.credentials.clear()
            self.login.credentials.clear()
            self.actor_name = None


if __name__ == "__main__":
    enable_editing()
    if sys.argv[1:] == ["--blender"]:
        raise SystemExit(blender_standalone())
    if sys.argv[1:] == ["--confirmed"]:
        app = ConsoleApp(startup_connect=False)
        try:
            confirmed_menu(app)
        except (EOFError, KeyboardInterrupt):
            print("\n입력을 종료했습니다. 저장한 설정은 유지합니다.")
        finally:
            app.credentials.clear()
            app.login.credentials.clear()
        raise SystemExit(0)
    if sys.argv[1:]:
        raise SystemExit("지원하는 실행 옵션: --blender (로컬 Blender), --confirmed (확정 생물 재질·유영)")
    try:
        key_store = system_keychain()
    except KeychainError as error:
        print(str(error))
        key_store = None
    ConsoleApp(key_store=key_store, startup_connect=True).run()

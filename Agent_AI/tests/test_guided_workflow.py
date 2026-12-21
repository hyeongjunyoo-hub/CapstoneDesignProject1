"""번호로 연속 진행·취소·보완·전달 ZIP 확인을 모의 서비스와 임시 작업에서 시험한다."""

import json
import shutil
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from concept import ConceptSession
from openai_client import APIError
from guided_workflow import next_action,checked_delivery
from pipeline import fingerprint
from blender_prepare import finish_job
from prepared_material import export_prepared_bundle
import test_hybrid as hybrid
import test_prepared_material as prepared


class GuidedConceptTests(unittest.TestCase):
    def setUp(self):
        self.fixture=hybrid.HybridTests();self.fixture.setUp()
        self.flow=self.fixture.flow;self.root=self.fixture.root;self.output=[]
    def tearDown(self):self.fixture.tearDown()
    def app(self,answers):
        values=iter(answers)
        app=ConsoleApp(root=self.root,mode='demo',read=lambda _:next(values),write=self.output.append,
                       credentials=self.fixture.api_credentials,api_client=self.fixture.api,subscription_client=self.fixture.sub)
        app.actor_name='모의 사용자';return app

    def test_conversation_proposal_to_selected_image_in_one_numbered_flow(self):
        ConceptSession(self.flow,self.fixture.sub).ask('모의 컨셉 초안을 제안해 줘')
        self.assertEqual(next_action(self.flow)['action'],'adopt')
        app=self.app(['1','확인','1','확인','1','확인','1','1','확인','0'])
        app.guided_work(self.flow)
        self.assertEqual(self.flow.status()['stage'],'external_3d')
        self.assertEqual(len(self.fixture.sub_calls),1)
        self.assertEqual(len(self.fixture.transport.calls),1)
        for label in ['AI 제안을 설명문','저장된 컨셉 확인','이미지 생성 준비','생성 이미지 확인·선택','Meshy 입력 폴더']:
            self.assertIn(label,'\n'.join(self.output))

    def test_generation_cancel_keeps_cost_count_and_next_recommendation(self):
        self.flow.confirm_concept('모의','시험')
        before=self.fixture.budget.status()['counts'].copy()
        self.app(['1','','0']).guided_work(self.flow)
        self.assertEqual(self.fixture.budget.status()['counts'],before)
        self.assertFalse(self.fixture.transport.calls)
        self.assertEqual(next_action(self.flow)['action'],'generate')

    def test_chat_number_seven_is_local_and_shows_exact_next_action(self):
        before=(self.flow.control/'state.json').read_bytes()
        self.app(['7','0']).chat(self.flow)
        self.assertFalse(self.fixture.sub_calls);self.assertFalse(self.fixture.transport.calls)
        self.assertEqual((self.flow.control/'state.json').read_bytes(),before)
        self.assertIn('1 저장된 컨셉 확인 [추천]','\n'.join(self.output))

    def test_guided_chat_hands_back_with_number_seven_without_recursive_wizard(self):
        self.flow.draft('새 수동 초안')
        with patch('agent.next_action',return_value={'phase':1,'title':'컨셉 정하기','action':'chat','label':'대화',
                    'why':'시험','secondary':None,'review_key':None}):
            self.app(['1','7','0']).guided_work(self.flow)
        self.assertFalse(self.fixture.sub_calls)

    def test_reading_guidance_does_not_change_saved_state(self):
        before=(self.flow.control/'state.json').read_bytes()
        for _ in range(3):self.assertEqual(next_action(self.flow)['action'],'confirm')
        self.assertEqual((self.flow.control/'state.json').read_bytes(),before)

    def test_failed_request_stays_in_recovery_and_is_not_automatically_retried(self):
        self.flow.confirm_concept('모의','시험');calls=[]
        transport=self.fixture.transport
        def fail_image(endpoint,*args):
            if endpoint.startswith('models/'):return transport(endpoint,*args)
            calls.append(endpoint);raise APIError('http_503','오프라인 실패 시험')
        self.fixture.api.transport=fail_image
        self.app(['1','확인','0']).guided_work(self.flow)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.flow.status()['stage'],'generation_failed')
        self.assertEqual(self.fixture.budget.status()['counts']['image'],1)
        self.assertEqual(next_action(self.flow)['action'],'generate')
        self.assertIn('실패·중단',next_action(self.flow)['why'])

    def test_saved_work_can_be_selected_by_number(self):
        # hybrid fixture는 list_work용 양식/작업기록을 가진 test_001 하나를 만든다.
        self.app(['2','1','0','0']).run()
        self.assertIn('작업: test_001','\n'.join(self.output))


class GuidedModelTests(unittest.TestCase):
    def setUp(self):
        self.fixture=prepared.PreparedMaterialTests();self.fixture.setUp()
        self.flow=self.fixture.flow;self.root=self.fixture.root;self.current=self.fixture.current;self.output=[]
    def tearDown(self):self.fixture.tearDown()
    def app(self,answers):
        values=iter(answers)
        app=ConsoleApp(root=self.root,mode='demo',read=lambda _:next(values),write=self.output.append)
        app.actor_name='모의 사용자';return app

    def test_checked_model_to_export_and_verified_zip_without_returning_to_menu(self):
        before=self.flow.status()
        self.assertEqual(next_action(self.flow)['action'],'export')
        self.app(['1','확인','1']).guided_work(self.flow)
        archive=checked_delivery(self.flow)
        self.assertTrue(archive.is_file())
        self.assertIn('팀에 보낼 파일: '+str(archive),'\n'.join(self.output))
        after=self.flow.status()
        for key in ('selected','model','report','attempts','stage'):self.assertEqual(after[key],before[key])

    def test_full_model_flow_guides_blender_review_accept_inspection_export_and_zip(self):
        # Blender 실행기만 대역으로 둔다. 나머지 등록/검수/전달 코드는 실제 경로를 지난다.
        template=self.root/'completed_worker_fixture';self.current.rename(template)
        raw=self.root/'new_raw.fbx';raw.write_bytes(b'new fixture model')
        self.flow.receive_model(raw,[],'Meshy fixture','모의','시험',replace_existing=True)
        def worker(job,**kwargs):
            manifest=json.loads((template/'manifest.json').read_text())
            for relative in manifest['outputs']:
                destination=job/relative;destination.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(template/relative,destination)
            result=json.loads((template/'result.json').read_text());result['job_id']=job.name
            result['options']=json.loads((job/'request.json').read_text())['options']
            (job/'result.json').write_text(json.dumps(result));finish_job(job)
        observations=self.fixture.fixture.observations
        class Inspector:
            tool_id,mode='fixture-guided-inspector','demo'
            def inspect(self,*,entrypoint):return {'observations':observations,'unverified':['모의 구조 검사']}
        app=self.app(['1','2','','','','확인','1','1','','확인','1','1','확인','1'])
        app.inspection_tool=Inspector()
        with patch('blender_console.run_job',side_effect=worker) as run,patch('blender_console.find_blender',return_value=Path('/bin/true')):
            app.guided_work(self.flow)
        run.assert_called_once()
        self.assertTrue(checked_delivery(self.flow).is_file())
        self.assertIn('팀에 보낼 파일:','\n'.join(self.output))
        for text in ['Blender 결과·비교 이미지','확인한 결과를 현재 모델로 등록','등록한 모델 기술 검수','언리얼 재질 준비·전달 ZIP']:
            self.assertIn(text,'\n'.join(self.output))

    def test_incomplete_blender_report_is_reviewed_then_offers_remediation(self):
        path=self.current/'result.json';result=json.loads(path.read_text())
        result['delivery_readiness']={'status':'needs_input','reasons':['원본 텍스처 보완 필요']}
        path.write_text(json.dumps(result))
        manifest_path=self.current/'manifest.json';manifest=json.loads(manifest_path.read_text())
        manifest['result']=fingerprint(path);manifest_path.write_text(json.dumps(manifest))
        before=self.flow.status();guide=next_action(self.flow)
        self.assertEqual(guide['action'],'review_blender')
        app=self.app(['1','0']);app.guided_work(self.flow)
        self.assertEqual(next_action(self.flow,app.guide_seen)['action'],'blender')
        self.assertEqual(self.flow.status(),before)
        self.assertFalse((self.current/(self.flow.folder.name+'_전달.zip')).exists())

    def test_result_acceptance_cancel_does_not_register_or_skip_human_confirmation(self):
        other=self.root/'different.fbx';other.write_bytes(b'different fixture')
        self.flow.receive_model(other,[],'fixture','모의','시험',replace_existing=True)
        before=self.flow.status()
        self.app(['1','1','','','0']).guided_work(self.flow)
        self.assertEqual(self.flow.status(),before)
        self.assertIn('확인한 결과를 현재 모델로 등록','\n'.join(self.output))

    def test_tampered_zip_is_never_announced_as_ready_or_overwritten(self):
        _,archive=export_prepared_bundle(self.flow,actor='모의',evidence='시험')
        with zipfile.ZipFile(archive,'a') as stream:stream.writestr('user_edit.txt','keep')
        before=fingerprint(archive)
        self.app(['1','0']).guided_work(self.flow)
        self.assertIn('이 단계는 완료되지 않았습니다','\n'.join(self.output))
        self.assertFalse(any('팀에 보낼 파일:' in line for line in self.output))
        self.assertEqual(fingerprint(archive),before)

    def test_changed_blender_artifact_goes_to_files_instead_of_accept_or_export(self):
        (self.current/'model.fbx').write_bytes(b'edited by user')
        guide=next_action(self.flow)
        self.assertEqual(guide['action'],'files')
        self.assertIn('변경',guide['why'])

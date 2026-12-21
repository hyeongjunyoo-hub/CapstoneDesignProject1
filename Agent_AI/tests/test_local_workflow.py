"""사용자가 겪은 대화→Blender 연결 누락과 미등록 모델 준비 흐름을 검증한다."""

import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from credentials import Credentials
from pipeline import Workflow
from local_workflow import discover_model_inputs,local_intent,next_step
from blender_console import prepare_interactive
from texture_roles import known_maps


class LocalWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        (self.root/'작업/creature_004').mkdir(parents=True)
        self.flow=Workflow(self.root/'작업/creature_004',mode='demo')
        self.flow.draft('오프라인 연결 시험')
        self.source=self.flow.folder/'텍스처/Meshy 다운로드';self.source.mkdir(parents=True)
        self.model=self.source/'Creature.FBX';self.model.write_bytes(b'offline FBX fixture')
        (self.source/'Creature_texture.png').write_bytes(b'offline texture fixture')
        self.output=[]
        self.client=SimpleNamespace(mode='demo',subscription=True,credentials=Credentials({'OPENAI_API_KEY':'sk-fake-local-route'}),
                                    prepare=Mock(),request=Mock())
    def tearDown(self):self.temp.cleanup()
    def app(self,answers):
        sequence=iter(answers)
        app=ConsoleApp(root=self.root,mode='demo',read=lambda _:next(sequence),write=self.output.append,
                       subscription_client=self.client)
        app.actor_name='모의 사용자'
        return app

    def test_user_question_opens_real_preparation_and_runner_once_without_ai_call(self):
        before=(self.flow.control/'state.json').read_bytes();raw=self.model.read_bytes()
        app=self.app(['이제 블렌더를 통해 메시 정리 및 리토폴로지 해야하는거 아니야?',
                      '2','','','','','확인','/돌아가기'])
        with patch('blender_console.run_job') as run,patch('blender_console.find_blender',return_value=Path('/bin/true')),patch(
                'blender_console.publish_result',side_effect=lambda job,work:job):
            app.chat(self.flow)
        run.assert_called_once();self.client.request.assert_not_called();self.client.prepare.assert_not_called()
        request=json.loads((run.call_args.args[0]/'request.json').read_text())
        self.assertEqual(request['options']['mode'],'remesh');self.assertFalse(request['options']['interior'])
        self.assertEqual(self.model.read_bytes(),raw)
        self.assertEqual((self.flow.control/'state.json').read_bytes(),before)

    def test_arrival_sentence_including_leading_slash_opens_local_screen(self):
        for question in ['제작해서 폴더에 텍스처와 fbx 넣어두었어','/  제작해서 폴더에 텍스처와 fbx 넣어두었어']:
            with self.subTest(question=question):
                app=self.app([question,'0','/돌아가기'])
                with patch('blender_console.run_job') as run:app.chat(self.flow)
                run.assert_not_called()
        self.client.request.assert_not_called()

    def test_explanations_and_negative_requests_do_not_start_preparation(self):
        for text in ['리토폴로지가 뭐야?','리메시와 리토폴로지 차이를 설명해줘',
                     '블렌더 리메시는 나중에 해줘','리메시 실행하지마','메시 정리하지 말고 그대로 둬']:
            self.assertIsNone(local_intent(text),text)

    def test_unknown_slash_command_is_not_sent_to_ai(self):
        self.app(['/ㅊ참고','/돌아가기']).chat(self.flow)
        self.client.request.assert_not_called()
        self.assertTrue(any('알 수 없는 명령' in line for line in self.output))

    def test_discovery_excludes_outputs_history_and_symlinks(self):
        for relative in ['Blender_정리/현재_결과/model.fbx','반환모델_원본/old/model.fbx','흐름/fake.fbx']:
            path=self.flow.folder/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'old')
        (self.source/'alias.fbx').symlink_to(self.model)
        outside=self.root/'outside';outside.mkdir();(outside/'outside.fbx').write_bytes(b'outside')
        (self.source/'linked_directory').symlink_to(outside,target_is_directory=True)
        self.assertEqual(discover_model_inputs(self.flow.folder),[self.model])

    def test_multiple_fbx_require_choice_and_cancel_never_creates_job(self):
        other=self.source/'Second.fbx';other.write_bytes(b'other')
        answers=iter(['2','',''])
        with patch('blender_console.prepare_job') as job,patch('blender_console.run_job') as run:
            prepare_interactive(flow=self.flow,root=self.root,read=lambda _:next(answers),write=self.output.append)
        job.assert_not_called();run.assert_not_called()
        self.assertTrue(any('여러 FBX' in line for line in self.output))

    def test_model_menu_allows_blender_before_raw_registration(self):
        before=self.flow.status();app=self.app(['1'])
        with patch.object(app,'prepare_blender') as prepare:app.receive_model(self.flow)
        prepare.assert_called_once_with(self.flow)
        self.assertEqual(self.flow.status(),before)
        self.assertIn('미등록 FBX',next_step(self.flow.folder,before))

    def test_separate_roughness_is_used_when_packed_map_is_also_present(self):
        names=['Creature_texture.png','Creature_texture_roughness.png','Creature_texture_metallic.png',
               'Creature_texture_metallic_roughness.png']
        maps=known_maps([self.source/name for name in names])
        self.assertEqual(set(maps),{'color','roughness','metallic'})
        self.assertEqual(maps['roughness'].name,'Creature_texture_roughness.png')
        self.assertNotIn('roughness',known_maps([self.source/names[-1]]))

    def test_incomplete_blender_result_does_not_skip_to_unreal_delivery(self):
        current=self.flow.folder/'Blender_정리/현재_결과';current.mkdir(parents=True)
        (current/'model.fbx').write_bytes(b'fixture')
        (current/'result.json').write_text(json.dumps({'errors':[],'delivery_readiness':{'status':'needs_input'}}))
        hint=next_step(self.flow.folder,self.flow.status())
        self.assertIn('보완',hint);self.assertNotIn('전달 ZIP',hint)

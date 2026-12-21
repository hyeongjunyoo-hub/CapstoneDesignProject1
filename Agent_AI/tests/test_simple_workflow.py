"""한국어 편집, 현재 대화 범위, 단순 제작/움직임/ZIP 연결을 실제 서비스 없이 시험한다."""
import json
import os
import pty
import select
import sys
import time
import unicodedata
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from concept import ConceptSession
from movement import generate_movement,current_movement
from pipeline import Workflow,fingerprint
from terminal_input import clean_line
from prepared_material import export_prepared_bundle
from guided_workflow import checked_delivery
import test_hybrid as hybrid
import test_prepared_material as prepared


class SimpleWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.fixture=hybrid.HybridTests();self.fixture.setUp()
        self.flow=self.fixture.flow;self.output=[]
    def tearDown(self):self.fixture.tearDown()
    def app(self,answers):
        values=iter(answers)
        app=ConsoleApp(root=self.fixture.root,mode='demo',read=lambda _:next(values),write=self.output.append,
            credentials=self.fixture.api_credentials,api_client=self.fixture.api,subscription_client=self.fixture.sub)
        app.actor_name='모의 사용자';return app
    def ready_image(self):
        self.flow.confirm_concept('모의','시험')
        self.app(['확인']).generate(self.flow)
    def selected(self):
        self.ready_image();self.flow.select_image(0,'모의','시험')

    def test_single_confirmation_saves_ai_draft_and_confirms_without_image_request(self):
        ConceptSession(self.flow,self.fixture.sub).ask('넓은 막의 초안을 작성해 줘')
        self.app(['확인']).confirm_ai_concept(self.flow)
        self.assertEqual(self.flow.status()['stage'],'generation_setup')
        self.assertEqual(self.flow.status()['concept_confirmation']['actor'],'모의 사용자')
        self.assertEqual(len(self.fixture.sub_calls),1);self.assertFalse(self.fixture.transport.calls)

    def test_cancel_confirmation_does_not_adopt_or_generate(self):
        ConceptSession(self.flow,self.fixture.sub).ask('초안')
        before=self.flow.status()
        self.app(['']).confirm_ai_concept(self.flow)
        self.assertEqual(self.flow.status(),before);self.assertFalse(self.fixture.transport.calls)

    def test_new_work_starts_with_references_and_skip_is_explicit(self):
        folder=self.fixture.root/'blank';folder.mkdir();flow=Workflow(folder,mode='demo')
        app=self.app(['2'])
        self.assertEqual(app.simple_guide(flow)['action'],'references')
        app.simple_references(flow)
        self.assertEqual(app.simple_guide(flow)['action'],'chat')
        self.assertEqual(flow.status()['reference_choice'],'without_references')
        self.assertFalse(self.fixture.sub_calls)

    def test_numbered_chat_can_confirm_and_return_without_slash_commands(self):
        self.app(['몸통 막을 오므려서 천천히 이동하는 생물','2','확인']).chat(self.flow,guided=True)
        self.assertEqual(self.flow.status()['stage'],'generation_setup')
        self.assertEqual(len(self.fixture.sub_calls),1)

    def test_final_input_only_and_control_bytes_never_reach_ai(self):
        app=self.app(['잘못\x7f된 입력','최종 생물'])
        text=app.ask('나:')
        ConceptSession(self.flow,self.fixture.sub).ask(text)
        saved=ConceptSession(self.flow).load()['turns']
        self.assertEqual(saved[0]['user'],'최종 생물')
        self.assertNotIn('잘못',json.dumps(self.fixture.sub_calls,ensure_ascii=False))
        self.assertTrue(any('제어문자' in s for s in self.output))
        self.assertEqual(clean_line(unicodedata.normalize('NFD','해파리')),'해파리')

    def test_reference_change_excludes_old_turn_from_new_payload_but_preserves_history(self):
        session=ConceptSession(self.flow,self.fixture.sub)
        session.ask('이전 컨셉 고유표식 XYZ')
        self.fixture.select()
        session.ask('새 참고로 새 방향')
        payload=self.fixture.sub_calls[-1][0]
        self.assertNotIn('XYZ',json.dumps(payload['input'],ensure_ascii=False))
        self.assertEqual(len(session.load()['turns']),2)

    def test_reset_context_preserves_all_records_and_excludes_prior_user_assistant(self):
        session=ConceptSession(self.flow,self.fixture.sub)
        session.ask('이전 입력 XYZ')
        before=self.flow.status()
        session.reset_context();session.ask('새 입력')
        self.assertNotIn('XYZ',json.dumps(self.fixture.sub_calls[-1][0]['input'],ensure_ascii=False))
        self.assertEqual(self.flow.status(),before)
        self.assertEqual(len(session.load()['turns']),2)

    def test_simple_full_concept_to_movement_and_meshy_prompt_keeps_cost_single_image(self):
        ConceptSession(self.flow,self.fixture.sub).ask('초안')
        # 확정→생성→이미지 선택→자동 움직임→Meshy 프롬프트. 외부 모델은 실행하지 않는다.
        self.app(['1','확인','1','확인','1','1','확인','1','0']).simple_work(self.flow)
        state=self.flow.status()
        self.assertEqual(state['stage'],'external_3d')
        self.assertTrue(current_movement(self.flow));self.assertTrue(state['meshy_request'])
        self.assertEqual(len(self.fixture.transport.calls),1)
        self.assertEqual(self.fixture.budget.status()['counts']['image'],1)
        self.assertEqual(len(self.fixture.sub_calls),2)
        self.assertEqual(ConceptSession(self.flow).load()['turns'][-1]['purpose'],'movement')
        self.assertIn('3D 생성 프롬프트 작성','\n'.join(self.output))

    def test_movement_is_short_proposal_bound_to_selected_concept_and_reused(self):
        self.selected()
        self.fixture.transport.answer={'reply':'몸통의 막을 천천히 오므린 뒤 펴며 나아갑니다. 뒤쪽 부속지는 물결처럼 따라 흔들립니다.',
                                       'draft_prompt':'','questions':[]}
        result=generate_movement(self.flow,self.fixture.sub)
        text=self.flow.checked(result['text']).read_text()
        self.assertIn('몸통의 막',text);self.assertIn('구현 결과가 아닙니다',text)
        self.assertEqual(generate_movement(self.flow,self.fixture.sub),result)
        self.assertEqual(len(self.fixture.sub_calls),1)
        self.assertEqual(self.flow.status()['stage'],'external_3d')
        self.assertEqual(len(self.fixture.transport.calls),1)

    def test_movement_failure_keeps_image_and_does_not_retry(self):
        self.selected();before=self.flow.status()
        self.fixture.transport.answer={'bad':'malformed'}
        app=self.app(['1','0']);app.simple_work(self.flow)
        self.assertEqual(len(self.fixture.sub_calls),1)
        self.assertEqual(self.flow.status(),before)
        self.assertIsNone(current_movement(self.flow))
        self.assertEqual(app.simple_guide(self.flow)['action'],'movement')

    def test_movement_does_not_replace_concept_draft_or_pollute_next_concept_chat(self):
        self.selected();session=ConceptSession(self.flow,self.fixture.sub)
        session.ask('컨셉 대화')
        self.fixture.transport.answer={'reply':'동작전용표식 MOVE_XYZ','draft_prompt':'','questions':[]}
        generate_movement(self.flow,self.fixture.sub)
        self.assertTrue(session.latest_draft()['answer']['draft_prompt'])
        self.fixture.transport.answer={'reply':'새 대화','draft_prompt':'new concept','questions':[]}
        session.ask('형태 재논의')
        self.assertNotIn('MOVE_XYZ',json.dumps(self.fixture.sub_calls[-1][0]['input'],ensure_ascii=False))

    def test_reopen_after_model_preserves_files_attempts_and_state_snapshot(self):
        self.selected();raw=self.fixture.root/'raw.fbx';raw.write_bytes(b'fixture')
        self.flow.receive_model(raw,[],'Meshy','모의','시험')
        before=self.flow.status();original=self.flow.checked(before['model']['entrypoint'])
        self.flow.reopen_design('모의','새 협의')
        after=self.flow.status()
        self.assertEqual(after['stage'],'draft');self.assertNotIn('model',after)
        self.assertEqual(after['attempts'],before['attempts'])
        archive=next(self.flow.control.glob('design_history_*.json'))
        self.assertEqual(json.loads(archive.read_text()),{k:v for k,v in before.items() if k not in {'stage_label','tool_connection'}})
        self.assertEqual(original.read_bytes(),b'fixture')

    def test_cancel_change_leaves_model_selection_conversation_unchanged(self):
        self.selected();before=self.flow.status()
        self.app(['2','']).change_design(self.flow)
        self.assertEqual(self.flow.status(),before)

    def test_new_default_open_work_uses_simple_screen(self):
        app=self.app(['0'])
        with patch.object(app,'simple_work') as simple,patch.object(app,'work_menu') as advanced:
            app.open_work('test_001')
        simple.assert_called_once();advanced.assert_not_called()


class MovementDeliveryTests(unittest.TestCase):
    def test_movement_is_in_zip_and_changed_notes_invalidate_delivery(self):
        fixture=prepared.PreparedMaterialTests();fixture.setUp()
        try:
            flow=fixture.flow;hy=hybrid.HybridTests();hy.setUp()
            try:
                generate_movement(flow,hy.sub)
                _,archive=export_prepared_bundle(flow,actor='모의',evidence='시험')
                self.assertEqual(checked_delivery(flow),archive)
                import zipfile
                with zipfile.ZipFile(archive) as stream:
                    name=flow.folder.name+'/생물_특성/움직임_특성.md'
                    self.assertIn(name,stream.namelist())
                    self.assertEqual(stream.read(name),flow.checked(flow.status()['movement']['text']).read_bytes())
                flow.checked(flow.status()['movement']['text']).write_text('수동 변경')
                with self.assertRaises(ValueError):checked_delivery(flow)
            finally:hy.tearDown()
        finally:fixture.tearDown()


@unittest.skipUnless(os.name=='posix','PTY UTF-8 input test')
class KoreanTerminalTests(unittest.TestCase):
    def terminal(self,data):
        tools=str(Path(__file__).resolve().parents[1]/'tools')
        code=(f'import sys,json;sys.path.insert(0,{tools!r});'
              'from terminal_input import enable_editing,read_line;enable_editing();'
              'x=read_line("INPUT> ");print("RESULT="+json.dumps(x,ensure_ascii=False),flush=True)')
        pid,fd=pty.fork()
        if pid==0:os.execv(sys.executable,[sys.executable,'-B','-c',code])
        output=b'';deadline=time.monotonic()+5
        try:
            while b'INPUT> ' not in output:
                if time.monotonic()>deadline:self.fail('terminal prompt timeout')
                if select.select([fd],[],[],.1)[0]:output+=os.read(fd,8192)
            os.write(fd,data)
            while time.monotonic()<deadline:
                if select.select([fd],[],[],.1)[0]:
                    try:output+=os.read(fd,8192)
                    except OSError:break
                if b'RESULT=' in output:break
            self.assertIn(b'RESULT=',output)
            return json.loads(output.decode('utf-8').split('RESULT=')[-1].split('\r')[0].strip())
        finally:
            os.close(fd)
            if os.waitpid(pid,os.WNOHANG)[0]==0:
                import signal
                os.kill(pid,signal.SIGTERM);os.waitpid(pid,0)
    def test_korean_backspace_deletes_characters_not_utf8_bytes(self):
        self.assertEqual(self.terminal('한글입력'.encode()+b'\x7f'*4+'새 생물'.encode()+b'\n'),'새 생물')
    def test_clear_line_and_retype_does_not_leave_old_text(self):
        self.assertEqual(self.terminal('잘못 쓴 컨셉'.encode()+b'\x15'+'올바른 컨셉'.encode()+b'\n'),'올바른 컨셉')
    def test_cursor_move_then_delete_and_insert_in_korean(self):
        self.assertEqual(self.terminal('해파리'.encode()+b'\x1b[D\x7f'+'물'.encode()+b'\n'),'해물리')

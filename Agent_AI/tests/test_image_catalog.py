"""과거 후보 목록·컨셉 연결·취소/변경 방지를 실제 서비스 없이 검증한다."""
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agent import ConsoleApp
from concept import ConceptSession
from image_catalog import image_catalog
from meshy_request import save_meshy_request
from movement import generate_movement
from pipeline import Workflow
from openai_client import OpenAIImageTool
import test_hybrid as hybrid


class ImageCatalogTests(unittest.TestCase):
    def setUp(self):
        self.fixture=hybrid.HybridTests();self.fixture.setUp()
        self.flow=self.fixture.flow;self.output=[]
    def tearDown(self):self.fixture.tearDown()
    def app(self,answers):
        values=iter(answers)
        app=ConsoleApp(root=self.fixture.root,mode='demo',read=lambda _:next(values),write=self.output.append,
            credentials=self.fixture.api_credentials,api_client=self.fixture.api,subscription_client=self.fixture.sub)
        app.actor_name='모의';app.simple_mode=True;return app
    def generate(self):
        tool=OpenAIImageTool(self.fixture.api,self.flow)
        self.flow.confirm_concept('모의','시험')
        self.flow.authorize_generation(tool.tool_id,None,None,'모의','시험')
        self.flow.generate(tool)
    def two_concepts(self,*,change_reference=False):
        self.fixture.select();self.generate();self.old=self.flow.status()
        self.flow.reopen_design('모의','새 협의')
        if change_reference:
            self.flow.set_references([(self.fixture.source,'새 무늬만 참고')],'모의','범위 확인')
        self.flow.draft('새 컨셉으로 생성한 두 번째 후보')
        self.generate();self.new=self.flow.status()

    def test_current_and_previous_concepts_are_both_listed_and_readonly(self):
        self.two_concepts()
        before=(self.flow.control/'state.json').read_bytes()
        candidates=image_catalog(self.flow)
        self.assertEqual(len(candidates),2)
        self.assertFalse(candidates[0]['historical']);self.assertTrue(candidates[1]['historical'])
        self.assertEqual(candidates[1]['context']['prompt'],self.old['prompt'])
        self.assertEqual(candidates[1]['context']['revision'],self.old['revision'])
        self.assertEqual((self.flow.control/'state.json').read_bytes(),before)
        self.assertTrue(all(c['problem'] is None for c in candidates))

    def test_previous_image_restores_its_prompt_references_and_preserves_current_snapshot_cost(self):
        self.two_concepts(change_reference=True)
        budget=self.fixture.budget.status();attempts=self.new['attempts']
        self.app(['2','확인']).select_image(self.flow)
        state=self.flow.status()
        self.assertEqual(state['selected'],self.old['images'][0]);self.assertEqual(state['stage'],'external_3d')
        for key in ('prompt','references','reference_consent','concept_confirmation'):
            self.assertEqual(state[key],self.old[key])
        self.assertGreater(state['revision'],self.new['revision'])
        self.assertEqual(state['attempts'],attempts);self.assertEqual(self.fixture.budget.status(),budget)
        saved=json.loads(self.flow.checked(state['history'][-1]['details']['previous_state']).read_text())
        self.assertEqual(saved['images'],self.new['images'])
        self.assertTrue(self.flow.checked(self.new['images'][0]).is_file())
        self.assertNotIn('generation_permission',state)

    def test_new_meshy_and_movement_use_previous_selected_concept_after_restore(self):
        self.two_concepts(change_reference=True)
        self.app(['2','확인']).select_image(self.flow)
        result=generate_movement(self.flow,self.fixture.sub)
        data=json.loads(self.flow.checked(result['data']).read_text())
        self.assertEqual(data['source']['prompt'],self.old['prompt'])
        payload=json.dumps(self.fixture.sub_calls[-1][0],ensure_ascii=False)
        self.assertNotIn('새 무늬만 참고',payload)
        self.assertIn('넓은 지느러미',payload)
        request=save_meshy_request(self.flow)
        data=json.loads(self.flow.checked(request['data']).read_text())
        self.assertEqual(data['source']['selected'],self.old['images'][0])
        self.assertEqual(data['source']['concept_prompt'],self.old['prompt'])

    def test_cancel_previous_selection_keeps_current_design_and_api_counts(self):
        self.two_concepts()
        before=self.flow.status();budget=self.fixture.budget.status()
        self.app(['2','']).select_image(self.flow)
        self.assertEqual(self.flow.status(),before);self.assertEqual(self.fixture.budget.status(),budget)
        self.assertIn('이전 컨셉','\n'.join(self.output))

    def test_current_first_item_keeps_existing_selection_behavior(self):
        self.two_concepts()
        self.app(['1','확인']).select_image(self.flow)
        state=self.flow.status()
        self.assertEqual(state['selected'],self.new['images'][0]);self.assertEqual(state['prompt'],self.new['prompt'])
        self.assertEqual(state['revision'],self.new['revision'])

    def test_same_context_two_images_are_both_current_candidates(self):
        self.generate()
        self.flow.retry_generation('모의','같은 컨셉 추가')
        self.flow.generate(OpenAIImageTool(self.fixture.api,self.flow))
        candidates=image_catalog(self.flow)
        self.assertEqual(len(candidates),2);self.assertFalse(any(c['historical'] for c in candidates))
        self.app(['2','확인']).select_image(self.flow)
        self.assertEqual(self.flow.status()['selected'],candidates[1]['image'])

    def test_missing_or_changed_old_image_is_visible_but_cannot_be_selected(self):
        self.two_concepts()
        self.flow.checked(self.old['images'][0]).write_bytes(b'edited fixture')
        before=self.flow.status()
        self.app(['2']).select_image(self.flow)
        self.assertEqual(self.flow.status(),before)
        self.assertIn('선택 불가','\n'.join(self.output))

    def test_missing_old_prompt_is_not_silently_bound_to_new_prompt(self):
        self.two_concepts()
        self.flow.checked(self.old['prompt']).unlink()
        self.assertIsNotNone(image_catalog(self.flow)[1]['problem'])
        before=self.flow.status();self.app(['2']).select_image(self.flow)
        self.assertEqual(self.flow.status(),before)

    def test_orphan_file_is_visible_without_fabricated_context(self):
        self.generate()
        folder=self.flow.folder/'이미지_원본/unknown';folder.mkdir()
        (folder/'candidate.png').write_bytes(b'orphan fixture')
        catalog=image_catalog(self.flow)
        self.assertEqual(len(catalog),2);self.assertIn('출처 확인',catalog[1]['problem'])
        before=self.flow.status();self.app(['2']).select_image(self.flow)
        self.assertEqual(self.flow.status(),before)

    def test_stale_catalog_is_rejected_if_design_changed_since_preview(self):
        self.two_concepts();candidate=image_catalog(self.flow)[1];revision=self.new['revision']
        self.flow.draft('표시 후 새 컨셉')
        before=self.flow.status()
        with self.assertRaises(ValueError):
            self.flow.select_historical_image(candidate,'모의','선택',expected_revision=revision)
        self.assertEqual(self.flow.status(),before)

    def test_switch_can_be_reconstructed_after_restart_without_duplicates(self):
        self.two_concepts();self.app(['2','확인']).select_image(self.flow)
        restarted=Workflow(self.flow.folder,mode='demo')
        candidates=image_catalog(restarted)
        self.assertEqual(len(candidates),2)
        self.assertEqual(candidates[0]['image'],self.old['images'][0])
        self.assertEqual(candidates[1]['image'],self.new['images'][0])
        self.assertTrue(all(c['problem'] is None for c in candidates))

    def test_single_image_message_does_not_suggest_nonexistent_second_number(self):
        self.generate();self.app(['']).select_image(self.flow)
        message='\n'.join(self.output)
        self.assertIn('저장 이미지 1장',message);self.assertNotIn('1번·2번',message)

    def modeling_history(self, background):
        self.generate(); original=self.flow.status()['images'][0]
        folder=self.flow.folder/'3D입력_원본/fixture';folder.mkdir(parents=True)
        file=folder/'gray.png';file.write_bytes(self.flow.checked(original).read_bytes())
        gray={**self.flow.artifact(file),'source_image':original,'purpose':'meshy_input',
              'requested_background':background,'alpha_check':{'status':'unverified'}}
        with self.flow.edit() as state:
            state['images'].append(gray)
            self.flow.save(state,'modeling_image_requires_human',gray)
        self.flow.reopen_design('모의','새 협의');self.flow.draft('새 컨셉');self.generate()
        return original,gray

    def test_previous_gray_image_restores_its_color_source_for_material_link(self):
        original,gray=self.modeling_history('opaque')
        candidate=next(c for c in image_catalog(self.flow) if c['image']==gray)
        self.flow.select_historical_image(candidate,'모의','선택',expected_revision=self.flow.status()['revision'])
        self.assertEqual(self.flow.status()['selected'],gray)
        self.assertIn(original,self.flow.status()['images'])
        self.assertTrue(all(c['problem'] is None for c in image_catalog(self.flow)))

    def test_previous_unverified_transparent_image_still_cannot_be_selected(self):
        _,gray=self.modeling_history('transparent')
        candidate=next(c for c in image_catalog(self.flow) if c['image']==gray)
        before=self.flow.status()
        with self.assertRaisesRegex(ValueError,'투명 배경'):
            self.flow.select_historical_image(candidate,'모의','선택',expected_revision=before['revision'])
        self.assertEqual(self.flow.status(),before)

    def test_other_creature_images_never_appear(self):
        self.generate()
        other=self.fixture.root/'작업/other/이미지_원본/run';other.mkdir(parents=True)
        (other/'candidate.png').write_bytes(b'other creature')
        self.assertEqual(len(image_catalog(self.flow)),1)


if __name__=='__main__':unittest.main()

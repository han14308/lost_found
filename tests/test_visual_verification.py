"""Offline tests for actual image verification and corrected-description retries."""
import base64
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('OPENAI_API_KEY', 'unit-test-no-network')
from agents import nodes
from agents.legacy_categories import CATEGORIES, CLASSIFICATION_RULES
from agents.graph import after_verification


class VisualVerificationTests(unittest.TestCase):
    def setUp(self):
        for name in ['classifier','ver_llm']:
            model_patch=patch.object(nodes,name)
            model_patch.start()
            self.addCleanup(model_patch.stop)
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.photo=Path(self.temp.name)/'masked.jpg'
        self.photo.write_bytes(b'masked-photo-bytes')
        self.state={'report':{'date':'2026-12-01','place':'test'},
                    'photo_desc':'헤드폰으로 보임', 'masked_photo_path':str(self.photo),
                    'photo_path':str(Path(self.temp.name)/'original-secret.jpg'),
                    'item':{'category':'전자기기','sub_category':'기타용품','item_name':'헤드폰','features':{}},'tries':0}

    def test_verifier_receives_masked_image_not_original(self):
        with patch.object(nodes.ver_llm,'invoke',return_value=nodes.Check(ok=True,problems=[],to_check=[])) as invoke:
            result=nodes.verification(self.state)
        content=invoke.call_args.args[0][1].content
        data=next(c['image_url']['url'] for c in content if c['type']=='image_url')
        self.assertEqual(base64.b64decode(data.split(',')[1]),b'masked-photo-bytes')
        self.assertEqual(result['verification_photo_checks'],1)

    def test_visual_correction_replaces_stale_description_for_retry(self):
        check=nodes.Check(ok=False,error_scope="major",problems=['노트북을 헤드폰으로 오인'],to_check=[],corrected_photo_desc='LG 로고가 있는 닫힌 노트북과 충전 케이블')
        with patch.object(nodes.ver_llm,'invoke',return_value=check):
            result=nodes.verification(self.state)
        state={**self.state,**result}
        self.assertEqual(after_verification(state),'revision')
        extract=nodes.Extract(category='컴퓨터',sub_category='노트북',item_name='LG 노트북',color=nodes.COLORS[0],features=[])
        with patch.object(nodes.classifier,'classify',return_value=(extract,'컴퓨터',[])) as invoke, patch.object(nodes,'describe_photo') as describe:
            registered=nodes.registration(state)
        self.assertIn('닫힌 노트북',invoke.call_args.args[0][0]['text'])
        self.assertNotIn('헤드폰으로 보임',invoke.call_args.args[0][0]['text'])
        describe.assert_not_called()
        self.assertEqual(registered['item']['sub_category'],'노트북')

    def test_missing_masked_file_does_not_fall_back_to_original(self):
        self.photo.unlink()
        with patch.object(nodes.ver_llm,'invoke') as invoke:
            result=nodes.verification(self.state)
        invoke.assert_not_called()
        self.assertTrue(result['problems'])
        self.assertEqual(result['tries'],1)

    def test_legacy_state_masks_before_sending_photo(self):
        state={k:v for k,v in self.state.items() if k!='masked_photo_path'}
        with patch.object(nodes,'mask_photo',return_value=(str(self.photo),[])) as mask, patch.object(nodes.ver_llm,'invoke',return_value=nodes.Check(ok=True,problems=[],to_check=[])):
            result=nodes.verification(state)
        mask.assert_called_once_with(state['photo_path'])
        self.assertEqual(result['verification_photo_checks'],1)

    def test_mask_failure_does_not_send_unmasked_photo(self):
        state={k:v for k,v in self.state.items() if k!='masked_photo_path'}
        with patch.object(nodes,'mask_photo',side_effect=RuntimeError('failed')), patch.object(nodes.ver_llm,'invoke') as invoke:
            result=nodes.verification(state)
        invoke.assert_not_called()
        self.assertTrue(result['problems'])

    def test_text_only_intake_and_false_without_problem_still_retry(self):
        state={**self.state,'masked_photo_path':None,'photo_path':None}
        with patch.object(nodes.ver_llm,'invoke',return_value=nodes.Check(ok=False,error_scope="major",problems=[],to_check=[])) as invoke:
            result=nodes.verification(state)
        self.assertEqual(len(invoke.call_args.args[0][1].content),1)
        self.assertEqual(result['verification_photo_checks'],0)
        self.assertEqual(after_verification({**state,**result}),'revision')

    def test_rules_shared_by_registration_and_verification(self):
        self.assertEqual(CATEGORIES['카드'],['카드','기타카드'])
        for prompt in [nodes.REG_PROMPT,nodes.VER_PROMPT]:
            self.assertIn(CLASSIFICATION_RULES,prompt)
            self.assertIn('스타벅스',prompt)
            self.assertIn('전자기기 > 태블릿',prompt)


if __name__=='__main__':unittest.main()

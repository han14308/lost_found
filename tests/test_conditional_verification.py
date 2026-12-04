"""Exercise legacy other-items-only verification through the actual graph."""
import unittest
from unittest.mock import patch
from tests import test_bounded_classification as fixtures
from agents import graph, retry_policy
from agents.classification import MajorRoute


class ConditionalVerificationTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.BoundedClassificationTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        p = patch.object(retry_policy, 'ENABLE_MINOR_RECLASSIFICATION', False)
        p.start(); self.addCleanup(p.stop)
        self.flow = graph.assemble(self.fx.saver, pipeline="legacy")

    def routes(self, *majors):
        self.fx.classifier.router.invoke.side_effect = [MajorRoute(category=m, reason='물품 형태') for m in majors]

    def run_flow(self, **extra):
        out = self.flow.invoke({**self.fx.initial, **extra}, self.fx.config)
        self.assertIn('__interrupt__', out)
        self.assertLessEqual(out['revision_count'], 1)
        return out

    def test_other_items_are_verified(self):
        self.routes('기타물품')
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (1, 1, 1))
        self.assertEqual(out['classification_status'], 'verified')
        self.assertEqual(self.fx.verifier.invoke.call_args.args[0][1].content[1]['type'], 'image_url')

    def test_all_other_majors_skip_verification_even_if_minor_is_other(self):
        for major in self.fx.classifier.specialists:
            if major == '기타물품': continue
            with self.subTest(major=major):
                self.fx.config['configurable']['thread_id'] = major
                self.routes(major)
                result = self.fx.result(major)
                if '기타' in self.fx.classifier.schemas[major].model_fields['sub_category'].annotation.__args__:
                    result = result.model_copy(update={'sub_category': '기타'})
                self.fx.classifier.specialists[major].invoke.return_value = result
                out = self.run_flow()
                self.fx.verifier.invoke.assert_not_called()
                self.assertEqual(out['classification_status'], 'unverified')

    def test_corrected_major_skips_second_verification(self):
        self.routes('기타물품', '서류')
        self.fx.verifier.invoke.return_value = self.fx.check('major', corrected_photo_desc='종이 통장 표지와 제본')
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (2, 2, 1))
        self.assertEqual(out['item']['category'], '서류')
        self.assertEqual(out['revision_count'], 1)
        self.assertEqual(out['classification_status'], 'unverified')
        self.assertIn('종이 통장', self.fx.classifier.router.invoke.call_args.args[0][1].content[0]['text'])

    def test_remaining_other_items_are_rechecked_within_shared_budget(self):
        self.routes('기타물품', '기타물품')
        self.fx.verifier.invoke.side_effect = [self.fx.check('major'), self.fx.check('none')]
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (2, 2, 2))
        self.assertEqual(out['classification_status'], 'verified')
        self.assertEqual(out['revision_count'], 1)

    def test_repeated_failure_stops_for_human_review(self):
        self.routes('기타물품', '기타물품')
        self.fx.verifier.invoke.return_value = self.fx.check('major')
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (2, 2, 2))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_specialist_and_verifier_share_one_retry(self):
        self.routes('카드', '기타물품')
        self.fx.classifier.specialists['카드'].invoke.return_value = self.fx.result('카드', True)
        self.fx.verifier.invoke.return_value = self.fx.check('major')
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (2, 2, 1))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_minor_error_does_not_trigger_disabled_minor_retry(self):
        self.routes('기타물품')
        self.fx.verifier.invoke.return_value = self.fx.check('minor')
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (1, 1, 1))
        self.assertEqual(out['classification_status'], 'review_required')
        self.assertEqual(out['revision_count'], 0)

    def test_resume_preserves_the_conditional_route_and_budget(self):
        self.routes('기타물품', '서류')
        self.fx.verifier.invoke.return_value = self.fx.check('major')
        out = self.flow.invoke(self.fx.initial, self.fx.config, interrupt_after=['revision'])
        self.assertEqual(out['revision_count'], 1)
        out = graph.assemble(self.fx.saver, pipeline="legacy").invoke(None, self.fx.config)
        self.assertIn('__interrupt__', out)
        self.assertEqual(out['item']['category'], '서류')
        self.assertEqual(self.fx.calls(), (2, 2, 1))


if __name__ == '__main__': unittest.main()

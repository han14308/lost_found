"""Real graph tests for the explicit no-verifier path, with no network or DB."""
import unittest
from langgraph.types import Command
from tests import test_bounded_classification as fixtures
from agents import graph


class NoFinalVerificationTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.BoundedClassificationTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.flow = graph.assemble(self.fx.saver, enable_verification=False)
        self.assertNotIn('verification', self.flow.get_graph().nodes)

    def run_flow(self, **extra):
        out = self.flow.invoke({**self.fx.initial, **extra}, self.fx.config)
        self.assertIn('__interrupt__', out)
        self.fx.verifier.invoke.assert_not_called()
        self.assertLessEqual(out['revision_count'], 1)
        self.assertFalse(out['revision_pending'])
        self.assertIn(out['classification_status'], {'unverified', 'review_required'})
        self.assertFalse(any(h['to_agent'] == 'verification_agent' for h in out['handoffs']))
        return out

    def test_explicit_disable_skips_verifier_and_still_waits_for_human(self):
        out = self.run_flow(to_check=['stale verifier output'])
        self.assertEqual(self.fx.calls(), (1, 1, 0))
        self.assertEqual(out['classification_status'], 'unverified')
        self.assertNotIn('stale verifier output', out['to_check'])

    def test_specialist_mismatch_gets_one_major_retry(self):
        self.fx.classifier.specialists['카드'].invoke.return_value = self.fx.result('카드', True)
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (2, 2, 0))
        self.assertEqual(out['revision_count'], 1)
        self.assertEqual(out['classification_status'], 'unverified')

    def test_repeated_mismatch_stops_with_review_required(self):
        for major in ['카드', '전자기기']:
            self.fx.classifier.specialists[major].invoke.return_value = self.fx.result(major, True)
        out = self.run_flow()
        self.assertEqual(self.fx.calls(), (2, 2, 0))
        self.assertEqual(out['classification_status'], 'review_required')
        self.assertTrue(out['problems'])

    def test_exhausted_budget_does_not_restart(self):
        self.fx.classifier.specialists['카드'].invoke.return_value = self.fx.result('카드', True)
        out = self.run_flow(revision_count=1)
        self.assertEqual(self.fx.calls(), (1, 1, 0))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_user_selected_major_is_preserved(self):
        self.fx.classifier.specialists['카드'].invoke.return_value = self.fx.result('카드', True)
        out = self.run_flow(report={**self.fx.initial['report'], 'category_main':'카드'})
        self.assertEqual(self.fx.calls(), (0, 1, 0))
        self.assertEqual(out['item']['category'], '카드')
        self.assertEqual(out['classification_status'], 'review_required')

    def test_resume_preserves_retry_budget_without_verifier(self):
        self.fx.classifier.specialists['카드'].invoke.return_value = self.fx.result('카드', True)
        out = self.flow.invoke(self.fx.initial, self.fx.config, interrupt_after=['revision'])
        self.assertEqual(out['revision_count'], 1)
        out = graph.assemble(self.fx.saver, enable_verification=False).invoke(None, self.fx.config)
        self.assertIn('__interrupt__', out)
        self.assertEqual(self.fx.calls(), (2, 2, 0))
        self.assertEqual(out['revision_count'], 1)

    def test_human_revision_keeps_budget(self):
        self.run_flow(revision_count=1)
        out = self.flow.invoke(Command(resume={'action':'수정요청','comment':'다시 확인'}), self.fx.config)
        self.assertIn('__interrupt__', out)
        self.assertEqual(out['revision_count'], 1)
        self.assertEqual(self.fx.calls(), (2, 2, 0))


if __name__ == '__main__':
    unittest.main()

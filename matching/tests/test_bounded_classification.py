"""Exercise the real LangGraph loop with deterministic models, without API/DB calls."""
import itertools
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('OPENAI_API_KEY', 'unit-test-no-network')
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from agents import graph, nodes, retry_policy
from agents.classification import HierarchicalClassifier, MajorRoute
from agents.retry_policy import MAX_REVISIONS, reserve_revision, revision_count


class BoundedClassificationTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(retry_policy, "ENABLE_MINOR_RECLASSIFICATION", True)
        p.start()
        self.addCleanup(p.stop)
        llm = Mock()
        llm.with_structured_output.side_effect = lambda *a, **kw: Mock()
        self.classifier = HierarchicalClassifier(llm, nodes.Extract)
        self.classifier.router.invoke.side_effect = [
            MajorRoute(category='카드', reason='카드 모양'),
            MajorRoute(category='전자기기', reason='화면과 버튼'),
        ]
        for major in self.classifier.specialists:
            self.classifier.specialists[major].invoke.return_value = self.result(major)
        self.verifier = Mock()
        self.verifier.invoke.return_value = self.check('none')
        for name, replacement in [('classifier', self.classifier), ('ver_llm', self.verifier)]:
            p = patch.object(nodes, name, replacement)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(graph, 'privacy', lambda state: {'draft': {}})
        p.start()
        self.addCleanup(p.stop)
        self.saver = InMemorySaver()
        self.flow = graph.assemble(self.saver, enable_verification=True)
        self.config = {'configurable': {'thread_id': 'test'}, 'recursion_limit': 12}
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        photo = Path(self.temp.name) / 'masked.jpg'
        photo.write_bytes(b'masked-test-image')
        self.initial = {'report': {'date': '2026-12-01', 'place': 'test'},
                        'photo_desc': '사진 설명', 'masked_photo_path': str(photo)}

    def result(self, major, mismatch=False):
        return self.classifier.schemas[major](
            category=major, sub_category=nodes.CATEGORIES[major][0], item_name='물품',
            color=nodes.COLORS[0], features=[], route_mismatch=mismatch,
            suggested_category='전자기기' if major == '카드' else '카드', reason='사진 근거')

    def check(self, scope, **kwargs):
        return nodes.Check(ok=scope == 'none', error_scope=scope,
                           problems=[] if scope == 'none' else ['사진 근거로 수정'],
                           to_check=[], **kwargs)

    def calls(self):
        return (self.classifier.router.invoke.call_count,
                sum(m.invoke.call_count for m in self.classifier.specialists.values()),
                self.verifier.invoke.call_count)

    def run_flow(self, **extra):
        out = self.flow.invoke({**self.initial, **extra}, self.config)
        self.assertIn('__interrupt__', out)  # Await actual human approval, never auto-publish.
        self.assertLessEqual(out['revision_count'], MAX_REVISIONS)
        self.assertFalse(out['revision_pending'])
        self.assertIn(out['classification_status'], {'verified', 'review_required'})
        return out

    def test_normal_path_checks_both_levels_and_photo_once(self):
        out = self.run_flow()
        self.assertEqual(self.calls(), (1, 1, 1))
        self.assertEqual((out['revision_count'], out['classification_status']), (0, 'verified'))
        content = self.verifier.invoke.call_args.args[0][1].content
        self.assertIn('기타카드', content[0]['text'])
        self.assertEqual(content[1]['type'], 'image_url')

    def test_minor_error_keeps_major_and_rechecks_once(self):
        self.verifier.invoke.side_effect = [self.check('minor'), self.check('none')]
        out = self.run_flow()
        self.assertEqual(self.calls(), (1, 2, 2))
        self.assertEqual(out['item']['category'], '카드')
        self.assertEqual(out['classification_status'], 'verified')
        self.assertEqual(out['revision_count'], 1)

    def test_minor_disabled_preserves_candidate_and_requests_review(self):
        with patch.object(retry_policy, 'ENABLE_MINOR_RECLASSIFICATION', False):
            self.verifier.invoke.return_value = self.check('minor')
            out = self.run_flow()
        self.assertEqual(self.calls(), (1, 1, 1))
        self.assertEqual(out['item']['category'], '카드')
        self.assertEqual(out['revision_count'], 0)
        self.assertEqual(out['classification_status'], 'review_required')
        self.assertTrue(out['problems'])

    def test_minor_disabled_keeps_major_correction(self):
        with patch.object(retry_policy, 'ENABLE_MINOR_RECLASSIFICATION', False):
            self.test_major_error_reroutes_and_rechecks_once()

    def test_minor_disabled_keeps_specialist_mismatch_correction(self):
        with patch.object(retry_policy, 'ENABLE_MINOR_RECLASSIFICATION', False):
            self.test_specialist_mismatch_returns_to_major_not_direct_transfer()

    def test_minor_disabled_all_error_combinations_terminate(self):
        with patch.object(retry_policy, 'ENABLE_MINOR_RECLASSIFICATION', False):
            self.test_all_64_disagreement_and_verifier_combinations_terminate()

    def test_major_error_reroutes_and_rechecks_once(self):
        self.verifier.invoke.side_effect = [self.check('major'), self.check('none')]
        out = self.run_flow()
        self.assertEqual(self.calls(), (2, 2, 2))
        self.assertEqual(out['item']['category'], '전자기기')
        self.assertEqual(out['classification_status'], 'verified')
        feedback = self.classifier.router.invoke.call_args.args[0][0].content
        self.assertIn('사진 근거로 수정', feedback)

    def test_specialist_mismatch_returns_to_major_not_direct_transfer(self):
        self.classifier.specialists['카드'].invoke.return_value = self.result('카드', True)
        out = self.run_flow()
        self.assertEqual(self.calls(), (2, 2, 1))
        self.assertEqual(out['revision_count'], 1)
        self.assertIn('대분류 불일치', self.classifier.router.invoke.call_args.args[0][0].content)

    def test_specialist_then_verifier_share_budget(self):
        self.classifier.specialists['카드'].invoke.return_value = self.result('카드', True)
        self.verifier.invoke.return_value = self.check('minor')
        out = self.run_flow()
        self.assertEqual(self.calls(), (2, 2, 1))
        self.assertEqual(out['classification_status'], 'review_required')
        self.assertTrue(out['problems'])

    def test_minor_retry_cannot_start_another_major_retry(self):
        self.classifier.specialists['카드'].invoke.side_effect = [self.result('카드'), self.result('카드', True)]
        self.verifier.invoke.side_effect = [self.check('minor'), self.check('major')]
        out = self.run_flow()
        self.assertEqual(self.calls(), (1, 2, 2))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_repeated_specialist_disagreement_is_not_silently_approved(self):
        for major in ['카드', '전자기기']:
            self.classifier.specialists[major].invoke.return_value = self.result(major, True)
        out = self.run_flow()
        self.assertEqual(self.calls(), (2, 2, 1))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_uncertain_photo_stops_without_retry(self):
        self.verifier.invoke.return_value = self.check('uncertain')
        out = self.run_flow()
        self.assertEqual(self.calls(), (1, 1, 1))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_conflicting_verifier_fields_do_not_pass(self):
        self.verifier.invoke.return_value = nodes.Check(ok=True, error_scope='minor', problems=[], to_check=[])
        out = self.run_flow()
        self.assertEqual(self.calls(), (1, 2, 2))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_existing_exhausted_budget_is_not_reset(self):
        self.verifier.invoke.return_value = self.check('major')
        out = self.run_flow(revision_count=1, tries=0)
        self.assertEqual(self.calls(), (1, 1, 1))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_budget_is_checkpointed_before_retry_and_survives_rebuild(self):
        self.verifier.invoke.return_value = self.check('major')
        out = self.flow.invoke(self.initial, self.config, interrupt_after=['revision'])
        self.assertEqual(out['revision_count'], 1)
        self.assertTrue(out['revision_pending'])
        self.assertEqual(self.calls(), (1, 1, 1))
        resumed = graph.assemble(self.saver, enable_verification=True).invoke(None, self.config)
        self.assertIn('__interrupt__', resumed)
        self.assertEqual(resumed['revision_count'], 1)
        self.assertEqual(resumed['classification_status'], 'review_required')
        self.assertEqual(self.calls(), (2, 2, 2))

    def test_human_revision_does_not_reset_auto_budget(self):
        self.verifier.invoke.return_value = self.check('minor')
        self.run_flow()
        self.assertEqual(self.calls(), (1, 2, 2))
        for index in range(2):
            out = self.flow.invoke(Command(resume={'action': '수정요청', 'comment': '특징 확인'}), self.config)
            self.assertIn('__interrupt__', out)
            self.assertEqual(out['revision_count'], 1)
            self.assertEqual(out['classification_status'], 'review_required')
            # Human-requested new classification is allowed, but no fresh automatic retry.
            if index == 0:
                self.classifier.router.invoke.side_effect = None
                self.classifier.router.invoke.return_value = MajorRoute(category='카드', reason='형태')
        before = self.calls()
        out = self.flow.invoke(Command(resume={'action': '수정요청', 'comment': '다시'}), self.config)
        self.assertIn('__interrupt__', out)
        self.assertEqual(out['status'], 'revise_limit')
        self.assertEqual(self.calls(), before)

    def test_user_selected_major_is_preserved_without_useless_reroute(self):
        self.classifier.specialists['카드'].invoke.return_value = self.result('카드', True)
        out = self.run_flow(report={**self.initial['report'], 'category_main': '카드'})
        self.assertEqual(self.calls(), (0, 1, 1))
        self.assertEqual(out['classification_status'], 'review_required')

    def test_invalid_and_legacy_counters_fail_closed(self):
        for count in [-1, None, '0', True]:
            with self.subTest(count=count):
                state = {'revision_count': count, 'tries': 2, 'revision_target': 'major'}
                self.assertGreaterEqual(revision_count(state), 1)
                self.assertFalse(reserve_revision(state)['revision_pending'])
        legacy = {'classification_trace': [{'route_mismatch': True}]}
        self.assertEqual(revision_count(legacy), 1)

    def test_all_64_disagreement_and_verifier_combinations_terminate(self):
        scopes = ['none', 'major', 'minor', 'uncertain']
        for first, second, scope1, scope2 in itertools.product([False, True], [False, True], scopes, scopes):
            with self.subTest(first=first, second=second, scope1=scope1, scope2=scope2):
                self.classifier.router.invoke.reset_mock()
                self.classifier.router.invoke.side_effect = [
                    MajorRoute(category='카드', reason='카드'), MajorRoute(category='전자기기', reason='기기')]
                for model in self.classifier.specialists.values():
                    model.invoke.reset_mock()
                self.classifier.specialists['카드'].invoke.side_effect = [self.result('카드', first), self.result('카드', second)]
                self.classifier.specialists['전자기기'].invoke.return_value = self.result('전자기기', second)
                self.verifier.invoke.reset_mock()
                self.verifier.invoke.side_effect = [self.check(scope1), self.check(scope2)]
                self.config['configurable']['thread_id'] = f'{first}-{second}-{scope1}-{scope2}'
                out = self.run_flow()
                router, specialist, verifier = self.calls()
                self.assertLessEqual(router, 2)
                self.assertLessEqual(specialist, 2)
                self.assertLessEqual(verifier, 2)
                self.assertLessEqual(sum(self.calls()), 6)
                self.assertEqual(bool(out['problems']), out['classification_status'] == 'review_required')


if __name__ == '__main__':
    unittest.main()

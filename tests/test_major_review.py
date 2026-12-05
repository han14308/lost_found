import itertools
import unittest
from unittest.mock import Mock, patch
from langgraph.types import Command
from tests import test_bounded_classification as fixtures
from agents import graph, major_review as mr
from agents.classification import MajorRoute


class MajorReviewTests(unittest.TestCase):
    def setUp(self):
        self.fx=fixtures.BoundedClassificationTests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.router=Mock()
        self.router.invoke.side_effect=[MajorRoute(category='카드',reason='형태'),MajorRoute(category='전자기기',reason='화면')]
        self.reviewer=Mock()
        self.reviewer.invoke.return_value=self.check('accept')
        self.minors={m:Mock() for m in mr.minor_models}
        for m,model in self.minors.items():
            model.invoke.return_value=mr.minor_schemas[m](category=m,sub_category=mr.CATEGORIES[m][0],item_name='물품',color=mr.nodes.COLORS[0],features=[])
        for name,value in [('router',self.router),('reviewer',self.reviewer),('minor_models',self.minors)]:
            p=patch.object(mr,name,value);p.start();self.addCleanup(p.stop)
        self.flow=graph.assemble(self.fx.saver,major_review=True)

    def check(self,decision,suggested=None):
        return mr.MajorCheck(decision=decision,suggested_category=suggested,reason='사진 형태 근거')

    def run_flow(self,**kwargs):
        out=self.flow.invoke({**self.fx.initial,**kwargs},self.fx.config)
        self.assertIn('__interrupt__',out)
        self.assertLessEqual(out['revision_count'],1)
        self.assertFalse(out['revision_pending'])
        self.fx.verifier.invoke.assert_not_called()
        self.assertLessEqual(self.router.invoke.call_count,2)
        self.assertLessEqual(self.reviewer.invoke.call_count,2)
        self.assertLessEqual(sum(m.invoke.call_count for m in self.minors.values()),1)
        return out

    def test_order_and_roles_are_separate(self):
        out=self.run_flow()
        self.assertEqual([t['stage'] for t in out['classification_trace']],['major','major_review','minor'])
        self.assertEqual(out['classification_status'],'major_verified')
        self.assertEqual(self.reviewer.invoke.call_args.args[0][1].content[1]['type'],'image_url')
        for schema in mr.minor_schemas.values():
            self.assertNotIn('route_mismatch',schema.model_fields)
            self.assertNotIn('suggested_category',schema.model_fields)

    def test_mismatch_routes_back_before_any_minor_call(self):
        self.reviewer.invoke.side_effect=[self.check('mismatch','전자기기'),self.check('accept')]
        out=self.run_flow()
        self.assertEqual(out['revision_count'],1)
        self.assertEqual(out['item']['category'],'전자기기')
        self.minors['카드'].invoke.assert_not_called()
        self.minors['전자기기'].invoke.assert_called_once()
        self.assertIn('대분류 검증',self.router.invoke.call_args.args[0][0].content)

    def test_repeated_disagreement_and_uncertainty_skip_minor(self):
        for first,second in itertools.product(['accept','mismatch','uncertain'],repeat=2):
            with self.subTest(first=first,second=second):
                self.router.invoke.reset_mock();self.reviewer.invoke.reset_mock()
                self.router.invoke.side_effect=[MajorRoute(category='카드',reason='형태'),MajorRoute(category='전자기기',reason='화면')]
                for m in self.minors.values():m.invoke.reset_mock()
                self.reviewer.invoke.side_effect=[self.check(first,'전자기기' if first=='mismatch' else None),self.check(second,'카드' if second=='mismatch' else None)]
                self.fx.config['configurable']['thread_id']=first+second
                out=self.run_flow()
                accepted=first=='accept' or first=='mismatch' and second=='accept'
                self.assertEqual(out['classification_status'],'major_verified' if accepted else 'review_required')
                self.assertEqual(sum(m.invoke.call_count for m in self.minors.values()),int(accepted))
                if not accepted:self.assertEqual(out['item']['sub_category'],'')

    def test_user_selected_major_never_overwritten(self):
        self.reviewer.invoke.return_value=self.check('mismatch','전자기기')
        out=self.run_flow(report={**self.fx.initial['report'],'category_main':'카드'})
        self.router.invoke.assert_not_called()
        self.assertEqual(out['item']['category'],'카드')
        self.assertEqual(out['classification_status'],'review_required')
        self.assertEqual(out['revision_count'],0)

    def test_contradictory_review_does_not_trigger_retry_or_minor(self):
        self.reviewer.invoke.return_value=self.check('accept','전자기기')
        out=self.run_flow()
        self.assertEqual(out['major_review_decision'],'uncertain')
        self.assertEqual(out['classification_status'],'review_required')

    def test_retry_budget_survives_checkpoint_and_rebuild(self):
        self.reviewer.invoke.side_effect=[self.check('mismatch','전자기기'),self.check('mismatch','카드')]
        out=self.flow.invoke(self.fx.initial,self.fx.config,interrupt_after=['major_revision'])
        self.assertEqual(out['revision_count'],1)
        out=graph.assemble(self.fx.saver,major_review=True).invoke(None,self.fx.config)
        self.assertIn('__interrupt__',out)
        self.assertEqual(out['classification_status'],'review_required')
        self.assertEqual(self.router.invoke.call_count,2)
        self.assertEqual(self.reviewer.invoke.call_count,2)

    def test_exhausted_budget_and_human_revision_do_not_grant_new_retry(self):
        self.reviewer.invoke.return_value=self.check('mismatch','전자기기')
        out=self.run_flow(revision_count=1)
        self.assertEqual(out['classification_status'],'review_required')
        out=self.flow.invoke(Command(resume={'action':'수정요청','comment':'다시 확인'}),self.fx.config)
        self.assertIn('__interrupt__',out)
        self.assertEqual(out['revision_count'],1)
        self.assertEqual(self.router.invoke.call_count,2)

    def test_evaluation_graph_has_no_publication_or_disclosure(self):
        flow=mr.assemble_classification()
        out=flow.invoke(self.fx.initial,{'recursion_limit':16})
        self.assertEqual(out['classification_status'],'major_verified')
        self.assertNotIn('privacy',flow.get_graph().nodes)
        self.assertNotIn('approval',flow.get_graph().nodes)

    def test_legacy_verifier_and_major_review_cannot_both_be_enabled(self):
        with self.assertRaises(ValueError):graph.assemble(major_review=True,enable_verification=True)


if __name__=='__main__':unittest.main()

"""Offline routing, schema and bounded specialist dispatch tests."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('OPENAI_API_KEY','unit-test-no-network')
from pydantic import ValidationError
from agents.legacy_categories import CATEGORIES
from agents.classification import HierarchicalClassifier, MajorRoute, SUBCATEGORY_GUIDES, SPECIALIST_PROMPTS
from agents.nodes import Extract


class HierarchicalTests(unittest.TestCase):
    def setUp(self):
        llm=Mock()
        llm.with_structured_output.side_effect=lambda *a,**k:Mock()
        self.agent=HierarchicalClassifier(llm,Extract)
        self.content=[{'type':'text','text':'중립적인 신고서'},{'type':'image_url','image_url':{'url':'data:image/jpeg;base64,TUFTS0VE'}}]

    def result(self,major,minor,**overrides):
        values={'category':major,'sub_category':minor,'item_name':'확인한 물품','color':'블랙(검정)색','features':[],
                'route_mismatch':False,'suggested_category':None,'reason':'사진의 형태'}
        values.update(overrides)
        return self.agent.schemas[major](**values)

    def test_every_major_and_subcategory_has_definition(self):
        self.assertEqual(set(SPECIALIST_PROMPTS),set(CATEGORIES))
        self.assertEqual(sum(map(len,SUBCATEGORY_GUIDES.values())),62)
        for major,subs in CATEGORIES.items():self.assertEqual(set(SUBCATEGORY_GUIDES[major]),set(subs))

    def test_only_routed_specialist_is_invoked_and_sees_photo(self):
        self.agent.router.invoke.return_value=MajorRoute(category='카드',reason='카드 형태')
        self.agent.specialists['카드'].invoke.return_value=self.result('카드','기타카드')
        result,major,trace=self.agent.classify(self.content)
        self.assertEqual((major,result.sub_category),('카드','기타카드'))
        self.assertEqual(len(trace),2)
        for name,model in self.agent.specialists.items():self.assertEqual(model.invoke.call_count,int(name=='카드'))
        self.assertEqual(self.agent.router.invoke.call_args.args[0][1].content,self.content)
        self.assertEqual(self.agent.specialists['카드'].invoke.call_args.args[0][1].content,self.content)

    def test_schema_rejects_other_majors_subcategory(self):
        with self.assertRaises(ValidationError):self.result('카드','태블릿')
        with self.assertRaises(ValidationError):self.result('전자기기','아이폰')

    def test_watches_use_their_own_major(self):
        for minor in ['일반시계','스마트워치']:
            self.assertEqual(self.result('시계',minor).category,'시계')
        with self.assertRaises(ValidationError):self.result('전자기기','스마트워치')
        with self.assertRaises(ValidationError):self.result('귀금속','시계')

    def test_route_mismatch_returns_to_graph_without_hidden_transfer(self):
        self.agent.router.invoke.return_value=MajorRoute(category='귀금속',reason='손목 착용')
        self.agent.specialists['귀금속'].invoke.return_value=self.result('귀금속','팔찌',route_mismatch=True,suggested_category='시계')
        self.agent.specialists['시계'].invoke.return_value=self.result('시계','스마트워치',route_mismatch=True,suggested_category='귀금속')
        result,major,trace=self.agent.classify(self.content)
        self.assertEqual(major,'귀금속')
        self.assertTrue(result.route_mismatch)
        self.assertEqual(len(trace),2)
        self.assertEqual(sum(x.invoke.call_count for x in self.agent.specialists.values()),1)

    def test_user_major_is_preserved_and_skips_router(self):
        self.agent.specialists['귀금속'].invoke.return_value=self.result('귀금속','팔찌',route_mismatch=True,suggested_category='시계')
        result,major,trace=self.agent.classify(self.content,selected_category='귀금속')
        self.agent.router.invoke.assert_not_called()
        self.agent.specialists['시계'].invoke.assert_not_called()
        self.assertEqual(major,'귀금속')

    def test_verification_feedback_reaches_router_and_specialist(self):
        self.agent.router.invoke.return_value=MajorRoute(category='컴퓨터',reason='노트북')
        self.agent.specialists['컴퓨터'].invoke.return_value=self.result('컴퓨터','노트북')
        self.agent.classify(self.content,problems=['LG 노트북을 헤드폰으로 오인'])
        for model in [self.agent.router,self.agent.specialists['컴퓨터']]:
            self.assertIn('LG 노트북을 헤드폰으로 오인',model.invoke.call_args.args[0][0].content)

    def test_invalid_user_major_fails_without_model_call(self):
        with self.assertRaises(ValueError):self.agent.classify(self.content,selected_category='없는 분류')
        self.agent.router.invoke.assert_not_called()


if __name__=='__main__':unittest.main()

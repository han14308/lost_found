"""Regression coverage for the selected B4, C6 and F1 behavior."""
import unittest
from datetime import date
from unittest.mock import Mock, patch

from agents import search_input
from agents.categories import CATEGORIES, SUB_HINTS
from app import search, search_retrieval, search_reranker, search_vectors
from app.search_privacy import safe_name


BLACK = "블랙(검정)색"


class FinalSearchTests(unittest.TestCase):
    def test_classification_contract(self):
        self.assertEqual((len(CATEGORIES), sum(map(len, CATEGORIES.values()))), (17, 86))
        self.assertIn(SUB_HINTS["의류"], search_input.CLASSIFICATION_PROMPT)
        with patch.object(search_input, "name_model") as model:
            invoke = model.return_value.invoke
            invoke.return_value = search_input.Classification(category="지갑", sub_category="휴대폰")
            self.assertEqual(search_input.classify_name("지갑", "파란 키링"), (None, None))
            self.assertIn('"특이사항": "파란 키링"', invoke.call_args.args[0][-1].content)
            invoke.return_value.sub_category = "카드지갑"
            self.assertEqual(search_input.classify_name("지갑"), ("지갑", "카드지갑"))

    def test_product_model_numbers_and_blocked_query(self):
        self.assertEqual(safe_name("애플 에어팟 프로 2"), "애플 에어팟 프로 2")
        self.assertEqual(safe_name("테헤란로 2"), "")
        with patch.object(search, "load_notices") as db, patch.object(search, "classify_name") as classify:
            with self.assertRaises(search.SearchBlocked):
                search.search("전화번호 010-1234-5678", date.today(), "강남역", color=BLACK)
        db.assert_not_called()
        classify.assert_not_called()

    def test_rrf_deduplication_budget_and_ties(self):
        keys = [str(i).zfill(3) for i in range(60)]
        order, evidence = search_retrieval.fuse({"vector": keys, "category": keys[::-1]}, 60, 50)
        self.assertEqual((len(order), len(set(order))), (50, 50))
        self.assertEqual(order[:2], ["010", "049"])
        self.assertEqual(evidence["000"], {"vector": 1})
        self.assertEqual(evidence["010"], {"vector": 11, "category": 50})

    def test_classification_and_keyword_fail_independently(self):
        notice = {"item_name": "아이폰", "color": BLACK, "category": "전자기기", "sub_category": "카메라"}
        with patch.object(search, "classify_name", side_effect=TimeoutError), \
                patch.object(search, "load_notices", return_value=({"x": notice}, [], [])) as db, \
                patch.object(search_vectors, "vectors_for", return_value={"아이폰": [1, 0]}), \
                patch.object(search_retrieval, "keyword_order", side_effect=RuntimeError), \
                patch.object(search_reranker, "score_pairs", return_value=[1.2]) as score:
            result = search.search("아이폰", date.today(), "강남역", color=BLACK,
                                   special_notes="파란 케이스, 각인 문구 비공개")
        self.assertIsNone(db.call_args.args[-1])
        self.assertEqual(result["search_status"], "partial")
        self.assertEqual(result["notices"], [notice])
        self.assertEqual(score.call_args.args[0], [
            ("물품명: 아이폰\n색상: 블랙(검정)색\n특이사항: 파란 케이스", "물품명: 아이폰\n색상: 블랙(검정)색")])

    def test_reranker_error_uses_name100_for_the_same_candidates(self):
        notices = {"A": dict(item_name="긴 지갑", category="지갑", sub_category="장지갑", color=BLACK),
                   "B": dict(item_name="지갑", category="기타물품", sub_category="기타", color=BLACK)}
        with patch.object(search, "classify_name", return_value=("지갑", "장지갑")), \
                patch.object(search, "load_notices", return_value=(notices, ["A"], [])), \
                patch.object(search_vectors, "vectors_for", return_value={"지갑": [1, 0], "긴 지갑": [0, 1]}), \
                patch.object(search_reranker, "score_pairs", side_effect=RuntimeError) as score:
            data = search.search("지갑", date.today(), "강남역", color=BLACK)
        self.assertEqual(data["search_status"], "fallback")
        self.assertEqual(data["notices"], [notices["B"], notices["A"]])
        self.assertEqual(len(score.call_args.args[0]), 2)

    def test_embedding_cache_reuses_names_only_for_same_digest(self):
        tags = Mock()
        metadata = {"name": "bge-m3:latest", "digest": "test-v1"}
        tags.json.return_value = {"models": [metadata]}
        batch = Mock()
        batch.json.return_value = {"embeddings": [[1.0, 0.0]]}
        with patch.dict(search_vectors.cache, clear=True), patch.dict("os.environ", {
                "OLLAMA_URL": "http://127.0.0.1:11434", "SEARCH_EMBEDDING_MODEL": "bge-m3"}), \
                patch.object(search_vectors.httpx, "Client") as client:
            session = client.return_value.__enter__.return_value
            session.get.return_value = tags
            session.post.return_value = batch
            search_vectors.vectors_for(["새 이름"])
            search_vectors.vectors_for(["새 이름"])
            self.assertEqual(session.post.call_count, 1)
            search_vectors.vectors_for(["바뀐 이름"])
            self.assertEqual(session.post.call_count, 2)
            metadata["digest"] = "test-v2"
            search_vectors.vectors_for(["새 이름"])
            self.assertEqual(session.post.call_count, 3)

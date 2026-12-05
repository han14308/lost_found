"""Offline integration tests of the production graph; no model/API requests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import ValidationError

from agents import graph, nodes, notice_pipeline as pipeline
from agents.categories import CATEGORIES, COLORS, COLOR_FAMILY_OF
from agents.joint_classification import JointClassifier, TestJoint
from agents.joint_prompt import JOINT_PROMPT


class JointClassificationTests(unittest.TestCase):
    def test_schema_and_frozen_evaluation_prompt(self):
        self.assertEqual((len(CATEGORIES), sum(map(len, CATEGORIES.values()))), (17, 86))
        self.assertEqual(len(COLORS), 48)
        self.assertEqual(set(COLORS), set(COLOR_FAMILY_OF))
        root = Path(__file__).resolve().parents[1]
        if root.name == "matching":
            root = root.parent
        frozen = root / "runs/reviewed330_schema17_joint_subhints_sol_low/prompts.json"
        if frozen.exists():
            self.assertEqual(JOINT_PROMPT, json.loads(frozen.read_text(encoding="utf-8"))["joint_subhints"])

    def test_one_call_image_only_and_invalid_pair_not_repaired(self):
        model = Mock()
        model.with_structured_output.return_value.invoke.return_value = {
            "category": "전자기기", "sub_category": "휴대폰", "reason": "잘못된 조합"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "masked.jpg"
            path.write_bytes(b"fixture")
            with self.assertRaises(ValidationError):
                JointClassifier(model).classify(str(path))
        chain = model.with_structured_output.return_value
        chain.invoke.assert_called_once()
        messages = chain.invoke.call_args.args[0]
        self.assertEqual(messages[0].content, JOINT_PROMPT)
        self.assertEqual([x["type"] for x in messages[1].content], ["image_url"])

    def test_explicit_human_selection(self):
        model = Mock()
        result, source = JointClassifier(model).classify(None, selected_category="전자기기",
                                                        selected_sub_category="노트북")
        self.assertEqual((result.sub_category, source), ("노트북", "user"))
        model.with_structured_output.assert_not_called()

    def test_major_selection_restricts_minor_enum(self):
        model = Mock()
        model.with_structured_output.return_value.invoke.return_value = {
            "category": "전자기기", "sub_category": "노트북", "reason": "키보드와 화면"}
        with patch("agents.joint_classification.photo_content", return_value=[]):
            JointClassifier(model).classify("masked.jpg", selected_category="전자기기")
        schema = model.with_structured_output.call_args.args[0]
        with self.assertRaises(ValidationError):
            schema(category="휴대폰", sub_category="휴대폰", reason="다른 분류")


class NoticePipelineTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.original = str(Path(self.folder.name) / "original.jpg")
        Path(self.original).write_bytes(b"original image fixture")
        self.photo = str(Path(self.folder.name) / "masked.jpg")
        Path(self.photo).write_bytes(b"image fixture")
        self.masker = self.patch(pipeline, "mask_photo", return_value=(self.photo, []))
        self.classifier = Mock()
        self.classifier.classify.return_value = (TestJoint(category="지갑", sub_category="반지갑", reason="접힌 지갑"), "model")
        self.patch(pipeline, "get_classifier", return_value=self.classifier)
        self.extractor, self.writer = Mock(), Mock()
        self.extractor.invoke.return_value = pipeline.Description(
            item_name="반지갑", color="블랙(검정)색", features=[
                pipeline.Attribute(name="재질", value="가죽", level="공개"),
                pipeline.Attribute(name="내용물", value="안쪽 비밀 스티커", level="공개"),
                pipeline.Attribute(name="명의자", value="개인정보표식", level="공개")])
        self.writer.invoke.return_value = pipeline.PublicDescription(text="검정색 가죽 반지갑입니다.")
        model = Mock()
        model.with_structured_output.side_effect = lambda schema, **kw: self.extractor if schema is pipeline.Description else self.writer
        self.patch(pipeline, "description_model", return_value=model)
        self.publisher = self.patch(nodes, "publish", side_effect=lambda draft, *args: {
            "draft": draft, "status": "published", "notice_id": "test-notice"})
        self.flow = graph.assemble(MemorySaver())
        self.config = {"configurable": {"thread_id": "offline-test"}}
        self.initial = {"report": {"date": "2026-12-04", "place": "역", "org": "보관기관",
                                    "finder_name": "습득자비공개", "photo_url": "/api/test/photo"},
                        "photo_path": self.original, "handoffs": []}

    def patch(self, target, name, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_original_used_for_models_then_masked_copy_for_publication(self):
        order = Mock()
        order.attach_mock(self.classifier.classify, "classify")
        order.attach_mock(self.extractor.invoke, "extract")
        order.attach_mock(self.masker, "mask")
        order.attach_mock(self.writer.invoke, "write")
        out = self.flow.invoke(self.initial, self.config)
        self.assertIn("__interrupt__", out)
        self.publisher.assert_not_called()
        self.assertEqual([c[0] for c in order.mock_calls], ["classify", "extract", "mask", "write"])
        self.classifier.classify.assert_called_once_with(self.original, selected_category="", selected_sub_category="")
        self.assertEqual(out["photo_path"], self.original)
        self.assertEqual(out["masked_photo_path"], self.photo)
        self.masker.assert_called_once_with(self.original, require_face_model=True)
        extractor_images = [x for x in self.extractor.invoke.call_args.args[0][1].content if x["type"] == "image_url"]
        self.assertEqual(extractor_images, pipeline.photo_content(self.original))
        self.assertEqual(out["draft"]["notice"]["sub_category"], "반지갑")
        self.assertEqual(out["draft"]["public"], {"재질": "가죽"})
        self.assertEqual(out["draft"]["verify"], {"내용물": "안쪽 비밀 스티커"})
        public_input = str(self.writer.invoke.call_args.args[0])
        for withheld in ("안쪽 비밀 스티커", "개인정보표식", "습득자비공개", "image_url"):
            self.assertNotIn(withheld, public_input)
        self.assertTrue(out["draft"]["notice"]["content"].endswith("검정색 가죽 반지갑입니다."))
        out = self.flow.invoke(Command(resume={"action": "승인"}), self.config)
        self.assertEqual(out["status"], "published")
        self.publisher.assert_called_once()
        self.classifier.classify.assert_called_once()

    def test_description_revision_does_not_rerun_classifier_or_masker(self):
        self.flow.invoke(self.initial, self.config)
        out = self.flow.invoke(Command(resume={"action": "수정요청", "comment": "재질 확인"}), self.config)
        self.assertIn("__interrupt__", out)
        self.classifier.classify.assert_called_once()
        self.masker.assert_called_once()
        self.assertEqual(self.extractor.invoke.call_count, 2)
        self.publisher.assert_not_called()

    def test_mask_failure_after_analysis_blocks_public_writer_and_publication(self):
        self.masker.side_effect = RuntimeError("OCR unavailable")
        with self.assertRaisesRegex(RuntimeError, "OCR unavailable"):
            self.flow.invoke(self.initial, self.config)
        self.classifier.classify.assert_called_once()
        self.extractor.invoke.assert_called_once()
        self.writer.invoke.assert_not_called()
        self.publisher.assert_not_called()

    def test_original_photo_cannot_be_a_masking_fallback(self):
        self.masker.return_value = (self.original, [])
        with self.assertRaisesRegex(RuntimeError, "원본 사진"):
            self.flow.invoke(self.initial, self.config)
        self.writer.invoke.assert_not_called()
        self.publisher.assert_not_called()

    def test_reproduced_withheld_value_falls_back_to_template(self):
        self.writer.invoke.return_value = pipeline.PublicDescription(text="안쪽 비밀 스티커가 있습니다.")
        out = self.flow.invoke(self.initial, self.config)
        self.assertEqual(out["description_status"], "template_fallback")
        self.assertNotIn("안쪽 비밀 스티커", out["draft"]["notice"]["content"])

    def test_low_value_review_is_internal_and_does_not_change_category(self):
        self.extractor.invoke.return_value = pipeline.Description(
            item_name="반지갑", low_value=True, low_value_reason="실물 보관 여부 확인", low_value_action="내용물 확인")
        out = self.flow.invoke(self.initial, self.config)
        self.assertEqual(out["item"]["low_value_reason"], "실물 보관 여부 확인")
        self.assertEqual(out["item"]["category"], "지갑")
        self.assertNotIn("실물 보관 여부 확인", str(self.writer.invoke.call_args))
        self.assertNotIn("low_value", str(out["draft"]["notice"]))
        self.publisher.assert_not_called()

    def test_description_cannot_return_new_classification_fields(self):
        self.extractor.invoke.return_value = {"item_name": "지갑", "category": "휴대폰", "sub_category": "휴대폰"}
        with self.assertRaises(ValidationError):
            self.flow.invoke(self.initial, self.config)
        self.publisher.assert_not_called()


if __name__ == "__main__":
    unittest.main()

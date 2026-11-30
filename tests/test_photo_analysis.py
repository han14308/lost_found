"""matching 원본 분석 호출과 접수 흐름. 외부 모델 응답만 모의한다."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from agents.lost_intake import handle_message
from app.intake_photos import Photo, analyze_photo, attach_photo, photo_field_additions
from app import matching_photo

BLACK = "블랙(검정)색"
BLUE = "블루(파랑)색"
PHOTO = Photo("a" * 32, b"validated jpeg")
WALLET = {"item_name": "지갑", "category": "지갑", "color": BLACK,
          "public_features": "재질: 가죽"}


def handle(state, message, extra=None):
    return handle_message(state, message, extra, extract=lambda *_: {})


class AnalysisTests(unittest.TestCase):
    def test_matching_result_maps_to_intake_without_date_or_place_inference(self):
        with patch.object(matching_photo, "photo_conditions", return_value=(
                "지갑", None, BLACK, {"재질": "가죽"})) as analyze:
            fields = analyze_photo(PHOTO, "지갑")
        self.assertEqual(fields, WALLET)
        analyze.assert_called_once_with(PHOTO.data, "지갑")
        self.assertNotIn("lost_date", fields)
        self.assertNotIn("place", fields)

    def test_analysis_failure_or_unreadable_keeps_attachment_and_manual_flow(self):
        for result in (None, RuntimeError("worker failed"), subprocess.TimeoutExpired("worker", 180)):
            with self.subTest(result=type(result).__name__), patch.object(matching_photo, "photo_conditions", **(
                    {"side_effect": result} if isinstance(result, Exception) else {"return_value": result})):
                turn = attach_photo({}, PHOTO, handler=handle)
            self.assertIs(turn.photo, PHOTO)
            self.assertEqual(turn.state["asked_field"], "item_name")
            self.assertIn("직접 입력", turn.answer["text"])

    def test_worker_error_does_not_expose_response(self):
        with patch.object(matching_photo.subprocess, "run", return_value=Mock(
                returncode=1, stdout="private data", stderr="secret value")):
            with self.assertRaisesRegex(RuntimeError, "^matching 사진 분석 실패$"):
                matching_photo.photo_conditions(PHOTO.data)

    def test_real_worker_calls_original_matching_models_and_filters_private_features(self):
        # 프로덕션 연결부/워커/원본 observe_photo/structure_photo를 모두 실행한다.
        # 자식 프로세스의 모델 경계만 모의하고 matching 원본 파일은 건드리지 않는다.
        original_run = subprocess.run
        bootstrap = r'''
import runpy,sys
from pathlib import Path
from unittest.mock import Mock, patch
from agents import search_input
assert Path(search_input.__file__).resolve() == Path.cwd() / "agents" / "search_input.py"
result = search_input.PhotoFeatures(object_observed=True, category="지갑", sub_category=None,
    color="블랙(검정)색", features=[{"name":"재질","value":"가죽"},
    {"name":"내용물","value":"신용카드"},{"name":"브랜드","value":"010-1234-5678"}])
with patch.object(search_input, "invoke_vision", side_effect=["판독 불가", "검은 가죽 지갑"]) as vision, patch.object(search_input, "photo_model", Mock(invoke=Mock(return_value=result))) as structure:
    runpy.run_path(sys.argv[1], run_name="__main__")
    assert vision.call_count == 2
    assert vision.call_args_list[0].args[1] == search_input.PHOTO_PROMPT
    assert "지갑" in vision.call_args_list[1].args[2]
    assert structure.invoke.call_args.args[0][0].content == search_input.STRUCTURE_PROMPT
    assert structure.invoke.call_args.args[0][1].content == "검은 가죽 지갑"
'''
        def run_mocked_models(command, **kwargs):
            self.assertEqual(Path(kwargs["cwd"]), matching_photo.ROOT / "matching")
            self.assertEqual(Path(command[-1]), matching_photo.WORKER)
            request = json.loads(kwargs["input"])
            self.assertEqual(set(request), {"photo", "item_name"})
            command = [*command[:4], bootstrap, command[-1]]
            completed = original_run(command, **{**kwargs, "env": {**os.environ,
                "OPENAI_API_KEY": "test-placeholder", "LANGSMITH_TRACING": "false"}})
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return completed
        with patch.object(matching_photo.subprocess, "run", side_effect=run_mocked_models):
            self.assertEqual(matching_photo.photo_conditions(PHOTO.data, "지갑"),
                             ["지갑", None, BLACK, {"재질": "가죽"}])


class PhotoIntakeTests(unittest.TestCase):
    def setUp(self):
        self.analysis = self.enterContext(patch("app.intake_photos.analyze_photo", return_value=WALLET))

    def test_photo_first_skips_item_and_color_questions(self):
        turn = attach_photo({}, PHOTO, handler=handle)
        self.assertEqual(turn.state["fields"], {**WALLET, "photo": PHOTO.id})
        self.assertEqual(turn.state["asked_field"], "lost_date")
        self.assertFalse(turn.submit)
        self.assertEqual(turn.state["photo_fields"], WALLET)

    def test_caption_and_existing_fields_win_and_confirmation_is_still_required(self):
        ready = handle_message({}, "입력", extract=lambda *_: {
            "item_name": "내 지갑", "lost_date": "2026-11-30", "place": "확인 불가", "color": BLUE})
        old = ready.state["confirm_token"]
        def caption_handler(state, message, extra=None):
            return handle_message(state, message, extra, extract=lambda *_: {"public_features": "직접 쓴 특징"})
        turn = attach_photo(ready.state, PHOTO, "내 사진", handler=caption_handler)
        self.assertEqual(turn.state["fields"]["item_name"], "내 지갑")
        self.assertEqual(turn.state["fields"]["color"], BLUE)
        self.assertEqual(turn.state["fields"]["public_features"], "직접 쓴 특징")
        self.assertEqual(turn.state["stage"], "confirming")
        self.assertFalse(turn.submit)
        self.assertFalse(handle(turn.state, "접수하기", {"confirm_token": old}).submit)
        self.assertTrue(handle(turn.state, "접수하기", {"confirm_token": turn.state["confirm_token"]}).submit)

    def test_replacement_clears_old_photo_values_but_preserves_manual_correction(self):
        first = attach_photo({}, PHOTO, handler=handle)
        # 같은 색상을 직접 확인한 경우도 이후 사진보다 우선한다.
        edited = handle_message(first.state, "검정 맞아", extract=lambda *_: {"color": BLACK})
        self.analysis.return_value = {"item_name": "아이폰", "category": "휴대폰",
                                      "sub_category": "아이폰", "color": BLUE}
        new_photo = Photo("b" * 32, b"replacement jpeg")
        second = attach_photo(edited.state, new_photo, handler=handle)
        self.assertEqual(second.state["fields"]["item_name"], "아이폰")
        self.assertEqual(second.state["fields"]["category"], "휴대폰")
        self.assertEqual(second.state["fields"]["color"], BLACK)
        self.assertNotIn("public_features", second.state["fields"])
        self.assertEqual(first.state["fields"]["photo"], PHOTO.id)

    def test_failed_replacement_does_not_keep_stale_photo_derived_values(self):
        first = attach_photo({}, PHOTO, handler=handle)
        self.analysis.return_value = {}
        second = attach_photo(first.state, Photo("b" * 32, b"other"), handler=handle)
        self.assertEqual(second.state["asked_field"], "item_name")
        self.assertNotIn("color", second.state["fields"])
        self.assertIsNotNone(second.photo)

    def test_conflicting_classification_is_not_merged(self):
        self.assertEqual(photo_field_additions({"category": "휴대폰"}, WALLET), {})

    def test_cancel_or_submitted_does_not_analyze_or_attach(self):
        cancelled = attach_photo({}, PHOTO, "접수 취소", handler=handle)
        self.assertEqual(cancelled.state["stage"], "cancelled")
        self.assertIsNone(cancelled.photo)
        submitted = attach_photo({"stage": "submitted", "report_id": "L-000001"}, PHOTO, handler=handle)
        self.assertIsNone(submitted.photo)
        self.analysis.assert_not_called()


if __name__ == "__main__":
    unittest.main()

# 공고 등록 파이프라인 상세

[← README](../README.md)

기본 `assemble()`은 다음 순서로 실행됩니다. 루트 앱과 `matching/` 앱에 같은 정책을 적용합니다.

```text
원본 사진 → Sol: 대분류·소분류 동시 선택 (1회)
         → Luna: 고정된 분류 + 원본 사진에서 물품명·색상·특징 추출
         → 개인정보 마스킹: 게시용 사진 사본 생성 + 공개 / 본인확인용 / 비공개 정리
         → Luna: 공개 정보만 받아 설명문 작성
         → 담당자 승인 → MCP 게시
```

- 분류: `agents/joint_classification.py`, `gpt-6-sol`, `reasoning_effort=low`, temperature 미지정.
- 분류 프롬프트: `agents/joint_prompt.py`의 **카테고리 + 조건**. 검수셋 실험과 동일한 17대분류·86소분류 dictionary + MULTI_RULE + SUB_HINTS입니다. 분류 입력에는 원본 사진만 들어가며 메모·별도 판독문·설명문은 들어가지 않습니다.
- 설명 담당: `agents/notice_pipeline.py`, 기본 `gpt-6-luna`, low, temperature 미지정. `NOTICE_DESCRIPTION_MODEL`로 변경할 수 있습니다. 특징 추출과 공개 문장 작성에 각각 1회 호출합니다. 정상 자동 처리 총 3회이며 통신 재시도와 담당자 재작업은 별도입니다.
- 분류 검토기·대→소 라우터·자동 재분류는 기본 경로에서 사용하지 않습니다. 유효하지 않은 대·소 조합은 저장하지 않고 실패로 처리합니다. `null`/후보 밖 분류도 허용하지 않습니다.
- 담당자가 대·소를 모두 선택하면 분류 호출을 생략합니다. 대분류만 선택하면 해당 대분류 안의 소분류만 고릅니다. 사진이 없을 때는 대·소를 모두 선택해야 합니다.
- 설명 단계의 출력에는 분류 필드가 없습니다. 수정 요청은 설명만 다시 작성하며 분류는 유지합니다. 수정 후 승인은 모델 추가 호출 없이 입력을 공개 규칙으로 다시 거르고 표준 문구로 재생성합니다.
- 공개 설명문 작성에는 사진·신고 메모·본인확인용 특징·식별정보를 넘기지 않습니다. 본인확인용 질문은 비공개 특징으로 코드가 만들고 공고에는 게시하지 않습니다.
- 마스킹은 자동 검출 결과이며 완전 탐지를 보장하지 않습니다. 게시 전 담당자가 사진과 문장을 검토합니다. OCR·얼굴 모델이 없거나 마스킹 사본 저장에 실패하면 게시용 초안 생성을 중단합니다. 원본 사진은 분류·특징 추출 모델의 입력으로 사용하고, 공개 사진에는 마스킹 사본만 사용합니다.
- 분류 실험과 서비스 분류 모두 원본 사진을 사용합니다. 설명문 작성·마스킹까지 포함한 서비스 전체 성능은 별도로 평가합니다.

사진 등록 전 `requirements-ocr.txt`를 설치하고 실행 디렉터리의 `data/models/face_detection_yunet_2026may.onnx`에 [OpenCV 공식 YuNet 모델](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)을 준비하세요. `ocr.setup`은 공식 파일의 Git LFS SHA256을 검증해 설치합니다. EasyOCR 한국어·영어 모델도 첫 실행 시 준비됩니다. 모델 다운로드에는 네트워크 연결이 필요합니다.

```powershell
uv pip install --python .venv/Scripts/python.exe -r requirements-ocr.txt
.venv/Scripts/python.exe -X utf8 -m ocr.setup
.venv/Scripts/python.exe -X utf8 -m ocr.check
.venv/Scripts/python.exe -X utf8 -m unittest tests.test_notice_pipeline -v
```

`ocr.check`는 설치 여부와 로컬 모델 파일을 확인하며 다운로드하지 않습니다. 위 단위·통합 테스트는 모델과 MCP를 모의하며 실제 사진/API 정확도 평가는 별도입니다.

현재 분류 API·입력 폼·검색은 새 스키마를 사용합니다. 기존 DB 기록은 일괄 재분류하지 않습니다. 과거 `컴퓨터`, `현금`, 통합 `카드` 등의 기록은 새 분류로 검토·이전해야 새 분류의 정확 일치 검색에 포함됩니다.

과거 실험 코드는 `legacy_categories.py`의 20대분류·62소분류로 보존합니다. `assemble(pipeline="legacy")`, 명시적 `enable_verification=True/False`, `major_review=True`는 과거 비교 전용입니다. 기존 처리 중 체크포인트를 새 그래프 중간 단계로 이전하지 않으며 전환 시 기존 작업을 마친 뒤 재시작하세요.

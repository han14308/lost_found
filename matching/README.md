# 습득물 등록 및 분실물 검색

등록, 담당자 승인 및 공고 상세를 제공합니다. 분실물 검색은 루트 앱의 운영 검색 API를 사용합니다.

## 실행

Python 3.12와 이미지 입력·구조화 출력을 지원하는 OpenAI 모델이 필요합니다. 검색용 모델 설정은 [운영 검색 문서](../docs/matching-search.md)를 참고하세요. 저장소 루트에서 다음 명령을 실행합니다.

```powershell
cd matching
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# .env에 OPENAI_API_KEY와 필요한 설정을 입력합니다.
.\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

macOS/Linux에서는 `.venv/bin/python`과 `cp .env.example .env`를 사용합니다. 정적 파일과 일부 런타임 경로는 현재 작업 디렉터리를 기준으로 하므로 `matching/`에서 실행합니다.

- `/`는 습득물 등록과 승인, `/lost.html`은 분실물 찾기, `/eval.html`은 정답셋 평가 검토입니다.
- `MCP_LAB_MODEL` 기본값은 `gpt-6-luna`입니다. 웹 서버가 시작하는 내부 MCP 서버의 기본 포트는 `18801`이며 `MCP_PORT`로 바꿀 수 있습니다.
- 등록 사진에서 개인정보를 가리려면 `requirements-ocr.txt`를 추가로 설치합니다. 얼굴 가리기를 사용하려면 YuNet 모델을 `data/models/face_detection_yunet_2023mar.onnx`에 둡니다. 가리기에 실패하면 메모를 사용해 등록을 이어가고 사진 판독과 게시 사진을 생략합니다.

## 등록 에이전트

| 단계 | 역할 |
| --- | --- |
| Registration | 접수 내용과 가린 등록 사진에서 물품명, 분류, 색상, 특징을 추출합니다. |
| Verification | 추출값을 확인하고 추가 확인이 필요한 항목을 표시합니다. 검증 실패 시 최대 2회 재추출합니다. |
| Privacy | 공개 특징과 수령 시 본인확인용 특징을 구분하고 공고 초안을 작성합니다. |
| Approval | LangGraph 체크포인트에서 담당자 결정을 기다립니다. 승인 또는 수정 후 승인 시 MCP Tool이 공개 공고와 본인확인 정보를 저장합니다. 수정 요청은 최대 2회이며 폐기하면 등록을 종료합니다. |

## 검색 API

`POST /api/search`는 루트 운영 검색 API로 폼을 전달합니다. `ROOT_SEARCH_API_URL`의 기본값은 `http://127.0.0.1:8000`입니다. 검색 화면의 색상은 `GET /api/search/colors`를 통해 루트 앱에서 가져옵니다. [루트 앱 요청·응답 계약](../docs/matching-search.md#요청과-응답)을 참고하세요.

`GET /api/notices`는 공개 공고 목록을, `GET /api/notices/{notice_id}`는 MCP Resource를 통한 공개 상세를 제공합니다. 등록과 담당자 결정은 `/api/drafts`를 사용합니다.

## 저장소

`DATABASE_URL`이 비어 있으면 `data/registry.sqlite`에 `jobs`, `notices`, `notice_verification`, `migrations` 등을 관리하며 그래프 상태는 `data/checkpoints.sqlite`에 저장합니다. 기존 `data/jobs.json`과 `data/notices.json`은 로컬 스키마 초기화 과정에서 최초 한 번 이전할 수 있습니다.

`DATABASE_URL`을 설정하면 PostgreSQL 15 이상 또는 Supabase Session pooler를 통해 팀의 `jobs`와 `notices`를 사용합니다. 본인확인 정보는 `notices.verify`에, 그래프 상태는 LangGraph 체크포인트 테이블에 저장합니다. 스키마 준비에는 테이블 변경 권한이 필요합니다. 공개 공고 사진은 접수한 PC의 `uploads/`에 저장됩니다.

SQLite에만 등록한 공고는 루트 PostgreSQL 검색에 포함되지 않습니다. 등록과 검색을 함께 쓰려면 두 서비스에 같은 PostgreSQL 접속 정보를 설정합니다.

## 정답셋 평가

`0ac1825`에서 추가한 평가는 등록 사진을 바탕으로 추출한 **대분류·소분류·색상**을 정답과 비교합니다. 등록 그래프의 Registration과 Verification 단계만 실행합니다. 매칭 순위의 정확도는 별도 지표입니다.

- 정답셋은 `data/eval/golden/annotations.json`과 `data/eval/golden/images/`에 준비합니다. `--golden`으로 다른 폴더를 지정할 수 있으며, 웹 검토 화면의 사진 조회는 기본 경로를 사용합니다.
- 평가 결과는 `data/eval/runs/<시각>.jsonl`에 기록됩니다. `/eval.html`에서 정답을 수정하거나 맞음·틀림을 지정할 수 있고 검토 기록은 `<시각>.review.json`에 저장됩니다.
- 평가용 사진, 정답과 결과 파일은 이 저장소에 포함하지 않습니다.

```powershell
.\.venv\Scripts\python.exe -X utf8 -m eval.run_eval --limit 5
.\.venv\Scripts\python.exe -X utf8 -m eval.run_eval --score .\data\eval\runs\RESULT.jsonl
```

## 테스트

```powershell
$env:OPENAI_API_KEY = 'test-placeholder'
.\.venv\Scripts\python.exe -X utf8 -m tests.test_rules
.\.venv\Scripts\python.exe -X utf8 -m tests.test_ocr
.\.venv\Scripts\python.exe -X utf8 -m unittest tests.test_matching -v
```

회귀 테스트는 임시 SQLite와 대체 모델 호출로 공개 데이터 분리, 입력 검증, 검색 프록시, 체크포인트 승인 및 기존 데이터 이전을 검증합니다.

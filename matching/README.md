# 특이사항 기반 분실물 매칭

분실자가 입력한 물품명을 대분류·소분류로 분류하고, 승인된 공개 습득물 공고에서 분류와 색상이 일치하는 후보를 찾습니다. 분실자가 입력한 특이사항과 후보 공고 본문의 공개 특이사항을 비교해 정렬합니다.

## 실행

Python 3.12, 이미지 입력과 구조화 출력을 지원하는 OpenAI 모델, 로컬 Ollama의 BGE-M3가 필요합니다. Ollama를 실행하고 `ollama pull bge-m3`로 모델을 준비합니다. 저장소 루트에서 다음 명령을 실행합니다.

```powershell
cd matching
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# .env에 OPENAI_API_KEY와 필요한 설정을 입력합니다.
.\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

macOS/Linux에서는 `.venv/bin/python`과 `cp .env.example .env`를 사용합니다. 정적 파일과 일부 런타임 경로는 현재 작업 디렉터리를 기준으로 하므로 `matching/`에서 실행합니다.

- `/`는 습득물 등록과 승인, `/lost.html`은 분실물 찾기, `/eval.html`은 정답셋 평가 검토입니다.
- `MCP_LAB_MODEL` 기본값은 `gpt-6-luna`, `OLLAMA_URL` 기본값은 `http://127.0.0.1:11434`입니다. 웹 서버가 시작하는 내부 MCP 서버의 기본 포트는 `18801`이며 `MCP_PORT`로 바꿀 수 있습니다.
- 등록 사진에서 개인정보를 가리려면 `requirements-ocr.txt`를 추가로 설치합니다. 얼굴 가리기를 사용하려면 YuNet 모델을 `data/models/face_detection_yunet_2023mar.onnx`에 둡니다. 가리기에 실패하면 메모를 사용해 등록을 이어가고 사진 판독과 게시 사진을 생략합니다.

## 등록 에이전트

| 단계 | 역할 |
| --- | --- |
| Registration | 접수 내용과 가린 등록 사진에서 물품명, 분류, 색상, 특징을 추출합니다. |
| Verification | 추출값을 확인하고 추가 확인이 필요한 항목을 표시합니다. 검증 실패 시 최대 2회 재추출합니다. |
| Privacy | 공개 특징과 수령 시 본인확인용 특징을 구분하고 공고 초안을 작성합니다. |
| Approval | LangGraph 체크포인트에서 담당자 결정을 기다립니다. 승인 또는 수정 후 승인 시 MCP Tool이 공개 공고와 본인확인 정보를 저장합니다. 수정 요청은 최대 2회이며 폐기하면 등록을 종료합니다. |

## 검색 API와 정렬

`POST /api/search`에 다음 필드를 폼으로 전달합니다.

| 필드 | 내용 |
| --- | --- |
| `item_name` | 물품명 |
| `lost_date` | 분실 날짜. `YYYY-MM-DD` |
| `place` | 분실 위치 |
| `color` | `GET /api/categories`에 있는 색상 |
| `special_notes` | 분실물의 특이사항. 공백만 입력할 수 없습니다. |

1. LLM에 물품명만 전달해 유효한 대·소분류 조합을 구합니다. 분류할 수 없으면 422와 안내를 반환합니다.
2. 승인된 공개 공고 중 대분류·소분류·색상이 모두 일치하는 후보를 SQL로 조회합니다. 분실 날짜와 위치는 입력 형식과 필수 여부를 검증하며 검색 조건에는 사용하지 않습니다. 후보가 없으면 빈 배열을 반환하고 검색을 종료합니다.
3. 입력 특이사항과 공고 본문(`content`)의 공개 특이사항 구간을 정제합니다. BGE-M3로 임베딩하고 코사인 유사도(−1~1)를 계산합니다. 모든 SQL 후보를 반환하며 점수 내림차순으로 정렬합니다. 동점이면 공고 ID로 정렬합니다. 점수를 계산할 수 없는 후보는 목록 끝에 놓습니다. 점수 임계값이나 조건 완화·자동 재검색은 없습니다.
4. 응답은 `{"notices": [...]}`입니다. 공고는 `notice_id`, `item_name`, `category`, `sub_category`, `color`, `date`, `place`, `org`, `features`, `photo` 같은 공개 필드와 `similarity`(숫자 또는 `null`)를 포함합니다. 임베딩 호출에 실패하면 해당 후보를 유지하고 응답에 `embedding_failed: true`를 추가합니다.

`GET /api/notices`는 공개 공고 목록을, `GET /api/notices/{notice_id}`는 MCP Resource를 통한 공개 상세를 제공합니다. 등록과 담당자 결정은 `/api/drafts`를 사용합니다.

## 저장소

`DATABASE_URL`이 비어 있으면 `data/registry.sqlite`에 `jobs`, `notices`, `notice_verification`, `migrations` 등을 관리하며 그래프 상태는 `data/checkpoints.sqlite`에 저장합니다. 기존 `data/jobs.json`과 `data/notices.json`은 로컬 스키마 초기화 과정에서 최초 한 번 이전할 수 있습니다.

`DATABASE_URL`을 설정하면 PostgreSQL 15 이상 또는 Supabase Session pooler를 통해 팀의 `jobs`와 `notices`를 사용합니다. 본인확인 정보는 `notices.verify`에, 그래프 상태는 LangGraph 체크포인트 테이블에 저장합니다. 스키마 준비에는 테이블 변경 권한이 필요합니다. 공개 공고 사진은 접수한 PC의 `uploads/`에 저장됩니다.

특이사항 벡터는 검색 요청 중 메모리에서 계산합니다. 기존 `notice_embeddings` 테이블은 이전 버전과의 호환을 위해 유지합니다. 이 버전은 분실 검색 기록, 사진으로 분실물 검색, 소유권 확인 및 운영용 인증을 제공하지 않습니다. 특이사항에는 개인정보를 입력하지 마세요.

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

회귀 테스트는 임시 SQLite와 대체 모델 호출로 SQL 후보 선택, 유사도 순위, 임베딩 실패, 개인정보 제외, 입력 검증, 체크포인트 승인 및 기존 데이터 이전을 검증합니다.

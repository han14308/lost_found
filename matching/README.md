# 분실물 매칭 시스템

분실자가 입력한 물품명, 날짜, 위치, 색상과 선택 사진으로 담당자가 승인한 습득물 공고를 찾습니다. 팀의 기존 앱과 같은 디렉터리 구조를 사용하며, 이 폴더에서 독립 실행하거나 다른 에이전트에서 HTTP API를 호출할 수 있습니다.

## 에이전트와 처리 흐름

| 구성 | 역할 |
| --- | --- |
| Registration | 담당자 메모와 가린 등록 사진에서 표준 분류, 물품명, 색상, 특징을 추출합니다. |
| Verification | 원본 근거와 추출값의 불일치를 확인하고 담당자가 점검할 항목을 만듭니다. |
| Privacy | 특징을 공개용과 본인확인용으로 나누고 공고·수령 확인 초안을 만듭니다. |
| Approval | LangGraph 체크포인트에서 담당자 결정을 기다립니다. 승인 또는 수정 후 승인 시 MCP Tool이 공고, 본인확인 정보, 생성된 공개 특징 벡터를 한 트랜잭션에 저장합니다. |
| 검색 조건 추출 | 입력 물품명을 표준 대·소분류로 바꾸거나, 사진을 VLM으로 판독한 뒤 LLM으로 분류·색상·공개 특징을 구조화합니다. |
| 후보 검색·정렬 | 승인 공고를 SQL로 좁힙니다. 사진에서 공개 세부 특징을 얻으면 Ollama의 BGE-M3 벡터로 후보 순위를 계산합니다. |

등록은 Registration → Verification → Privacy → Approval → MCP 게시 순서입니다. 검색은 폼 검증 → 검색 조건 추출 → SQL 후보 조회 → 조건에 따라 벡터 정렬 → 공개 결과 반환 순서입니다.

## 설치 및 실행

Python 3.12, 접근 가능한 OpenAI 모델과 API 키가 필요합니다. 공개 특징의 임베딩과 사진 벡터 검색을 사용하려면 Ollama를 실행하고 `ollama pull bge-m3`를 실행합니다. 저장소 루트에서 시작합니다.

```powershell
cd matching
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# .env에서 OPENAI_API_KEY와 필요한 설정을 채웁니다.
.\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

macOS/Linux에서는 `.venv/bin/python`과 `cp .env.example .env`를 사용합니다. 정적 파일과 일부 런타임 경로는 현재 작업 디렉터리를 기준으로 하므로 `matching/`에서 실행합니다.

- `/`는 습득물 등록·검토, `/lost.html`은 분실물 검색, `/docs`는 FastAPI 계약 확인에 사용합니다.
- `MCP_LAB_MODEL`의 기본값은 `gpt-6-luna`입니다. 설정한 모델은 이미지 입력과 구조화 출력을 지원해야 합니다.
- `OLLAMA_URL`의 기본값은 `http://127.0.0.1:11434`입니다. FastAPI는 로컬 MCP 서버도 시작하며 `MCP_PORT`의 기본값은 `18801`입니다.
- 등록 사진 가리기에는 `requirements-ocr.txt`를 추가로 설치합니다. 얼굴 가리기용 YuNet 모델은 `data/models/face_detection_yunet_2023mar.onnx`에 둡니다. 가리기에 실패하면 등록은 메모로 진행하고, 사진 판독과 공고 사진은 생략합니다.

## 입력·출력과 팀 연동

`POST /api/search`는 `multipart/form-data` 요청을 받습니다. 예시는 가상 데이터입니다.

| 필드 | 타입 | 규칙 |
| --- | --- | --- |
| `item_name` | 문자열 | 필수. 예 `무선 이어폰` |
| `lost_date` | 날짜 | 필수. `YYYY-MM-DD` |
| `place` | 문자열 | 필수. 예 `테스트역` |
| `color` | 문자열 | 필수. `GET /api/categories`의 `colors` 값 사용 |
| `photo` | 이미지 파일 | 선택. 최대 10MB. JPEG, PNG, WebP, GIF, HEIC/HEIF 등 Pillow가 지원하고 서버가 허용한 형식 |

```bash
curl -X POST http://127.0.0.1:8000/api/search \
  -F 'item_name=무선 이어폰' -F 'lost_date=2026-01-01' \
  -F 'place=테스트역' -F 'color=블랙(검정)색'
```

응답은 `{"mode": "...", "notices": [...]}`입니다. `mode`는 `text`(사진 없음), `photo_fallback`(물품명으로 대체), `photo_filter`(사진 조건으로 SQL 조회), `photo_vector`(사진 특징 벡터로 정렬) 중 하나입니다. `notices`는 0개 이상의 공개 공고입니다. 공고 키는 `notice_id`, `item_name`, `category`, `sub_category`, `color`, `date`, `place`, `org`, `features`, `photo`이며 레코드에 따라 일부가 생략될 수 있습니다. `features`는 공개 특징의 이름과 값을 담은 객체이고 `photo`는 공고 사진 경로입니다. `photo_vector`에서만 `similarity`가 추가되며 값은 실수 또는 `null`입니다. 입력 오류는 422, 크기 초과는 413, 검색 중 처리된 OpenAI·임베딩 연결 오류는 503을 반환합니다.

| 인터페이스 | 용도 |
| --- | --- |
| `GET /api/categories` | 표준 분류·색상 목록 |
| `GET /api/notices` | 승인된 공개 공고 목록 |
| `GET /api/notices/{notice_id}` | MCP Resource `lost://notices/{notice_id}`를 통한 공개 공고 상세. 응답은 `ok`, `text`, `data`를 포함 |
| `/api/drafts` | 습득물 작업 접수·목록·검토와 담당자 결정 |
| MCP `publish_notice(notice, verify_features, thread_id)` | 승인된 작업과 공고 연계 및 게시. `notice_id`와 공고 수를 반환 |

다른 에이전트는 검색 및 공고 조회 HTTP API를 사용할 수 있습니다. MCP 게시 호출의 `thread_id`는 최근 결정이 승인 또는 수정 후 승인이고 실행 중인 작업에 연결되어야 합니다.

## DB 연결과 스키마

`DATABASE_URL`을 비우면 `data/registry.sqlite`에 작업과 공고가 저장되고 `data/checkpoints.sqlite`에 LangGraph 상태가 저장됩니다. 로컬 기동 시 스키마를 자동 생성합니다. SQLite는 기존 `data/jobs.json`, `data/notices.json`이 있으면 최초 한 번 이전하며, 공개 특징이 있는 이전 공고는 임베딩 생성까지 성공해야 이전이 커밋됩니다.

공유 저장소는 `DATABASE_URL`에 PostgreSQL 연결 문자열을 설정합니다. Supabase에서는 Connect의 Session pooler 주소를 사용할 수 있습니다. 앱이 시작 시 테이블과 뷰를 준비하므로 스키마 변경 권한이 있는 DB 역할 및 `security_invoker` 뷰를 지원하는 PostgreSQL 15 이상이 필요합니다.

| 목적 | SQLite | PostgreSQL/Supabase |
| --- | --- | --- |
| 등록 작업 | `jobs`(`thread_id`, 생성 시각, 상태, `notice_id`, JSON 문자열 `payload`) | 기존 `jobs(thread_id, data JSONB)` |
| 공개 공고 | `notices`(`notice_id`, `thread_id`, `payload`, 표준 날짜·위치·분류·색상) | 기존 `notices`의 공고 칼럼에 `thread_id`와 검색용 `match_place` 추가 |
| 본인확인 정보 | `notice_verification(notice_id, payload)` | `notices.verify` JSONB |
| 공개 특징 임베딩 | `notice_embeddings(notice_id, model, vector)` | 같은 구조. `vector`는 JSON 배열을 담은 텍스트 |
| 조회 및 이전 | `registry_jobs`·`registry_notices` 뷰, `migrations` 이전 표시 | `registry_jobs`·`registry_notices` 뷰, 등록 저장 테이블 RLS 활성화 |
| 그래프 상태 | 별도 SQLite 파일에 LangGraph가 생성 | `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` |

## 매칭 기준과 종료 조건

1. 습득일이 분실일 당일 이후이고, 정규화된 공고 위치에 입력 위치 문자열이 포함되어야 합니다. 표준 대·소분류와 색상은 각 조건의 양쪽 값이 확인되면 일치해야 합니다. 사진 색상을 확인한 경우 입력값보다 우선합니다.
2. 텍스트 검색과 공개 세부 특징이 없는 사진 검색은 전체 SQL 결과를 습득일 오름차순, 같은 날에는 공고 ID 오름차순으로 반환합니다. 후보가 없으면 빈 배열을 반환합니다.
3. 사진의 공개 세부 특징이 있고 후보가 있으면 BGE-M3 벡터 간 코사인 유사도(−1~1)를 사용합니다. 점수가 높은 순서로 최대 5건을 반환합니다. 벡터 누락, 길이 불일치, 영벡터 등으로 점수를 계산할 수 없는 후보는 마지막에 둡니다. 유사도에 별도의 합격 기준이나 날짜·위치 가중치는 없습니다.
4. 사진에서 물품을 판독하거나 구조화하지 못하면 물품명을 힌트로 한 번 더 판독합니다. VLM 호출에서 예외가 발생하거나 두 번의 판독에서 사용 가능한 분류를 얻지 못하면 텍스트 검색으로 전환합니다. SQL 후보가 없을 때 조건을 자동 완화하거나 다시 검색하는 단계는 없습니다.
5. 등록 검증 실패는 초기 추출 후 최대 2회 자동 재추출합니다. 이후에도 문제를 발견하면 담당자에게 함께 표시합니다. 담당자 수정 요청으로 돌아가는 절차도 최대 2회이며, 상한 이후에는 직접 수정 후 승인하거나 폐기할 수 있습니다. 승인·수정 후 승인으로 게시가 완료되거나 폐기되면 등록 그래프가 끝납니다. 게시 실패 시 담당자 결정에서 다시 대기합니다.

## 현재 한계

- 분실 검색 입력과 사진을 서비스 DB에 저장하지 않습니다. 검색 사진은 메타데이터를 제거한 픽셀을 OpenAI에 전달하며 픽셀 속 개인정보를 자동으로 가리는 등록 사진 OCR은 적용되지 않습니다. 가상 데이터나 개인정보가 제거된 사진으로 검증하세요.
- 위치는 부분 문자열을 비교합니다. 주소 정합성, 거리, 오타나 유사 지명은 별도로 판정하지 않습니다. 검색 결과는 확인할 공고 후보이며 소유권 자동 확인, 신고 이력, 알림은 구현 범위에 포함되지 않습니다.
- 기존 PostgreSQL 공고 벡터를 자동으로 일괄 생성하지 않습니다. 벡터가 없는 기존 공고도 SQL 후보에 포함됩니다. 공고 사진은 접수 PC의 `uploads/`에 저장되므로 DB를 공유해도 다른 PC에서 해당 파일을 조회할 수 없을 수 있습니다.
- PoC의 등록 및 담당자 검토 경로에는 운영용 인증·권한 검증이 없습니다. 테스트는 localhost와 별도 DB에서 실행하세요. 시작 시 중단된 작업을 복구 처리하므로 동일 작업 DB에 연결한 웹 인스턴스를 동시에 기동하는 시나리오는 검증 대상에서 제외했습니다.

## 테스트 실행

테스트는 가상 입력을 사용합니다. 앱 테스트가 import할 때 필요한 형식상 키를 설정하고 실행합니다.

```powershell
$env:OPENAI_API_KEY = 'test-placeholder'
.\.venv\Scripts\python.exe -X utf8 -m tests.test_rules
.\.venv\Scripts\python.exe -X utf8 -m tests.test_ocr
.\.venv\Scripts\python.exe -X utf8 -m unittest tests.test_matching -v
```

매칭 회귀 테스트는 임시 SQLite DB와 대체 모델 호출을 사용합니다. 입력 검증, 사진 재판독, SQL 조건, Top 5 정렬, 비공개 정보 제외, 체크포인트 승인, 이전 실패 시 롤백을 다룹니다.


Windows의 새 Python 3.12 환경에서 규칙·OCR 규칙 및 매칭 회귀 테스트 12건을 통과했습니다. 가상 공고로 SQLite와 로컬 PostgreSQL 18에서 앱 시작, MCP 게시·상세 조회, SQL 텍스트 검색과 벡터 정렬을 확인했습니다. 별도 가상 문장으로 로컬 Ollama의 BGE-M3 1,024차원 벡터 생성을 확인했습니다. API 통합 테스트의 OpenAI 호출과 벡터는 대체 값을 사용했으며 실제 OpenAI·팀 Supabase 연결은 검증 범위에 포함하지 않았습니다.

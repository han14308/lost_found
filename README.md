# 습득물 공고 표준화 멀티에이전트 (PoC)

어느 기관에서 등록하든 같은 품질의 습득물 공고가 올라가도록, **매칭에 필요한 특징은 빠짐없이 채우고 식별 정보는 지키는** 멀티에이전트입니다.
경찰민원24에 추가할 기능을 제안하는 시안이라, 화면은 경찰민원24(KRDS)와 같은 모양으로 만들었습니다.

- 기획: 노션 「습득물 공고 표준화 멀티에이전트」
- 코드 범위: 노션 「에이전트 수업 총정리」의 LangGraph · MCP 내용 안에서만 작성

## 현재 공고 등록 구조 (2026-12-04)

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

## 실행

전체 의존성 설치에는 Python 3.11 이상이 필요합니다.

```bash
uv venv --prompt mcp_1 .venv            # 처음 한 번
uv pip install -r requirements.txt       # 처음 한 번
.venv/bin/uvicorn app.main:app --port 8000
```

- 브라우저에서 http://127.0.0.1:8000 (MCP 서버 8801은 웹 서버가 같이 켜고 끕니다)
- 프로젝트 루트의 `.env` 또는 상위 폴더 `.env`에 `OPENAI_API_KEY` 필요. 등록 분류는 Sol 고정, 설명은 `NOTICE_DESCRIPTION_MODEL` (기본 `gpt-6-luna`), 검색·기존 경로는 `MCP_LAB_MODEL`
- `.env`에 `DATABASE_URL`도 설정합니다. 팀 Supabase Direct / Session pooler 또는 로컬 Compose PostgreSQL을 사용합니다.
- 규칙 테스트(모델 없이): `.venv/bin/python -m tests.test_rules`
- 정답셋 평가(대분류·소분류·색상): `.venv/bin/python -m eval.run_eval [--limit 5] [--golden 경로]`, 다시 채점만: `--score data/eval/runs/<파일>.jsonl`
- 평가 결과 검토·직접 채점: 서버를 켜고 http://127.0.0.1:8000/eval.html (정답 수정, 맞음/틀림 → `<파일>.review.json`, 점수에 반영)
- `.env`에 `DATABASE_URL` 필요: Supabase 대시보드 Connect → Direct → Method **Session pooler** 주소 (Direct connection 주소는 IPv6 전용이라 안 됨)
- 등록한 데이터는 계속 쌓입니다 (서버를 다시 켜도 유지)
  - Supabase `jobs` 테이블: 등록 입력·사진 판독·초안·담당자 결정 이력 (개선용 데이터셋). 같은 `DATABASE_URL`을 쓰는 팀원과 공유
  - Supabase `notices` 테이블: 게시된 공고(항목별 칸)와 본인확인용 특징. `notices_json`은 칸으로 나누기 전 기록
  - Supabase `checkpoints` 등 4개 테이블: 그래프 중간 상태(PostgresSaver). 팀원이 등록한 승인 대기 건도 이어서 승인 가능
  - 내 컴퓨터에만: `uploads/` 사진 (git에는 안 올림)
  - `data/jobs.json`, `data/notices.json`, `data/checkpoints.sqlite`는 Postgres로 옮기기 전 기록 (지금은 안 씀)

## 텔레그램 분실물 접수봇

공개 HTTPS 주소나 터널 없이 텔레그램 **개인 채팅(DM)**에서 접수할 수 있습니다.
카카오와 같은 LangGraph 접수 로직과 PostgreSQL `lost_reports`를 사용합니다.
그룹·채널 메시지와 다른 사용자의 버튼 입력은 처리하지 않습니다.

1. 텔레그램 [@BotFather](https://t.me/BotFather)에게 `/newbot`을 보내 봇을 만듭니다.
2. 프로젝트 `.env`에 `TELEGRAM_BOT_TOKEN=발급받은토큰`을 입력합니다.
   기존 `OPENAI_API_KEY`, `MCP_LAB_MODEL`, `DATABASE_URL`을 그대로 사용합니다. 카카오 설정은 필요 없습니다.
3. 프로젝트 루트에서 실행합니다. 로컬 DB를 사용할 때만 Docker Desktop과 Compose가 필요합니다.

```powershell
docker compose up -d --wait # Supabase를 사용하면 생략
.venv\Scripts\python.exe -X utf8 -m app.telegram --check
.venv\Scripts\python.exe -X utf8 -m app.telegram
```

출력된 `https://t.me/봇이름`을 열어 **시작**을 누르고 분실 상황을 보내세요.
예: `어제 강남역에서 검은 지갑을 잃어버렸어요` → 추가 질문 → 요약 → **접수하기** → 접수번호.
요약에 본인확인용 특징은 표시하지 않으며, 프로젝트 내부에 저장합니다.

| 명령 | 기능 |
| --- | --- |
| `/start` | 접수 시작 또는 기존 접수 이어하기 |
| `/new` | 작성 중인 내용을 비우고 새 접수 |
| `/cancel` | 작성 중인 접수 취소 (이미 확정된 신고는 삭제하지 않음) |
| `/status` | 마지막 접수 결과와 버튼 다시 표시 |
| `/help` | 사용 안내 |

지하철역·노선 조회까지 사용하려면 별도 터미널에서 아래 MCP 서버를 실행합니다.

```powershell
.venv\Scripts\python.exe -X utf8 -m mcp_server.lost_mcp
```

조회 서버가 꺼져 있어도 입력한 장소는 유지되고 접수는 계속됩니다.
텔레그램 봇은 PC와 실행 프로세스가 켜져 있는 동안 작동하며, 종료는 `Ctrl+C`입니다.
같은 봇은 한 프로세스만 실행하고, 개발용으로 메시지를 순서대로 처리합니다.
기존 웹훅이 설정된 봇은 실행 시 안내하고 종료하며 자동으로 웹훅을 삭제하지 않습니다.

대화는 `telegram_intake_sessions`, 처리 결과는 `telegram_intake_updates`, 수신 위치는
`telegram_polling_offsets`에 저장합니다. 재시작 후 대화를 이어가고 전송 재시도 때 중복 신고를 막습니다.
전송 직후 프로세스가 중단되면 안내 메시지는 중복 표시될 수 있지만 신고 저장은 중복되지 않습니다.
카카오의 대화·재시작 복구와 독립적으로 동작합니다.

```powershell
$env:TEST_DATABASE_URL = 'postgresql://lost_found:lost_found_dev@127.0.0.1:5433/lost_found'
.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_telegram.py -v
```

## 터미널 접수와 MCP 역·노선 조회

프로젝트 루트에서 터미널 두 개를 열어 순서대로 실행합니다.

```powershell
# 터미널 1: 역 조회 도구를 제공하는 MCP 서버
.venv\Scripts\python.exe -X utf8 -m mcp_server.lost_mcp
# 터미널 2: 자연어 분실물 접수 (.env의 OPENAI_API_KEY 사용)
.venv\Scripts\python.exe -X utf8 -m app.intake_cli
```

`app.main` 웹 서버가 실행 중이면 MCP 서버도 함께 실행되므로 터미널 1은 생략합니다.
카카오 접수 서버만 실행하는 경우에도 MCP 서버는 별도로 켜야 합니다.

- `app/intake_cli.py`: 터미널 입력, 추가 질문, 완료 출력. CLI는 DB에 저장하지 않습니다.
- `agents/lost_intake.py`: 자연어 추출 후 장소가 변경되면 같은 파일의 `expand_location()`에서 MCP를 호출합니다.
- `mcp_server/lost_mcp.py`: 읽기 전용 `lookup_station(place)` 도구를 제공합니다.
- `mcp_server/subway.py`: [서울교통공사 사이버스테이션](https://www.seoulmetro.co.kr/kr/cyberStation.do)의
  [공개 노선도 데이터](https://www.seoulmetro.co.kr/kr/getLineData.do)를 읽고 1시간 동안 메모리에 캐시합니다.
  API 키는 필요하지 않으며, 해당 노선도에 수록된 수도권 역만 조회합니다. 전국 역 전체나 실시간 운행 정보는 아닙니다.

예: `강남역 2번 출구`를 입력하면 원문 `place`는 그대로 유지하고 다음 정보를 추가합니다.

```json
{
  "location": {
    "query": "강남역 2번 출구",
    "status": "matched",
    "stations": [{
      "station_id": "0222",
      "station_name": "강남",
      "lines": ["2호선", "신분당선"],
      "station_codes": {"2호선": "0222", "신분당선": "4307"}
    }],
    "source": "https://www.seoulmetro.co.kr/kr/getLineData.do"
  }
}
```

터미널과 카카오 요약에는 `역·노선 후보: 강남 (2호선, 신분당선)`으로 표시합니다.
`location`은 AI 추출 스키마에서 제외하고 MCP 결과로만 채웁니다. 같은 장소는 대화 턴마다 다시 조회하지 않습니다.
장소를 변경하면 이전 조회 결과를 교체하며, `모름`으로 정정하면 제거합니다.
환승 노선과 동명역은 후보이며 실제 분실 노선을 확정하지 않습니다. 노선도 좌표는 지리 좌표가 아니므로 저장하지 않습니다.
조회 결과가 없으면 `not_found`, MCP/원본 사이트 장애 시에는 `unavailable`을 기록하고 접수를 계속합니다.
조회 장애 후에는 장소를 다른 값으로 바꿨다가 다시 입력하거나 새 접수를 시작하면 재조회합니다.

```powershell
# 외부 API 없이 역 매칭·MCP·위치 변경/장애 처리 검증
.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_subway.py -v
```

## 사진이 있는 경찰청 습득물 DB

수집 코드·설정·DB·사진은 `collector/`에 모았습니다. 사진 수집, 중복 제거된 413장 데이터셋과 독립 검수 서버 사용 방법은 [수집기 안내](collector/README.md)를 참고하세요.

## 카카오톡 분실물 접수 서버

카카오는 메시지 전달과 말풍선 표시만 맡습니다. 대화 내용은 Python에서 처리하며,
기존 습득물 웹 앱과 독립적으로 `8001` 포트에서 실행합니다. 텍스트와 선택 사진 1장을 접수합니다.
사진은 첨부 저장만 합니다. 습득물 매칭은 텍스트 조건만 사용하며, 사진 검색과 경찰 시스템에 실제 신고하는 연동은 포함하지 않습니다.

### 코드 읽는 순서

1. [`app/kakao.py`](app/kakao.py)의 `receive_message()` — 카카오 JSON에서 사용자와 메시지를 꺼냅니다.
2. 같은 파일의 `process_event()` — 응답을 먼저 반환한 뒤 대화를 처리합니다.
3. [`agents/lost_schema.py`](agents/lost_schema.py)의 `LostReport` — 필수/선택 항목, 값의 형식, 누락 시 질문을 정의합니다.
4. [`agents/lost_intake.py`](agents/lost_intake.py)의 `build_graph()` — LangGraph의 노드와 조건부 분기를 연결합니다.
5. 같은 파일의 `extract_fields()` → `validate_schema()` → `ask_missing()` / `summarize()` — LangChain으로 추출한 뒤 스키마 검사 결과에 따라 재질문하거나 요약합니다.
6. [`app/intake_store.py`](app/intake_store.py)의 `complete()` — 스키마를 다시 검사하고 확인된 신고와 대화 상태를 함께 저장합니다.
7. `kakao_response()` / `deliver_callback()` — 결과를 카카오 말풍선으로 변환하고 전달합니다.

예: `어제 강남역에서 검은 지갑을 잃어버렸어요` → 필수 정보가 모두 있으면 바로 요약 → **접수하기** → 접수번호.
LangChain의 `with_structured_output()`이 자연어에서 값을 추출하고 LangGraph가 다음 흐름으로 처리합니다.

```text
메시지 → 시작/취소/확인 분기 → 정보 추출 → 기존 값과 병합 → 스키마 검사
                                                        ├─ 누락/오류 → 해당 항목 질문
                                                        ├─ 입력 완료 → 요약·확인 버튼
                                                        └─ 유효한 확인 버튼 → 접수 확정
```

한 메시지에 여러 값이 있으면 한꺼번에 반영하고, 짧은 답변은 직전 질문과 함께 해석합니다.
필수 입력은 `item_name`(문자열), `lost_date`(날짜), `place`(문자열), `color`(matching 표준 색상 코드)입니다. 사진·특징·분류·브랜드는 선택입니다.
분실 날짜는 `YYYY-MM-DD`로 검증합니다. 날짜를 모른다고 하면 임의로 저장하지 않고 날짜를 다시 질문합니다.
필수 여부는 `LostReport`의 기본값 유무로 정하며, 부분 추출용 `ExtractedFields`도 이 스키마에서 생성합니다.
누락 항목 검사·확인 버튼 검증·중복 접수 방지는 코드가 담당합니다.

추가 질문을 반환하면 이번 그래프 실행은 종료합니다. 다음 카카오 메시지가 오면 PostgreSQL에서 저장된 상태를
읽어 다시 `invoke()`하므로 대화가 이어집니다. `interrupt()`나 LangGraph 체크포인터는 사용하지 않습니다.
대화 상태와 신고를 하나의 DB 트랜잭션으로 저장하는 기존 구조를 유지합니다.
습득물 작업·공고·승인 대기 체크포인트는 `develop`의 Supabase 테이블 구조를 공유합니다.

### 로컬 실행 (PowerShell)

```powershell
uv pip install -r requirements.txt
docker compose up -d --wait
# .env.example을 참고해 .env 설정
.venv\Scripts\python.exe -m uvicorn app.kakao:app --host 127.0.0.1 --port 8001
```

- `DATABASE_URL`: 로컬 Compose 또는 팀 Supabase의 **Direct / Session pooler** 연결 문자열을 사용합니다. 세션 잠금을 사용하므로 Transaction pooler(6543)는 사용하지 않습니다. Supabase를 쓰면 위 Docker 실행은 생략합니다.
- `OPENAI_API_KEY`, `MCP_LAB_MODEL`: AI 정보 추출에 사용합니다.
- `KAKAO_SKILL_SECRET`: 직접 생성한 충분히 긴 임의 문자열. 아래 스킬 헤더와 같아야 합니다.
- `KAKAO_BOT_ID`: 챗봇 설정 화면의 봇 ID. 설정하면 다른 봇의 요청을 거절합니다.
- `.env`와 키는 Git에 올리지 않습니다. 서버는 `--workers 1`로 실행합니다.

### develop DB와 봇 통합

현재 브랜치는 `develop` 최신 변경(32eca2c)을 병합하고 텍스트 매칭을 기존 봇에 연결했습니다. `.env`의 `DATABASE_URL` 하나로 웹 앱·MCP·카카오·텔레그램이 같은 PostgreSQL에 연결됩니다.

| 테이블 | 용도 |
| --- | --- |
| `jobs` | 습득물 등록 작업과 담당자 승인 대기 목록 |
| `notices` | 습득물 공고. `verify`는 공개 Resource에서 제외 |
| `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` | 습득물 그래프 재시작·승인 재개 |
| `lost_reports` | 웹 폼과 두 봇이 확정한 분실물 접수 |
| `intake_photos` | 접수 사진 바이트. 신고의 `fields.photo` ID로 연결하고 RLS로 공개 접근 차단 |
| `kakao_intake_sessions`, `kakao_intake_events` | 카카오 대화·요청·콜백 상태 |
| `telegram_intake_sessions`, `telegram_intake_updates`, `telegram_polling_offsets` | 텔레그램 대화·중복 방지·수신 위치 |

서버는 테이블을 만들고 RLS를 활성화합니다. 서버에는 테이블 생성·소유 권한이 있는 DB 연결을 사용하고, Supabase 공개 API용 키를 `DATABASE_URL`에 넣지 않습니다.
`lost_reports`(분실물)와 `notices`(습득물)는 같은 DB의 별도 테이블이며, 접수 확정 뒤 습득물 검색 버튼으로 텍스트 후보를 조회합니다.
현재 브랜치의 이전 습득물 초안에서 제공하지 않는 색상·기관·상세내용은 빈 값으로 저장하며, 공개 특징의 색상이 있으면 사용합니다.

기존 로컬 봇 접수 데이터를 옮길 때는 **원본·대상의 카카오 서버와 텔레그램 폴러를 모두 종료**한 뒤 실행합니다.
`.env`의 `DATABASE_URL`은 대상 Supabase로 설정합니다.

```powershell
$env:SOURCE_DATABASE_URL = 'postgresql://lost_found:lost_found_dev@127.0.0.1:5433/lost_found'
.venv\Scripts\python.exe -m app.migrate_intake          # 원본 건수 확인
.venv\Scripts\python.exe -m app.migrate_intake --apply  # 백업 후 이관
Remove-Item Env:SOURCE_DATABASE_URL
```

접수용 6개 테이블만 복사하고 기존 습득물·작업·체크포인트는 유지합니다.
접수번호·대화·확인 버튼·텔레그램 수신 위치를 보존하고 다음 접수번호도 이어집니다.
대상에 다른 접수 데이터가 있으면 전체 이관을 취소하며, 이미 동일하게 이관된 데이터는 다시 복사하지 않습니다.
원본 DB는 유지하고 별도 백업을 Git 제외 경로 `data/intake-backup-*.json`에 저장합니다. 백업에는 비공개 접수 정보가 있으므로 공유하지 않습니다.
이관이 끝나면 새 `DATABASE_URL`로 봇을 다시 실행합니다.

### 카카오 관리자센터 설정

1. **스킬 → 분실물 접수**의 URL에 `https://터널주소/kakao/skill`을 입력합니다.
2. 같은 화면의 **헤더값 입력**에 Key `X-Skill-Key`, Value는 `.env`의 `KAKAO_SKILL_SECRET` 값을 입력합니다.
3. **시나리오 → 폴백 블록**에서 이 스킬을 선택하고, 봇 응답을 **스킬데이터 사용**으로 저장합니다.
4. 블록의 **더보기 → Callback 설정**을 켭니다. 카카오가 보낸 콜백 주소로 AI 결과를 돌려줍니다.
5. 개발 채널에서 `분실물 접수` 또는 분실한 상황을 보냅니다. 운영 채널은 블록을 배포한 뒤 사용합니다.

콜백을 켜기 전에도 `결과 확인` 버튼으로 처리 결과를 볼 수 있습니다. 콜백 전달이 실패한 경우에도
`결과 확인`을 입력하면 마지막 결과를 다시 보여줍니다. 새 메시지 처리 중에는 다음 메시지를 접수하지 않고
결과 확인 후 다시 보내도록 안내합니다. 서버 재시작 시 처리 중이던 요청은 실패 표시되지만 이전 입력은 유지됩니다.
현재는 개발용 단일 프로세스 구성으로, 콜백 자동 재시도나 영속 작업 큐는 없습니다.

`lost_reports`는 사용자 확인이 끝난 신고, `kakao_intake_sessions`는 진행 중 대화,
`kakao_intake_events`는 요청·응답·콜백 전송 상태를 저장합니다. 신고 조회를 공개 HTTP API로 제공하지 않습니다.

### 검증

```powershell
$env:TEST_DATABASE_URL = 'postgresql://lost_found:lost_found_dev@127.0.0.1:5433/lost_found'
.venv\Scripts\python.exe -m unittest discover -s tests -p test_kakao_intake.py -v
```

AI 호출은 가짜 추출기로 대체합니다. PostgreSQL 테스트는 임시 스키마를 사용하고 종료 시 해당 스키마만 제거합니다.
그래프 분기, 여러 메시지의 값 병합, 누락/잘못된 값 재질문, 수정 후 확인, 중복 방지,
미완료 대화의 재시작 복구와 저장 직전 스키마 검사를 검증합니다.
개발 서버가 같은 DB에서 실행 중이면 먼저 종료한 뒤 테스트합니다(단일 서버 잠금).
실제 카카오 대화 확인은 개발 채널에서 별도로 진행합니다.

참고: [카카오 스킬 요청·응답 규격](https://kakaobusiness.gitbook.io/main/tool/chatbot/skill_guide/answer_json_format),
[카카오 콜백 설정](https://kakaobusiness.gitbook.io/main/tool/chatbot/skill_guide/ai_chatbot_callback_guide).

## 화면

| 주소 | 화면 | 상태 |
| --- | --- | --- |
| `/` | 습득물 등록 · 작업 목록 · 초안 검토 · 최근 등록된 습득물 | 동작 |
| `/lost_new.html` | 분실물 신고 | DB 접수·사진 첨부 |
| `/lost.html` | 분실물 텍스트 매칭 | 실제 공고 검색 |
| `/notice.html?id=F-0001` | 상세 보기 (경찰민원24 "분실물 상세 보기" 모양). id 없으면 예시 | 동작 (상세내용은 등록 때 표준 문구로 만든 것) |

## 폴더

```
agents/        LangGraph 에이전트
  categories.py  경찰민원24에서 수집한 정해진 값: 분류, 색상 코드, 상세내용 문구 틀, 물품명 예시, 유형별 템플릿
  state.py       NoticeState, handoff
  nodes.py       registration · verification · privacy · approval 노드
  graph.py       엣지 연결, graph 객체
mcp_server/    MCP
  lost_mcp.py    서버: Resource lost://notices/{id}, Tool publish_notice
  client.py      클라이언트: 가리기(mask), 허용 목록, read_resource, call_tool
app/           FastAPI
  main.py        앱, MCP 서버 켜고 끄기, 라우터·화면 연결
  jobs.py        초안 작업 대기열 (동시 3건, 대기 20건)
  routes/        drafts.py(등록·상태·결정), notices.py(공고 조회)
static/        화면 (style.css, common.js, 페이지 3개)
tests/         모델 없이 도는 규칙 테스트
```

더 자세한 구조는 [ARCHITECTURE.md](ARCHITECTURE.md), 왜 이렇게 했는지는 [DECISIONS.md](DECISIONS.md).

## 아직 안 된 것

- 접수기관·보관장소·연락처·습득 시각 입력 개선 (공개 설명문 작성은 현재 등록 경로에 구현)
- 웹 화면의 분실물 신고 저장(봇 접수는 DB 저장 완료), 분실물–습득물 매칭(노션 4-3), 본인 확인
- 여러 웹 서버에서 동시에 같은 승인 작업을 처리하는 분산 작업 큐


## 분실물 폼 API와 특이사항

`POST /api/lost-reports`는 폼 입력을 받습니다. 구현은 `app/routes/lost_reports.py`입니다.

```python
item_name: str = Form(...)
lost_date: date = Form(...)
place: str = Form(...)
color: Literal[tuple(COLORS)] = Form(...)
special_notes: str = Form("", max_length=400)
```

성공 응답은 `201`, `{"report_id":"L-000002","status":"submitted"}` 형식입니다.
웹 서버(8000)의 `/lost_new.html`에는 필수 항목 뒤에 특이사항 입력칸이 있습니다. 빈 값은 `없음`으로 저장합니다.
카카오 서버(8001)에도 같은 API를 제공하며 `X-Skill-Key` 인증이 필요합니다.

- 두 봇은 필수 정보가 모두 유효해진 뒤 마지막으로 특이사항을 질문합니다. 답변 또는 **특이사항 없음** 버튼을 받은 뒤 요약·접수 확정으로 넘어갑니다.
- 특이사항은 400자 이내의 원문으로 `lost_reports.fields.special_notes`에 저장합니다. 먼저 언급한 특이사항이 있어도 마지막에 추가 내용을 확인합니다.
- 분실자 사진 업로드·다운로드·사진 검색 전달은 중단했습니다. 봇에서는 텍스트 입력을 안내하고, 폼 API에 `photo`를 보내면 422를 반환합니다.
- 기존 접수와 사진 데이터는 삭제하지 않습니다. 이전 접수의 사진 ID는 읽을 수 있지만 matching에 전송하지 않습니다.
- 접수 확정 뒤 **습득물 검색**을 누르면 물품명·분실 날짜·장소·색상·특이사항을 matching의 `POST /api/search`에 전달합니다. 특이사항이 없는 과거 접수는 `없음`으로 전달합니다. 사진과 별도 본인확인용 특징은 보내지 않습니다.
- `feature/matching_embedding`의 특이사항 임베딩 매칭을 사용합니다. 대·소분류·색상으로 후보를 선택한 뒤 특이사항 유사도로 정렬하며, 날짜·장소는 후보 필터에 사용하지 않습니다.
- 날짜는 한국 시간 기준 오늘까지 허용합니다. 장소가 `모름`이면 접수는 가능하지만 검색 전에 다시 입력받습니다.
- 결과는 5개씩 이전·다음 버튼으로 보여주며 페이지 이동 시 재검색하지 않습니다.

### matching 검색 서버 연결

접수 서버의 `.env`에 `MATCHING_API_URL=http://127.0.0.1:8002`를 설정합니다. URL에는 `/api/search`를 붙이지 않습니다. matching 서버는 같은 공고 DB와 OpenAI 설정을 사용해야 합니다. 기존 루트 웹(8000)·카카오(8001)와 다른 포트로 실행합니다.

```powershell
# 프로젝트 루트에서 별도 터미널
cd matching
$env:MCP_PORT = '18801'
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8002
```

Ollama를 실행하고 `ollama pull bge-m3`로 모델을 준비하세요. `OLLAMA_URL` 기본값은 `http://127.0.0.1:11434`입니다. `.env`의 DB 연결 정보가 matching 프로세스에도 적용되는지 확인하세요. 분실자 봇은 같은 API에 특이사항을 포함한 텍스트 5개를 전송합니다. 새 응답에는 `mode`가 없으며, 봇은 이를 특이사항 매칭 결과로 표시합니다. 임베딩 실패 시 후보를 유지하고 사용자에게 안내합니다. HTTP 연결은 5초, 검색 응답은 최대 180초 기다리며 실패 시 사용자가 재검색할 수 있습니다.

특이사항·사진 차단·폼 검증 테스트: `tests/test_intake_notes.py`. DB 통합 테스트는 운영 DB가 아닌 별도 임시 DB를 `TEST_DATABASE_URL`과 `DATABASE_URL`에 설정해 실행하세요.


## 웹·봇 특이사항 매칭 통합 (2026-12-01)

- 루트 웹 `/lost.html`, 카카오, 텔레그램 모두 `app/intake_search.py`의 HTTP 어댑터로 독립 matching 서버를 호출합니다. 접수 서버의 `MATCHING_API_URL`은 matching 서버(기본 8002)를 가리켜야 합니다. 루트 웹이나 카카오 서버 자신을 지정하지 마세요.
- 웹 `POST /api/search`는 `item_name`, `lost_date`(YYYY-MM-DD), `place`, `color`(표준 색상), `special_notes`(1~400자)를 필수 폼 필드로 받습니다. 특이사항이 없으면 `없음`을 입력합니다. 사진은 받지 않습니다.
- 웹과 봇은 같은 `LostReport` 검증을 사용합니다. 미래 날짜, 빈 문자열, 비표준 색상과 너무 긴 특이사항은 거절합니다. 봇은 자연어 색상을 표준값으로 변환하며, 특이사항이 없는 과거 신고는 `없음`으로 전달합니다.
- matching은 물품명을 대·소분류로 분류하고, 대분류·소분류·색상이 같은 공고를 조회합니다. 공개 공고 본문의 특이사항과 입력 특이사항을 BGE-M3로 비교해 유사도 순으로 정렬합니다. 날짜·장소는 후보 필터로 사용하지 않습니다.
- 응답은 `{"notices":[...]}`이며 후보에 `similarity`가 포함됩니다. `embedding_failed: true`이면 웹과 봇 모두 계산 실패를 안내하고 후보를 유지합니다. 웹은 응답 순서대로 표시하고 봇은 5개씩 나눠 표시합니다.
- 연결 실패는 웹에서 503, 시간 초과는 504, 읽을 수 없는 응답은 502로 안내합니다. 사용자 입력 오류는 422입니다. 봇은 실패해도 확정 접수를 보존합니다.
- 원래 `app/search.py`의 날짜·장소 기반 SQL 검색은 웹·봇 경로에서 더 이상 호출하지 않습니다. `matching/`을 실행하지 않으면 웹·봇 매칭도 동작하지 않습니다.
- 공개 공고는 같은 PostgreSQL DB의 `notices`와 matching의 `registry_notices` 뷰를 사용합니다. 입력의 `lost_date`와 공고의 `found_date`는 서로 다른 날짜이며, 공고 응답에서는 습득일이 `date`로 표시됩니다. 본인확인 정보는 검색 결과에서 제외합니다.
- 검증: `tests/test_web_matching.py`, `tests/test_matching_api.py`, `tests/test_search_integration.py`. 실제 DB를 바꾸는 통합 테스트는 별도 테스트 DB에서만 실행합니다.


### 통합 접수·검색 흐름

1. 카카오/텔레그램 문장 → `agents/lost_intake.py`에서 필드 추출 → `LostReport` 검증. 부족한 필드만 질문합니다.
2. `item_name`, `lost_date`, `place`, `color`가 채워지면 마지막으로 특이사항을 질문합니다. 답변이나 `없음`을 받은 뒤 요약과 확인 버튼을 표시합니다.
3. 접수하기 버튼 → 특이사항을 포함한 대화 상태·접수를 DB에 함께 저장합니다. 이 시점에는 검색을 자동 실행하지 않습니다.
4. 습득물 검색 버튼 → `app/intake_search.py` → `MATCHING_API_URL/api/search`에 특이사항을 포함한 텍스트 폼 전송 → 결과를 봇으로 표시합니다.
5. 웹 `/lost_new.html`은 같은 스키마의 접수 API를 호출하고, `/lost.html`은 접수 저장 없이 검색 API를 직접 호출합니다.

공통 스키마는 `agents/lost_schema.py`, 색상·분류 기준은 루트 `agents/categories.py`입니다. 과거 `lost_at`/`lost_place` 변환은 `normalize_legacy_fields()` 한 곳에서 담당하며 미완료 대화와 과거 확정 접수 검색에 함께 사용합니다. 확정 접수 원본은 변경하지 않습니다. 과거 상대 날짜는 현재 날짜로 해석하지 않고 재입력을 안내합니다.

## 과거 분류 실험 이력 (현재 기본 경로가 아님)

아래는 당시 설계 기록입니다. 현재 경로·분류·마스킹 정책은 문서 상단을 따릅니다.

### 사진 기반 검증과 카드 통합 (2026-12-01)

- 카드 소분류는 `카드`와 `기타카드`입니다. 신용·체크·일반·교통카드는 `카드`, 용도가 확인되는 매장 충전·기프트·멤버십·출입 카드 및 여러 종류의 혼합 묶음은 `기타카드`입니다. 분류 경계는 `CLASSIFICATION_RULES`에서 등록·검증·검색에 함께 전달합니다.
- 검증기는 등록 단계에서 마스킹 처리한 사진을 다시 봅니다. 기존 판독문이 틀렸다면 `corrected_photo_desc`로 정정하여 다음 재추출에 전달합니다. 사진 읽기 실패 시 원본으로 우회하지 않고 확인 필요 상태를 반환합니다. OCR이 설치되지 않은 환경에서는 기존 마스킹 함수의 원본 반환 동작이 유지됩니다.
- `verification_photo_checks`는 검증기가 사진을 직접 받은 횟수입니다. 자동 재분류는 아래 공통 예산으로 제한하며, 남은 검증 문제는 담당자 확인 대상으로 남습니다.
- matching 검색은 예전 `신용(체크)카드`, `일반카드`, `교통카드`로 저장된 공고도 통합 `카드` 검색에 포함합니다. 저장된 공고 원본은 변경하지 않습니다.
- 검증: 루트와 matching의 `tests/test_visual_verification.py`, matching의 `tests/test_matching.py`. 실행 중인 앱 프로세스에는 재시작 또는 자동 리로드 후 적용됩니다.

### 대분류 라우터와 소분류 전문 에이전트

- `agents/classification.py`에 20개 대분류의 범위와 62개 소분류의 정의를 분리했습니다. 라우터가 대분류를 선택하면 그 분야 전문 에이전트 하나가 소분류·물품명·특징을 추출합니다. 각 단계는 기존 사진 판독문과 마스킹 처리 경로의 사진을 함께 받습니다.
- 전문 에이전트의 응답 스키마는 담당 대분류와 그 소분류만 허용합니다. 담당 분야가 명백하게 잘못됐으면 그래프에 복귀를 요청합니다. 에이전트 내부에서 다른 전문 에이전트를 직접 호출하지 않으며, 20개 에이전트를 모두 실행하지 않습니다.
- 신고자가 대분류를 직접 선택했다면 라우터를 건너뛰고 그 선택을 유지합니다. 대분류 수정 시 라우터와 전문 에이전트에, 소분류 수정 시 해당 전문 에이전트에 오류 근거를 전달합니다. 호출·판단 기록은 `classification_trace`에 남깁니다.
- `matching/agents/classification.py`에도 동일한 프롬프트를 유지합니다. 이름만으로 분류하는 분실자 검색 입력은 기존 텍스트 분류 경로를 유지하며, 이번 계층형 구조는 사진 기반 습득물 등록에 적용됩니다.
- 검증: `tests/test_hierarchical_classification.py`, `tests/test_visual_verification.py`. 전체 프롬프트는 평가 산출물 `prompts.json`에도 보존합니다.

### 공통 재분류 제한과 종료 조건

- `agents/retry_policy.py`의 `MAX_REVISIONS = 1`을 소분류 불일치와 최종 검증 실패가 함께 사용합니다. `revision_count`는 공통 state에 있으며, `revision` 노드에서 먼저 증가·체크포인트 저장한 뒤 모델을 다시 호출합니다. 분류·검증 노드는 이 카운터를 초기화하지 않습니다.
- 대분류 오류는 대분류 라우터부터 다시 처리합니다. 현재 `ENABLE_MINOR_RECLASSIFICATION=False`로 소분류·특징 오류는 자동 재분류하지 않고 담당자 검토 대상으로 남깁니다. 기본 경로에서는 예측 대분류가 `기타물품`일 때만 사진과 해당 소분류 규칙을 포함해 검증합니다. 수정 후에도 `기타물품`이면 재검증하고, 다른 대분류로 바뀌면 검증 없이 종료합니다. 검증기는 `error_scope`로 `none / major / minor / uncertain`을 반환합니다.
- 자동 수정 1회를 썼는데 오류가 남거나 사진만으로 판단 불가능하면 `classification_status=review_required`로 자동 분류를 종료합니다. 문제를 지우지 않고 기존 공개범위 처리 후 담당자 승인 화면에서 대기합니다. 해결되지 않은 소분류 에이전트의 대분류 불일치도 검증 성공으로 덮어쓰지 않습니다.
- 담당자의 명시적인 수정 요청은 기존 별도 상한 2회를 유지하지만 자동 수정 예산은 새로 주지 않습니다. 예전 체크포인트에 검증 실패·불일치 이력이 있고 새 카운터가 없다면 예산을 소진한 것으로 처리합니다.
- 정상 흐름의 분류 모델 호출은 대분류·소분류 2회이며, `기타물품`일 때 검증 1회가 추가됩니다. 검증 후 대분류 수정은 최대 6회이고, 수정 결과가 다른 대분류이면 5회입니다. `assemble(enable_verification=None)`이 이 기본 정책이며, 비교 실험용 `True`는 전체 검증, `False`는 전체 검증 생략입니다. 별도 사진 설명, 공개범위·본인확인 질문 생성, SDK 통신 재시도, 담당자의 새 수정 요청은 이 횟수에 포함하지 않습니다.
- 검증: 양쪽 앱의 `tests/test_bounded_classification.py`에서 실제 LangGraph와 모의 모델로 64개 오류 조합, 공통 예산 소진, 소분류만 수정, 체크포인트 재개, 담당자 수정 시 카운터 유지, 승인 대기를 확인합니다. 실사진 정확도는 별도 평가 대상입니다.

### 소분류 자동 재분류 정책 선택 (2026-12-01)

컴퓨터 경계 프롬프트를 보강한 검수 확정 200장 평가에서 소분류 MF1은 재분류 ON 61.47%, OFF 64.31%였습니다. 대분류 MF1은 모두 70.63%, OFF 대·소분류 동시 정확도는 65.50%(131/200)입니다. OFF는 동일 모델 실행 기록의 소분류 수정 요청 70건에서 후보를 유지하는 정책 재생이며 독립 API 반복평가는 아닙니다. 이에 양쪽 앱에서 소분류 자동 재분류만 기본 OFF로 선택했습니다. 근거는 `output/reviewed200_computer_boundary_20261201/ablation.json`입니다.

### 기타물품 조건부 검증 및 통장 경계 (2026-12-02)

- 기본 앱 경로는 대분류 `기타물품` 예측에만 기존 사진 검증기를 연결합니다. 다른 대분류의 소분류 `기타`에는 적용하지 않습니다.
- 통장은 `서류 > 통장`으로 분류합니다. 닫힌 표지의 통장·입출식·예금 표기와 접힘·제본·페이지 구조를 확인하며, 은행 로고만으로 통장을 추정하지 않습니다.
- `tests/test_conditional_verification.py`는 모든 비대상 대분류의 검증 생략, 대상 사진 검증, 대분류 수정 후 검증 생략, 공통 재분류 예산 및 체크포인트 재개를 검사합니다.

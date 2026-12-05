<h1 align="center">습득물 공고 표준화 멀티에이전트</h1>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="python">
  <img src="https://img.shields.io/badge/FastAPI-웹%20서버-009688" alt="fastapi">
  <img src="https://img.shields.io/badge/LangGraph-멀티에이전트-1C3C3C" alt="langgraph">
  <img src="https://img.shields.io/badge/MCP-공고%20게시-6E56CF" alt="mcp">
  <img src="https://img.shields.io/badge/status-PoC-yellow" alt="status">
</p>

<p align="center">
  <a href="#1-어떤-문제를-푸나요">문제</a> ·
  <a href="#3-동작-흐름">동작 흐름</a> ·
  <a href="#5-설치와-실행">빠르게 시작하기</a> ·
  <a href="#6-화면">화면</a> ·
  <a href="#7-분실물-접수-챗봇">챗봇</a> ·
  <a href="#9-평가">평가</a> ·
  <a href="#10-한계">한계</a> ·
  <a href="#11-더-읽을-문서">상세 문서</a>
</p>

**사진 한 장으로 어느 기관에서 등록해도 같은 품질의 습득물 공고를 만드는 멀티에이전트**

> **PoC(제안 시안)예요.** 경찰민원24에 추가할 기능을 제안하려고 만든 시안이라, 화면은 경찰민원24(KRDS)와 같은 모양으로 만들었어요. 실제 경찰민원24 서비스가 아니에요.

담당자가 습득물 사진을 올리면 에이전트들이 이 일을 나눠서 해요.
- **분류:** 사진만 보고 대분류 · 소분류를 한 번에 골라요(17개 대분류 · 86개 소분류).
- **특징 추출:** 물품명 · 색상 · 특징을 뽑아요.
- **개인정보 가리기:** 사진 속 글자(여권 번호 · 영문 이름 · 기계판독줄 등)와 얼굴을 가린 게시용 사본을 만들고, 특징을 **공개 / 본인확인용 / 비공개**로 나눠요.
- **설명문 작성:** 공개 정보만 받아 표준 공고 문장을 써요.

담당자가 승인하면 MCP 서버를 거쳐 공고로 게시되고, 분실자는 습득물 검색 · 분실물 매칭 화면에서 찾을 수 있어요.

```
습득물 사진 + 습득 정보  ──▶  분류 · 특징 · 가리기 · 설명문 (LangGraph)  ──▶  담당자 승인  ──▶  공고 게시 (MCP)  ──▶  검색 · 매칭
```

---

## 1. 어떤 문제를 푸나요

지금 습득물 공고는 등록하는 기관 · 담당자에 따라 품질이 크게 달라요.

| 문제 | 예 |
|---|---|
| **매칭에 필요한 특징이 빠져요** | 「휴대폰」만 적혀 있고 색상 · 기종 · 케이스 여부가 없어 분실자가 자기 물건인지 알 수 없어요 |
| **식별 정보가 그대로 나가요** | 신분증 · 여권 · 카드 사진이 가리지 않은 채 공고에 올라가요 |
| **분류가 제각각이에요** | 같은 물건이 기관마다 다른 분류로 등록돼 검색에 안 걸려요 |
| **본인 확인 근거가 없어요** | 공고에 특징을 다 적으면, 남의 물건도 「제 거예요」라고 찾아갈 수 있어요 |

그래서 **매칭에 필요한 특징은 빠짐없이 채우고, 식별 정보는 지키는 것**을 목표로 했어요. 본인만 아는 특징은 공고에 올리지 않고 수령할 때 묻는 질문으로 남겨요.

## 2. 주요 기능

- **사진 한 장으로 공고 초안:** 사진을 올리면 분류 · 물품명 · 색상 · 특징 · 설명문까지 채운 초안이 승인 대기열에 들어가요. 여러 건을 동시에 처리해요(기본 동시 5건, 대기 100건).
- **개인정보 자동 가리기:** EasyOCR(한국어 · 영어)로 글자를, OpenCV YuNet으로 얼굴을 찾아 가린 사본만 게시해요. 가리기에 실패하면 초안 생성을 멈춰요.
- **공개 범위 3단계:** 특징마다 공개 / 본인확인용 / 비공개를 나누고, 본인확인용 특징으로 「수령 시 물어볼 질문」을 코드가 만들어요. 이 질문은 공고에 올라가지 않아요.
- **담당자 검토:** 승인 · 수정 요청(설명만 다시 작성) · 폐기를 고를 수 있어요. 담당자가 분류를 직접 고르면 분류 호출을 건너뛰어요.
- **분실물 접수 · 매칭:** 웹 폼, 카카오톡, 텔레그램에서 대화로 분실 신고를 받고, 게시된 습득물 중 비슷한 후보를 찾아 보여 줘요.
- **시연용 로그인:** 습득물 등록만 로그인이 필요해요. 아무 아이디 · 비밀번호로 들어가며, 로그인하면 접수기관 · 연락처가 미리 채워져요. DB나 실제 인증은 쓰지 않아요.

**기술 스택:** Python 3.11+ · FastAPI · LangGraph · LangChain · MCP · PostgreSQL(Supabase) · EasyOCR · OpenCV · OpenAI(GPT-6 Sol · Luna)

## 3. 동작 흐름

```
원본 사진
   │
   ▼
분류 (Sol, 1회)            대분류 · 소분류를 한 번에 선택. 후보 밖 · 잘못된 조합은 저장하지 않고 실패 처리
   ▼
특징 추출 (Luna)           고정된 분류 + 원본 사진 → 물품명 · 색상 · 특징
   ▼
개인정보 가리기            게시용 사진 사본 + 공개 / 본인확인용 / 비공개 정리
   ▼
설명문 작성 (Luna)         공개 정보만 받아 표준 문장 작성 (사진 · 메모 · 식별정보는 넘기지 않음)
   ▼
담당자 승인                승인 · 수정 요청 · 폐기
   ▼
MCP 게시                   publish_notice → notices 테이블
```

정상 처리 때 모델 호출은 총 3번이에요(분류 1 · 특징 1 · 설명 1). 통신 재시도와 담당자 수정 요청은 따로 세요. 분류 기준과 설정은 [공고 등록 파이프라인 상세](docs/notice-pipeline.md)에 있어요.

### 코드 구조

| 폴더 | 책임 |
|---|---|
| `agents/` | LangGraph 에이전트: 분류(`joint_classification.py`, `joint_prompt.py`), 특징 · 설명문(`notice_pipeline.py`), 분실물 대화 접수(`lost_intake.py`) |
| `ocr/` | 글자 · 얼굴 찾기와 가리기, 모델 설치 · 점검(`ocr.setup`, `ocr.check`) |
| `mcp_server/` | MCP 서버: 공고 Resource `lost://notices/{id}`, Tool `publish_notice`, 지하철역 조회 `lookup_station` |
| `app/` | FastAPI 웹 서버, 작업 대기열, 카카오 · 텔레그램 봇, 검색 API |
| `static/` | 화면(HTML · CSS · JS) |
| `matching/` | 분실물–습득물 매칭 앱 ([운영 검색 문서](docs/matching-search.md)) |
| `collector/` | 경찰청 습득물 사진 수집기와 검수 데이터셋 ([수집기 안내](collector/README.md)) |
| `eval/` · `analysis/` | 분류 정확도 평가와 재분류 분석 |
| `tests/` | 모델 없이 도는 규칙 · 통합 테스트 |

## 4. 데이터는 어디에 쌓이나요

`.env`의 `DATABASE_URL` 하나로 웹 앱 · MCP · 카카오 · 텔레그램이 같은 PostgreSQL(Supabase)을 써요.

| 테이블 | 용도 |
|---|---|
| `jobs` | 습득물 등록 작업과 승인 대기 목록 (입력 · 사진 판독 · 초안 · 담당자 결정 이력) |
| `notices` | 게시된 공고. 본인확인용 특징(`verify`)은 공개 Resource에서 빠져요 |
| `checkpoints` 외 3개 | 그래프 중간 상태. 서버를 다시 켜도, 팀원이 등록한 건도 이어서 승인할 수 있어요 |
| `lost_reports` | 웹 폼과 두 봇이 확정한 분실물 접수 |
| `kakao_*` · `telegram_*` | 봇 대화 · 중복 방지 · 수신 위치 |

사진(`uploads/`)은 내 컴퓨터에만 저장하고 git에 올리지 않아요.

## 5. 설치와 실행

Python 3.11 이상이 필요해요.

```powershell
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
uv pip install --python .venv/Scripts/python.exe -r requirements-ocr.txt   # 사진 가리기
.venv\Scripts\python.exe -X utf8 -m ocr.setup    # 얼굴 모델 설치 (SHA256 검증)
.venv\Scripts\python.exe -X utf8 -m ocr.check    # 설치 확인 (다운로드 안 함)
```

프로젝트 루트(또는 상위 폴더)의 `.env`에 아래 값을 넣어요. `.env`는 git에 올리지 않아요.

| 이름 | 내용 |
|---|---|
| `OPENAI_API_KEY` | 분류 · 특징 · 설명문 · 대화 접수 |
| `DATABASE_URL` | Supabase **Session pooler** 주소 또는 로컬 Compose PostgreSQL (Direct 주소는 IPv6 전용이라 안 돼요) |
| `NOTICE_DESCRIPTION_MODEL` | 설명 모델 (기본 `gpt-6-luna`, 선택) |
| `MCP_LAB_MODEL` | 검색 · 대화 접수 모델 |

```powershell
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

브라우저에서 http://127.0.0.1:8000 을 열어요. MCP 서버(8801)는 웹 서버가 같이 켜고 꺼요. `.env`를 바꾸면 서버를 다시 켜야 반영돼요.

카카오 · 텔레그램 챗봇 실행은 7장에 있어요.

## 6. 화면

| 주소 | 화면 | 로그인 |
|---|---|---|
| `/` | 습득물 검색: 최근 등록된 습득물, 게시된 전체 습득물 | 필요 없음 |
| `/register.html` | 습득물 등록: 사진 등록, 작업 목록, 초안 검토 · 승인 | **필요** |
| `/login.html` | 시연용 로그인 (아무 아이디 · 비밀번호) | — |
| `/notice.html?id=F-0001` | 습득물 상세 보기 | 필요 없음 |
| `/lost_new.html` | 분실물 신고 | 필요 없음 |
| `/lost.html` | 분실물 확인: 텍스트로 습득물 매칭 | 필요 없음 |
| `/batch.html` | 여러 건 한 번에 등록 | — |
| `/eval.html` | 평가 결과 검토 · 직접 채점 | — |

| 습득물 검색 | 습득물 등록 |
|---|---|
| ![습득물 검색](docs/images/search.png) | ![습득물 등록](docs/images/register.png) |
| **담당자 검토 (여권 자동 가리기)** | **분실물 매칭 결과** |
| ![담당자 검토](docs/images/review.png) | ![매칭 결과](docs/images/matching.png) |

## 7. 분실물 접수 챗봇

분실자는 카카오톡이나 텔레그램에서 대화하듯 분실 신고를 하고, 접수가 끝나면 바로 습득물을 검색할 수 있어요. 두 봇은 같은 접수 로직(`app/intake_bot.py` → `agents/lost_intake.py`)과 같은 DB(`lost_reports`)를 써요.

```
메시지 → 시작/취소/확인 분기 → 정보 추출 → 기존 값과 병합 → 스키마 검사
                                                        ├─ 누락/오류 → 해당 항목 질문
                                                        ├─ 필수 입력 완료 → 마지막 특이사항 질문
                                                        ├─ 특이사항 확인 완료 → 요약 · 확인 버튼
                                                        └─ 유효한 확인 버튼 → 접수 확정
```

예: `어제 강남역에서 검은 지갑을 잃어버렸어요` → 마지막 특이사항 질문 → 특징 또는 **특이사항 없음** → 요약 → **접수하기** → 접수번호 → **습득물 검색**

- **필수 입력:** 물품명 · 분실 날짜(`YYYY-MM-DD`) · 장소 · 색상. 한 메시지에 여러 값이 있으면 한꺼번에 반영하고, 빠진 것만 다시 물어요. 날짜를 모르면 임의로 채우지 않아요.
- **특이사항:** 필수 정보가 다 모이면 마지막에 한 번 물어요(400자 이내, 없으면 `없음`). 사진 접수는 받지 않아요.
- **습득물 검색:** 접수 후 **습득물 검색** 버튼을 누르면 분실 날짜 이후 · 입력한 장소의 공고에서 후보를 찾아 5개씩 보여 줘요. 일부 검색이 실패하거나(`partial`) 대체 정렬을 쓰면(`fallback`) 그렇다고 알려 줘요.
- **역 · 노선 조회:** 장소에 지하철역이 있으면 MCP 서버(`lookup_station`)로 노선 후보를 붙여요. 조회가 안 돼도 접수는 계속돼요.
- **중복 · 재시작:** 대화 상태와 신고를 한 트랜잭션으로 저장해서, 서버를 다시 켜도 대화가 이어지고 같은 신고가 두 번 저장되지 않아요.

| 텔레그램 명령 | 기능 |
|---|---|
| `/start` | 접수 시작 또는 기존 접수 이어하기 |
| `/new` | 작성 중인 내용을 비우고 새 접수 |
| `/cancel` | 작성 중인 접수 취소 (확정된 신고는 지우지 않음) |
| `/status` | 마지막 접수 결과와 버튼 다시 보기 |
| `/help` | 사용 안내 |

```powershell
# 텔레그램: .env에 TELEGRAM_BOT_TOKEN 추가 (BotFather에서 /newbot으로 발급)
.venv\Scripts\python.exe -X utf8 -m app.telegram --check
.venv\Scripts\python.exe -X utf8 -m app.telegram

# 카카오: .env에 KAKAO_SKILL_SECRET (+ 선택 KAKAO_BOT_ID) 추가, 8001 포트
.venv\Scripts\python.exe -m uvicorn app.kakao:app --host 127.0.0.1 --port 8001
```

텔레그램은 공개 주소 없이 개인 채팅(DM)에서 동작하고, 같은 사용자의 메시지는 순서대로, 다른 사용자의 요청은 동시에 처리해요. 카카오는 관리자센터에서 스킬 URL과 헤더(`X-Skill-Key`), 콜백을 설정해야 해요. 자세한 설정 · 코드 읽는 순서 · 테스트는 [분실물 접수 문서](docs/intake-bots.md)에 있어요.

## 8. 테스트

모델과 MCP를 모의해서 API 키 없이 돌아요.

```powershell
.venv\Scripts\python.exe -X utf8 -m unittest tests.test_notice_pipeline -v   # 등록 파이프라인
.venv\Scripts\python.exe -X utf8 -m tests.test_rules                         # 규칙
.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p "test_*.py" # 전체
```

PostgreSQL이 필요한 테스트(카카오 · 텔레그램)는 `TEST_DATABASE_URL`을 설정하고, 임시 스키마를 만들었다가 끝나면 지워요. 실제 사진 정확도는 테스트가 아니라 9장 평가에서 따로 재요.

## 9. 평가

검수한 습득물 사진으로 분류 정확도를 쟀어요. 정답 사진 · 개별 예측은 저장소에 넣지 않았어요.

**현재 분류표(17대분류) 기준** — [결과](eval/schema17_categories_multi/RESULTS.txt)

| 모델 | 사진 | 대분류 ACC | 대분류 Macro F1 |
|---|---:|---:|---:|
| GPT-6 Luna | 330장 | 75.45% | 69.26% |

**모델 · 방식 비교 (이전 20대분류 · 62소분류 기준)** — [결과](eval/sol191/RESULTS.md)

| 모델 | 방식 | 대분류 ACC | 대·소분류 동시 ACC | 사진당 시간 |
|---|---|---:|---:|---:|
| GPT-6 Luna | 기본 | 77.49% | 64.40% | 3.21초 |
| GPT-6 Luna | 단계별 | 78.53% | 72.25% | 11.62초 |
| **GPT-6 Sol** | **기본** | **89.01%** | 78.53% | 3.23초 |
| GPT-6 Sol | 단계별 | 86.91% | **79.06%** | 11.23초 |

**이렇게 읽어요:** Sol은 사진 한 번 보고 바로 고르는 기본 방식이 단계별 방식과 정확도가 비슷하면서 3배 넘게 빨라서, 서비스 경로를 「Sol 1회 동시 분류」로 정했어요. 두 결과 모두 프롬프트를 고치면서 본 개발 데이터라, 처음 보는 사진에서의 성능으로 읽으면 안 돼요.

## 10. 한계

- **가리기는 완전하지 않아요.** 자동 검출이라 놓칠 수 있어서, 게시 전에 담당자가 사진과 문장을 꼭 확인해요.
- **로그인은 시연용이에요.** 브라우저에 아이디만 기억하고, 실제 인증 · 권한 검사는 없어요.
- **분류 정확도는 개발 데이터 기준이에요.** 미사용 테스트셋 평가는 아직이에요.
- **옛 분류로 저장된 공고는 자동으로 옮기지 않아요.** 새 분류로 검토 · 이전해야 정확 일치 검색에 걸려요.
- **분실자 사진 검색은 하지 않아요.** 매칭은 텍스트(물품명 · 날짜 · 장소 · 색상 · 특이사항)로만 해요.
- **웹 서버는 한 대만 띄우는 구성이에요.** 여러 서버가 같은 승인 작업을 나눠 처리하는 분산 대기열은 없어요.
- 실제 경찰 시스템과 연동하지 않아요.

## 11. 더 읽을 문서

| 문서 | 내용 |
|---|---|
| [docs/notice-pipeline.md](docs/notice-pipeline.md) | 공고 등록 파이프라인 상세 (모델 설정, 분류 프롬프트, 가리기 정책) |
| [docs/intake-bots.md](docs/intake-bots.md) | 분실물 접수: 웹 폼 API, 카카오톡, 텔레그램, 터미널 + MCP 역 조회 |
| [docs/matching-search.md](docs/matching-search.md) | 운영 검색(매칭) 설치 · API 계약 · 검증 |
| [collector/README.md](collector/README.md) | 경찰청 습득물 사진 수집과 검수 데이터셋 |
| [app/BATCH_REVIEW.md](app/BATCH_REVIEW.md) | 일괄 등록 검토 |
| [docs/classification-history.md](docs/classification-history.md) | 과거 분류 실험 이력 (현재 기본 경로 아님) |

# 운영 분실물 검색

루트 앱의 `POST /api/search`를 웹 `/lost.html`, 카카오·텔레그램 접수 후 검색, 기존 `matching/` 검색 화면이 사용합니다. 루트 앱과 기존 등록 서비스는 각자의 기존 시작 명령으로 실행합니다. `matching/` 검색 화면은 루트 앱으로 요청을 전달하며 등록 서비스의 저장소 설정은 그대로 사용합니다.

## 설치와 실행

Python 3.12와 팀 PostgreSQL 또는 Supabase 연결을 사용합니다. 테스트에는 별도의 로컬 PostgreSQL DB를 사용합니다. Windows PowerShell에서 저장소 루트 기준으로 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-search.txt
Copy-Item .env.example .env
ollama pull bge-m3
.\.venv\Scripts\hf.exe download Qwen/Qwen3-Reranker-0.6B --revision e61197ed45024b0ed8a2d74b80b4d909f1255473
# .env에 DATABASE_URL, OPENAI_API_KEY 및 다운로드 명령이 출력한 스냅샷 경로를 설정합니다.
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

설치 후 `hf`가 PATH에 있는 환경에서는 `hf download`를 사용할 수 있습니다. Linux/macOS에서는 가상환경 실행 경로를 `.venv/bin/`으로 바꿉니다. NVIDIA CUDA 12.6 환경에서는 위 요구사항 설치 전에 `python -m pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu126`을 실행합니다. OCR도 torchvision을 사용하므로 torch와 호환되는 버전을 함께 설치합니다.

| 설정 | 기본값 또는 용도 |
| --- | --- |
| `DATABASE_URL` | 루트 서비스와 등록 서비스가 공유하는 PostgreSQL 접속 정보 |
| `OPENAI_API_KEY`, `SEARCH_CLASSIFICATION_MODEL` | B4 구조화 분류. 실험 모델 `gpt-6-luna`. 미설정 모델은 `MCP_LAB_MODEL`을 따름 |
| `OLLAMA_URL`, `SEARCH_EMBEDDING_MODEL` | `http://127.0.0.1:11434`, `bge-m3`. Ollama 주소는 루프백만 허용 |
| `SEARCH_RERANKER_PATH` | 위 revision 이름으로 끝나는 로컬 스냅샷 디렉터리 |
| `SEARCH_RERANKER_DEVICE`, `SEARCH_RERANKER_BATCH_SIZE` | `auto`(CUDA 가능 시 사용), 32. CPU에서 FP32, CUDA에서 FP16 |
| `SEARCH_RRF_K`, `SEARCH_CANDIDATE_BUDGET` | 60, 50. 후보 예산 상한 50 |
| `MATCHING_API_URL` | 봇이 사용하는 루트 앱 주소. 기본 `http://127.0.0.1:8000` |
| `ROOT_SEARCH_API_URL` | 기존 `matching/` 검색 화면과 API가 요청을 전달할 루트 앱 주소. 기본 `http://127.0.0.1:8000` |

## 요청과 응답

`POST /api/search`는 폼의 `item_name`, `lost_date`(ISO 날짜), `place`, `color`(루트 `GET /api/categories`의 표준 값), 선택 `special_notes`(최대 400자)를 받습니다. 날짜와 장소에는 기존 루트 정책인 습득일 하한 및 장소 부분일치를 적용합니다. 웹 첫 화면과 봇 한 페이지에는 상위 5건을 표시합니다.

정상 응답의 `mode`는 `text`이고 `notices`에 순위대로 공개 요약을 반환합니다. `search_status`의 값은 `ok`, `partial`, `fallback`입니다. 차단 또는 입력 오류는 422와 안내 문구를 반환합니다. 공고의 기존 표시 필드는 ID, 물품명, 분류, 색상, 습득 날짜·장소, 보관기관, 공개 특징 및 게시 사진입니다.

## 검색 흐름과 DB

1. `app/search_privacy.py`가 입력에서 식별정보와 본인확인용 특이사항을 제외합니다. 필수 입력에서 민감정보가 발견되면 검색을 차단합니다. `agents/search_input.py`는 정제된 물품명과 허용 특이사항으로 B4를 호출하고 공용 `CATEGORIES`와 `SUB_HINTS`로 유효한 조합을 확인합니다.
2. `app/search.py`는 동일한 읽기 전용 DB 스냅샷에서 승인된 공고가 저장되는 `notices`를 조회합니다. 분류가 유효하면 단일 대분류 SQL 결과를 name-100으로 정렬합니다. 날짜·장소 조건 안에서 대분류에 관계없이 BGE-M3 물품명 코사인 검색과 물품명 키워드 검색을 수행합니다.
3. `app/search_retrieval.py`가 RRF로 경로를 통합하고 공고 ID 기준으로 중복을 제거합니다. 동점은 운영 DB의 공고 ID로 결정합니다.
4. `app/search_reranker.py`가 질의의 물품명·색상·허용 특이사항과 공고의 물품명·색상으로 최대 50건을 배치 재정렬합니다. 점수는 Qwen의 yes−no logit입니다. 모델을 프로세스 단위로 재사용합니다. 실패하면 같은 후보를 name-100(코사인 정규화 85%, 소분류·색상 각 7.5%)으로 정렬합니다. 코사인을 하나도 확보하지 못하면 기존 RRF 순서를 사용합니다.

공고 집합을 요청마다 읽으므로 추가·수정·삭제·공개 범위 변동은 다음 조회부터 반영됩니다. 팀 스키마에서 게시 여부는 승인 후 `notices`에 저장되는 것으로 표현됩니다. 검색에서 별도의 상태 컬럼이나 마이그레이션을 도입하지 않았습니다. `app/search_vectors.py`는 정제한 이름과 Ollama 모델 digest로 프로세스 내 최대 8,192개의 벡터를 재사용합니다. 이름이나 digest가 바뀌면 새 임베딩을 생성합니다. 검증 특징, 본문, 상세 점수는 검색 인덱스와 모델 입력에서 제외합니다. 로컬 벡터와 F1은 같은 호스트에서 처리합니다.

현재 등록 파이프라인과 동일한 17개 대분류·86개 소분류 및 공통 힌트를 사용합니다. 컴퓨터는 전자기기에, 현금과 유가증권은 현금·유가증권에 통합합니다. 아래 58개 질의 성능 수치는 PR #25의 기존 19개 대분류·87개 조합에서 측정한 결과이며 이번 통합 분류표의 재평가 결과는 아닙니다. 저장된 기존 라벨은 대분류·물품명 경로로 검색할 수 있습니다. 기존 `matching/` 등록용 분류표는 별도 서비스의 기존 설정입니다. 해당 UI의 검색 색상 목록은 루트 앱을 따릅니다. 등록용 SQLite만 사용하는 경우 검색에는 루트 PostgreSQL의 공고가 필요합니다.

## 검증과 기존 개발셋

```powershell
$env:TEST_DATABASE_URL = '<로컬 테스트 PostgreSQL DSN>'
$env:DATABASE_URL = $env:TEST_DATABASE_URL
$env:OPENAI_API_KEY = 'test-placeholder'
.\.venv\Scripts\python.exe -m unittest discover -s tests
Push-Location matching
..\.venv\Scripts\python.exe -m unittest discover -s tests
Pop-Location
```

임시 PostgreSQL에서 루트 회귀 테스트 74개, 별도 matching 서비스 회귀 테스트 4개를 통과했습니다. 브라우저에서 신규 질의의 실제 B4 호출, 로컬 Ollama·GPU Qwen 추론, 상위 5건 표시 및 7건 전체 표시, 개인정보 입력 차단을 확인했습니다. 루트 회귀 테스트에는 DB 쓰기 이후 검색 일관성, 교차 카테고리 검색, 개인정보 차단, F1 장애 시 두 종류의 fallback, 접수 및 검수 호환성 검증을 포함합니다. 기존 58개 고정 질의의 정제 입력과 동결된 B4·BGE-M3 결과를 활용한 로컬 재생에서 C6 후보 순서, name-100 순서, 실제 Qwen F1 순서와 정답 순위가 각각 58/58 일치했습니다. 이 재생은 신규 사용자 검색의 런타임 의존성이 아닙니다.

| 기존 개발·검증 결과 | C6 + F1 |
| --- | --- |
| 공고 / 질의 | 329건 / 58건 |
| Candidate Recall | 91.38% |
| Recall@1 / @5 / @10 | 32.76% / 65.52% / 79.31% |
| NDCG@5 / MRR | 0.4996 / 0.4745 |
| F1 재정렬 P95 | 493.5 ms |

같은 스냅샷의 B4 대비 Candidate Recall은 8.62%p 높았습니다. 같은 C6 후보의 F0 대비 NDCG@5는 0.4671에서 0.4996으로, MRR은 0.4299에서 0.4745로 상승했습니다. Recall@5는 65.52%였습니다. BGE-M3 기록 digest는 `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab`입니다. F1은 PyTorch 2.8.0+cu126, Transformers 4.57.6, FP16 CUDA, 배치 32, 최대 512 토큰 설정으로 평가했습니다. 수치는 기존 개발·검증셋 결과입니다.

첫 검색은 벡터 적재와 Qwen 로딩으로 더 오래 걸릴 수 있습니다. 전체 벡터·키워드 경로 비용은 날짜·장소에 해당하는 공고 수에 따라 증가합니다. 장소 데이터 표현이 다르면 부분 문자열 조건에서 제외될 수 있습니다. 운영 DB의 권한, 부하 및 지연은 배포 환경에서 별도 확인이 필요합니다.

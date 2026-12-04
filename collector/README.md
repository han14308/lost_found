# 사진이 있는 습득물 수집기

현재 기본 분류는 서비스와 같은 17개 대분류·86개 소분류, 색상은 develop의 48색입니다. `agents/categories.py`의 AST 상수에서 검수 옵션을 생성하며, 기존 DB의 라벨은 자동 변경하지 않습니다. 구 분류가 남은 레코드는 별도 검토 후 수정하세요.

[경찰청_습득물정보 조회 서비스](https://www.data.go.kr/data/15058696/openapi.do)에서 사진이 있는 습득물을 가져와 SQLite DB와 이미지 파일로 저장합니다. 기본 목표는 300건입니다. 이 폴더에서 독립적으로 실행하며 OpenAI 키는 필요하지 않습니다.

## 설치 및 수집

프로젝트 루트에서 PowerShell로 실행합니다.

```powershell
cd collector
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

`collector/.env`에 공공데이터포털 일반 인증키를 설정합니다. Decoding 키와 Encoding 키 모두 지원합니다. 이 파일에는 다음 설정만 있으면 됩니다.

```dotenv
DATA_GO_KR_SERVICE_KEY=발급받은_일반_인증키
```

설정을 마친 뒤 `collector` 폴더에서 실행합니다.

```powershell
.venv\Scripts\python.exe -m lostfound_collector --limit 300
```

`--limit 300`은 DB의 **목표 총건수**입니다. 같은 명령을 재실행하면 기존 항목을 건너뛰고 부족한 건수만 채웁니다. 기본 이미지·사진 없음·깨진 이미지는 제외하고, 실제 다운로드와 이미지 디코딩을 통과한 항목만 저장합니다. API 인증·한도 오류나 목표 미달은 실패로 표시하며 이미 저장한 데이터는 유지합니다.

기간과 최대 조회 페이지를 지정할 수도 있습니다.

```powershell
.venv\Scripts\python.exe -m lostfound_collector --limit 300 --start-date 2026-01-01 --end-date 2026-11-26 --max-pages 200
```

## 저장 결과

- DB: `collector/data/lost_found.sqlite3`
- 사진: `collector/data/images/`
- 설정: `collector/.env`

기본 저장 경로는 수집기 폴더 기준으로 고정되어 실행 위치에 따라 달라지지 않습니다. DB와 사진 폴더를 함께 보관하세요. 인증키와 수집 결과는 Git에서 제외됩니다.

`found_items` 테이블에는 원본 관리번호·습득순번, 물품명·분류·색상, 습득일·장소, 보관기관·연락처, 설명, 이미지 원본 URL·로컬 경로·SHA-256·해상도, 원본 응답, 수집 시각을 저장합니다. `(source, atc_id, fd_sn)`으로 중복을 방지하며, 갱신해도 DB의 항목 ID는 유지합니다. 보관장소와 습득장소는 각각 원본 필드로 저장합니다.

## ZIP 사진 추가와 중복 제거

`collector` 폴더에서 다음 명령으로 사진 ZIP을 병합합니다.

```powershell
.venv\Scripts\python.exe -m lostfound_collector.merge_archive "C:\경로\사진.zip"
.venv\Scripts\python.exe -m lostfound_collector.export_dataset
```

원본 이미지 파일 또는 디코딩한 픽셀이 동일한 사진은 한 장으로 합칩니다. 크기·압축이 다른 유사 사진은 자동 삭제하지 않으며, 확인한 경우에만 `--reviewed-duplicates`의 검토 목록으로 지정합니다.
기존 DB와 제거되는 기존 이미지 파일은 `data/backups/`에 보존합니다. 병합 이력은 `data/imports/`에 저장합니다.
사진의 원본 출처는 `dataset_sources` 테이블과 `data/dataset.jsonl`의 `sources`에 모두 남깁니다.
같은 사진에 서로 다른 원본 색상·분류가 붙어 있어도 출처 정보를 버리거나 정답으로 단정하지 않습니다.

ZIP에 라벨·습득정보가 없는 사진은 `사용자 제공 사진 / 미분류`로 표시합니다. 파일명으로 분류·색상·습득장소를 추정하지 않습니다.

## 사진 판독 스키마와 내보내기

사진 판독은 팀이 확정한 공통 8필드(v4.0)를 사용합니다. 대분류·소분류는 저장소 `agents/categories.py`의 `CATEGORIES`, 대표 색상은 `COLORS`, 개인정보 유무는 `있음`/`없음` 중에서 고릅니다. 나머지 4개 필드는 자유 문자열입니다.

```json
{
  "category": "가방",
  "sub_category": "기타가방",
  "item_name": "백팩",
  "brand": "확인 불가",
  "material_shape": "백팩 형태",
  "color": "블랙(검정)색",
  "distinctive_features": "앞면에 별 모양 스티커",
  "has_personal_info": "없음"
}
```

위는 형식 설명용 예시입니다. 사진에서 확인한 내용만 적으며 없는 특징은 `없음`, 판단할 수 없는 특징은 `확인 불가`로 구분합니다. 모델명·부착물·흠집 등은 특이사항에 모읍니다. 실제 개인정보는 기록하지 않습니다.

[팀 공유용 규격](schema/TEAM_SCHEMA.md), [엄격한 출력 스키마](schema/visual_annotation.schema.json), [초안 스키마](schema/draft_annotation.schema.json), [전체 데이터셋 레코드 스키마](schema/dataset_record.schema.json)를 제공합니다.

- `data/dataset.jsonl`: 전체 사진·출처·현재 라벨·검수 정보를 포함합니다.
- `data/training_items.jsonl`: 분류·색상 등 8필드 규격을 충족하는 항목입니다. 각 줄의 `item`이 8필드 객체입니다. 규격 통과가 사람의 검수 완료를 뜻하지는 않습니다.
- `data/training_items_pending.jsonl`: 분류나 색상이 미확정인 초안과 사유입니다.
- `data/dataset_manifest.json`: 건수·스키마 버전·파일 위치입니다.

미확정 분류·소분류·색상은 초안에서만 `null`을 허용합니다. 특히 목록에 없는 투명을 흰색으로 바꾸지 않습니다. 원본 사진 413장과 출처 420건은 유지하며, 이전 판독은 백업과 `annotation_history`에 남습니다. 사진 품질 등 이전 보조 정보는 `review_metadata`에 보관합니다.

재판독은 Codex가 실제 사진을 다시 확인한 결과로 작성합니다. 기존 API 정보나 이전 판독값을 자동 복사하거나 모델 API를 호출하지 않습니다. 새 판독 파일은 `data/codex_review_v4/labels-part*.json`입니다.

```powershell
.venv\Scripts\python.exe -m lostfound_collector.common_contract
.venv\Scripts\python.exe -m lostfound_collector.import_visual_labels data/codex_review_v4/labels-part1.json data/codex_review_v4/labels-part2.json data/codex_review_v4/labels-part3.json
```

위 판독 적용 명령은 기본적으로 점검만 합니다. `--apply`를 붙이면 전체 ID·원본 사진 해시를 확인하고 DB를 백업한 뒤 한 트랜잭션으로 적용합니다. 이미 새 형식으로 수정된 값을 다른 값으로 덮어쓰지 않습니다.

웹에서 검수한 최신 결과를 내보내려면 다음 명령을 실행합니다.

```powershell
.venv\Scripts\python.exe -m lostfound_collector.export_dataset
```

## 웹 화면으로 보기

`start-web.cmd`를 실행하고 [습득물 아카이브](http://127.0.0.1:8001)를 열면 저장된 사진과 DB 내용이 표시됩니다.
물품명·보관장소·관리번호로 검색하고 분류와 검수 상태별로 모아 볼 수 있습니다. 카드를 선택하면 원본 사진 옆에서 사진 판독 내용을 확인하고 수정할 수 있습니다. 원본 출처 정보는 별도로 펼쳐 볼 수 있습니다.
목록은 작은 미리보기 이미지를 사용하며 원본 사진은 그대로 보관합니다.

1. `미작성`, `초안`, `검수 완료` 필터로 확인할 사진을 고릅니다.
2. 사진을 보고 물품명·대소분류·브랜드·재질/형태·대표 색상·특이사항·개인정보 유무를 수정합니다.
3. 작업 중이면 **초안 저장**, 확인을 마쳤다면 **검수 완료**를 누릅니다. **다음 물품**으로 현재 페이지의 다음 사진을 검수할 수 있습니다.

미작성 자료는 원본 API 정보를 라벨에 자동으로 채우지 않습니다. 저장하지 않은 내용을 두고 닫거나 다음 사진으로 이동하면 확인 창이 표시됩니다. 다른 작업에서 먼저 수정한 자료는 덮어쓰지 않으며 최신 내용을 다시 불러올 수 있습니다. 실제 이름·전화번호·카드번호는 적지 말고 개인정보 포함 여부만 표시하세요.

검수 내용은 `item_annotations`, 변경 이력은 `annotation_history`에 저장됩니다. 원본 사진과 `found_items`의 출처 정보는 유지합니다.

`collector` 폴더에서 조회 서버를 실행합니다.

```powershell
.venv\Scripts\python.exe -m uvicorn lostfound_collector.catalog:app --host 127.0.0.1 --port 8001
```

서버가 실행 중일 때 [웹 화면](http://127.0.0.1:8001)을 사용할 수 있습니다. 종료는 실행 창에서 `Ctrl+C`를 누릅니다.
웹 조회와 검수는 외부 API나 OpenAI에 연결하지 않고 로컬 DB를 사용합니다. 검수 저장은 로컬 브라우저에서만 허용됩니다. `data/thumbnails/`는 웹 목록용으로 자동 생성되는 캐시입니다.

[API 문서](http://127.0.0.1:8001/docs)도 제공합니다.

| 요청 | 용도 |
| --- | --- |
| `GET /api/found-items?limit=20&offset=0` | 목록 및 전체 건수, 페이지당 최대 100건 |
| `GET /api/found-items?q=지갑&category=지갑&sort=newest` | 검색·분류 필터·정렬 (`newest`, `oldest`, `name`) |
| `GET /api/found-items?annotation_status=draft` | 검수 상태 필터 (`pending`, `draft`, `reviewed`) |
| `GET /api/found-items/stats` | 전체 건수·분류별 건수·최근 수집 시각 |
| `GET /api/found-items/{id}` | 항목 상세 |
| `GET /api/found-items/{id}/image` | 저장된 사진 |
| `GET /api/found-items/{id}/thumbnail` | 목록용 미리보기 이미지 |
| `GET /api/annotation-options` | 대·소분류, 대표 색상과 개인정보 유무의 선택값 |
| `GET /api/annotation-stats` | 미작성·초안·검수 완료 건수 |
| `GET /api/found-items/{id}/annotation` | 현재 라벨·검수 상태·수정 번호 |
| `PUT /api/found-items/{id}/annotation` | 라벨과 상태 저장. `expected_revision`이 현재 수정 번호와 다르면 409 |

## 테스트

외부 API와 모델을 호출하지 않습니다. `collector` 폴더에서 실행합니다.
테스트 의존성은 `.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`로 설치합니다.

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

수집·중복 방지·조회 API·사진 경로 접근, 검수 값과 분류 조합, 동시 수정 충돌, 수정 이력, 최신 검수 결과 내보내기를 검증합니다.

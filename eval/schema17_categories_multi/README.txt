17개 대분류 이름 + MULTI_RULE만 사용하는 사진 직접 분류 실험

모델: gpt-6-luna / reasoning_effort=low / temperature 생략
출력: category + reason / 검토기·소분류 호출 없음
평가용 스키마: 대분류 17개, 소분류 86개. 앱 운영 스키마와 별도의 실험입니다.
컴퓨터 대분류를 전자기기로 통합하되 노트북, 데스크톱·모니터 소분류 유지.
현금·유가증권 대분류 통합.

프로젝트 루트에서:
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run.py prepare
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run.py run --workers 6

입력: data/photos/new_test_reviewed/images/ 및 annotations.json, taxonomy.json
입력 라벨은 330장이고 각 항목에 image_name/category/sub_category/image_sha256이 필요합니다.
동봉 taxonomy.json을 입력 폴더에 사용하세요. 실제 사진과 개인별 라벨은 저장소에 포함하지 않습니다.
API 키는 프로젝트 루트 .env에서 읽습니다. 사진을 API로 전송하므로 사용 권한이 있는 데이터만 실행하세요.
출력: runs/reviewed330_schema17_categories_multi_low/ (Git 제외)

engine_snapshot.py와 metrics_source_snapshot.py는 이전 실험의 고정 실행·채점 코드입니다.
run.py가 데이터·프롬프트·단일 대분류 실행·채점 함수를 지정하며 과거 비교군을 추가 호출하지 않습니다.
prepare는 로컬 검증만 수행하고 API를 호출하지 않습니다.

SUB_HINTS 추가 후보 (아직 평가하지 않음):
subhint_prompt.py / prompt_with_subhints.txt
현재 17개 대분류와 86개 소분류 이름에 맞춰 사용자 힌트를 재배치했습니다.
이 파일도 대분류만 선택하는 입력 프롬프트이며, 기본 run.py에는 아직 적용하지 않았습니다.
키보드→데스크톱·모니터 및 무전기→휴대폰은 사용자가 제공한 힌트의 범위를 유지합니다.

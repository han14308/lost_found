17개 대분류 이름 + MULTI_RULE + SUB_HINTS를 사용하는 사진 직접 분류 실험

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
출력: runs/reviewed330_schema17_subhints_low/ (Git 제외)
기존 categories_multi 결과와 별도 폴더를 사용하며 이전 예측을 재사용하지 않습니다.

engine_snapshot.py와 metrics_source_snapshot.py는 이전 실험의 고정 실행·채점 코드입니다.
run.py가 데이터·프롬프트·단일 대분류 실행·채점 함수를 지정하며 과거 비교군을 추가 호출하지 않습니다.
prepare는 로컬 검증만 수행하고 API를 호출하지 않습니다.

실행에 연결된 SUB_HINTS 프롬프트 (모델 성능은 아직 평가하지 않음):
subhint_prompt.py / prompt_with_subhints.txt
현재 17개 대분류와 86개 소분류 이름에 맞춰 사용자 힌트를 재배치했습니다.
run.py는 이 프롬프트로 대분류만 선택합니다. 사진 외의 공고 설명문은 입력하지 않습니다.
prepare는 330장 이미지·라벨과 프롬프트를 검증하고 실행 스냅샷을 저장합니다.
재개할 때 프롬프트 및 의존 파일 변경 여부를 검사해 다른 설정의 예측이 섞이지 않게 합니다.
키보드→데스크톱·모니터 및 무전기→휴대폰은 사용자가 제공한 힌트의 범위를 유지합니다.
prompt.txt와 RESULTS.txt는 기존 카테고리 + MULTI_RULE 기준선 기록입니다.

Sol 동일 조건 평가:
$env:MCP_LAB_MODEL = 'gpt-6-sol'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_sol.py run --workers 6
출력: runs/reviewed330_schema17_subhints_sol_low/
run_sol.py와 sol_engine_snapshot.py는 Luna 실행 코드에서 모델명과 출력 경로만 바꾼 실행본입니다.
330장·라벨·프롬프트·출력 스키마·reasoning_effort=low·temperature 생략 조건은 같습니다.

Sol 대·소 동시 분류 / 카테고리만 입력:
$env:MCP_LAB_MODEL = 'gpt-6-sol'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_joint_sol.py run --workers 6
출력: runs/reviewed330_schema17_joint_categories_only_sol_low/
프롬프트는 taxonomy.json 전체 dictionary뿐입니다. MULTI_RULE·SUB_HINTS는 포함하지 않습니다.
사진당 한 번 호출하여 category, sub_category, reason을 반환합니다. low, temperature 생략.
소분류는 (대분류, 소분류) 쌍으로 평가합니다. 전체 86개 기준 MF1과 정답에 등장한 분류 기준 MF1을 함께 기록합니다.
잘못된 대·소 조합은 수정·재호출 없이 기록하고 대·소 동시 정답 평가에서 오답으로 처리합니다.

Luna 카테고리+MULTI_RULE 대→소 평가:
$env:MCP_LAB_MODEL = 'gpt-6-luna'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_hierarchical_luna.py run --workers 6
출력: runs/reviewed330_schema17_hierarchical_categories_multi_luna_low/
기존 output/reviewed330_schema17_categories_multi_low_20261203의 대분류 예측 330건을 고정 재사용합니다.
소분류 호출에는 예측된 대분류의 소분류 dictionary + MULTI_RULE + 사진만 입력합니다.
정답 대분류나 기존 근거 문장은 입력하지 않습니다. 단일 후보도 동일하게 호출합니다.
전체 대·소 일치 성능과 대분류를 맞힌 249장 내 소분류 성능을 구분해서 기록합니다.

기존 Luna·Sol SUB_HINTS 대분류 예측을 재사용한 소분류 평가:
$env:MCP_LAB_MODEL = 'gpt-6-luna'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_hierarchical_subhints.py run --model gpt-6-luna --workers 3
$env:MCP_LAB_MODEL = 'gpt-6-sol'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_hierarchical_subhints.py run --model gpt-6-sol --workers 3
출력: runs/reviewed330_schema17_hierarchical_subhints_{luna,sol}_low/
각 모델의 기존 SUB_HINTS 대분류 결과 330건을 고정 재사용합니다. 대분류 API 재호출은 없습니다.
기존 사진·정답 라벨·분류표·MULTI_RULE·SUB_HINTS 문구를 사용합니다.
소분류 프롬프트는 예측 대분류의 소분류 dictionary + MULTI_RULE + 해당 대분류의 SUB_HINTS 항목입니다.
힌트가 원래 없는 대분류는 새 설명을 추가하지 않습니다. 정답 대분류와 과거 근거 문장은 모델에 입력하지 않습니다.

Luna·Sol 카테고리만 사용하는 대→소 평가 (두 단계 모두 신규 호출):
$env:MCP_LAB_MODEL = 'gpt-6-luna'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_hierarchical_categories_only.py run --model gpt-6-luna --workers 3
$env:MCP_LAB_MODEL = 'gpt-6-sol'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_hierarchical_categories_only.py run --model gpt-6-sol --workers 3
출력: runs/reviewed330_schema17_hierarchical_categories_only_{luna,sol}_low/
대분류 프롬프트: {"category": [대분류 17개 이름]}만 입력.
소분류 프롬프트: {예측 대분류: [해당 소분류 이름]}만 입력.
각 단계에 같은 사진을 직접 입력합니다. MULTI_RULE·SUB_HINTS·설명문·이전 단계 근거 문장은 넣지 않습니다.
기존 다른 실험의 예측은 재사용하지 않습니다. 중단 재개 시에만 같은 실행 폴더의 완료된 단계를 재사용합니다.
모델당 330장 × 2단계 = 660회 호출, 단일 소분류 후보도 호출합니다.

Luna·Sol 카테고리+MULTI_RULE+SUB_HINTS 대·소 동시 평가:
$env:MCP_LAB_MODEL = 'gpt-6-luna'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_joint_subhints.py run --model gpt-6-luna --workers 3
$env:MCP_LAB_MODEL = 'gpt-6-sol'
.venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/run_joint_subhints.py run --model gpt-6-sol --workers 3
출력: runs/reviewed330_schema17_joint_subhints_{luna,sol}_low/
전체 17개 대분류→86개 소분류 dictionary + 기존 MULTI_RULE 원문 + 기존 SUB_HINTS 전체 13개 항목을 한 번에 입력합니다.
동일 사진당 한 번 호출하여 category, sub_category, reason을 반환합니다. low, temperature 미지정.
동시 카테고리만 조건과 같은 실행 엔진·응답 스키마를 사용합니다.
모든 평가 완료 후 .venv\Scripts\python.exe -X utf8 eval/schema17_categories_multi/compare_schema17.py 로 9개 조건을 검산하고 비교표를 갱신합니다.

신규 API 후보 245장: GPT-6 Sol/Luna 성능 및 실측 토큰 비교

두 모델 × 기본/제안 방식, 총 4개 조합을 동일 사진으로 새로 실행합니다.
기본/제안 프롬프트와 분류 로직은 ../sol191/protocol에 고정한 버전을 사용합니다.
사진 외 원본 API 이름·색상·특이사항, 후보 라벨은 모델에게 제공하지 않습니다.
API 물품명으로 선정한 후보 라벨이며 아직 사람이 사진을 검수하지 않았습니다.
따라서 결과는 후보 라벨에 대한 예비 일치율이며 확정 성능이 아닙니다.

리포지터리 루트에서 실행:
  .venv/Scripts/python.exe eval/fresh245/test_usage.py
  .venv/Scripts/python.exe eval/fresh245/run.py run --model gpt-6-sol --data ../output/training_api_fresh_max5_20261202 --out ../output/fresh245_gpt6sol_20261202 --workers 4
  .venv/Scripts/python.exe eval/fresh245/run.py run --model gpt-6-luna --data ../output/training_api_fresh_max5_20261202 --out ../output/fresh245_gpt6luna_20261202 --workers 4
  .venv/Scripts/python.exe eval/fresh245/compare.py

각 조합의 결과 및 usage_calls/ 아래 호출별 API usage를 즉시 저장합니다.
사진 판독, 대분류, 소분류, 필요 시 1회 수정의 모든 LLM 호출을 기록합니다.
캐시 토큰은 입력 토큰의 부분집합, 추론 토큰은 출력 토큰의 부분집합입니다.
완료된 호출인데 usage가 누락되면 complete=false이며 smoke 단계는 중단합니다.
응답 없이 실패한 네트워크 호출 및 SDK 내부 재시도의 미반환 토큰은 측정할 수 없습니다.
기존 .env는 수정하지 않으며 --model로 평가 모델을 명시합니다.
재실행 시 완료된 사진 결과는 그대로 두고 없는 결과부터 이어갑니다.
원시 오류 결과는 삭제하거나 성공으로 바꾸지 않습니다.
최신 성능 집계(compare.py)는 사용자 요청에 따라 실행 실패를 ACC 분모와 MF1에서 제외합니다.
각 조합의 성공 집합 지표와 네 조합이 모두 성공한 공통 사진 지표를 함께 제공합니다.
MF1은 각 평가 부분집합의 정답 클래스만 평균하며, 토큰은 실패·재시도를 포함한 확인된 전체 사용량을 유지합니다.
고정된 최초 러너의 원시 comparison.json 대신 최종 fresh245_comparison_20261202 보고서를 사용하세요.
실행 중 프롬프트나 러너를 바꾸면 새 출력 폴더가 필요합니다.

원본 모델 결과는 각 모델 출력 폴더, 최종 비교는 ../output/fresh245_comparison_20261202에 있습니다.

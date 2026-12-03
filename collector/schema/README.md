# 공통 사진 판독 규격 v4.0

팀 공유용 설명과 입력 규칙은 [TEAM_SCHEMA.md](TEAM_SCHEMA.md)를 참고하세요.

최상위 필드는 category, sub_category, item_name, brand, material_shape, color, distinctive_features, has_personal_info의 8개입니다. size와 features 객체는 사용하지 않습니다.

분류·색상은 agents/categories.py의 CATEGORIES/COLORS에서 가져옵니다. 그 외 필드와 규칙은 사용자가 확정한 공통 출력 계약입니다. 저장소 registration().item의 5필드 형식과 동일하다고 가정하지 않습니다.

- visual_annotation.schema.json: 최종 허용값 검증
- draft_annotation.schema.json: 미확정 분류·소분류·색상에만 null을 허용하는 작업 중 초안
- dataset_record.schema.json: 사진·출처·라벨·이력을 연결하는 데이터셋 레코드
- label_options.json: 선택값과 8개 필드 목록
- categories.csv: 대분류별 허용 소분류

재생성은 collector 폴더에서 `.venv\Scripts\python.exe -m lostfound_collector.common_contract`를 실행합니다. 기존 v3 옵션과 스키마는 data/backups/schema-v3.0/에 보관됩니다.

검수 완료 저장에는 엄격한 스키마를 적용합니다. 초안도 개인정보 유무는 있음/없음 중 하나여야 합니다. 자유 입력 4개 필드는 비워 두는 대신 없음/확인 불가로 구분합니다.

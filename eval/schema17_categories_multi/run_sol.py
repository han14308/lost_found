"""17-major photo-only evaluation: category names, MULTI_RULE and SUB_HINTS."""
import argparse
from collections import Counter
import hashlib
import html
import importlib.util
import json
from pathlib import Path
import runpy
import shutil

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data/photos/new_test_reviewed'
BASE = Path(__file__).resolve().parent
OUT = ROOT / 'runs/reviewed330_schema17_subhints_sol_low'
PROMPT_SOURCE = BASE / 'subhint_prompt.py'
PROMPT_DEPENDENCY = BASE / 'major_schema17_categories_multi.py'
VARIANT = 'categories_multi_subhints'


def read(p):
    return json.loads(p.read_text(encoding='utf-8'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write(p, value):
    tmp = p.with_suffix(p.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(p)


def merge_major(category):
    if category == '컴퓨터':
        return '전자기기'
    if category in {'현금', '유가증권'}:
        return '현금·유가증권'
    return category


def prepare():
    a = read(DATA / 'annotations.json')
    taxonomy = read(DATA / 'taxonomy.json')
    prompt_module = runpy.run_path(str(PROMPT_SOURCE))
    assert len(a) == 330 and len(taxonomy) == 17 and sum(map(len, taxonomy.values())) == 86
    assert prompt_module['CATEGORIES']['category'] == list(taxonomy)
    assert set(prompt_module['SUB_HINTS']) <= set(taxonomy)
    assert prompt_module['MAJOR_PROMPT'] == (
        json.dumps({'category': list(taxonomy)}, ensure_ascii=False, indent=2)
        + '\n\n' + prompt_module['MULTI_RULE']
        + '\n\n' + json.dumps({'SUB_HINTS': prompt_module['SUB_HINTS']}, ensure_ascii=False, indent=2)
    )
    assert len({r['image_name'] for r in a}) == 330
    assert {r['image_name'] for r in a} == {p.name for p in (DATA / 'images').iterdir() if p.is_file()}
    for r in a:
        assert Path(r['image_name']).name == r['image_name']
        assert r['sub_category'] in taxonomy[r['category']]
        assert r['image_sha256'] == sha(DATA / 'images' / r['image_name'])
    if (OUT / 'manifest.json').exists():
        m = read(OUT / 'manifest.json')
        for name, digest in m['hashes'].items():
            assert sha(OUT / name) == digest, name
        assert sha(Path(__file__)) == m['hashes']['evaluator_snapshot.py']
        assert sha(PROMPT_SOURCE) == m['hashes']['prompt_source_snapshot.py']
        assert sha(PROMPT_DEPENDENCY) == m['hashes'][PROMPT_DEPENDENCY.name]
        assert read(OUT / 'prompts.json') == {VARIANT: prompt_module['MAJOR_PROMPT']}
        assert a == read(OUT / 'annotations.json') and taxonomy == read(OUT / 'taxonomy.json')
        return
    (OUT / VARIANT / 'predictions').mkdir(parents=True)
    for n in ['annotations.json', 'taxonomy.json']:
        shutil.copy2(DATA / n, OUT / n)
    shutil.copy2(BASE / 'sol_engine_snapshot.py', OUT / 'engine_snapshot.py')
    shutil.copy2(BASE / 'metrics_source_snapshot.py', OUT / 'metrics_source_snapshot.py')
    shutil.copy2(PROMPT_SOURCE, OUT / 'prompt_source_snapshot.py')
    shutil.copy2(PROMPT_DEPENDENCY, OUT / PROMPT_DEPENDENCY.name)
    shutil.copy2(__file__, OUT / 'evaluator_snapshot.py')
    write(OUT / 'prompts.json', {VARIANT: prompt_module['MAJOR_PROMPT']})
    (OUT / '대분류_프롬프트.txt').write_text(prompt_module['MAJOR_PROMPT'] + '\n', encoding='utf-8')
    names = ['annotations.json', 'taxonomy.json', 'engine_snapshot.py', 'metrics_source_snapshot.py',
             'prompt_source_snapshot.py', PROMPT_DEPENDENCY.name, 'evaluator_snapshot.py', 'prompts.json', '대분류_프롬프트.txt']
    write(OUT / 'manifest.json', {'items': 330, 'majors': 17, 'minors_in_taxonomy': 86,
          'model': 'gpt-6-sol', 'reasoning_effort': 'low', 'temperature': None,
          'scope': 'major only', 'minor_evaluated': False, 'reviewer': False, 'separate_captioner': False,
          'variant': VARIANT,
          'prompt_components': ['17 major names in a dictionary', 'exact user MULTI_RULE', 'SUB_HINTS'],
          'sub_hints': True, 'hinted_majors': len(prompt_module['SUB_HINTS']),
          'output_schema': 'TestMajor(category enum, reason string), same as low baseline',
          'evaluation_role': 'Development data previously used to inspect errors; not a held-out test.',
          'hashes': {n: sha(OUT / n) for n in names}})
    print(json.dumps({'prepared': 330, 'majors': 17}, ensure_ascii=False), flush=True)


def score(engine):
    taxonomy = read(OUT / 'taxonomy.json')
    rows = []
    for g in read(OUT / 'annotations.json'):
        path = OUT / VARIANT / 'predictions' / (g['image_name'] + '.json')
        if path.exists():
            rows.append({**read(path), 'gold': g['category']})
    assert rows
    def metric(data):
        result = engine.metric_function()(data, taxonomy)
        result['macro_f1_fixed_17'] = result.pop('macro_f1_fixed_19')
        return result
    current = metric(rows)
    summary = {'variant': VARIANT, 'expected': 330, 'completed': len(rows), 'complete': len(rows) == 330, 'major': current,
               'errors': sum(r['error_type'] is not None for r in rows), 'nulls': sum(r['category'] is None for r in rows),
               'model': 'gpt-6-sol', 'reasoning_effort': 'low', 'temperature': None,
               'reviewer': False, 'minor_evaluated': False,
               'reasoning_tokens_reported': sum(((r.get('usage') or {}).get('output_token_details') or {}).get('reasoning', 0) for r in rows),
               'evaluation_role': 'Development evaluation, one run.'}
    write(OUT / 'results.json', rows)
    write(OUT / 'summary.json', summary)
    write(OUT / 'misclassifications.json', [r for r in rows if r['category'] != r['gold']])
    counts = Counter((r['gold'], r['category']) for r in rows)
    write(OUT / 'confusion_matrix.json', {'labels': list(taxonomy), 'rows': 'gold', 'columns': 'prediction',
          'counts': [[counts[a, b] for b in taxonomy] for a in taxonomy]})
    lines = ['17개 대분류 · 카테고리 목록 + 사용자 MULTI_RULE + SUB_HINTS · 검토기 없음',
             'gpt-6-sol / reasoning_effort=low / temperature 생략 / 사진 직접 입력 / 소분류 호출 없음',
             f"신규 실행: {current['correct']}/{current['n']} · ACC {current['accuracy']:.2%} · MF1 {current['macro_f1_gold_supported']:.2%}",
             f"호출·파싱 오류 {summary['errors']}건 / null {summary['nulls']}건",
             '오답 분석에 사용한 데이터에서의 개발 평가입니다. 미사용 최종 검증셋 성능이 아닙니다.',
             f"API가 보고한 reasoning 토큰: {summary['reasoning_tokens_reported']}. low 요청과 내부 추론량 증가는 별개로 확인해야 합니다."]
    (OUT / '결과요약.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    e = html.escape
    category_table = ''.join(f'<tr><td>{e(r["category"])}</td><td>{r["support"]}</td><td>{r["correct"]}</td><td>{r["f1"]:.2%}</td></tr>' for r in current['per_category'])
    wrong_table = ''.join(f'<tr><td>{e(r["image_name"])}</td><td>{e(r["gold"])}</td><td>{e(r["category"] or "오류")}</td><td>{e(r["reason"] or "")}</td></tr>' for r in rows if r['category'] != r['gold'])
    page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>17분류 SUB_HINTS 평가</title><style>body{font:16px/1.6 system-ui;max-width:1200px;margin:24px auto;padding:16px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:8px}pre{white-space:pre-wrap}</style><h1>17분류 카테고리 + MULTI_RULE + SUB_HINTS</h1><pre>' + e('\n'.join(lines)) + '</pre><h2>대분류별 결과</h2><table><tr><th>대분류</th><th>사진</th><th>정답</th><th>F1</th></tr>' + category_table + '</table><h2>오분류</h2><table><tr><th>사진</th><th>정답</th><th>예측</th><th>근거</th></tr>' + wrong_table + '</table></html>'
    (OUT / '결과리포트.html').write_text(page, encoding='utf-8')
    print(json.dumps({'completed': len(rows), 'correct': current['correct'], 'accuracy': current['accuracy'], 'mf1': current['macro_f1_gold_supported'], 'errors': summary['errors'], 'nulls': summary['nulls']}, ensure_ascii=False), flush=True)


def load_engine():
    spec = importlib.util.spec_from_file_location('schema17_frozen_engine', OUT / 'engine_snapshot.py')
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    # The frozen engine resolves .env as ROOT / 'lost_found/.env'.
    engine.ROOT = ROOT.parent
    engine.OUT, engine.DATA, engine.VARIANTS = OUT, DATA, (VARIANT,)
    engine.prepare = prepare
    engine.score = lambda: score(engine)
    return engine


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'run', 'score'])
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()
    prepare()
    if args.action == 'run':
        load_engine().run(args.workers)
    elif args.action == 'score':
        score(load_engine())

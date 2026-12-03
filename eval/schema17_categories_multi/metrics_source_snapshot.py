"""Fresh major-only evaluation of new_test_reviewed; fixed v2 prompt."""
import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import html
import json
import mimetypes
import os
from pathlib import Path
import shutil
import time
from typing import Literal
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'lost_found/data/photos/new_test_reviewed'
PREVIOUS = ROOT / 'output/reviewed275_major_v2_20261203'
OUT = ROOT / 'output/reviewed330_major_v2_20261203'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def prepare():
    annotations = read(DATA / 'annotations.json')
    taxonomy = read(PREVIOUS / 'taxonomy.json')
    assert len(annotations) == 330
    names = [r['image_name'] for r in annotations]
    assert len(set(names)) == len(names)
    assert set(names) == {p.name for p in (DATA / 'images').iterdir() if p.is_file()}
    for row in annotations:
        assert Path(row['image_name']).name == row['image_name']
        assert row['category'] in taxonomy
        assert row['sub_category'] in taxonomy[row['category']]
        assert row['label_status'] == 'human_confirmed' and row['review_status'] == 'confirmed'
        assert sha(DATA / 'images' / row['image_name']) == row['image_sha256'], row['image_name']
    if (OUT / 'manifest.json').exists():
        manifest = read(OUT / 'manifest.json')
        assert sha(DATA / 'annotations.json') == manifest['source_annotations_sha256']
        for name, digest in manifest['hashes'].items():
            assert sha(OUT / name) == digest, name
        assert sha(Path(__file__)) == manifest['hashes']['evaluator_snapshot.py']
        return
    OUT.mkdir(parents=True)
    (OUT / 'predictions').mkdir()
    shutil.copy2(DATA / 'annotations.json', OUT / 'annotations.json')
    shutil.copy2(PREVIOUS / 'taxonomy.json', OUT / 'taxonomy.json')
    prompt = read(PREVIOUS / 'prompts.json')['major']
    write(OUT / 'prompts.json', {'major': prompt})
    (OUT / '대분류_프롬프트.txt').write_text(prompt + '\n', encoding='utf-8')
    shutil.copy2(__file__, OUT / 'evaluator_snapshot.py')
    old = {r['image_name']: r for r in read(PREVIOUS / 'annotations.json')}
    current = {r['image_name']: r for r in annotations}
    overlap = sorted(old.keys() & current.keys())
    hashes = Counter(r['image_sha256'] for r in annotations)
    write(OUT / 'dataset_audit.json', {
        'images': len(annotations), 'major_counts': dict(Counter(r['category'] for r in annotations)),
        'added': sorted(current.keys() - old.keys()), 'removed': sorted(old.keys() - current.keys()),
        'overlap': len(overlap),
        'changed_overlap': [n for n in overlap if any(old[n][k] != current[n][k] for k in ['category', 'sub_category', 'image_sha256'])],
        'duplicate_content_groups': [[r['image_name'] for r in annotations if r['image_sha256'] == h] for h, count in hashes.items() if count > 1],
    })
    names = ['annotations.json', 'taxonomy.json', 'prompts.json', '대분류_프롬프트.txt', 'evaluator_snapshot.py', 'dataset_audit.json']
    write(OUT / 'manifest.json', {
        'created_utc': now(), 'source_dataset': str(DATA), 'items': 330,
        'prompt_source': str(PREVIOUS / 'prompts.json'), 'prompt_variant': 'major_v2_unchanged',
        'stage': 'major only', 'minor_evaluated': False, 'reuse_old_predictions': False,
        'model': 'gpt-6-luna', 'temperature': 0, 'reasoning_effort': 'none',
        'scope': 'Development evaluation: this dataset includes previously inspected images. Not an untouched final test.',
        'source_annotations_sha256': sha(DATA / 'annotations.json'),
        'hashes': {n: sha(OUT / n) for n in names},
    })
    print(json.dumps({'prepared': 330, 'output': str(OUT)}, ensure_ascii=False), flush=True)


def metrics(rows, categories):
    gold = Counter(r['gold'] for r in rows)
    predicted = Counter(r['category'] for r in rows)
    correct = Counter(r['gold'] for r in rows if r['category'] == r['gold'])
    per_category = []
    for category in categories:
        g, p, t = gold[category], predicted[category], correct[category]
        per_category.append({'category': category, 'support': g, 'predicted': p, 'correct': t,
                             'precision': t / p if p else 0, 'recall': t / g if g else 0,
                             'f1': 2 * t / (g + p) if g + p else 0})
    supported = [r for r in per_category if r['support']]
    return {'n': len(rows), 'correct': sum(correct.values()),
            'accuracy': sum(correct.values()) / len(rows) if rows else None,
            'macro_f1_gold_supported': sum(r['f1'] for r in supported) / len(supported) if supported else None,
            'macro_f1_fixed_19': sum(r['f1'] for r in per_category) / len(categories),
            'per_category': per_category}


def score():
    annotations = read(OUT / 'annotations.json')
    taxonomy = read(OUT / 'taxonomy.json')
    rows = []
    for gold in annotations:
        path = OUT / 'predictions' / (gold['image_name'] + '.json')
        if path.exists():
            rows.append({**read(path), 'gold': gold['category']})
    assert rows
    m = metrics(rows, taxonomy)
    previous = {r['image_name']: r for r in read(PREVIOUS / 'results.json')}
    shared = [r for r in rows if r['image_name'] in previous and r['image_sha256'] == previous[r['image_name']]['image_sha256'] and r['gold'] == previous[r['image_name']]['gold']]
    extra = [r for r in rows if r['image_name'] not in previous]
    summary = {'expected': len(annotations), 'completed': len(rows), 'complete': len(rows) == len(annotations),
               'errors': sum(bool(r['error_type']) for r in rows), 'nulls': sum(r['category'] is None for r in rows),
               'major': m, 'minor_evaluated': False, 'prompt_variant': 'major_v2_unchanged',
               'model': 'gpt-6-luna', 'temperature': 0, 'reasoning_effort': 'none',
               'added_images': metrics(extra, taxonomy),
               'common_images': {'n': len(shared), 'previous_run': metrics([{**r, 'category': previous[r['image_name']]['category']} for r in shared], taxonomy),
                                 'fresh_run': metrics(shared, taxonomy), 'changed_predictions': sum(r['category'] != previous[r['image_name']]['category'] for r in shared)},
               'evaluation_role': 'Development set; includes images already inspected during prompt development.'}
    confusions = Counter((r['gold'], r['category']) for r in rows if r['gold'] != r['category'])
    write(OUT / 'results.json', rows)
    write(OUT / 'summary.json', summary)
    write(OUT / 'misclassifications.json', [r for r in rows if r['gold'] != r['category']])
    write(OUT / 'confusions.json', [{'gold': g, 'predicted': p, 'count': n} for (g, p), n in confusions.most_common()])
    text = '\n'.join([
        f'new_test_reviewed 대분류 평가: {len(rows)}/{len(annotations)}장',
        '프롬프트: 직전 대분류 v2와 동일 / gpt-6-luna / temperature=0 / reasoning_effort=none',
        f"정답 {m['correct']}장 / ACC {m['accuracy']:.2%} / MF1 {m['macro_f1_gold_supported']:.2%}",
        f"호출·파싱 오류 {summary['errors']}건 / null {summary['nulls']}건",
        'MF1은 정답에 등장하는 대분류별 F1의 산술평균입니다. 이번 데이터는 19개 대분류가 모두 있습니다.',
        '330장 모두 신규 호출했습니다. 소분류 호출·검증기·외부 설명문 입력은 없습니다.',
        '기존 275장과 구성이 달라 전체 점수끼리 직접 개선 비교하면 안 됩니다.',
        '이전에 오답 분석에 사용한 사진이 포함된 개발 평가입니다.',
    ]) + '\n'
    (OUT / '결과요약.txt').write_text(text, encoding='utf-8')
    e = html.escape
    category_rows = ''.join(f'<tr><td>{e(r["category"])}</td><td>{r["support"]}</td><td>{r["correct"]}</td><td>{r["recall"]:.1%}</td><td>{r["f1"]:.1%}</td></tr>' for r in m['per_category'])
    wrong_rows = ''.join(f'<tr><td>{e(r["image_name"])}</td><td>{e(r["gold"])}</td><td>{e(r["category"] or "오류")}</td><td>{e(r["reason"] or "")}</td></tr>' for r in rows if r['gold'] != r['category'])
    (OUT / '결과리포트.html').write_text('<!doctype html><html lang="ko"><meta charset="utf-8"><title>330장 대분류 평가</title><style>body{font:16px/1.6 system-ui;max-width:1200px;margin:24px auto;padding:16px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:8px}pre{white-space:pre-wrap}</style><h1>330장 대분류 평가</h1><pre>' + e(text) + '</pre><h2>대분류별 결과</h2><table><tr><th>대분류</th><th>사진</th><th>정답</th><th>Recall</th><th>F1</th></tr>' + category_rows + '</table><h2>오분류</h2><table><tr><th>사진</th><th>정답</th><th>예측</th><th>근거</th></tr>' + wrong_rows + '</table></html>', encoding='utf-8')
    print(json.dumps({'completed': len(rows), 'correct': m['correct'], 'accuracy': m['accuracy'], 'macro_f1': m['macro_f1_gold_supported'], 'errors': summary['errors'], 'nulls': summary['nulls']}, ensure_ascii=False), flush=True)


def run(workers):
    prepare()
    from dotenv import load_dotenv
    from langchain_openai import ChatOpenAI
    from langchain_core.messages import SystemMessage, HumanMessage
    from pydantic import create_model, Field
    load_dotenv(ROOT / 'lost_found/.env')
    assert os.getenv('MCP_LAB_MODEL', 'gpt-6-luna') == 'gpt-6-luna'
    assert urlparse(os.getenv('OPENAI_BASE_URL') or 'https://api.openai.com/v1').hostname == 'api.openai.com'
    taxonomy = read(OUT / 'taxonomy.json')
    prompt = read(OUT / 'prompts.json')['major']
    assert prompt == read(PREVIOUS / 'prompts.json')['major']
    schema = create_model('TestMajor', category=(Literal[tuple(taxonomy)], Field(...)), reason=(str, Field(...)))
    llm = ChatOpenAI(model='gpt-6-luna', temperature=0, reasoning_effort='none', timeout=90, max_retries=2).with_structured_output(schema, method='function_calling', include_raw=True)
    pending = [r for r in read(OUT / 'annotations.json') if not (OUT / 'predictions' / (r['image_name'] + '.json')).exists()]
    write(OUT / 'runtime.json', {'model': 'gpt-6-luna', 'temperature': 0, 'reasoning_effort': 'none', 'workers': workers,
                               'timeout': 90, 'transport_max_retries': 2, 'calls_per_image': 1, 'stage': 'major only',
                               'strict_schema': False, 'started_utc': now(), 'scheduled': len(pending), 'fresh_output_directory': str(OUT)})

    def one(gold):
        start = time.monotonic()
        category = reason = error = usage = model = None
        try:
            path = DATA / 'images' / gold['image_name']
            assert sha(path) == gold['image_sha256']
            url = f'data:{mimetypes.guess_type(path)[0] or "image/jpeg"};base64,' + base64.b64encode(path.read_bytes()).decode()
            response = llm.invoke([SystemMessage(prompt), HumanMessage(content=[{'type': 'image_url', 'image_url': {'url': url}}])])
            raw, parsed = response['raw'], response['parsed']
            usage, model = raw.usage_metadata, raw.response_metadata.get('model_name')
            if parsed is None:
                raise ValueError('StructuredOutputParseError')
            category, reason = parsed.category, parsed.reason
        except Exception as exc:
            error = type(exc).__name__
        row = {'image_name': gold['image_name'], 'image_sha256': gold['image_sha256'], 'category': category, 'reason': reason,
               'error_type': error, 'usage': usage, 'model': model, 'seconds': round(time.monotonic() - start, 3), 'finished_utc': now()}
        write(OUT / 'predictions' / (gold['image_name'] + '.json'), row)
        return row

    print(json.dumps({'pending': len(pending), 'stage': 'major only'}), flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, future in enumerate(as_completed([pool.submit(one, r) for r in pending]), 1):
            row = future.result()
            print(json.dumps({'done': i, 'scheduled': len(pending), 'image': row['image_name'], 'error': row['error_type']}, ensure_ascii=False), flush=True)
    score()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'run', 'score'])
    parser.add_argument('--workers', type=int, default=6)
    args = parser.parse_args()
    if args.action == 'run':
        run(args.workers)
    else:
        prepare()
        if args.action == 'score':
            score()

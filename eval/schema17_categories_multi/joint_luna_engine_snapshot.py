"""Paired major-only low-effort comparison with matched response schemas."""
import argparse
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import html
import importlib.util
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
BASE = ROOT / 'output/reviewed330_major_v2_20261203'
OUT = ROOT / 'output/reviewed330_major_low_defaulttemp_20261203'
VARIANTS = ('described', 'categories_only')


def read(p):
    return json.loads(p.read_text(encoding='utf-8'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def write(p, value):
    temp = p.with_suffix(p.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(p)


def prepare():
    a = read(DATA / 'annotations.json')
    assert a == read(BASE / 'annotations.json') and len(a) == 330
    assert len({r['image_name'] for r in a}) == 330
    assert {r['image_name'] for r in a} == {p.name for p in (DATA / 'images').iterdir() if p.is_file()}
    for row in a:
        assert Path(row['image_name']).name == row['image_name']
        assert sha(DATA / 'images' / row['image_name']) == row['image_sha256']
    if (OUT / 'manifest.json').exists():
        m = read(OUT / 'manifest.json')
        for name, digest in m['hashes'].items():
            assert sha(OUT / name) == digest, name
        assert sha(Path(__file__)) == m['hashes']['evaluator_snapshot.py']
        return
    OUT.mkdir(parents=True)
    for variant in VARIANTS:
        (OUT / variant / 'predictions').mkdir(parents=True)
    for name in ('annotations.json', 'taxonomy.json'):
        shutil.copy2(BASE / name, OUT / name)
    shutil.copy2(BASE / 'evaluator_snapshot.py', OUT / 'metrics_source_snapshot.py')
    shutil.copy2(__file__, OUT / 'evaluator_snapshot.py')
    taxonomy = read(OUT / 'taxonomy.json')
    prompts = {
        'described': read(BASE / 'prompts.json')['major'],
        'categories_only': '첨부 사진의 물품을 아래 대분류 후보 중 하나로 분류하세요.\n'
            + json.dumps({'category': list(taxonomy)}, ensure_ascii=False, indent=2)
            + '\n후보 이름을 그대로 사용하고 반드시 하나를 선택하세요. null·빈 값·후보 밖 이름은 반환하지 마세요. '
              'category와 시각적 근거를 짧게 쓴 reason만 반환하세요.',
    }
    write(OUT / 'prompts.json', prompts)
    for variant in VARIANTS:
        (OUT / variant / '대분류_프롬프트.txt').write_text(prompts[variant] + '\n', encoding='utf-8')
    names = ['annotations.json', 'taxonomy.json', 'metrics_source_snapshot.py', 'evaluator_snapshot.py', 'prompts.json']
    names += [v + '/대분류_프롬프트.txt' for v in VARIANTS]
    write(OUT / 'manifest.json', {
        'created_utc': now(), 'dataset': str(DATA), 'items_per_variant': 330, 'variants': list(VARIANTS),
        'model': 'gpt-6-luna', 'reasoning_effort': 'low', 'temperature': None,
        'stage': 'major and minor jointly', 'minor_evaluated': False, 'response_fields': ['category', 'reason'],
        'schema': 'Same TestMajor category enum + reason, function_calling, strict not set, both variants.',
        'described_prompt': 'Byte-for-byte same prompt text as previous 330-image v2 run.',
        'categories_only_prompt': '19 major names only, minimal task and output instructions; no definitions, examples, MULTI_RULE or minor labels.',
        'comparison_caveat': 'Full-prompt versus names-only bundle; definitions and MULTI_RULE change together. Same schema and reason output in both arms.',
        'temperature_note': 'API rejected low + temperature=0. Both low arms omit temperature; existing none baseline used temperature=0, so none-vs-low is not a pure effort-only ablation.',
        'baseline': str(BASE), 'evaluation_role': 'Development comparison, not an untouched test set.',
        'hashes': {name: sha(OUT / name) for name in names},
    })
    print(json.dumps({'prepared': 330, 'variants': list(VARIANTS)}, ensure_ascii=False), flush=True)


def metric_function():
    spec = importlib.util.spec_from_file_location('major_metrics', OUT / 'metrics_source_snapshot.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.metrics


def score():
    metrics = metric_function()
    taxonomy = read(OUT / 'taxonomy.json')
    annotations = read(OUT / 'annotations.json')
    summaries = {}
    result_maps = {}
    for variant in VARIANTS:
        rows = []
        for gold in annotations:
            p = OUT / variant / 'predictions' / (gold['image_name'] + '.json')
            if p.exists():
                rows.append({**read(p), 'gold': gold['category']})
        assert rows
        result_maps[variant] = {r['image_name']: r for r in rows}
        errors = sum(r['error_type'] is not None for r in rows)
        summary = {'variant': variant, 'expected': 330, 'completed': len(rows), 'complete': len(rows) == 330,
                   'errors': errors, 'nulls': sum(r['category'] is None for r in rows), 'major': metrics(rows, taxonomy),
                   'reasoning_effort': 'low', 'temperature': None, 'minor_evaluated': False,
                   'usage_totals': {k: sum((r.get('usage') or {}).get(k, 0) for r in rows) for k in ['input_tokens', 'output_tokens', 'total_tokens']},
                   'reasoning_tokens': sum(((r.get('usage') or {}).get('output_token_details') or {}).get('reasoning', 0) for r in rows),
                   'mean_seconds': sum(r['seconds'] for r in rows) / len(rows)}
        summaries[variant] = summary
        write(OUT / variant / 'results.json', rows)
        write(OUT / variant / 'summary.json', summary)
        write(OUT / variant / 'misclassifications.json', [r for r in rows if r['gold'] != r['category']])
        confusion = Counter((r['gold'], r['category']) for r in rows if r['gold'] != r['category'])
        write(OUT / variant / 'confusions.json', [{'gold': g, 'predicted': p, 'count': n} for (g, p), n in confusion.most_common()])
    baseline = read(BASE / 'summary.json')['major']
    old_map = {r['image_name']: r for r in read(BASE / 'results.json')}
    described = result_maps['described']
    categories = result_maps['categories_only']
    common = sorted(described.keys() & categories.keys())
    assert all(described[n]['gold'] == categories[n]['gold'] == old_map[n]['gold'] for n in common)
    pair = {'n': len(common),
            'described_only_correct': [n for n in common if described[n]['category'] == described[n]['gold'] != categories[n]['category']],
            'categories_only_correct': [n for n in common if categories[n]['category'] == categories[n]['gold'] != described[n]['category']],
            'low_fixed_vs_none': [n for n in described if described[n]['category'] == described[n]['gold'] != old_map[n]['category']],
            'low_regressed_vs_none': [n for n in described if old_map[n]['category'] == described[n]['gold'] != described[n]['category']]}
    comparison = {'baseline_none': baseline, 'low': summaries, 'paired': pair,
                  'complete': all(s['complete'] for s in summaries.values()),
                  'caveat': read(OUT / 'manifest.json')['comparison_caveat'],
                  'temperature_note': read(OUT / 'manifest.json')['temperature_note'],
                  'evaluation_role': 'Development evaluation, one run per setting.'}
    write(OUT / 'comparison.json', comparison)
    labels = [('설명 포함 v2 / none (기존 실행)', baseline)] + [(label, summaries[v]['major']) for v, label in [('described', '설명 포함 v2 / low'), ('categories_only', '카테고리 이름만 / low')]]
    lines = ['같은 new_test_reviewed 330장 · 대분류 19개만 평가 · gpt-6-luna / low 두 방식은 temperature 생략 (API 요구), 기존 none은 temperature=0',
             '설명형은 기존 v2 원문. 카테고리형은 이름 19개와 필수 출력 지시만 포함.',
             '두 low 방식의 출력 스키마는 category + reason으로 동일. 소분류·검증기 호출 없음.']
    for label, m in labels:
        lines.append(f"{label}: {m['correct']}/{m['n']} · ACC {m['accuracy']:.2%} · MF1 {m['macro_f1_gold_supported']:.2%}")
    lines += [f"설명형 low: 기존 none 오답→정답 {len(pair['low_fixed_vs_none'])}장 / 정답→오답 {len(pair['low_regressed_vs_none'])}장",
              '분류 정의와 복수 물품 우선순위 등이 함께 달라지는 프롬프트 묶음 비교입니다.',
              '기존 none 대비에는 temperature 지정 여부도 달라 reasoning만의 효과로 단정할 수 없습니다.',
              '오답 분석에 사용한 사진이 포함된 개발 평가이며 설정당 1회 실행 결과입니다.']
    (OUT / '결과요약.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    e = html.escape
    rows_html = ''.join(f'<tr><td>{e(label)}</td><td>{m["correct"]}/{m["n"]}</td><td>{m["accuracy"]:.2%}</td><td>{m["macro_f1_gold_supported"]:.2%}</td></tr>' for label, m in labels)
    differences = ''.join(f'<tr><td>{e(n)}</td><td>{e(described[n]["gold"])}</td><td>{e(described[n]["category"] or "오류")}</td><td>{e(categories[n]["category"] or "오류")}</td><td>{e(described[n]["reason"] or "")}</td><td>{e(categories[n]["reason"] or "")}</td></tr>' for n in common if described[n]['category'] != categories[n]['category'] or described[n]['category'] != described[n]['gold'])
    page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>대분류 low 비교</title><style>body{font:16px/1.6 system-ui;max-width:1400px;margin:24px auto;padding:16px}table{border-collapse:collapse;width:100%}th,td{border:1px solid #ddd;padding:8px}pre{white-space:pre-wrap}</style><h1>대분류 low 비교</h1><table><tr><th>방식</th><th>정답</th><th>ACC</th><th>Macro-F1</th></tr>' + rows_html + '</table><pre>' + e('\n'.join(lines)) + '</pre><h2>오분류·예측 차이</h2><table><tr><th>사진</th><th>정답</th><th>설명형 low</th><th>카테고리형 low</th><th>설명형 근거</th><th>카테고리형 근거</th></tr>' + differences + '</table></html>'
    (OUT / '비교리포트.html').write_text(page, encoding='utf-8')
    print(json.dumps({v: {'completed': s['completed'], 'correct': s['major']['correct'], 'accuracy': s['major']['accuracy'], 'mf1': s['major']['macro_f1_gold_supported'], 'errors': s['errors'], 'reasoning_tokens': s['reasoning_tokens']} for v, s in summaries.items()}, ensure_ascii=False), flush=True)


def run(workers):
    prepare()
    from dotenv import load_dotenv
    from langchain_openai import ChatOpenAI
    from langchain_core.messages import SystemMessage, HumanMessage
    from pydantic import create_model, Field
    load_dotenv(ROOT / 'lost_found/.env')
    assert os.getenv('MCP_LAB_MODEL', 'gpt-6-luna') == 'gpt-6-luna'
    assert urlparse(os.getenv('OPENAI_BASE_URL') or 'https://api.openai.com/v1').hostname == 'api.openai.com'
    prompts = read(OUT / 'prompts.json')
    taxonomy = read(OUT / 'taxonomy.json')
    annotations = read(OUT / 'annotations.json')
    schema = create_model('TestJoint', category=(Literal[tuple(taxonomy)], Field(...)), sub_category=(Literal[tuple(dict.fromkeys(s for values in taxonomy.values() for s in values))], Field(...)), reason=(str, Field(...)))
    model = ChatOpenAI(model='gpt-6-luna', temperature=None, reasoning_effort='low', timeout=180, max_retries=2)
    # Persist the actual constructed request parameters without image data or credentials.
    parameters = {k: v for k, v in model._default_params.items() if k in ('model', 'temperature', 'reasoning_effort')}
    assert parameters['reasoning_effort'] == 'low' and parameters.get('temperature') is None
    chain = model.with_structured_output(schema, method='function_calling', include_raw=True)
    pending = [(v, g) for g in annotations for v in VARIANTS if not (OUT / v / 'predictions' / (g['image_name'] + '.json')).exists()]
    runtime = {'started_utc': now(), 'scheduled': len(pending), 'request_parameters': parameters, 'workers': workers,
               'timeout': 180, 'transport_max_retries': 2, 'stage': 'major and minor jointly', 'strict_schema': False}
    write(OUT / ('runtime_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json'), runtime)

    def one(job):
        variant, gold = job
        category = sub_category = reason = error = error_code = usage = response_model = None
        started = time.monotonic()
        try:
            p = DATA / 'images' / gold['image_name']
            assert sha(p) == gold['image_sha256']
            url = f'data:{mimetypes.guess_type(p)[0] or "image/jpeg"};base64,' + base64.b64encode(p.read_bytes()).decode()
            response = chain.invoke([SystemMessage(prompts[variant]), HumanMessage(content=[{'type': 'image_url', 'image_url': {'url': url}}])])
            raw, parsed = response['raw'], response['parsed']
            usage, response_model = raw.usage_metadata, raw.response_metadata.get('model_name')
            if parsed is None:
                raise ValueError('StructuredOutputParseError')
            category, sub_category, reason = parsed.category, parsed.sub_category, parsed.reason
        except Exception as exc:
            error = type(exc).__name__
            body = getattr(exc, 'body', None)
            if isinstance(body, dict):
                details = body.get('error', body)
                if isinstance(details, dict):
                    error_code = {k: details.get(k) for k in ['type', 'code', 'param']}
        row = {'variant': variant, 'image_name': gold['image_name'], 'image_sha256': gold['image_sha256'],
               'category': category, 'sub_category': sub_category, 'valid_pair': category in taxonomy and sub_category in taxonomy[category], 'reason': reason, 'error_type': error, 'error_code': error_code,
               'usage': usage, 'model': response_model, 'reasoning_effort_requested': 'low',
               'seconds': round(time.monotonic() - started, 3), 'finished_utc': now()}
        write(OUT / variant / 'predictions' / (gold['image_name'] + '.json'), row)
        return row

    def progress(i, row):
        print(json.dumps({'done': i, 'scheduled': len(pending), 'variant': row['variant'], 'image': row['image_name'], 'error': row['error_type'], 'error_code': row['error_code']}, ensure_ascii=False), flush=True)

    print(json.dumps({'pending': len(pending), 'effort': 'low', 'stage': 'major and minor jointly'}), flush=True)
    # Confirm low with temperature omitted support with one real evaluation call before scheduling the rest.
    if pending:
        first = one(pending[0])
        progress(1, first)
        if first['error_type']:
            raise RuntimeError('Initial low-effort call failed; inspect saved error metadata before continuing.')
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, future in enumerate(as_completed([pool.submit(one, job) for job in pending[1:]]), 2):
                progress(i, future.result())
    score()


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['prepare', 'run', 'score'])
    p.add_argument('--workers', type=int, default=6)
    a = p.parse_args()
    if a.action == 'run':
        run(a.workers)
    else:
        prepare()
        if a.action == 'score':
            score()

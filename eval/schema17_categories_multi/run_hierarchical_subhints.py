"""Extend frozen Luna/Sol SUB_HINTS major predictions with a minor call."""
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
BASE = Path(__file__).resolve().parent
DATA = ROOT / 'data/photos/new_test_reviewed'
MODEL = None
MAJOR_RUN = None
OUT = None


def configure(model):
    global MODEL, MAJOR_RUN, OUT
    assert model in ('gpt-6-luna', 'gpt-6-sol')
    MODEL = model
    suffix = 'subhints_low' if model == 'gpt-6-luna' else 'subhints_sol_low'
    MAJOR_RUN = ROOT / ('runs/reviewed330_schema17_' + suffix)
    OUT = ROOT / ('runs/reviewed330_schema17_hierarchical_subhints_' + model.removeprefix('gpt-6-') + '_low')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare():
    annotations, taxonomy = read(DATA / 'annotations.json'), read(DATA / 'taxonomy.json')
    baseline = read(MAJOR_RUN / 'results.json')
    assert annotations == read(MAJOR_RUN / 'annotations.json')
    assert taxonomy == read(MAJOR_RUN / 'taxonomy.json')
    assert len(annotations) == len(baseline) == 330 and len(taxonomy) == 17 and sum(map(len, taxonomy.values())) == 86
    assert {r['image_name'] for r in annotations} == {p.name for p in (DATA / 'images').iterdir() if p.is_file()}
    by_name = {r['image_name']: r for r in baseline}
    assert len(by_name) == 330
    for gold in annotations:
        assert Path(gold['image_name']).name == gold['image_name']
        row = by_name[gold['image_name']]
        assert gold['sub_category'] in taxonomy[gold['category']]
        assert row['image_sha256'] == gold['image_sha256'] == sha(DATA / 'images' / gold['image_name'])
        assert row['category'] in taxonomy and row['error_type'] is None
        assert row['gold'] == gold['category'] and row['model'] == MODEL
    prompt_module = load_module(BASE / 'subhint_prompt.py', 'subhint_prompt_source')
    prompts = {c: json.dumps({c: minors}, ensure_ascii=False, indent=2) + '\n\n' + prompt_module.MULTI_RULE
               for c, minors in taxonomy.items()}
    for c in prompts:
        if c in prompt_module.SUB_HINTS:
            prompts[c] += '\n\n' + json.dumps({'SUB_HINTS': {c: prompt_module.SUB_HINTS[c]}}, ensure_ascii=False, indent=2)
    major_prompt = read(MAJOR_RUN / 'prompts.json')['categories_multi_subhints']
    assert major_prompt == prompt_module.MAJOR_PROMPT
    sources = {'evaluator_snapshot.py': Path(__file__),
               'metrics_source.py': BASE / 'run_joint_luna.py',
               'major_schema17_categories_multi.py': BASE / 'major_schema17_categories_multi.py',
               'subhint_prompt_source.py': BASE / 'subhint_prompt.py',
               'annotations.json': DATA / 'annotations.json', 'taxonomy.json': DATA / 'taxonomy.json',
               'major_predictions.json': MAJOR_RUN / 'results.json',
               'major_manifest.json': MAJOR_RUN / 'manifest.json'}
    if (OUT / 'manifest.json').exists():
        manifest = read(OUT / 'manifest.json')
        for name, digest in manifest['hashes'].items():
            assert sha(OUT / name) == digest, name
        for name, source in sources.items():
            assert sha(source) == manifest['hashes'][name], name
        assert read(OUT / 'minor_prompts.json') == prompts
        return
    (OUT / 'predictions').mkdir(parents=True)
    for name, source in sources.items():
        shutil.copy2(source, OUT / name)
    write(OUT / 'minor_prompts.json', prompts)
    (OUT / '대분류_프롬프트.txt').write_text(major_prompt + '\n', encoding='utf-8')
    (OUT / '소분류_프롬프트.txt').write_text('\n\n'.join('[' + c + ']\n' + p for c, p in prompts.items()) + '\n', encoding='utf-8')
    names = [*sources, 'minor_prompts.json', '대분류_프롬프트.txt', '소분류_프롬프트.txt']
    write(OUT / 'manifest.json', {
        'items': 330, 'majors': 17, 'minor_pairs': 86, 'model': MODEL,
        'reasoning_effort': 'low', 'temperature': None, 'major_calls_reused': 330,
        'new_stage': 'minor only, conditioned on frozen predicted major, never gold major',
        'major_source': str(MAJOR_RUN), 'prompt_components': ['predicted major with its minor list', 'exact MULTI_RULE', 'existing SUB_HINTS entry for predicted major, if present'],
        'single_option_categories': 'Call the model with a one-option enum, same as other images.',
        'reviewer': False, 'sub_hints': True, 'separate_captioner': False,
        'output_fields': ['sub_category', 'reason'],
        'evaluation_role': 'Development data; minor stage added to a frozen major run.',
        'hashes': {name: sha(OUT / name) for name in names},
    })
    print(json.dumps({'prepared': 330, 'major_predictions_reused': 330}), flush=True)


def score():
    taxonomy = read(OUT / 'taxonomy.json')
    rows = []
    for gold in read(OUT / 'annotations.json'):
        p = OUT / 'predictions' / (gold['image_name'] + '.json')
        if p.exists():
            rows.append({**read(p), 'gold': gold['category'], 'gold_sub_category': gold['sub_category']})
    assert rows
    metrics = load_module(OUT / 'metrics_source.py', 'hierarchical_metrics').metrics
    majors, minors = list(taxonomy), [(c, s) for c, ss in taxonomy.items() for s in ss]
    major = metrics([r['gold'] for r in rows], [r['category'] for r in rows], majors)
    minor = metrics([(r['gold'], r['gold_sub_category']) for r in rows], [(r['category'], r['sub_category']) for r in rows], minors)
    conditioned = [r for r in rows if r['category'] == r['gold']]
    conditional_correct = sum(r['sub_category'] == r['gold_sub_category'] for r in conditioned)
    summary = {'expected': 330, 'completed': len(rows), 'complete': len(rows) == 330,
               'model': MODEL, 'reasoning_effort': 'low', 'temperature': None,
               'major': major, 'joint_minor': minor,
               'minor_given_correct_major': {'n': len(conditioned), 'correct': conditional_correct,
                                             'accuracy': conditional_correct / len(conditioned) if conditioned else None},
               'major_calls_reused': 330, 'minor_calls_recorded': len(rows),
               'errors': sum(r['error_type'] is not None for r in rows),
               'nulls': sum(r['sub_category'] is None for r in rows),
               'invalid_pairs': sum(r['sub_category'] is not None and r['sub_category'] not in taxonomy[r['category']] for r in rows)}
    write(OUT / 'results.json', rows)
    write(OUT / 'summary.json', summary)
    wrong = [r for r in rows if (r['category'], r['sub_category']) != (r['gold'], r['gold_sub_category'])]
    write(OUT / 'misclassifications.json', wrong)
    write(OUT / 'per_minor.json', minor['per_category'])
    counts = Counter(((r['gold'], r['gold_sub_category']), (r['category'], r['sub_category'])) for r in rows)
    write(OUT / 'minor_confusion_matrix.json', {'labels': minors, 'rows': 'gold', 'columns': 'prediction',
          'counts': [[counts[a, b] for b in minors] for a in minors],
          'out_of_schema_predictions': sum((r['category'], r['sub_category']) not in minors for r in rows)})
    lines = [f'{MODEL} / low / 카테고리 + MULTI_RULE + SUB_HINTS / 대분류 후 소분류 선택',
             '기존 대분류 예측 330건을 재사용하고, 예측한 대분류의 소분류 후보만 사진과 함께 입력.',
             f"대분류: {major['correct']}/{major['n']} ACC {major['accuracy']:.2%}, MF1 {major['macro_f1_all_schema']:.2%}",
             f"대·소 모두 정답: {minor['correct']}/{minor['n']} ACC {minor['accuracy']:.2%}",
             f"소분류 MF1: 정답에 등장한 {minor['gold_supported_classes']}개 기준 {minor['macro_f1_gold_supported']:.2%}, 전체 86개 기준 {minor['macro_f1_all_schema']:.2%}",
             f"대분류를 맞힌 경우의 소분류 정답: {conditional_correct}/{len(conditioned)} (전체 성능과 구분)",
             f"소분류 호출 오류 {summary['errors']} / null {summary['nulls']} / 잘못된 조합 {summary['invalid_pairs']}",
             '기존 SUB_HINTS 문구를 그대로 사용하고 선택한 대분류의 항목만 소분류 프롬프트에 포함했습니다.',
             '동일 개발 데이터에서 1회 평가. 카테고리만 주는 동시 분류와는 구조 및 규칙·힌트 유무가 함께 다릅니다.']
    (OUT / '결과요약.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    e = lambda v: html.escape(str(v))
    wrong_table = ''.join('<tr>' + ''.join('<td>' + e(r[k]) + '</td>' for k in ['image_name', 'gold', 'gold_sub_category', 'category', 'sub_category', 'reason']) + '</tr>' for r in wrong)
    minor_table = ''.join('<tr>' + ''.join('<td>' + e(v) + '</td>' for v in [*r['label'], r['support'], r['correct'], f"{r['correct']/r['support']:.2%}" if r['support'] else '—', f"{r['f1']:.2%}"]) + '</tr>' for r in minor['per_category'])
    page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>SUB_HINTS 대→소 평가</title><style>body{font:15px/1.6 system-ui;margin:30px}table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:8px}pre{white-space:pre-wrap}</style><h1>SUB_HINTS 대→소 평가</h1><pre>' + e('\n'.join(lines)) + '</pre><h2>소분류별 결과</h2><table><tr><th>대분류</th><th>소분류</th><th>사진</th><th>정답</th><th>재현율</th><th>F1</th></tr>' + minor_table + '</table><h2>오분류</h2><table><tr><th>사진</th><th>정답 대</th><th>정답 소</th><th>예측 대</th><th>예측 소</th><th>근거</th></tr>' + wrong_table + '</table></html>'
    (OUT / '결과리포트.html').write_text(page, encoding='utf-8')
    print(json.dumps({'completed': len(rows), 'major_correct': major['correct'], 'minor_correct': minor['correct'],
          'accuracy': minor['accuracy'], 'mf1_70': minor['macro_f1_gold_supported'], 'mf1_86': minor['macro_f1_all_schema'],
          'errors': summary['errors'], 'nulls': summary['nulls']}, ensure_ascii=False), flush=True)


def run(workers):
    prepare()
    from dotenv import load_dotenv
    from langchain_openai import ChatOpenAI
    from langchain_core.messages import SystemMessage, HumanMessage
    from pydantic import create_model, Field
    load_dotenv(ROOT / '.env')
    assert os.getenv('MCP_LAB_MODEL', MODEL) == MODEL
    assert urlparse(os.getenv('OPENAI_BASE_URL') or 'https://api.openai.com/v1').hostname == 'api.openai.com'
    taxonomy, prompts = read(OUT / 'taxonomy.json'), read(OUT / 'minor_prompts.json')
    model = ChatOpenAI(model=MODEL, temperature=None, reasoning_effort='low', timeout=180, max_retries=2)
    parameters = {k: v for k, v in model._default_params.items() if k in ('model', 'temperature', 'reasoning_effort')}
    assert parameters['reasoning_effort'] == 'low' and parameters.get('temperature') is None
    chains = {}
    for c, minors in taxonomy.items():
        schema = create_model('TestMinor', sub_category=(Literal[tuple(minors)], Field(...)), reason=(str, Field(...)))
        chains[c] = model.with_structured_output(schema, method='function_calling', include_raw=True)
    pending = [r for r in read(OUT / 'major_predictions.json') if not (OUT / 'predictions' / (r['image_name'] + '.json')).exists()]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    write(OUT / ('runtime_' + stamp + '.json'), {'scheduled': len(pending), 'request_parameters': parameters,
          'workers': workers, 'stage': 'minor conditioned on frozen predicted major', 'major_api_calls': 0})

    def one(prior):
        c = prior['category']
        sub = reason = error = error_code = usage = response_model = None
        started = time.monotonic()
        try:
            image = DATA / 'images' / prior['image_name']
            assert sha(image) == prior['image_sha256']
            url = f'data:{mimetypes.guess_type(image)[0] or "image/jpeg"};base64,' + base64.b64encode(image.read_bytes()).decode()
            response = chains[c].invoke([SystemMessage(prompts[c]), HumanMessage(content=[{'type': 'image_url', 'image_url': {'url': url}}])])
            raw, parsed = response['raw'], response['parsed']
            usage, response_model = raw.usage_metadata, raw.response_metadata.get('model_name')
            if parsed is None:
                raise ValueError('StructuredOutputParseError')
            sub, reason = parsed.sub_category, parsed.reason
            if sub not in taxonomy[c]:
                raise ValueError('OutOfCandidateMinor')
        except Exception as exc:
            error = type(exc).__name__
            body = getattr(exc, 'body', None)
            if isinstance(body, dict):
                detail = body.get('error', body)
                if isinstance(detail, dict):
                    error_code = {k: detail.get(k) for k in ['type', 'code', 'param']}
        row = {'image_name': prior['image_name'], 'image_sha256': prior['image_sha256'], 'category': c,
               'sub_category': sub, 'reason': reason, 'major_reason': prior['reason'],
               'model': response_model, 'usage': usage, 'error_type': error, 'error_code': error_code,
               'reasoning_effort_requested': 'low', 'minor_prompt_sha256': hashlib.sha256(prompts[c].encode()).hexdigest(),
               'seconds': round(time.monotonic() - started, 3), 'finished_utc': datetime.now(timezone.utc).isoformat()}
        write(OUT / 'predictions' / (prior['image_name'] + '.json'), row)
        return row

    def progress(i, r):
        print(json.dumps({'done': i, 'scheduled': len(pending), 'image': r['image_name'], 'error': r['error_type'], 'error_code': r['error_code']}, ensure_ascii=False), flush=True)
    print(json.dumps({'pending': len(pending), 'major_api_calls': 0}), flush=True)
    if pending:
        first = one(pending[0])
        progress(1, first)
        if first['error_type']:
            raise RuntimeError('First minor call failed; inspect saved metadata before continuing.')
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, future in enumerate(as_completed([pool.submit(one, r) for r in pending[1:]]), 2):
                progress(i, future.result())
    score()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'run', 'score'])
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--model', choices=['gpt-6-luna', 'gpt-6-sol'], required=True)
    args = parser.parse_args()
    configure(args.model)
    if args.action == 'run':
        run(args.workers)
    else:
        prepare()
        if args.action == 'score':
            score()

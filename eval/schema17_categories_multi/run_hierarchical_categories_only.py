"""Fresh major then minor calls; taxonomy dictionaries only, both models."""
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
OUT = None


def configure(model):
    global MODEL, OUT
    assert model in ('gpt-6-luna', 'gpt-6-sol')
    MODEL = model
    OUT = ROOT / ('runs/reviewed330_schema17_hierarchical_categories_only_' + model.removeprefix('gpt-6-') + '_low')


def prepare():
    annotations, taxonomy = read(DATA / 'annotations.json'), read(DATA / 'taxonomy.json')
    assert len(annotations) == 330 and len(taxonomy) == 17 and sum(map(len, taxonomy.values())) == 86
    assert len({r['image_name'] for r in annotations}) == 330
    assert {r['image_name'] for r in annotations} == {p.name for p in (DATA / 'images').iterdir() if p.is_file()}
    for row in annotations:
        assert Path(row['image_name']).name == row['image_name']
        assert row['sub_category'] in taxonomy[row['category']]
        assert sha(DATA / 'images' / row['image_name']) == row['image_sha256']
    major = json.dumps({'category': list(taxonomy)}, ensure_ascii=False, indent=2)
    minors = {c: json.dumps({c: ss}, ensure_ascii=False, indent=2) for c, ss in taxonomy.items()}
    sources = {'evaluator_snapshot.py': Path(__file__), 'metrics_source.py': BASE / 'run_joint_luna.py',
               'annotations.json': DATA / 'annotations.json', 'taxonomy.json': DATA / 'taxonomy.json'}
    if (OUT / 'manifest.json').exists():
        manifest = read(OUT / 'manifest.json')
        assert manifest['model'] == MODEL
        for name, digest in manifest['hashes'].items():
            assert sha(OUT / name) == digest, name
        for name, source in sources.items():
            assert sha(source) == manifest['hashes'][name], name
        assert read(OUT / 'prompts.json') == {'major': major, 'minor': minors}
        return
    for name in ['major_predictions', 'predictions']:
        (OUT / name).mkdir(parents=True)
    for name, source in sources.items():
        shutil.copy2(source, OUT / name)
    write(OUT / 'prompts.json', {'major': major, 'minor': minors})
    (OUT / '대분류_프롬프트.txt').write_text(major + '\n', encoding='utf-8')
    (OUT / '소분류_프롬프트.txt').write_text('\n\n'.join('[' + c + ']\n' + p for c, p in minors.items()) + '\n', encoding='utf-8')
    names = [*sources, 'prompts.json', '대분류_프롬프트.txt', '소분류_프롬프트.txt']
    write(OUT / 'manifest.json', {'items': 330, 'majors': 17, 'minor_pairs': 86, 'model': MODEL,
          'reasoning_effort': 'low', 'temperature': None, 'scope': 'fresh major then minor',
          'old_predictions_reused': False, 'planned_calls': 660,
          'major_prompt': '17 major names only', 'minor_prompt': 'predicted major mapped to its minor names only',
          'multi_rule': False, 'sub_hints': False, 'reviewer': False, 'separate_captioner': False,
          'response_fields': {'major': ['category', 'reason'], 'minor': ['sub_category', 'reason']},
          'single_option_categories': 'Still call the minor model using a one-option enum.',
          'evaluation_role': 'Same development data, one run per model; not an untouched holdout.',
          'hashes': {name: sha(OUT / name) for name in names}})
    print(json.dumps({'prepared': 330, 'model': MODEL, 'planned_calls': 660}), flush=True)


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
               'major_calls_reused': 0, 'major_calls_recorded': len(list((OUT / 'major_predictions').glob('*.json'))), 'minor_calls_recorded': len(rows),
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
    lines = [f'{MODEL} / low / 카테고리만 / 대분류 후 소분류 선택',
             '대분류와 소분류를 모두 새로 호출. 두 단계 모두 사진과 카테고리 dictionary만 입력.',
             f"대분류: {major['correct']}/{major['n']} ACC {major['accuracy']:.2%}, MF1 {major['macro_f1_all_schema']:.2%}",
             f"대·소 모두 정답: {minor['correct']}/{minor['n']} ACC {minor['accuracy']:.2%}",
             f"소분류 MF1: 정답에 등장한 {minor['gold_supported_classes']}개 기준 {minor['macro_f1_gold_supported']:.2%}, 전체 86개 기준 {minor['macro_f1_all_schema']:.2%}",
             f"대분류를 맞힌 경우의 소분류 정답: {conditional_correct}/{len(conditioned)} (전체 성능과 구분)",
             f"소분류 호출 오류 {summary['errors']} / null {summary['nulls']} / 잘못된 조합 {summary['invalid_pairs']}",
             'MULTI_RULE·SUB_HINTS·공고 설명문·검토기 없음. 소분류 후보는 모델이 예측한 대분류로 제한.',
             '동일 개발 데이터에서 1회 평가. 카테고리만 주는 동시 분류와 비교할 때 호출 구조와 단계별 후보 범위가 다릅니다.']
    (OUT / '결과요약.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    e = lambda v: html.escape(str(v))
    wrong_table = ''.join('<tr>' + ''.join('<td>' + e(r[k]) + '</td>' for k in ['image_name', 'gold', 'gold_sub_category', 'category', 'sub_category', 'reason']) + '</tr>' for r in wrong)
    minor_table = ''.join('<tr>' + ''.join('<td>' + e(v) + '</td>' for v in [*r['label'], r['support'], r['correct'], f"{r['correct']/r['support']:.2%}" if r['support'] else '—', f"{r['f1']:.2%}"]) + '</tr>' for r in minor['per_category'])
    page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>카테고리만 대→소 평가</title><style>body{font:15px/1.6 system-ui;margin:30px}table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:8px}pre{white-space:pre-wrap}</style><h1>카테고리만 대→소 평가</h1><pre>' + e('\n'.join(lines)) + '</pre><h2>소분류별 결과</h2><table><tr><th>대분류</th><th>소분류</th><th>사진</th><th>정답</th><th>재현율</th><th>F1</th></tr>' + minor_table + '</table><h2>오분류</h2><table><tr><th>사진</th><th>정답 대</th><th>정답 소</th><th>예측 대</th><th>예측 소</th><th>근거</th></tr>' + wrong_table + '</table></html>'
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
    taxonomy, prompts = read(OUT / 'taxonomy.json'), read(OUT / 'prompts.json')
    model = ChatOpenAI(model=MODEL, temperature=None, reasoning_effort='low', timeout=180, max_retries=2)
    parameters = {k: v for k, v in model._default_params.items() if k in ('model', 'temperature', 'reasoning_effort')}
    assert parameters['reasoning_effort'] == 'low' and parameters.get('temperature') is None
    major_schema = create_model('TestMajor', category=(Literal[tuple(taxonomy)], Field(...)), reason=(str, Field(...)))
    major_chain = model.with_structured_output(major_schema, method='function_calling', include_raw=True)
    minor_chains = {}
    for c, minors in taxonomy.items():
        schema = create_model('TestMinor', sub_category=(Literal[tuple(minors)], Field(...)), reason=(str, Field(...)))
        minor_chains[c] = model.with_structured_output(schema, method='function_calling', include_raw=True)
    pending = [r for r in read(OUT / 'annotations.json') if not (OUT / 'predictions' / (r['image_name'] + '.json')).exists()]
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    write(OUT / ('runtime_' + stamp + '.json'), {'scheduled_images': len(pending), 'request_parameters': parameters,
          'workers': workers, 'major_cached_from_this_run': len(list((OUT / 'major_predictions').glob('*.json'))),
          'old_predictions_reused': False, 'stage': 'major then minor; dictionaries only'})

    def call(chain, prompt, photo, field):
        label = reason = error = error_code = usage = response_model = None
        started = time.monotonic()
        try:
            response = chain.invoke([SystemMessage(prompt), HumanMessage(content=[{'type': 'image_url', 'image_url': {'url': photo}}])])
            raw, parsed = response['raw'], response['parsed']
            usage, response_model = raw.usage_metadata, raw.response_metadata.get('model_name')
            if parsed is None:
                raise ValueError('StructuredOutputParseError')
            label, reason = getattr(parsed, field), parsed.reason
        except Exception as exc:
            error = type(exc).__name__
            body = getattr(exc, 'body', None)
            if isinstance(body, dict):
                detail = body.get('error', body)
                if isinstance(detail, dict):
                    error_code = {k: detail.get(k) for k in ['type', 'code', 'param']}
        return {field: label, 'reason': reason, 'error_type': error, 'error_code': error_code, 'usage': usage,
                'model': response_model, 'seconds': round(time.monotonic() - started, 3),
                'reasoning_effort_requested': 'low', 'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
                'finished_utc': datetime.now(timezone.utc).isoformat()}

    def one(item):
        image = DATA / 'images' / item['image_name']
        assert sha(image) == item['image_sha256']
        photo = f'data:{mimetypes.guess_type(image)[0] or "image/jpeg"};base64,' + base64.b64encode(image.read_bytes()).decode()
        identity = {'image_name': item['image_name'], 'image_sha256': item['image_sha256']}
        major_path = OUT / 'major_predictions' / (item['image_name'] + '.json')
        if major_path.exists():
            major = read(major_path)
        else:
            major = {**identity, **call(major_chain, prompts['major'], photo, 'category')}
            write(major_path, major)
        c = major['category']
        if major['error_type'] or c not in taxonomy:
            row = {**identity, 'category': c, 'sub_category': None, 'reason': None, 'major_reason': major['reason'],
                   'error_type': 'MajorStageFailed', 'major_error_type': major['error_type'], 'error_code': major['error_code'],
                   'model': MODEL, 'usage': None}
        else:
            minor = call(minor_chains[c], prompts['minor'][c], photo, 'sub_category')
            row = {**identity, **minor, 'category': c, 'major_reason': major['reason'],
                   'major_model': major['model'], 'major_usage': major['usage'], 'major_error_type': major['error_type']}
            if row['sub_category'] is not None and row['sub_category'] not in taxonomy[c]:
                row['error_type'] = 'OutOfCandidateMinor'
        write(OUT / 'predictions' / (item['image_name'] + '.json'), row)
        return row

    def progress(i, row):
        print(json.dumps({'model': MODEL, 'done_images': i, 'scheduled_images': len(pending),
              'image': row['image_name'], 'error': row['error_type'], 'error_code': row['error_code']}, ensure_ascii=False), flush=True)
    print(json.dumps({'model': MODEL, 'pending_images': len(pending), 'stages': 2}), flush=True)
    if pending:
        first = one(pending[0])
        progress(1, first)
        if first['error_type']:
            raise RuntimeError('First two-stage call failed; inspect saved metadata before continuing.')
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i, future in enumerate(as_completed([pool.submit(one, row) for row in pending[1:]]), 2):
                progress(i, future.result())
    score()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'run', 'score'])
    parser.add_argument('--model', choices=['gpt-6-luna', 'gpt-6-sol'], required=True)
    parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    configure(args.model)
    if args.action == 'run':
        run(args.workers)
    else:
        prepare()
        if args.action == 'score':
            score()

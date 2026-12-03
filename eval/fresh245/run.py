"""Fresh Sol/Luna comparison of category-only joint and detailed hierarchical pipelines."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import html
import json
import mimetypes
from pathlib import Path
import shutil
import sys
import time
from typing import Literal

from common import ROOT, read, write, sha, metric
from gpt_eval_client import settings, create_client, public_settings
from usage_audit import begin, finish
import os

SOURCE = Path(__file__).resolve().parent.parent / 'sol191/protocol'
DATA = None
OUT = Path(__file__).resolve().parent / 'output'
ARMS = {'baseline': '기본 모델: 카테고리 목록 기반 동시 분류', 'proposed': '제안 모델: 상세 규칙 기반 단계별 분류'}


def prepare():
    if not OUT.exists():
        if DATA is None:
            raise ValueError("--data must point to the reviewed 245-photo dataset")
        gold = read(DATA / 'annotations_candidates.json')
        assert len(gold) == 245 and len({r['image_sha256'] for r in gold}) == 245
        assert read(DATA / 'taxonomy.json') == read(SOURCE / 'taxonomy.json')
        for g in gold:
            assert sha(DATA / 'images' / g['image_name']) == g['image_sha256']
        OUT.mkdir(parents=True)
        for directory in ['images', 'baseline', 'proposed', 'code_snapshot']:
            (OUT / directory).mkdir()
        for name in ['annotations.json', 'taxonomy.json']:
            shutil.copy2(DATA / ('annotations_candidates.json' if name == 'annotations.json' else name), OUT / name)
        for g in gold:
            shutil.copy2(DATA / 'images' / g['image_name'], OUT / 'images' / g['image_name'])
        for package in ['agents', 'ocr', 'mcp_server']:
            shutil.copytree(SOURCE / package, OUT / 'code_snapshot' / package, ignore=shutil.ignore_patterns('__pycache__'))
        for name in ['run.py', 'gpt_eval_client.py', 'common.py', 'usage_audit.py']:
            shutil.copy2(Path(__file__).parent / name, OUT / name)
        shutil.copy2(SOURCE / 'prompts.json', OUT / 'prompts.json')
        hashes = {str(p.relative_to(OUT)).replace('\\','/'):sha(p) for p in (OUT / 'code_snapshot').rglob('*.py')}
        hashes.update({name:sha(OUT/name) for name in ['run.py','gpt_eval_client.py','common.py','usage_audit.py','annotations.json','taxonomy.json','prompts.json']})
        write(OUT / 'manifest.json', {'items':245,'hashes':hashes,'created_utc':datetime.now(timezone.utc).isoformat(),
            'method':'Both arms fresh Sol/Luna inference on identical photos and unreviewed API/name-selected candidate labels. Frozen prompts and pipeline logic. Alternate arm order. No gold labels, source metadata or review notes in model inputs.'})
    for name,digest in read(OUT / 'manifest.json')['hashes'].items():
        assert sha(OUT/name)==digest,name
    for name in ['run.py','gpt_eval_client.py','common.py','usage_audit.py']:
        assert sha(Path(__file__).parent/name)==sha(OUT/name),'Runner changed; select a new --out directory'


def setup():
    config = settings()
    client = create_client(config)
    sys.path.insert(0, str(OUT / 'code_snapshot'))
    from agents import nodes, graph
    from agents.categories import CATEGORIES
    from langgraph.checkpoint.memory import InMemorySaver
    from langchain_core.messages import SystemMessage, HumanMessage
    from pydantic import create_model, Field
    assert CATEGORIES == read(OUT / 'taxonomy.json')
    prompts = read(OUT / 'prompts.json')
    assert nodes.VLM_PROMPT == prompts['vision'] and nodes.MAJOR_PROMPT == prompts['major']
    assert nodes.SPECIALIST_PROMPTS == prompts['specialists']
    assert nodes.MODEL == config['model'] and str(nodes.llm.openai_api_base) == config['base_url']
    schema = create_model('JointCategories', category=(Literal[tuple(CATEGORIES)], Field(description='대분류')),
        sub_category=(Literal[tuple(sorted({s for subs in CATEGORIES.values() for s in subs}))], Field(description='소분류')))
    joint = client.with_structured_output(schema, method='function_calling')

    def classify(arm, g):
        path = OUT / 'images' / g['image_name']
        assert sha(path) == g['image_sha256']
        start = time.monotonic()
        pred, raw, error, status = {'category': '', 'sub_category': ''}, None, None, None
        out = {}
        audit = begin(g["image_name"], arm, OUT)
        try:
            if arm == 'baseline':
                url = f'data:{mimetypes.guess_type(path)[0] or "image/jpeg"};base64,' + base64.b64encode(path.read_bytes()).decode()
                result = joint.invoke([SystemMessage(prompts['baseline']), HumanMessage(content=[{'type': 'image_url', 'image_url': {'url': url}}])])
                raw = result.model_dump()
            else:
                desc, masked = nodes.describe_photo(str(path))
                if desc.startswith('(사진') or not masked:
                    raise RuntimeError('PhotoReadFailed')
                state = {'photo_path': str(path), 'photo_desc': desc, 'masked_photo_path': masked, 'handoffs': [],
                    'report': {'date': '2026-12-02', 'place': '평가', 'finder_name': '', 'org': '', 'tel': '', 'category_main': '', 'category_sub': '', 'memo': '', 'checks': []}}
                flow = graph.assemble(InMemorySaver(), enable_verification=False)
                thread = {'configurable': {'thread_id': g['image_name']}, 'recursion_limit': 16}
                out = flow.invoke(state, thread, interrupt_before=['privacy'])
                assert flow.get_state(thread).next == ('privacy',)
                assert out.get('revision_count', 0) <= 1 and out.get('verification_photo_checks', 0) == 0
                raw = {k: out['item'][k] for k in pred}
            if raw['sub_category'] not in CATEGORIES[raw['category']]:
                raise ValueError('InvalidCategoryPair')
            pred = raw
        except Exception as exc:
            error = str(exc) if str(exc) in {'PhotoReadFailed', 'InvalidCategoryPair'} else type(exc).__name__
            status = getattr(exc, 'status_code', None)
        row = {'image_name': g['image_name'], 'image_sha256': g['image_sha256'], 'arm': arm,
               'pred': pred, 'raw_pred': raw, 'error_type': error, 'http_status': status,
               'seconds': round(time.monotonic() - start, 3), 'photo_desc': out.get('photo_desc', ''),
               'classification_trace': out.get('classification_trace', []),
               'revision_count': out.get('revision_count', 0), 'classification_status': out.get('classification_status')}
        row['usage'] = finish(audit)
        write(OUT / arm / (g['image_name'] + '.json'), row)
        return row
    return config, classify


def score():
    gold = read(OUT / 'annotations.json')
    summary = {'expected': 245, 'model': read(OUT / 'runtime.json')['model'],
               'metric_policy': 'Gold-supported classes computed from this candidate dataset; errors count as incorrect. Both arms rerun with same Sol/Luna settings.'}
    all_rows = {}
    for arm in ARMS:
        rows = []
        for g in gold:
            path = OUT / arm / (g['image_name'] + '.json')
            if path.exists():
                rows.append({**read(path), 'gold': {k: g[k] for k in ['category', 'sub_category']}})
        all_rows[arm] = rows
        summary[arm] = {'completed': len(rows), 'errors': sum(bool(r['error_type']) for r in rows)}
        summary[arm]['tokens']={key:sum(r['usage'][key] for r in rows) for key in ['input_tokens','output_tokens','total_tokens','cached_input_tokens','reasoning_tokens','calls','reported_calls']}
        summary[arm]['tokens']['complete']=all(r['usage']['complete'] for r in rows) and bool(rows)
        summary[arm]['tokens']['mean_total_per_image']=summary[arm]['tokens']['total_tokens']/len(rows) if rows else None
        summary[arm]['tokens']['uncached_input_tokens']=summary[arm]['tokens']['input_tokens']-summary[arm]['tokens']['cached_input_tokens']
        if rows:
            for level, fn in [('major', lambda d: d['category']), ('joint', lambda d: (d['category'], d['sub_category']))]:
                # Use the whole dataset's supported labels even for a partial run.
                from collections import Counter
                labels = {fn(g) for g in gold}
                truth, pred = Counter(fn(r['gold']) for r in rows), Counter(fn(r['pred']) for r in rows)
                tp = Counter(fn(r['gold']) for r in rows if fn(r['gold']) == fn(r['pred']))
                summary[arm][level] = {'correct': sum(tp.values()), 'accuracy': sum(tp.values()) / len(rows),
                    'macro_f1': sum(2 * tp[k] / (truth[k] + pred[k]) if truth[k] + pred[k] else 0 for k in labels) / len(labels), 'supported_classes': len(labels)}
            summary[arm]['mean_seconds'] = sum(r['seconds'] for r in rows) / len(rows)
        write(OUT / (arm + '_results.json'), rows)
    summary['complete'] = all(summary[a]['completed'] == 245 for a in ARMS)
    summary['label_status']='candidate_needs_human_review'
    summary['interpretation']='Preliminary agreement with name/API-selected candidate labels, not final human-reviewed accuracy.'
    summary['usage_scope']='All photo-reading and classification calls. Server-reported totals, including cached tokens within input and reasoning within output. Unreported failed transport attempts are unknown.'
    write(OUT / 'comparison.json', summary)
    table = ''
    if all(all_rows.values()):
        for level, key, label in [('major', 'macro_f1', '대분류 MF1'), ('joint', 'macro_f1', '소분류 MF1'), ('major', 'accuracy', '대분류 정확도'), ('joint', 'accuracy', '대·소분류 동시 정확도')]:
            a, b = [summary[arm][level][key] for arm in ARMS]
            table += f'<tr><th>{label}</th><td>{a:.2%}</td><td>{b:.2%}</td><td>{100*(b-a):+.2f}%p</td></tr>'
    e = html.escape
    paired = {arm: {r['image_name']: r for r in rows} for arm, rows in all_rows.items()}
    cases = ''
    for g in gold:
        name = g['image_name']
        if not all(name in paired[a] for a in ARMS):
            continue
        a, b = [paired[arm][name] for arm in ARMS]
        if a['pred'] == b['pred'] == a['gold']:
            continue
        cases += f'<tr><td><img src="images/{e(name)}"><br>{e(name)}</td><td>{e(" > ".join(a["gold"].values()))}</td><td>{e(" > ".join(a["pred"].values()))}<br>{e(a["error_type"] or "")}</td><td>{e(" > ".join(b["pred"].values()))}<br>{e(b["error_type"] or "")}</td></tr>'
    page = f'''<!doctype html><html lang="ko"><meta charset="utf-8"><title>Sol/Luna 245장 성능 비교</title>
<style>body{{font:16px/1.6 system-ui,'Malgun Gothic';max-width:1200px;margin:30px auto;padding:16px}}td,th{{border:1px solid #ddd;padding:10px;text-align:left}}table{{border-collapse:collapse;width:100%}}img{{width:150px;height:120px;object-fit:contain}}pre{{white-space:pre-wrap}}</style>
<h1>Sol/Luna 기본·제안 모델 비교 · 245장</h1><p>모델: {e(summary['model'])}. 기본=카테고리 목록 기반 동시 분류, 제안=상세 규칙 기반 단계별 분류.</p><p>동일 사진·후보 라벨·추론 설정. API 물품명으로 선정한 검수 전 후보 라벨을 기준으로 한 예비 평가입니다. 확정 성능이 아닙니다.</p>
<p>완료: 기본 {summary['baseline']['completed']}/245, 제안 {summary['proposed']['completed']}/245 · 오류: 기본 {summary['baseline']['errors']}, 제안 {summary['proposed']['errors']}</p>
<table><tr><th>지표</th><th>기본 모델</th><th>제안 모델</th><th>차이</th></tr>{table}</table>
<h2>사진별 결과 비교</h2><table><tr><th>사진</th><th>정답</th><th>기본</th><th>제안</th></tr>{cases}</table>
<details><summary>평가 설정·지표</summary><pre>{e(json.dumps(summary,ensure_ascii=False,indent=2))}</pre></details></html>'''
    (OUT / 'comparison.html').write_text(page, encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


def run(workers, limit):
    prepare()
    config, classify = setup()
    public = public_settings(config)
    if (OUT / 'runtime.json').exists():
        assert read(OUT / 'runtime.json')['settings'] == public, 'Settings changed; use a new output directory'
    write(OUT / 'runtime.json', {'model': config['model'], 'settings': public, 'workers': workers,
          'started_utc': datetime.now(timezone.utc).isoformat()})
    gold = read(OUT / 'annotations.json')
    pending = [(i, g) for i, g in enumerate(gold) if any(not (OUT / arm / (g['image_name'] + '.json')).exists() for arm in ARMS)]
    if limit:
        pending = pending[:limit]
    print(json.dumps({'pending_pairs': len(pending), **public}), flush=True)

    def pair(i, g):
        errors = []
        for arm in (list(ARMS) if i % 2 == 0 else list(reversed(ARMS))):
            path = OUT / arm / (g['image_name'] + '.json')
            r = read(path) if path.exists() else classify(arm, g)
            if r['error_type'] or not r['usage']['complete']:
                errors.append({'arm': arm, 'error': r['error_type'] or 'IncompleteUsage', 'http_status': r['http_status']})
        return {'image': g['image_name'], 'errors': errors}

    # Prove both real paths work before scheduling the entire dataset.
    if pending:
        result = pair(*pending.pop(0))
        print(json.dumps({'smoke': result}, ensure_ascii=False), flush=True)
        if result['errors']:
            score()
            raise SystemExit('Initial pair failed. Fix API/configuration before the full evaluation.')
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, future in enumerate(as_completed([pool.submit(pair, i, g) for i, g in pending]), 1):
            print(json.dumps({'done_pairs_after_smoke': done, 'scheduled_after_smoke': len(pending), **future.result()}, ensure_ascii=False), flush=True)
    score()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'check', 'run', 'score'])
    parser.add_argument('--model', choices=['gpt-6-sol','gpt-6-luna'], required=True)
    parser.add_argument('--data', type=Path, help='Reviewed annotations.json, taxonomy.json and images directory')
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--limit', type=int, default=0)
    args = parser.parse_args()
    os.environ['EVAL_ACTIVE_MODEL'] = args.model
    DATA = args.data.resolve() if args.data else None
    OUT = args.out.resolve()
    if args.action == 'prepare':
        prepare()
        print('Prepared 245-photo Sol/Luna comparison.')
    elif args.action == 'check':
        config = settings()
        print(json.dumps({**public_settings(config), 'key_configured': bool(config['api_key'])}))
        if not config['api_key']:
            raise SystemExit('Missing OPENAI_API_KEY in lost_found/.env')
    elif args.action == 'run':
        run(args.workers, args.limit)
    else:
        score()

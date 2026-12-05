"""Joint major/minor classification using the taxonomy, MULTI_RULE and all SUB_HINTS."""
import argparse
from collections import Counter
import hashlib
import html
import importlib.util
import json
from pathlib import Path
import shutil
import subhint_prompt as HINT_SOURCE

ROOT = Path(__file__).resolve().parents[2]
BASE = Path(__file__).resolve().parent
DATA = ROOT / 'data/photos/new_test_reviewed'
MODEL = None
OUT = None
ENGINE_SOURCE = None
VARIANT = 'joint_subhints'


def configure(model):
    global MODEL, OUT, ENGINE_SOURCE
    assert model in ('gpt-6-luna', 'gpt-6-sol')
    MODEL = model
    short = model.removeprefix('gpt-6-')
    OUT = ROOT / ('runs/reviewed330_schema17_joint_subhints_' + short + '_low')
    ENGINE_SOURCE = BASE / ('joint_' + short + '_engine_snapshot.py')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def prepare():
    annotations, taxonomy = read(DATA / 'annotations.json'), read(DATA / 'taxonomy.json')
    assert len(annotations) == 330 and len(taxonomy) == 17 and sum(map(len, taxonomy.values())) == 86
    assert len({r['image_name'] for r in annotations}) == 330
    assert {r['image_name'] for r in annotations} == {p.name for p in (DATA / 'images').iterdir() if p.is_file()}
    for row in annotations:
        assert Path(row['image_name']).name == row['image_name']
        assert row['sub_category'] in taxonomy[row['category']]
        assert sha(DATA / 'images' / row['image_name']) == row['image_sha256']
    prompt = (json.dumps(taxonomy, ensure_ascii=False, indent=2) + '\n\n' + HINT_SOURCE.MULTI_RULE
              + '\n\n' + json.dumps({'SUB_HINTS': HINT_SOURCE.SUB_HINTS}, ensure_ascii=False, indent=2))
    sources = {'evaluator_snapshot.py': Path(__file__), 'engine_snapshot.py': ENGINE_SOURCE,
               'subhint_prompt.py': BASE / 'subhint_prompt.py',
               'major_schema17_categories_multi.py': BASE / 'major_schema17_categories_multi.py'}
    if (OUT / 'manifest.json').exists():
        manifest = read(OUT / 'manifest.json')
        for name, digest in manifest['hashes'].items():
            assert sha(OUT / name) == digest, name
        for name, source in sources.items():
            assert sha(source) == manifest['hashes'][name], name
        assert annotations == read(OUT / 'annotations.json') and taxonomy == read(OUT / 'taxonomy.json')
        assert read(OUT / 'prompts.json') == {VARIANT: prompt}
        return
    (OUT / VARIANT / 'predictions').mkdir(parents=True)
    for name in ['annotations.json', 'taxonomy.json']:
        shutil.copy2(DATA / name, OUT / name)
    for name, source in sources.items():
        shutil.copy2(source, OUT / name)
    write(OUT / 'prompts.json', {VARIANT: prompt})
    (OUT / '프롬프트.txt').write_text(prompt + '\n', encoding='utf-8')
    names = ['annotations.json', 'taxonomy.json', *sources, 'prompts.json', '프롬프트.txt']
    write(OUT / 'manifest.json', {
        'items': 330, 'majors': 17, 'minor_pairs': 86, 'model': MODEL,
        'reasoning_effort': 'low', 'temperature': None, 'scope': 'major and minor jointly',
        'prompt_components': ['full major-to-minor taxonomy dictionary', 'exact MULTI_RULE', 'all existing SUB_HINTS entries'],
        'multi_rule': True, 'sub_hints': True, 'reviewer': False, 'separate_captioner': False,
        'output_fields': ['category', 'sub_category', 'reason'],
        'invalid_pair_handling': 'Recorded without repair or extra model calls; wrong for joint score.',
        'macro_f1': 'Report both all schema labels and labels with gold support. Minor classes are major/minor pairs.',
        'evaluation_role': 'Development data, one run; not an untouched holdout.',
        'hashes': {name: sha(OUT / name) for name in names},
    })
    print(json.dumps({'prepared': 330, 'majors': 17, 'minor_pairs': 86}), flush=True)


def metrics(golds, predicted, labels):
    gold_counts, pred_counts = Counter(golds), Counter(predicted)
    pairs = Counter(zip(golds, predicted))
    per = []
    for label in labels:
        tp, support, p = pairs[label, label], gold_counts[label], pred_counts[label]
        per.append({'label': label, 'support': support, 'predicted': p, 'correct': tp,
                    'f1': 2 * tp / (support + p) if support + p else 0})
    supported = [r for r in per if r['support']]
    observed = [r for r in per if r['support'] or r['predicted']]
    correct = sum(a == b for a, b in zip(golds, predicted))
    return {'n': len(golds), 'correct': correct, 'accuracy': correct / len(golds),
            'macro_f1_all_schema': sum(r['f1'] for r in per) / len(per),
            'macro_f1_gold_supported': sum(r['f1'] for r in supported) / len(supported),
            'macro_f1_observed': sum(r['f1'] for r in observed) / len(observed),
            'schema_classes': len(per), 'gold_supported_classes': len(supported), 'per_category': per}


def score():
    taxonomy, annotations = read(OUT / 'taxonomy.json'), read(OUT / 'annotations.json')
    rows = []
    for gold in annotations:
        path = OUT / VARIANT / 'predictions' / (gold['image_name'] + '.json')
        if path.exists():
            rows.append({**read(path), 'gold': gold['category'], 'gold_sub_category': gold['sub_category']})
    assert rows
    majors = list(taxonomy)
    minors = [(c, s) for c, values in taxonomy.items() for s in values]
    major = metrics([r['gold'] for r in rows], [r['category'] for r in rows], majors)
    minor = metrics([(r['gold'], r['gold_sub_category']) for r in rows],
                    [(r['category'], r['sub_category']) for r in rows], minors)
    summary = {'expected': 330, 'completed': len(rows), 'complete': len(rows) == 330,
               'model': MODEL, 'reasoning_effort': 'low', 'temperature': None,
               'major': major, 'joint_minor': minor,
               'errors': sum(r['error_type'] is not None for r in rows),
               'nulls': sum(r['category'] is None or r['sub_category'] is None for r in rows),
               'invalid_pairs': sum(not r['valid_pair'] and r['error_type'] is None for r in rows)}
    write(OUT / 'results.json', rows)
    write(OUT / 'summary.json', summary)
    wrong = [r for r in rows if (r['category'], r['sub_category']) != (r['gold'], r['gold_sub_category'])]
    write(OUT / 'misclassifications.json', wrong)
    for name, labels, golds, preds in [
        ('major', majors, [r['gold'] for r in rows], [r['category'] for r in rows]),
        ('minor', minors, [(r['gold'], r['gold_sub_category']) for r in rows], [(r['category'], r['sub_category']) for r in rows]),
    ]:
        counts = Counter(zip(golds, preds))
        write(OUT / (name + '_confusion_matrix.json'), {'labels': labels, 'rows': 'gold', 'columns': 'prediction',
              'counts': [[counts[a, b] for b in labels] for a in labels],
              'out_of_schema_predictions': sum(p not in labels for p in preds)})
    lines = [f'{MODEL} / low / 330장 / 대·소분류 동시 선택 / 전체 카테고리 + MULTI_RULE + SUB_HINTS',
             '기존 MULTI_RULE 원문과 SUB_HINTS 전체 13개 항목 사용. 검토기·공고 설명문 없음.',
             f"대분류: {major['correct']}/{major['n']} ACC {major['accuracy']:.2%} MF1(17개) {major['macro_f1_all_schema']:.2%}",
             f"대·소 모두 정답: {minor['correct']}/{minor['n']} ACC {minor['accuracy']:.2%} MF1(86개 쌍) {minor['macro_f1_all_schema']:.2%}",
             f"소분류 MF1(정답에 등장한 {minor['gold_supported_classes']}개 쌍): {minor['macro_f1_gold_supported']:.2%}",
             f"호출 오류 {summary['errors']} / null {summary['nulls']} / 잘못된 대·소 조합 {summary['invalid_pairs']}",
             '동일 개발 데이터에서 1회 평가. 이전 대분류 전용 실행과는 프롬프트와 출력 구조가 함께 다릅니다.']
    (OUT / '결과요약.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    e = lambda x: html.escape(str(x))
    table = ''.join('<tr>' + ''.join('<td>' + e(r[k]) + '</td>' for k in ['image_name', 'gold', 'gold_sub_category', 'category', 'sub_category', 'reason']) + '</tr>' for r in wrong)
    page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>SUB_HINTS 대·소 동시 분류 평가</title><style>body{font:16px/1.6 system-ui;margin:32px}table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:8px}pre{white-space:pre-wrap}</style><h1>카테고리 + MULTI_RULE + SUB_HINTS · 대·소 동시 분류</h1><pre>' + e('\n'.join(lines)) + '</pre><h2>오분류</h2><table><tr><th>사진</th><th>정답 대분류</th><th>정답 소분류</th><th>예측 대분류</th><th>예측 소분류</th><th>근거</th></tr>' + table + '</table></html>'
    (OUT / '결과리포트.html').write_text(page, encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k not in ['major', 'joint_minor']} | {
        'major_correct': major['correct'], 'major_acc': major['accuracy'], 'major_mf1': major['macro_f1_all_schema'],
        'joint_correct': minor['correct'], 'joint_acc': minor['accuracy'], 'minor_mf1_86': minor['macro_f1_all_schema'],
        'minor_mf1_supported': minor['macro_f1_gold_supported']}, ensure_ascii=False), flush=True)


def load_engine():
    spec = importlib.util.spec_from_file_location('joint_luna_engine', OUT / 'engine_snapshot.py')
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    engine.ROOT, engine.OUT, engine.DATA, engine.VARIANTS = ROOT.parent, OUT, DATA, (VARIANT,)
    engine.prepare, engine.score = prepare, score
    return engine


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'run', 'score'])
    parser.add_argument('--workers', type=int, default=3)
    parser.add_argument('--model', choices=['gpt-6-luna', 'gpt-6-sol'], required=True)
    args = parser.parse_args()
    configure(args.model)
    prepare()
    if args.action == 'run':
        load_engine().run(args.workers)
    elif args.action == 'score':
        score()

"""Validate and rebuild the current eight-condition evaluation comparison."""
from collections import Counter
import hashlib
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / 'runs'
OUT = RUNS / 'schema17_sol_luna_comparison_20261204'
CONFIGS = [
    ('Luna', '대→소 순차 / 카테고리만', 'hierarchical_categories_only_luna_low', 'Luna 순차/카테고리만'),
    ('Luna', '대→소 순차 / 카테고리 + 조건', 'hierarchical_subhints_luna_low', 'Luna 순차/카테고리 + 조건'),
    ('Luna', '대·소 동시 / 카테고리만', 'joint_categories_only_luna_low', 'Luna 동시/카테고리만'),
    ('Luna', '대·소 동시 / 카테고리 + 조건', 'joint_subhints_luna_low', 'Luna 동시/카테고리 + 조건'),
    ('Sol', '대→소 순차 / 카테고리만', 'hierarchical_categories_only_sol_low', 'Sol 순차/카테고리만'),
    ('Sol', '대→소 순차 / 카테고리 + 조건', 'hierarchical_subhints_sol_low', 'Sol 순차/카테고리 + 조건'),
    ('Sol', '대·소 동시 / 카테고리만', 'joint_categories_only_sol_low', 'Sol 동시/카테고리만'),
    ('Sol', '대·소 동시 / 카테고리 + 조건', 'joint_subhints_sol_low', 'Sol 동시/카테고리 + 조건'),
]


def read(p):
    return json.loads(p.read_text(encoding='utf-8'))


def write(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def measure(rows, taxonomy, pair):
    labels = [(c, s) for c, ss in taxonomy.items() for s in ss] if pair else list(taxonomy)
    golds = [(r['gold'], r['gold_sub_category']) if pair else r['gold'] for r in rows]
    preds = [(r['category'], r['sub_category']) if pair else r['category'] for r in rows]
    gc, pc, counts = Counter(golds), Counter(preds), Counter(zip(golds, preds))
    details = {c: {'support': gc[c], 'predicted': pc[c], 'correct': counts[c, c],
                  'recall': counts[c, c] / gc[c] if gc[c] else None,
                  'f1': 2 * counts[c, c] / (gc[c] + pc[c]) if gc[c] + pc[c] else 0} for c in labels}
    correct = sum(a == b for a, b in zip(golds, preds))
    return {'correct': correct, 'accuracy': correct / len(rows),
            'macro_f1_supported': sum(details[c]['f1'] for c in gc) / len(gc),
            'macro_f1_all_schema': sum(d['f1'] for d in details.values()) / len(labels),
            'supported_classes': len(gc), 'schema_classes': len(labels)}, details


def table(headers, rows):
    e = lambda v: html.escape(str(v))
    return '<div style="overflow:auto"><table><thead><tr>' + ''.join('<th>' + e(h) + '</th>' for h in headers) + '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>' + e(v) + '</td>' for v in row) + '</tr>' for row in rows) + '</tbody></table></div>'


def audit_execution(taxonomy, gold):
    """Check saved execution evidence without making any model calls."""
    dump = lambda obj: json.dumps(obj, ensure_ascii=False, indent=2)
    digest = lambda text: hashlib.sha256(text.encode()).hexdigest()
    reference = read(RUNS / 'reviewed330_schema17_joint_subhints_luna_low/prompts.json')['joint_subhints']
    categories, rule, hints_text = reference.split('\n\n')
    assert categories == dump(taxonomy)
    hints = json.loads(hints_text)['SUB_HINTS']
    assert len(hints) == 13
    gold_by_name = {r['image_name']: r for r in gold}
    prompt_sets, records = {}, []

    def check_runtime(folder, model):
        paths = list(folder.glob('runtime_*.json'))
        assert paths, folder
        runtimes = [read(p) for p in paths]
        for r in runtimes:
            params = r['request_parameters']
            assert params['model'] == model and params['reasoning_effort'] == 'low'
            assert 'temperature' not in params
        return sorted({r['workers'] for r in runtimes})

    def check_hashes(folder):
        manifest = read(folder / 'manifest.json')
        for name, expected in manifest['hashes'].items():
            assert sha(folder / name) == expected, (folder.name, name)
        return manifest

    for model, method, suffix, _ in CONFIGS:
        folder = RUNS / ('reviewed330_schema17_' + suffix)
        model_id = 'gpt-6-' + model.lower()
        manifest = check_hashes(folder)
        assert manifest['model'] == model_id and manifest['reasoning_effort'] == 'low'
        assert manifest['temperature'] is None and manifest['reviewer'] is False
        assert manifest['separate_captioner'] is False
        workers = check_runtime(folder, model_id)
        sequential, conditioned = suffix.startswith('hierarchical'), 'subhints' in suffix
        major = dump({'category': list(taxonomy)})
        minor = {c: dump({c: ss}) for c, ss in taxonomy.items()}
        joint = dump(taxonomy)
        if conditioned:
            major += '\n\n' + rule + '\n\n' + hints_text
            joint += '\n\n' + rule + '\n\n' + hints_text
            for c in minor:
                minor[c] += '\n\n' + rule
                if c in hints:
                    minor[c] += '\n\n' + dump({'SUB_HINTS': {c: hints[c]}})
        if sequential:
            if conditioned:
                assert read(folder / 'minor_prompts.json') == minor
                assert (folder / '대분류_프롬프트.txt').read_text(encoding='utf-8') == major + '\n'
                source = Path(manifest['major_source'])
                source_manifest = check_hashes(source)
                assert read(folder / 'major_manifest.json') == source_manifest
                assert read(source / 'annotations.json') == gold
                assert read(source / 'taxonomy.json') == taxonomy
                assert read(source / 'prompts.json') == {'categories_multi_subhints': major}
                assert read(folder / 'major_predictions.json') == read(source / 'results.json')
                major_rows = read(folder / 'major_predictions.json')
                check_runtime(source, model_id)
            else:
                assert read(folder / 'prompts.json') == {'major': major, 'minor': minor}
                major_rows = [read(p) for p in (folder / 'major_predictions').glob('*.json')]
            assert len(major_rows) == 330
            major_map = {r['image_name']: r for r in major_rows}
            assert set(major_map) == set(gold_by_name)
            for name, prior in major_map.items():
                assert prior['model'] == model_id and prior['error_type'] is None
                assert prior['reasoning_effort_requested'] == 'low'
                assert prior['image_sha256'] == gold_by_name[name]['image_sha256']
                if conditioned:
                    raw = read(source / 'categories_multi_subhints/predictions' / (name + '.json'))
                    assert all(prior[k] == v for k, v in raw.items())
                else:
                    assert prior['prompt_sha256'] == digest(major)
            saved = {'major': major, 'minor': minor}
            predictions = folder / 'predictions'
        else:
            variant = 'joint_subhints' if conditioned else 'joint_categories_only'
            assert read(folder / 'prompts.json') == {variant: joint}
            saved = {'joint': joint}
            predictions = folder / variant / 'predictions'
        assert len(list(predictions.glob('*.json'))) == 330
        for row in read(folder / 'results.json'):
            raw = read(predictions / (row['image_name'] + '.json'))
            assert all(row[k] == v for k, v in raw.items())
            assert raw['reasoning_effort_requested'] == 'low'
            assert raw['usage']['input_tokens'] > 0
            if sequential:
                prior = major_map[row['image_name']]
                assert row['category'] == prior['category']
                key = 'minor_prompt_sha256' if conditioned else 'prompt_sha256'
                assert row[key] == digest(minor[prior['category']])
        prompt_sets[model, sequential, conditioned] = saved
        records.append({'model': model, 'method': method, 'saved_predictions_verified': 330,
                        'major_predictions_verified': 330 if sequential else None,
                        'major_reused': sequential and conditioned, 'workers': workers,
                        'prompt_sha256': {k: digest(v) if isinstance(v, str) else
                                          {c: digest(p) for c, p in v.items()} for k, v in saved.items()}})
    for sequential in (False, True):
        for conditioned in (False, True):
            assert prompt_sets['Luna', sequential, conditioned] == prompt_sets['Sol', sequential, conditioned]
    # Joint inference code is identical across models except for model selection.
    for variant in ('categories_only', 'subhints'):
        engines = [(RUNS / f'reviewed330_schema17_joint_{variant}_{model}_low/engine_snapshot.py')
                   .read_text(encoding='utf-8').replace('gpt-6-' + model, 'MODEL') for model in ('luna', 'sol')]
        assert engines[0] == engines[1]
    return {'passed': True, 'scope': 'Saved artifacts and code; no API rerun or raw HTTP trace',
            'same_prompt_across_models_in_all_four_settings': True,
            'same_rule_and_hint_text_across_architectures': True,
            'records': records}


def main():
    data = ROOT / 'data/photos/new_test_reviewed'
    gold, taxonomy = read(data / 'annotations.json'), read(data / 'taxonomy.json')
    for g in gold:
        assert sha(data / 'images' / g['image_name']) == g['image_sha256']
    audit = audit_execution(taxonomy, gold)
    results, stats, maps = [], {}, {}
    for model, method, suffix, label in CONFIGS:
        folder = RUNS / ('reviewed330_schema17_' + suffix)
        assert read(folder / 'annotations.json') == gold and read(folder / 'taxonomy.json') == taxonomy
        manifest = read(folder / 'manifest.json')
        for name, digest in manifest['hashes'].items():
            assert sha(folder / name) == digest, (suffix, name)
        rows, summary = read(folder / 'results.json'), read(folder / 'summary.json')
        mapping = {r['image_name']: r for r in rows}
        assert len(rows) == len(mapping) == 330 and summary['complete']
        for g in gold:
            r = mapping[g['image_name']]
            assert (r['gold'], r['gold_sub_category']) == (g['category'], g['sub_category'])
            assert r['image_sha256'] == g['image_sha256']
            assert r['model'] == 'gpt-6-' + model.lower() and r['error_type'] is None
            assert r['category'] in taxonomy
            assert r['sub_category'] in {s for ss in taxonomy.values() for s in ss}
        invalid_pairs = sum(r['sub_category'] not in taxonomy[r['category']] for r in rows)
        assert invalid_pairs == summary['invalid_pairs']
        if suffix.startswith('joint_subhints'):
            prompt = read(folder / 'prompts.json')['joint_subhints']
            categories, rule, hints = prompt.split('\n\n')
            assert json.loads(categories) == taxonomy
            assert '가장 가치가 높은 하나' in rule
            assert len(json.loads(hints)['SUB_HINTS']) == 13
            old = RUNS / ('reviewed330_schema17_joint_categories_only_' + model.lower() + '_low')
            assert (folder / 'engine_snapshot.py').read_bytes() == (old / 'engine_snapshot.py').read_bytes()
        if suffix.startswith('hierarchical_categories_only'):
            prompts = read(folder / 'prompts.json')
            assert prompts['major'] == json.dumps({'category': list(taxonomy)}, ensure_ascii=False, indent=2)
            assert prompts['minor'] == {c: json.dumps({c: ss}, ensure_ascii=False, indent=2) for c, ss in taxonomy.items()}
            assert len(list((folder / 'major_predictions').glob('*.json'))) == 330
            for r in rows:
                prior = read(folder / 'major_predictions' / (r['image_name'] + '.json'))
                assert prior['category'] == r['category'] and prior['error_type'] is None
                assert prior['model'] == r['model'] and prior['image_sha256'] == r['image_sha256']
                assert prior['prompt_sha256'] == hashlib.sha256(prompts['major'].encode()).hexdigest()
                assert r['prompt_sha256'] == hashlib.sha256(prompts['minor'][r['category']].encode()).hexdigest()
        entry = {'model': model, 'method': method, 'path': str(folder), 'errors': summary['errors'], 'nulls': summary['nulls'], 'invalid_pairs': invalid_pairs}
        for name, pair in [('major', False), ('minor', True)]:
            metric, detail = measure(rows, taxonomy, pair)
            recorded = summary['joint_minor' if pair else 'major']
            assert metric['correct'] == recorded['correct']
            assert abs(metric['macro_f1_supported'] - recorded['macro_f1_gold_supported']) < 1e-12
            assert abs(metric['macro_f1_all_schema'] - recorded['macro_f1_all_schema']) < 1e-12
            entry[name] = metric
            if pair:
                stats[label] = detail
        if 'minor_given_correct_major' in summary:
            entry['conditional_minor'] = summary['minor_given_correct_major']
        results.append(entry)
        maps[label] = mapping
        if suffix.startswith(('hierarchical_categories_only', 'joint_subhints')):
            write(folder / 'validation.json', {'complete': True, 'images': 330, 'same_data_verified': True,
                  'prompt_variant': suffix, 'snapshot_hashes_verified': True,
                  'independent_metrics_verified': True, 'errors': 0, 'nulls': 0, 'invalid_pairs': invalid_pairs})
    paired = {}
    for left, right in [('Luna 동시/카테고리만', 'Luna 순차/카테고리만'), ('Sol 동시/카테고리만', 'Sol 순차/카테고리만'),
                        ('Luna 순차/카테고리만', 'Sol 순차/카테고리만'),
                        ('Luna 동시/카테고리만', 'Luna 동시/카테고리 + 조건'), ('Sol 동시/카테고리만', 'Sol 동시/카테고리 + 조건'),
                        ('Luna 동시/카테고리 + 조건', 'Luna 순차/카테고리 + 조건'), ('Sol 동시/카테고리 + 조건', 'Sol 순차/카테고리 + 조건')]:
        a, b = maps[left], maps[right]
        hit = lambda r: (r['category'], r['sub_category']) == (r['gold'], r['gold_sub_category'])
        paired[left + ' → ' + right] = {'fixed': sum(not hit(a[n]) and hit(b[n]) for n in a),
                                       'regressed': sum(hit(a[n]) and not hit(b[n]) for n in a)}
    write(OUT / 'comparison.json', {'items': 330, 'majors': 17, 'minor_pairs': 86,
          'reasoning_effort': 'low', 'temperature': 'omitted', 'prompt_names': ['카테고리만', '카테고리 + 조건'], 'condition_definition': 'MULTI_RULE + SUB_HINTS', 'results': results, 'paired_joint': paired})
    audit['same_images_labels_and_snapshot_hashes_verified'] = True
    audit['metrics_recomputed_from_2640_predictions'] = True
    audit['invalid_pairs'] = {r['model'] + ' / ' + r['method']: r['invalid_pairs'] for r in results}
    write(OUT / '실행검증.json', audit)
    headers = ['모델', '방식', '프롬프트', '대분류 정답', '대분류 ACC', '대분류 MF1(17)', '대·소 정답', '대·소 ACC', '소분류 MF1(70)', '소분류 MF1(86)']
    values = []
    for r in results:
        a, b = r['major'], r['minor']
        values.append([r['model'], *r['method'].split(' / '), f"{a['correct']}/330", f"{a['accuracy']:.2%}", f"{a['macro_f1_supported']:.2%}",
                       f"{b['correct']}/330", f"{b['accuracy']:.2%}", f"{b['macro_f1_supported']:.2%}", f"{b['macro_f1_all_schema']:.2%}"])
    notes = '조건은 MULTI_RULE(대표 물품 선택 규칙) + SUB_HINTS(분류별 힌트)를 뜻합니다. 동일 330장·17개 대분류·86개 소분류. 소분류 정답은 대·소가 모두 일치해야 합니다. MF1(70)은 정답에 등장한 70개 쌍, MF1(86)은 전체 분류표 기준입니다. 표본도 예측도 없는 분류의 F1은 0으로 계산했습니다. 조건이 있는 순차 2개 조건은 각 기존 대분류 예측을 고정 재사용하고 소분류를 추가했습니다. 카테고리만 사용하는 순차 두 조건은 대분류와 소분류 모두 새로 호출했습니다. 모든 조건에서 사진을 각 호출에 직접 입력하며 검토기는 없습니다. 같은 개발 데이터에서 설정별 1회 평가입니다.'
    notes += ' 대·소 조합 불일치는 수정 없이 최종 오답으로 처리했습니다. ' + ' / '.join(r['model'] + ' ' + r['method'] + ': ' + str(r['invalid_pairs']) + '건' for r in results if r['invalid_pairs'])
    method = 'API reasoning effort는 low로 통일하고 temperature는 미지정했습니다. 모델별 최적 추론 설정이나 동일 실제 연산량을 의미하지 않습니다. 반복 실행 안정성과 독립 검증셋 성능은 미측정입니다. 동시/순차 방식은 단계별 후보 범위와 호출 수가 다르므로 비용·지연도 함께 고려해야 합니다.'
    style = '<style>body{font:15px/1.7 system-ui;margin:30px}table{border-collapse:collapse}th,td{border:1px solid #ddd;padding:8px}th{background:#eef2f7}p{max-width:1200px}input{padding:10px;width:350px;margin:10px}</style>'
    page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>Sol·Luna 전체 비교</title>' + style + '<h1>Sol·Luna 전체 비교 · 330장</h1>' + table(headers, values) + '<p><a href="실행검증.html">실행·프롬프트 검증 결과</a></p><p>' + html.escape(notes) + '</p><p>' + html.escape(method) + '</p><p><a href="소분류전체비교.html">소분류 86개 상세 비교</a> · <a href="https://developers.openai.com/api/docs/guides/deployment-checklist">API 설정 안내</a></p></html>'
    audit_notes = [
        '8개 실험의 사진 330장, 정답 라벨, 저장된 코드·프롬프트 해시를 대조했습니다.',
        '예측 2,640건을 원본 예측 파일과 대조하고 ACC·MF1을 다시 계산했습니다. 기존 점수와 일치합니다.',
        '같은 방식·조건의 Luna/Sol 프롬프트는 문자열까지 동일합니다. 순차에서는 단계별로 비교했습니다.',
        '카테고리 + 조건은 MULTI_RULE + SUB_HINTS입니다. 조건 문구는 동시·순차에서 동일합니다.',
        '동시: 전체 대·소 목록 + 전체 조건. 순차 대분류: 대분류 이름 + 전체 조건. 순차 소분류: 예측 대분류의 소분류 목록 + MULTI_RULE + 해당 힌트(있는 경우).',
        '모든 실행 기록은 reasoning_effort=low이며 temperature는 요청 설정에 없습니다. 검토기·별도 사진 설명 생성기는 없습니다.',
        '조건 포함 순차 2개 실험은 같은 모델·조건의 기존 대분류 예측을 재사용했습니다. 소분류는 예측 대분류에 따라 호출됐으며 정답 대분류로 분기하지 않았습니다.',
        'Luna 동시 카테고리 + 조건의 조합 불일치 2건은 수정하지 않고 최종 오답으로 계산했습니다. 전체 API 오류·null은 0건입니다.',
        '병렬 작업 수는 실행에 따라 3 또는 6으로 다릅니다. 동일 지연 시간 조건의 비교는 아닙니다.',
        '저장된 실행 기록·코드·프롬프트 검증이며 API 재실행이나 원본 HTTP 요청 추적 검증은 아닙니다. 정답 라벨의 의미적 정확성·반복 실행 안정성을 입증하지 않습니다.',
    ]
    audit_page = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>실행·프롬프트 검증</title>' + style + '<h1>8개 실험 실행·프롬프트 검증</h1>' + ''.join('<p>' + html.escape(n) + '</p>' for n in audit_notes) + '<p><a href="전체비교.html">전체 결과표</a> · <a href="실행검증.json">검증 상세·프롬프트 SHA-256</a></p></html>'
    (OUT / '실행검증.html').write_text(audit_page, encoding='utf-8')
    (OUT / '전체비교.html').write_text(page, encoding='utf-8')
    (OUT / '전체비교.txt').write_text('\n'.join([' | '.join(headers)] + [' | '.join(v) for v in values]) + '\n\n' + notes + '\n\n' + method, encoding='utf-8')
    subheaders = ['대분류', '소분류', '사진 수']
    for *_, label in CONFIGS:
        subheaders += [label + ' 정답', label + ' F1']
    subrows, detailed = [], []
    for c, minors in taxonomy.items():
        for s in minors:
            support = stats[CONFIGS[0][3]][c, s]['support']
            vals, item = [c, s, support], {'major': c, 'minor': s, 'support': support, 'results': {}}
            for *_, label in CONFIGS:
                d = stats[label][c, s]
                vals += [f"{d['correct']}/{support}", f"{d['f1']:.2%}"]
                item['results'][label] = d
            subrows.append(vals)
            detailed.append(item)
    subpage = '<!doctype html><html lang="ko"><meta charset="utf-8"><title>소분류 전체 비교</title>' + style + '<h1>소분류 86개 · 8가지 설정 비교</h1><p>대·소가 모두 맞아야 정답입니다. 0/0은 평가 표본이 없는 분류입니다.</p><input id="filter" aria-label="분류 검색" placeholder="대분류·소분류 검색">' + table(subheaders, subrows) + '<script>document.getElementById("filter").addEventListener("input",e=>{const q=e.target.value.toLowerCase();document.querySelectorAll("tbody tr").forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q));});</script></html>'
    (OUT / '소분류전체비교.html').write_text(subpage, encoding='utf-8')
    write(OUT / '소분류전체비교.json', detailed)
    print(json.dumps({'table': values, 'paired': paired, 'conditional': {r['model'] + ' / ' + r['method']: r['conditional_minor'] for r in results if 'conditional_minor' in r}}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

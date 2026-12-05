"""Score paired saved predictions before final verification, without API calls.

python -m eval.compare_without_verification --joint-results PATH \
    --hierarchical-results PATH --output comparison.json
Inputs are the complete per-arm records from the paired architecture evaluation.
The hierarchical specialist's bounded major-mismatch routing is retained.
"""
import argparse
import json
from collections import Counter
from pathlib import Path


def index_rows(rows):
    indexed = {}
    for row in rows:
        name = row['image_name']
        if name in indexed:
            raise ValueError('Duplicate image in evaluation')
        if row.get('error_type') or not row.get('verification_trace'):
            raise ValueError('Missing successful pre-verification prediction')
        indexed[name] = row
    if not indexed:
        raise ValueError('Empty evaluation')
    return indexed


def metrics(truth, predictions):
    labels = sorted(set(truth))
    counts = Counter(zip(truth, predictions))
    actual, predicted = Counter(truth), Counter(predictions)
    correct = sum(counts[c, c] for c in labels)
    return {'correct': correct, 'items': len(truth), 'classes': len(labels),
            'accuracy': correct / len(truth),
            'macro_f1': sum(2 * counts[c, c] / (actual[c] + predicted[c])
                            for c in labels) / len(labels)}


def compare(joint_rows, hierarchical_rows):
    arms = {'joint': index_rows(joint_rows), 'hierarchical': index_rows(hierarchical_rows)}
    names = sorted(arms['joint'])
    if set(names) != set(arms['hierarchical']):
        raise ValueError('Evaluation images differ between arms')
    for name in names:
        a, b = (arms[k][name] for k in arms)
        if a['image_sha256'] != b['image_sha256'] or a['gold'] != b['gold']:
            raise ValueError('Image hash or gold label differs between arms')
    result = {'items': len(names), 'final_verifier': False, 'fresh_inference': False,
              'method': 'Saved predictions at first final-verifier entry; specialist major-mismatch routing retained. No new inference. Macro F1 over gold-supported classes.'}
    for arm, indexed in arms.items():
        truth = [indexed[n]['gold'] for n in names]
        pred = [indexed[n]['verification_trace'][0]['prediction_before'] for n in names]
        result[arm] = {}
        for level in ['major', 'joint']:
            label = (lambda d: d['category']) if level == 'major' else (
                lambda d: (d['category'], d['sub_category']))
            result[arm][level] = metrics([label(d) for d in truth], [label(d) for d in pred])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--joint-results', type=Path, required=True)
    parser.add_argument('--hierarchical-results', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = compare(json.loads(args.joint_results.read_text(encoding='utf-8')),
                     json.loads(args.hierarchical_results.read_text(encoding='utf-8')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

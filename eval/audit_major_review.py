"""Audit the frozen 200-image major-review experiment, without model calls."""
import argparse
from collections import Counter
import json
from pathlib import Path
from eval.compare_without_verification import metrics


def audit(output, reference):
    read=lambda path:json.loads(path.read_text(encoding='utf-8'))
    result=read(output/'metrics.json')
    if not result['complete'] or result['errors']:
        raise ValueError('A complete successful experiment is required')
    rows=read(output/'results.json')
    baseline=read(reference/'hierarchical_results.json')
    indexed={r['image_name']:r for r in baseline}
    if len(rows)!=200 or len({r['image_name'] for r in rows})!=200:
        raise ValueError('Expected exactly 200 distinct items')
    transitions=Counter();calls=Counter();stopped=[];initial=[];baseline_calls=0
    for row in rows:
        old=indexed[row['image_name']]
        assert row['gold']==old['gold'] and row['image_sha256']==old['image_sha256']
        assert 0<=row['revision_count']<=1
        trace=row['trace'];stages=[t['stage'] for t in trace]
        assert stages.count('major')<=2 and stages.count('major_review')<=2 and stages.count('minor')<=1
        assert stages[0:2]==['major','major_review']
        calls.update(stages)
        baseline_calls+=2*(1+old['verification_trace'][0]['revision_count_before'])
        first=trace[0]['category'];final=row['pred']['category'];gold=row['gold']['category']
        initial.append(first)
        if first!=final:
            transitions['wrong_to_correct' if first!=gold and final==gold else 'correct_to_wrong' if first==gold else 'wrong_to_wrong']+=1
        if row['classification_status']=='review_required':
            assert 'minor' not in stages and row['pred']['sub_category']==''
            stopped.append(row['image_name'])
        else:
            assert stages[-1]=='minor' and trace[-2]['decision']=='accept'
        for t in trace:
            if t['stage']=='major_review':assert t['revision_count']<=1
    for level in ['major','joint']:
        label=(lambda d:d['category']) if level=='major' else (lambda d:(d['category'],d['sub_category']))
        independently=metrics([label(r['gold']) for r in rows],[label(r['pred']) for r in rows])
        for k in ['accuracy','macro_f1']:assert abs(independently[k]-result[level][k])<1e-12
    automatic_major=metrics([r['gold']['category'] for r in rows],
                            [r['pred']['category'] if r['classification_status']=='major_verified' else '' for r in rows])
    report={'items':200,'independent_metrics_match':True,'loop_and_role_checks_passed':True,
            'fully_classified':200-len(stopped),'stopped_for_human_review':len(stopped),
            'major_candidate_before_review':metrics([r['gold']['category'] for r in rows],initial),
            'major_candidate_after_review':result['major'],
            'major_decision_abstentions_count_as_wrong':automatic_major,
            'major_category_changes':dict(transitions),'new_classification_model_calls':dict(calls),
            'baseline_no_final_verifier_classification_model_calls':baseline_calls,
            'call_scope':'Excludes shared photo description and network transport retries. Baseline calls counted up to first final-verifier entry.',
            'sub_category':result['joint'],
            'baseline':{arm:{level:{k:result['baseline'][arm][level][k] for k in ['accuracy','macro_f1']}
                             for level in ['major','joint']} for arm in ['joint','hierarchical']},
            'comparison_note':'Same images, frozen gold, photo descriptions and model. Fresh routing and changed specialist prompts; one run, not a pure verifier-only causal estimate.'}
    (output/'audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--reference-root',type=Path,required=True)
    args=p.parse_args();audit(args.output,args.reference_root)

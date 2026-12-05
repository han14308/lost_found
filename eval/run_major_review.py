"""Fresh inference for the experimental major-review pipeline on a frozen set.

Reuses the baseline's shared photo descriptions so only classification changes.
No DB writes, publication or disclosure calls. Original-image API authorization
must be obtained separately before running on real photos.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time

from eval.compare_without_verification import metrics


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8'))
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def score(output, reference):
    gold=read(output/'annotations.json')
    rows=[{**read(output/'predictions'/(g['image_name']+'.json')),'gold':{'category':g['category'],'sub_category':g['sub_category']}}
          for g in gold if (output/'predictions'/(g['image_name']+'.json')).exists()]
    result={'expected':len(gold),'completed':len(rows),'complete':len(rows)==len(gold),
            'errors':sum(bool(r['error_type']) for r in rows),'fresh_classification':True,
            'shared_baseline_photo_description':True,'statuses':dict(Counter(r['classification_status'] for r in rows)),
            'retry_counts':dict(Counter(r['revision_count'] for r in rows)),
            'metric_policy':'Gold-supported classes. Stopped reviews keep the proposed major, but minor is blank and counts as wrong. Errors count as wrong.'}
    if rows:
        for level in ['major','joint']:
            label=(lambda d:d['category']) if level=='major' else (lambda d:(d['category'],d['sub_category']))
            result[level]=metrics([label(r['gold']) for r in rows],[label(r['pred']) for r in rows])
        result['mean_classification_seconds']=sum(r['seconds'] for r in rows)/len(rows)
    old=read(reference/'comparison_without_verification.json')
    result['baseline']={a:{l:old[a][l] for l in ['major','joint']} for a in ['joint','hierarchical']}
    write(output/'results.json',rows);write(output/'metrics.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='baseline'},ensure_ascii=False),flush=True)


def run(args):
    root=Path(__file__).resolve().parents[1]
    output=args.output.resolve();reference=args.reference_root.resolve();images=args.image_root.resolve()
    output.mkdir(parents=True,exist_ok=True)
    if not (output/'manifest.json').exists():
        (output/'predictions').mkdir()
        hashes={}
        for package in ['agents','mcp_server','ocr']:
            dest=output/'code_snapshot'/package;dest.mkdir(parents=True)
            for source in (root/package).glob('*.py'):
                shutil.copy2(source,dest/source.name);hashes[f'{package}/{source.name}']=sha(dest/source.name)
        shutil.copy2(reference/'annotations.json',output/'annotations.json')
        shutil.copy2(Path(__file__),output/'code_snapshot/run_major_review.py')
        write(output/'manifest.json',{'created_utc':datetime.now(timezone.utc).isoformat(),
              'reference_root':str(reference),'image_root':str(images),'code_hashes':hashes,
              'gold_sha256':sha(output/'annotations.json'),'model':'gpt-6-luna',
              'architecture':'major router -> major-only verifier -> pure minor classifier; max one major return; no final verifier',
              'prompts_fixed_before_run':True,'shared_photo_descriptions':True})
    manifest=read(output/'manifest.json')
    assert manifest['reference_root']==str(reference) and manifest['image_root']==str(images)
    assert sha(output/'annotations.json')==manifest['gold_sha256']
    for n,h in manifest['code_hashes'].items():assert sha(output/'code_snapshot'/n)==h
    from dotenv import load_dotenv
    load_dotenv(root/'.env');os.chdir(root)
    sys.path.insert(0,str(output/'code_snapshot'))
    from agents import major_review as mr
    assert mr.nodes.MODEL=='gpt-6-luna'
    write(output/'prompts.json',{'major':mr.MAJOR_PROMPT,'major_review':mr.MAJOR_REVIEW_PROMPT,
                                'minor':{m:mr.minor_prompt(m) for m in mr.CATEGORIES}})
    graph=mr.assemble_classification()
    gold=read(output/'annotations.json')
    pending=[g for g in gold if not (output/'predictions'/(g['image_name']+'.json')).exists()]
    if args.limit:pending=pending[:args.limit]
    print(json.dumps({'pending':len(pending),'workers':args.workers,'model':mr.nodes.MODEL}),flush=True)
    def one(g):
        photo=images/g['image_name'];assert sha(photo)==g['image_sha256']
        cached=reference/'photos'/(g['image_name']+'.json');analysis=read(cached)
        assert analysis['image_sha256']==g['image_sha256']
        state={'photo_path':str(photo),'photo_desc':analysis['photo_desc'],
               'masked_photo_path':analysis['masked_photo_path'],'handoffs':[],
               'report':{'date':'2026-12-01','place':'평가','finder_name':'','org':'','tel':'',
                         'category_main':'','category_sub':'','memo':'','checks':[]}}
        start=time.monotonic();error=None;out={}
        try:
            out=graph.invoke(state,{'recursion_limit':16})
            assert out['revision_count']<=1
            assert sum(t['stage']=='minor' for t in out['classification_trace'])<=1
        except Exception as exc:error=type(exc).__name__
        item=out.get('item',{}) if not error else {}
        write(output/'predictions'/(g['image_name']+'.json'),{
            'image_name':g['image_name'],'image_sha256':g['image_sha256'],'photo_description_record_sha256':sha(cached),
            'pred':{k:item.get(k,'') for k in ['category','sub_category']},'error_type':error,
            'classification_status':out.get('classification_status','error'),'revision_count':out.get('revision_count',0),
            'trace':out.get('classification_trace',[]),'seconds':time.monotonic()-start})
        return g['image_name'],error
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(one,g) for g in pending]
        for i,f in enumerate(as_completed(futures),1):
            name,error=f.result();print(json.dumps({'done':i,'scheduled':len(pending),'image':name,'error':error}),flush=True)
    score(output,reference)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reference-root',type=Path,required=True)
    p.add_argument('--image-root',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--workers',type=int,default=10)
    p.add_argument('--limit',type=int,default=0)
    run(p.parse_args())

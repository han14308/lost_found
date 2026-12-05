import hashlib
import json
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
def read(p): return json.loads(p.read_text(encoding="utf-8-sig"))
def write(p, value): p.write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def metric(truth, pred):
    labels=set(truth); actual=Counter(truth); predicted=Counter(pred)
    tp=Counter(t for t,p in zip(truth,pred) if t==p)
    return {"correct":sum(tp.values()),"items":len(truth),"accuracy":sum(tp.values())/len(truth),"macro_f1":sum(2*tp[k]/(actual[k]+predicted[k]) for k in labels)/len(labels),"supported_classes":len(labels)}

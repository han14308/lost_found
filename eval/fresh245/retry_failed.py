"""Retry saved failed rows serially; retain all attempts and reported token usage."""
import argparse
import os
from pathlib import Path
import time
import run as runner
from common import read,write
from usage_audit import UsageAudit

def combine(usages):
    result={k:sum(u[k] for u in usages) for k in ['input_tokens','output_tokens','total_tokens','cached_input_tokens','reasoning_tokens','calls','reported_calls']}
    result.update(complete=all(u['complete'] for u in usages),details=[c for u in usages for c in u['details']],
        source='All attempts: server-reported usage only',limitation='Rate-limited/failed responses without usage are unknown, not measured zero.')
    return result

def main():
    p=argparse.ArgumentParser();p.add_argument('--model',required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--max-attempts',type=int,default=2)
    args=p.parse_args();os.environ['EVAL_ACTIVE_MODEL']=args.model
    runner.OUT=args.out.resolve();runner.prepare()
    config,classify=runner.setup()
    # Record diagnostic codes without logging prompts, photos, credentials, or full exception text.
    original_error=UsageAudit.on_llm_error
    last_error_code=None
    def capture(self,error,*,run_id,**kw):
        nonlocal last_error_code
        original_error(self,error,run_id=run_id,**kw)
        code=getattr(error,'code',None);status=getattr(error,'status_code',None)
        last_error_code=code
        text=str(error).replace(config['api_key'],'[redacted]')
        hints=[word for word in ['rate_limit','insufficient_quota','quota','tokens per min','requests per min','429','exceeded','budget','retry','capacity'] if word in text.lower()]
        print({'error_type':type(error).__name__,'code':code,'http_status':status,'diagnostic_hints':hints},flush=True)
    UsageAudit.on_llm_error=capture
    gold=read(runner.OUT/'annotations.json');todo=[]
    for g in gold:
        for arm in runner.ARMS:
            file=runner.OUT/arm/(g['image_name']+'.json')
            if read(file)['error_type']:todo.append((g,arm,file))
    print({'failed_rows':len(todo),'concurrency':1},flush=True)
    repeated_limits=0
    for index,(g,arm,file) in enumerate(todo):
        for attempt in range(args.max_attempts):
            previous=read(file)
            archive=runner.OUT/'attempts'/arm/g['image_name'];archive.mkdir(parents=True,exist_ok=True)
            n=len(list(archive.glob('*.json')))+1
            write(archive/f'{n:02d}.json',previous)
            row=classify(arm,g)
            latest_usage=row['usage']
            row['usage']=combine([previous['usage'],latest_usage])
            row['retry_count']=previous.get('retry_count',0)+1
            row['latest_attempt_usage_complete']=latest_usage['complete']
            write(file,row)
            print({'retried':index+1,'total':len(todo),'image':g['image_name'],'arm':arm,'error':row['error_type'],'retry_count':row['retry_count']},flush=True)
            if last_error_code=='credit_balance_exhausted':
                write(runner.OUT/'retry_status.json',{'status':'blocked','code':last_error_code,'http_status':429,'image':g['image_name'],'arm':arm})
                runner.score()
                raise SystemExit('API credit exhausted; no further retries scheduled.')
            if not row['error_type']:
                repeated_limits=0;break
            is_limit=any('RateLimit' in c.get('error_type','') for c in latest_usage['details'])
            repeated_limits=repeated_limits+1 if is_limit else 0
            if repeated_limits>=2:
                runner.score()
                raise SystemExit('Repeated API rate limit at concurrency 1; preserved all results and usage.')
            time.sleep(30)
        time.sleep(1)
    runner.score()

if __name__=='__main__':main()

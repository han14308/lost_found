"""Record server-reported token usage for every LLM call, including nested graph calls."""
from contextvars import ContextVar
from copy import deepcopy
import json
import threading
from langchain_core.callbacks import BaseCallbackHandler

ACTIVE=ContextVar('evaluation_usage',default=None)
LOCK=threading.RLock()

def begin(image,arm,out):
    record={'image':image,'arm':arm,'out':out,'calls':{}}
    return ACTIVE.set(record),record

def finish(handle):
    token,record=handle
    ACTIVE.reset(token)
    calls=list(record['calls'].values())
    reported=[r for r in calls if r.get('usage') is not None]
    result={k:sum(r['usage'].get(k,0) for r in reported) for k in ['input_tokens','output_tokens','total_tokens','cached_input_tokens','reasoning_tokens']}
    result.update(calls=len(calls),reported_calls=len(reported),complete=bool(calls) and len(reported)==len(calls),
        source='API response usage; no tokenizer estimates',details=calls,
        limitation='Failed transport/SDK retry attempts without returned usage are not measurable.')
    return result

class UsageAudit(BaseCallbackHandler):
    run_inline=True
    raise_error=True

    def on_chat_model_start(self,serialized,messages,*,run_id,**kwargs):
        record=ACTIVE.get()
        if record is None:raise RuntimeError('LLM call outside usage scope')
        with LOCK:record['calls'][str(run_id)]={'run_id':str(run_id),'status':'started','usage':None}

    def persist(self,run_id,entry):
        record=ACTIVE.get()
        if record is None:raise RuntimeError('Usage scope missing in graph worker')
        with LOCK:
            record['calls'][str(run_id)]=entry
            folder=record['out']/'usage_calls'/record['arm']/record['image']
            folder.mkdir(parents=True,exist_ok=True)
            (folder/(str(run_id)+'.json')).write_text(json.dumps(entry,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

    def on_llm_end(self,response,*,run_id,**kwargs):
        output=response.llm_output or {}
        msg=response.generations[0][0].message
        metadata=msg.response_metadata or {}
        raw=output.get('token_usage') or metadata.get('token_usage')
        standard=msg.usage_metadata
        usage=None
        if raw is not None:
            usage={'input_tokens':raw.get('prompt_tokens',0),'output_tokens':raw.get('completion_tokens',0),'total_tokens':raw.get('total_tokens',0),
                'cached_input_tokens':(raw.get('prompt_tokens_details') or {}).get('cached_tokens',0),
                'reasoning_tokens':(raw.get('completion_tokens_details') or {}).get('reasoning_tokens',0)}
        elif standard is not None:
            usage={'input_tokens':standard['input_tokens'],'output_tokens':standard['output_tokens'],'total_tokens':standard['total_tokens'],
                'cached_input_tokens':standard.get('input_token_details',{}).get('cache_read',0),
                'reasoning_tokens':standard.get('output_token_details',{}).get('reasoning',0)}
        if usage is not None:
            assert usage['input_tokens']+usage['output_tokens']==usage['total_tokens']
        self.persist(run_id,{'run_id':str(run_id),'status':'completed','usage':usage,'raw_usage':deepcopy(raw),
            'usage_metadata':deepcopy(standard),'model':output.get('model_name') or metadata.get('model_name'),
            'response_id':metadata.get('id'),'finish_reason':metadata.get('finish_reason')})

    def on_llm_error(self,error,*,run_id,**kwargs):
        self.persist(run_id,{'run_id':str(run_id),'status':'failed','usage':None,'error_type':type(error).__name__})

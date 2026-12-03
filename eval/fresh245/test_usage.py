import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
from langchain_core.messages import AIMessage
from langchain_core.outputs import LLMResult,ChatGeneration
from usage_audit import UsageAudit,begin,finish

class UsageTests(unittest.TestCase):
    def test_parallel_scopes_and_cached_reasoning_accounting(self):
        with tempfile.TemporaryDirectory() as temp:
            def work(n):
                handle=begin(str(n),'baseline',Path(temp));callback=UsageAudit();run_id=uuid4()
                callback.on_chat_model_start({},[],run_id=run_id)
                raw={'prompt_tokens':100+n,'completion_tokens':20,'total_tokens':120+n,
                     'prompt_tokens_details':{'cached_tokens':10},'completion_tokens_details':{'reasoning_tokens':2}}
                response=LLMResult(generations=[[ChatGeneration(message=AIMessage(content='ok'))]],llm_output={'token_usage':raw})
                callback.on_llm_end(response,run_id=run_id)
                return finish(handle)
            with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(work,range(8)))
            for n,r in enumerate(rows):
                self.assertTrue(r['complete']);self.assertEqual(r['calls'],1)
                self.assertEqual(r['total_tokens'],120+n)
                self.assertEqual(r['cached_input_tokens'],10);self.assertEqual(r['reasoning_tokens'],2)

    def test_missing_usage_is_not_reported_as_measured_zero(self):
        with tempfile.TemporaryDirectory() as temp:
            handle=begin('a','proposed',Path(temp));callback=UsageAudit();rid=uuid4()
            callback.on_chat_model_start({},[],run_id=rid)
            callback.on_llm_error(TimeoutError(),run_id=rid)
            result=finish(handle)
            self.assertFalse(result['complete']);self.assertEqual(result['reported_calls'],0)

if __name__=='__main__':unittest.main()

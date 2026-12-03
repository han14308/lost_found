import os
from pathlib import Path
from dotenv import dotenv_values
from langchain_openai import ChatOpenAI
from usage_audit import UsageAudit

def settings():
    values=dotenv_values(Path(__file__).resolve().parents[2]/'.env')
    model=os.environ.get('EVAL_ACTIVE_MODEL')
    if model not in {'gpt-6-sol','gpt-6-luna'}:
        raise ValueError('Select an explicit evaluation model')
    return {'model':model,'reasoning_effort':'none','temperature':0,
        'base_url':'https://api.openai.com/v1','api_key':values.get('OPENAI_API_KEY') or os.getenv('OPENAI_API_KEY')}

def create_client(config):
    if not config['api_key']:raise RuntimeError('Missing API key')
    return ChatOpenAI(**config,timeout=60,max_retries=1,callbacks=[UsageAudit()])

def public_settings(config):
    return {k:v for k,v in config.items() if k!='api_key'}

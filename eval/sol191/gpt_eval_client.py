"""OpenAI GPT evaluation client; uses a dedicated evaluation model setting."""
import os
from pathlib import Path
from dotenv import dotenv_values
from langchain_openai import ChatOpenAI

ENDPOINT = 'https://api.openai.com/v1'
ROOT = Path(__file__).resolve().parents[2]


def settings(env_path=None):
    values = dotenv_values(env_path or ROOT / '.env')
    get = lambda key, default='': values.get(key) or os.getenv(key) or default
    model = get('GPT_EVAL_MODEL', 'gpt-6-sol')
    reasoning = get('GPT_EVAL_REASONING_EFFORT', 'none')
    if model != 'gpt-6-sol':
        raise ValueError('GPT_EVAL_MODEL must be gpt-6-sol for this experiment')
    if reasoning not in {'none', 'low', 'medium', 'high'}:
        raise ValueError('GPT_EVAL_REASONING_EFFORT must be none, low, medium, or high')
    return {'model': model, 'reasoning_effort': reasoning, 'temperature': 0,
            'base_url': ENDPOINT, 'api_key': get('OPENAI_API_KEY')}


def create_client(config):
    if not config['api_key']:
        raise RuntimeError('Missing OPENAI_API_KEY in lost_found/.env')
    return ChatOpenAI(**config, timeout=60, max_retries=1)


def public_settings(config):
    return {k: v for k, v in config.items() if k != 'api_key'}

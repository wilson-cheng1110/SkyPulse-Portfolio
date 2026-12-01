"""
Configuration loader.
Local dev: reads from .env file.
AWS: reads from Secrets Manager (swap with USE_AWS=true env var).
"""
import os
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
LOCAL_DATA_DIR = Path(os.environ.get('SKYPULSE_DATA_DIR', str(PROJECT_ROOT / 'local_data')))
DATA_DIR = PROJECT_ROOT / 'data'

USE_AWS = os.environ.get('USE_AWS', 'false').lower() == 'true'

_secrets_cache = {}


def _load_env():
    env_path = PROJECT_ROOT / '.env'
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, _, value = line.partition('=')
                os.environ.setdefault(key.strip(), value.strip())


_load_env()


def get_secret(name):
    if name in _secrets_cache:
        return _secrets_cache[name]

    if USE_AWS:
        import boto3
        client = boto3.client('secretsmanager')
        raw = client.get_secret_value(SecretId=name)['SecretString']
        secret = json.loads(raw)
    else:
        env_key = name.replace('/', '_').replace('-', '_').upper()
        raw = os.environ.get(env_key, '{}')
        try:
            secret = json.loads(raw)
        except json.JSONDecodeError:
            secret = {'api_key': raw}

    _secrets_cache[name] = secret
    return secret


def get_monitored_airports():
    path = DATA_DIR / 'monitored_airports.json'
    return json.loads(path.read_text())['airports']

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path
from .db import ROOT

def load_env():
    path = ROOT / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            m = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)', line.strip())
            if m:
                value = m[2].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in '\"\'': value = value[1:-1]
                os.environ.setdefault(m[1], value)

def password_hash(value):
    salt = secrets.token_hex(16)
    return salt + ':' + hashlib.scrypt(value.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()

def password_ok(value, stored):
    salt, expected = stored.split(':')
    got = hashlib.scrypt(value.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return hmac.compare_digest(got, expected)

def redact(value):
    for k, v in os.environ.items():
        if any(x in k.upper() for x in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD')) and len(v) >= 8:
            value = value.replace(v, '[REDACTED]')
    return re.sub(r'sk-[A-Za-z0-9_-]{8,}', '[REDACTED]', value)

def contained(root: Path, relative: str):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()): raise ValueError('Path is outside artifact root')
    return path

def freeze_config(config, *, rule_only=False):
    """Resolve non-secret ENV values once; retain only credential references."""
    def walk(value,key=''):
        if isinstance(value,dict):return {k:walk(v,k) for k,v in value.items()}
        if isinstance(value,list):return [walk(v,key) for v in value]
        if not isinstance(value,str):return value
        refs=re.findall(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}',value)
        for ref in refs:
            if not os.environ.get(ref):raise ValueError(f'服务端未配置环境变量 {ref}')
        if key=='api_key':
            if value and not re.fullmatch(r'\$\{[A-Za-z_][A-Za-z0-9_]*\}',value):raise ValueError('密钥必须使用环境变量引用')
            return value
        return re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}',lambda m:os.environ[m[1]],value)
    result=walk(dict(config,judge={'enabled':False}) if rule_only else config)
    for block in (('model',) if rule_only else ('model','judge')):
        cfg=result.get(block,{})
        if not cfg.get('model_id') or not cfg.get('base_url') or not cfg.get('api_key'):
            raise ValueError(f'{block} 缺少 model_id/base_url/api_key 配置')
    if not rule_only and not result.get('judge',{}).get('enabled',True):raise ValueError('当前中台要求启用评分模型')
    return result

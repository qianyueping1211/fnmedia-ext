"""Installation-local TMDb artwork settings; only partially masked credentials are returned to the UI."""
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

_STATE=Path(__file__).resolve().parent.parent/'state'/'tmdb-artwork.json'
_LOCK=threading.RLock()
MASK='••••••••'


def read():
    with _LOCK:
        try:data=json.loads(_STATE.read_text(encoding='utf-8'))
        except (OSError,ValueError):data={}
        if not isinstance(data,dict):data={}
        return {k:str(data.get(k) or '') for k in ('proxy','token','api_key')}


def effective():
    """实际使用的凭据：本卡片未填写时沿用上游「关于」页 tmdb_api_key 与资源站代理。"""
    data=read()
    if data['token'] or data['api_key']:return data
    try:
        import config
        c=config.config.get()
        if c.get('tmdb_enabled',True):
            key=str(c.get('tmdb_api_key') or '').strip()
            if re.fullmatch(r'[a-fA-F0-9]{32}',key):data=dict(data,api_key=key)
        if data['api_key'] and not data['proxy']:
            proxy=str(c.get('source_proxy') or '').strip()
            if proxy.startswith(('http://','https://')):data=dict(data,proxy=proxy)
    except Exception:
        pass
    return data


def mask(value):
    edge=len(value)//5
    return value[:edge]+"*"*(len(value)-2*edge)+value[-edge:] if edge else "*"*len(value)


def public(data=None):
    data=read() if data is None else data
    return {'proxy':data['proxy'],'token':mask(data['token']),
            'api_key':mask(data['api_key']),
            'configured':bool(data['token'] or data['api_key']),
            'shared_key':not (data['token'] or data['api_key']) and bool(effective()['api_key'])}


def merged(patch):
    if not isinstance(patch,dict):raise ValueError('设置格式不正确')
    data=read()
    for key in data:
        if key not in patch:continue
        if not isinstance(patch[key],str):raise ValueError('设置须为文本')
        value=patch[key].strip()
        if key!='proxy':
            if value==MASK or (data[key] and value==mask(data[key])):continue
            if '*' in value:raise ValueError('凭据掩码已变化，请重新打开设置或填写完整凭据')
        if len(value)>4096 or any(c in value for c in '\r\n\x00'):
            raise ValueError('设置内容不正确')
        data[key]=value
    if data['proxy']:
        try:
            url=urlsplit(data['proxy'])
            if url.scheme not in ('http','https') or not url.hostname or not url.port:
                raise ValueError()
            if url.username or url.password or url.query or url.fragment or url.path not in ('','/'):
                raise ValueError()
        except ValueError:raise ValueError('代理请填写 http://主机:端口 或 https://主机:端口')
    if data['api_key'] and not re.fullmatch(r'[a-fA-F0-9]{32}',data['api_key']):
        raise ValueError('API 密钥应为 32 位十六进制字符')
    return data


def save(patch):
    with _LOCK:
        data=merged(patch)
        _STATE.parent.mkdir(parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(prefix='.tmdb-artwork-',dir=_STATE.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:
                os.chmod(name,0o600)
                json.dump(data,f,ensure_ascii=False)
            os.replace(name,_STATE)
        finally:
            if os.path.exists(name):os.unlink(name)
        return public(data)

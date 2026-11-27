"""Request signing used by the official Web client, without account credentials.

Changing a forwarded request invalidates its authx signature. Sign the exact new
path/body while retaining the caller's Authorization/Cookie authentication.
These protocol constants are public client identifiers, not TMDb credentials.
"""
import hashlib
import secrets
import time
import urllib.parse

_CLIENT_KEY=bytes(x ^ 169 for x in (
    152,159,234,234,236,235,154,237,132,232,235,157,155,132,
    153,158,158,237,132,154,159,232,152,132,239,154,156,156,
    154,155,157,236,157,155,154,158)).decode()


def signature(method,path,query,payload):
    # Native pu(): sort query keys, URLSearchParams encode, then decodeURIComponent.
    pairs=urllib.parse.parse_qsl(query.decode(),keep_blank_values=True)
    pairs=sorted((k,v) for k,v in pairs if v not in ('undefined','null'))
    encoded=urllib.parse.urlencode(pairs).replace('+','%20')
    data=urllib.parse.unquote(encoded) if method=='GET' else payload.decode('utf-8')
    md5=lambda value:hashlib.md5(value.encode('utf-8')).hexdigest()
    nonce=str(secrets.randbelow(900000)+100000)
    stamp=str(int(time.time()*1000))
    value=md5('_'.join(('NDzZTVxnRKP8Z0jXg1VAMonaG8akvh',path,nonce,stamp,md5(data),_CLIENT_KEY)))
    return f'nonce={nonce}&timestamp={stamp}&sign={value}'
